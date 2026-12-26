'use strict';
const { app, BrowserWindow, ipcMain, shell, Notification, net, session, nativeTheme, dialog } = require('electron');
const path = require('path');
const { Controller, AUTO_REFRESH_MS } = require('./src/controller');
const { isAllowedLink } = require('./src/links');
const theme = require('./src/theme');
const orbit = require('./src/orbit');
const orbitFile = require('./src/orbit-file');
const jobs = require('./src/jobs');
const projects = require('./src/projects');

const args = process.argv.slice(1);
const flag = (n) => args.includes(n);
const opt = (n) => { const a = args.find((x) => x.startsWith(`${n}=`)); return a ? a.slice(n.length + 1) : null; };
const SELFTEST = flag('--selftest');
if (opt('--userdata')) app.setPath('userData', path.resolve(opt('--userdata')));
if (SELFTEST) app.disableHardwareAcceleration();          // software rendering: screenshots work on any machine
app.setAppUserModelId('studio.creator.dashboard');

let win = null;
let controller = null;
let timer = null;
let themeMode = theme.DEFAULT_MODE;
let registry = null;                   // the projects of the list and the one that is shown (src/projects.js)
let jobsPath = null;                   // the snapshot of the Productions tab, written by orchestrator/jobs (read-only): chosen by the user or --jobs=<file>
let orbitPath = null;                  // the snapshot file Orbit reads (read-only): chosen by the user or --orbit=<file>

const current = () => registry.projects.find((p) => p.id === registry.active);
const projectDir = () => projects.folder(app.getPath('userData'), current());
const linkOk = (url) => isAllowedLink(url, projects.repoText(current().repo));

function projectList() {
  return { active: registry.active, name: current().name, problem: registry.problem,
    list: registry.projects.map((p) => ({ id: p.id, name: p.name, repo: projects.repoText(p.repo), branch: p.repo.branch, builtIn: p.id === projects.BUILT_IN.id })) };
}

/** Shows a project: its own folder, saved copy, files and reader. An answer that is still on its way for the one before is dropped on arrival. */
function openProject(fetchFn, { orbitArg = null, jobsArg = null } = {}) {
  const c = new Controller({
    fetchFn, dir: projectDir(), repo: current().repo, onChange: (state) => { if (controller === c) send(state); },
    projectName: current().name,           // a project that is no longer on screen still tells: the message names it and comes only once
    notify: ({ title, body }) => { if (Notification.isSupported()) new Notification({ title, body }).show(); },
  });
  c.appVersion = app.getVersion();
  orbitPath = orbitArg || orbitFile.loadSetting(projectDir());
  jobsPath = jobsArg || orbitFile.loadSetting(projectDir(), orbitFile.JOBS_SETTING_FILE);
  controller = c;
  c.init();
  return c;
}

/** The three things the page may ask for. Answers with a sentence when something is wrong, otherwise ''. */
function projectAction(fetchFn, action, arg) {
  const dir = app.getPath('userData');
  const before = registry.active;
  let next = registry;
  if (action === 'add') {
    const r = projects.add(registry, arg && typeof arg === 'object' ? arg : {});
    if (r.error) return r.error;
    next = { ...r.reg, active: r.project.id };
  } else if (action === 'select' && registry.projects.some((p) => p.id === arg)) next = { ...registry, active: arg };
  else if (action === 'remove') next = projects.remove(registry, arg);
  if (next === registry) return 'Nothing was changed.';
  try { projects.save(dir, next); } catch (err) { return 'The list of projects could not be saved, so nothing was changed.'; }
  registry = { ...next, problem: null };
  if (registry.active !== before) openProject(fetchFn).refresh();
  send(controller.getState());
  return '';
}

/** The state sent to the page: the controller's state plus the appearance choice (presentation only). */
function withTheme(state) {
  return { ...state, theme: themeMode, resolvedTheme: nativeTheme.shouldUseDarkColors ? 'dark' : 'light', orbit: orbit.fromLoad(orbitFile.load(orbitPath), Date.now(), projects.repoText(current().repo)), projects: projectList(), jobs: jobs.fromLoad(orbitFile.load(jobsPath, orbitFile.JOBS_MAX_BYTES)) };
}

function send(state) {
  if (win && !win.isDestroyed()) win.webContents.send('state:changed', withTheme(state));
  if (win && !win.isDestroyed() && state.attention && state.attention.length && !win.isFocused()) win.flashFrame(true);
}

function makeFetch() {
  if (opt('--fixture')) return require('./src/fixture').makeTwoProjectFetch(path.resolve(opt('--fixture')), 400);
  if (flag('--offline')) return async () => { throw new TypeError('fetch failed (simulated offline)'); };
  return (url, init) => net.fetch(url, init);
}

