'use strict';

const $ = id => document.getElementById(id);
const markets = ['caiso', 'miso', 'ieso', 'gb', 'nem', 'wem'];
const roles = {
  v1: 'Validator 1', v2: 'Validator 2', m1: 'Baseline', m2: 'Forecast',
  m3: 'Copier', m4: 'Clone', m5: 'Late reveal',
  m6: 'Statistical', m7: 'ML forecast', m8: 'Risk-aware',
};
const products = { 'day-ahead': 'Day-ahead', 'real-time': 'Real-time' };
const kinds = { storage: 'Batteries', consumer: 'Loads', producer: 'Plants' };
const dayFormat = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC',
});
const timeFormat = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'UTC',
});
const dayLabel = value => dayFormat.format(new Date(value));
const time = value => timeFormat.format(new Date(value)) + ' UTC';
const fmt = (n, decimals = 2) => n.toLocaleString('en-US', {
  minimumFractionDigits: decimals, maximumFractionDigits: decimals,
});
const label = (id, value) => { $(id).textContent = value; };
const groupOf = id => id.slice(0, id.lastIndexOf('/'));
const productOf = round => products[round.slice(0, -2)];
let linkedCase = new URLSearchParams(location.search).get('scenario');
let live;
let groups = new Map();
let product = 'day-ahead';

function item(parent, tag, content = '', style = '') {
  const node = document.createElement(tag);
  node.textContent = content;
  if (style) node.className = style;
  parent.append(node);
  return node;
}

function stat(parent, name, value) {
  const field = item($(parent), 'div');
  item(field, 'dt', name);
  item(field, 'dd', value);
}

function cell(row, value, style) {
  const field = item(row, 'td', value, style);
  field.dataset.label = row.closest('table').tHead.rows[0].cells[field.cellIndex].textContent;
  return field;
}

function nameFor(uid) {
  const person = live.participants.find(p => String(p.uid) === String(uid));
  return roles[person?.node] || 'UID ' + uid;
}

function renderCoverage() {
  const { scores, firstDay, lastDay, blockTime, evaluations } = live;
  $('matrix').hidden = !scores;
  label('rate', scores?.due ? fmt(scores.matched * 100 / scores.due, 1) + '%' : '');
  if (!scores) {
    label('agreement', 'Waiting for both validator reports.');
    label('target', 'Coverage totals are unavailable.');
    return;
  }
  const { matched, due, expected, disagreements } = scores;
  label('agreement', due ? matched + ' of ' + due + ' due scenarios scored by both validators.' :
    'No scenarios are due yet.');
  label('target', 'The target is ' + Math.ceil(expected * 0.95) + ' of ' + expected +
    ' matching scores (95%). ' + disagreements + ' conflicting results reported.');

  const counts = new Map();
  for (const entry of evaluations) {
    if (Date.parse(entry.checkpoint) > blockTime * 1000) continue;
    const [day, , market] = entry.id.split('/');
    const key = day + '/' + market;
    const tally = counts.get(key) || { due: 0, matched: 0 };
    tally.due++;
    if (entry.result) tally.matched++;
    counts.set(key, tally);
  }
  const days = [];
  for (let t = Date.parse(firstDay); t <= Date.parse(lastDay); t += 86400000) {
    days.push(new Date(t).toISOString().slice(0, 10));
  }
  $('calendar').replaceChildren();
  const headings = item($('calendar'), 'tr');
  const corner = item(headings, 'th');
  item(corner, 'span', 'Market', 'market-axis');
  item(corner, 'span', 'Day', 'day-axis');
  for (const day of days) {
    const th = item(headings, 'th', Number(day.slice(-2)));
    th.setAttribute('aria-label', dayLabel(day));
  }
  item(headings, 'th', 'Total');
  $('progress').replaceChildren();
  for (const market of markets) {
    const row = item($('progress'), 'tr');
    item(row, 'th', market.toUpperCase()).scope = 'row';
    for (const day of days) {
      const tally = counts.get(day + '/' + market);
      const state = !tally ? 'upcoming' : !tally.matched ? 'unscored' :
        tally.matched === tally.due ? 'complete' : 'partial';
      const td = item(row, 'td', tally ? tally.matched : '', state);
      const description = tally ? tally.matched + ' of ' + tally.due + ' due scored' : 'None due';
      td.title = market.toUpperCase() + ' · ' + dayLabel(day) + ' · ' + description;
      td.setAttribute('aria-label', description);
    }
    item(row, 'td', scores.markets[market] ?? '—');
  }
}

