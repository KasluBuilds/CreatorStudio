'use strict';
// Orbit operation views (lane L2 of wave w05): next actions, waiting, blocked, idle reason, warnings, supervisor health, handoff and
// per-worker context pressure, rendered from hand-made synthetic snapshots that follow the shape lane L1 adds to snapshot.py.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const orbit = require('../src/orbit');

const FIXTURE = path.join(__dirname, 'fixtures', 'orbit', 'snapshot.json');
const raw = () => JSON.parse(fs.readFileSync(FIXTURE, 'utf8'));
const GEN = Date.parse(raw().generated_at);
const sec = (n) => GEN + n * 1000;
const section = (v, id) => v.sections.find((s) => s.id === id);
const row = (v, id, name) => section(v, id).rows.find((r) => r.name === name);
const items = (v, id) => section(v, id).items.map((i) => i.text);

const ev = (value, extra = {}) => ({ label: 'OBSERVED', value, timestamp: raw().generated_at, source: 'synthetic', freshness: 'live', age_seconds: 0, ...extra });
const unav = (reason) => ({ label: 'UNAVAILABLE', value: null, timestamp: raw().generated_at, source: 'synthetic', freshness: 'offline', reason });

const withOperation = () => {
  const r = raw();
  r.operation = {
    actionable: [{ id: 'T-1', kind: 'review', priority: 1, summary: 'review lane L2', inspect: 'git log' }, { id: 'T-2', kind: 'merge', priority: 2, summary: 'merge lane L1', inspect: 'wave status' }],
    others_waiting: [{ id: 'T-3', kind: 'worker', priority: 3, summary: 'worker is running', inspect: 'worker status' }],
    blocked: [{ id: 'T-4', kind: 'task', summary: 'restart budget used up' }],
    idle_reason: ev('lanes are still being worked on'), warnings: ['registry is older than the handoff'], fingerprint: 'abcdef0123456789abcdef',
  };
  r.supervisor_health = { lock_alive: ev(true), last_tick_at: ev('2026-11-18T11:59:50+00:00'), last_event_kind: ev('tick') };
  r.handoff = { latest_id: ev('H-1'), verified: ev(true), created_at: ev('2026-11-18T11:00:00+00:00') };
  for (const w of r.workers) w.context_pressure = { tokens: ev(1200), window: ev(200000), ratio: ev(0.006), level: ev('low') };
  return r;
};

test('orbit operation: actions render ordered, waiting and blocked separately, with idle reason and warnings', () => {
  const v = orbit.evaluate(withOperation(), sec(5));
  assert.equal(section(v, 'operation_actionable').title, 'Next actions for Main');
  const act = items(v, 'operation_actionable');
  assert.match(act[0], /^1\. T-1 \[review\] priority 1 review lane L2/);
  assert.match(act[1], /^2\. T-2/);
  assert.equal(section(v, 'operation_actionable').items[0].inspect, 'git log');
  assert.equal(section(v, 'operation_waiting').title, 'Waiting on others');
  assert.match(items(v, 'operation_waiting')[0], /T-3/);
  assert.match(items(v, 'operation_blocked')[0], /^BLOCKED T-4/);
  const idle = row(v, 'operation_idle', 'idle reason');
  assert.equal(idle.text, 'lanes are still being worked on');
  assert.equal(idle.quality, 'live');
  assert.match(items(v, 'operation_idle')[0], /^warning: registry is older/);
  assert.match(section(v, 'operation_idle').note, /abcdef0123456789/);
});

test('orbit operation: supervisor health and handoff keep their data-quality badge', () => {
  const r = withOperation();
  r.supervisor_health.last_tick_at = ev('x', { freshness: 'cached', timestamp: new Date(GEN - 400 * 1000).toISOString() });
  r.handoff.verified = unav('handoff file not found');
  const v = orbit.evaluate(r, sec(5));
  assert.equal(row(v, 'supervisor_health', 'lock alive').quality, 'live');
  assert.equal(row(v, 'supervisor_health', 'last tick at').quality, 'cached');
  assert.equal(row(v, 'supervisor_health', 'last event kind').text, 'tick');
  assert.equal(row(v, 'handoff', 'handoff latest id').text, 'H-1');
  const ver = row(v, 'handoff', 'handoff verified');
  assert.equal(ver.quality, 'unavailable');
  assert.equal(ver.reason, 'handoff file not found');
  for (const id of ['operation_idle', 'supervisor_health', 'handoff']) for (const x of section(v, id).rows) assert.ok(['live', 'cached', 'stale', 'estimated', 'unavailable'].includes(x.quality));
});

