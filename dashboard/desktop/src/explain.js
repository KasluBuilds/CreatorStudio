'use strict';
// Where the progress figure comes from: what every milestone adds, how well it is shown to work, how old the record is and
// what an open pull request would change. Pure. It explains the canonical figure and never replaces it.

const TWENTIETHS = 20;
const OLD_AFTER_DAYS = 3;

const GROUPS = [
  ['real', 'Shown on real input', 'A person reviewed the result of real input.'],
  ['integrated', 'Tested as a chain, synthetic data', 'Several parts together, or a real tool on generated or throwaway input. Never real footage.'],
  ['unit', 'Tested alone, synthetic data', 'Tests of the single part pass. It was not shown working with the rest.'],
  ['unproven', 'Written, not demonstrated', 'Code is recorded, but no counted verification.'],
  ['blocked', 'Blocked', 'Recorded as blocked, failed or deferred; counts as zero.'],
  ['none', 'Not started', 'Nothing is recorded.'],
];

const METHOD = [
  'Implementation: weight x credit, added up and divided by the total weight. Credit is 0 for not started, blocked, failed or deferred, one half for in progress, 1 for implemented.',
  'In progress always counts one half, whether 10% or 90% is done. The figure therefore moves in jumps.',
  'Verification: the same weights with credit 1/4 for isolated tests, 1/2 for integration tests, 9/10 for real input reviewed by a person and 1 for repeated real use. It never exceeds the implementation credit.',
  'The figure changes only when PROJECT_STATUS.json changes on main. Merged code does not move it by itself.',
];

const round1 = (x) => Math.round(x * 10) / 10;

function groupOf(m) {
  if (['BLOCKED', 'FAILED', 'DEFERRED'].includes(m.implState)) return 'blocked';
  if (!m.implCredit) return 'none';
  if (m.verified) return 'real';
  if (!m.verCredit) return 'unproven';
  return m.verLevel === 'UNIT_ISOLATED' ? 'unit' : 'integrated';
}

function parsedStatus(text) {
  try {
    const s = JSON.parse(text);
    return s && Array.isArray(s.milestones) ? s : null;
  } catch (e) { return null; }
}

/** Milestones whose recorded state differs between two status files. */
function changes(mainStatus, otherStatus) {
  const read = (m) => `${(m.implementation || {}).state || 'NOT_STARTED'} / ${(m.verification || {}).level || 'NONE'}`;
  const before = new Map(mainStatus.milestones.filter((m) => m && m.id).map((m) => [m.id, read(m)]));
  return otherStatus.milestones.filter((m) => m && m.id && before.get(m.id) !== read(m))
    .map((m) => ({ id: m.id, from: before.get(m.id) || 'not in the record', to: read(m) }));
}

/**
 * status: the parsed PROJECT_STATUS.json; milestones: from model.js; global: the copied figures; proposals: open pull
 * requests { list, more } that change the status file or whose file could not be read, or null when GitHub did not answer.
 */
function explain({ status, milestones, global, proposals, now }) {
  const total = milestones.reduce((n, m) => n + m.weight, 0);
  const rows = milestones.map((m) => {
    const dates = m.evidence.map((e) => e.date).filter((d) => /^\d{4}-\d{2}-\d{2}/.test(d || '')).sort();
    const gaps = [];
    if (m.implCredit && !m.evidence.length) gaps.push('no evidence recorded');
    if (m.evidence.some((e) => e.type === 'missing')) gaps.push('names evidence that is not in the record');
    if (m.implCredit === TWENTIETHS && !m.verCredit) gaps.push('implemented without counted verification');
    return {
      id: m.id, title: m.title, weight: m.weight, group: groupOf(m), implState: m.implState, verLevel: m.verLevel,
      credit: m.implCredit / TWENTIETHS, points: (m.weight * m.implCredit) / TWENTIETHS,
      share: total ? round1((100 * m.weight * m.implCredit) / (TWENTIETHS * total)) : 0,
      missing: total ? round1((100 * m.weight * (TWENTIETHS - m.implCredit)) / (TWENTIETHS * total)) : 0,
      lastEvidence: dates.length ? dates[dates.length - 1].slice(0, 10) : null, gaps,
    };
  }).sort((a, b) => b.points - a.points || b.weight - a.weight || a.id.localeCompare(b.id));
  const points = rows.reduce((n, r) => n + r.points, 0);

  const evidence = Object.values((status && typeof status.evidence === 'object' && status.evidence) || {}).filter((e) => e && typeof e === 'object');
  const runs = evidence.filter((e) => e.type === 'test_run' && typeof e.date === 'string').sort((a, b) => a.date.localeCompare(b.date));
  const last = runs[runs.length - 1] || null;
  const updated = typeof status.updated === 'string' ? status.updated : null;
  const updatedMs = updated ? new Date(updated).getTime() : NaN;
  const ageDays = Number.isFinite(updatedMs) ? Math.max(0, Math.floor((now.getTime() - updatedMs) / 86400000)) : null;

  let pending = null;
  if (proposals && Array.isArray(proposals.list)) {
    pending = proposals.list.map((p) => {
      const other = p.unknown ? null : parsedStatus(p.status);
      if (!other) return { number: p.number, title: p.title, url: p.url, unknown: true, implementation: null, verification: null, changed: [] };
      const changed = changes(status, other);
      const c = other.computed || {};
      const differs = c.implementation_percent !== global.implementation || c.verification_percent !== global.verification;
      return changed.length || differs ? { number: p.number, title: p.title, url: p.url, unknown: false, outdated: !!p.outdated, implementation: typeof c.implementation_percent === 'number' ? c.implementation_percent : null,
        verification: typeof c.verification_percent === 'number' ? c.verification_percent : null, changed } : null;
    }).filter(Boolean);
  }
  return {
    figure: global.implementation, verification: global.verification, total, points,
    adds_up: total > 0 && global.implementation !== null && Math.abs((100 * points) / total - global.implementation) < 0.0501,
    weightsStatus: global.weightsStatus, rows, method: METHOD,
    groups: GROUPS.map(([id, title, note]) => {
      const mine = rows.filter((r) => r.group === id);
      return { id, title, note, count: mine.length, weight: mine.reduce((n, r) => n + r.weight, 0), share: round1(mine.reduce((n, r) => n + (total ? (100 * r.points) / total : 0), 0)), ids: mine.map((r) => r.id) };
    }),
    record: { updated, ageDays, old: ageDays === null || ageDays > OLD_AFTER_DAYS },
    lastRun: last ? { id: last.id || '', date: last.date, result: last.result || '', summary: last.summary || '' } : null,
    pending, pendingMore: !!(proposals && proposals.more), incomplete: rows.filter((r) => r.gaps.length).map((r) => ({ id: r.id, gaps: r.gaps })),
  };
}

module.exports = { explain, groupOf, changes, METHOD, OLD_AFTER_DAYS };
