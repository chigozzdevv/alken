'use strict';

const $ = id => document.getElementById(id);
const markets = {
  caiso: 'California · CAISO', miso: 'Midwest · MISO', ieso: 'Ontario · IESO',
  gb: 'Great Britain · GB', nem: 'East Australia · NEM', wem: 'West Australia · WEM',
};
const roles = {
  v1: 'Validator 1', v2: 'Validator 2', m1: 'Baseline', m2: 'Forecast',
  m3: 'Copier', m4: 'Clone', m5: 'Late reveal',
  m6: 'Statistical', m7: 'ML forecast', m8: 'Risk-aware',
};
const fmt = (n, decimals = 2) => n.toLocaleString('en-US', {
  minimumFractionDigits: decimals, maximumFractionDigits: decimals,
});
const dayLabel = day => new Date(day + 'T12:00:00Z').toLocaleDateString('en-GB', {
  day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC',
});
const label = (id, value) => { $(id).textContent = value; };
let live;
let linkedCase = new URLSearchParams(location.search).get('scenario');
let roundChoice = '';
let product = 'day-ahead';

async function readFile(file) {
  const response = await fetch(file, {cache:'no-store'});
  if (!response.ok) throw Error('Could not read ' + file);
  return response.json();
}

function item(parent, tag, content) {
  const node = document.createElement(tag);
  node.textContent = content;
  parent.append(node);
  return node;
}

function assetLabel({ asset, template }) {
  if (template === 'storage') return 'Battery · ' + asset.power_mw + ' MW / ' + asset.energy_mwh + ' MWh';
  if (template === 'producer') {
    return asset.plant + ' · ' + asset.capacity_mw + ' MW + ' + asset.battery.energy_mwh + ' MWh battery';
  }
  const names = { factory: 'Factory', 'crypto-miner': 'Mining load', 'data-center': 'Data center' };
  return (names[asset.profile] || 'Flexible load') + ' · ' + asset.max_mw + ' MW';
}

function showCase(entry) {
  const title = item($('cases'), 'div', '');
  title.className = 'case-title';
  item(title, 'strong', assetLabel(entry));
  if (linkedCase === entry.id) {
    linkedCase = null;
    requestAnimationFrame(() => title.scrollIntoView({ block: 'center' }));
  }
  const check = new Date(entry.checkpoint);
  if (!entry.result) {
    const pending = check.getTime() <= live.blockTime * 1000;
    item(title, 'span', pending ? 'Awaiting both validators' : 'Scoring due ' +
      check.toLocaleString('en-GB', { day:'numeric', month:'short', hour:'2-digit', minute:'2-digit', timeZone:'UTC' }) + ' UTC');
    return;
  }
  item(title, 'span', 'Both validators agreed').className = 'confirmed';
  const row = item($('cases'), 'div', '');
  row.className = 'case-values';
  const { baseline, hindsight, profits, certificate } = entry.result;
  const show = (name, value) => {
    const field = item(row, 'span', name);
    item(field, 'b', fmt(Number(value)) + ' ' + entry.currency);
  };
  show('Benchmark', baseline);
  show('Best possible', hindsight);
  for (const [uid, value] of Object.entries(profits)) {
    const miner = live.participants.find(p => String(p.uid) === uid);
    show(roles[miner?.node] || 'UID ' + uid, value);
  }
  item(row, 'span', 'Certificate ' + certificate).className = 'code';
}

function renderCases() {
  const groups = new Map();
  for (const entry of live.evaluations || []) {
    const group = entry.id.slice(0, entry.id.lastIndexOf('/'));
    if (entry.id === linkedCase) roundChoice = group;
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(entry);
  }
  $('evaluations').hidden = !groups.size;
  if (!groups.size) return;
  const order = Array.from(groups.keys()).reverse();
  const selector = $('round');
  if (selector.length !== order.length || selector.options[0]?.value !== order[0]) {
    selector.replaceChildren(...order.map(id => {
      const [day, product, market] = id.split('/');
      return new Option(dayLabel(day) + ' · ' + market.toUpperCase() + ' · ' + product.slice(0, -2), id);
    }));
  }
  const scored = order.find(id => groups.get(id).some(c => c.result));
  selector.value = groups.has(roundChoice) ? roundChoice : scored || order[0];
  const cases = groups.get(selector.value);
  const count = cases.filter(entry => entry.result).length;
  label('origin', 'Public benchmark assets generated from finalized block ' +
    fmt(cases[0].seedBlock, 0) + '. ' + count + ' of ' + cases.length +
    ' evaluations certified. Profit is shown only when both validators agree.');
  $('cases').replaceChildren();
  cases.forEach(showCase);
}