function renderActivity(minerCount) {
  const { activity, scores } = live;
  $('deadlines').replaceChildren();
  if (!activity) return label('window', 'Round updates are unavailable.');
  const { open, nextSeed, revealing, revealEnds } = activity;
  if (open) {
    const count = open.blocks === null ? 'Commitment count unavailable' :
      Object.keys(open.blocks).length + ' of ' + minerCount + ' miners committed';
    label('window', count);
    const names = [...new Set(open.rounds.map(id => productOf(id.split('/')[1])))];
    stat('deadlines', 'Product', names.join(' and '));
    stat('deadlines', 'Markets', open.markets.join(', ').toUpperCase());
    stat('deadlines', 'Commit by', time(open.deadline));
  } else {
    label('window', revealing.length ? 'Miners are revealing their schedules' :
      nextSeed ? 'Waiting for the next round' : 'Commitment windows closed');
  }
  if (revealing.length) stat('deadlines', 'Reveal by', time(revealEnds));
  if (nextSeed) stat('deadlines', 'Next round', time(nextSeed));
  if (scores?.nextCheckpoint) stat('deadlines', 'Next scoring', time(scores.nextCheckpoint));
}

function renderStandings() {
  const info = live?.leaderboard?.[product];
  $('board').hidden = !info?.total;
  if (!info) return label('standing', 'Waiting for both validator reports and registration records.');
  if (!info.total) return label('standing', 'No certified ' + product + ' results yet.');
  label('standing', 'Last 14 days · ' + info.opportunities + ' of ' + info.total +
    ' scenarios had room to beat the baseline.');
  $('ranking').replaceChildren();
  let place;
  for (const [i, p] of info.rows.entries()) {
    const row = item($('ranking'), 'tr');
    if (p.eligible && info.rows[i - 1]?.score !== p.score) place = i + 1;
    const name = item(row, 'th');
    name.scope = 'row';
    item(name, 'span', p.eligible ? place : '—', 'place');
    item(name, 'strong', nameFor(p.uid));
    item(name, 'small', 'UID ' + p.uid);
    const score = cell(row, p.score === null ? '—' : fmt(p.score, 4), 'score');
    if (p.score !== null) score.title = fmt(p.score, 6);
    const wins = cell(row, p.valid ? p.wins + ' / ' + p.valid : '—');
    if (p.valid) {
      const bar = item(wins, 'progress');
      bar.max = p.valid;
      bar.value = p.wins;
      bar.setAttribute('aria-hidden', 'true');
    }
    cell(row, p.due ? p.valid + ' / ' + p.due : '—');
    cell(row, p.days);
    cell(row, p.eligible ? 'Ranked' : p.valid || !p.due ? 'Pending' : 'No valid plans',
      p.eligible ? 'eligible' : 'muted');
  }
  $('groups').replaceChildren();
  for (const [group, count] of Object.entries(info.groups)) {
    const [market, kind] = group.split('/');
    const title = market.toUpperCase() + ' · ' + kinds[kind];
    const box = item($('groups'), 'div');
    item(box, 'span', title);
    item(box, 'b', count + ' / 10');
    const bar = item(box, 'progress');
    bar.max = 10;
    bar.value = Math.min(count, 10);
    bar.setAttribute('aria-label', title + ' cases with room for improvement');
  }
}

for (const button of document.querySelectorAll('[data-product]')) {
  button.addEventListener('click', () => {
    product = button.dataset.product;
    for (const control of document.querySelectorAll('[data-product]')) {
      control.setAttribute('aria-pressed', String(control === button));
    }
    renderStandings();
  });
}

function assetLabel({ asset, template }) {
  if (template === 'storage') return 'Battery · ' + asset.power_mw + ' MW / ' + asset.energy_mwh + ' MWh';
  if (template === 'producer') {
    const name = asset.plant === 'solar' ? 'Solar' : 'Wind';
    return name + ' · ' + asset.capacity_mw + ' MW + ' + asset.battery.energy_mwh + ' MWh battery';
  }
  const names = { factory: 'Factory', 'crypto-miner': 'Mining load', 'data-center': 'Data center' };
  return (names[asset.profile] || 'Flexible load') + ' · ' + asset.max_mw + ' MW';
}

function showCase(entry, expand) {
  const { id, result, currency } = entry;
  const container = item($('cases'), result ? 'details' : 'div', '', 'case');
  const title = item(container, result ? 'summary' : 'div', '', 'case-title');
  item(title, 'strong', assetLabel(entry));
  if (!result) {
    const due = Date.parse(entry.checkpoint) <= live.blockTime * 1000;
    item(title, 'span', due ? 'No matched result' : 'Scoring due ' + time(entry.checkpoint),
      due ? 'warning' : 'muted');
    return container;
  }
  container.open = expand;
  const { baseline, hindsight, profits, certificate } = result;
  const plans = Object.entries(profits).sort((a, b) => Number(b[1]) - Number(a[1]));
  const money = n => fmt(Number(n)) + ' ' + currency;
  item(title, 'span', 'Baseline ' + money(baseline), 'muted');
  item(title, 'span', plans.length ? 'Top plan ' + money(plans[0][1]) : 'No accepted plans');
  const values = item(container, 'div', '', 'case-values');
  const comparison = item(values, 'dl', '', 'profits');
  for (const [name, value] of [
    ['Baseline', baseline], ['Best in hindsight', hindsight],
    ...plans.map(([uid, value]) => [nameFor(uid), value]),
  ]) {
    const field = item(comparison, 'div');
    item(field, 'dt', name);
    item(field, 'dd', money(value));
  }
  const proof = item(values, 'div', '', 'proof');
  item(proof, 'span', 'Certificate');
  item(proof, 'code', certificate);
  const link = item(proof, 'a', 'Link to result');
  link.href = '?scenario=' + id;
  return container;
}

