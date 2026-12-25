'use strict';
// The Productions tab: a list of jobs and one job in full. It gets the view model of src/jobs.js. Text goes in through dom.js as
// text nodes only. The only actions are navigation, choosing the file and reading it again.
(function () {
  const D = (window.Dashboard = window.Dashboard || {});
  const { h } = D.dom;
  const { pill, card, empty, table, freshPill } = D.parts;

  const list = (items, cls) => h('ul', { class: `plain ${cls || ''}` }, items.map((i) => h('li', null, i)));
  const bar = (p) => (p ? h('div', null, h('progress', { max: p.total, value: p.done, 'aria-label': p.text }), ' ', p.text) : 'unknown');
  const some = (title, items) => (items.length ? card(title, list(items)) : null);
  const asks = (title, items) => (items.length ? card(title, list(items.map((q) => [h('strong', null, q.title), h('div', null, q.text), q.next ? h('div', null, h('code', { class: 'cmd' }, q.next)) : null]))) : null);

  function renderList(v) {
    if (!v.jobs.length) return card('Jobs', empty('The file lists no production.'));
    return h('section', { class: 'card' }, h('h2', null, `Jobs · ${v.jobs.length}`), table(['Production', 'Status', 'Finished stages', 'Now or next', 'Last change'], v.jobs.map((j) => [
      h('a', { class: 'link', href: `#/jobs?job=${encodeURIComponent(j.slug)}`, 'data-job': j.slug }, j.title), pill(j.statusText, j.pill), bar(j.progress),
      j.current || (j.status === 'damaged' ? j.reason : ''), j.updatedText])));
  }

  function renderJob(j) {
    const c = j.costs;
    return h('div', { class: 'job' },
      h('p', null, h('a', { class: 'link', href: '#/jobs' }, '← All productions')),
      h('section', { class: 'card' }, h('h1', { id: 'job-title' }, j.title), h('p', null, pill(j.statusText, j.pill), ` ${j.reason}`),
        j.progress ? h('p', null, bar(j.progress), h('span', { class: 'muted' }, ' This counts stages, not time: one can take seconds, another hours.')) : null,
        j.operation ? h('p', null, j.operation) : null,
        h('p', { class: 'muted' }, `Folder Projects/${j.slug}. Last change ${j.updatedText}.${j.retries ? ` ${j.retries} of ${j.attempts} stage attempts were repeats.` : ''}`)),
      j.next.length ? card('Next', h('p', { class: 'muted' }, 'Commands are run in the folder orchestrator.'), h('ol', null, j.next.map((n) => h('li', null, h('code', { class: 'cmd' }, n))))) : null,
      asks('Questions', j.questions), asks('To be checked by a person', j.approvals), asks('Failed', j.failed),
      j.stages.length ? card('Stages', table(['Stage', 'Status', 'Started', 'Took', 'Attempts'], j.stages.map((s) => [s.title, pill(s.statusText, s.pill), s.started, s.took, s.attempts]))) : null,
      j.stages.length ? h('div', { class: 'grid' },
        card('Files', j.outputs.length ? list(j.outputs.map((o) => [o.main ? h('strong', null, o.path) : o.path, ' ', o.ok ? h('span', { class: 'muted' }, o.text) : pill(o.text, 'blocked')])) : empty('No finished result yet.'),
          j.outputsLeftOut ? h('p', { class: 'muted' }, `${j.outputsLeftOut} more are not listed.`) : null),
        card('Quality control', j.quality.length ? list(j.quality.map((q) => [pill(q.pass ? 'pass' : 'look', q.pass ? 'done' : 'ready'), ` ${q.text}`])) : empty('Nothing has been checked yet.')),
        card('Costs', c ? h('div', null, h('p', { class: 'muted' }, 'The estimate and the charge are two figures for the same work. Do not add them.'), table(['', ''], c.rows),
          c.unknown.length ? h('div', null, h('h3', null, 'Not in the estimate'), list(c.unknown)) : null, c.note ? h('p', { class: 'muted' }, c.note) : null)
          : empty('No costs were recorded. That does not mean it was free.')),
        card('Warnings', j.warnings.length ? list(j.warnings) : empty('None recorded.'), j.warningsLeftOut ? h('p', { class: 'muted' }, `${j.warningsLeftOut} more are not listed.`) : null)) : null,
      some('Recent history', j.history),
      j.log.length ? card('Last log lines', h('pre', { class: 'log' }, j.log.join('\n'))) : null);
  }

  /** view: the view model from src/jobs.js; slug: the job to show, or nothing for the list. */
  D.views.renderJobs = function renderJobs(view, slug) {
    const v = view || { state: 'unconfigured', message: 'Nothing is known about the productions.', jobs: [], notes: [] };
    const cls = v.state === 'live' ? 'info' : (v.state === 'offline' || v.state === 'invalid') ? 'bad' : 'warn';
    const readable = ['live', 'cached', 'stale'].includes(v.state);
    const job = slug ? v.jobs.find((j) => j.slug === slug) : null;
    return h('div', { class: 'jobs', id: 'jobs' },
      h('div', { class: `banner banner-${cls}`, id: 'jobs-state', 'data-jobs-state': v.state }, freshPill(v.state), ` ${v.message}`, v.generatedAtText ? ` Written ${v.generatedAtText}.` : '', v.fileName ? ` File: ${v.fileName}.` : ''),
      h('p', null, h('button', { class: 'btn primary', id: 'jobs-select', type: 'button', onclick: () => window.dashboard.jobsSelect() }, 'Choose jobs file…'), ' ',
        h('button', { class: 'btn', id: 'jobs-reload', type: 'button', onclick: () => window.dashboard.jobsReload() }, 'Re-read file')),
      readable ? (job ? renderJob(job) : [slug ? card('Not in the file', empty('The file does not list this production any more.')) : null, renderList(v)])
        : card('How to get the file', h('p', null, 'In the folder orchestrator, run:'), h('p', null, h('code', { class: 'cmd' }, 'python -B -m jobs snapshot --out <file> --watch 10')), h('p', { class: 'muted' }, 'It reads the projects and changes nothing in them. Then choose the file here.')),
      readable && !job && v.notes.length ? card('Notes', list(v.notes)) : null);
  };
})();
