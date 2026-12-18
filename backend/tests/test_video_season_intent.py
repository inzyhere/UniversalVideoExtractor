import unittest
from unittest.mock import MagicMock
from backend.mobster.video_search import row, rank, season_intent, entity_terms
from backend.mobster.video_index import search_index


class SeasonIntentTests(unittest.TestCase):
    def test_season_spellings_and_wrong_season(self):
        titles = ['Suits S01E06', 'Suits Series 01', 'Suits Season 2 Episode 1',
                  'Suits trailer', 'Other series Season 1']
        rows = [row(title, 'https://example.org/watch/'+str(i), provider='fixture')
                for i, title in enumerate(titles)]
        self.assertEqual({r['title'] for r in rank('Suits season 1', rows)}, set(titles[:2]))
        self.assertEqual(season_intent('Suits S01E06'), 1)
        self.assertEqual(entity_terms('Suits season 1'), ['suits'])
        self.assertEqual(entity_terms('2026 cricket'), ['2026', 'cricket'])

    def test_exact_episode_still_excludes_wrong_episode(self):
        titles = ['Suits S01E06', 'Suits S01E07', 'Suits Season 1']
        rows = [row(title, 'https://example.org/watch/'+str(i), provider='fixture')
                for i, title in enumerate(titles)]
        self.assertEqual([r['title'] for r in rank('Suits season 1 episode 6', rows)], titles[:1])

    def test_index_uses_entity_and_season_instead_of_literal_marker(self):
        db = MagicMock()
        cursor = db.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        self.assertEqual(search_index(db, 'Suits season 1', 0, 10, safe_only=True), ([], False))
        sql, args = cursor.execute.call_args.args
        self.assertIn('mobster_general_video_search_document', sql)
        self.assertIn('season_number=%s OR season_number IS NULL', sql)
        self.assertEqual(args, ('suits', 1, 1, 'suits', 11, 0))


if __name__ == '__main__':
    unittest.main()
