'use strict';
// Read-only GitHub access for a PUBLIC repository. No login, no token, no credentials anywhere in this file.
//   - ref listing:  https://github.com/<owner>/<repo>/info/refs?service=git-upload-pack  (smart-HTTP advertisement; not
//     subject to the REST API's 60 requests per hour limit), with the REST API as a fallback;
//   - file content: https://raw.githubusercontent.com/<owner>/<repo>/<commit sha>/<path>  (pinned to a commit, so one
//     refresh sees one consistent state of the repository);
//   - update check: the public "latest release" endpoint.
// Every function takes the fetch implementation as a parameter so tests never touch the network.

const REPO = Object.freeze({ owner: 'KasluBuilds', name: 'CreatorStudio', branch: 'main' });
const urlOf = (repo) => `https://github.com/${repo.owner}/${repo.name}`;
const REPO_URL = urlOf(REPO);
const TIMEOUT_MS = 15000;

class GitHubError extends Error {
  constructor(message, { status = null, offline = false } = {}) {
    super(message);
    this.name = 'GitHubError';
    this.status = status;
    this.offline = offline;
  }
}

async function request(fetchFn, url, { headers = {}, timeoutMs = TIMEOUT_MS, retries = 1 } = {}) {
  let lastErr;
  for (let attempt = 0; attempt <= retries; attempt++) {
    const ctl = typeof AbortController === 'function' ? new AbortController() : null;
    const timer = ctl ? setTimeout(() => ctl.abort(), timeoutMs) : null;
    try {
      const res = await fetchFn(url, { headers: { 'User-Agent': 'CreatorStudioDashboard', ...headers }, signal: ctl ? ctl.signal : undefined });
      if (timer) clearTimeout(timer);
      if (res.status === 404) return { status: 404, res };
      if (res.status === 403 || res.status === 429) {
        throw new GitHubError(`GitHub refused the request (HTTP ${res.status}): rate limit or access policy`, { status: res.status });
      }
      if (!res.ok) throw new GitHubError(`GitHub answered HTTP ${res.status} for ${redact(url)}`, { status: res.status });
      return { status: res.status, res };
    } catch (err) {
      if (timer) clearTimeout(timer);
      lastErr = err instanceof GitHubError ? err
        : new GitHubError(err && err.name === 'AbortError' ? `Timed out after ${timeoutMs / 1000}s: ${redact(url)}`
          : `Network error: ${(err && err.message) || err}`, { offline: true });
      if (lastErr.status) break;               // an HTTP answer is not retried
    }
  }
  throw lastErr;
}

function redact(url) {
  return String(url).replace(/(token|access_token|key)=[^&]+/gi, '$1=***');
}

// ---------------------------------------------------------------- refs
/** Parse the git smart-HTTP ref advertisement (protocol v0). Returns { 'refs/heads/main': '<sha>', ... }. */
function parseInfoRefs(text) {
  const refs = {};
  let i = 0;
  while (i + 4 <= text.length) {
    const len = parseInt(text.slice(i, i + 4), 16);
    if (Number.isNaN(len)) throw new GitHubError('Malformed ref advertisement from GitHub');
    if (len === 0) { i += 4; continue; }
    const payload = text.slice(i + 4, i + len);
    i += len;
    if (payload.startsWith('#')) continue;
    const line = payload.split('\0')[0].replace(/\n$/, '');
    const sp = line.indexOf(' ');
    if (sp !== 40) continue;
    const sha = line.slice(0, 40);
    const name = line.slice(41);
    if (!/^[0-9a-f]{40}$/.test(sha) || !name.startsWith('refs/') || name.endsWith('^{}')) continue;
    refs[name] = sha;
  }
  return refs;
}

async function fetchRefsViaGit(fetchFn, repo = REPO) {
  const { res } = await request(fetchFn, `${urlOf(repo)}/info/refs?service=git-upload-pack`);
  return parseInfoRefs(await res.text());
}

async function fetchRefsViaApi(fetchFn, repo = REPO) {
  const { res, status } = await request(fetchFn, `https://api.github.com/repos/${repo.owner}/${repo.name}/git/matching-refs/heads/`,
    { headers: { Accept: 'application/vnd.github+json' } });
  if (status === 404) throw new GitHubError('Repository not found (is it still public?)', { status: 404 });
  const list = await res.json();
  if (!Array.isArray(list)) throw new GitHubError('Unexpected answer from the GitHub API');
  const refs = {};
  for (const r of list) if (r && typeof r.ref === 'string' && r.object && /^[0-9a-f]{40}$/.test(r.object.sha)) refs[r.ref] = r.object.sha;
  return refs;
}

