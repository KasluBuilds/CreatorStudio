'use strict';
// Which addresses the app may open in the user's browser. Only public GitHub pages of the project that is shown, and of the app itself.
const { REPO } = require('./github');

const own = `${REPO.owner}/${REPO.name}`;
const allowed = (repo) => ['github.com', 'raw.githubusercontent.com'].map((host) => `https://${host}/${repo}`);

function isAllowedLink(url, repo = own) {
  if (typeof url !== 'string' || url.length >= 2048 || /\s/.test(url)) return false;
  if (/\/\.{1,2}(?:[/?#]|$)|%2e|\\/i.test(url)) return false;          // a way out of the repository's own address
  return [...allowed(own), ...allowed(repo)].some((base) => url === base || url.startsWith(`${base}/`));
}

module.exports = { isAllowedLink };