test('orbit operation: a missing section renders as unavailable with a reason, never as an empty success', () => {
  const v = orbit.evaluate(raw(), sec(5));                 // the older fixture has none of the new sections
  for (const [id, title] of [['operation_actionable', 'Next actions for Main'], ['operation_waiting', 'Waiting on others'], ['operation_blocked', 'Blocked'],
    ['operation_idle', 'Idle reason and warnings'], ['supervisor_health', 'Supervisor health'], ['handoff', 'Handoff']]) {
    const s = section(v, id);
    assert.equal(s.title, title);
    assert.equal(s.unavailable, true);
    assert.equal(s.items.length, 0);
    assert.equal(s.rows[0].label, 'UNAVAILABLE');
    assert.equal(s.rows[0].quality, 'unavailable');
    assert.ok(s.rows[0].reason.length > 10);
    assert.equal(s.freshness, 'offline');
  }
  assert.match(section(v, 'operation_actionable').rows[0].reason, /no operation section/);
  const r = withOperation(); r.operation = 'broken'; delete r.handoff;
  const w = orbit.evaluate(r, sec(5));
  assert.equal(section(w, 'operation_blocked').unavailable, true);
  assert.equal(section(w, 'handoff').unavailable, true);
  assert.ok(!section(w, 'supervisor_health').unavailable);
});

test('orbit operation: an empty but present operation section says so explicitly', () => {
  const r = withOperation(); r.operation.actionable = []; r.operation.blocked = []; r.operation.others_waiting = [];
  const v = orbit.evaluate(r, sec(5));
  assert.ok(!section(v, 'operation_actionable').unavailable);
  assert.match(section(v, 'operation_actionable').empty, /Nothing is actionable/);
  assert.match(row(v, 'operation_idle', 'idle reason').text, /lanes/);
});

test('orbit operation: a registered-only worker is never active, and a blocked task is never running', () => {
  const r = withOperation();
  const base = r.workers[0];
  r.workers = [{ ...base, worker_id: 'w-a', task_id: 'T-A', status: ev('ASSIGNED') }, { ...base, worker_id: 'w-b', task_id: 'T-B', status: ev('BLOCKED') },
    { ...base, worker_id: 'w-c', task_id: 'T-C', status: ev('RUNNING') }, { ...base, worker_id: 'w-d', task_id: 'T-D', status: unav('no registry') }];
  r.tasks = [{ task_id: 'T-A', workers: ['w-a'], results: [] }, { task_id: 'T-B', workers: ['w-b'], results: [] }, { task_id: 'T-C', workers: ['w-c'], results: [] }, { task_id: 'T-D', workers: ['w-d'], results: [] }];
  const v = orbit.evaluate(r, sec(5));
  const acts = section(v, 'workers').items.map((i) => i.activity);
  assert.equal(acts[0].kind, 'registered');
  assert.match(acts[0].text, /not active/);
  assert.equal(acts[1].kind, 'blocked');
  assert.equal(acts[2].kind, 'active');
  assert.equal(acts[3].kind, 'unknown');
  const t = items(v, 'tasks');
  assert.match(t[0], /T-A \[no worker running\]/);
  assert.match(t[1], /T-B \[BLOCKED, not running\]/);
  assert.match(t[2], /T-C \[running\]/);
  // Ids as dev_supervisor/autonomy.py writes them. A listed task is blocked, unless a worker runs for it (that is one of the reasons for the entry).
  r.operation.blocked = ['blocked:T-A', 'blocked:T-C', 'blocked:T-D:1', 'blocked:worker:w-d'].map((id) => ({ id, kind: 'blocked', summary: 'x' }));
  const listed = items(orbit.evaluate(r, sec(5)), 'tasks');
  assert.match(listed[0], /T-A \[BLOCKED, not running\]/);
  assert.match(listed[2], /T-C \[running\]/);
  assert.match(listed[3], /T-D \[no worker running\]/);
  // Listed only because a worker is recorded for it: an assigned worker is no obstacle. A stale worker may still run.
  r.operation.blocked = [{ id: 'blocked:T-A', kind: 'blocked', summary: 'a worker is already running for it' }];
  assert.match(items(orbit.evaluate(r, sec(5)), 'tasks')[0], /T-A \[no worker running\]/);
  r.operation.blocked[0].summary = 'waits for T-Z (ACTIVE); a worker is already running for it';
  assert.match(items(orbit.evaluate(r, sec(5)), 'tasks')[0], /T-A \[BLOCKED, not running\]/);
  r.workers[0].status = ev('STALE');
  assert.match(items(orbit.evaluate(r, sec(5)), 'tasks')[0], /T-A \[worker is stale, may still run\]/);
  r.tasks[0].workers = ['w-a', 'w-b'];
  assert.match(items(orbit.evaluate(r, sec(5)), 'tasks')[0], /T-A \[worker is stale, may still run, another worker is BLOCKED\]/);
  for (const s of ['ASSIGNED', 'STOPPED', 'FAILED']) assert.notEqual(orbit.activityOf({ label: 'OBSERVED', value: s }).kind, 'active');
});

