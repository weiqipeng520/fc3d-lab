#!/usr/bin/env python3
"""Compare fixed forecast strategies using only draws available before each prediction."""
import argparse
import json
from math import sqrt
from statistics import mean, stdev

from model import (LEGACY_MODEL, MODEL, TONGXUAN_COVERAGE, TONGXUAN_MODEL,
                   forecast_from_scores, position_scores, settle)
from sync import BROADCAST_SOURCE, load_draws

BLOCK = 100
BLOCKS_PER_PERIOD = 10
PERIOD = BLOCK * BLOCKS_PER_PERIOD
# The 95% Student t critical value for ten block means (nine degrees of freedom).
T_95 = 2.262
FAIR_CLEAR = tuple(((10 - size) / 10) ** 3 for size in range(1, 8))
FAIR_DIRECT = 12 / 1000


def smooth_forecast(history):
    windows = ((80, 0.20), (365, 0.30), (1000, 0.30), (len(history), 0.20))
    return forecast_from_scores(position_scores(history, windows, prior=10), model=LEGACY_MODEL)


def score(picks, kills, digits):
    result = settle(picks, kills, digits)
    actual = ''.join(map(str, digits))
    coverage = frozenset().union(*(TONGXUAN_COVERAGE[ticket] for ticket in picks['tongxuan']))
    return {
        'plays': len(result['hitGames']),
        'first': actual == picks['direct'][0],
        'direct': bool(result['direct']),
        'tongxuan': bool(result['tongxuan']),
        'tongxuanCoverage': len(coverage),
        'clear': tuple(not result['killBySize'][str(size)] for size in range(1, 8)),
    }


def block_means(values):
    return [mean(values[start:start + BLOCK]) for start in range(0, len(values), BLOCK)]


def interval(values):
    blocks = block_means(values)
    average = mean(blocks)
    margin = T_95 * stdev(blocks) / sqrt(len(blocks))
    return [average - margin, average + margin]


def summarize(scores, clear):
    tier_results = []
    for flags in zip(*(row['clear'] for row in scores)):
        tier_results.append({'count': sum(flags), 'blockSd': stdev(block_means(flags))})
    return {
        'plays': mean(row['plays'] for row in scores),
        'first': sum(row['first'] for row in scores),
        'direct': sum(row['direct'] for row in scores),
        'tongxuan': sum(row['tongxuan'] for row in scores),
        'tongxuanCoverage': mean(row['tongxuanCoverage'] for row in scores),
        'clear': mean(clear),
        'clearBlockSd': stdev(block_means(clear)),
        'tiers': tier_results,
    }


def compare(rows, start, stop):
    old, smooth, coverage = [], [], []
    for index in range(start, stop):
        history, digits = rows[:index], rows[index]['digits']
        scores = position_scores(history)
        old.append(score(*forecast_from_scores(scores, model=LEGACY_MODEL), digits))
        smooth.append(score(*smooth_forecast(history), digits))
        coverage.append(score(*forecast_from_scores(scores, model=TONGXUAN_MODEL), digits))
    old_clear = [mean(row['clear']) for row in old]
    smooth_clear = [mean(row['clear']) for row in smooth]
    old_summary, smooth_summary = summarize(old, old_clear), summarize(smooth, smooth_clear)
    play_interval = interval([candidate['plays'] - baseline['plays'] for baseline, candidate in zip(old, smooth)])
    kill_interval = interval([candidate - baseline for baseline, candidate in zip(old_clear, smooth_clear)])
    return {
        'from': rows[start]['issue'],
        'through': rows[stop - 1]['issue'],
        'count': stop - start,
        'current': old_summary,
        'smoothed': smooth_summary,
        'coverage': summarize(coverage, [mean(row['clear']) for row in coverage]),
        'tongxuanDiffInterval': interval([candidate['tongxuan'] - baseline['tongxuan']
                                         for baseline, candidate in zip(old, coverage)]),
        'playDiffInterval': play_interval,
        'clearDiffInterval': kill_interval,
        'forecastPass': play_interval[0] > 0 and smooth_summary['direct'] >= max(old_summary['direct'], FAIR_DIRECT * (stop - start)),
        'killPass': kill_interval[0] > 0 and smooth_summary['clear'] > mean(FAIR_CLEAR)
        and smooth_summary['clearBlockSd'] <= old_summary['clearBlockSd'],
    }


def pair_hits(scores, digits, version):
    picks, kills = forecast_from_scores(scores, model=version)
    result = settle(picks, kills, digits)
    return {
        'twoD': sum(map(len, result['twoD'])),
        'guessTwoD': sum(map(len, result['guessTwoD'].values())),
        'direct': len(result['direct']),
        'clear': [not result['killBySize'][str(size)] for size in range(1, 8)],
    }


def compare_pairs(rows, start):
    """Count both winning periods and individual matches; they are not equivalent."""
    stop = start + PERIOD
    old, new = [], []
    for index in range(start, stop):
        scores = position_scores(rows[:index])
        digits = rows[index]['digits']
        old.append(pair_hits(scores, digits, TONGXUAN_MODEL))
        new.append(pair_hits(scores, digits, MODEL))
    report = {'from': rows[start]['issue'], 'through': rows[stop - 1]['issue'], 'count': PERIOD}
    for name in ('twoD', 'guessTwoD'):
        before, after = ([row[name] for row in group] for group in (old, new))
        report[name] = {
            'v3Periods': sum(map(bool, before)), 'v4Periods': sum(map(bool, after)),
            'v3Matches': sum(before), 'v4Matches': sum(after),
            'difference95': interval([bool(b) - bool(a) for a, b in zip(before, after)]),
        }
    report['direct'] = sum(row['direct'] for row in new)
    report['clear'] = [sum(flags) for flags in zip(*(row['clear'] for row in new))]
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--through', required=True, help='最后一个纳入回测的已确认期号')
    parser.add_argument('--pairs', action='store_true', help='对照第三、四版的两位玩法（六段各一千期）')
    args = parser.parse_args()
    rows = [row for row in load_draws() if row['issue'] <= args.through and row['source'] != BROADCAST_SOURCE]
    if not rows or rows[-1]['issue'] != args.through or len(rows) < (7 if args.pairs else 3) * PERIOD:
        parser.error('需要有效的已确认截止期号和足够的历史样本')
    if args.pairs:
        periods = [compare_pairs(rows, i) for i in range(len(rows) - 6 * PERIOD, len(rows), PERIOD)]
        print(json.dumps({'periods': periods, 'fairClear': FAIR_CLEAR}, indent=2))
        return
    periods = [compare(rows, len(rows) - 2 * PERIOD, len(rows) - PERIOD), compare(rows, len(rows) - PERIOD, len(rows))]
    report = {
        'blockSize': BLOCK,
        'fairDirect': FAIR_DIRECT,
        'fairFirst': 1 / 1000,
        'fairClear': FAIR_CLEAR,
        'periods': periods,
        'forecastPass': all(period['forecastPass'] for period in periods),
        'killPass': all(period['killPass'] for period in periods),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
