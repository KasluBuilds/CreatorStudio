'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { buildModel } = require('../src/model');
const { fixtureSnapshot, repoSnapshot } = require('./helpers');

const at = (iso) => ({ now: () => new Date(iso) });
const read = (snap) => JSON.parse(snap.files['PROJECT_STATUS.json']);
const withStatus = (snap, s) => { snap.files['PROJECT_STATUS.json'] = JSON.stringify(s); return snap; };

test('the parts add up to the canonical figure, in the current record and in the frozen one', () => {
  for (const snap of [repoSnapshot(), fixtureSnapshot()]) {
    const m = buildModel(snap);
    const p = m.progress;
    assert.equal(p.figure, read(snap).computed.implementation_percent);
    assert.equal(p.adds_up, true);
    assert.equal(p.rows.length, m.milestones.length);
    assert.equal(p.groups.reduce((n, g) => n + g.count, 0), p.rows.length);
    assert.equal(p.groups.reduce((n, g) => n + g.weight, 0), p.total);
    assert.ok(Math.abs(p.groups.reduce((n, g) => n + g.share, 0) - p.figure) < 0.4);
  }
});

test('a figure that does not follow from the milestones is shown, and said not to add up', () => {
  const s = read(fixtureSnapshot());
  s.computed.implementation_percent = 99;
  const p = buildModel(withStatus(fixtureSnapshot(), s)).progress;
  assert.equal(p.figure, 99);
  assert.equal(p.adds_up, false);
});

test('written, tested alone, tested together, shown on real input and blocked are different things', () => {
  const s = read(fixtureSnapshot());
  const set = (i, state, vstate, level) => { s.milestones[i].implementation.state = state; Object.assign(s.milestones[i].verification, { state: vstate, level }); };
  set(0, 'IMPLEMENTED', 'IN_PROGRESS', 'REAL_INPUT_REVIEWED'); set(1, 'IMPLEMENTED', 'IN_PROGRESS', 'INTEGRATION'); set(2, 'IN_PROGRESS', 'IN_PROGRESS', 'UNIT_ISOLATED');
  set(3, 'IMPLEMENTED', 'NOT_STARTED', 'UNIT_ISOLATED'); set(4, 'BLOCKED', 'NOT_STARTED', 'NONE'); set(5, 'NOT_STARTED', 'NOT_STARTED', 'NONE');
  const p = buildModel(withStatus(fixtureSnapshot(), s)).progress;
  const group = (i) => p.rows.find((r) => r.id === s.milestones[i].id).group;
  assert.deepEqual([0, 1, 2, 3, 4, 5].map(group), ['real', 'integrated', 'unit', 'unproven', 'blocked', 'none']);
  assert.ok(p.incomplete.find((r) => r.id === s.milestones[3].id).gaps.includes('implemented without counted verification'));
});

test('an old record is marked, a fresh one is not, and a record without a date counts as old', () => {
  const s = read(fixtureSnapshot());
  s.updated = '2026-12-20T10:00:00+00:00';
  const p = (iso) => buildModel(withStatus(fixtureSnapshot(), s), at(iso)).progress.record;
  assert.deepEqual([p('2026-12-21T10:00:00Z').ageDays, p('2026-12-21T10:00:00Z').old], [1, false]);
  assert.deepEqual([p('2026-12-26T10:00:00Z').ageDays, p('2026-12-26T10:00:00Z').old], [6, true]);
  delete s.updated;
  assert.deepEqual([p('2026-12-26T10:00:00Z').ageDays, p('2026-12-26T10:00:00Z').old], [null, true]);
});

test('an open pull request that changes the record is named with the figure it would give', () => {
  const s = read(fixtureSnapshot());
  const target = s.milestones.find((m) => m.implementation.state === 'NOT_STARTED');
  target.implementation.state = 'IMPLEMENTED';
  s.computed.implementation_percent = 58.5;
  const pr = (number, status) => ({ number, title: 'Records', url: `https://github.com/KasluBuilds/CreatorStudio/pull/${number}`, status });
  const model = buildModel(fixtureSnapshot({ proposals: { more: false, list: [pr(1, JSON.stringify(s)), pr(2, 'not json'), pr(3, fixtureSnapshot().files['PROJECT_STATUS.json'])] } }));
  assert.deepEqual(model.progress.pending.map((p) => [p.number, p.unknown]), [[1, false], [2, true]]);
  assert.deepEqual([model.progress.pending[0].number, model.progress.pending[0].implementation, model.progress.pending[0].changed[0].id], [1, 58.5, target.id]);
  assert.notEqual(model.global.implementation, 58.5);
  assert.equal(buildModel(fixtureSnapshot()).progress.pending, null);       // not known is not the same as none
});

test('open pull requests: only a change of the record since the branch began counts, and what is not known is said', async () => {
  const { syncFromGitHub } = require('../src/sync');
  const [main, old, touched, untouched, broken, nobase, fork] = ['a', 'b', 'c', 'd', 'e', 'f', '1'].map((c) => c.repeat(40));
  const files = fixtureSnapshot().files;
  const older = '{"milestones": [], "computed": {}}';
  const status = { [old]: older, [touched]: '{"milestones": [{"id": "M-NEW-01"}], "computed": {}}', [untouched]: older, [nobase]: older, [fork]: older };
  const pull = (number, sha, repo = 'KasluBuilds/CreatorStudio') => ({ number, title: `PR ${number}`, head: { sha, repo: { full_name: repo } } });
  const reply = (code, body) => ({ status: code, ok: code < 400, text: async () => (typeof body === 'string' ? body : JSON.stringify(body)), json: async () => body });
  const fetchWith = (pulls) => async (url) => {
    if (url.includes('info/refs')) { const line = `${main} refs/heads/main\n`; return reply(200, `${(line.length + 4).toString(16).padStart(4, '0')}${line}0000`); }
    if (url.includes('/pulls?')) return pulls ? reply(200, pulls) : reply(403, {});
    if (url.includes('/compare/')) return url.includes(`...${nobase}`) ? reply(500, {}) : reply(200, { merge_base_commit: { sha: old } });
    if (url.endsWith('PROJECT_STATUS.json') && !url.includes(main)) { const sha = Object.keys(status).find((x) => url.includes(x)); return sha ? reply(200, status[sha]) : reply(500, ''); }
    const name = Object.keys(files).find((f) => url.endsWith(f));
    return name ? reply(200, files[name]) : reply(404, '');
  };
  const got = (await syncFromGitHub(fetchWith([pull(1, touched), pull(2, untouched), pull(3, main), pull(4, broken), pull(5, nobase), pull(6, fork, 'someone/fork')]))).proposals;
  assert.deepEqual(got.list.map((p) => [p.number, !!p.unknown, !!p.outdated]), [[1, false, true], [4, true, false], [5, true, false]]);
  assert.equal(got.more, false);
  assert.equal((await syncFromGitHub(fetchWith(null))).proposals, null);
});
