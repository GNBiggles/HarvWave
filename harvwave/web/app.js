/* HarvWave UI - no framework, no build step. */
'use strict';

const state = {
  results: [],
  collections: [],
  queued: new Set(),
  jobs: new Map(),
  settings: null,
  profiles: [],
  providers: [],
  layouts: {},
  activeProviders: new Set(),
  searching: false,
  suggest: [],
  suggestIndex: -1,
  suggestAbort: null,
  suggestCache: null,
  view: 'search',
  tab: 'all',
  lastQuery: '',
  crumb: null,
  browseTarget: null,
  browsePath: '',
};

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};
function svgIcon(paths, cls) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  svg.innerHTML = paths;
  if (cls) svg.setAttribute('class', cls);
  return svg;
}

const PATHS = {
  check: '<circle cx="12" cy="12" r="9"/><path d="M8.5 12.5l2.5 2.5 4.5-5"/>',
  spinner: '<path d="M12 3a9 9 0 1 0 9 9"/>',
  cross: '<circle cx="12" cy="12" r="9"/><path d="M15 9l-6 6"/><path d="M9 9l6 6"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7.5V12l3 2"/>',
  skip: '<circle cx="12" cy="12" r="9"/><path d="M8 12h8"/>',
  stop: '<rect x="7" y="7" width="10" height="10" rx="2"/>',
  retry: '<path d="M20 12a8 8 0 1 1-2.3-5.6"/><path d="M20 4v4.5h-4.5"/>',
  plus: '<path d="M12 5v14"/><path d="M5 12h14"/>',
  dots: '<circle cx="12" cy="5.5" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="12" cy="18.5" r="1.4"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V18a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  album: '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="2"/>',
  artist: '<circle cx="12" cy="8" r="3.5"/><path d="M5 20c0-3.4 3.1-5.5 7-5.5s7 2.1 7 5.5"/>',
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
    renderProviderList();
    renderFormatAndQuality();
    renderConcurrencyOptions();
    renderLayoutOptions();
    fillSettingsForm();
    $('usb-target').value = settings.usb_target || '';
    applyUsbSubfolder();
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
  document.querySelector('#view-search [data-search-input]').focus();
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
  document.querySelectorAll('.view').forEach((view) => { view.hidden = view.id !== 'view-' + name; });
  document.querySelectorAll('.nav-item').forEach((item) => {
    item.classList.toggle('is-active', item.dataset.view === name);
  });
  window.scrollTo({ top: 0 });
  if (name === 'search' && !state.results.length && !state.collections.length) loadRecentActivity();
  if (name === 'library') { loadLibrary(); loadDrives(); }
  // The diagnostics were read at startup; refresh rather than show a count
  // that stopped being true several conversions ago.
  if (name === 'settings') api('/api/health').then(renderHealth).catch(() => {});
}

/* --------------------------------------------------------- format/quality */

function mp3Profiles() { return state.profiles.filter((p) => p.container === 'mp3'); }
function originalProfile() { return state.profiles.find((p) => p.container === 'source'); }

function renderFormatAndQuality() {
  const original = originalProfile();
  [['format-select', 'quality-select'], ['set-format', 'set-quality']].forEach(([formatId, qualityId]) => {
    const format = $(formatId);
    const quality = $(qualityId);
    format.textContent = '';
    const mp3 = el('option', null, 'MP3');
    mp3.value = 'mp3';
    format.appendChild(mp3);
    if (original) {
      const keep = el('option', null, 'Keep original (no conversion)');
      keep.value = 'original';
      format.appendChild(keep);
    }
    quality.textContent = '';
    mp3Profiles().forEach((profile) => {
      const option = el('option', null, profile.label.replace(/^MP3 - /, ''));
      option.value = profile.key;
      quality.appendChild(option);
    });
  });
  syncFormatControls(state.settings.profile);
}

function syncFormatControls(profileKey) {
  const isOriginal = profileKey === (originalProfile() || {}).key;
  [['format-select', 'quality-select'], ['set-format', 'set-quality']].forEach(([formatId, qualityId]) => {
    $(formatId).value = isOriginal ? 'original' : 'mp3';
    $(qualityId).disabled = isOriginal;
    if (!isOriginal) $(qualityId).value = profileKey;
  });
  const description = (state.profiles.find((p) => p.key === profileKey) || {}).description || '';
  $('converter-hint').textContent = description;
  $('set-quality-desc').textContent = description;
}

function profileFromControls(formatId, qualityId) {
  if ($(formatId).value === 'original') return (originalProfile() || {}).key;
  return $(qualityId).value;
}

async function applyProfile(profile) {
  if (!profile || profile === state.settings.profile) {
    syncFormatControls(state.settings.profile);
    return;
  }
  const saved = await api('/api/settings', { method: 'PUT', body: JSON.stringify({ profile }) });
  state.settings = saved.settings;
  syncFormatControls(profile);
}

