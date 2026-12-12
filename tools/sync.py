#!/usr/bin/env python3
"""Import official draws and store each pre-draw prediction once."""
import argparse
import json
import math
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from html import unescape
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

from model import MODEL, forecast

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
LOCKS = ROOT / 'store' / 'locks'
CWL = 'https://www.cwl.gov.cn'
API = CWL + '/cwl_admin/front/cwlkj/search/kjxx/findDrawNotice'
GD = 'https://www.gdfc.org.cn/lottery/3d'
JS = 'https://www.jslottery.com'
BROADCAST_URL = 'https://lotto.sina.cn/open'
BROADCAST_SOURCE = '新浪开奖直播'
PAGE_SIZE = 100
BEIJING = ZoneInfo('Asia/Shanghai')
CUTOFF = time(20, 30)


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def write(path, value, *, create=False):
    content = encoded(value) + '\n'
    if path.exists() and not create and path.read_text(encoding='utf-8') == content:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as temp:
        temp_name = Path(temp.name)
        try:
            temp.write(content)
            temp.close()
            if create:
                # A competing writer cannot replace an existing lock.
                os.link(temp_name, path)
            else:
                temp_name.replace(path)
        finally:
            temp_name.unlink(missing_ok=True)


def utc_stamp(now):
    return now.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def checked_draw(issue, day, digits, source, url=None):
    if not re.fullmatch(r'[0-9]{7}', issue) or issue[4:] == '000':
        raise ValueError(f'期号格式异常 {issue}')
    if date.fromisoformat(day).isoformat() != day or day[:4] != issue[:4]:
        raise ValueError(f'开奖日期异常 {issue} {day}')
    if len(digits) != 3 or any(type(d) is not int or d not in range(10) for d in digits):
        raise ValueError(f'开奖号码格式异常 {issue}')
    row = {'issue': issue, 'date': day, 'digits': digits, 'source': source}
    if url:
        row['url'] = url
    return row


def validate_sequence(rows):
    for prev, row in zip(rows, rows[1:]):
        if prev['issue'] >= row['issue'] or prev['date'] >= row['date']:
            raise ValueError('期号与开奖日期顺序冲突')
    return rows


def fetch(url):
    request = urllib.request.Request(url, headers={'User-Agent': 'fc3d-lab archive/1.0', 'Accept': 'application/json,text/html'})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=12) as response:
                return response.read().decode('utf-8-sig')
        except (TimeoutError, urllib.error.URLError) as exc:
            # urlopen wraps connection timeouts; response.read raises them directly.
            if attempt or not isinstance(getattr(exc, 'reason', exc), TimeoutError):
                raise
            print(f'{request.host} 请求超时，重试一次', file=sys.stderr)


def fetch_page(page):
    query = urllib.parse.urlencode({'name': '3d', 'pageNo': page, 'pageSize': PAGE_SIZE, 'systemType': 'PC'})
    payload = json.loads(fetch(f'{API}?{query}'))
    if payload['state'] != 0 or payload['pageNo'] != page or not payload['result']:
        raise ValueError('中国福彩网分页响应异常')
    rows = []
    for item in payload['result']:
        path = item.get('detailsLink', '')
        url = CWL + path if re.fullmatch(r'/(?:html5/)?c/[0-9/]+\.shtml', path) else None
        rows.append(checked_draw(item['code'], item['date'][:10], list(map(int, item['red'].split(','))), '中国福彩网', url))
    validate_sequence(rows[::-1])
    return payload['total'], rows


def load_draws():
    manifest = DATA / 'index.json'
    if not manifest.exists():
        return []
    index = read(manifest)
    if 'years' in index:
        groups = [read(DATA / f'draws-{entry["year"]}.json')['draws'] for entry in index['years']]
    else:
        groups = [read(path) for path in sorted(DATA.glob('history-*.json'))]
    rows = [checked_draw(row['issue'], row['date'], row['digits'],
                         '中国福彩网' if row['source'] == '中国福利彩票官方接口' else row['source'], row.get('url'))
            for group in groups for row in group]
    if len(rows) != index['total']:
        raise ValueError('本地档案期数与索引不一致')
    return validate_sequence(sorted(rows, key=lambda row: row['issue']))


