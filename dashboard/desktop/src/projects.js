'use strict';
// The projects this app can show. One is built in; others are added by the user. Every project has a folder of its own for its saved
// copy, notifications and chosen files, so nothing of one project can be read as another's. No network, no Electron. What is
// written is projects.json in the app's own user-data folder, never a repository.
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { atomicWrite } = require('./store');
const { REPO } = require('./github');

const FILE = 'projects.json';
const MAX_PROJECTS = 20;
const ID = /^[a-z0-9][a-z0-9-]{0,39}$/;
const OWNER = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$/;
const NAME = /^(?!\.{1,2}$)[A-Za-z0-9._-]{1,100}$/;
const BRANCH = /^(?!.*(?:\.\.|\/\/|@\{))[A-Za-z0-9][A-Za-z0-9._\/-]{0,99}$/;
const RESERVED = /^(?:con|prn|aux|nul|com\d|lpt\d)$/;          // not usable as a folder on Windows
const BUILT_IN = Object.freeze({ id: 'creatorstudio', name: 'Creator Studio', repo: REPO });

const repoText = (repo) => `${repo.owner}/${repo.name}`;

/** A record that is safe to use, or a sentence that says what is wrong with it. */
function check(raw) {
  if (!raw || typeof raw !== 'object') return 'not a project record';
  const name = typeof raw.name === 'string' ? raw.name.trim() : '';
  const r = raw.repo || {};
  if (!name || name.length > 60 || /[\u0000-\u001f]/.test(name)) return 'The name must have 1 to 60 characters.';
  if (typeof raw.id !== 'string' || !ID.test(raw.id) || RESERVED.test(raw.id)) return 'The project id may only have small letters, digits and hyphens.';
  if (!OWNER.test(r.owner || '') || !NAME.test(r.name || '')) return 'The repository must be written as owner/name.';
  if (!BRANCH.test(r.branch || '')) return 'The branch name is not valid.';
  return { id: raw.id, name, repo: { owner: r.owner, name: r.name, branch: r.branch } };
}

/** { active, projects, problem }. A missing or damaged file leaves the built-in project; a damaged one is kept beside it. */
function load(dir) {
  const only = { active: BUILT_IN.id, projects: [BUILT_IN], problem: null };
  const file = path.join(dir, FILE);
  let doc;
  try { doc = JSON.parse(fs.readFileSync(file, 'utf8')); } catch (err) {
    if (err.code === 'ENOENT') return only;
    doc = null;
  }
  if (!doc || doc.schema !== 1 || !Array.isArray(doc.projects)) {
    try { fs.copyFileSync(file, `${file}.damaged`); } catch (e) { /* the message below still tells */ }
    return { ...only, problem: `The list of projects could not be read. A copy is kept as ${FILE}.damaged.` };
  }
  const projects = [BUILT_IN];
  let skipped = 0;
  for (const raw of doc.projects.slice(0, MAX_PROJECTS)) {
    const p = check(raw);
    if (typeof p === 'string' || projects.some((q) => q.id === p.id || repoText(q.repo) === repoText(p.repo))) { skipped += 1; continue; }
    projects.push(p);
  }
  const active = projects.some((p) => p.id === doc.active) ? doc.active : BUILT_IN.id;
  return { active, projects, problem: skipped ? `${skipped} project(s) in the list were not valid and are not shown.` : null };
}

function save(dir, reg) {
  atomicWrite(path.join(dir, FILE), JSON.stringify({ schema: 1, active: reg.active, projects: reg.projects.filter((p) => p.id !== BUILT_IN.id) }, null, 2));
}

const slug = (name) => name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 34) || 'project';

/** Adds "owner/name". Returns { reg, project } or { error }. */
function add(reg, { name, repo, branch } = {}) {
  const parts = String(repo || '').trim().replace(/^https:\/\/github\.com\//, '').replace(/(?:\.git)?\/?$/, '').split('/');
  if (parts.length !== 2) return { error: 'The repository must be written as owner/name.' };
  const base = slug(parts[1]);
  const taken = (id) => RESERVED.test(id) || reg.projects.some((p) => p.id === id);
  let id = base;
  for (let n = 2; taken(id); n += 1) id = `${base}-${n}`;
  const p = check({ id, name: String(name || '').trim() || parts[1], repo: { owner: parts[0], name: parts[1], branch: String(branch || '').trim() || 'main' } });
  if (typeof p === 'string') return { error: p };
  if (reg.projects.some((q) => repoText(q.repo).toLowerCase() === repoText(p.repo).toLowerCase())) return { error: 'This repository is already in the list.' };
  if (reg.projects.length >= MAX_PROJECTS) return { error: `At most ${MAX_PROJECTS} projects can be listed.` };
  return { reg: { ...reg, projects: [...reg.projects, p] }, project: p };
}

/** Takes a project off the list. Its folder stays: nothing is deleted. The built-in one cannot be removed. */
function remove(reg, id) {
  if (id === BUILT_IN.id || !reg.projects.some((p) => p.id === id)) return reg;
  return { ...reg, active: reg.active === id ? BUILT_IN.id : reg.active, projects: reg.projects.filter((p) => p.id !== id) };
}

/** The folder belongs to the repository and branch, not to the place on the list: a project taken off the list leaves its folder
 *  behind, and another one of the same name must not find it. The built-in project keeps the folder it always had. */
function folder(dir, project) {
  if (project.id === BUILT_IN.id) return dir;
  const mark = crypto.createHash('sha256').update(`${repoText(project.repo).toLowerCase()}#${project.repo.branch}`).digest('hex').slice(0, 12);
  return path.join(dir, 'projects', `${slug(project.repo.name)}-${mark}`);
}

module.exports = { BUILT_IN, FILE, MAX_PROJECTS, check, load, save, add, remove, folder, repoText };