function renderConcurrencyOptions() {
  const select = $('set-concurrency');
  select.textContent = '';
  for (let n = 1; n <= 8; n += 1) {
    const option = el('option', null, String(n));
    option.value = String(n);
    select.appendChild(option);
  }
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

function applyUsbSubfolder() {
  // The name is remembered even while the option is off, so ticking it again
  // does not mean typing "Music" back in.
  const on = !!state.settings.usb_use_subfolder;
  $('usb-use-subfolder').checked = on;
  $('usb-subfolder').value = state.settings.usb_subfolder || 'Music';
  $('usb-subfolder-field').hidden = !on;
}

function renderProviderList() {
  const host = $('providers');
  host.textContent = '';
  state.providers.forEach((provider) => {
    const label = el('label', 'check');
    const box = el('input');
    box.type = 'checkbox';
    box.checked = state.activeProviders.has(provider.key);
    box.addEventListener('change', () => {
      if (box.checked) state.activeProviders.add(provider.key);
      else state.activeProviders.delete(provider.key);
      if (state.activeProviders.size === 0) {
        state.activeProviders.add(provider.key);
        box.checked = true;
        toast('Keep at least one source switched on.', 'warn');
      }
    });
    label.append(box, el('span', null, provider.label));
    label.title = provider.note;
    host.appendChild(label);
  });
}

/* ---------------------------------------------------------------- search */

function artFor(item) {
  const url = item.thumbnail || item.artwork_url;
  if (!url) {
    const box = el('div', 'art art-empty');
    box.setAttribute('aria-hidden', 'true');
    box.textContent = '♪';
    return box;
  }
  const img = el('img', 'art');
  img.loading = 'lazy';
  img.alt = '';
  img.referrerPolicy = 'no-referrer';
  img.src = url;
  img.addEventListener('error', () => {
    const box = el('div', 'art art-empty');
    box.textContent = '♪';
    img.replaceWith(box);
  }, { once: true });
  return img;
}

const providerLabel = (key) => {
  const found = state.providers.find((p) => p.key === key);
  return found ? found.label : key;
};

async function doSearch(event, query) {
  if (event && event.preventDefault) event.preventDefault();
  closeSuggest();
  const text = (query !== undefined ? query : currentSearchText()).trim();
  if (!text || state.searching) return;
  state.searching = true;
  state.lastQuery = text;
  state.crumb = null;
  showView('search');
  $('crumb').hidden = true;
  $('search-tabs').hidden = false;
  $('recent-block').hidden = true;
  document.querySelectorAll('[data-search-input]').forEach((input) => { input.value = text; });

  const status = $('search-status');
  status.className = 'status';
  status.textContent = '';
  status.appendChild(el('span', 'spin'));
  status.appendChild(el('span', null, ' Searching…'));

  try {
    const data = await api('/api/search', {
      method: 'POST',
      body: JSON.stringify({ query: text, providers: [...state.activeProviders], tab: state.tab }),
    });
    state.results = data.results || [];
    state.collections = data.collections || [];
    renderResults();
    renderCollections();
    syncListLabels();

    const bits = [];
    if (data.link) bits.push(state.results.length + ' track(s) from that link');
    else if (state.results.length) bits.push(state.results.length + ' tracks');
    if (state.collections.length) bits.push(state.collections.length + ' ' + (state.tab === 'artists' ? 'artists' : 'albums'));
    (data.errors || []).forEach((e) => bits.push(e.provider + ': ' + e.error));
    status.className = 'status' + ((data.errors || []).length ? ' error' : '');
    status.textContent = bits.join(' · ');
    if (!state.results.length && !state.collections.length) {
      status.textContent = 'Nothing found. Try different words, or paste a link.';
    }
  } catch (err) {
    status.className = 'status error';
    status.textContent = err.message;
  } finally {
    state.searching = false;
  }
}

function currentSearchText() {
  const visible = document.querySelector('.view:not([hidden]) [data-search-input]');
  if (visible && visible.value.trim()) return visible.value;
  const any = [...document.querySelectorAll('[data-search-input]')].find((i) => i.value.trim());
  return any ? any.value : '';
}

/* ---------------------------------------------------------- suggestions */
/* Catalogue hints while the phrase is still being typed, so the right song
   can be picked without spelling its full name out and pressing Search. */

const searchInput = () => document.querySelector('#view-search [data-search-input]');

function closeSuggest() {
  const box = $('suggest');
  box.hidden = true;
  box.textContent = '';
  state.suggest = [];
  state.suggestIndex = -1;
  const input = searchInput();
  if (input) {
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
  }
}

async function loadSuggestions(text) {
  const query = (text || '').trim();
  // Every letter narrows, from the first one. A pasted link is already the
  // answer, though, rather than a phrase to narrow.
  if (!query || /^https?:\/\//i.test(query)) { closeSuggest(); return; }
  // Only the newest question matters; the ones typed over are dropped.
  if (state.suggestAbort) state.suggestAbort.abort();
  const controller = new AbortController();
  state.suggestAbort = controller;
  try {
    const data = await api('/api/suggest', {
      method: 'POST',
      body: JSON.stringify({ query }),
      signal: controller.signal,
    });
    const input = searchInput();
    if (controller.signal.aborted || !input || input.value.trim() !== query) return;
    renderSuggest(data);
  } catch (err) {
    if (err.name !== 'AbortError') closeSuggest();
  }
}

function suggestRows(data) {
  const rows = [];
  (data.tracks || []).forEach((t) => rows.push({
    kind: 'track', title: t.title, query: t.query, thumbnail: t.thumbnail, label: 'Song',
    sub: [t.artist, t.album, t.year].filter(Boolean).join(' · '),
  }));
  (data.albums || []).forEach((a) => rows.push({
    kind: 'album', id: a.id, title: a.title, artist: a.artist, thumbnail: a.thumbnail, label: 'Album',
    sub: [a.artist, a.year, a.track_count ? a.track_count + ' tracks' : ''].filter(Boolean).join(' · '),
  }));
  (data.artists || []).forEach((a) => rows.push({
    kind: 'artist', id: a.id, title: a.title, artist: a.artist, thumbnail: '', label: 'Artist',
    sub: a.genre || 'Artist',
  }));
  return rows;
}

function renderSuggest(data) {
  const rows = suggestRows(data);
  if (!rows.length) {
    // Apple matches whole terms, so a half-typed word ("metric hel") often
    // comes back with nothing at all. Narrowing the last good answer keeps
    // the list alive instead of blanking it in the middle of a word.
    if (!narrowSuggest(data.query)) closeSuggest();
    return;
  }
  // Remember the answer and the phrase it came from, so the next letters can
  // narrow it on the spot instead of waiting for the catalogue again. Only a
  // real answer is worth remembering; an empty one would erase this.
  state.suggestCache = { query: (data.query || '').trim().toLowerCase(), rows };
  drawSuggest(rows);
}

/* Each letter narrows what is already on screen, the moment it is typed, and
   again whenever the catalogue has nothing for a part-typed word. This is what
   makes the list keep up with the typing rather than trail a word behind it.
   Returns whether it had anything to show. */
function narrowSuggest(text) {
  const query = (text || '').trim().toLowerCase();
  const cache = state.suggestCache;
  if (!query || !cache || !cache.rows.length || !query.startsWith(cache.query)) return false;
  const words = query.split(/\s+/).filter(Boolean);
  const rows = cache.rows.filter((row) => {
    // sub already carries artist, album and year; title alone would miss them.
    const hay = [row.title, row.sub].filter(Boolean).join(' ').toLowerCase();
    return words.every((word) => hay.includes(word));
  });
  // Nothing left locally does not mean nothing exists - the catalogue knows
  // far more than the handful of rows on screen - so say so and change nothing.
  if (!rows.length) return false;
  drawSuggest(rows);
  return true;
}

function drawSuggest(rows) {
  const box = $('suggest');
  box.textContent = '';
  state.suggest = rows;
  state.suggestIndex = -1;

  rows.forEach((row, index) => {
    const item = el('button', 'suggest-item');
    item.type = 'button';
    item.id = 'suggest-' + index;
    item.setAttribute('role', 'option');
    item.setAttribute('aria-selected', 'false');
    item.tabIndex = -1;

    if (row.thumbnail) {
      item.appendChild(artFor(row));
    } else {
      const art = el('div', 'art art-empty');
      if (row.kind === 'track') art.textContent = '♪';
      else art.appendChild(svgIcon(row.kind === 'artist' ? PATHS.artist : PATHS.album));
      item.appendChild(art);
    }

    const main = el('div', 'suggest-main');
    main.appendChild(el('div', 'suggest-title', row.title));
    if (row.sub) main.appendChild(el('div', 'suggest-sub', row.sub));
    item.appendChild(main);
    item.appendChild(el('span', 'suggest-kind', row.label));

    // mousedown would otherwise blur the input and close the list before the
    // click ever landed on the row.
    item.addEventListener('mousedown', (ev) => ev.preventDefault());
    item.addEventListener('click', () => pickSuggest(row));
    item.addEventListener('mousemove', () => highlightSuggest(index));
    box.appendChild(item);
  });

  const hint = el('div', 'suggest-hint');
  hint.appendChild(el('span', null, '↑↓ to choose, Enter to take it'));
  hint.appendChild(el('span', null, 'Esc to dismiss'));
  box.appendChild(hint);

  box.hidden = false;
  const input = searchInput();
  if (input) input.setAttribute('aria-expanded', 'true');
}

function highlightSuggest(index) {
  const items = [...$('suggest').querySelectorAll('.suggest-item')];
  if (!items.length) return;
  const next = ((index % items.length) + items.length) % items.length;
  state.suggestIndex = next;
  items.forEach((node, i) => {
    const on = i === next;
    node.classList.toggle('is-active', on);
    node.setAttribute('aria-selected', on ? 'true' : 'false');
    if (on) node.scrollIntoView({ block: 'nearest' });
  });
  const input = searchInput();
  if (input) input.setAttribute('aria-activedescendant', items[next].id);
}

function moveSuggest(delta) {
  // From "nothing chosen", down goes to the first row and up to the last.
  const base = state.suggestIndex < 0 ? (delta > 0 ? -1 : 0) : state.suggestIndex;
  highlightSuggest(base + delta);
}

function pickSuggest(row) {
  closeSuggest();
  if (!row) return;
  if (row.kind === 'track') {
    // The full name is what the sources need to match the right recording.
    doSearch(null, row.query);
    return;
  }
  // An album or an artist is a catalogue thing, so go straight into its
  // tracks rather than searching for the words.
  const input = searchInput();
  if (input) input.value = row.title;
  state.lastQuery = row.title;
  showView('search');
  $('search-tabs').hidden = false;
  $('recent-block').hidden = true;
  expandCollection({ kind: row.kind, id: row.id, title: row.title, artist: row.artist || '' });
}

function suggestKeydown(ev) {
  const open = !$('suggest').hidden && state.suggest.length > 0;
  if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
    if (!open) return;
    ev.preventDefault();
    moveSuggest(ev.key === 'ArrowDown' ? 1 : -1);
    return;
  }
  if (ev.key === 'Enter') {
    // A highlighted row wins; otherwise Enter submits the form as it always did.
    if (open && state.suggestIndex >= 0) {
      ev.preventDefault();
      pickSuggest(state.suggest[state.suggestIndex]);
    } else {
      closeSuggest();
    }
    return;
  }
  if (ev.key === 'Escape' && open) {
    ev.preventDefault();
    ev.stopPropagation();  // the window handler would close other things too
    closeSuggest();
  }
}

function renderResults() {
  const host = $('results');
  host.textContent = '';
  state.results.forEach((track) => {
    const row = el('li', 'row selectable');

    const lead = el('div', 'row-lead');
    lead.appendChild(artFor(track));

    const main = el('div', 'row-main');
    main.appendChild(el('div', 'row-title', track.title));
    const sub = [track.display_artist];
    if (track.album) sub.push(track.album);
    // One row per song: say which source it comes from, and how many other
    // sources had it, rather than repeating the song once per source.
    const others = (track.extra && track.extra.alternates) || [];
    sub.push(providerLabel(track.provider) + (others.length ? ` +${others.length} more` : ''));
    main.appendChild(el('div', 'row-sub', sub.filter(Boolean).join(' · ')));

    const meta = el('div', 'row-meta');
    meta.appendChild(el('span', null, track.duration_label));
    meta.appendChild(addControl(track));

    row.append(lead, main, meta);
    // The whole row is the target: there is only one thing to do with a
    // search result, so there is no reason to aim for the small button.
    row.addEventListener('click', () => queueTracks([track]));
    markAdded(row, track);
    host.appendChild(row);
  });
}

function addControl(track) {
  const add = el('button', 'icon-btn small primary');
  add.type = 'button';
  add.title = 'Convert this song';
  add.setAttribute('aria-label', 'Convert ' + track.title);
  add.appendChild(svgIcon(PATHS.plus));
  add.addEventListener('click', (ev) => { ev.stopPropagation(); queueTracks([track]); });
  return add;
}

/* A row that has been added says so and stops taking clicks, so the same
   song cannot be queued four times by an impatient second press. */
function markAdded(row, track) {
  if (!state.queued.has(track.id)) return;
  row.classList.add('is-added');
  row.classList.remove('selectable');
  const meta = row.querySelector('.row-meta');
  const button = meta.querySelector('.icon-btn');
  if (button) button.remove();
  if (!meta.querySelector('.state')) {
    const done = el('span', 'state done');
    done.appendChild(svgIcon(PATHS.check));
    done.appendChild(el('span', null, 'Added'));
    meta.appendChild(done);
  }
}

function refreshAddedRows() {
  const rows = $('results').children;
  state.results.forEach((track, index) => {
    if (rows[index]) markAdded(rows[index], track);
  });
}

function renderCollections() {
  const host = $('collections');
  host.textContent = '';
  state.collections.forEach((item) => {
    const row = el('li', 'row selectable');
    const lead = el('div', 'row-lead');
    if (item.thumbnail) {
      lead.appendChild(artFor(item));
    } else {
      const box = el('div', 'art art-empty');
      box.appendChild(svgIcon(item.kind === 'artist' ? PATHS.artist : PATHS.album));
      lead.appendChild(box);
    }
    const main = el('div', 'row-main');
    main.appendChild(el('div', 'row-title', item.title));
    const sub = [item.artist];
    if (item.year) sub.push(item.year);
    if (item.track_count) sub.push(item.track_count + ' tracks');
    main.appendChild(el('div', 'row-sub', sub.filter(Boolean).join(' · ')));

    const meta = el('div', 'row-meta');
    meta.appendChild(el('span', null, item.kind === 'artist' ? 'Artist' : 'Album'));
    const open = el('button', 'btn', 'Open');
    open.type = 'button';
    open.addEventListener('click', (ev) => { ev.stopPropagation(); expandCollection(item); });
    meta.appendChild(open);

    row.append(lead, main, meta);
    row.addEventListener('click', () => expandCollection(item));
    host.appendChild(row);
  });
}

async function expandCollection(item) {
  const status = $('search-status');
  status.className = 'status';
  status.textContent = '';
  status.appendChild(el('span', 'spin'));
  status.appendChild(el('span', null, ' Opening ' + item.title + '…'));
  try {
    const data = await api('/api/expand', { method: 'POST', body: JSON.stringify({ kind: item.kind, id: item.id }) });
    state.results = data.results || [];
    state.collections = [];
    state.crumb = item;
    renderResults();
    renderCollections();
    syncListLabels();
    $('crumb').hidden = false;
    $('crumb-label').textContent = item.title + (item.artist && item.artist !== item.title ? ' · ' + item.artist : '');
    // One button for "the whole record", which is the only bulk action a
    // person actually asks for by name.
    const addAll = $('btn-add-all');
    addAll.hidden = state.results.length < 2;
    addAll.textContent = 'Add all ' + state.results.length + ' songs';
    status.className = 'status';
    status.textContent = state.results.length + ' tracks';
  } catch (err) {
    status.className = 'status error';
    status.textContent = err.message;
  }
}

function syncListLabels() {
  // Labels only earn their place when both kinds of result are listed.
  const both = state.results.length > 0 && state.collections.length > 0;
  $('results-label').hidden = !both;
  $('collections-label').hidden = !both;
  $('collections-label').textContent = state.tab === 'artists' ? 'Artists' : 'Albums';
}

async function queueTracks(tracks) {
  const fresh = tracks.filter((t) => !state.queued.has(t.id));
  if (!fresh.length) return;
  try {
    await api('/api/queue', { method: 'POST', body: JSON.stringify({ tracks: fresh }) });
    fresh.forEach((t) => state.queued.add(t.id));
    refreshAddedRows();
    // Adding one song should not throw the page away mid-browse, and the
    // row saying "Added" is the whole confirmation - a toast per click just
    // stacks up over the list. Adding a whole record is a deliberate
    // "that's the lot", so follow that one through.
    if (fresh.length > 1) showView('downloads');
  } catch (err) {
    toast('Could not queue that: ' + err.message, 'error');
  }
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
  done: 'Downloaded', failed: 'Failed', cancelled: 'Stopped',
  skipped: 'Already had it', duplicate: 'Duplicate',
};
const STATE_CLASS = {
  queued: 'waiting', running: 'working', done: 'done',
  error: 'failed', cancelled: 'waiting', skipped: 'skipped',
};
const STATE_ICON = {
  waiting: PATHS.clock, working: PATHS.spinner, done: PATHS.check,
  failed: PATHS.cross, skipped: PATHS.skip,
};

function stateText(job) {
  const kind = STATE_CLASS[job.state] || 'waiting';
  const wrap = el('span', 'state ' + kind);
  wrap.appendChild(svgIcon(STATE_ICON[kind] || PATHS.clock));
  let label = STAGE_LABEL[job.stage] || job.state;
  if (job.state === 'running' && job.progress) label += ' · ' + Math.round(job.progress * 100) + '%';
  wrap.appendChild(el('span', null, label));
  return wrap;
}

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

  const summary = [];
  if (active) summary.push(active + ' in progress');
  if (done) summary.push(done + ' finished' + (bytes ? ' (' + fmtBytes(bytes) + ')' : ''));
  if (failed) summary.push(failed + ' failed');
  $('queue-summary').textContent = summary.join(' · ') || 'Nothing in the queue.';
  document.title = active ? 'HarvWave (' + active + ')' : 'HarvWave';
  renderNavRing(jobs, active, failed);
}