async function fetchRefs(fetchFn, repo = REPO) {
  try {
    const refs = await fetchRefsViaGit(fetchFn, repo);
    if (Object.keys(refs).length) return { refs, via: 'git' };
  } catch (err) {
    if (err.offline) throw err;               // no network at all: do not try again through another door
  }
  return { refs: await fetchRefsViaApi(fetchFn, repo), via: 'api' };
}

// ---------------------------------------------------------------- files
function safePath(p) {
  if (typeof p !== 'string' || !p || p.startsWith('/') || p.includes('..') || p.includes('\\') || /[?#]/.test(p)) {
    throw new GitHubError(`Refusing an unsafe repository path: ${p}`);
  }
  return p.split('/').map(encodeURIComponent).join('/');
}

/** Raw text of a repository file at a commit, or null when the file does not exist there. */
async function fetchFile(fetchFn, sha, path, repo = REPO) {
  if (!/^[0-9a-f]{40}$/.test(sha)) throw new GitHubError('A full commit SHA is required to read files');
  const url = `https://raw.githubusercontent.com/${repo.owner}/${repo.name}/${sha}/${safePath(path)}`;
  const { res, status } = await request(fetchFn, url);
  if (status === 404) return null;
  return res.text();
}

/** Releases of the app itself: always this app's own repository, whichever project is shown. */
async function fetchLatestRelease(fetchFn) {
  try {
    const { res, status } = await request(fetchFn, `https://api.github.com/repos/${REPO.owner}/${REPO.name}/releases/latest`,
      { headers: { Accept: 'application/vnd.github+json' }, retries: 0 });
    if (status === 404) return null;
    const j = await res.json();
    return j && typeof j.tag_name === 'string' ? { tag: j.tag_name, url: typeof j.html_url === 'string' ? j.html_url : `${REPO_URL}/releases` } : null;
  } catch (err) {
    return null;                              // an update check must never break a refresh
  }
}

const MAX_PULLS = 30;

/** Newest open pull requests { list: [{ number, title, url, sha }], more }, or null when GitHub does not answer: it is an extra, not a need. */
async function fetchOpenPulls(fetchFn, limit = MAX_PULLS, repo = REPO) {
  try {
    const { res, status } = await request(fetchFn, `https://api.github.com/repos/${repo.owner}/${repo.name}/pulls?state=open&per_page=${limit}`,
      { headers: { Accept: 'application/vnd.github+json' }, retries: 0 });
    if (status === 404) return null;
    const list = await res.json();
    if (!Array.isArray(list)) return null;
    const own = list.filter((p) => p && Number.isInteger(p.number) && p.head && /^[0-9a-f]{40}$/.test(p.head.sha || '')
      && p.head.repo && String(p.head.repo.full_name).toLowerCase() === `${repo.owner}/${repo.name}`.toLowerCase())
      .map((p) => ({ number: p.number, title: String(p.title || ''), url: `${urlOf(repo)}/pull/${p.number}`, sha: p.head.sha }));
    return { list: own, more: list.length >= limit };
  } catch (err) {
    return null;
  }
}

/** The commit a pull request's branch started from (its merge base with main), or null when GitHub does not say. */
async function fetchMergeBase(fetchFn, main, sha, repo = REPO) {
  try {
    const { res, status } = await request(fetchFn, `https://api.github.com/repos/${repo.owner}/${repo.name}/compare/${main}...${sha}?per_page=1`,
      { headers: { Accept: 'application/vnd.github+json' }, retries: 0 });
    if (status === 404) return null;
    const j = await res.json();
    return j && j.merge_base_commit && /^[0-9a-f]{40}$/.test(j.merge_base_commit.sha || '') ? j.merge_base_commit.sha : null;
  } catch (err) {
    return null;
  }
}

module.exports = { urlOf, fetchOpenPulls, fetchMergeBase, REPO, REPO_URL, GitHubError, parseInfoRefs, fetchRefs, fetchRefsViaGit, fetchRefsViaApi, fetchFile, fetchLatestRelease, safePath, request };
