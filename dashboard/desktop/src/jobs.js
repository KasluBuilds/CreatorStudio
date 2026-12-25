'use strict';
// Productions: turns the snapshot JSON written by orchestrator/jobs into a view model. Pure functions: no file, network or
// process access. Everything in the file is untrusted: it is checked for its type, cut to a length and later inserted as text only.
const { ageText } = require('./orbit');

const TITLE = 'Productions';
const PRODUCT = 'CreatorStudio jobs';
const STATUS = Object.freeze({
  running: ['Running', 'active'], waiting: ['Waiting for a person', 'ready'], failed: ['Failed', 'blocked'], interrupted: ['Interrupted', 'ready'],
  damaged: ['Damaged', 'blocked'], not_started: ['Not started', 'upcoming'], completed: ['Completed', 'done'],
});
const STAGE = Object.freeze({ pending: ['not yet', 'upcoming'], in_progress: ['in progress', 'active'], completed: ['completed', 'done'], skipped: ['skipped', 'upcoming'], failed: ['failed', 'blocked'] });
const own = (table, key) => (typeof key === 'string' && Object.hasOwn(table, key) ? table[key] : null);

const isObj = (x) => !!x && typeof x === 'object' && !Array.isArray(x);
const objects = (x) => (Array.isArray(x) ? x.filter(isObj) : []);
const str = (v, max = 2000) => { const t = typeof v === 'string' ? v : (typeof v === 'number' ? String(v) : ''); return t.length > max ? `${t.slice(0, max - 1)}…` : t; };
const texts = (x) => (Array.isArray(x) ? x.map((v) => str(v)).filter(Boolean) : []);
const num = (v) => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : null);

function took(seconds) {
  const s = num(seconds);
  if (s === null) return 'unknown';
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  return `${(s / 3600).toFixed(1)} h`;
}

function size(bytes) {
  const n = num(bytes);
  if (n === null) return 'size unknown';
  if (n < 10000) return `${n} bytes`;
  return n < 1e9 ? `${(n / 1e6).toFixed(2)} MB` : `${(n / 1e9).toFixed(2)} GB`;
}

/** {EUR: 1.5} -> "1.50 EUR"; null when no usable amount is there. Currencies are never added together. */
function money(sums) {
  const list = isObj(sums) ? Object.entries(sums).filter(([, v]) => num(v) !== null) : [];
  return list.length ? list.map(([c, v]) => `${v === 0 || v >= 1 ? v.toFixed(2) : Number(v.toPrecision(4))} ${str(c, 10)}`).join(' + ') : null;
}

const time = (iso) => (typeof iso === 'string' ? Date.parse(iso) : NaN);

function when(iso, nowMs) {
  const t = time(iso);
  return Number.isFinite(t) ? ageText((nowMs - t) / 1000) : 'time unknown';
}

function costsView(c) {
  if (!isObj(c)) return null;
  const out = { rows: [], unknown: [], note: str(c.reason) };
  const row = (name, value) => out.rows.push([name, value]);
  row('Entries', num(c.entries) === null ? 'unknown' : String(c.entries));
  if (num(c.damaged_lines)) row('Damaged lines, not counted', String(c.damaged_lines));
  const s = c.summary;
  if (!isObj(s)) return out;
  out.unknown = objects(s.unknown).map((u) => `${str(u.what, 200)}: ${str(u.why, 200)}${num(u.entries) === null ? '' : ` (${u.entries} entries)`}`);
  const estimate = money(s.estimated);
  row('Estimate, from your price list', estimate ? `${out.unknown.length ? 'at least ' : ''}${estimate}` : 'unknown');
  if (money(s.estimated_local)) row('of the estimate, this computer', money(s.estimated_local));
  row('Charged, as reported by providers', money(s.charged) || 'nothing reported');
  const count = (name, v, extra = '') => { if (num(v) !== null) row(name, `${v}${extra}`); };
  count('Calls', s.calls);
  count('Retried calls', s.retries, num(s.retry_share) ? ` (${Math.round(s.retry_share * 100)}%)` : '');
  count('Other provider used instead', s.fallbacks);
  count('Failed or broken off', s.failed);
  count('Runs on this computer', s.local_runs);
  if (isObj(s.tokens)) {
    for (const [name, t] of Object.entries(s.tokens)) {
      if (isObj(t) && (num(t.known) !== null || num(t.unknown_in))) row(str(name, 40).replace(/_/g, ' '), `${num(t.known) === null ? 'unknown' : t.known}${num(t.known) !== null && num(t.unknown_in) ? ` (${t.unknown_in} calls did not report it)` : ''}`);
    }
  }
  if (num(s.wall_s) !== null) row('Time in which something ran', took(s.wall_s));
  return out;
}

function qualityText(q) {
  const issues = isObj(q.issues) ? Object.entries(q.issues).filter(([, n]) => num(n)).map(([k, n]) => `${n} ${str(k, 30)}`).join(', ') : '';
  return `${str(q.what, 100)}: ${str(q.verdict, 40) || 'unknown'}${issues ? ` (${issues})` : ''}${num(q.for_a_person) ? `; ${q.for_a_person} points only a person can judge` : ''}${q.file ? `, see ${str(q.file, 200)}` : ''}${q.current === false ? '. This is from an earlier attempt' : ''}`;
}