const RING_LENGTH = 2 * Math.PI * 8;

/* How far through the queue we are, as one number.
   A job that has finished - or failed, or was skipped - is done with; a
   running one counts for however far it has got. */
function queueProgress(jobs) {
  if (!jobs.length) return 0;
  const total = jobs.reduce((sum, job) => {
    if (job.state === 'running') return sum + (job.progress || 0);
    return sum + (job.state === 'queued' ? 0 : 1);
  }, 0);
  return total / jobs.length;
}

function renderNavRing(jobs, active, failed) {
  const ring = $('nav-ring');
  // The ring is there to report work happening out of sight. Once the queue
  // has stopped it has nothing to say, so it goes away rather than sitting
  // at 100% as a permanent ornament.
  //
  // toggleAttribute, not .hidden: `hidden` is an HTMLElement property and
  // this is an SVG element, so assigning to it sets a property nobody reads
  // and leaves the attribute - and the ring - exactly as they were.
  ring.toggleAttribute('hidden', active === 0);
  if (active === 0) return;
  const fraction = queueProgress(jobs);
  $('nav-ring-fill').style.strokeDashoffset = String(RING_LENGTH * (1 - fraction));
  ring.classList.toggle('is-failed', failed > 0);
  ring.setAttribute('title', Math.round(fraction * 100) + '% converted');
}

