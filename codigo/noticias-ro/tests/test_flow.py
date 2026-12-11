"""Comprueba decisiones completas sin enviar mensajes externos."""
import importlib.util
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import filters
import main
import storage
from delivery import DeliveryRejected, DeliveryUnknown
from runtime import acquire_lock

UTC = timezone.utc


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name)
        self.connection = storage.open_database(self.directory / 'test.sqlite3')
        self.now = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
        self.settings = main.load_settings(main.ROOT / 'config' / 'example.json')
        self.settings.update(digest_time='10:00', keywords=['ciencia'], excluded_words=[], transport='telegram')
        article = {'key': 'one', 'title': 'Ciencia de hoy', 'summary': 'Avances',
                   'url': 'https://example.org/one', 'source': 'Xataka', 'published_at': None}
        decision = filters.score_article(article['title'], article['summary'], ['ciencia'], [])
        storage.save_article(self.connection, article, 'xataka', decision, self.now)

    def tearDown(self):
        self.connection.close()
        self.temporary.cleanup()

    def test_wait_then_send_and_restart(self):
        with patch('main.send_telegram', return_value={'message_id': 1}) as sender:
            self.assertIsNone(main.deliver_due(self.connection, self.settings, self.directory,
                                             now=self.now - timedelta(seconds=1)))
            result = main.deliver_due(self.connection, self.settings, self.directory, now=self.now)
            self.assertEqual(result['status'], 'sent')
            self.connection.close()
            self.connection = storage.open_database(self.directory / 'test.sqlite3')
            self.assertIsNone(main.deliver_due(self.connection, self.settings, self.directory, now=self.now))
            self.assertEqual(sender.call_count, 1)

    def test_unknown_does_not_retry(self):
        with patch('main.send_telegram', side_effect=DeliveryUnknown('sin respuesta')) as sender:
            result = main.deliver_due(self.connection, self.settings, self.directory, now=self.now)
            self.assertEqual(result['status'], 'unknown')
            self.assertIsNone(main.deliver_due(self.connection, self.settings, self.directory,
                                             now=self.now + timedelta(hours=1)))
            self.assertEqual(sender.call_count, 1)

    def test_rejection_can_retry_after_cooldown(self):
        now = datetime.now(UTC)
        self.settings['digest_time'] = '00:00'
        with patch('main.send_telegram', side_effect=DeliveryRejected('rechazado')):
            self.assertEqual(main.deliver_due(self.connection, self.settings, self.directory, now=now)['status'], 'failed')
        with patch('main.send_telegram', return_value={'message_id': 1}) as sender:
            self.assertIsNone(main.deliver_due(self.connection, self.settings, self.directory, now=now + timedelta(seconds=10)))
            self.assertEqual(main.deliver_due(self.connection, self.settings, self.directory,
                                             now=now + timedelta(seconds=310))['status'], 'sent')
            self.assertEqual(sender.call_count, 1)

    def test_new_exclusion_blocks_pending(self):
        self.settings['excluded_words'] = ['ciencia']
        with patch('main.send_telegram') as sender:
            self.assertIsNone(main.deliver_due(self.connection, self.settings, self.directory, now=self.now))
            sender.assert_not_called()

    def test_interruption_records_unknown_before_exit(self):
        with patch('main.send_telegram', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                main.deliver_due(self.connection, self.settings, self.directory, now=self.now)
        self.assertEqual(storage.get_delivery(self.connection, 'daily:2026-12-07')['status'], 'unknown')
        self.connection.close()
        self.connection = storage.open_database(self.directory / 'test.sqlite3')
        with patch('main.send_telegram') as sender:
            self.assertIsNone(main.deliver_due(self.connection, self.settings, self.directory, now=self.now))
            sender.assert_not_called()

    def test_immediate_mode_uses_distinct_batches(self):
        self.settings['digest_time'] = 'off'
        with patch('main.send_telegram', return_value={'message_id': 1}) as sender:
            first = main.deliver_due(self.connection, self.settings, self.directory, now=self.now)
            self.assertTrue(first['period'].startswith('instant:'))
            article = {'key': 'two', 'title': 'Otra ciencia', 'summary': '', 'url': 'https://example.org/two',
                       'source': 'Xataka', 'published_at': None}
            decision = filters.score_article(article['title'], '', ['ciencia'], [])
            storage.save_article(self.connection, article, 'xataka', decision, self.now)
            second = main.deliver_due(self.connection, self.settings, self.directory, now=self.now)
            self.assertNotEqual(first['period'], second['period'])
            self.assertEqual(sender.call_count, 2)

    def test_source_error_does_not_stop_others(self):
        self.settings['sources'] = ['elpais', 'xataka']
        with patch('main.fetch_news', side_effect=[ValueError('RSS inválido'), []]):
            outcomes = main.collect_news(self.connection, self.settings)
        self.assertEqual([result['status'] for result in outcomes], ['error', 'ok'])

    def test_transport_binding_rejects_reuse(self):
        local = {'transport': 'local'}
        main.bind_transport(self.directory, local, None, None)
        with self.assertRaises(ValueError):
            main.bind_transport(self.directory, {'transport': 'telegram'}, '123:dummy', '1')

    def test_single_process_lock(self):
        lock = acquire_lock(self.directory / 'runner.lock')
        try:
            with self.assertRaises(RuntimeError):
                acquire_lock(self.directory / 'runner.lock')
        finally:
            lock.close()
        acquire_lock(self.directory / 'runner.lock').close()

    def test_invalid_settings(self):
        for field, value in [('digest_time', '25:60'), ('sources', []), ('max_items', True),
                             ('poll_seconds', 0), ('timezone', 'Invalid/Zone'), ('transport', 'mail')]:
            with self.subTest(field=field):
                values = json.loads((main.ROOT / 'config' / 'example.json').read_text(encoding='utf-8'))
                values[field] = value
                path = self.directory / 'invalid.json'
                path.write_text(json.dumps(values), encoding='utf-8')
                with self.assertRaises((ValueError, KeyError)):
                    main.load_settings(path)


class FilterTests(unittest.TestCase):
    def test_title_summary_and_exclusion(self):
        result = filters.score_article('Ciencia', 'Ciencia y educación', ['ciencia', 'educación'], [])
        self.assertEqual(result['score'], 4)
        self.assertFalse(filters.score_article('Ciencia', 'Publicidad', ['ciencia'], ['publicidad'])['accepted'])

    def test_boundaries_and_normalization(self):
        self.assertFalse(filters.score_article('mail training', '', ['AI'], [])['accepted'])
        self.assertEqual(filters.parse_keywords('Ciencia, ciencia\uff0ceducación'), ['Ciencia', 'educación'])
        self.assertTrue(filters.score_article('CIENCIA', '', ['ciencia'], [])['accepted'])

    def test_url_identity(self):
        self.assertEqual(filters.article_key('https://example.org/a?utm_source=x', '', ''),
                         filters.article_key('https://example.org/a', '', ''))
        self.assertNotEqual(filters.article_key('https://example.org/a?id=1', '', ''),
                            filters.article_key('https://example.org/a?id=2', '', ''))

    def test_plain_text(self):
        self.assertEqual(filters.plain_text('<script>oculto</script><p>Ciencia &amp; salud</p>'), 'Ciencia & salud')


if __name__ == '__main__':
    unittest.main()
