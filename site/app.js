const $ = (selector) => document.querySelector(selector);
const number = new Intl.NumberFormat('zh-CN');
const time = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});
const state = { data: null, archives: new Map(), year: 'all', page: 1, query: '', match: 'all', view: 'forecast', loading: false, archiveRequest: 0, recordRequest: 0 };
const outcome = (row) => row.digits.join('');
const total = (digits) => digits.reduce((sum, value) => sum + value, 0);
const safe = (value) => String(value ?? '').replace(/[&<>"']/g, (character) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[character]);
const shanghaiTime = (stamp) => stamp ? time.format(new Date(stamp)) : '—';
const kinds = { live: '开奖前锁定', backtest: '历史回测', 'draw-only': '仅开奖', 'date-mismatch': '开奖日期不符' };
const pending = '<span class="status-pending">待开奖</span>';

async function fetchJson(path) {
  const response = await fetch(new URL(path, document.baseURI), { cache: 'no-cache' });
  if (!response.ok) throw new Error(`档案读取失败（${response.status}）`);
  return response.json();
}

function mark(hit) {
  if (hit == null) return pending;
  return hit ? '<span class="status-ok">✓ 命中</span>' : '<span class="status-no">× 未命中</span>';
}

function chips(values, selected = [], { digits = false, missed = [], showFirstPick = false } = {}) {
  return `<div class="number-list">${values.map((value, index) => {
    const color = missed.includes(value) ? ' miss' : selected.includes(value) ? ' hit' : '';
    const first = showFirstPick && index === 0;
    return `<span class="number-chip${digits ? ' digit' : ''}${first ? ' first-pick' : ''}${color}">${first ? '<small>模型首选</small> ' : ''}${safe(value)}</span>`;
  }).join('')}</div>`;
}

function card(title, note, body, hit, wide = false) {
  return `<article class="prediction-card${wide ? ' wide' : ''}"><div class="card-top"><h3 class="card-title">${title}</h3>${mark(hit)}</div><p class="card-caption">${note}</p>${body}</article>`;
}

function anyMatch(values) {
  return values == null ? null : values.length > 0;
}

function lines(groups, names, hits) {
  return `<div class="prediction-lines">${groups.map((values, index) => `<div><div>${names[index]} ${mark(anyMatch(hits?.[index]))}</div>${chips(values, hits?.[index])}</div>`).join('')}</div>`;
}

function detailPicks(values, matches, suffix, activeMatches = Object.keys(matches ?? {})) {
  return `<div class="number-list">${values.map((value) => {
    const key = String(value);
    const match = activeMatches.includes(key);
    return `<span class="number-chip${match ? ' hit' : ''}">${safe(value)}${match ? ` <small>${safe(suffix(matches[key]))}</small>` : ''}</span>`;
  }).join('')}</div>`;
}

function predictionCards(picks, r) {
  const matches = (key) => r?.[key] ? Object.keys(r[key]) : [];
  return [
    card('单选（直选）', '百、十、个位按顺序比对。', chips(picks.direct, r?.direct, { showFirstPick: true }), anyMatch(r?.direct), true),
    card('组选三', '恰有一对相同数字，顺序不限。', chips(picks.group3, r?.group3), anyMatch(r?.group3)),
    card('组选六', '三个数字各异，顺序不限。', chips(picks.group6, r?.group6), anyMatch(r?.group6)),
    card('1D 定位一位', '各位置单独结算。', lines(picks.oneD, ['百位', '十位', '个位'], r?.oneD), r && r.oneD.some((values) => values.length), true),
    card('2D 定位两位', '同一组里的两位都须按位相符。', lines(picks.twoD, ['百位 + 十位', '百位 + 个位', '十位 + 个位'], r?.twoD), r && r.twoD.some((values) => values.length), true),
    card('猜 1D', '顺序不限，按同一数字出现的次数分级。', detailPicks(picks.guessOneD, r?.guessOneD, (n) => `中 ${n} 次`), r && matches('guessOneD').length > 0),
    card('猜 2D', '两同号至少出现两次。两不同号须各出现。', lines([picks.guessTwoD.same, picks.guessTwoD.different], ['两同号', '两不同号'], r && [r.guessTwoD.same, r.guessTwoD.different]), r && Boolean(r.guessTwoD.same.length || r.guessTwoD.different.length)),
    card('通选', '按位中三位为通选 1，恰中两位为通选 2。', detailPicks(picks.tongxuan, r?.tongxuan, (n) => `通选 ${n}`), r && matches('tongxuan').length > 0),
    card('和数（和值）', '三位相加，范围为 0–27。', chips(picks.sum, r?.sum), anyMatch(r?.sum)),
    card('包选三', '同注按位相符为全中，同组不同顺序为组中。', detailPicks(picks.bao3, r?.bao3, (label) => label), r && matches('bao3').length > 0),
    card('包选六', '同注按位相符为全中，同组不同顺序为组中。', detailPicks(picks.bao6, r?.bao6, (label) => label), r && matches('bao6').length > 0),
    card('猜大小', '0–8 为小，19–27 为大。', chips([picks.bigSmall], r?.bigSmall ? [picks.bigSmall] : []), r?.bigSmall),
    card('猜奇偶', '三位全奇或全偶。混合奇偶属于未命中。', chips([picks.parity], r?.parity ? [picks.parity] : []), r?.parity),
    card('猜三同', '预测号码为三个相同的数字。', chips(picks.threeSame), r?.threeSame),
    card('拖拉机', '预测号码为连续升序或降序的数字，890、098、901、109 除外。', chips(picks.tractor), r?.tractor),
  ].join('');
}

function killOverlap(row, size) {
  const result = row.result;
  if (!result) return null;
  return result.killBySize?.[size] ?? row.kill.slice(0, size).filter((digit) => result.kill.includes(digit));
}

function killCards(row) {
  return row.kill.map((_, index) => {
    const size = index + 1;
    const picked = row.kill.slice(0, size);
    const opened = killOverlap(row, size);
    const label = opened == null ? pending : opened.length
      ? `<span class="status-no">× 开出 ${opened.map(safe).join('、')}</span>`
      : '<span class="status-ok">✓ 全排</span>';
    return `<article class="kill-card"><div class="card-top"><h3>杀号 ${size} 码</h3>${label}</div>${chips(picked, [], { digits: true, missed: opened ?? [] })}</article>`;
  }).join('');
}

function playResults(row) {
  const plays = row.result.playHits.filter((item) => item.hit);
  const matches = plays.length ? `<ul class="hit-play-list">${plays.map((item) => `
    <li><strong>✓ ${safe(item.name)}</strong><span>${safe(item.detail.join('、'))}</span></li>`).join('')}</ul>` : '';
  const status = plays.length ? `命中 ${plays.length} / 13 类玩法` : '× 本期玩法均未命中';
  return `<p class="result-note">${status}</p>${matches}
    <details class="play-breakdown"><summary>查看全部玩法判定</summary>
      <div class="prediction-grid">${predictionCards(row.prediction, row.result)}</div>
    </details>`;
}

function killResults(row) {
  const cleared = row.kill.filter((_, index) => !killOverlap(row, index + 1).length).length;
  return `<p class="result-note">${cleared} / ${row.kill.length} 档全排 · 排除的数字均未开出才计为全排</p>
    <div class="kill-grid">${killCards(row)}</div>`;
}

function historyEntry(row) {
  const { draw, issue, result } = row;
  const playNames = result?.playHits.filter((item) => item.hit).map((item) => item.name);
  let playLabel = '无结算记录';
  let killLabel = '无结算记录';
  if (result) {
    const cleared = row.kill.filter((_, index) => !killOverlap(row, index + 1).length).length;
    playLabel = playNames.length ? playNames.join('、') : '未命中';
    killLabel = `${cleared}/${row.kill.length} 档全排`;
    if (result.kill.length) killLabel += ` · 开出 ${result.kill.join('、')}`;
  }
  const balls = draw.digits.map((digit) => `<span class="mini-ball">${digit}</span>`).join('');
  return `<li class="history-entry">
    <div class="history-draw">
      <button type="button" class="record-button" data-issue="${issue}" aria-label="查看 ${issue} 期">${issue} 期</button>
      <span class="draw-cell" aria-label="开奖号码 ${outcome(draw)}">${balls}</span>
      <span class="history-date"><time datetime="${safe(draw.date)}">${safe(draw.date)}</time> · ${kinds[row.kind]}</span>
    </div>
    <div class="history-results">
      <button type="button" class="history-result" data-issue="${issue}" data-result="play">
        <strong>玩法命中 <span aria-hidden="true">→</span></strong><span>${safe(playLabel)}</span>
      </button>
      <button type="button" class="history-result" data-issue="${issue}" data-result="kill">
        <strong>杀号结果 <span aria-hidden="true">→</span></strong><span>${safe(killLabel)}</span>
      </button>
    </div>
  </li>`;
}

function renderMain() {
  const data = state.data;
  const latest = data.latest;
  const draw = latest.draw;
  const next = data.next;
  const row = next.lock;
  $('#draw-count').textContent = number.format(data.total);
  $('#date-range').textContent = `自 ${data.earliest} 起`;
  $('#next-issue').textContent = next.issue;
  $('#lock-time').textContent = row ? `${shanghaiTime(row.lockedAt)} 已锁定` : '等待开奖前锁号';
  $('#latest-issue').textContent = `${draw.issue} 期`;
  $('#latest-date').textContent = draw.date;
  $('#latest-balls').innerHTML = draw.digits.map((digit) => `<span>${digit}</span>`).join('');
  $('#draw-source').textContent = draw.source === '新浪开奖直播' ? '直播结果 · 待复核' : draw.source;
  $('#draw-source').href = draw.url || 'https://www.cwl.gov.cn/html5/ygkj/wqkjgg/fc3d/';
  $('#updated-at').textContent = shanghaiTime(data.updatedAt);
  $('#avg-sum').textContent = data.averageSum.toFixed(1);
  $('#forecast-badge').textContent = row ? '已锁定' : '尚未锁号';
  $('#forecast-issue').textContent = next.issue;
  $('#kill-issue').textContent = next.issue;
  $('#forecast-history').textContent = row ? `${number.format(row.sampleSize)} 期样本 · ${next.date}` : next.date;
  $('#prediction-grid').innerHTML = row ? predictionCards(row.prediction) : '<div class="loading-line">本期暂未锁号。待官方前一期结果确认后更新。</div>';
  $('#kill-grid').innerHTML = row ? killCards(row) : '<div class="loading-line">本期暂无锁定的杀号名单。</div>';
  document.querySelectorAll('[data-latest-result]').forEach((button) => { button.disabled = false; });
  $('#sync-status').textContent = '档案已加载';
  $('#archive-note').textContent = data.gaps.length ? `档案缺期：${data.gaps.map(({ year, count }) => `${year} 年 ${count} 期`).join('、')}。` : '';
  $('#history-summary').textContent = `${number.format(data.total)} 期官方结果 · ${number.format(data.liveCount)} 期正式锁号已结算`;
  const select = $('#history-year');
  select.innerHTML = '<option value="all">全部年份</option>' + data.years.map((year) => `<option value="${year}">${year} 年</option>`).join('');
  select.value = state.year;
}

async function archive(year) {
  if (!state.archives.has(year)) {
    state.archives.set(year, fetchJson(`data/${year}.json`).catch((error) => {
      state.archives.delete(year);
      throw error;
    }));
  }
  return state.archives.get(year);
}

async function renderHistory() {
  if (!state.data) return;
  const serial = ++state.archiveRequest;
  const { year, query, match, page } = state;
  $('#history-body').innerHTML = '<li class="loading-line">正在读取档案…</li>';
  $('#previous-page').disabled = true;
  $('#next-page').disabled = true;
  try {
    const years = year === 'all' ? state.data.years : [year];
    let remaining = (page - 1) * 24;
    const visible = [];
    let hasMore = false;
    for (const value of years) {
      const rows = (await archive(value)).filter((row) => (!query || row.issue.includes(query) || outcome(row.draw).includes(query)) && (match === 'all' || row.kind === match));
      if (serial !== state.archiveRequest) return;
      for (const row of rows) {
        if (remaining > 0) { remaining -= 1; continue; }
        if (visible.length === 24) { hasMore = true; break; }
        visible.push(row);
      }
      if (hasMore) break;
    }
    $('#history-body').innerHTML = visible.map(historyEntry).join('') || '<li class="loading-line">没有符合条件的记录</li>';
    $('#page-label').textContent = `第 ${page} 页`;
    $('#previous-page').disabled = page <= 1;
    $('#next-page').disabled = !hasMore;
  } catch (error) {
    if (serial === state.archiveRequest) $('#history-body').innerHTML = `<li class="loading-line">${safe(error.message)}，请刷新后重试。</li>`;
  }
}

function recordView(result) {
  document.querySelectorAll('[data-record-result]').forEach((button) => {
    button.setAttribute('aria-pressed', String(button.dataset.recordResult === result));
  });
  $('#record-play').hidden = result !== 'play';
  $('#record-kill').hidden = result !== 'kill';
  $('#record-dialog').scrollTop = 0;
}

async function openRecord(issue, result = 'play') {
  const serial = ++state.recordRequest;
  const dialog = $('#record-dialog');
  $('#record-title').textContent = `${issue} 期结算`;
  $('#record-meta').textContent = '正在读取该期档案…';
  $('#record-results').hidden = true;
  dialog.showModal();
  try {
    const row = state.data.latest.issue === issue ? state.data.latest : (await archive(issue.slice(0, 4))).find((entry) => entry.issue === issue);
    if (!dialog.open || serial !== state.recordRequest) return;
    if (!row) throw new Error('未找到该期记录');
    const draw = row.draw;
    const lockTime = row.lockedAt ? `<span>锁定于 ${shanghaiTime(row.lockedAt)}（北京时间）</span>` : '';
    $('#record-meta').innerHTML = `<strong>${outcome(draw)}</strong><span>${safe(draw.date)} · 和值 ${total(draw.digits)} · ${safe(draw.source)}${draw.source === '新浪开奖直播' ? '（待复核）' : ''}</span><span>${kinds[row.kind]}</span>${lockTime}`;
    if (!row.result) {
      const message = row.kind === 'date-mismatch' ? '锁号日期与官方开奖日期不符，本期无结算。' : '本期仅有开奖记录。';
      $('#record-meta').insertAdjacentHTML('beforeend', `<p>${message}</p>`);
      return;
    }
    $('#record-play').innerHTML = playResults(row);
    $('#record-kill').innerHTML = killResults(row);
    $('#record-results').hidden = false;
    recordView(result);
  } catch (error) {
    if (dialog.open && serial === state.recordRequest) $('#record-meta').textContent = error.message;
  }
}

function view(name) {
  state.view = name;
  document.querySelectorAll('.tab-button').forEach((tab) => {
    const active = tab.dataset.view === name;
    tab.classList.toggle('is-active', active);
    tab.setAttribute('aria-pressed', String(active));
  });
  document.querySelectorAll('.view-panel').forEach((panel) => { panel.hidden = panel.id !== `view-${name}`; });
  if (name === 'history') renderHistory();
}

async function refresh(manual = false) {
  if (state.loading) return;
  state.loading = true;
  $('#refresh-button').disabled = true;
  try {
    const current = await fetchJson('data/current.json');
    if (JSON.stringify(state.data) !== JSON.stringify(current)) {
      state.archives.clear();
      state.data = current;
      renderMain();
      if (state.view === 'history') renderHistory();
    } else {
      $('#sync-status').textContent = '档案已加载';
    }
    if (manual) {
      $('#sync-status').textContent = '已检查更新';
      if (state.view === 'history') renderHistory();
    }
  } catch (error) {
    $('#sync-status').textContent = state.data ? '更新暂不可用' : '档案读取失败';
    if (!state.data) {
      $('#prediction-grid').innerHTML = `<div class="loading-line">${safe(error.message)}，请点右上角刷新。</div>`;
      $('#kill-grid').innerHTML = '<div class="loading-line">请刷新以重试读取。</div>';
    }
  } finally {
    state.loading = false;
    $('#refresh-button').disabled = false;
  }
}

document.querySelectorAll('.tab-button').forEach((tab) => tab.addEventListener('click', () => view(tab.dataset.view)));
$('#history-search').addEventListener('input', (event) => { state.query = event.target.value.trim(); state.page = 1; renderHistory(); });
$('#history-year').addEventListener('change', (event) => { state.year = event.target.value; state.page = 1; renderHistory(); });
$('#history-kind').addEventListener('change', (event) => { state.match = event.target.value; state.page = 1; renderHistory(); });
$('#previous-page').addEventListener('click', () => { state.page -= 1; renderHistory(); });
$('#next-page').addEventListener('click', () => { state.page += 1; renderHistory(); });
$('#history-body').addEventListener('click', (event) => {
  const button = event.target.closest('[data-issue]');
  if (button) openRecord(button.dataset.issue, button.dataset.result);
});
document.querySelectorAll('[data-latest-result]').forEach((button) => button.addEventListener('click', () => {
  if (state.data) openRecord(state.data.latest.issue, button.dataset.latestResult);
}));
document.querySelectorAll('[data-record-result]').forEach((button) => button.addEventListener('click', () => recordView(button.dataset.recordResult)));
$('#refresh-button').addEventListener('click', () => refresh(true));
document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
setInterval(() => { if (!document.hidden) refresh(); }, 30_000);
refresh();
