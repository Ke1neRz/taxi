// Taxi Streaming Analytics — клиент Operations UI (нативный SVG, без внешних CDN).
const $ = id => document.getElementById(id);
const MAX_SAMPLES = 60;

const latSamples = [];
const rateSamples = [];
const uptimeSamples = { clickhouse: [], superset: [], jupyter: [], generator: [] };
let lastRows = null;
let genState = 'running';
let logTimer = null;
let logContainer = null;

function fmt(n) { return n == null ? '—' : Number(n).toLocaleString('ru-RU'); }
function setPill(id, cls, label) { const el = $(id); el.className = 'pill ' + cls; el.textContent = label; }
function nowLabel() { return new Date().toLocaleTimeString('ru-RU'); }
function esc(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); }

function applyTheme(t) {
  document.documentElement.setAttribute('data-theme', t);
  $('themeBtn').textContent = t === 'light' ? '🌙' : '☀️';
}
function toggleTheme() {
  const cur = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
  const next = cur === 'light' ? 'dark' : 'light';
  applyTheme(next);
  try { localStorage.setItem('taxi_ui_theme', next); } catch (e) {}
}

function highlightLog(text) {
  let t = esc(text);
  t = t.replace(/^(\d{4}-\d{2}-\d{2}T[^\s]+\s+)/gm, '<span class="lg-time">$1</span>');
  t = t.replace(/\b(CRITICAL|FATAL|ERROR|Traceback|Exception)\b/g, '<span class="lg-err">$1</span>');
  t = t.replace(/\b(WARNING|WARN)\b/g, '<span class="lg-warn">$1</span>');
  t = t.replace(/\bINFO\b/g, '<span class="lg-info">$1</span>');
  return t;
}

function showTab(t) {
  $('tabStatus').classList.toggle('active', t === 'status');
  $('tabData').classList.toggle('active', t === 'data');
  $('tabLogs').classList.toggle('active', t === 'logs');
  $('statusView').style.display = t === 'status' ? 'block' : 'none';
  $('dataView').style.display = t === 'data' ? 'block' : 'none';
  $('logsView').style.display = t === 'logs' ? 'block' : 'none';
  if (t === 'data') loadTables();
  if (t === 'logs') startLogs(); else stopLogs();
}