function renderCases(expandId) {
  const entries = groups.get($('round').value);
  const count = entries.filter(entry => entry.result).length;
  label('origin', count + ' of ' + entries.length + ' results certified · Modeled profit · Seed block ' +
    fmt(entries[0].seedBlock, 0));
  $('cases').replaceChildren();
  for (const entry of entries) {
    const panel = showCase(entry, entry.id === expandId);
    if (entry.id === expandId) requestAnimationFrame(() => panel.scrollIntoView({ block: 'center' }));
  }
}

function selectDay(preferred) {
  const day = $('day').value;
  const rounds = Array.from(groups.keys()).filter(id => id.startsWith(day + '/'));
  $('round').replaceChildren(...rounds.map(id => {
    const [, round, market] = id.split('/');
    return new Option(market.toUpperCase() + ' · ' + productOf(round), id);
  }));
  if (rounds.includes(preferred)) $('round').value = preferred;
}

function renderEvaluations() {
  const previous = groups.get($('round').value);
  groups = new Map();
  for (const entry of live.evaluations) {
    const group = groupOf(entry.id);
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(entry);
  }
  $('evaluations').querySelector('.filters').hidden = !groups.size;
  if (!groups.size) {
    label('origin', 'No operating days are available yet.');
    $('cases').replaceChildren();
    return;
  }
  const order = Array.from(groups.keys()).reverse();
  const days = new Set(order.map(id => id.split('/')[0]));
  $('day').replaceChildren(...Array.from(days, day => new Option(dayLabel(day), day)));
  if (linkedCase && !live.evaluations.some(entry => entry.id === linkedCase)) {
    $('day').add(new Option('Choose a day', '', true, true), 0);
    $('day').options[0].disabled = true;
    $('round').replaceChildren();
    $('round').disabled = true;
    label('origin', 'The linked scenario is unavailable. Choose an operating day to see other results.');
    $('cases').replaceChildren();
    return;
  }
  const choice = linkedCase ? groupOf(linkedCase) : previous && groups.has($('round').value) ?
    $('round').value : order.find(id => groups.get(id).some(c => c.result)) || order[0];
  $('round').disabled = false;
  $('day').value = choice.split('/')[0];
  selectDay(choice);

  // Keep expanded results and keyboard focus intact across automatic refreshes.
  if (previous && JSON.stringify(previous) === JSON.stringify(groups.get(choice))) return;
  renderCases(linkedCase);
  linkedCase = null;
}

$('day').onchange = () => {
  linkedCase = null;
  $('round').disabled = false;
  selectDay();
  renderCases();
};
$('round').onchange = () => renderCases();