function renderJob(job) {
  const row = el('li', 'row ' + (STATE_CLASS[job.state] || ''));
  const lead = el('div', 'row-lead');
  lead.appendChild(artFor(job.track));
  row.appendChild(lead);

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
  meta.appendChild(stateText(job));
  if (job.size_bytes) meta.appendChild(el('span', null, fmtBytes(job.size_bytes)));
  if (job.state === 'running' || job.state === 'queued') {
    meta.appendChild(iconAction(PATHS.stop, 'Stop', () => api('/api/jobs/' + job.id + '/cancel', { method: 'POST' })));
  }
  if (job.state === 'error' || job.state === 'cancelled') {
    meta.appendChild(iconAction(PATHS.retry, 'Try again', () => api('/api/jobs/' + job.id + '/retry', { method: 'POST' })));
  }
  row.appendChild(meta);
  return row;
}

function iconAction(path, label, action) {
  const button = el('button', 'icon-btn small');
  button.type = 'button';
  button.title = label;
  button.setAttribute('aria-label', label);
  button.appendChild(svgIcon(path));
  button.addEventListener('click', (ev) => {
    ev.stopPropagation();
    action().catch((e) => toast(e.message, 'error'));
  });
  return button;
}

/* ----------------------------------------------------------- row menus */

function closeMenus() {
  document.querySelectorAll('.menu').forEach((menu) => menu.remove());
}