$('round').onchange = event => {
  roundChoice = event.target.value;
  renderCases();
};

function showActivity({ activity, scores, participants, weights }, minerCount) {
  const date = value => new Date(value).toLocaleString('en-GB', {
    day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'UTC',
  }) + ' UTC';
  $('activity').hidden = !activity;
  if (!activity) return;
  const { open, nextSeed, revealing, revealEnds } = activity;
  const lines = [];
  if (revealing.length) lines.push('Reveal window closes ' + date(revealEnds) + '.');
  if (open) {
    const markets = open.markets.join(', ').toUpperCase();
    const count = open.blocks === null ? 'Commitment count unavailable' :
      Object.keys(open.blocks).length + ' of ' + minerCount + ' miners committed';
    const products = [...new Set(open.rounds.map(id => id.split('/')[1].slice(0, -2)))];
    label('window', markets + ' · ' + products.join(' and ') + ' · ' + count);
    lines.push('Commitments close ' + date(open.deadline) + '.');
  } else {
    label('window', nextSeed ? 'Waiting for the first round' :
      revealing.length ? 'Miners are revealing their schedules' : 'Commitment windows closed');
  }
  if (nextSeed) lines.push('Next round opens ' + date(nextSeed) + '.');
  label('deadline', lines.join(' '));
  const due = scores?.due === 0 ? 'No scores are due yet.' : scores ? scores.due + ' scenarios due.' : '';
  label('scoring', due + (scores?.nextCheckpoint ? ' Next scoring checkpoint ' + date(scores.nextCheckpoint) + '.' : ''));
  const voters = participants.filter(p => p.role === 'validator' && p.permit);
  const owner = participants.find(p => p.node === 'v1').uid;
  const active = Object.values(weights).flatMap(matrix => voters.map(v => matrix[v.uid]))
    .filter(row => row && Object.values(row).some(weight => weight > 0));
  const fallback = active.length === 4 && active.every(row => row[owner] === 1);
  label('weightStatus', active.length + ' of 4 validator weight rows active.' +
    (fallback ? ' Both mechanisms currently assign all weight to the subnet owner.' : ''));
}

function renderStandings() {
  const info = live?.leaderboard?.[product];
  $('board').hidden = !info?.total;
  if (!info) return label('standing', 'Waiting for both validator reports and registration records.');
  if (!info.total) return label('standing', 'No certified ' + product + ' results yet.');
  const count = info.rows.filter(p => p.eligible).length;
  label('standing', info.opportunities + ' of ' + info.total + ' cases had room to beat the benchmark. ' +
    (count === 1 ? 'One miner qualifies for ranking.' :
      count ? count + ' miners qualify for ranking.' : 'No miner has qualified for ranking yet.'));
  $('ranking').replaceChildren();
  let place;
  for (const [i, p] of info.rows.entries()) {
    const row = item($('ranking'),'tr','');
    const worker = live.participants.find(v => v.uid === p.uid);
    if (p.eligible && info.rows[i-1]?.score !== p.score) place = i+1;
    const name = item(row,'th','');
    name.scope = 'row';
    if (p.eligible) item(name,'b','#' + place);
    item(name,'strong',roles[worker?.node] || 'Miner');
    item(name,'small','UID ' + p.uid);
    const cells = [
      [p.due ? p.valid + ' / ' + p.due : '—', 'Accepted'],
      [p.valid ? p.wins + ' / ' + p.valid : '—', 'Beat benchmark'],
      [p.days, 'Active days'],
      [p.score === null ? '—' : fmt(p.score,4), 'Score'],
      [p.eligible ? 'Eligible' : p.valid || !p.due ? 'Pending' : 'No valid plans', 'Eligibility'],
    ];
    for (const [value, heading] of cells) {
      const cell = item(row,'td',value);
      cell.dataset.label = heading;
    }
    if (p.eligible) row.lastChild.className = 'confirmed';
  }
  $('groups').replaceChildren();
  for (const [group, n] of Object.entries(info.groups)) {
    const [code,kind] = group.split('/');
    const tag = code.toUpperCase() + ' · ' + ({storage:'Batteries',consumer:'Loads',producer:'Plants'})[kind];
    const box = item($('groups'),'div','');
    item(box,'span',tag);
    item(box,'b',n + ' / 10');
    const bar = item(box,'progress','');
    bar.max = 10;
    bar.value = Math.min(n,10);
    bar.setAttribute('aria-label',tag + ' cases with room for improvement');
  }
}

for (const button of document.querySelectorAll('[data-product]')) {
  button.addEventListener('click', () => {
    product = button.dataset.product;
    for (const control of document.querySelectorAll('[data-product]')) {
      control.setAttribute('aria-pressed',String(control === button));
    }
    renderStandings();
  });
}

