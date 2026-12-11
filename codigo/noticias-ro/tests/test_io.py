"""Pruebas de RSS y transportes sin mensajes ni consultas externas."""

import io
import json
import os
import tempfile
import unittest
from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

import delivery
import feeds


TOKEN = '123456789:' + 'valor_ficticio_' * 2
CHAT_ID = 123456789


def response(body, code=200):
    stream = io.BytesIO(body)
    stream.code = code
    return stream


def article(number=1, **changes):
    value = {
        'article_id': number, 'title': 'Nueva investigación científica',
        'summary': 'Un resultado sobre ciencia y tecnología.',
        'url': 'https://example.org/noticia/' + str(number), 'source': 'Medio de prueba',
        'score': 3, 'reasons': ['title: ciencia (+3)'],
    }
    value.update(changes)
    return value


class DigestTests(unittest.TestCase):
    def test_only_articles_fitting_message_are_selected(self):
        articles = [article(number, title='T' * 95, summary='S' * 120,
                            reasons=['R' * 90]) for number in range(30)]
        message, selected = delivery.format_digest(articles)
        self.assertGreater(len(selected), 0)
        self.assertLess(len(selected), len(articles))
        self.assertLessEqual(len(message.encode('utf-16-le')) // 2, 3700)
        self.assertEqual(selected, articles[:len(selected)])
        for value in selected:
            self.assertIn(value['url'] + '"', message)
        self.assertNotIn(articles[len(selected)]['url'] + '"', message)

    def test_html_is_escaped_and_unsafe_link_is_removed(self):
        message, selected = delivery.format_digest([
            article(title='<script>texto</script>', summary='<b>resumen</b>',
                    url='javascript:alert(1)', source='A & B'),
        ])
        self.assertEqual(len(selected), 1)
        self.assertIn('&lt;script&gt;', message)
        self.assertNotIn('href=', message)
        self.assertNotIn('javascript:', message)
        self.assertIn('A &amp; B', message)

    def test_non_bmp_characters_count_as_two_units(self):
        articles = [article(number, title='\U0001f600' * 95, summary='\U0001f600' * 120)
                    for number in range(30)]
        message, selected = delivery.format_digest(articles)
        self.assertLessEqual(len(message.encode('utf-16-le')) // 2, 3700)
        self.assertGreater(len(selected), 0)
        self.assertLess(len(selected), 30)

    def test_empty_digest(self):
        message, selected = delivery.format_digest([])
        self.assertEqual(selected, [])
        self.assertIn('No hay noticias', message)

    def test_url_attribute_and_heading_are_escaped(self):
        message, selected = delivery.format_digest(
            [article(url='https://example.org/?x=1&y=2')], heading='<Resumen>')
        self.assertIn('&lt;Resumen&gt;', message)
        self.assertIn('?x=1&amp;y=2', message)


class TelegramTests(unittest.TestCase):
    def call_with_response(self, payload, status=200):
        opener = Mock()
        opener.open.return_value = response(json.dumps(payload).encode(), status)
        with patch.object(delivery, 'build_opener', return_value=opener):
            result = delivery.send_telegram(TOKEN, CHAT_ID, '<b>Prueba</b>')
        return result, opener

    def test_confirmed_message_and_request_settings(self):
        receipt, opener = self.call_with_response({'ok': True, 'result': {'message_id': 7}})
        self.assertEqual(receipt['message_id'], 7)
        self.assertEqual(receipt['transport'], 'telegram')
        self.assertNotIn('chat_id', receipt)
        self.assertNotIn(TOKEN, json.dumps(receipt))
        self.assertIn('sent_at', receipt)
        request = opener.open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(payload['chat_id'], CHAT_ID)
        self.assertEqual(payload['parse_mode'], 'HTML')
        self.assertTrue(payload['link_preview_options']['is_disabled'])
        self.assertEqual(opener.open.call_args.kwargs['timeout'], 25)
        self.assertEqual(opener.open.call_count, 1)

    def test_explicit_rejection(self):
        with self.assertRaises(delivery.DeliveryRejected):
            self.call_with_response({'ok': False, 'error_code': 429}, 429)

    def test_http_error_body_is_classified(self):
        failure = HTTPError('https://example.org/secret', 400, 'rechazado', {},
                            io.BytesIO(b'{"ok":false}'))
        opener = Mock()
        opener.open.side_effect = failure
        with patch.object(delivery, 'build_opener', return_value=opener):
            with self.assertRaises(delivery.DeliveryRejected):
                delivery.send_telegram(TOKEN, CHAT_ID, 'Prueba')
        self.assertEqual(opener.open.call_count, 1)

    def test_server_failure_is_unknown(self):
        with self.assertRaises(delivery.DeliveryUnknown):
            self.call_with_response({'ok': False}, 502)

    def test_missing_or_invalid_acknowledgement_is_unknown(self):
        for payload in [[], {'ok': True}, {'ok': True, 'result': {'message_id': True}},
                        {'ok': True, 'result': {'message_id': -1}}]:
            with self.subTest(payload=payload):
                with self.assertRaises(delivery.DeliveryUnknown):
                    self.call_with_response(payload)

    def test_network_failure_does_not_expose_secret_or_retry(self):
        opener = Mock()
        opener.open.side_effect = URLError('secret ' + TOKEN)
        with patch.object(delivery, 'build_opener', return_value=opener):
            with self.assertRaises(delivery.DeliveryUnknown) as caught:
                delivery.send_telegram(TOKEN, CHAT_ID, 'Prueba')
        self.assertNotIn(TOKEN, str(caught.exception))
        self.assertIsNone(caught.exception.__cause__)
        self.assertEqual(opener.open.call_count, 1)

    def test_invalid_json_is_unknown(self):
        opener = Mock()
        opener.open.return_value = response(b'not-json')
        with patch.object(delivery, 'build_opener', return_value=opener):
            with self.assertRaises(delivery.DeliveryUnknown):
                delivery.send_telegram(TOKEN, CHAT_ID, 'Prueba')

    def test_incomplete_response_is_unknown_and_not_retried(self):
        interrupted = Mock()
        interrupted.code = 200
        interrupted.read.side_effect = IncompleteRead(b'{"ok":', 20)
        interrupted.__enter__ = Mock(return_value=interrupted)
        interrupted.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.return_value = interrupted
        with patch.object(delivery, 'build_opener', return_value=opener):
            with self.assertRaises(delivery.DeliveryUnknown):
                delivery.send_telegram(TOKEN, CHAT_ID, 'Prueba')
        self.assertEqual(opener.open.call_count, 1)

    def test_send_redirects_are_disabled(self):
        self.assertIsNone(delivery.NoRedirects().redirect_request(
            None, None, 302, 'Found', {}, 'https://example.org/'))
        opener = Mock()
        opener.open.return_value = response(b'{"ok":true,"result":{"message_id":1}}')
        with patch.object(delivery, 'build_opener', return_value=opener) as constructor:
            delivery.send_telegram(TOKEN, CHAT_ID, 'Prueba')
        self.assertIsInstance(constructor.call_args.args[0], delivery.NoRedirects)


class CredentialsAndLocalTests(unittest.TestCase):
    def test_credentials_file_and_environment_precedence(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / '.env'
            path.write_text(f'TOKEN={TOKEN}\nTELEGRAM_CHAT_ID=123\n', encoding='utf-8')
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(delivery.read_credentials(path), (TOKEN, 123))
            with patch.dict(os.environ, {'TELEGRAM_CHAT_ID': '456'}, clear=True):
                self.assertEqual(delivery.read_credentials(path), (TOKEN, 456))

    def test_invalid_private_chat_or_token(self):
        for token, chat_id in [('invalid', 123), (TOKEN, -123), (TOKEN, True), (TOKEN, '1.2')]:
            with self.subTest(chat_id=chat_id):
                with self.assertRaises(ValueError):
                    delivery.validate_credentials(token, chat_id)

    def test_local_inbox_is_separate_and_complete(self):
        with tempfile.TemporaryDirectory() as folder:
            receipt = delivery.send_local(folder, '<b>Prueba</b>\nSegunda línea')
            self.assertEqual(receipt['transport'], 'local')
            self.assertNotIn('message_id', receipt)
            files = list(Path(folder).iterdir())
            self.assertEqual(len(files), 1)
            text = files[0].read_text(encoding='utf-8')
            self.assertIn('no constituye un envío a Telegram', text)
            self.assertIn('<b>Prueba</b><br>Segunda línea', text)
            self.assertTrue(text.endswith('</html>'))

    def test_failed_local_write_leaves_no_incomplete_message(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(delivery.os, 'replace', side_effect=OSError('Disco no disponible')):
                with self.assertRaises(OSError):
                    delivery.send_local(folder, '<b>Prueba</b>')
            self.assertEqual(list(Path(folder).iterdir()), [])


class FeedTests(unittest.TestCase):
    def test_rss_is_parsed_and_text_is_cleaned(self):
        xml = b'''<rss version="2.0"><channel><title>Ejemplo</title><link>https://example.org/</link>
        <description>Prueba</description><item><title>Ciencia</title>
        <link>https://example.org/1</link><description>&lt;b&gt;Resumen&lt;/b&gt;</description>
        <pubDate>Mon, 07 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>'''
        opener = Mock()
        opener.open.return_value = response(xml)
        with patch.object(feeds, 'build_opener', return_value=opener):
            articles = feeds.fetch_news('elpais')
        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]['summary'], 'Resumen')
        self.assertEqual(articles[0]['source'], 'EL PAÍS')
        self.assertEqual(articles[0]['published_at'], '2026-12-07T10:00:00+00:00')
        self.assertEqual(len(articles[0]['key']), 64)
        self.assertEqual(opener.open.call_args.kwargs['timeout'], 20)

    def test_rejects_oversized_and_non_feed_responses(self):
        for content in [b'x' * (feeds.MAX_BYTES + 1), '<html>Una página</html>'.encode('utf-8')]:
            with self.subTest(size=len(content)):
                opener = Mock()
                opener.open.return_value = response(content)
                with patch.object(feeds, 'build_opener', return_value=opener):
                    with self.assertRaises(ValueError):
                        feeds.read_feed('https://example.org/feed')

    def test_rejects_xml_declarations_in_multiple_encodings(self):
        for content in [b'<!DOCTYPE rss><rss/>', '<!ENTITY example "x">'.encode('utf-16')]:
            opener = Mock()
            opener.open.return_value = response(content)
            with patch.object(feeds, 'build_opener', return_value=opener):
                with self.assertRaisesRegex(ValueError, 'XML'):
                    feeds.read_feed('https://example.org/feed')

    def test_malformed_entry_does_not_drop_other_entries(self):
        with patch.object(feeds, 'read_feed', return_value=[None, {'title': 'Ciencia'}]):
            articles = feeds.fetch_news('elpais')
        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]['title'], 'Ciencia')

    def test_content_fallback_and_invalid_date(self):
        value = feeds.prepare_article({
            'title': 'Ciencia', 'content': [{'value': '<p>Detalle</p>'}],
            'published_parsed': ('invalid',),
        }, feeds.CATALOG['elpais'])
        self.assertEqual(value['summary'], 'Detalle')
        self.assertIsNone(value['published_at'])

    def test_unknown_source_and_sanitized_network_error(self):
        with self.assertRaises(ValueError):
            feeds.fetch_news('unknown')
        opener = Mock()
        opener.open.side_effect = URLError('unexpected URL')
        with patch.object(feeds, 'build_opener', return_value=opener):
            with self.assertRaises(ValueError) as caught:
                feeds.read_feed('https://example.org/feed')
        self.assertNotIn('unexpected URL', str(caught.exception))

    def test_feed_limit_and_redirect_limit(self):
        parsed = Mock()
        parsed.get.side_effect = lambda field: {'version': 'rss20', 'bozo': False}.get(field)
        parsed.entries = [{'title': str(number)} for number in range(60)]
        opener = Mock()
        opener.open.return_value = response(b'<rss/>')
        with patch.object(feeds, 'build_opener', return_value=opener):
            with patch.object(feeds.feedparser, 'parse', return_value=parsed):
                self.assertEqual(len(feeds.read_feed('https://example.org/feed')), 40)
        handler = feeds.LimitedRedirects()
        request = Request('https://example.org/a')
        for path in ['b', 'a', 'b']:
            request = handler.redirect_request(
                request, None, 302, 'Found', {}, 'https://example.org/' + path)
        with self.assertRaises(HTTPError):
            handler.redirect_request(request, None, 302, 'Found', {}, 'https://example.org/a')


if __name__ == '__main__':
    unittest.main()