function createWindow() {
  win = new BrowserWindow({
    width: 1440, height: 940, minWidth: 980, minHeight: 640, backgroundColor: nativeTheme.shouldUseDarkColors ? '#0a0f1d' : '#f3f6fc', title: 'Orbit · Creator Studio Dashboard', show: true,
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false, sandbox: true,
      webSecurity: true, spellcheck: false, devTools: !app.isPackaged || SELFTEST },
  });
  win.removeMenu();
  win.webContents.setWindowOpenHandler(({ url }) => { if (linkOk(url)) shell.openExternal(url); return { action: 'deny' }; });
  win.webContents.on('will-navigate', (e, url) => { if (!url.startsWith('file://')) { e.preventDefault(); if (linkOk(url)) shell.openExternal(url); } });
  win.on('focus', () => win.flashFrame(false));
  win.webContents.on('before-input-event', (event, input) => {          // F5 or Ctrl+R refreshes the data
    if (input.type === 'keyDown' && (input.key === 'F5' || (input.control && input.key.toLowerCase() === 'r'))) { event.preventDefault(); controller.refresh(); }
  });
  win.loadFile(path.join(__dirname, 'ui', 'index.html'));
}

async function start() {
  await app.whenReady();
  session.defaultSession.setPermissionRequestHandler((_wc, _perm, cb) => cb(false));
  const fetchFn = makeFetch();
  registry = projects.load(app.getPath('userData'));
  openProject(fetchFn, { orbitArg: opt('--orbit') && path.resolve(opt('--orbit')), jobsArg: opt('--jobs') && path.resolve(opt('--jobs')) });
  themeMode = theme.load(app.getPath('userData'));
  theme.apply(nativeTheme, themeMode);               // before the window exists, so the first paint is already themed
  nativeTheme.on('updated', () => send(controller.getState()));     // Windows switched light/dark while in System mode

  ipcMain.handle('state:get', () => withTheme(controller.getState()));
  ipcMain.handle('state:refresh', () => controller.refresh());
  ipcMain.handle('theme:set', (_e, mode) => {
    if (!theme.MODES.includes(mode)) return withTheme(controller.getState());
    themeMode = theme.save(app.getPath('userData'), mode);
    theme.apply(nativeTheme, themeMode);
    const state = withTheme(controller.getState());
    send(controller.getState());
    return state;
  });
  ipcMain.handle('project:do', (_e, action, arg) => projectAction(fetchFn, action, arg));
  ipcMain.handle('orbit:reload', () => { send(controller.getState()); return withTheme(controller.getState()); });
  ipcMain.handle('orbit:select', async () => {          // the user picks a file; it is only ever read
    const dir = projectDir();
    const r = await dialog.showOpenDialog(win, { title: 'Choose the Orbit snapshot file', properties: ['openFile'], filters: [{ name: 'Orbit snapshot (JSON)', extensions: ['json'] }] });
    if (!r.canceled && r.filePaths[0]) { orbitFile.saveSetting(dir, r.filePaths[0]); if (dir === projectDir()) orbitPath = r.filePaths[0]; }
    send(controller.getState());
    return withTheme(controller.getState());
  });
  ipcMain.handle('jobs:reload', () => { send(controller.getState()); return withTheme(controller.getState()); });
  ipcMain.handle('jobs:select', async () => {
    const dir = projectDir();
    const r = await dialog.showOpenDialog(win, { title: 'Choose the jobs snapshot file', properties: ['openFile'], filters: [{ name: 'Jobs snapshot (JSON)', extensions: ['json'] }] });
    if (!r.canceled && r.filePaths[0]) { orbitFile.saveSetting(dir, r.filePaths[0], orbitFile.JOBS_SETTING_FILE); if (dir === projectDir()) jobsPath = r.filePaths[0]; }
    send(controller.getState());
    return withTheme(controller.getState());
  });
  ipcMain.handle('link:open', async (_e, url) => { if (linkOk(url)) { await shell.openExternal(url); return true; } return false; });

  createWindow();
  win.webContents.once('did-finish-load', () => {
    const first = controller.refresh();            // refresh on open; the saved snapshot (if any) is already on screen
    if (SELFTEST) {
      const { runSelftest } = require('./src/selftest');
      first.then(() => runSelftest({ app, win, getController: () => controller, opts: { leaveProjects: flag('--leave-projects'), expectProjects: Number(opt('--expect-projects')) || 0, orbit: () => withTheme(controller.getState()).orbit, fixture: !!opt('--fixture'), projects: () => projectList(), jobs: () => withTheme(controller.getState()).jobs, out: opt('--out'), offline: flag('--offline'), expectTheme: opt('--expect-theme'), leaveTheme: flag('--leave-theme') } }))
        .catch((err) => { console.error('selftest crashed:', err); app.exit(2); });
    }
  });
  if (!SELFTEST) timer = setInterval(() => controller.refresh(), AUTO_REFRESH_MS);
}

if (!SELFTEST && !app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });
  app.on('window-all-closed', () => { if (timer) clearInterval(timer); app.quit(); });
  start();
}