function dotMenu(items) {
  const wrap = el('div', 'menu-wrap');
  const button = el('button', 'icon-btn small bare');
  button.type = 'button';
  button.title = 'More';
  button.setAttribute('aria-label', 'More actions');
  button.appendChild(svgIcon(PATHS.dots));
  button.addEventListener('click', (ev) => {
    ev.stopPropagation();
    const open = wrap.querySelector('.menu');
    closeMenus();
    if (open) return;
    const menu = el('div', 'menu');
    items.forEach(([label, action, danger]) => {
      const entry = el('button', danger ? 'danger' : null, label);
      entry.type = 'button';
      entry.addEventListener('click', (e) => { e.stopPropagation(); closeMenus(); action(); });
      menu.appendChild(entry);
    });
    wrap.appendChild(menu);
  });
  wrap.appendChild(button);
  return wrap;
}

function trackMenu(track, onChange) {
  return dotMenu([
    ['Show in folder', () => api('/api/open-folder', {
      method: 'POST',
      body: JSON.stringify({ path: track.path.replace(/[\\/][^\\/]+$/, '') }),
    }).catch((e) => toast(e.message, 'error'))],
    ['Copy file path', async () => {
      try {
        await navigator.clipboard.writeText(track.path);
        toast('Path copied.');
      } catch (_) {
        toast(track.path);
      }
    }],
    ['Remove from library', async () => {
      try {
        await api('/api/library/entry?key=' + encodeURIComponent(track.key), { method: 'DELETE' });
        toast('Removed from the library. The file is still on disk.');
        onChange();
      } catch (e) { toast(e.message, 'error'); }
    }],
    ['Delete the file', async () => {
      try {
        await api('/api/library/entry?key=' + encodeURIComponent(track.key) + '&delete_file=true', { method: 'DELETE' });
        toast('File deleted.');
        onChange();
      } catch (e) { toast(e.message, 'error'); }
    }, true],
  ]);
}

