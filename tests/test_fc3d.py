import sys
import tempfile
import unittest
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import build
import model
import sync


class ForecastTests(unittest.TestCase):
    def setUp(self):
        self.picks, self.kills = model.forecast([])

    def test_valid_and_deterministic(self):
        self.assertEqual(model.forecast([]), (self.picks, self.kills))
        self.assertEqual(len(set(self.kills)), 7)
        for key, unique in [('group3', 2), ('group6', 3), ('bao3', 2), ('bao6', 3)]:
            self.assertTrue(all(len(set(n)) == unique for n in self.picks[key]))
        self.assertEqual(len(self.picks['twoD']), 3)
        self.assertIn(self.picks['parity'], {'全偶', '全奇'})

    def test_tongxuan_covers_distinct_outcomes_with_same_candidate_count(self):
        history = [{'digits': [2, 1, 4]}, {'digits': [8, 1, 9]}] * 45
        old, old_kills = model.forecast(history, model=model.LEGACY_MODEL)
        current, kills = model.forecast(history, model=model.TONGXUAN_MODEL)
        self.assertEqual(kills, old_kills)
        self.assertEqual(old.keys(), current.keys())
        for name in old.keys() - {'tongxuan'}:
            self.assertEqual(current[name], old[name], name)
        self.assertEqual(len(current['tongxuan']), len(old['tongxuan']))
        won = [model.settle(current, kills, digits)['tongxuan'] for digits, *_ in model.OUTCOMES]
        self.assertEqual(sum(list(hit.values()) == [1] for hit in won), 8)
        self.assertEqual(sum(list(hit.values()) == [2] for hit in won), 216)
        self.assertEqual(sum(bool(hit) for hit in won), 224)

    def test_pair_coverage_at_fixed_counts(self):
        for history in ([], [{'digits': [9, 8, 7]}, {'digits': [3, 5, 1]}] * 42):
            old, old_kills = model.forecast(history, model=model.TONGXUAN_MODEL)
            current, kills = model.forecast(history)
            self.assertEqual(kills, old_kills)
            self.assertEqual(old.keys(), current.keys())
            for key in old.keys() - {'twoD', 'guessTwoD'}:
                self.assertEqual(current[key], old[key], key)
            self.assertEqual(current['guessTwoD']['same'], old['guessTwoD']['same'])
            self.assertEqual([len(set(group)) for group in current['twoD']], [8, 8, 8])
            different = current['guessTwoD']['different']
            self.assertEqual(len(set(different)), 6)
            self.assertTrue(all(a < b for a, b in different))
            for picks in (old, current):
                results = [model.settle(picks, kills, digits) for digits, *_ in model.OUTCOMES]
                fixed = [sum(map(len, r['twoD'])) for r in results]
                guessed = [sum(map(len, r['guessTwoD'].values())) for r in results]
                self.assertEqual((sum(fixed), sum(guessed)), (240, 436))
                if picks is current:
                    self.assertEqual(sum(map(bool, fixed)), 240)
                    self.assertEqual(sum(map(bool, guessed)), 415)
                else:
                    self.assertEqual(sum(map(bool, guessed)), 352)

    def test_settlement_respects_multiplicity_and_ticket_order(self):
        self.picks.update(direct=['021'], group3=['002'], group6=['012'], oneD=[[0], [2], [0]],
                          guessOneD=[0, 2, 7], twoD=[['02'], ['00'], ['20']],
                          guessTwoD={'same': ['00', '22'], 'different': ['02', '01']},
                          bao3=['020', '002'], bao6=['012'], tongxuan=['020', '021', '200'],
                          sum=[2], bigSmall='小', parity='全偶')
        kill_order = [9, 0, 4, 2]
        r = model.settle(self.picks, kill_order, [0, 2, 0])
        self.assertEqual(r['direct'], [])
        self.assertEqual(r['group3'], ['002'])
        self.assertEqual(r['group6'], [])
        self.assertEqual(r['oneD'], [[0], [2], [0]])
        self.assertEqual(r['twoD'], [['02'], ['00'], ['20']])
        self.assertEqual(r['guessOneD'], {'0': 2, '2': 1})
        self.assertEqual(r['guessTwoD'], {'same': ['00'], 'different': ['02']})
        self.assertEqual(r['bao3'], {'020': '全中', '002': '组中'})
        self.assertEqual(r['tongxuan'], {'020': 1, '021': 2})
        self.assertEqual(r['kill'], [0, 2])
        expected_kills = {str(size): [digit for digit in kill_order[:size] if digit in {0, 2}]
                          for size in range(1, len(kill_order) + 1)}
        self.assertEqual(r['killBySize'], expected_kills)
        self.assertTrue(r['bigSmall'] and r['parity'])
        self.assertEqual(r['hitGames'], [
            '组选三', '定位胆 1D', '任选二 2D', '猜 1D', '猜 2D',
            '通选', '和值', '包选三', '猜大小', '猜奇偶',
        ])
        self.assertEqual(r['hitGames'], [item['name'] for item in r['playHits'] if item['hit']])
        self.assertTrue(all(item['detail'] for item in r['playHits'] if item['hit']))
        self.assertFalse(any(item['hit'] for item in r['playHits'] if item['name'] in {'单选（直选）', '猜三同', '拖拉机'}))
        self.assertFalse(r['threeSame'])
        self.assertFalse(r['tractor'])
        self.picks['threeSame'] = ['000']
        self.assertTrue(model.settle(self.picks, [], [0, 0, 0])['threeSame'])
        self.picks['tractor'] = ['012']
        self.assertTrue(model.settle(self.picks, [], [0, 1, 2])['tractor'])
        self.assertIn('012', model.TRACTORS)
        self.assertTrue({'890', '098', '901', '109'}.isdisjoint(model.TRACTORS))
        self.assertFalse(model.settle(self.picks, [], [1, 2, 1])['parity'])


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.latest = sync.checked_draw('2026327', '2026-12-07', [7, 6, 8], '中国福彩网')
        self.next = sync.checked_draw('2026328', '2026-12-08', [0, 2, 0], '中国福彩网')

    def test_fetch_retries_only_timeouts_and_only_once(self):
        with patch('urllib.request.urlopen', side_effect=[URLError(TimeoutError()), BytesIO(b'OK')]) as get:
            self.assertEqual(sync.fetch(sync.JS), 'OK')
            self.assertEqual(get.call_count, 2)
        with patch('urllib.request.urlopen', side_effect=TimeoutError()) as get:
            with self.assertRaises(TimeoutError):
                sync.fetch(sync.JS)
            self.assertEqual(get.call_count, 2)
        with patch('urllib.request.urlopen', side_effect=HTTPError(sync.CWL, 403, 'Forbidden', {}, None)) as get:
            with self.assertRaises(HTTPError):
                sync.fetch(sync.CWL)
            self.assertEqual(get.call_count, 1)

    def test_repeat_and_result_leave_the_lock_unchanged(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(sync, 'LOCKS', Path(folder)):
            now = datetime(2026, 12, 8, 20, 29, tzinfo=sync.BEIJING)
            lock = sync.lock_next([self.latest], now, set())
            self.assertEqual(lock['issue'], self.next['issue'])
            self.assertEqual(lock['digest'], sync.lock_digest(lock))
            path = Path(folder) / '2026328.json'
            original = path.read_bytes()
            self.assertIsNone(sync.lock_next([self.latest], now, set()))
            locks = sync.load_locks()
            row = build.record(self.next, 1, [self.latest, self.next], locks)
            self.assertEqual(row['kind'], 'live')
            self.assertEqual(row['prediction'], lock['prediction'])
            self.assertEqual(path.read_bytes(), original)
            moved = {**self.next, 'date': '2026-12-09'}
            shifted = build.record(moved, 1, [self.latest, moved], locks)
            self.assertEqual(shifted['kind'], 'date-mismatch')
            self.assertIsNone(shifted['result'])

    def test_cutoff_year_rollover_and_closure(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(sync, 'LOCKS', Path(folder)):
            now = datetime(2026, 12, 8, 20, 30, tzinfo=sync.BEIJING)
            self.assertIsNone(sync.lock_next([self.latest], now, set()))
            self.assertFalse(list(Path(folder).iterdir()))
        self.assertEqual(sync.next_target(self.latest, {date(2026, 12, 8)}), ('2026328', date(2026, 12, 9)))
        year_end = {**self.latest, 'date': '2026-12-31'}
        self.assertEqual(sync.next_target(year_end, set()), ('2027001', date(2027, 1, 1)))

    def test_existing_model_versions_settle_saved_candidates(self):
        for version in (model.LEGACY_MODEL, model.TONGXUAN_MODEL, model.MODEL):
            picks, kills = model.forecast([self.latest], model=version)
            lock = {'model': version, 'targetDate': self.next['date'], 'prediction': picks,
                    'kill': kills, 'lockedAt': '2026-12-08T01:20:00Z', 'digest': 'test'}
            with patch.object(build, 'forecast', side_effect=AssertionError('locked draw re-forecast')):
                row = build.record(self.next, 1, [self.latest, self.next], {self.next['issue']: lock})
            self.assertEqual(row['kind'], 'live')
            self.assertEqual(row['result'], model.settle(picks, kills, self.next['digits']))

    def test_backtest_uses_only_earlier_draws(self):
        past = [self.latest, self.next]
        earlier = build.record(self.next, 1, past, {})
        self.assertEqual(earlier['kind'], 'backtest')
        self.assertEqual(earlier['prediction'], model.forecast(past[:1], model=model.LEGACY_MODEL)[0])
        self.assertEqual(build.record(self.latest, 0, past, {})['kind'], 'draw-only')

    def test_reject_reversed_dates(self):
        with self.assertRaises(ValueError):
            sync.validate_sequence([self.next, self.latest])


if __name__ == '__main__':
    unittest.main()