def national(existing, full):
    total, recent = fetch_page(1)
    saved = {row['issue']: row for row in existing}
    authoritative = {row['issue'] for row in existing if row['source'] == '中国福彩网'}
    recent_ids = {row['issue'] for row in recent}
    # If the newest known official issue has fallen out of the rolling window, fetch all pages.
    full = full or not authoritative or max(authoritative) > recent[0]['issue'] or total > len(authoritative | recent_ids)
    if full:
        for page in range(2, math.ceil(total / PAGE_SIZE) + 1):
            page_total, batch = fetch_page(page)
            if page_total != total:
                raise ValueError('全量抓取期间官网档案变化，请重试')
            recent.extend(batch)
        validate_sequence(recent[::-1])
        ids = {row['issue'] for row in recent}
        if len(ids) != total or authoritative - ids:
            raise ValueError('全量响应缺少已核对的期号')
    for row in recent:
        saved[row['issue']] = row
    return validate_sequence(sorted(saved.values(), key=lambda row: row['issue']))


def successor(issue, day):
    year = str(day.year)
    return f'{year}{int(issue[4:]) + 1:03d}' if issue[:4] == year else f'{year}001'


def provincial_html(url):
    text = fetch(url)
    return json.loads(text) if text.startswith('"') else text


def provincial(rows, today):
    if not rows:
        raise ValueError('广东福彩备用源需要已有全国档案作为锚点')
    html = provincial_html(GD + '.html?period=100')
    table = re.search(r'lottery-game-draw-table--3d".*?<tbody>(.*?)</tbody>', html, re.S)
    if not table:
        raise ValueError('广东福彩往期表结构异常')
    entries = {}
    for issue, balls, link_issue in re.findall(
            r'<tr><td>([0-9]{7})</td><td><div class="lottery-ball-list">(.*?)</div></td>'
            r'<td><a href="/lottery/3d/draw/([0-9]{7})\.html">', table[1], re.S):
        digits = list(map(int, re.findall(r'<span class="lottery-ball">([0-9])</span>', balls)))
        if issue != link_issue or len(digits) != 3 or issue in entries:
            raise ValueError('广东福彩期号或号码异常')
        entries[issue] = digits
    last = rows[-1]
    if entries.get(last['issue']) != last['digits']:
        raise ValueError('广东福彩结果与现有档案无一致锚点')
    additions = []
    for issue in sorted(i for i in entries if i > last['issue']):
        url = f'{GD}/draw/{issue}.html'
        notice = provincial_html(url)
        stamp = re.search(r'开奖日期</span></dt><dd>(\d{4})年(\d{1,2})月(\d{1,2})日</dd>', notice)
        numbers = re.search(r'lottery-announcement__numbers--3d".*?<tbody>(.*?)</tbody>', notice, re.S)
        if not stamp or not numbers or f'第{issue}期开奖公告' not in notice:
            raise ValueError(f'广东福彩公告结构异常 {issue}')
        day = date(*map(int, stamp.groups()))
        digits = list(map(int, re.findall(r'<td>([0-9])</td>', numbers[1])))
        if digits != entries[issue] or issue != successor(last['issue'], day) or not date.fromisoformat(last['date']) < day <= today:
            raise ValueError(f'广东福彩期号、日期或号码未能交叉核对 {issue}')
        last = checked_draw(issue, day.isoformat(), digits, '广东福彩', url)
        additions.append(last)
    return rows + additions


def official_home(rows, today):
    if not rows:
        raise ValueError('全国福彩首页需要已有档案作为锚点')
    html = fetch(CWL + '/html5/')
    match = re.search(r'class="fcBlue-dom">\[([0-9]),([0-9]),([0-9])\]</div>\s*'
                      r'<div class="fcQh-dom">([0-9]{7})</div>.*?'
                      r'class="fcXqLink-dom">(/html5/c/[0-9/]+\.shtml)</div>', html, re.S)
    if not match:
        raise ValueError('全国福彩首页未找到期号')
    *digits, issue, path = match.groups()
    digits = list(map(int, digits))
    last = rows[-1]
    if issue == last['issue'] and digits == last['digits']:
        return rows
    url = CWL + path
    detail = fetch(url)
    stamp = re.search(r'开奖日期[：:]\s*(\d{4}-\d{2}-\d{2})', detail)
    balls = list(map(int, re.findall(r'class="ballText">\s*([0-9])\s*</div>', detail)))
    if not stamp or f'第{issue}期' not in detail or digits != balls:
        raise ValueError('全国福彩公告与首页数据不一致')
    draw = checked_draw(issue, stamp[1], digits, '中国福彩网', url)
    return append_verified(rows, [draw], today)