function renderNetwork() {
  const now = Date.now() / 1000;
  if (!live) {
    label('period', 'The chain snapshot is unavailable. Retrying in one minute.');
    return;
  }
  const { participants, scores, firstEmission, height, split, blockTime } = live;
  const stale = now - blockTime > 210 || now - live.updated > 180;
  $('block').classList.toggle('fresh', !stale);
  label('block', stale ? 'Last block ' + fmt(height,0) : 'Testnet · #' + fmt(height,0));
  const when = new Date(blockTime * 1000).toUTCString();
  label('fresh', stale ? 'Delayed data. Last finalized block observed on ' + when : '');
  const firstRender = $('network').hidden;
  $('network').hidden = false;
  label('period', live.rounds + ' rounds for operating days ' + dayLabel(live.firstDay) + ' to ' + dayLabel(live.lastDay) + '.');
  const miners = participants.filter(v => v.role !== 'validator' && v.uid !== null);
  showActivity(live, miners.length);
  renderStandings();
  renderCases();
  $('totals').replaceChildren();
  const metrics = [
    ['Validator permits', participants.filter(v => v.role === 'validator' && v.permit).length + ' / 2'],
    ['Registered miners', miners.length],
    ['DA / RT split', split.map(x => fmt(x * 100,0) + '%').join(' / ')],
    ['Agreed / due', scores ? scores.matched + ' / ' + scores.due : 'Unavailable'],
  ];
  for (const [title,value] of metrics) {
    const col = item($('totals'),'div','');
    item(col, 'dt', title);
    item(col, 'dd', value);
  }
  $('members').replaceChildren();
  for (const person of participants) {
    const row = item($('members'),'tr','');
    const old = now - person.heartbeat > 240 && person.phase !== 'finished';
    item(row,'td',person.uid ?? '—');
    item(row,'td',roles[person.node]);
    const phase = item(row,'td', old ? 'unconfirmed' : person.phase);
    if (old || person.phase === 'retrying') phase.className = 'alert';
    item(row,'td',person.permit ? 'Granted' : person.role === 'validator' ? 'Pending' : '—');
    const commit = live.activity?.open?.blocks?.[person.uid];
    item(row,'td',commit ? fmt(commit,0) : '—');
    item(row,'td',person.incentive === null ? '—' : fmt(person.incentive * 100,3) + '%');
    item(row,'td',person.alphaRao === null ? '—' : fmt(person.alphaRao / 1e9,9));
    const key = person.hotkey;
    item(row,'td',key.slice(0,7) + '…' + key.slice(-5)).title = key;
    Array.from(row.cells).forEach((cell, i) => {
      cell.dataset.label = row.closest('table').tHead.rows[0].cells[i].textContent;
    });
  }
  const active = firstEmission && height >= firstEmission;
  label('activation', (active ? 'Emissions enabled at block ' + fmt(firstEmission,0) + '.' : 'Emissions pending.') + ' Finalized block observed on ' + when + '.');
  const credits = Object.entries(live.credits || {});
  label('credit', credits.length ? credits.map(([key, credit]) => {
    const miner = miners.find(p => p.hotkey === key);
    return (roles[miner?.node] || key.slice(0,8)) + ' stake grew by ' +
      fmt((credit.afterRao - credit.beforeRao) / 1e9, 9) + ' test alpha by block ' +
      fmt(credit.block,0) + ' with positive incentives and weight from both validators.';
  }).join(' ') : 'No miner credit confirmed for this trial yet.');
  $('progress').replaceChildren();
  if (scores) for (const name of Object.keys(markets)) {
    const cell = item($('progress'),'div',name.toUpperCase());
    item(cell,'strong',String(scores.markets[name]));
  }
  label('agreement', scores ? 'Target of ' + Math.ceil(scores.expected * .95) + ' matching scores across the trial. ' +
    scores.disagreements + ' conflicting results so far.' : 'Waiting for both journals.');
  if (firstRender && location.hash === '#leaderboard') $('leaderboard').scrollIntoView();
}

async function refresh() {
  try {
    live = await readFile($('block').href);
  } catch {
    $('block').classList.remove('fresh');
  }
  renderNetwork();
}
if (location.protocol === 'file:') {
  const url = 'https://alken.144-91-113-54.sslip.io/';
  label('period', 'Open the hosted testnet for finalized chain data.');
  document.querySelectorAll('a[href="status.json"]').forEach(a => { a.href = url + 'status.json'; });
  const link = document.querySelector('.evidence');
  link.href = url;
  link.firstChild.textContent = 'Open live testnet ';
} else {
  refresh();
  setInterval(refresh, 60000);
}
