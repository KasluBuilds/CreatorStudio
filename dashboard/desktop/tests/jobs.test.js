'use strict';
// Productions tab: explicit states, honest texts, hostile files, rendering as text only, read-only. All data here is invented;
// orchestrator/tests/test_dashboard_app.py feeds the same code a snapshot made from real (temporary) projects.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const jobs = require('../src/jobs');
const orbitFile = require('../src/orbit-file');

const NOW = Date.parse('2026-12-25T10:00:00Z');
const at = (s) => new Date(NOW - s * 1000).toISOString();
const job = (more = {}) => ({ slug: 'film', title: 'Film', status: 'running', reason: 'a run holds it', updated_at: at(5), current_stage: 'understand', progress: { done: 1, total: 11, unit: 'stages' },
  stages: [{ id: 'ingest', title: 'Intake', status: 'completed', started_at: at(300), duration_s: 61, attempts: 2, failures: 1 }, { id: 'understand', title: 'Understand', status: 'in_progress', started_at: at(100), duration_s: 100, attempts: 1, failures: 0 },
    { id: 'research', title: 'Research', status: 'pending', started_at: null, duration_s: null, attempts: 0, failures: 0 }],
  operation: { what: 'recognise speech', since: at(90) }, attempts: 3, retries: 1, questions: [], approvals: [], failed: [], next: [], outputs: [], quality: [], warnings: [], history: [], log: [], costs: null, ...more });
const snap = (list = [job()], more = {}) => ({ schema_version: 1, product: 'CreatorStudio jobs', read_only: true, generated_at: at(10), thresholds: { live_after_seconds: 60, stale_after_seconds: 900 }, jobs: list, notes: [], ...more });
const only = (more) => jobs.evaluate(snap([job(more)]), NOW).jobs[0];

function render(view, slug) {
  class FakeNode { constructor(tag, text) { this.tag = tag; this.text = text; this.children = []; this.attrs = {}; this.handlers = {}; }
    appendChild(c) { this.children.push(c); return c; } setAttribute(k, v) { this.attrs[k] = v; } addEventListener(k, f) { this.handlers[k] = f; } }
  const saved = { Node: global.Node, document: global.document, window: global.window };
  global.Node = FakeNode;
  global.document = { createElement: (t) => new FakeNode(t), createElementNS: (_n, t) => new FakeNode(t), createTextNode: (t) => new FakeNode('#text', String(t)) };
  global.window = { Dashboard: {}, dashboard: {} };
  try {
    for (const f of ['../ui/dom.js', '../ui/views.js', '../ui/jobs-view.js']) { delete require.cache[require.resolve(f)]; require(f); }
    const nodes = []; const out = []; const walk = (n) => { nodes.push(n); if (n.tag === '#text') out.push(n.text); n.children.forEach(walk); };
    walk(global.window.Dashboard.views.renderJobs(view, slug));
    return { nodes, text: out.join(' ') };
  } finally { for (const k of Object.keys(saved)) if (saved[k] === undefined) delete global[k]; else global[k] = saved[k]; }
}