def jiangsu(rows, today):
    if not rows:
        raise ValueError('江苏福彩需要已有档案作为锚点')
    html = fetch(JS + '/winning_history_a?locale=zh-CN&lottery_type_id=9')
    entries = dict(re.findall(r'href="(/winning_detail\?id=[0-9]+&amp;locale=zh-CN)"[^>]*>'
                              r'[^<]*福彩3D[^<]*?第([0-9]{7})期开奖公告', html))
    links = {issue: JS + unescape(link) for link, issue in entries.items()}
    if rows[-1]['issue'] not in links:
        raise ValueError('江苏福彩没有可核对的期号锚点')
    start = rows[-1]['issue']
    additions = []
    for issue in sorted(i for i in links if i >= start):
        url = links[issue]
        detail = fetch(url)
        stamp = re.search(r'开奖日期[：:]\s*(\d{4})年(\d{1,2})月(\d{1,2})日', detail)
        table = re.search(r'开奖号码[：:].*?<table.*?<tbody>(.*?)</tbody>', detail, re.S)
        if not stamp or not table or not re.search(r'开奖公告第\s*' + issue + r'\s*期', detail):
            raise ValueError(f'江苏福彩公告结构异常 {issue}')
        cells = re.findall(r'<td[^>]*>(.*?)</td>', table[1], re.S)
        digits = [int(re.sub(r'<[^>]+>', '', cell).strip()) for cell in cells]
        draw = checked_draw(issue, date(*map(int, stamp.groups())).isoformat(), digits, '江苏福彩', url)
        if issue == start:
            if (draw['date'], draw['digits']) != (rows[-1]['date'], rows[-1]['digits']):
                raise ValueError('江苏福彩锚点日期或号码与存档不符')
        else:
            additions.append(draw)
    return append_verified(rows, additions, today)


def append_verified(rows, additions, today):
    last = rows[-1]
    for row in additions:
        day = date.fromisoformat(row['date'])
        if row['issue'] != successor(last['issue'], day) or not date.fromisoformat(last['date']) < day <= today:
            raise ValueError(f'公告有断档或日期异常 {row["issue"]}')
        last = row
    return rows + additions


def broadcast(rows, today):
    if not rows:
        raise ValueError('开奖直播需要已有福彩公告作为锚点')
    page = fetch(BROADCAST_URL)
    heading = re.search(r'<h3>\s*福彩3D\s*第([0-9]{7})期[（(](\d{4}-\d{2}-\d{2})[）)]\s*</h3>\s*<div>\s*<ul>(.*?)</ul>', page, re.S)
    if not heading:
        raise ValueError('开奖直播没有识别到福彩3D开奖结果')
    issue, stamp, details = heading.groups()
    balls = re.search(r'<li>\s*开奖号码[：:]\s*([0-9])\s+([0-9])\s+([0-9])\s*</li>', details)
    if not balls:
        raise ValueError('开奖直播缺少开奖号码')
    day = date.fromisoformat(stamp)
    _, target_day = next_target(rows[-1], closed_days())
    if day != today or day != target_day:
        return rows
    draw = checked_draw(issue, stamp, list(map(int, balls.groups())), BROADCAST_SOURCE, BROADCAST_URL)
    return append_verified(rows, [draw], today)


def backup(rows, now, require):
    confirmed = [row for row in rows if row['source'] != BROADCAST_SOURCE]
    errors = []
    success = False
    for load in (official_home, provincial, jiangsu):
        try:
            updated = load(confirmed, now.date())
        except (OSError, ValueError, TypeError, KeyError) as exc:
            errors.append(str(exc))
            print(f'{load.__name__} 暂不可用（{exc}）', file=sys.stderr)
            continue
        success = True
        print(f'{load.__name__} 已核验 {updated[-1]["issue"]} 期')
        if updated != confirmed:
            combined = {row['issue']: row for row in rows}
            combined.update({row['issue']: row for row in updated})
            return validate_sequence(sorted(combined.values(), key=lambda row: row['issue']))
        if date.fromisoformat(confirmed[-1]['date']) == now.date():
            return rows
    if rows and rows[-1]['source'] != BROADCAST_SOURCE and now.time() >= time(21, 17):
        try:
            updated = broadcast(rows, now.date())
        except (OSError, ValueError, TypeError, KeyError) as exc:
            errors.append(str(exc))
            print(f'broadcast 暂不可用（{exc}）', file=sys.stderr)
        else:
            success = True
            if updated != rows:
                print(f'{updated[-1]["issue"]} 期已从开奖直播录入，等待福彩公告复核')
                return updated
    if require and not success:
        raise RuntimeError('开奖来源均不可用：' + ' / '.join(errors))
    return rows