test('orbit operation: a running worker beside a blocked one: the task row says both', () => {
  const r = withOperation();
  const base = r.workers[0];
  r.workers = [{ ...base, worker_id: 'w-new', task_id: 'T-A', status: ev('RUNNING') }, { ...base, worker_id: 'w-old', task_id: 'T-A', status: ev('BLOCKED') }];
  r.tasks = [{ task_id: 'T-A', workers: ['w-new', 'w-old'], results: [] }];
  const v = orbit.evaluate(r, sec(5));
  assert.match(items(v, 'tasks')[0], /T-A \[running, another worker is BLOCKED\]/);
  assert.equal(section(v, 'tasks').items[0].activity, undefined);
  assert.equal(section(v, 'workers').items[1].activity.kind, 'blocked');
  r.workers[0].status = ev('EXITED');
  assert.match(items(orbit.evaluate(r, sec(5)), 'tasks')[0], /T-A \[BLOCKED, not running\]/);
  // The ids the supervisor really writes (dev_supervisor/autonomy.py): they do not make a running worker "not running".
  r.workers[0].status = ev('RUNNING');
  r.operation.blocked = [{ id: 'blocked:worker:w-old', kind: 'blocked', task_id: 'T-A' }, { id: 'blocked:T-A', kind: 'blocked', task_id: 'T-A' }];
  assert.match(items(orbit.evaluate(r, sec(5)), 'tasks')[0], /T-A \[running, another worker is BLOCKED\]/);
});

test('orbit operation: context pressure shows each value with its badge; UNAVAILABLE with a reason when no transcript exists', () => {
  const r = withOperation();
  r.workers.push({ ...r.workers[0], worker_id: 'w-x', context_pressure: { tokens: unav('transcript not found'), window: unav('transcript not found'), ratio: unav('transcript not found'), level: unav('transcript not found') } });
  r.workers.push({ ...r.workers[0], worker_id: 'w-y', context_pressure: undefined });
  const ws = section(orbit.evaluate(r, sec(5)), 'workers').items;
  const first = ws[0].context;
  assert.deepEqual(first.map((c) => c.name), ['context tokens', 'context window', 'context ratio', 'context level']);
  assert.equal(first[0].text, '1200');
  assert.equal(first[3].text, 'low');
  assert.ok(first.every((c) => c.quality === 'live'));
  assert.ok(ws[ws.length - 2].context.every((c) => c.quality === 'unavailable' && c.reason === 'transcript not found'));
  const none = ws[ws.length - 1].context;
  assert.equal(none.length, 1);
  assert.equal(none[0].quality, 'unavailable');
  assert.ok(none[0].reason);
});

test('orbit operation styles: every activity kind the view can emit has a stylesheet rule, and the operation classes are styled', () => {
  const css = fs.readFileSync(path.join(__dirname, '..', 'ui', 'styles.css'), 'utf8');
  const kinds = new Set(['ASSIGNED', 'BLOCKED', 'RUNNING', 'STARTING', 'STOPPING', 'STALE', 'STOPPED', 'FAILED', undefined]
    .map((s) => orbit.activityOf(s === undefined ? { label: 'UNAVAILABLE' } : { label: 'OBSERVED', value: s }).kind));
  assert.ok(kinds.size >= 5, `expected several kinds, got ${[...kinds]}`);
  for (const k of kinds) assert.match(css, new RegExp(`\\.orbit-card ul\\.plain li\\.orbit-act-${k}\\b`), `orbit-act-${k} has a rule`);
  for (const cls of ['orbit-act', 'orbit-activity', 'orbit-context']) assert.match(css, new RegExp(`\\.${cls}\\b[^{]*\\{`), `${cls} has a rule`);
  const views = fs.readFileSync(path.join(__dirname, '..', 'ui', 'views.js'), 'utf8');
  assert.match(views, /orbit-act orbit-act-\$\{i\.activity\.kind\}/);       // the classes the rules target are the ones emitted
});