function libraryRow(track, onChange) {
  const row = el('li', 'row');
  const lead = el('div', 'row-lead');
  lead.appendChild(artFor(track));
  row.appendChild(lead);

  const main = el('div', 'row-main');
  const heading = [track.artist, track.title].filter(Boolean).join(' - ') || track.name;
  main.appendChild(el('div', 'row-title', heading));
  const stem = track.name.replace(/\.[^.]+$/, '');
  main.appendChild(el('div', 'row-sub', stem === heading ? track.name : track.name));
  row.appendChild(main);

  const meta = el('div', 'row-meta');
  const state_ = el('span', 'state done');
  state_.appendChild(svgIcon(PATHS.check));
  state_.appendChild(el('span', null, 'Converted'));
  meta.append(state_, el('span', null, fmtBytes(track.size_bytes)), el('span', null, fmtWhen(track.created_at)));
  meta.appendChild(trackMenu(track, onChange));
  row.appendChild(meta);
  return row;
}

async function loadRecentActivity() {
  try {
    const { tracks } = await api('/api/library/recent?limit=6');
    const host = $('recent-activity');
    host.textContent = '';
    $('recent-empty').hidden = tracks.length > 0;
    tracks.forEach((track) => host.appendChild(libraryRow(track, loadRecentActivity)));
  } catch (_) { /* the panel is optional */ }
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
    await applyProfile(profileFromControls('format-select', 'quality-select'));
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
    status.textContent = 'Choose the folder you want to convert.';
    return;
  }
  status.className = 'status';
  status.textContent = '';
  status.appendChild(el('span', 'spin'));
  status.appendChild(el('span', null, ' Looking through that folder…'));
  try {
    await applyProfile(profileFromControls('format-select', 'quality-select'));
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


async function rescanLibrary(button) {
  if (button) { button.disabled = true; button.textContent = 'Rescanning…'; }
  try {
    const result = await api('/api/library/rescan', { method: 'POST', body: JSON.stringify({}) });
    if (result.added) {
      toast('Added ' + result.added + ' file(s) to the library.');
    } else {
      toast('Nothing new - all ' + result.already_known + ' file(s) were already listed.');
    }
    await loadLibrary();
    loadRecentActivity();
  } catch (err) {
    toast(err.message, 'error');
  } finally {
    if (button) { button.disabled = false; button.textContent = 'Rescan folder'; }
  }
}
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
      host.appendChild(el('li', 'empty', 'Nothing matches "' + query + '".'));
    }
    data.tracks.forEach((track) => host.appendChild(libraryRow(track, loadLibrary)));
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
      host.appendChild(el('p', 'hint', 'No removable drive spotted. Plug the stick in and press Refresh, or use Browse.'));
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
    status.textContent = 'Pick a drive or choose a folder first.';
    return;
  }
  // An empty name with the option ticked would quietly write to the root,
  // which is not what ticking it meant.
  const useSubfolder = $('usb-use-subfolder').checked;
  const subfolder = useSubfolder ? $('usb-subfolder').value.trim() : '';
  if (useSubfolder && !subfolder) {
    status.className = 'status error';
    status.textContent = 'Give the subfolder a name, or untick "Put the files in a subfolder".';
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
    subfolder,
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
    const saved = await api('/api/settings', { method: 'PUT', body: JSON.stringify({
      usb_target: target, usb_layout: body.layout,
      usb_use_subfolder: useSubfolder, usb_subfolder: subfolder || state.settings.usb_subfolder || 'Music',
    }) });
    if (saved && saved.settings) state.settings = saved.settings;
  } catch (err) {
    status.className = 'status error';
    status.textContent = err.message;
  }
}

