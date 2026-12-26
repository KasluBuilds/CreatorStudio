'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const projects = require('../src/projects');
const store = require('../src/store');
const orbit = require('../src/orbit');
const { Controller } = require('../src/controller');
const { buildModel } = require('../src/model');
const { isAllowedLink } = require('../src/links');
const { makeTwoProjectFetch, SECOND } = require('../src/fixture');
const { fixtureSnapshot, REPO_ROOT } = require('./helpers');

const tmp = () => fs.mkdtempSync(path.join(os.tmpdir(), 'orbit-projects-'));
const start = (dir) => projects.load(dir);

test('projects: a new installation has the built-in project, in the folder it always had', () => {
  const dir = tmp(); const reg = start(dir);
  assert.deepEqual(reg.projects.map((p) => p.id), ['creatorstudio']);
  assert.equal(projects.folder(dir, reg.projects[0]), dir);
  assert.deepEqual(fs.readdirSync(dir), []);
});

test('projects: an added project survives a restart, and removing it deletes no file', () => {
  const dir = tmp();
  const { reg, project } = projects.add(start(dir), { repo: 'https://github.com/Some-Org/My.Repo.git', name: 'Mine', branch: '' });
  projects.save(dir, { ...reg, active: project.id });
  const again = start(dir);
  assert.equal(again.active, 'my-repo');
  assert.deepEqual(again.projects[1], { id: 'my-repo', name: 'Mine', repo: { owner: 'Some-Org', name: 'My.Repo', branch: 'main' } });
  const own = projects.folder(dir, again.projects[1]);
  fs.mkdirSync(own, { recursive: true }); fs.writeFileSync(path.join(own, 'x'), '1');
  const less = projects.remove(again, 'my-repo');
  assert.equal(less.active, 'creatorstudio');
  assert.ok(fs.existsSync(path.join(own, 'x')));
  assert.equal(projects.remove(less, 'creatorstudio'), less, 'the built-in project stays');
});

test('projects: a project of the same name never finds the folder of one that was taken off the list', () => {
  const dir = tmp();
  const first = projects.add(start(dir), { repo: 'a/thing' });
  const second = projects.add(projects.remove(first.reg, 'thing'), { repo: 'b/thing' });
  assert.equal(second.project.id, first.project.id, 'the short name is free again');
  assert.notEqual(projects.folder(dir, second.project), projects.folder(dir, first.project));
  assert.notEqual(projects.folder(dir, { ...first.project, repo: { ...first.project.repo, branch: 'dev' } }), projects.folder(dir, first.project));
  assert.equal(projects.folder(dir, projects.add(start(dir), { repo: 'A/Thing' }).project), projects.folder(dir, first.project), 'added again, it finds its own');
});

test('projects: a gate that becomes ready is announced with the name of its project', async () => {
  const told = [];
  const c = new Controller({ fetchFn: null, dir: tmp(), projectName: 'Other', notify: (n) => told.push(n) });
  const model = { ok: true, gates: [{ id: 'G', display: 'ready', title: 'T' }] };
  c._checkGates(model); c._checkGates(model);
  assert.deepEqual(told.map((t) => t.title), ['Other: time to film real videos']);
});

test('projects: bad input is refused, two projects never share a folder', () => {
  const reg = start(tmp());
  for (const repo of ['', 'x', 'a/b/c', '../..', 'a/..', 'a b/c', 'https://example.org/a/b', 'KasluBuilds/creatorstudio']) assert.ok(projects.add(reg, { repo }).error, repo);
  assert.ok(projects.add(reg, { repo: 'a/b', branch: '../x' }).error);
  assert.ok(projects.add(reg, { repo: 'a/b', name: 'n'.repeat(61) }).error);
  const one = projects.add(reg, { repo: 'a/thing' }).reg;
  const two = projects.add(one, { repo: 'b/thing' }).reg;
  const three = projects.add(two, { repo: 'b/con' }).reg;
  assert.deepEqual(three.projects.map((p) => p.id), ['creatorstudio', 'thing', 'thing-2', 'con-2']);
  let full = reg;
  for (let i = 0; full.projects.length < projects.MAX_PROJECTS; i += 1) full = projects.add(full, { repo: `a/p${i}` }).reg;
  assert.ok(projects.add(full, { repo: 'a/last' }).error);
});