def closed_days():
    return {date.fromisoformat(part.strip()) for part in os.environ.get('FC3D_CLOSED_DAYS', '').split(',') if part.strip()}


def next_target(latest, closed):
    day = date.fromisoformat(latest['date']) + timedelta(days=1)
    while day in closed:
        day += timedelta(days=1)
    return successor(latest['issue'], day), day


def lock_digest(record):
    payload = {key: value for key, value in record.items() if key != 'digest'}
    return sha256(encoded(payload).encode()).hexdigest()


def load_locks():
    records = {}
    for path in sorted(LOCKS.glob('*.json')):
        record = read(path)
        if path.stem != record['issue'] or lock_digest(record) != record['digest']:
            raise ValueError(f'锁号存档校验失败 {path.name}')
        records[record['issue']] = record
    return records


def lock_next(rows, now, closed):
    issue, day = next_target(rows[-1], closed)
    if now >= datetime.combine(day, CUTOFF, BEIJING):
        return None
    path = LOCKS / f'{issue}.json'
    if path.exists():
        return None
    picks, kills = forecast(rows)
    lock = {'issue': issue, 'targetDate': day.isoformat(), 'lockedAt': utc_stamp(now), 'model': MODEL,
            'through': rows[-1]['issue'], 'sampleSize': len(rows), 'prediction': picks, 'kill': kills}
    lock['digest'] = lock_digest(lock)
    try:
        write(path, lock, create=True)
    except FileExistsError:
        return None
    return lock


def archive(rows, synced_at):
    by_year = {}
    for row in reversed(rows):
        by_year.setdefault(row['issue'][:4], []).append(row)
    years = []
    for year, group in by_year.items():
        write(DATA / f'draws-{year}.json', {'draws': group})
        years.append({'year': year, 'count': len(group)})
    write(DATA / 'index.json', {'total': len(rows), 'earliest': rows[0]['date'],
                               'latest': rows[-1], 'updatedAt': synced_at, 'years': years})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    args_group = parser.add_mutually_exclusive_group()
    args_group.add_argument('--full', action='store_true', help='重新校验全国档案的全部分页')
    args_group.add_argument('--offline', action='store_true', help='整理现有开奖档案，不联网、不创建锁号')
    parser.add_argument('--no-lock', action='store_true', help='只同步开奖')
    args = parser.parse_args()
    initial = load_draws()
    rows = initial
    closed = closed_days()
    if not args.offline:
        now = datetime.now(BEIJING)
        try:
            rows = national(initial, args.full)
            print(f'中国福彩网已核验 {rows[-1]["issue"]} 期')
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if args.full:
                raise
            print(f'全国历史接口暂不可用（{exc}），查阅官方网页公告', file=sys.stderr)
            rows = backup(initial, now, require=True)
        else:
            _, expected_day = next_target(rows[-1], closed)
            is_provisional = rows[-1]['source'] == BROADCAST_SOURCE
            if not args.full and (is_provisional or now >= datetime.combine(expected_day, time(21, 17), BEIJING)):
                rows = backup(rows, now, require=False)
    now = datetime.now(BEIJING)
    if not rows or date.fromisoformat(rows[-1]['date']) > now.date():
        raise ValueError('没有可用的官方档案，或收到未来开奖日期')
    load_locks()
    index = DATA / 'index.json'
    previous = read(index) if index.exists() else {}
    stamp = previous.get('updatedAt', previous.get('fetchedAt'))
    if rows != initial or not stamp:
        stamp = utc_stamp(now)
    archive(rows, stamp)
    lock = None if args.offline or args.no_lock else lock_next(rows, now, closed)
    print(f'{len(rows)} 期，最新 {rows[-1]["issue"]}。' + (f' 新锁号 {lock["issue"]}。' if lock else ''))


if __name__ == '__main__':
    main()
