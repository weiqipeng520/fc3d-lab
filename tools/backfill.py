#!/usr/bin/env python3
"""Fetch missing early draws from the Jiangsu Welfare Lottery archive."""
import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from html import unescape
from pathlib import Path

from sync import BEIJING, JS, archive, checked_draw, fetch, load_draws, utc_stamp, validate_sequence, write

INDEX = JS + '/winning_history_a?locale=zh-CN&lottery_type_id=9'
LINK = re.compile(r'href="(/winning_detail\?id=[0-9]+&amp;locale=zh-CN)"[^>]*>'
                  r'[^<]*福彩3D[^<]*?第([0-9]{7})期开奖公告')
DATE = re.compile(r'(?:本期.{0,180}?)?(?:于|公证[，,]|开奖日期\s*[：:])\s*'
                  r'(?:[0-9]{4}\s*年\s*)?([0-9]{1,2})\s*月\s*([0-9]{1,2})\s*日')
DIGITS = re.compile(r'(?:中奖|开奖)号码\s*[:：]\s*([0-9])\s*[,，.、]?\s*([0-9])\s*[,，.、]?\s*([0-9])(?![0-9])')
TITLE = re.compile(r'(?:第|期号\s*[:：])\s*([0-9]{7})\s*期?')


def parse_notice(issue, url, html):
    content = re.search(r'class="runLotteryNoticeContent"[^>]*>', html, re.I)
    if not content:
        raise ValueError('公告正文未找到')
    raw = html[content.end():content.end() + 18000]
    text = ' '.join(unescape(re.sub(r'<[^>]*>', ' ', raw)).split())
    title = TITLE.search(text)
    draw_date = DATE.search(text[:1800])
    digits = DIGITS.search(text[:1800])
    if not title or title[1] != issue or not draw_date or not digits:
        raise ValueError(text[:220])
    day = date(int(issue[:4]), *map(int, draw_date.groups()))
    return checked_draw(issue, day.isoformat(), list(map(int, digits.groups())), '江苏福彩', url)


def retry(task):
    for attempt in range(3):
        try:
            return task()
        except OSError:
            if attempt == 2:
                raise
            time.sleep(attempt + 1)


def history_index(cache, first, last):
    def collect(page):
        saved = cache / f'index-{page}.json'
        if saved.is_file():
            return json.loads(saved.read_text(encoding='utf-8'))
        html = retry(lambda: fetch(f'{INDEX}&page={page}&periods='))
        entries = {issue: JS + unescape(path) for path, issue in LINK.findall(html)}
        if not entries:
            raise ValueError(f'江苏福彩目录第 {page} 页为空')
        write(saved, entries)
        return entries

    entries = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for page in pool.map(collect, range(first, last + 1)):
            entries.update(page)
    return entries


def history_records(entries, cache):
    def collect(item):
        issue, url = item
        saved = cache / f'draw-{issue}.json'
        if saved.is_file():
            return issue, json.loads(saved.read_text(encoding='utf-8')), None
        saved_notice = cache / f'notice-{issue}.html'
        html = ''
        try:
            html = saved_notice.read_text(encoding='utf-8') if saved_notice.is_file() else retry(lambda: fetch(url))
            draw = parse_notice(issue, url, html)
            write(saved, draw)
            return issue, draw, None
        except (OSError, ValueError) as error:
            if html:
                (cache / f'notice-{issue}.html').write_text(html, encoding='utf-8')
            return issue, None, str(error)

    complete, failed = [], {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for count, (issue, row, error) in enumerate(pool.map(collect, sorted(entries.items())), 1):
            if error:
                failed[issue] = error
            else:
                complete.append(row)
            if count % 100 == 0:
                print(f'核对 {count}/{len(entries)} 期，待复核 {len(failed)} 期', flush=True)
    return complete, failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', required=True, type=Path, help='为公告索引与中间数据指定可复用目录')
    parser.add_argument('--first-page', type=int, default=233)
    parser.add_argument('--last-page', type=int, default=392)
    parser.add_argument('--apply', action='store_true', help='写入已核对且足以补齐历史的记录')
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    entries = history_index(args.cache, args.first_page, args.last_page)
    existing = load_draws()
    archive_rows = {row['issue']: row for row in existing}
    # 江苏索引混有统一开奖前的旧「2004244」条目。全国统一期号从 2004001 开始，2004 年止于 075。
    missing = {issue: url for issue, url in entries.items()
               if issue < '2014001' and issue != '2004244' and issue not in archive_rows}
    print(f'目录共 {len(entries)} 期，需查阅 {len(missing)} 份公告', flush=True)
    added, failed = history_records(missing, args.cache)
    print(f'已核对 {len(added)} 期，未核对 {len(failed)} 期', flush=True)
    if failed:
        write(args.cache / 'needs-review.json', failed)
        print(f'待复核清单 {args.cache / "needs-review.json"}', file=sys.stderr)
    if args.apply:
        archive_rows.update({row['issue']: row for row in added})
        merged = validate_sequence(sorted(archive_rows.values(), key=lambda row: row['issue']))
        archive(merged, utc_stamp(datetime.now(BEIJING)))
        print(f'档案共 {len(merged)} 期，首期 {merged[0]["issue"]}')
    if failed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