test('projects: a damaged list is kept and said, a bad entry is left out', () => {
  const dir = tmp(); const file = path.join(dir, projects.FILE);
  fs.writeFileSync(file, '{"schema": 1, "proj');
  const reg = start(dir);
  assert.equal(reg.projects.length, 1); assert.match(reg.problem, /could not be read/);
  assert.equal(fs.readFileSync(`${file}.damaged`, 'utf8'), '{"schema": 1, "proj');
  const good = { id: 'ok', name: 'Ok', repo: { owner: 'a', name: 'b', branch: 'main' } };
  fs.writeFileSync(file, JSON.stringify({ schema: 1, active: 'gone', projects: [good, { ...good, id: '../../evil' }, { ...good, id: 'same-repo' }, null] }));
  const next = start(dir);
  assert.deepEqual(next.projects.map((p) => p.id), ['creatorstudio', 'ok']);
  assert.equal(next.active, 'creatorstudio'); assert.match(next.problem, /3 project/);
});

test('projects: the saved copy of one project is not used for another', () => {
  const dir = tmp(); store.saveSnapshot(dir, fixtureSnapshot());
  assert.ok(store.loadSnapshot(dir, 'KasluBuilds/CreatorStudio'));
  assert.equal(store.loadSnapshot(dir, 'someone/else'), null);
  const c = new Controller({ fetchFn: async () => { throw new TypeError('offline'); }, dir, repo: { owner: 'someone', name: 'else', branch: 'main' } });
  assert.equal(c.init().hasSnapshot, false);
});

test('projects: two projects are read side by side, each with its own figures and links', async () => {
  const f = makeTwoProjectFetch(REPO_ROOT);
  const [owner, name] = SECOND.repo.split('/');
  const a = new Controller({ fetchFn: f, dir: tmp() }); const b = new Controller({ fetchFn: f, dir: tmp(), repo: { owner, name, branch: 'main' } });
  const [sa, sb] = await Promise.all([a.refresh(), b.refresh()]);
  assert.equal(sa.connection.state, 'online'); assert.equal(sb.connection.state, 'online', sb.connection.lastError);
  assert.deepEqual(sb.model.milestones.map((m) => m.title), [SECOND.milestone]);
  assert.ok(!sa.model.milestones.some((m) => m.title === SECOND.milestone) && sa.model.milestones.length > 5);
  assert.ok(sb.model.sync.commitUrl.startsWith(`https://github.com/${SECOND.repo}/commit/`));
  assert.ok(sa.model.sync.commitUrl.startsWith('https://github.com/KasluBuilds/CreatorStudio/commit/'));
  assert.ok(buildModel(a.snapshot).sync.repoUrl.endsWith('CreatorStudio'), 'building one model does not change the next');
  const gone = await new Controller({ fetchFn: f, dir: tmp(), repo: { owner: 'no', name: 'such', branch: 'main' } }).refresh();
  assert.equal(gone.connection.state, 'error'); assert.equal(gone.model, null);
});

test('projects: links of the shown project open, links of a third one do not', () => {
  assert.ok(isAllowedLink('https://github.com/a/b/pull/1', 'a/b'));
  for (const bad of ['https://github.com/a/bc', 'https://github.com/a/b/x y', 'https://github.com/a/b/../../c/d', 'https://github.com/a/b/%2e%2e/c', 'https://github.com/a/b/..', 'https://github.com/a/b\\..', 'https://github.com/c/d', 'http://github.com/a/b']) assert.equal(isAllowedLink(bad, 'a/b'), false, bad);
  assert.equal(isAllowedLink('https://github.com/a/b'), false);
});

test('orbit: a snapshot of another project is refused, one without a project is marked', () => {
  const raw = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures', 'orbit', 'snapshot.json'), 'utf8'));
  const at = Date.parse(raw.generated_at) + 1000;
  const load = (project) => ({ status: 'ok', name: 's.json', data: project ? { ...raw, project: { label: 'OBSERVED', value: project, timestamp: raw.generated_at, source: 'git', freshness: 'live' } } : raw });
  const other = orbit.fromLoad(load('x/y'), at, 'a/b');
  assert.equal(other.state, 'invalid'); assert.equal(other.sections.length, 0); assert.match(other.message, /belongs to x\/y/);
  assert.match(orbit.fromLoad(load(null), at, 'a/b').message, /does not say which project/);
  const own = orbit.fromLoad(load('A/B'), at, 'a/b');
  assert.ok(own.sections.length > 5); assert.doesNotMatch(own.message, /which project/);
});