/* -------------------------------------------------------- folder picker */

/* Browse opens the desktop's own folder chooser - the file manager everyone
   already knows - because a Browse button that made you walk a list HarvWave
   drew itself is a worse version of something the machine already has. The
   server has to do the opening: a browser is not allowed to hand a page a
   real filesystem path. HarvWave's own folder list is still here, for a
   machine with no desktop chooser to offer. */

const PICKER_TITLES = {
  'folder-path': 'Choose the folder of music to convert',
  'usb-target': 'Choose the USB stick or folder to copy to',
  'set-output': 'Choose where converted files are saved',
};

async function openBrowser(inputId, button) {
  const field = $(inputId);
  if (button) button.disabled = true;
  try {
    const result = await api('/api/pick-folder', {
      method: 'POST',
      body: JSON.stringify({
        path: field.value.trim(),
        title: PICKER_TITLES[inputId] || 'Choose a folder',
      }),
    });
    if (result && result.available === false) {
      openBrowseModal(inputId);
      return;
    }
    if (!result || result.cancelled || !result.path) return;
    field.value = result.path;
    field.dispatchEvent(new Event('change', { bubbles: true }));
    if (result.writable === false) toast('That folder is read-only. Pick another, or HarvWave cannot write there.', 'warn');
  } catch (err) {
    toast(err.message, 'error');
    openBrowseModal(inputId);
  } finally {
    if (button) button.disabled = false;
  }
}

async function openBrowseModal(inputId) {
  state.browseTarget = inputId;
  const start = $(inputId).value.trim();
  $('browse-modal').hidden = false;
  await loadBrowse(start);
}

async function loadBrowse(path) {
  const list = $('browse-list');
  list.textContent = '';
  list.appendChild(el('li', 'empty', 'Loading…'));
  try {
    const data = await api('/api/browse?path=' + encodeURIComponent(path || ''));
    state.browsePath = data.path;
    $('browse-path').textContent = data.path + (data.writable ? '' : '  (read only)');
    $('browse-up').disabled = !data.parent;
    $('browse-up').dataset.parent = data.parent || '';
    list.textContent = '';
    if (!data.folders.length) {
      list.appendChild(el('li', 'empty', 'No sub-folders here.'));
      return;
    }
    data.folders.forEach((folder) => {
      const row = el('li', 'row selectable');
      const lead = el('div', 'row-lead');
      const box = el('div', 'art art-empty');
      box.appendChild(svgIcon(PATHS.folder));
      lead.appendChild(box);
      const main = el('div', 'row-main');
      main.appendChild(el('div', 'row-title', folder.name));
      row.append(lead, main, el('div', 'row-meta'));
      row.addEventListener('click', () => loadBrowse(folder.path));
      list.appendChild(row);
    });
  } catch (err) {
    list.textContent = '';
    list.appendChild(el('li', 'empty', err.message));
  }
}

/* -------------------------------------------------------------- settings */

function fillSettingsForm() {
  const s = state.settings;
  $('set-output').value = s.output_dir;
  $('set-pattern').value = s.naming_pattern;
  $('set-ascii').checked = s.ascii_filenames;
  $('set-folder-artist').checked = s.folder_per_artist;
  $('set-artwork').checked = s.embed_artwork;
  $('set-gain').checked = s.write_gain_tags;
  $('set-skip').checked = s.skip_existing;
  $('set-concurrency').value = String(s.concurrency);
  $('set-limit').value = s.search_limit;
  $('set-ratelimit').value = s.rate_limit_kbps;
  $('set-cookies').value = s.cookies_from_browser || '';
  $('set-country').value = s.apple_country;
  syncFormatControls(s.profile);
}

