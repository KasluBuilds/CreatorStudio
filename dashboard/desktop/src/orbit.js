'use strict';
// Orbit (the supervisor/operation view): turns a snapshot JSON, written by orchestrator/dev_supervisor/snapshot.py, into a
// view model. Pure functions only: no file, network or process access, nothing is written anywhere. Ages are recomputed from
// each value's own timestamp at display time, so a value that was "live" when the file was written is shown as "cached" or
// "stale" when it is read later. Missing, unreadable or invalid data is an explicit state, never an empty success view.
const FRESHNESS = Object.freeze(['live', 'cached', 'stale', 'offline']);       // best to worst
const LABELS = Object.freeze(['OBSERVED', 'REPORTED', 'INFERRED', 'UNAVAILABLE']);
const DEFAULT_LIVE_S = 120;
const DEFAULT_STALE_S = 900;
const MAX_TEXT = 160;
const TITLE = 'Orbit: operation and supervisor';

function ageText(seconds) {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return 'age unknown';
  const s = Math.max(0, Math.round(seconds));
  if (s < 45) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

function text(value) {
  if (value === null || value === undefined) return '';
  const t = typeof value === 'object' ? JSON.stringify(value) : String(value);
  return t.length > MAX_TEXT ? `${t.slice(0, MAX_TEXT - 1)}…` : t;
}

function thresholds(raw) {
  const t = (raw && raw.thresholds) || {};
  const num = (v, d) => (typeof v === 'number' && Number.isFinite(v) && v > 0 ? v : d);
  return { live: num(t.live_after_seconds, DEFAULT_LIVE_S), stale: num(t.stale_after_seconds, DEFAULT_STALE_S) };
}

const UNAVAILABLE_VIEW = (reason) => ({ label: 'UNAVAILABLE', freshness: 'offline', quality: 'unavailable', value: null, text: 'unavailable', reason, ageText: 'age unknown', ageSeconds: null });

/** Data-quality badge: live | cached | stale | estimated (label INFERRED) | unavailable. One per value. */
const QUALITY = Object.freeze(['live', 'cached', 'stale', 'estimated', 'unavailable']);
const qualityOf = (label, freshness) => (label === 'UNAVAILABLE' || freshness === 'offline' ? 'unavailable' : (label === 'INFERRED' && freshness !== 'stale' ? 'estimated' : freshness));

/** One snapshot field -> display model. `opts.observedOnly` applies the account-usage rule. */
function fieldView(f, nowMs, thr, opts = {}) {
  if (!f || typeof f !== 'object' || !LABELS.includes(f.label)) return UNAVAILABLE_VIEW('missing or malformed value');
  let label = f.label;
  let reason = typeof f.reason === 'string' ? f.reason : '';
  let value = f.value === undefined ? null : f.value;
  if (opts.observedOnly && label !== 'OBSERVED' && label !== 'UNAVAILABLE') {
    reason = `labelled ${label}, not OBSERVED; account usage is shown only when OBSERVED`;
    label = 'UNAVAILABLE';
    value = null;
  }
  if (label === 'UNAVAILABLE' || value === null) return UNAVAILABLE_VIEW(reason || 'no source');
  const t = Date.parse(f.timestamp);
  let freshness; let ageSeconds = null;
  if (!Number.isFinite(t)) freshness = 'stale';
  else {
    ageSeconds = Math.max(0, (nowMs - t) / 1000);
    freshness = ageSeconds > thr.stale ? 'stale' : (ageSeconds > thr.live || f.freshness === 'cached' ? 'cached' : 'live');
  }
  return { label, freshness, quality: qualityOf(label, freshness), value, text: text(value), reason, ageText: ageText(ageSeconds), ageSeconds, source: text(f.source) };
}

const worst = (list) => FRESHNESS[Math.max(0, ...list.map((x) => FRESHNESS.indexOf(x)))];
const arr = (x) => (Array.isArray(x) ? x : []);
const named = (obj, names, nowMs, thr, prefix = '') => names.filter((n) => obj && obj[n] !== undefined)
  .map((n) => ({ name: prefix + n.replace(/_/g, ' '), ...fieldView(obj[n], nowMs, thr) }));
const row = (name, f, nowMs, thr, opts) => ({ name, ...fieldView(f, nowMs, thr, opts) });

const pad2 = (n) => String(n).padStart(2, '0');
const utcClock = (ms) => { const d = new Date(ms); return `${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())} UTC`; };

/** Relative phrase for a future time ("in 1 h 3 min"); a time at or before nowMs is "window already reset". Deterministic. */
function relativeReset(resetMs, nowMs) {
  const mins = Math.floor((resetMs - nowMs) / 60000);
  if (resetMs <= nowMs) return 'window already reset';
  if (mins < 1) return 'in under 1 min';
  const d = Math.floor(mins / 1440); const h = Math.floor((mins % 1440) / 60); const m = mins % 60;
  if (d > 0) return `in ${d} d${h ? ` ${h} h` : ''}`;
  if (h > 0) return `in ${h} h${m ? ` ${m} min` : ''}`;
  return `in ${m} min`;
}

const DAY_NAMES = Object.freeze(['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']);
const MONTH_NAMES = Object.freeze(['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']);
const DAY_MS = 86400000;

/** Reset time as shown in account usage. More than 24 h after nowMs the date is shown ("Sat 21 Nov 23:00 UTC (in 3 d 9 h)"); otherwise
 *  the clock time ("12:50 UTC (in 1 h 3 min)"). A reset at or before nowMs keeps the clock form ("(window already reset)"). UTC getters only. */
function resetText(resetMs, nowMs) {
  const dated = resetMs - nowMs > DAY_MS;
  const d = new Date(resetMs);
  const when = dated ? `${DAY_NAMES[d.getUTCDay()]} ${d.getUTCDate()} ${MONTH_NAMES[d.getUTCMonth()]} ${utcClock(resetMs)}` : utcClock(resetMs);
  return `${when} (${relativeReset(resetMs, nowMs)})`;
}

const USAGE_KEYS = Object.freeze({
  five_hour_used_percentage: ['5-hour window: used', 'percent'],
  five_hour_resets_at: ['5-hour window: resets', 'reset'],
  five_hour_status: ['5-hour window: status', 'plain'],
  weekly_used_percentage: ['7-day window: used', 'percent'],
  weekly_resets_at: ['7-day window: resets', 'reset'],
  weekly_status: ['7-day window: status', 'plain'],
  status: ['rate-limit status', 'plain'],
});

/** Readable account-usage row. Unknown keys keep the generic rendering. Only a value that survived the OBSERVED-only rule is formatted. */
function usageRow(key, f, nowMs, thr) {
  const base = row(key.replace(/_/g, ' '), f, nowMs, thr, { observedOnly: true });
  const known = USAGE_KEYS[key];
  if (!known) return base;
  const out = { ...base, name: known[0] };
  if (base.label === 'UNAVAILABLE') return out;
  if (known[1] === 'percent' && typeof base.value === 'number' && Number.isFinite(base.value)) {
    out.text = `${Math.round(base.value * 10) / 10}%`;
  } else if (known[1] === 'reset') {
    const t = Date.parse(base.value);
    if (typeof base.value === 'string' && Number.isFinite(t)) out.text = resetText(t, nowMs);
  }
  return out;
}

/** Plain-language source summary for the account-usage section. Never includes worker ids or file names. */
function usageProvenance(au, rows, nowMs) {
  const provider = text(au.provider) || 'none';
  const live = rows.filter((r) => r.label !== 'UNAVAILABLE' && r.source);
  if (!live.length) return `provider: ${provider}. No usage value is available, so there is no source or age to show.`;
  const src = live[0].source;
  const where = /^rate_limit_event/.test(src) ? "from the last worker run's rate_limit_event" : `from ${src.replace(/[\/].*$/, '')}`;
  const ages = live.map((r) => r.ageSeconds).filter((a) => a !== null);
  const age = ages.length ? `observed ${ageText(Math.min(...ages))}` : 'age unknown';
  return `provider: ${provider}. ${where}; ${age}.`;
}

/** What a worker is doing, said plainly. A registered-only (ASSIGNED) worker is never "active"; an unknown status is not guessed. */
function activityOf(statusView) {
  const v = statusView && statusView.label !== 'UNAVAILABLE' ? String(statusView.value || '').toUpperCase() : '';
  if (!v) return { kind: 'unknown', text: 'activity unknown (status unavailable)' };
  if (v === 'ASSIGNED') return { kind: 'registered', text: 'registered only, not launched (not active)' };
  if (v === 'BLOCKED') return { kind: 'blocked', text: 'BLOCKED: needs a human (not running)' };
  if (v === 'RUNNING' || v === 'STARTING' || v === 'STOPPING') return { kind: 'active', text: v.toLowerCase() };
  if (v === 'STALE') return { kind: 'stale', text: 'recorded as running but its heartbeat is stale' };
  return { kind: 'inactive', text: `${v.toLowerCase()} (not running)` };
}

const contextOf = (cp, nowMs, thr) => {
  if (!cp || typeof cp !== 'object') return [row('context pressure', null, nowMs, thr)];
  return ['tokens', 'window', 'ratio', 'level'].map((n) => row(`context ${n}`, cp[n], nowMs, thr));
};

/** Records of the operation view ({id, kind, priority, summary, inspect}); anything that is not a record is dropped. */
const records = (list) => arr(list).filter((x) => x && typeof x === 'object' && !Array.isArray(x))
  .map((x) => ({ text: [text(x.id), x.kind ? `[${text(x.kind)}]` : '', x.priority !== undefined && x.priority !== null ? `priority ${text(x.priority)}` : '', text(x.summary)].filter(Boolean).join(' '),
    inspect: text(x.inspect) }));

const missingSection = (id, title, reason) => ({ id, title, rows: [{ name: title, ...UNAVAILABLE_VIEW(reason) }], unavailable: true });

function operationSections(raw, nowMs, thr) {
  const out = [];
  const op = raw.operation;
  // A section the supervisor wrote as "not computed" (all lists empty, idle reason UNAVAILABLE, no fingerprint) is missing, not an empty success.
  const notComputed = op && typeof op === 'object' && !Array.isArray(op) && !arr(op.actionable).length && !arr(op.others_waiting).length && !arr(op.blocked).length
    && !op.fingerprint && op.idle_reason && op.idle_reason.label === 'UNAVAILABLE';
  if (!op || typeof op !== 'object' || Array.isArray(op) || notComputed) {
    const why = notComputed ? `the supervisor did not compute the operation picture: ${text(op.idle_reason.reason) || 'no reason given'}`
      : 'the snapshot has no operation section (written by an older supervisor, or the section could not be built)';
    out.push(missingSection('operation_actionable', 'Next actions for Main', why),
      missingSection('operation_waiting', 'Waiting on others', why), missingSection('operation_blocked', 'Blocked', why),
      missingSection('operation_idle', 'Idle reason and warnings', why));
  } else {
    const ordered = records(op.actionable).map((x, i) => ({ ...x, text: `${i + 1}. ${x.text}` }));
    out.push({ id: 'operation_actionable', title: 'Next actions for Main', items: ordered, empty: 'Nothing is actionable for Main right now (see the idle reason).' });
    out.push({ id: 'operation_waiting', title: 'Waiting on others', note: 'Informational: Main has nothing to do for these.', items: records(op.others_waiting), empty: 'Nobody else is being waited on.' });
    out.push({ id: 'operation_blocked', title: 'Blocked', items: records(op.blocked).map((x) => ({ ...x, text: `BLOCKED ${x.text}`, activity: { kind: 'blocked', text: 'blocked, not running' } })), empty: 'Nothing is blocked.' });
    const warnings = arr(op.warnings).map((w) => ({ text: `warning: ${text(w)}` }));
    const fp = typeof op.fingerprint === 'string' && op.fingerprint ? `state fingerprint ${op.fingerprint.slice(0, 16)}` : undefined;
    out.push({ id: 'operation_idle', title: 'Idle reason and warnings', rows: [row('idle reason', op.idle_reason, nowMs, thr)], items: warnings, note: fp });
  }
  const sh = raw.supervisor_health;
  out.push(sh && typeof sh === 'object' && !Array.isArray(sh)
    ? { id: 'supervisor_health', title: 'Supervisor health', rows: ['lock_alive', 'last_tick_at', 'last_event_kind'].map((n) => row(n.replace(/_/g, ' '), sh[n], nowMs, thr)) }
    : missingSection('supervisor_health', 'Supervisor health', 'the snapshot has no supervisor_health section'));
  const ho = raw.handoff;
  out.push(ho && typeof ho === 'object' && !Array.isArray(ho)
    ? { id: 'handoff', title: 'Handoff', rows: ['latest_id', 'verified', 'created_at'].map((n) => row(`handoff ${n.replace(/_/g, ' ')}`, ho[n], nowMs, thr)) }
    : missingSection('handoff', 'Handoff', 'the snapshot has no handoff section'));
  return out;
}

const CYCLE_STATES = Object.freeze({
  live: 'live: written recently by the Supervisor',
  stale: 'STALE: the Supervisor has not written for a while; what follows may be over',
  simulated: 'SIMULATED: written by a test or a demonstration, no real worker or model took part',
  unavailable: 'no record: the worker cycle has not run here',
});

/** The worker cycle (dev_supervisor/orchestrate.py). The first line always says what the rest is worth; the age is counted again when it is shown. */
function cycleSection(raw, nowMs, thr) {
  const id = 'cycle'; const title = 'Worker cycle';
  const none = (empty) => ({ id, title, empty });            // the cycle is optional: without it the rest of the view is not worse
  const o = raw.orchestration;
  if (!o || typeof o !== 'object' || Array.isArray(o) || !Object.hasOwn(CYCLE_STATES, o.data_state)) {
    return none('The snapshot has no worker cycle section (written by an older supervisor).');
  }
  const age = typeof o.updated === 'string' ? (nowMs - Date.parse(o.updated)) / 1000 : NaN;
  const ahead = age < -60;                                  // a wrong clock must not keep an old record live
  const state = o.data_state === 'live' && (ahead || !(age <= thr.stale)) ? 'stale' : o.data_state;
  if (state === 'unavailable') return none(`Unavailable: ${CYCLE_STATES.unavailable}.`);
  const lead = state === 'live' ? '' : `${state}: `;
  const objects = (list) => arr(list).filter((x) => x && typeof x === 'object');
  const limits = o.limits && typeof o.limits === 'object' ? o.limits : {};
  const items = [
    ...objects(o.active_workers).map((w) => ({ text: `${lead}${text(w.worker_id)} on ${text(w.task_id)}: ${text(w.status)}, stage ${text(w.stage) || 'unknown'}, ${text(w.route)}` })),
    ...objects(o.waiting).map((w) => ({ text: `${lead}${text(w.task_id)} at ${text(w.stage)}: ${text(w.reason) || 'no reason recorded'}`,
      activity: w.stage === 'BLOCKED' ? { kind: 'blocked', text: 'a person decides' } : undefined })),
    ...(o.queue_error ? [{ text: `${lead}the queue could not be read: ${text(o.queue_error)}` }] : []),
    ...arr(o.queue).filter(Boolean).map((q) => ({ text: `${lead}next: ${text(q && typeof q === 'object' ? [q.task_id, ...arr(q.reasons)].filter(Boolean).join(', ') : q)}` })),
    ...objects(o.reviews).map((r) => ({ text: `${lead}review of ${text(r.task_id)}: ${text(r.verdict)} by ${text(r.reviewer)} (diff ${text(r.diff)})` })),
    ...arr(o.recovery_attempts).filter(Boolean).map((r) => ({ text: `${lead}recovery: ${text(r && typeof r === 'object' ? [r.task_id, r.kind, r.action, r.detail].filter(Boolean).join(', ') : r)}` })),
  ].filter((x) => x.text);
  const last = o.last_successful_cycle;
  return { id, title, items, empty: 'No worker, queue or recovery is recorded.',
    note: [CYCLE_STATES[state], ahead ? 'its time lies in the future: a clock is wrong' : `written ${ageText(Number.isFinite(age) ? Math.max(0, age) : null)}`,
      Object.keys(limits).length ? `limits: ${Object.entries(limits).map(([k, v]) => `${k.replace(/_/g, ' ')} ${text(v)}`).join(', ')}` : '',
      last ? `last finished task: ${text(typeof last === 'object' ? [last.task_id, last.at].filter(Boolean).join(' at ') : last)}` : 'no task has gone through the whole cycle'].filter(Boolean).join('. ') };
}

function invalid(message) {
  return { state: 'invalid', title: TITLE, message, sections: [], generatedAtText: 'unknown' };
}

/**
 * raw: parsed snapshot JSON. Returns { state, title, message, generatedAtText, sections:[{id,title,rows,items,freshness,empty}] }.
 * state: live | cached | stale | offline | invalid.
 */
function evaluate(raw, nowMs = Date.now()) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw) || raw.schema_version !== 1 || raw.product !== 'Orbit' || raw.read_only !== true) {
    return invalid('The file is not an Orbit snapshot (schema_version 1, read_only).');
  }
  const gen = Date.parse(raw.generated_at);
  if (!Number.isFinite(gen)) return invalid('The snapshot has no valid generated_at time, so its age cannot be shown.');
  const thr = thresholds(raw);
  const fileAge = Math.max(0, (nowMs - gen) / 1000);
  const sections = [];
  const add = (s) => { sections.push({ items: [], rows: [], ...s }); };

  const m = raw.main || {};
  add({ id: 'main', title: 'Main session',
    rows: m.present === false ? [{ name: 'main session', ...UNAVAILABLE_VIEW(text(m.reason) || 'not present') }]
      : [...named(m, ['status', 'alive', 'updated_at', 'started_at', 'model'], nowMs, thr),
        ...named(m.context_pressure || {}, ['tokens', 'window', 'ratio', 'level'], nowMs, thr, 'context ')] });
  add({ id: 'model', title: 'Model and provider', rows: named(raw.model_provider || {}, ['model'], nowMs, thr),
    items: arr((raw.model_provider || {}).providers).map((p) => ({ text: `${text(p.provider)} / ${text(p.model) || 'model not recorded'}` })) });
  const au = raw.account_usage || {};
  const usage = au.usage;
  const usageRows = usage && usage.label ? [row('account usage', usage, nowMs, thr, { observedOnly: true })]
    : Object.keys(usage || {}).map((k) => usageRow(k, usage[k], nowMs, thr));
  const accountRows = usageRows.length ? usageRows : [row('account usage', null, nowMs, thr)];
  add({ id: 'account', title: 'Account usage', rows: accountRows, note: usageProvenance(au, accountRows, nowMs) });
  add({ id: 'workers', title: 'Workers', items: arr(raw.workers).map((w) => {
    const status = fieldView(w.status, nowMs, thr);
    return { text: `${text(w.worker_id)} (${text(w.role)}) on ${text(w.task_id)}: restarts ${Number(w.restart_count) || 0}, failures ${Number(w.failure_count) || 0}`,
      status, activity: activityOf(status), context: contextOf(w.context_pressure, nowMs, thr), model: fieldView(w.model, nowMs, thr), branch: fieldView(w.branch, nowMs, thr) };
  }),
  empty: raw.registry && raw.registry.present === false ? `No worker registry: ${text(raw.registry.reason)}` : 'No workers recorded.' });
  const workerById = new Map(arr(raw.workers).filter((w) => w && typeof w === 'object').map((w) => [w.worker_id, w]));
  // Tasks the supervisor lists as `blocked:<task>`. "a worker is already running for it" alone is no obstacle: the row shows that worker.
  const blockedIds = new Set(arr(raw.operation && raw.operation.blocked).filter((b) => b && b.summary !== 'a worker is already running for it').map((b) => b.id));
  add({ id: 'tasks', title: 'Tasks', items: arr(raw.tasks).map((t) => {
    const acts = arr(t.workers).map((id) => activityOf(fieldView((workerById.get(id) || {}).status, nowMs, thr)).kind);
    // One worker can run while another one of the same task stays recorded as blocked (it was replaced): then the row says both.
    const live = acts.includes('active') ? 'running' : (acts.includes('stale') ? 'worker is stale, may still run' : '');
    const blocked = !live && (blockedIds.has(`blocked:${t.task_id}`) || acts.includes('blocked'));
    const state = live ? live + (acts.includes('blocked') ? ', another worker is BLOCKED' : '')
      : (blocked ? 'BLOCKED, not running' : (acts.length ? 'no worker running' : 'no worker'));
    return { text: `${text(t.task_id)} [${state}]: workers ${arr(t.workers).map(text).join(', ') || 'none'}; results ${arr(t.results).map((r) => `${text(r.outcome)} (${text(r.status)}${r.contradiction ? ', contradiction' : ''})`).join('; ') || 'none'}`,
      activity: blocked ? { kind: 'blocked', text: 'blocked, not running' } : undefined };
  }),
  empty: 'No tasks recorded.' });
  for (const extra of operationSections(raw, nowMs, thr)) add(extra);
  add(cycleSection(raw, nowMs, thr));
  add({ id: 'git', title: 'Branch, pull request and last GitHub checkpoint', rows: [
    ...(raw.project ? [row('project', raw.project, nowMs, thr)] : []),
    row('branch', raw.branch, nowMs, thr), row('pull request', raw.pull_request, nowMs, thr), row('last GitHub checkpoint', raw.last_github_checkpoint, nowMs, thr)] });
  add({ id: 'blockers', title: 'Blockers', items: arr(raw.blockers).map((b) => ({ text: text(b && typeof b === 'object' ? (b.reason || b.worker_id || b) : b) })), empty: 'No blockers recorded.' });
  add({ id: 'failures', title: 'Failures', items: arr(raw.failures).map((f) => ({ text: `${text(f.kind)} ${text(f.worker_id)} ${text(f.detail && f.detail.value)}`.trim() })), empty: 'No failures recorded.' });
  add({ id: 'retries', title: 'Retries', items: arr(raw.retries).map((f) => ({ text: `${text(f.kind)} ${text(f.worker_id)}`.trim() })), empty: 'No retries recorded.' });
  add({ id: 'next', title: 'Next actions', items: arr(raw.next_actions).map((a) => ({ text: text(a) })), empty: 'No next actions listed.' });

  const seen = [];
  for (const s of sections) {
    const own = [...s.rows.map((r) => r.freshness), ...s.items.filter((i) => i.status).map((i) => i.status.freshness), ...s.items.flatMap((i) => (i.context || []).map((c) => c.freshness))];
    s.freshness = own.length ? worst(own) : null;
    seen.push(...own);
  }
  const fileFresh = fileAge > thr.stale ? 'stale' : (fileAge > thr.live ? 'cached' : 'live');
  const allOffline = seen.length > 0 && seen.every((f) => f === 'offline');
  const someOffline = seen.includes('offline');
  // A single unavailable value is shown on its own row; it does not make the whole view "offline" unless nothing answered.
  const state = allOffline ? 'offline' : worst([fileFresh, ...seen.filter((f) => f !== 'offline'), ...(someOffline ? ['cached'] : [])]);
  const messages = {
    live: 'Live: every available value was read recently from its source.',
    cached: 'Cached: some values come from saved records or are older than the live window.',
    stale: `Stale: the snapshot or some values are older than ${Math.round(thr.stale / 60)} min. Do not rely on them.`,
    offline: 'Offline: no source supplied any value. The supervisor or its sources are not reachable.',
  };
  return { state, title: TITLE, message: messages[state], generatedAt: raw.generated_at, generatedAtText: ageText(fileAge), fileAgeSeconds: fileAge, sections };
}

