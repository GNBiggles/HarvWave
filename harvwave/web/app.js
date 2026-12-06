/* HarvWave UI - no framework, no build step. */
'use strict';

const state = {
  results: [],
  selected: new Set(),
  lastClickedIndex: null,
  jobs: new Map(),
  settings: null,
  profiles: [],
  providers: [],
  layouts: {},
  activeProviders: new Set(),
  searching: false,
  view: 'search',
  recentSearches: [],
};

const RECENT_KEY = 'harvwave.recentSearches';
const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};
const icon = (paths, cls) => {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  svg.innerHTML = paths;
  const wrap = el('span', cls || 'row-icon');
  wrap.appendChild(svg);
  return wrap;
};

const ICONS = {
  note: '<circle cx="7" cy="18" r="3"/><circle cx="18" cy="15" r="3"/><path d="M10 18V6l11-2v11"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.6-3.6"/>',
  file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
};

function toast(message, kind) {
  const node = el('div', 'toast' + (kind ? ' ' + kind : ''), message);
  $('toasts').appendChild(node);
  setTimeout(() => node.remove(), kind === 'error' ? 9000 : 5000);
}

async function api(path, options) {
  const opts = Object.assign({}, options);
  if (!(opts.body instanceof FormData)) {
    opts.headers = Object.assign({ 'Content-Type': 'application/json' }, opts.headers);
  }
  const response = await fetch(path, opts);
  let payload = null;
  try { payload = await response.json(); } catch (_) { /* empty body */ }
  if (!response.ok) {
    const detail = (payload && (payload.detail || payload.message)) || response.statusText || 'Request failed';
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return payload;
}

const fmtBytes = (n) => {
  if (!n) return '';
  if (n < 1024 * 1024) return (n / 1024).toFixed(0) + ' KB';
  if (n < 1024 * 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + ' MB';
  return (n / (1024 * 1024 * 1024)).toFixed(2) + ' GB';
};

function fmtWhen(seconds) {
  if (!seconds) return '';
  const diff = Date.now() / 1000 - seconds;
  if (diff < 90) return 'just now';
  if (diff < 3600) return Math.round(diff / 60) + ' mins ago';
  if (diff < 86400) { const h = Math.round(diff / 3600); return h + (h === 1 ? ' hour ago' : ' hours ago'); }
  const d = Math.round(diff / 86400);
  if (d < 30) return d + (d === 1 ? ' day ago' : ' days ago');
  return new Date(seconds * 1000).toLocaleDateString();
}

/* ------------------------------------------------------------------ boot */

async function boot() {
  wireEvents();
  loadRecentSearches();
  try {
    const [health, meta, settings] = await Promise.all([
      api('/api/health'), api('/api/profiles'), api('/api/settings'),
    ]);
    state.profiles = meta.profiles;
    state.providers = meta.providers;
    state.layouts = meta.layouts;
    state.settings = settings;
    state.activeProviders = new Set(settings.providers);
    $('version-line').textContent = 'v' + health.version;
    renderHealth(health);
    renderProviderChips();
    renderProfileOptions();
    renderLayoutOptions();
    fillSettingsForm();
    $('usb-target').value = settings.usb_target || '';
    $('converter-output').value = settings.output_dir;
    if (!health.ffmpeg) {
      toast('ffmpeg was not found. HarvWave needs it to convert audio - see the README.', 'error');
    }
  } catch (err) {
    toast('Could not reach the HarvWave service: ' + err.message, 'error');
    return;
  }
  refreshJobs();
  openEventStream();
  loadRecentActivity();
  $('search-input').focus();
}

function renderHealth(health) {
  const list = $('health-facts');
  list.textContent = '';
  const fact = (label, value, good) => {
    const li = el('li');
    li.appendChild(el('span', null, label));
    li.appendChild(el('b', good === undefined ? null : (good ? 'ok' : 'bad'), value));
    list.appendChild(li);
  };
  fact('ffmpeg', health.ffmpeg ? 'ready' : 'not found', health.ffmpeg);
  fact('yt-dlp', health.yt_dlp);
  fact('Python', health.python);
  fact('System', health.platform);
  fact('Output folder', health.output_writable ? 'writable' : 'not writable', health.output_writable);
  fact('Converted so far', String(health.library_count));
}

/* ------------------------------------------------------------------ nav */

function showView(name) {
  state.view = name;
  document.querySelectorAll('.view').forEach((view) => {
    view.hidden = view.id !== 'view-' + name;
  });
  document.querySelectorAll('.nav-item').forEach((item) => {
    item.classList.toggle('is-active', item.dataset.view === name);
  });
  window.scrollTo({ top: 0, behavior: 'auto' });
  if (name === 'library') { loadLibrary(); loadDrives(); }
  if (name === 'search') loadRecentActivity();
  // The diagnostics were read at startup; refresh them rather than show a
  // count that stopped being true several conversions ago.
  if (name === 'settings') api('/api/health').then(renderHealth).catch(() => {});
}

/* ---------------------------------------------------------------- search */

function loadRecentSearches() {
  try {
    state.recentSearches = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]');
  } catch (_) {
    state.recentSearches = [];
  }
  renderRecentSearches();
}

function rememberSearch(query) {
  state.recentSearches = [
    { query, at: Date.now() / 1000 },
    ...state.recentSearches.filter((r) => r.query !== query),
  ].slice(0, 5);
  try { localStorage.setItem(RECENT_KEY, JSON.stringify(state.recentSearches)); } catch (_) { /* private mode */ }
  renderRecentSearches();
}

function renderRecentSearches() {
  const host = $('recent-searches');
  host.textContent = '';
  $('recent-searches-block').hidden = state.recentSearches.length === 0;
  state.recentSearches.forEach((entry) => {
    const row = el('li', 'row clickable');
    row.appendChild(icon(ICONS.search));
    const main = el('div', 'row-main');
    main.appendChild(el('div', 'row-title', entry.query));
    row.appendChild(main);
    row.appendChild(el('div', 'row-meta', fmtWhen(entry.at)));
    row.addEventListener('click', () => {
      $('search-input').value = entry.query;
      doSearch(new Event('submit'));
    });
    host.appendChild(row);
  });
}

async function loadRecentActivity() {
  try {
    const { tracks } = await api('/api/library/recent?limit=5');
    const host = $('recent-activity');
    host.textContent = '';
    $('recent-activity-block').hidden = tracks.length === 0;
    tracks.forEach((track) => {
      const row = el('li', 'row');
      row.appendChild(icon(ICONS.note));
      const main = el('div', 'row-main');
      main.appendChild(el('div', 'row-title', [track.artist, track.title].filter(Boolean).join(' - ') || track.name));
      main.appendChild(el('div', 'row-sub', track.name));
      row.appendChild(main);
      const meta = el('div', 'row-meta');
      const pill = el('span', 'pill done');
      pill.appendChild(el('span', 'dot'));
      pill.appendChild(el('span', null, 'Converted'));
      meta.append(pill, el('span', null, fmtBytes(track.size_bytes)), el('span', null, fmtWhen(track.created_at)));
      row.appendChild(meta);
      host.appendChild(row);
    });
  } catch (_) { /* the panel is optional */ }
}

async function doSearch(event) {
  if (event && event.preventDefault) event.preventDefault();
  const query = $('search-input').value.trim();
  if (!query || state.searching) return;
  state.searching = true;
  showView('search');
  const status = $('search-status');
  status.className = 'status';
  status.textContent = '';
  status.appendChild(el('span', 'spin'));
  status.appendChild(el('span', null, ' Searching…'));

  try {
    const data = await api('/api/search', {
      method: 'POST',
      body: JSON.stringify({ query, providers: [...state.activeProviders] }),
    });
    state.results = data.results || [];
    state.selected.clear();
    state.lastClickedIndex = null;
    renderResults();
    rememberSearch(query);
    $('home-blocks').hidden = true;
    $('search-hero').hidden = true;
    $('results-block').hidden = false;

    const bits = [data.link ? state.results.length + ' track(s) from that link' : state.results.length + ' results'];
    (data.errors || []).forEach((e) => bits.push(e.provider + ': ' + e.error));
    status.className = 'status' + ((data.errors || []).length ? ' error' : '');
    status.textContent = bits.join(' · ');
    if (!state.results.length) status.textContent = 'Nothing found. Try different words, or paste a link.';
  } catch (err) {
    status.className = 'status error';
    status.textContent = err.message;
  } finally {
    state.searching = false;
  }
}

function renderProviderChips() {
  const host = $('providers');
  host.textContent = '';
  state.providers.forEach((provider) => {
    const chip = el('button', 'chip', provider.label);
    chip.type = 'button';
    chip.title = provider.note;
    chip.setAttribute('aria-pressed', state.activeProviders.has(provider.key) ? 'true' : 'false');
    chip.addEventListener('click', () => {
      if (state.activeProviders.has(provider.key)) state.activeProviders.delete(provider.key);
      else state.activeProviders.add(provider.key);
      if (state.activeProviders.size === 0) {
        state.activeProviders.add(provider.key);
        toast('Keep at least one source switched on.', 'warn');
      }
      renderProviderChips();
    });
    host.appendChild(chip);
  });
}

function renderProfileOptions() {
  [$('profile-quick'), $('set-profile'), $('profile-converter')].forEach((select) => {
    select.textContent = '';
    state.profiles.forEach((profile) => {
      const option = el('option', null, profile.label);
      option.value = profile.key;
      select.appendChild(option);
    });
    select.value = state.settings.profile;
  });
  updateProfileHint();
}

function describeProfile(key) {
  const profile = state.profiles.find((p) => p.key === key);
  return profile ? profile.description : '';
}

function updateProfileHint() {
  $('profile-hint').textContent = describeProfile($('profile-quick').value);
  $('set-profile-desc').textContent = describeProfile($('set-profile').value);
  $('converter-hint').textContent = describeProfile($('profile-converter').value);
}

function renderLayoutOptions() {
  const select = $('usb-layout');
  select.textContent = '';
  Object.entries(state.layouts).forEach(([key, label]) => {
    const option = el('option', null, label);
    option.value = key;
    select.appendChild(option);
  });
  select.value = state.settings.usb_layout || 'flat';
}

/* Artwork is often missing. Show a placeholder rather than an empty box, and
   swap to it if the image 404s or the source blocks hotlinking. */
function makeThumb(track) {
  const placeholder = () => {
    const box = el('div', 'thumb thumb-empty');
    box.setAttribute('aria-hidden', 'true');
    box.textContent = '♪';
    return box;
  };
  if (!track.thumbnail) return placeholder();
  const img = el('img', 'thumb');
  img.loading = 'lazy';
  img.alt = '';
  img.referrerPolicy = 'no-referrer';
  img.src = track.thumbnail;
  img.addEventListener('error', () => { img.replaceWith(placeholder()); }, { once: true });
  return img;
}

const providerLabel = (key) => {
  const found = state.providers.find((p) => p.key === key);
  return found ? found.label : key;
};

function renderResults() {
  const host = $('results');
  host.textContent = '';
  state.results.forEach((track, index) => {
    const row = el('li', 'result');
    row.setAttribute('aria-selected', 'false');

    const box = el('input');
    box.type = 'checkbox';
    box.setAttribute('aria-label', 'Select ' + track.title);

    const main = el('div', 'result-main');
    main.appendChild(el('div', 'result-title', track.title));
    const sub = [track.display_artist];
    if (track.album) sub.push(track.album);
    if (track.uploader && track.uploader !== track.display_artist) sub.push(track.uploader);
    main.appendChild(el('div', 'result-sub', sub.filter(Boolean).join(' · ')));

    const meta = el('div', 'result-meta');
    meta.appendChild(el('span', null, track.duration_label));
    meta.appendChild(el('span', 'tag ' + track.provider, providerLabel(track.provider)));

    row.append(box, makeThumb(track), main, meta);
    row.addEventListener('click', (ev) => {
      if (ev.target !== box) ev.preventDefault();
      handleRowClick(index, ev);
    });
    host.appendChild(row);
  });
  syncSelectionUI();
}

function handleRowClick(index, ev) {
  const id = state.results[index].id;
  if (ev.shiftKey && state.lastClickedIndex !== null) {
    const [from, to] = [state.lastClickedIndex, index].sort((a, b) => a - b);
    const turningOn = !state.selected.has(id);
    for (let i = from; i <= to; i += 1) {
      if (turningOn) state.selected.add(state.results[i].id);
      else state.selected.delete(state.results[i].id);
    }
  } else if (state.selected.has(id)) {
    state.selected.delete(id);
  } else {
    state.selected.add(id);
  }
  state.lastClickedIndex = index;
  syncSelectionUI();
}

function syncSelectionUI() {
  const rows = $('results').children;
  state.results.forEach((track, index) => {
    const row = rows[index];
    if (!row) return;
    const on = state.selected.has(track.id);
    row.setAttribute('aria-selected', on ? 'true' : 'false');
    row.querySelector('input').checked = on;
  });
  const count = state.selected.size;
  $('select-count').textContent = count === 1 ? '1 selected' : count + ' selected';
  $('btn-convert').disabled = count === 0;
  $('btn-convert').textContent = count ? 'Convert ' + count + ' selected' : 'Convert selected';
  const all = $('select-all');
  all.checked = count > 0 && count === state.results.length;
  all.indeterminate = count > 0 && count < state.results.length;
}

async function convertSelected() {
  const tracks = state.results.filter((t) => state.selected.has(t.id));
  if (!tracks.length) return;
  try {
    await applyProfile($('profile-quick').value);
    await api('/api/queue', { method: 'POST', body: JSON.stringify({ tracks }) });
    toast('Queued ' + tracks.length + ' track' + (tracks.length === 1 ? '' : 's') + '.');
    state.selected.clear();
    syncSelectionUI();
    showView('downloads');
  } catch (err) {
    toast('Could not queue those tracks: ' + err.message, 'error');
  }
}

async function applyProfile(profile) {
  if (profile === state.settings.profile) return;
  const saved = await api('/api/settings', { method: 'PUT', body: JSON.stringify({ profile }) });
  state.settings = saved.settings;
  [$('profile-quick'), $('set-profile'), $('profile-converter')].forEach((s) => { s.value = profile; });
  updateProfileHint();
}

/* ----------------------------------------------------------------- queue */

async function refreshJobs() {
  try { applySnapshot(await api('/api/jobs')); } catch (_) { /* the stream catches up */ }
}

function applySnapshot(snapshot) {
  state.jobs.clear();
  (snapshot.jobs || []).forEach((job) => state.jobs.set(job.id, job));
  renderQueue();
}

function openEventStream() {
  const source = new EventSource('/api/events');
  source.onmessage = (event) => {
    let payload;
    try { payload = JSON.parse(event.data); } catch (_) { return; }
    if (payload.type === 'snapshot') applySnapshot(payload);
    else if (payload.type === 'job') {
      const previous = state.jobs.get(payload.job.id);
      state.jobs.set(payload.job.id, payload.job);
      renderQueue();
      if (payload.job.state === 'done' && (!previous || previous.state !== 'done')) {
        if (state.view === 'search') loadRecentActivity();
        if (state.view === 'library') loadLibrary();
      }
    } else if (payload.type === 'cleared') {
      (payload.ids || []).forEach((id) => state.jobs.delete(id));
      renderQueue();
    }
  };
  source.onerror = () => { /* EventSource retries on its own */ };
}

const STAGE_LABEL = {
  queued: 'Waiting', starting: 'Starting', resolving: 'Finding audio',
  downloading: 'Downloading', converting: 'Converting', analysing: 'Analysing',
  done: 'Converted', failed: 'Failed', cancelled: 'Stopped',
  skipped: 'Already had it', duplicate: 'Duplicate',
};
const STATE_CLASS = {
  queued: 'waiting', running: 'working', done: 'done',
  error: 'failed', cancelled: 'waiting', skipped: 'skipped',
};

function renderQueue() {
  const host = $('queue');
  host.textContent = '';
  const jobs = [...state.jobs.values()].sort((a, b) => a.created_at - b.created_at);
  $('queue-empty').hidden = jobs.length > 0;

  let active = 0, done = 0, failed = 0, bytes = 0;
  jobs.forEach((job) => {
    if (job.state === 'queued' || job.state === 'running') active += 1;
    if (job.state === 'done' || job.state === 'skipped') { done += 1; bytes += job.size_bytes || 0; }
    if (job.state === 'error') failed += 1;
    host.appendChild(renderJob(job));
  });

  const badge = $('nav-badge');
  badge.hidden = active === 0;
  badge.textContent = String(active);
  const summary = [];
  if (active) summary.push(active + ' in progress');
  if (done) summary.push(done + ' finished' + (bytes ? ' (' + fmtBytes(bytes) + ')' : ''));
  if (failed) summary.push(failed + ' failed');
  $('queue-summary').textContent = summary.join(' · ') || 'Nothing in the queue.';
  document.title = active ? 'HarvWave (' + active + ')' : 'HarvWave';
}

function renderJob(job) {
  const row = el('li', 'row ' + (STATE_CLASS[job.state] || ''));
  row.appendChild(icon(job.track.provider === 'file' ? ICONS.file : ICONS.note));

  const main = el('div', 'row-main');
  main.appendChild(el('div', 'row-title', job.track.title));
  const sub = [job.track.artist, job.track.provider === 'file' ? 'local file' : providerLabel(job.track.provider)];
  main.appendChild(el('div', 'row-sub', sub.filter(Boolean).join(' · ')));

  if (job.state === 'running' || job.state === 'queued') {
    const bar = el('div', 'bar');
    const fill = el('i');
    fill.style.width = Math.round((job.progress || 0) * 100) + '%';
    bar.appendChild(fill);
    main.appendChild(bar);
    if (job.detail) main.appendChild(el('div', 'row-note', job.detail));
  }
  if (job.state === 'done') {
    if (job.output_name) main.appendChild(el('div', 'row-note', job.output_name));
    if (job.quality_note) main.appendChild(el('div', 'row-note', job.quality_note));
    if (job.resolved_from) main.appendChild(el('div', 'row-note', 'Audio from ' + job.resolved_from));
  }
  if (job.state === 'skipped') main.appendChild(el('div', 'row-note', job.detail || 'Already converted'));
  if (job.state === 'error') main.appendChild(el('div', 'row-note error', job.error));
  (job.warnings || []).forEach((w) => main.appendChild(el('div', 'row-note', '⚠ ' + w)));
  row.appendChild(main);

  const meta = el('div', 'row-meta');
  const pill = el('span', 'pill ' + (STATE_CLASS[job.state] || ''));
  pill.appendChild(el('span', 'dot'));
  pill.appendChild(el('span', null, STAGE_LABEL[job.stage] || job.state));
  meta.appendChild(pill);
  if (job.state === 'running' && job.progress) {
    meta.appendChild(el('span', null, Math.round(job.progress * 100) + '%'));
  }
  if (job.size_bytes) meta.appendChild(el('span', null, fmtBytes(job.size_bytes)));

  if (job.state === 'running' || job.state === 'queued') {
    meta.appendChild(actionButton('Stop', () => api('/api/jobs/' + job.id + '/cancel', { method: 'POST' })));
  }
  if (job.state === 'error' || job.state === 'cancelled') {
    meta.appendChild(actionButton('Try again', () => api('/api/jobs/' + job.id + '/retry', { method: 'POST' })));
  }
  row.appendChild(meta);
  return row;
}

function actionButton(label, action) {
  const button = el('button', 'btn btn-ghost btn-sm', label);
  button.type = 'button';
  button.addEventListener('click', () => action().catch((e) => toast(e.message, 'error')));
  return button;
}

/* ------------------------------------------------------------- converter */

async function uploadFiles(fileList) {
  const files = [...fileList];
  if (!files.length) return;
  const status = $('converter-status');
  status.className = 'status';
  status.textContent = '';
  status.appendChild(el('span', 'spin'));
  status.appendChild(el('span', null, ' Sending ' + files.length + ' file(s)…'));
  const form = new FormData();
  files.forEach((file) => form.append('files', file, file.name));
  try {
    await applyProfile($('profile-converter').value);
    const result = await api('/api/convert/files', { method: 'POST', body: form });
    status.className = 'status ok';
    status.textContent = 'Queued ' + result.queued + ' file(s).';
    (result.rejected || []).forEach((name) => toast(name + ' is not an audio file.', 'warn'));
    showView('downloads');
  } catch (err) {
    status.className = 'status error';
    status.textContent = err.message;
  }
}

async function convertFolder() {
  const path = $('folder-path').value.trim();
  const status = $('converter-status');
  if (!path) {
    status.className = 'status error';
    status.textContent = 'Type the folder you want to convert.';
    return;
  }
  status.className = 'status';
  status.textContent = '';
  status.appendChild(el('span', 'spin'));
  status.appendChild(el('span', null, ' Looking through that folder…'));
  try {
    await applyProfile($('profile-converter').value);
    const result = await api('/api/convert/folder', {
      method: 'POST',
      body: JSON.stringify({ path, recursive: $('folder-recursive').checked }),
    });
    status.className = 'status ok';
    status.textContent = 'Queued ' + result.queued + ' file(s).';
    showView('downloads');
  } catch (err) {
    status.className = 'status error';
    status.textContent = err.message;
  }
}

/* --------------------------------------------------------------- library */

async function loadLibrary() {
  try {
    const query = $('library-search').value.trim();
    const data = await api('/api/library/tracks?q=' + encodeURIComponent(query));
    const host = $('library-list');
    host.textContent = '';
    $('library-empty').hidden = data.tracks.length > 0 || Boolean(query);
    $('library-summary').textContent = data.count
      ? data.count + ' track' + (data.count === 1 ? '' : 's') + ' · ' + fmtBytes(data.total_bytes)
      : 'Nothing converted yet.';
    if (!data.tracks.length && query) {
      host.appendChild(el('p', 'empty', 'Nothing matches "' + query + '".'));
    }
    data.tracks.forEach((track) => {
      const row = el('li', 'row');
      row.appendChild(icon(ICONS.note));
      const main = el('div', 'row-main');
      const heading = [track.artist, track.title].filter(Boolean).join(' - ') || track.name;
      main.appendChild(el('div', 'row-title', heading));
      // The filename usually repeats the heading; show it only when it differs.
      const stem = track.name.replace(/\.[^.]+$/, '');
      main.appendChild(el('div', 'row-sub', stem === heading ? describeProfile(track.profile) : track.name));
      row.appendChild(main);
      const meta = el('div', 'row-meta');
      meta.append(el('span', null, fmtBytes(track.size_bytes)), el('span', null, fmtWhen(track.created_at)));
      row.appendChild(meta);
      host.appendChild(row);
    });
  } catch (err) {
    toast('Could not read the library: ' + err.message, 'error');
  }
}

async function loadDrives() {
  try {
    const data = await api('/api/usb/drives');
    const host = $('usb-drives');
    host.textContent = '';
    if (!data.drives.length) {
      host.appendChild(el('p', 'hint', 'No removable drive spotted. Plug the stick in and press Refresh, or type the path above.'));
      return;
    }
    data.drives.forEach((drive) => {
      const button = el('button', 'drive');
      button.type = 'button';
      button.appendChild(el('strong', null, drive.label));
      button.appendChild(document.createElement('br'));
      const detail = [drive.path];
      if (drive.filesystem) detail.push(drive.filesystem);
      if (drive.free_bytes) detail.push(fmtBytes(drive.free_bytes) + ' free');
      button.appendChild(el('small', null, detail.join(' · ')));
      button.addEventListener('click', () => { $('usb-target').value = drive.path; });
      host.appendChild(button);
    });
  } catch (err) {
    toast('Could not list drives: ' + err.message, 'error');
  }
}

async function exportToUsb() {
  const target = $('usb-target').value.trim();
  const status = $('usb-status');
  if (!target) {
    status.className = 'status error';
    status.textContent = 'Pick a drive or type a folder path first.';
    return;
  }
  status.className = 'status';
  status.textContent = '';
  status.appendChild(el('span', 'spin'));
  status.appendChild(el('span', null, ' Copying…'));
  const body = {
    target,
    layout: $('usb-layout').value,
    number_prefix: $('usb-number').checked,
    write_playlist: $('usb-playlist').checked,
    subfolder: $('usb-subfolder').value.trim(),
    ascii_only: $('usb-ascii').checked,
  };
  try {
    const result = await api('/api/usb/export', { method: 'POST', body: JSON.stringify(body) });
    const parts = ['Copied ' + result.copied + ' file(s)' + (result.bytes_copied ? ' (' + fmtBytes(result.bytes_copied) + ')' : '')];
    if (result.skipped) parts.push(result.skipped + ' already there');
    if (result.failed.length) parts.push(result.failed.length + ' failed');
    if (result.playlist) parts.push('playlist written');
    status.className = 'status ok';
    status.textContent = parts.join(' · ');
    (result.warnings || []).forEach((w) => toast(w, 'warn'));
    result.failed.forEach((f) => toast(f.file + ': ' + f.error, 'error'));
    await api('/api/settings', { method: 'PUT', body: JSON.stringify({ usb_target: target, usb_layout: body.layout }) });
  } catch (err) {
    status.className = 'status error';
    status.textContent = err.message;
  }
}

/* -------------------------------------------------------------- settings */

function fillSettingsForm() {
  const s = state.settings;
  $('set-profile').value = s.profile;
  $('set-output').value = s.output_dir;
  $('set-pattern').value = s.naming_pattern;
  $('set-ascii').checked = s.ascii_filenames;
  $('set-folder-artist').checked = s.folder_per_artist;
  $('set-artwork').checked = s.embed_artwork;
  $('set-gain').checked = s.write_gain_tags;
  $('set-skip').checked = s.skip_existing;
  $('set-concurrency').value = s.concurrency;
  $('set-limit').value = s.search_limit;
  $('set-ratelimit').value = s.rate_limit_kbps;
  $('set-cookies').value = s.cookies_from_browser || '';
  $('set-country').value = s.apple_country;
  updateProfileHint();
}

async function saveSettings() {
  const updates = {
    profile: $('set-profile').value,
    output_dir: $('set-output').value.trim(),
    naming_pattern: $('set-pattern').value.trim() || '{artist} - {title}',
    ascii_filenames: $('set-ascii').checked,
    folder_per_artist: $('set-folder-artist').checked,
    embed_artwork: $('set-artwork').checked,
    write_gain_tags: $('set-gain').checked,
    skip_existing: $('set-skip').checked,
    concurrency: Number($('set-concurrency').value) || 3,
    search_limit: Number($('set-limit').value) || 20,
    rate_limit_kbps: Number($('set-ratelimit').value) || 0,
    cookies_from_browser: $('set-cookies').value,
    apple_country: ($('set-country').value || 'us').toLowerCase(),
    providers: [...state.activeProviders],
  };
  const status = $('settings-status');
  try {
    const result = await api('/api/settings', { method: 'PUT', body: JSON.stringify(updates) });
    state.settings = result.settings;
    $('profile-quick').value = state.settings.profile;
    $('profile-converter').value = state.settings.profile;
    $('converter-output').value = state.settings.output_dir;
    updateProfileHint();
    status.className = result.output_writable ? 'status ok' : 'status error';
    status.textContent = result.output_writable
      ? 'Saved.'
      : 'Saved, but HarvWave cannot write to ' + result.output_dir + '.';
    renderHealth(await api('/api/health'));
  } catch (err) {
    status.className = 'status error';
    status.textContent = err.message;
  }
}

/* ------------------------------------------------------------------ wire */

function wireEvents() {
  document.querySelectorAll('[data-view]').forEach((node) => {
    node.addEventListener('click', () => {
      showView(node.dataset.view);
      if (node.dataset.focus === 'search') $('search-input').focus();
    });
  });

  $('search-form').addEventListener('submit', doSearch);
  $('btn-convert').addEventListener('click', convertSelected);
  $('profile-quick').addEventListener('change', updateProfileHint);
  $('set-profile').addEventListener('change', updateProfileHint);
  $('profile-converter').addEventListener('change', updateProfileHint);
  $('select-all').addEventListener('change', (ev) => {
    state.selected.clear();
    if (ev.target.checked) state.results.forEach((t) => state.selected.add(t.id));
    syncSelectionUI();
  });
  $('btn-clear-searches').addEventListener('click', () => {
    state.recentSearches = [];
    try { localStorage.removeItem(RECENT_KEY); } catch (_) { /* ignore */ }
    renderRecentSearches();
  });

  $('btn-cancel-all').addEventListener('click', () => api('/api/jobs/cancel-all', { method: 'POST' }).catch((e) => toast(e.message, 'error')));
  $('btn-clear').addEventListener('click', () => api('/api/jobs/clear', { method: 'POST' }).catch((e) => toast(e.message, 'error')));

  const dropzone = $('dropzone');
  $('btn-pick-files').addEventListener('click', () => $('file-input').click());
  $('file-input').addEventListener('change', (ev) => { uploadFiles(ev.target.files); ev.target.value = ''; });
  ['dragenter', 'dragover'].forEach((type) => dropzone.addEventListener(type, (ev) => {
    ev.preventDefault();
    dropzone.classList.add('is-over');
  }));
  ['dragleave', 'drop'].forEach((type) => dropzone.addEventListener(type, (ev) => {
    ev.preventDefault();
    if (type === 'dragleave' && dropzone.contains(ev.relatedTarget)) return;
    dropzone.classList.remove('is-over');
  }));
  dropzone.addEventListener('drop', (ev) => {
    if (ev.dataTransfer && ev.dataTransfer.files) uploadFiles(ev.dataTransfer.files);
  });
  // Dropping a file anywhere else would make the browser navigate to it.
  window.addEventListener('dragover', (ev) => ev.preventDefault());
  window.addEventListener('drop', (ev) => ev.preventDefault());
  $('btn-convert-folder').addEventListener('click', convertFolder);

  $('library-search').addEventListener('input', debounce(loadLibrary, 220));
  $('btn-refresh-drives').addEventListener('click', loadDrives);
  $('btn-export').addEventListener('click', exportToUsb);
  $('btn-open-output').addEventListener('click', () => {
    api('/api/open-folder', { method: 'POST', body: JSON.stringify({}) })
      .catch((e) => toast(e.message, 'error'));
  });
  $('btn-save-settings').addEventListener('click', saveSettings);

  document.addEventListener('keydown', (ev) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
    if (ev.key === '/' && !typing && !ev.metaKey && !ev.ctrlKey) {
      ev.preventDefault();
      showView('search');
      $('search-input').focus();
    }
    if ((ev.metaKey || ev.ctrlKey) && ev.key === 'Enter') convertSelected();
  });
}

function debounce(fn, wait) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), wait);
  };
}

boot();