async function saveSettings() {
  const updates = {
    profile: profileFromControls('set-format', 'set-quality'),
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
    syncFormatControls(state.settings.profile);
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
      if (node.dataset.focus) {
        const input = document.querySelector('#view-search [data-search-input]');
        if (input) input.focus();
      }
    });
  });
  document.querySelectorAll('[data-search-form]').forEach((form) => {
    form.addEventListener('submit', doSearch);
  });

  // The search box narrows as it is typed. Every letter re-filters what is
  // already on screen straight away; the catalogue call is debounced behind
  // that, because Apple rate-limits at roughly 20 calls a minute.
  const box = searchInput();
  if (box) {
    const ask = debounce(loadSuggestions, 200);
    box.addEventListener('input', () => {
      if (!box.value.trim()) { closeSuggest(); return; }
      narrowSuggest(box.value);
      ask(box.value);
    });
    box.addEventListener('keydown', suggestKeydown);
    box.addEventListener('focus', () => loadSuggestions(box.value));
    // A click on a row keeps focus (its mousedown is cancelled), so a real
    // blur means attention went elsewhere and the list should go.
    box.addEventListener('blur', () => setTimeout(closeSuggest, 120));
  }
  document.addEventListener('click', (ev) => {
    if (!ev.target.closest('.searchbar-wrap')) closeSuggest();
  });
  document.querySelectorAll('.tab').forEach((tab) => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('.tab').forEach((t) => t.classList.toggle('is-active', t === tab));
      state.tab = tab.dataset.tab;
      $('crumb').hidden = true;
      if (state.lastQuery) doSearch(null, state.lastQuery);
    });
  });
  $('btn-back').addEventListener('click', () => {
    $('crumb').hidden = true;
    if (state.lastQuery) doSearch(null, state.lastQuery);
  });

  $('btn-add-all').addEventListener('click', async () => {
    const tracks = state.results.slice();
    await queueTracks(tracks);
  });

  $('btn-cancel-all').addEventListener('click', () => api('/api/jobs/cancel-all', { method: 'POST' }).catch((e) => toast(e.message, 'error')));
  $('btn-clear').addEventListener('click', () => api('/api/jobs/clear', { method: 'POST' }).catch((e) => toast(e.message, 'error')));

  ['format-select', 'quality-select'].forEach((id) => {
    $(id).addEventListener('change', () => syncFormatControls(profileFromControls('format-select', 'quality-select')));
  });
  ['set-format', 'set-quality'].forEach((id) => {
    $(id).addEventListener('change', () => syncFormatControls(profileFromControls('set-format', 'set-quality')));
  });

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

  $('btn-browse-folder').addEventListener('click', (ev) => openBrowser('folder-path', ev.currentTarget));
  $('btn-browse-usb').addEventListener('click', (ev) => openBrowser('usb-target', ev.currentTarget));
  $('btn-browse-output').addEventListener('click', (ev) => openBrowser('set-output', ev.currentTarget));
  $('browse-close').addEventListener('click', () => { $('browse-modal').hidden = true; });
  $('browse-up').addEventListener('click', (ev) => loadBrowse(ev.currentTarget.dataset.parent));
  $('browse-choose').addEventListener('click', () => {
    if (state.browseTarget) $(state.browseTarget).value = state.browsePath;
    $('browse-modal').hidden = true;
  });
  $('browse-modal').addEventListener('click', (ev) => {
    if (ev.target === $('browse-modal')) $('browse-modal').hidden = true;
  });

  $('library-search').addEventListener('input', debounce(loadLibrary, 220));
  $('btn-refresh-drives').addEventListener('click', loadDrives);
  $('btn-export').addEventListener('click', exportToUsb);
  $('usb-use-subfolder').addEventListener('change', (ev) => {
    const on = ev.currentTarget.checked;
    $('usb-subfolder-field').hidden = !on;
    if (!on) return;
    // Ticking the box and finding it blank would write to the root anyway.
    if (!$('usb-subfolder').value.trim()) $('usb-subfolder').value = 'Music';
    $('usb-subfolder').focus();
    $('usb-subfolder').select();
  });
  $('btn-rescan').addEventListener('click', (ev) => rescanLibrary(ev.currentTarget));
  $('btn-open-output').addEventListener('click', () => {
    api('/api/open-folder', { method: 'POST', body: JSON.stringify({}) }).catch((e) => toast(e.message, 'error'));
  });
  $('btn-save-settings').addEventListener('click', saveSettings);

  document.addEventListener('click', closeMenus);
  document.addEventListener('keydown', (ev) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
    if (ev.key === 'Escape') {
      closeMenus();
      $('browse-modal').hidden = true;
    }
    if (ev.key === '/' && !typing && !ev.metaKey && !ev.ctrlKey) {
      ev.preventDefault();
      showView('search');
      document.querySelector('#view-search [data-search-input]').focus();
    }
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