test('jobs: no file, a missing file, an unreadable file and a wrong file are explicit states without any job', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'jobs-'));
  try {
    const put = (name, t) => { fs.writeFileSync(path.join(dir, name), t); return path.join(dir, name); };
    const cases = [[null, 'unconfigured'], [path.join(dir, 'none.json'), 'offline'], [put('bad.json', '{ "jobs": ['), 'invalid'], [put('other.json', '{"jobs": []}'), 'invalid'], [put('null.json', 'null'), 'invalid'], [dir, 'invalid'],
      [put('orbit.json', JSON.stringify({ schema_version: 1, product: 'Orbit', read_only: true, generated_at: at(1), jobs: [] })), 'invalid'], [put('undated.json', JSON.stringify(snap([], { generated_at: 'yesterday' }))), 'invalid'], [put('shape.json', JSON.stringify(snap({ a: 1 }))), 'invalid']];
    for (const [file, state] of cases) {
      const v = jobs.fromLoad(orbitFile.load(file, orbitFile.JOBS_MAX_BYTES), NOW);
      assert.equal(v.state, state, String(file));
      assert.deepEqual(v.jobs, []);
      const r = render(v);
      assert.equal(r.nodes.find((n) => n.attrs.id === 'jobs-state').attrs['data-jobs-state'], state);
      assert.doesNotMatch(r.text, /lists no production/);           // that sentence is only for a file that could be read
    }
    assert.equal(orbitFile.load(put('big.json', ' '.repeat(100)), 50).status, 'error');
    orbitFile.saveSetting(dir, 'a.json', orbitFile.JOBS_SETTING_FILE);
    assert.equal(orbitFile.loadSetting(dir, orbitFile.JOBS_SETTING_FILE), 'a.json');
    assert.equal(orbitFile.loadSetting(dir), null);                 // Orbit's own choice is separate
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('jobs: the age decides between live, cached and stale; an old file never claims that a job is running', () => {
  const v = (age) => jobs.evaluate(snap([job()], { generated_at: at(age) }), NOW);
  assert.deepEqual([v(10), v(300), v(5000), v(-3600)].map((x) => x.state), ['live', 'cached', 'stale', 'stale']);
  assert.equal(v(10).jobs[0].statusText, 'Running');
  assert.equal(v(300).jobs[0].statusText, 'Was running 5 min ago');
  assert.match(v(-3600).generatedAtText, /clock is wrong/);
  assert.match(render(v(5000)).text, /Stale .*Do not rely on it/);
  assert.match(render(jobs.evaluate(snap([]), NOW)).text, /lists no production/);
});

test('jobs: list and detail show stages, question with its command, files, quality, log and history', () => {
  const v = jobs.evaluate(snap([job({ status: 'waiting', questions: [{ stage: 'understand', code: 'SPEAKER_UNKNOWN', message: 'who speaks?', next: 'python -B -m production attribute film' }], next: ['python -B -m production run film'],
    approvals: [{ stage: 'resolve_assembly', what: 'check the timeline', next: 'resolve-op' }], failed: [{ stage: 'research', message: 'it broke' }],
    outputs: [{ path: 'a.mp4', exists: true, size: 2500000, deliverable: true }, { path: 'b.json', exists: false, size: 5 }, { path: 'c.json', exists: true, size: 5, changed: true }], outputs_left_out: 7,
    quality: [{ what: 'long form', verdict: 'pass', issues: {}, for_a_person: 6, current: true }, { what: 'review copy', verdict: 'pass', issues: { warning: 2 }, current: false }],
    warnings: ['look here'], history: [{ at: at(9), stage: 'ingest', event: 'completed' }], log: [{ at: at(9), level: 'INFO', kind: 'stage.completed', message: 'done' }] }), job({ slug: 'b', title: 'Second' })], { notes: ['a note'] }), NOW);
  const l = render(v);
  assert.deepEqual(l.nodes.filter((n) => n.attrs['data-job']).map((n) => n.attrs['data-job']), ['film', 'b']);
  assert.match(l.text, /Waiting for a person/);
  assert.match(l.text, /1 of 11 stages/);
  assert.match(l.text, /a note/);
  const d = render(v, 'film').text;
  for (const want of ['SPEAKER_UNKNOWN at understand', 'who speaks?', 'production attribute film', 'production run film', 'check the timeline', 'it broke', '2.50 MB', 'missing', 'size has changed', '7 more', 'only a person can judge', 'earlier attempt', '2 warning',
    'look here', 'stage.completed', 'counts stages, not time', '61 s', '2 min so far', '2, 1 failed', 'Not finished: recognise speech', '1 of 3 stage attempts', 'No costs were recorded']) assert.ok(d.includes(want), want);
  assert.deepEqual(v.jobs[0].quality.map((q) => q.pass), [true, false]);            // an old verdict is no pass
  assert.match(render(v, 'gone').text, /does not list this production any more/);
});

test('jobs: estimate and charge stay two figures, unknown is not zero, currencies are not added', () => {
  const summary = { calls: 4, retries: 1, retry_share: 0.25, fallbacks: 0, failed: 0, local_runs: 2, wall_s: 7200, estimated: { EUR: 1.5, USD: 0.000123 }, estimated_local: {}, charged: { USD: 0.2 },
    tokens: { input_tokens: { known: 10, unknown_in: 1 }, output_tokens: { known: null, unknown_in: 4 } }, unknown: [{ what: 'acme/fast', why: 'no price in the list', entries: 1 }] };
  const rows = Object.fromEntries(only({ costs: { entries: 6, damaged_lines: 1, summary, reason: '' } }).costs.rows);
  assert.equal(rows['Estimate, from your price list'], 'at least 1.50 EUR + 0.000123 USD');
  assert.equal(rows['Charged, as reported by providers'], '0.2 USD');
  assert.equal(rows['Retried calls'], '1 (25%)');
  assert.equal(rows['output tokens'], 'unknown');
  assert.equal(rows['Damaged lines, not counted'], '1');
  const none = Object.fromEntries(only({ costs: { entries: 1, summary: { ...summary, estimated: {}, charged: {} } } }).costs.rows);
  assert.equal(none['Estimate, from your price list'], 'unknown');
  assert.equal(none['Charged, as reported by providers'], 'nothing reported');
  const plain = only({ costs: { entries: 2, damaged_lines: 0, summary: null, reason: 'not installed here' } }).costs;
  assert.deepEqual([plain.rows, plain.note], [[['Entries', '2']], 'not installed here']);
  assert.match(render(jobs.evaluate(snap([job({ costs: { entries: 6, summary } })]), NOW), 'film').text, /Do not add them.*no price in the list/);
});

test('jobs: a damaged project is listed with its reason and opens', () => {
  const v = jobs.evaluate(snap([{ slug: 'x', title: 'x', status: 'damaged', reason: 'not valid JSON', updated_at: null, next: ['python -m creator_state recover x'], checkpoint: null }]), NOW);
  assert.match(render(v).text, /Damaged.*not valid JSON/);
  const d = render(v, 'x').text;
  assert.match(d, /recover x/);
  assert.doesNotMatch(d, /None recorded|No finished result/);       // nothing is known, so nothing is called empty
});

test('jobs: hostile content stays text and malformed values never throw', () => {
  const evil = '<img src=x onerror=alert(1)>';
  const r = render(jobs.evaluate(snap([job({ slug: 'a"/><b', title: evil, warnings: [evil], next: [evil], reason: evil })]), NOW), 'a"/><b');
  assert.ok(r.nodes.some((n) => n.tag === '#text' && n.text === evil));
  const tags = new Set(r.nodes.map((n) => n.tag));
  assert.ok(!tags.has('img') && !tags.has('script'));
  assert.ok(r.nodes.every((n) => Object.keys(n.attrs).every((k) => !k.startsWith('on')) && (!n.attrs.href || n.attrs.href.startsWith('#/'))));
  for (const junk of [null, 7, 'x', [], [null, 5, 'y', []], { a: 1 }, { toString: 1 }, NaN, -1, '__proto__', 'constructor']) {
    const all = Object.fromEntries(Object.keys(job()).map((k) => [k, junk]));
    for (const one of [all, ...Object.keys(all).map((k) => job({ [k]: junk })), job({ stages: [{ status: junk, duration_s: junk, attempts: junk, title: junk }], outputs: [{ path: junk, size: junk }], quality: [{ issues: junk, verdict: junk, for_a_person: junk }], log: [{ message: junk }],
      costs: { entries: junk, summary: { estimated: junk, charged: { EUR: junk }, tokens: { t: junk }, unknown: junk, calls: junk, wall_s: junk }, reason: junk } })]) {
      const v = jobs.evaluate(snap([one]), NOW);
      render(v);
      const text = render(v, v.jobs[0].slug || undefined).text;
      assert.ok(!/undefined|NaN|\[object/.test(text), `${JSON.stringify(junk)}: ${/.{30}(undefined|NaN|\[object).{10}/.exec(text)}`);
    }
  }
  assert.equal(jobs.evaluate(snap([null, 'x', job()]), NOW).notes[0], '2 entries of the file are not usable and are not shown');
  assert.equal(only({ status: 'splendid' }).statusText, 'Unknown status');
  assert.ok(only({ title: 'x'.repeat(5000) }).title.length <= 200);
});

test('jobs: the tab is wired read-only and holds no example data', () => {
  const read = (p) => fs.readFileSync(path.join(__dirname, '..', p), 'utf8');
  const strip = (s) => s.replace(/\/\/.*$/gm, '');
  const model = strip(read('src/jobs.js')); const view = strip(read('ui/jobs-view.js')); const main = strip(read('main.js'));
  assert.deepEqual([...model.matchAll(/require\('([^']+)'\)/g)].map((m) => m[1]), ['./orbit']);
  assert.ok(!/innerHTML|outerHTML|insertAdjacentHTML|document\.write|fetch\(|XMLHttpRequest|WebSocket/.test(view));
  const handlers = main.slice(main.indexOf("'jobs:reload'"), main.indexOf("'link:open'"));
  assert.ok(handlers.length > 100 && !/writeFile|exec|spawn|fetch\(|net\./.test(handlers));
  assert.deepEqual([...read('preload.js').matchAll(/jobs[A-Za-z]*: \(\) => ipcRenderer\.invoke\('([a-z:]+)'\)/g)].map((m) => m[1]).sort(), ['jobs:reload', 'jobs:select']);
  assert.match(read('ui/index.html'), /views\.js"><\/script>\s*<script src="jobs-view\.js">/);
  assert.match(read('ui/app.js'), /\['jobs', 'Productions', '#\/jobs'\]/);
});