/** Result of reading the file (see orbit-file.js) -> view model. Every failure is an explicit state. */
/** `project` ("owner/name") is the project on screen: a snapshot of another one is refused, one that does not say is marked. */
function fromLoad(load, nowMs = Date.now(), project = null) {
  if (!load || load.status === 'unconfigured') {
    return { state: 'unconfigured', title: TITLE, message: 'No snapshot file is selected. Choose the Orbit snapshot JSON written by the supervisor. Nothing is shown until you do.', sections: [] };
  }
  if (load.status === 'missing') return { state: 'offline', title: TITLE, message: `Offline: the snapshot file is not there (${load.name || 'unknown file'}). The supervisor may not be running.`, sections: [], fileName: load.name };
  if (load.status === 'error') return { ...invalid(`The snapshot file could not be read: ${load.reason}`), fileName: load.name };
  const named = load.data && load.data.project && load.data.project.value;
  if (project && typeof named === 'string' && named.toLowerCase() !== project.toLowerCase()) {
    return { ...invalid(`This snapshot belongs to ${text(named)}, not to ${project}. Choose the file of this project.`), fileName: load.name };
  }
  const view = evaluate(load.data, nowMs);
  if (project && !named && view.sections.length) view.message += ' The snapshot does not say which project it belongs to.';
  return { ...view, fileName: load.name };
}

module.exports = { activityOf, evaluate, fromLoad, fieldView, ageText, relativeReset, resetText, FRESHNESS, QUALITY, LABELS, thresholds, TITLE };
