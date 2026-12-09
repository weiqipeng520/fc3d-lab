#!/usr/bin/env python3
"""Build a static dashboard from verified draws and saved locks."""
import csv
import shutil

from model import LEGACY_MODEL, SUPPORTED_MODELS, forecast, settle
from sync import DATA, ROOT, closed_days, load_draws, load_locks, next_target, read, write

OUT = ROOT / '_site'


def record(draw, index, rows, locks):
    issue = draw['issue']
    lock = locks.get(issue)
    if lock:
        if lock['model'] not in SUPPORTED_MODELS:
            raise ValueError(f'无法结算模型版本 {lock["model"]}')
        if lock['targetDate'] == draw['date']:
            kind = 'live'
        else:
            kind = 'date-mismatch'
        picks, kills = lock['prediction'], lock['kill']
    elif index:
        picks, kills = forecast(rows[:index], model=LEGACY_MODEL)
        kind = 'backtest'
    else:
        return {'issue': issue, 'draw': draw, 'kind': 'draw-only'}
    return {'issue': issue, 'draw': draw, 'kind': kind, 'prediction': picks, 'kill': kills,
            'result': settle(picks, kills, draw['digits']) if kind != 'date-mismatch' else None,
            'lockedAt': lock['lockedAt'] if lock else None, 'digest': lock['digest'] if lock else None}


def main():
    rows = load_draws()
    locks = load_locks()
    if not rows:
        raise SystemExit('开奖档案为空')
    if OUT.resolve() != ROOT / '_site':
        raise SystemExit('构建目录解析异常')
    OUT.mkdir(exist_ok=True)
    for path in (ROOT / 'site').iterdir():
        if path.is_file() and not path.name.startswith('.'):
            shutil.copy2(path, OUT / path.name)
    (OUT / '.nojekyll').touch()
    years = {}
    target_issue, target_day = next_target(rows[-1], closed_days())
    pending = locks.get(target_issue)
    if pending and pending['targetDate'] != target_day.isoformat():
        pending = None
    for index in range(len(rows) - 1, -1, -1):
        draw = rows[index]
        year = draw['issue'][:4]
        years.setdefault(year, []).append(record(draw, index, rows, locks))
    for year, records in years.items():
        write(OUT / 'data' / f'{year}.json', records)
    latest_year = rows[-1]['issue'][:4]
    manifest = read(DATA / 'index.json')
    known = {row['issue'] for row in rows}
    gaps = []
    for year, season in years.items():
        maximum = int(season[0]['issue'][4:])
        missing = sum(f'{year}{number:03d}' not in known for number in range(1, maximum + 1))
        if missing:
            gaps.append({'year': year, 'count': missing})
    latest = years[latest_year][0]
    write(OUT / 'data' / 'current.json', {
        'total': len(rows), 'earliest': rows[0]['date'], 'updatedAt': manifest['updatedAt'],
        'latest': latest, 'next': {'issue': target_issue, 'date': target_day.isoformat(), 'lock': pending},
        'years': list(years), 'gaps': gaps,
        'averageSum': round(sum(sum(row['digits']) for row in rows[-30:]) / min(30, len(rows)), 1),
        'liveCount': sum(item['kind'] == 'live' for records in years.values() for item in records),
    })
    with (OUT / 'data' / 'draws.csv').open('w', encoding='utf-8-sig', newline='') as file:
        writer = csv.writer(file)
        writer.writerow(['期号', '开奖日期', '百位', '十位', '个位', '和值', '来源'])
        for row in reversed(rows):
            writer.writerow([row['issue'], row['date'], *row['digits'], sum(row['digits']), row['source']])
    print(f'构建完成 {len(rows)} 期 / {len(years)} 年 / {len(locks)} 份锁号')


if __name__ == '__main__':
    main()