test('orbit operation: the view stays read-only (no file, network or process access, input not mutated)', () => {
  const src = fs.readFileSync(path.join(__dirname, '..', 'src', 'orbit.js'), 'utf8');
  assert.ok(!/require\(|child_process|fetch\(|writeFile|https?:/.test(src));
  const r = withOperation(); const before = JSON.stringify(r);
  orbit.evaluate(r, sec(5));
  assert.equal(JSON.stringify(r), before);
});

const cycle = (over = {}) => ({ data_state: 'live', updated: raw().generated_at, age_seconds: 0, limits: { workers: 2, per_route: 1 },
  active_workers: [{ worker_id: 'w-1', task_id: 'T-1', status: 'RUNNING', route: 'provider/model', stage: 'RUNNING' }],
  queue: [{ task_id: 'T-9', priority: 5, reasons: ['path conflict with T-1'] }], queue_error: '',
  waiting: [{ task_id: 'T-2', stage: 'BLOCKED', reason: 'review_rejected 3 times' }, { task_id: 'T-3', stage: 'REVIEW', reason: 'waits for a reviewer' }],
  reviews: [{ task_id: 'T-2', diff: 'abc', verdict: 'CHANGES_REQUESTED', reviewer: 'rev' }],
  recovery_attempts: [{ task_id: 'T-1', kind: 'rate_limited', action: 'retry', detail: 'in 120 s' }],
  last_successful_cycle: { task_id: 'T-0', at: '2026-11-18T11:00:00+00:00' }, ...over });
const cycleAt = (o, seconds = 1) => section(orbit.evaluate({ ...raw(), orchestration: o }, sec(seconds)), 'cycle');

test('orbit cycle: workers, waiting tasks, queue, reviews and recoveries are listed and the first words say what they are worth', () => {
  const s = cycleAt(cycle());
  assert.match(s.note, /^live: .*limits: workers 2, per route 1.*last finished task: T-0 at/);
  const all = s.items.map((i) => i.text).join('\n');
  for (const part of ['w-1 on T-1: RUNNING', 'T-2 at BLOCKED: review_rejected', 'next: T-9, path conflict', 'review of T-2: CHANGES_REQUESTED by rev', 'recovery: T-1, rate_limited, retry, in 120 s']) assert.ok(all.includes(part), part);
  assert.equal(s.items.find((i) => i.text.startsWith('T-2')).activity.kind, 'blocked');
});

test('orbit cycle: simulated, stale and missing records never look live', () => {
  for (const [o, at, word] of [[cycle({ data_state: 'simulated' }), 1, 'simulated'], [cycle({ data_state: 'stale' }), 1, 'stale'], [cycle(), 86400, 'stale'], [cycle({ updated: null }), 1, 'stale'], [cycle({ updated: 'x' }), 1, 'stale'], [cycle({ updated: '2099-01-01T00:00:00+00:00' }), 1, 'stale']]) {
    const s = cycleAt(o, at);
    assert.match(s.note, new RegExp(`^${word}`, 'i'));
    assert.ok(s.items.length > 4 && s.items.every((i) => i.text.startsWith(`${word}: `)));
  }
  for (const o of [undefined, null, [], 'x', {}, { data_state: 'toString' }, { data_state: 'fine' }, cycle({ data_state: 'unavailable' })]) {
    const s = cycleAt(o);
    assert.match(s.empty, /^(The snapshot has no|Unavailable)/);
    assert.deepEqual([s.items, s.rows], [[], []]);
  }
  assert.deepEqual(cycleAt({ data_state: 'live', updated: raw().generated_at }).items, []);
  assert.match(cycleAt(cycle({ updated: '2099-01-01T00:00:00+00:00' })).note, /a clock is wrong/);
  assert.match(cycleAt(cycle(), -30).note, /^live/);                       // two clocks may differ a little
  assert.deepEqual(cycleAt(cycle({ active_workers: [null], waiting: [null, 'x'], reviews: [null], queue: [null], recovery_attempts: [null] })).items, []);
});