function renderParticipants(voters, miners, now) {
  const { participants, activity, weights, firstEmission, height, blockTime } = live;
  const expanded = new Set(Array.from($('members').querySelectorAll('[aria-expanded=true]'), b => b.id));
  const focus = $('members').contains(document.activeElement) ? document.activeElement.id : null;
  $('members').replaceChildren();
  for (const person of participants) {
    const row = item($('members'), 'tr');
    const name = item(row, 'th');
    name.scope = 'row';
    item(name, 'strong', roles[person.node] || person.role);
    item(name, 'small', 'UID ' + (person.uid ?? '—'));
    const disclosure = item(name, 'button', '', 'disclosure');
    disclosure.id = 'worker-' + person.node;
    disclosure.setAttribute('aria-label', 'Details for ' + (roles[person.node] || person.role));
    disclosure.setAttribute('aria-expanded', String(expanded.has(disclosure.id)));
    disclosure.onclick = () => {
      disclosure.setAttribute('aria-expanded', String(disclosure.getAttribute('aria-expanded') !== 'true'));
    };
    const old = now - person.heartbeat > 240 && person.phase !== 'finished';
    cell(row, old ? 'Unconfirmed' : person.phase[0].toUpperCase() + person.phase.slice(1),
      old || person.phase === 'retrying' ? 'warning' : '');
    cell(row, person.permit ? 'Granted' : person.role === 'validator' ? 'Pending' : '—');
    const commit = activity?.open?.blocks?.[person.uid];
    cell(row, commit ? fmt(commit, 0) : '—');
    cell(row, person.incentive === null ? '—' : fmt(person.incentive * 100, 3) + '%');
    cell(row, person.alphaRao === null ? '—' : fmt(person.alphaRao / 1e9, 9));
    const key = person.hotkey;
    cell(row, key.slice(0, 7) + '…' + key.slice(-5), 'muted').title = key;
  }
  if (focus) $(focus)?.focus({ preventScroll: true });
  const enabled = firstEmission && height >= firstEmission;
  label('activation', (enabled ? 'Emissions began at block ' + fmt(firstEmission, 0) + '.' :
    'Emissions are pending.') + ' Last finalized block observed on ' + time(blockTime * 1000) + '.');
  const owner = participants.find(p => p.node === 'v1')?.uid;
  const active = Object.values(weights).flatMap(matrix => voters.map(v => matrix[v.uid]))
    .filter(row => row && Object.values(row).some(weight => weight > 0));
  const fallback = active.length === 4 && active.every(row => row[owner] === 1);
  label('weightStatus', active.length + ' of 4 validator weight rows active.' +
    (fallback ? ' Both mechanisms assign all weight to the subnet owner.' : ''));
  const credits = Object.entries(live.credits || {});
  label('credit', credits.length ? credits.map(([key, credit]) => {
    const miner = miners.find(p => p.hotkey === key);
    return (roles[miner?.node] || key.slice(0, 8)) + ' gained ' +
      fmt((credit.afterRao - credit.beforeRao) / 1e9, 9) + ' test alpha by block ' +
      fmt(credit.block, 0) + ' with positive incentives and weight from both validators.';
  }).join(' ') : 'No miner credit confirmed yet.');
}

function renderNetwork() {
  const { participants, height, blockTime, split } = live;
  const now = Date.now() / 1000;
  const stale = now - blockTime > 210 || now - live.updated > 180;
  $('block').classList.toggle('fresh', !stale);
  label('block', (stale ? 'Last block ' : 'Block ') + fmt(height, 0));
  label('fresh', stale ? 'Updates delayed. Last finalized block observed on ' + time(blockTime * 1000) + '.' : '');
  $('notice').hidden = !stale;
  $('retry').hidden = !stale;
  const first = $('network').hidden;
  $('network').hidden = false;
  const range = dayFormat.formatRange(new Date(live.firstDay), new Date(live.lastDay));
  label('period', 'Bittensor testnet · Subnet ' + live.netuid + ' · ' + live.rounds + ' rounds · ' + range);
  const miners = participants.filter(p => p.role !== 'validator' && p.uid !== null);
  const voters = participants.filter(p => p.role === 'validator' && p.permit);
  $('totals').replaceChildren();
  stat('totals', 'Registered miners', miners.length);
  stat('totals', 'Validator permits', voters.length + ' / 2');
  stat('totals', 'Day-ahead / real-time', split.map(x => fmt(x * 100, 0) + '%').join(' / '));
  renderActivity(miners.length);
  renderCoverage();
  renderStandings();
  renderParticipants(voters, miners, now);
  renderEvaluations();
  if (first && !linkedCase && location.hash) {
    $(location.hash.slice(1))?.scrollIntoView();
  }
}

async function refresh() {
  if ($('retry').disabled) return;
  $('retry').disabled = true;
  try {
    const response = await fetch($('block').href, { cache: 'no-store', signal: AbortSignal.timeout(15000) });
    if (!response.ok) throw Error('Snapshot unavailable');
    const data = await response.json();
    if (data.netuid !== 713 || !Number.isFinite(data.height) || !Number.isFinite(data.blockTime) ||
        !Number.isFinite(data.updated) || !Array.isArray(data.participants) || !Array.isArray(data.evaluations) ||
        !Array.isArray(data.split) || !data.weights) throw Error('Invalid network snapshot');
    live = data;
    renderNetwork();
  } catch {
    $('block').classList.remove('fresh');
    $('notice').hidden = false;
    $('retry').hidden = false;
    label('fresh', live ? 'Update unavailable. Showing the snapshot from ' + time(live.blockTime * 1000) + '.' :
      'The network snapshot is unavailable. Retrying in one minute.');
  } finally {
    $('retry').disabled = false;
  }
}

if (location.protocol === 'file:') {
  const url = 'https://alken.web.app/network';
  label('fresh', 'Open the hosted network to see finalized results.');
  $('block').href = url + '/status.json';
  const link = document.querySelector('.evidence');
  link.href = url;
  link.firstChild.textContent = 'Open live network ';
} else {
  label('fresh', 'Loading network results…');
  $('retry').onclick = refresh;
  refresh();
  setInterval(refresh, 60000);
}