function jobView(j, nowMs, fileState, fileAge) {
  const known = own(STATUS, j.status);
  const running = j.status === 'running';
  const p = isObj(j.progress) && num(j.progress.done) !== null && num(j.progress.total) ? j.progress : null;
  const ask = (x, title) => ({ title, text: str(x.message !== undefined ? x.message : x.what), next: str(x.next) });
  return {
    slug: str(j.slug, 200), title: str(j.title, 200) || str(j.slug, 200) || '(no name)', status: known ? j.status : 'unknown', pill: known ? known[1] : 'type',
    // an old file proves only that the job was running when the file was written
    statusText: !known ? 'Unknown status' : (running && fileState !== 'live' ? `Was running ${fileAge}` : known[0]),
    reason: str(j.reason), current: str(j.current_stage, 60), updatedText: when(j.updated_at, nowMs),
    progress: p ? { done: Math.min(p.done, p.total), total: p.total, text: `${p.done} of ${p.total} stages` } : null,
    operation: isObj(j.operation) ? `${running ? 'Now' : 'Not finished'}: ${str(j.operation.what)} (started ${when(j.operation.since, nowMs)})` : '',
    attempts: num(j.attempts), retries: num(j.retries),
    stages: objects(j.stages).map((s) => { const st = own(STAGE, s.status) || ['unknown', 'type'];
      return { title: str(s.title, 100) || str(s.id, 60), statusText: st[0], pill: st[1], started: s.started_at ? when(s.started_at, nowMs) : '',
        took: num(s.duration_s) === null ? (s.status === 'pending' || s.status === 'skipped' ? '' : 'unknown') : `${took(s.duration_s)}${s.status === 'in_progress' ? ' so far' : ''}`,
        attempts: num(s.attempts) ? `${s.attempts}${num(s.failures) ? `, ${s.failures} failed` : ''}` : '' }; }),
    questions: objects(j.questions).map((q) => ask(q, [str(q.code, 80), str(q.stage, 60)].filter(Boolean).join(' at '))),
    approvals: objects(j.approvals).map((a) => ask(a, str(a.stage, 60))),
    failed: objects(j.failed).map((f) => ask(f, str(f.stage, 60))),
    next: texts(j.next),
    outputs: objects(j.outputs).map((o) => ({ path: str(o.path, 400), stage: str(o.stage, 60), main: o.deliverable === true, ok: o.exists === true && o.changed !== true,
      text: o.exists !== true ? 'missing' : `${size(o.size)}${o.changed === true ? ', its size has changed since' : ''}` })),
    outputsLeftOut: num(j.outputs_left_out) || 0,
    quality: objects(j.quality).map((q) => ({ text: qualityText(q), pass: q.verdict === 'pass' && q.current !== false })),
    warnings: texts(j.warnings), warningsLeftOut: num(j.warnings_left_out) || 0,
    history: objects(j.history).map((x) => `${str(x.at, 40)}  ${str(x.stage, 60)}: ${str(x.event, 40)}${x.detail ? `, ${str(x.detail, 400)}` : ''}`).reverse(),
    log: objects(j.log).map((x) => [str(x.at, 40), str(x.level, 10), str(x.kind, 60), x.stage ? `[${str(x.stage, 60)}]` : '', str(x.message, 400)].filter(Boolean).join('  ')),
    costs: costsView(j.costs),
  };
}

const bad = (state, message, extra = {}) => ({ state, title: TITLE, message, jobs: [], notes: [], ...extra });

/** Returns { state, title, message, generatedAtText, jobs, notes }; state: live | cached | stale | invalid (offline and unconfigured come from fromLoad). */
function evaluate(raw, nowMs = Date.now()) {
  if (!isObj(raw) || raw.product !== PRODUCT || raw.schema_version !== 1 || raw.read_only !== true || !Array.isArray(raw.jobs)) return bad('invalid', 'The file is not a jobs snapshot (written by: python -B -m jobs snapshot).');
  const age = (nowMs - time(raw.generated_at)) / 1000;
  if (!Number.isFinite(age)) return bad('invalid', 'The snapshot has no valid generated_at time, so its age cannot be shown.');
  const t = isObj(raw.thresholds) ? raw.thresholds : {};
  const live = num(t.live_after_seconds) || 60; const old = num(t.stale_after_seconds) || 900;
  const ahead = age < -60;                              // a wrong clock must not keep an old file live
  const state = ahead || age > old ? 'stale' : (age > live ? 'cached' : 'live');
  const generatedAtText = ahead ? 'in the future: a clock is wrong' : ageText(age);
  const jobs = objects(raw.jobs).map((j) => jobView(j, nowMs, state, ahead ? 'when the file was written' : generatedAtText));
  const lost = raw.jobs.length - jobs.length;
  const messages = { live: 'Live: the file was written just now.', cached: 'Cached: the file is a little old. Something may have changed since.', stale: 'Stale: the file is old. Do not rely on it.' };
  return { state, title: TITLE, message: messages[state], generatedAtText, jobs, notes: [...texts(raw.notes), ...(lost ? [`${lost} entries of the file are not usable and are not shown`] : [])] };
}

/** Result of reading the file (orbit-file.js) -> view model. Every failure is an explicit state. */
function fromLoad(load, nowMs = Date.now()) {
  if (!load || load.status === 'unconfigured') return bad('unconfigured', 'No snapshot file is selected. Nothing is known about the productions until you choose one.');
  const extra = { fileName: load.name };
  if (load.status === 'missing') return bad('offline', 'Unavailable: the snapshot file is not there.', extra);
  if (load.status !== 'ok') return bad('invalid', `The snapshot file could not be read: ${load.reason}.`, extra);
  return { ...evaluate(load.data, nowMs), ...extra };
}

module.exports = { evaluate, fromLoad, money, took, size, STATUS, TITLE };