function renderLineChart(id, data, opts) {
  const el = $(id);
  const W = 540, H = 210, padL = 44, padR = 10, padT = 12, padB = 22;
  const innerW = W - padL - padR, innerH = H - padT - padB;
  const n = data.length;
  if (!n) { el.innerHTML = '<div class="card-sub">ожидание данных…</div>'; return; }
  const vals = data.map(d => d.value);
  let min = Math.min(...vals), max = Math.max(...vals);
  if (min === max) { min -= 1; max += 1; }
  const pad = (max - min) * 0.12; min -= pad; max += pad;
  const x = i => padL + (n === 1 ? innerW / 2 : (i / (n - 1)) * innerW);
  const y = v => padT + innerH - ((v - min) / (max - min)) * innerH;
  let grid = '';
  for (let i = 0; i <= 4; i++) {
    const v = min + (max - min) * (i / 4), yy = y(v);
    grid += `<line x1="${padL}" y1="${yy.toFixed(1)}" x2="${W - padR}" y2="${yy.toFixed(1)}" stroke="var(--border)" stroke-width="1"/>`;
    grid += `<text x="${padL - 6}" y="${(yy + 3).toFixed(1)}" fill="var(--muted)" font-size="9" text-anchor="end">${Math.round(v * 10) / 10}</text>`;
  }
  const pts = data.map((d, i) => `${x(i).toFixed(1)},${y(d.value).toFixed(1)}`).join(' ');
  const area = `${pts} ${(W - padR).toFixed(1)},${H - padB} ${padL},${H - padB}`;
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="width:100%;height:100%;display:block">
    ${grid}
    <polygon points="${area}" fill="${opts.fill}" stroke="none"/>
    <polyline points="${pts}" fill="none" stroke="${opts.color}" stroke-width="2" stroke-linejoin="round"/>
  </svg>`;
}

function renderMvBars(id, items) {
  const el = $(id);
  if (!items || !items.length) { el.innerHTML = '<div class="card-sub">нет данных</div>'; return; }
  const maxVal = Math.max(...items.map(i => i.trips), 1);
  el.innerHTML = items.map(item => {
    const pct = (item.trips / maxVal * 100).toFixed(1);
    return `<div class="mv-row">
      <div class="mv-head"><span><b>${esc(item.label)}</b></span><span class="mono">${fmt(item.trips)} · ~${fmt(Math.round(item.avg_cost))} ₽</span></div>
      <div class="mv-bar-bg"><div class="mv-bar" style="width:${pct}%"></div></div>
    </div>`;
  }).join('');
}

function renderUptime() {
  const labels = { clickhouse: 'ClickHouse', superset: 'Superset', jupyter: 'Jupyter', generator: 'Генератор' };
  $('uptime').innerHTML = Object.keys(labels).map(key => {
    const arr = uptimeSamples[key], n = arr.length;
    const pct = n ? Math.round(arr.filter(Boolean).length / n * 100) : 0;
    const cls = pct >= 99 ? 'ok' : pct >= 90 ? 'warn' : 'bad';
    const blocks = arr.map(ok => `<span class="up-block ${ok ? 'ok' : 'bad'}"></span>`).join('');
    return `<div class="up-row"><span class="up-name">${labels[key]}</span><span class="up-pct ${cls}">${pct}%</span><span class="up-bar">${blocks}</span></div>`;
  }).join('');
}

async function loadOverview() {
  try {
    const ov = await (await fetch('/api/overview')).json();
    renderMvBars('mvTariffs', ov.tariffs);
    renderMvBars('mvWeather', ov.weather);
  } catch (e) {}
}

async function loadStatus() {
  try {
    const s = await (await fetch('/api/status')).json();
    const g = s.generator || {};
    genState = g.state || 'unavailable';

    $('liveText').textContent = g.flowing ? 'поток активен' : (genState === 'paused' ? 'пауза' : 'ожидание…');
    $('liveDot').style.background = g.flowing ? 'var(--ok)' : 'var(--warn)';
    $('clock').textContent = 'обновлено ' + nowLabel();

    setPill('chPill', s.clickhouse.ok ? 'ok' : 'bad', s.clickhouse.ok ? 'OK' : 'FAIL');
    $('chLatency').textContent = s.clickhouse.ok ? `latency ${s.clickhouse.latency_ms} ms` : (s.clickhouse.error || '');

    setPill('ssPill', s.superset.ok ? 'ok' : 'bad', s.superset.ok ? 'OK' : 'FAIL');
    $('ssHttp').textContent = s.superset.ok ? `HTTP ${s.superset.http}` : (s.superset.error || '');

    setPill('jpPill', s.jupyter.ok ? 'ok' : 'bad', s.jupyter.ok ? 'OK' : 'FAIL');
    $('jpHttp').textContent = s.jupyter.ok ? `HTTP ${s.jupyter.http}` : (s.jupyter.error || '');

    setPill('genPill', g.ok ? (g.flowing ? 'ok' : 'warn') : 'bad', g.ok ? (g.flowing ? 'ЛЬЁТ' : 'ПАУЗА') : 'FAIL');
    $('genStats').textContent = g.drivers != null ? `водителей: ${fmt(g.drivers)} · аномалий: ${fmt(g.anomalies_total)}` : (g.error || '');

    $('rowsTotal').textContent = fmt(g.rows_total);
    $('rowsSub').textContent = g.mode ? `фаза: ${g.mode}` : '';

    const labels = { init: 'инициализация', backfill: 'бэкфилл', realtime: 'реалтайм (сезонные батчи)' };
    $('genMode').textContent = labels[g.mode] || g.mode || '—';
    const pct = Math.max(0, Math.min(100, Number(g.progress_pct || 0)));
    $('genProgress').style.width = pct.toFixed(1) + '%';
    $('genCurrentTs').textContent = g.current_timestamp || '—';
    $('genBatchSize').textContent = fmt(g.batch_size);
    $('genInterval').textContent = g.interval_seconds != null ? `${g.interval_seconds} с` : '—';

    const btn = $('toggleBtn');
    if (genState === 'paused') {
      btn.textContent = '▶ Возобновить';
      btn.classList.add('resume');
    } else {
      btn.textContent = '⏸ Пауза';
      btn.classList.remove('resume');
    }

    if (s.clickhouse.ok) {
      latSamples.push({ label: nowLabel(), value: s.clickhouse.latency_ms });
      if (latSamples.length > MAX_SAMPLES) latSamples.shift();
    }
    if (g.rows_total != null) {
      if (lastRows != null) {
        rateSamples.push({ label: nowLabel(), value: Math.max(0, g.rows_total - lastRows) });
        if (rateSamples.length > MAX_SAMPLES) rateSamples.shift();
      }
      lastRows = g.rows_total;
    }
    renderLineChart('latChart', latSamples, { color: 'var(--orange)', fill: 'rgba(255,159,67,.10)' });
    renderLineChart('rateChart', rateSamples, { color: 'var(--teal)', fill: 'rgba(45,212,191,.10)' });

    uptimeSamples.clickhouse.push(Boolean(s.clickhouse.ok));
    uptimeSamples.superset.push(Boolean(s.superset.ok));
    uptimeSamples.jupyter.push(Boolean(s.jupyter.ok));
    uptimeSamples.generator.push(Boolean(g.ok));
    Object.values(uptimeSamples).forEach(arr => { if (arr.length > MAX_SAMPLES) arr.shift(); });
    renderUptime();

    $('flowDetail').innerHTML = `
      <div class="row"><span class="row-name">Всего поездок</span><span class="row-val">${fmt(g.rows_total)}</span></div>
      <div class="row"><span class="row-name">Обнаружено аномалий</span><span class="row-val">${fmt(g.anomalies_total)}</span></div>
      <div class="row"><span class="row-name">Охват истории</span><span class="row-val">${g.data_span_hours != null ? g.data_span_hours + ' ч' : '—'}</span></div>
      <div class="row"><span class="row-name">Последняя поездка (UTC)</span><span class="row-val mono">${esc(g.max_timestamp || '—')}</span></div>`;
  } catch (e) {
    $('clock').textContent = 'ошибка опроса';
  }
}

async function toggleGenerator() {
  const endpoint = genState === 'paused' ? '/api/control/start' : '/api/control/stop';
  try {
    const r = await fetch(endpoint, { method: 'POST' });
    const data = await r.json();
    $('ctrlMsg').textContent = r.ok ? `Статус: ${data.status}` : (data.detail || 'ошибка');
    loadStatus();
  } catch (e) {
    $('ctrlMsg').textContent = 'Ошибка соединения с контроллером генератора';
  }
}

async function applyRate() {
  const payload = {};
  if ($('inBatch').value) payload.batch_size = parseInt($('inBatch').value, 10);
  if ($('inInterval').value) payload.interval_seconds = parseFloat($('inInterval').value);
  if (!Object.keys(payload).length) { $('ctrlMsg').textContent = 'Укажите batch_size или interval'; return; }
  try {
    const r = await fetch('/api/control', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await r.json();
    $('ctrlMsg').textContent = r.ok ? `Обновлено: batch=${data.batch_size}, interval=${data.interval_seconds}с` : (data.detail || 'ошибка');
    loadStatus();
  } catch (e) {
    $('ctrlMsg').textContent = 'Ошибка отправки параметров темпа';
  }
}

function getAgg() {
  const active = document.querySelector('#aggSeg button.active');
  return active ? active.dataset.agg : '';
}
function setAgg(v) {
  document.querySelectorAll('#aggSeg button').forEach(b => b.classList.toggle('active', b.dataset.agg === v));
}

async function loadTables() {
  const r = await (await fetch('/api/tables')).json();
  $('tableSel').innerHTML = (r.tables || []).map(t =>
    `<option value="${esc(t.table)}">${esc(t.label)} · ${fmt(t.rows)}</option>`
  ).join('');
  const opt = await (await fetch('/api/filter-options')).json();
  $('fTarif').innerHTML = '<option value="">все</option>' + (opt.tarifs || []).map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
  $('fWeather').innerHTML = '<option value="">все</option>' + (opt.weather || []).map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
  onTableChange();
}

function onTableChange() {
  const isTrips = $('tableSel').value === 'trips';
  $('filters').style.display = isTrips ? 'flex' : 'none';
  loadData();
}

function clearFilters() {
  ['fSearch', 'fTarif', 'fWeather', 'fAnomaly', 'fFromDate', 'fToDate'].forEach(id => { $(id).value = ''; });
  setAgg('');
  loadData();
}

async function loadData() {
  const table = $('tableSel').value || 'trips';
  const params = new URLSearchParams({ table, limit: $('limitSel').value });
  if (table === 'trips') {
    if ($('fSearch').value) params.set('search', $('fSearch').value);
    if ($('fTarif').value) params.set('tarif', $('fTarif').value);
    if ($('fWeather').value) params.set('weather', $('fWeather').value);
    if ($('fAnomaly').value) params.set('is_anomaly', $('fAnomaly').value);
    if ($('fFromDate').value) params.set('from_ts', $('fFromDate').value + ' 00:00:00.000');
    if ($('fToDate').value) params.set('to_ts', $('fToDate').value + ' 23:59:59.999');
    const agg = getAgg();
    if (agg) params.set('agg', agg);
  }
  const r = await (await fetch('/api/data?' + params)).json();
  $('dataMeta').textContent = r.detail ? `Ошибка: ${r.detail}` : `${table} · строк: ${r.row_count}`;
  $('dataTable').querySelector('thead').innerHTML = (r.columns || []).map(c => `<th>${esc(c)}</th>`).join('');
  $('dataTable').querySelector('tbody').innerHTML = (r.rows || []).map(row =>
    '<tr>' + row.map(v => `<td${typeof v === 'number' ? ' class="mono"' : ''}>${esc(v == null ? '' : v)}</td>`).join('') + '</tr>'
  ).join('');
}

async function loadContainers() {
  const r = await (await fetch('/api/containers')).json();
  const list = r.containers || [];
  $('logTabs').innerHTML = list.map(c =>
    `<button class="log-tab${c.name === logContainer ? ' active' : ''}" data-n="${esc(c.name)}" onclick="selectLog('${esc(c.name)}')">${esc(c.label)}</button>`
  ).join('');
  if (!logContainer && list.length) selectLog(list[0].name);
}
function selectLog(name) {
  logContainer = name;
  document.querySelectorAll('.log-tab').forEach(b => b.classList.toggle('active', b.dataset.n === name));
  loadLogs();
}
async function loadLogs() {
  if (!logContainer) return;
  const tail = $('logTail').value;
  const r = await (await fetch(`/api/logs?name=${encodeURIComponent(logContainer)}&tail=${tail}`)).json();
  $('logView').innerHTML = r.logs ? highlightLog(r.logs) : '(пусто)';
  $('logMeta').textContent = `${logContainer} · ${(r.logs || '').split('\n').filter(Boolean).length} строк`;
}
function startLogs() {
  stopLogs();
  loadContainers();
  loadLogs();
  logTimer = setInterval(() => { if ($('logAuto').checked) loadLogs(); }, 3000);
}
function stopLogs() { if (logTimer) { clearInterval(logTimer); logTimer = null; } }

async function init() {
  let theme = 'dark';
  try { theme = localStorage.getItem('taxi_ui_theme') || 'dark'; } catch (e) {}
  applyTheme(theme);
  try {
    const cfg = await (await fetch('/api/config')).json();
    if (cfg.superset_url) $('supersetLink').href = cfg.superset_url;
    if (cfg.jupyter_url) $('jupyterLink').href = cfg.jupyter_url;
  } catch (e) {}
  let pollMs = 3000;
  try {
    const s = await (await fetch('/api/status')).json();
    if (s.poll_seconds && Number(s.poll_seconds) > 0) pollMs = Number(s.poll_seconds) * 1000;
  } catch (e) {}
  await loadStatus();
  await loadOverview();
  setInterval(loadStatus, pollMs);
  setInterval(loadOverview, Math.max(pollMs * 2, 6000));
}
init();
