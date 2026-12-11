"""Pruebas del historial, las reservas y la recuperación tras un reinicio."""

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import storage


NOW = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
ACCEPTED = {'accepted': True, 'score': 3, 'matched': ['ciencia'], 'reasons': ['Título: ciencia (+3)']}
FILTERED = {'accepted': False, 'score': 0, 'matched': [], 'reasons': ['Sin coincidencias']}


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'noticias.sqlite3'
        self.database = storage.open_database(self.path)

    def tearDown(self):
        self.database.close()
        self.directory.cleanup()

    def add(self, number=1, decision=None, now=NOW, source_id='rtve', source='RTVE', published_at=None):
        article = {'key': f'noticia-{number}', 'title': 'Ciencia y educación', 'summary': 'Un nuevo estudio.',
                   'url': f'https://example.test/noticias/{number}', 'source': source, 'published_at': published_at}
        return storage.save_article(self.database, article, source_id, decision or ACCEPTED, now)

    def state(self, article_id=1):
        return self.database.execute('SELECT status FROM articles WHERE article_id=?', (article_id,)).fetchone()[0]

    def test_duplicates_merge_sources_and_keep_first_decision(self):
        self.assertTrue(self.add())
        self.assertFalse(self.add(decision=FILTERED, source_id='bbc', source='BBC'))
        self.assertFalse(self.add(source_id='bbc', source='BBC'))
        articles = storage.candidates(self.database, NOW, ['bbc'])
        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]['source_ids'], ['rtve', 'bbc'])
        self.assertEqual(articles[0]['sources'], ['RTVE', 'BBC'])
        self.assertEqual(articles[0]['score'], 3)
        totals = storage.statistics(self.database, NOW, 'Europe/Paris')
        self.assertEqual(totals['totals']['collected'], 1)
        self.assertEqual(totals['by_source'], {'BBC': 1, 'RTVE': 1})

    def test_candidates_respect_age_future_source_and_limit(self):
        self.add(1, now=NOW - timedelta(days=7, seconds=1))
        self.add(2, now=NOW + timedelta(seconds=1))
        self.add(3, source_id='bbc')
        self.add(4, now=NOW - timedelta(days=7))
        self.add(5)
        self.add(6, decision=FILTERED)
        result = storage.candidates(self.database, NOW, ['rtve'], max_items=1)
        self.assertEqual([article['article_id'] for article in result], [5])
        result = storage.candidates(self.database, NOW, ['rtve'])
        self.assertEqual([article['article_id'] for article in result], [5, 4])
        self.assertEqual(storage.candidates(self.database, NOW, []), [])
        self.assertEqual(storage.candidates(self.database, NOW, ['rtve'], max_items=0), [])

    def test_candidates_sort_by_score_then_publication(self):
        self.add(1, published_at='2026-12-07T08:00:00Z')
        self.add(2, published_at='2026-12-07T09:00:00Z')
        self.add(3, decision={**ACCEPTED, 'score': 6}, published_at='2026-12-06T09:00:00Z')
        result = storage.candidates(self.database, NOW, ['rtve'])
        self.assertEqual([article['article_id'] for article in result], [3, 2, 1])

    def test_pending_preferences_change_but_history_does_not(self):
        self.add(1)
        self.add(2, decision=FILTERED)
        self.add(3)
        delivery_id = storage.claim_delivery(self.database, 'daily:2026-12-06', [3], NOW)
        storage.finish_delivery(self.database, delivery_id, 'sent', NOW)
        storage.refresh_pending(self.database, ['ciencia'], ['educación'])
        self.assertEqual([self.state(number) for number in (1, 2, 3)], ['filtered', 'filtered', 'sent'])
        storage.refresh_pending(self.database, ['ciencia'], [])
        self.assertEqual(self.state(1), 'filtered')

    def test_refresh_rolls_back_all_changes_on_error(self):
        self.add(1)
        self.add(2)
        with patch('storage.score_article', side_effect=[FILTERED, ValueError('Fallo simulado')]):
            with self.assertRaises(ValueError):
                storage.refresh_pending(self.database, ['ciencia'], [])
        self.assertEqual(self.state(1), 'pending')
        self.assertEqual(self.state(2), 'pending')

    def test_claim_reserves_the_complete_batch_once(self):
        self.add(1)
        self.add(2)
        delivery_id = storage.claim_delivery(self.database, 'daily:2026-12-07', [1, 1, 2], NOW)
        self.assertIsNotNone(delivery_id)
        self.assertEqual(self.state(1), 'sending')
        self.assertEqual(self.state(2), 'sending')
        self.assertIsNone(storage.claim_delivery(self.database, 'daily:2026-12-07', [1, 2], NOW))
        self.assertEqual(storage.get_delivery(self.database, 'daily:2026-12-07')['article_ids'], [1, 2])

    def test_missing_article_prevents_partial_claim(self):
        self.add(1)
        self.assertIsNone(storage.claim_delivery(self.database, 'daily:2026-12-07', [1, 99], NOW))
        self.assertEqual(self.state(), 'pending')
        self.assertIsNone(storage.get_delivery(self.database, 'daily:2026-12-07'))

    def test_claim_failure_rolls_back_delivery_and_article_states(self):
        self.add(1)
        self.add(2)
        self.database.execute("CREATE TEMP TRIGGER stop_claim BEFORE UPDATE OF status ON articles "
                              "WHEN NEW.article_id=2 AND NEW.status='sending' "
                              "BEGIN SELECT RAISE(ABORT,'Fallo simulado'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            storage.claim_delivery(self.database, 'daily:2026-12-07', [1, 2], NOW)
        self.assertIsNone(storage.get_delivery(self.database, 'daily:2026-12-07'))
        self.assertEqual([self.state(1), self.state(2)], ['pending', 'pending'])

    def test_sent_delivery_is_not_repeated_after_reopening(self):
        self.add(1)
        delivery_id = storage.claim_delivery(self.database, 'daily:2026-12-07', [1], NOW)
        storage.finish_delivery(self.database, delivery_id, 'sent', NOW)
        storage.finish_delivery(self.database, delivery_id, 'sent', NOW)
        self.database.close()
        self.database = storage.open_database(self.path)
        self.assertEqual(self.state(), 'sent')
        self.add(2)
        self.assertIsNone(storage.claim_delivery(self.database, 'daily:2026-12-07', [2], NOW))
        self.assertEqual(storage.statistics(self.database, NOW, 'Europe/Paris')['totals']['sent'], 1)

    def test_interrupted_send_becomes_unknown_after_reopening(self):
        self.add(1)
        storage.claim_delivery(self.database, 'daily:2026-12-07', [1], NOW)
        self.database.close()
        self.database = storage.open_database(self.path)
        self.assertEqual(self.state(), 'unknown')
        self.assertEqual(storage.get_delivery(self.database, 'daily:2026-12-07')['status'], 'unknown')
        self.assertEqual(storage.candidates(self.database, NOW, ['rtve']), [])
        self.assertIsNone(storage.claim_delivery(self.database, 'daily:2026-12-08', [1], NOW))

    def test_explicit_rejection_returns_news_to_pending_and_keeps_attempts(self):
        self.add(1)
        delivery_id = storage.claim_delivery(self.database, 'daily:2026-12-07', [1], NOW)
        storage.finish_delivery(self.database, delivery_id, 'failed', NOW, 'Rechazo de Telegram')
        self.assertEqual(self.state(), 'pending')
        self.assertEqual(storage.last_failure(self.database), storage.utc_text(NOW))
        retry = storage.claim_delivery(self.database, 'daily:2026-12-07', [1], NOW + timedelta(minutes=5))
        self.assertEqual(retry, delivery_id)
        storage.finish_delivery(self.database, retry, 'sent', NOW + timedelta(minutes=5))
        self.assertEqual(storage.get_delivery(self.database, 'daily:2026-12-07')['attempts'], 2)
        self.assertEqual(storage.statistics(self.database, NOW + timedelta(minutes=5), 'Europe/Paris')['delivery_failures'], 1)

    def test_unknown_result_cannot_be_overwritten_or_retried(self):
        self.add(1)
        delivery_id = storage.claim_delivery(self.database, 'daily:2026-12-07', [1], NOW)
        storage.finish_delivery(self.database, delivery_id, 'unknown', NOW)
        with self.assertRaises(ValueError):
            storage.finish_delivery(self.database, delivery_id, 'sent', NOW)
        self.assertIsNone(storage.claim_delivery(self.database, 'daily:2026-12-07', [1], NOW))
        self.assertEqual(self.state(), 'unknown')

    def test_finish_failure_rolls_back_all_states(self):
        self.add(1)
        delivery_id = storage.claim_delivery(self.database, 'daily:2026-12-07', [1], NOW)
        self.database.execute("CREATE TEMP TRIGGER stop_finish BEFORE UPDATE OF status ON articles "
                              "WHEN NEW.status='sent' BEGIN SELECT RAISE(ABORT,'Fallo simulado'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            storage.finish_delivery(self.database, delivery_id, 'sent', NOW)
        self.assertEqual(storage.get_delivery(self.database, 'daily:2026-12-07')['status'], 'sending')
        self.assertEqual(self.state(), 'sending')

    def test_statistics_use_local_midnight_and_receipt_date(self):
        now = datetime(2026, 12, 7, 23, 30, tzinfo=timezone.utc)
        self.add(1, now=now - timedelta(minutes=31))
        self.add(2, now=now - timedelta(minutes=30))
        self.add(3, decision=FILTERED, now=now)
        report = storage.statistics(self.database, now, 'Europe/Paris', days=1)
        self.assertEqual(report['totals']['collected'], 2)
        self.assertEqual(report['totals']['matched'], 1)
        self.assertEqual(report['totals']['filtered'], 1)
        self.assertEqual(report['by_day'][0]['date'], '2026-12-08')
        self.assertEqual(report['by_keyword'], {'ciencia': 1})

    def test_statistics_account_for_daylight_saving(self):
        now = datetime(2026, 3, 29, 22, 30, tzinfo=timezone.utc)
        self.add(1, now=datetime(2026, 3, 29, 21, 59, tzinfo=timezone.utc))
        self.add(2, now=datetime(2026, 3, 29, 22, 0, tzinfo=timezone.utc))
        report = storage.statistics(self.database, now, 'Europe/Paris', days=1)
        self.assertEqual(report['totals']['collected'], 1)
        self.assertEqual(report['by_day'][0]['date'], '2026-03-30')

    def test_invalid_inputs_do_not_change_database(self):
        with self.assertRaises(ValueError):
            self.add(now=NOW.replace(tzinfo=None))
        with self.assertRaises(ValueError):
            self.add(decision={**ACCEPTED, 'score': float('nan')})
        for invalid in (False, -1, 1.5):
            with self.assertRaises(ValueError):
                storage.candidates(self.database, NOW, ['rtve'], max_items=invalid)
        with self.assertRaises(ValueError):
            storage.statistics(self.database, NOW, 'Europe/Paris', days=0)
        self.assertEqual(storage.statistics(self.database, NOW, 'Europe/Paris')['totals']['collected'], 0)

    def test_unknown_schema_version_is_rejected(self):
        self.database.execute('PRAGMA user_version=99')
        self.database.close()
        with self.assertRaises(ValueError):
            storage.open_database(self.path)
        self.database = sqlite3.connect(self.path)

    def test_old_database_is_rejected_without_creating_new_tables(self):
        old_path = Path(self.directory.name) / 'version_anterior.sqlite3'
        with sqlite3.connect(old_path) as old_database:
            old_database.execute('CREATE TABLE articles(id INTEGER PRIMARY KEY, key TEXT)')
            old_database.execute('PRAGMA user_version=1')
        old_database.close()
        with self.assertRaises(ValueError):
            storage.open_database(old_path)
        with sqlite3.connect(old_path) as old_database:
            tables = old_database.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        old_database.close()
        self.assertEqual(tables, [('articles',)])


if __name__ == '__main__':
    unittest.main()
