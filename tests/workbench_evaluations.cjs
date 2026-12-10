const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync(process.argv[2], 'utf8').replace(/\r\n/g, '\n');
const source = html.match(/<script\b[^>]*>([\s\S]*?)<\/script>/i)[1];
const listeners = {}, pending = [];
const elements = new Map();
const document = {
  querySelector: key => {
    if (!elements.has(key)) elements.set(key, {addEventListener() {}, classList: {toggle() {}},
      textContent: '', innerHTML: '', close() {}, showModal() {}});
    return elements.get(key);
  },
  querySelectorAll: () => [],
  addEventListener: (name, fn) => { listeners[name] = fn; }
};
const sandbox = {document, console, location: {protocol: 'http:', hostname: '127.0.0.1'},
  URLSearchParams, setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0,
  localStorage: {getItem: () => null, setItem() {}},
  fetch: (url) => new Promise(resolve => pending.push({url, resolve}))};
vm.createContext(sandbox);
// Load the real handlers, without launching unrelated startup polling.
vm.runInContext(source.split('render();\nif(localAgent){')[0], sandbox);
const run = expression => vm.runInContext(expression, sandbox);
const click = dataset => listeners.click({target: {closest: () => ({dataset})}});
const change = (dataset, value) => listeners.change({target: {dataset, value}});
const tick = () => new Promise(resolve => setImmediate(resolve));
function reply(request, values = {}) {
  const url = new URL(request.url, 'http://127.0.0.1');
  const kind = url.searchParams.get('kind');
  const page = Number(url.searchParams.get('page'));
  const page_size = Number(url.searchParams.get('page_size'));
  const total = 45;
  request.resolve({ok: true, headers: {get: () => 'application/json'}, json: async () => ({
    kind, page, page_size, total, total_pages: Math.ceil(total / page_size),
    sort: url.searchParams.get('sort'), direction: url.searchParams.get('direction'),
    rows: [{alpha_id: kind + '-' + page, metrics: {sharpe: 2}, evidence_refs: {},
      updated_at: '2026-12-10T02:00:00Z', failures: ['<script>alert(1)</script>']}], ...values
  })});
}

(async () => {
  click({view: 'audit'});
  assert.equal(pending.length, 2, 'entering audit loads both independent lists');
  assert.match(pending[0].url, /\/api\/evaluations\?/);
  for (const request of pending.splice(0)) reply(request);
  await tick();
  let rendered = run('audit()');
  assert.match(rendered, /共 45 条/);
  assert.match(rendered, /&lt;script&gt;/, 'record text stays escaped');
  assert.doesNotMatch(rendered, /<script>alert/);
  assert.match(rendered, /data-evaluation-page="candidate"/);
  assert.match(rendered, /data-evaluation-page="preferred"/);

  click({act: 'evaluation-next', id: 'candidate'});
  assert.equal(pending.length, 1);
  assert.match(pending[0].url, /page=2/);
  reply(pending.shift());
  await tick();
  assert.equal(run('evaluationLists.candidate.page'), 2);
  assert.equal(run('evaluationLists.preferred.page'), 1);

  change({evaluationSort: 'candidate'}, 'sharpe');
  assert.match(pending[0].url, /page=1/);
  assert.match(pending[0].url, /sort=sharpe/);
  reply(pending.shift());
  await tick();
  click({act: 'evaluation-direction', id: 'candidate'});
  assert.match(pending[0].url, /direction=asc/);
  reply(pending.shift());
  await tick();

  change({evaluationSize: 'preferred'}, '50');
  assert.match(pending[0].url, /page_size=50/);
  reply(pending.shift(), {total_pages: 1});
  await tick();
  assert.equal(run('evaluationLists.candidate.pageSize'), 20);
  assert.equal(run('evaluationLists.preferred.pageSize'), 50);
  change({evaluationPage: 'candidate'}, '999');
  assert.match(pending[0].url, /page=3/);
  reply(pending.shift());
  await tick();
  assert.equal(run('evaluationLists.candidate.page'), 3);
  const current = run('evaluationLists.candidate.page');
  change({evaluationPage: 'candidate'}, 'garbage');
  assert.equal(pending.length, 0);
  assert.equal(run('evaluationLists.candidate.page'), current);

  const first = run('refreshEvaluationList("candidate")');
  const older = pending.shift();
  const second = run('refreshEvaluationList("candidate")');
  const newer = pending.shift();
  reply(newer, {page: 1, total: 1, total_pages: 1, rows: [{alpha_id: 'latest'}]});
  await second;
  reply(older, {rows: [{alpha_id: 'stale'}]});
  await first;
  assert.equal(run('evaluationLists.candidate.result.rows[0].alpha_id'), 'latest');
  assert.equal(run('evaluationLists.candidate.page'), 1, 'accept server clamping after deletions');
  rendered = run('audit()');
  assert.match(rendered, /data-act="evaluation-next" data-id="candidate" disabled/);

  const failure = run('refreshEvaluationList("candidate")');
  pending.shift().resolve({ok: false});
  await failure;
  assert.match(run('audit()'), /审核记录暂不可读取/);
  assert.equal(run('evaluationLists.candidate.result'), null, 'error does not masquerade as a fresh page');
  const retry = run('refreshEvaluationList("candidate")');
  reply(pending.shift(), {page: 1, total: 0, total_pages: 1, rows: []});
  await retry;
  assert.match(run('audit()'), /共 0 条/);
  assert.match(run('audit()'), /当前没有 Agent Candidate 审核记录/);
  const refresh = run('refreshAgent()');
  assert.equal(pending.length, 1);
  pending.shift().resolve({ok: true, headers: {get: () => 'application/json'}, json: async () => ({})});
  await refresh;
  assert.equal(pending.length, 2, 'Agent refresh updates both audit lists');
  assert.match(pending[0].url, /sort=sharpe/);
  assert.match(pending[0].url, /direction=asc/);
  assert.match(pending[1].url, /page_size=50/);
  for (const request of pending.splice(0)) reply(request);
  await tick();
  console.log('evaluation UI interactions passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
