(() => {
  'use strict';

  // ---------------------------------------------------------------- helpers

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const enc = encodeURIComponent;
  const dec = (s) => { try { return decodeURIComponent(s); } catch { return s; } };

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value == null || value === false) continue;
      if (key === 'class') node.className = value;
      else if (key === 'html') node.innerHTML = value; // only ever used with server-escaped snippets and static icons
      else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? '' : value);
    }
    for (const child of children.flat()) {
      if (child == null || child === false) continue;
      node.append(child.nodeType ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  const plural = (n, one, many) => `${n.toLocaleString()} ${n === 1 ? one : many || one + 's'}`;

  function fmtSize(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    const units = ['KB', 'MB', 'GB'];
    let value = bytes / 1024;
    let i = 0;
    while (value >= 1024 && i < units.length - 1) { value /= 1024; i++; }
    return `${value >= 100 ? Math.round(value) : value.toFixed(1)} ${units[i]}`;
  }

  const store = {
    get(key, fallback) { try { return localStorage.getItem(key) || fallback; } catch { return fallback; } },
    set(key, value) { try { localStorage.setItem(key, value); } catch { /* private mode */ }},
    remove(key) { try { localStorage.removeItem(key); } catch { /* private mode */ }},
  };

  // Recently viewed: the documents opened lately, newest first. Without accounts the list is kept in this browser.
  // Signed in, it lives on the server, so it follows the person from one device to the next. Switched off per device
  // in Settings.
  const viewed = {
    max: 24,
    synced: false,
    cache: [],
    on: () => store.get('lexicon.history', 'yes') !== 'no',
    local() {
      try {
        const list = JSON.parse(store.get('lexicon.recent', '[]'));
        return Array.isArray(list) ? list.filter((n) => Number.isInteger(n)) : [];
      } catch { return []; }
    },
    ids() { return this.synced ? this.cache : this.local(); },
    save(list) {
      const next = list.slice(0, this.max);
      if (this.synced) this.cache = next; else store.set('lexicon.recent', JSON.stringify(next));
    },
    add(id) {
      const list = this.ids();
      if (!this.on() || list[0] === id) return false;
      this.save([id, ...list.filter((n) => n !== id)]);
      if (this.synced) post('api/me/viewed', { id }).catch(() => {});
      return true;
    },
    clear() {
      if (this.synced) { this.cache = []; api('api/me/viewed', { method: 'DELETE' }).catch(() => {}); }
      else store.remove('lexicon.recent');
    },
    // Fetch the person's list. The first time, a list this browser kept on its own is handed over.
    async refresh() {
      if (!this.synced) return;
      try {
        let ids = (await api('api/me/viewed')).ids;
        const own = this.local();
        if (own.length) {
          if (!ids.length) { await post('api/me/viewed/import', { ids: own }); ids = (await api('api/me/viewed')).ids; }
          store.remove('lexicon.recent');
        }
        this.cache = ids;
      } catch { /* keep what we had */ }
    },
  };

  let toastTimer = null;
  function toast(text) {
    const box = $('#toast');
    box.textContent = text;
    box.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => box.classList.remove('show'), 1800);
  }

  // Everything that changes something carries a header only Lexicon's own page sends, which is how the server tells
  // it from another site's form. A 401 means the session ended (or was never there): back to the sign-in screen.
  async function api(url, options = {}) {
    const { quiet, ...init } = options;
    if (init.method && init.method !== 'GET') init.headers = { 'X-Lexicon-Request': '1', ...init.headers };
    const res = await fetch(url, init);
    if (!res.ok) {
      if (res.status === 401 && !quiet && state.auth && state.auth.auth) showSignIn();
      const err = new Error(`HTTP ${res.status}`);
      err.status = res.status;
      try { err.detail = (await res.json()).detail; } catch { /* no explanation sent */ }
      throw err;
    }
    return res.json();
  }

  const post = (url, body, options = {}) => api(url, {
    method: 'POST',
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    ...options,
  });

  // What went wrong, in words the server chose (or a plain fallback).
  const why = (err) => (typeof err.detail === 'string' && err.detail) || (err.status ? 'That didn’t work. Check what you typed.' : 'Can’t reach the server.');

  const ICONS = {
    folder: '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 7.2c0-.9.7-1.7 1.7-1.7h4l2 2.2h7.6c.9 0 1.7.8 1.7 1.7v7.9c0 .9-.8 1.7-1.7 1.7H5.2c-1 0-1.7-.8-1.7-1.7V7.2Z"/></svg>',
    page: '<svg viewBox="0 0 24 24" width="34" height="34" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" aria-hidden="true"><path d="M6 2.75h8.2L19 7.55V20a1.25 1.25 0 0 1-1.25 1.25H6A1.25 1.25 0 0 1 4.75 20V4A1.25 1.25 0 0 1 6 2.75Z"/><path d="M14 2.9v4.7h4.8"/></svg>',
    chevron: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>',
    chevronDown: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>',
  };

  // ---------------------------------------------------------------- state and routes

  const state = {
    view: null,          // the folder or search currently on screen (documents open on top of it)
    renderedKey: null,
    token: 0,            // lets a slow response be dropped when the person has already moved on
    sort: store.get('lexicon.sort', 'name'),
    order: store.get('lexicon.order', 'asc'),
    expandResults: false, // search results open their preview by themselves; set from Settings by applyPrefs()
    tree: null,
    expanded: new Set(),
    status: null,
    revision: null,
    lastFolder: '',
    navCount: 0,
    viewerKey: null,
    viewerId: null,      // the document open in the viewer
    viewerDoc: null,
    nav: null,           // the list that document was opened from: { q, items: [{ id, page }] }
    stepping: false,     // moving to the next or previous document is under way
    replacing: false,    // the next address change is a step, not a new place in the history
    stepIn: null,
    reader: null,        // the page reader's working parts while a document is open in it
    pollTimer: null,
    auth: null,          // { auth, user } from the server: whether sign-in is on, and who this is
    signIn: false,       // the sign-in screen is up
  };

  // What Settings changes. Everything lives in this browser (localStorage), so each device keeps its own,
  // and the server stays stateless. index.html applies the same choices before first paint.
  function applyPrefs() {
    const root = document.documentElement;
    const theme = store.get('lexicon.theme', 'system');
    if (theme === 'dark' || theme === 'light') root.dataset.theme = theme; else delete root.dataset.theme;
    if (store.get('lexicon.density', 'comfortable') === 'compact') root.dataset.density = 'compact'; else delete root.dataset.density;
    if (store.get('lexicon.details', 'yes') === 'no') root.dataset.details = 'off'; else delete root.dataset.details;
    if (store.get('lexicon.filetype', 'yes') === 'no') root.dataset.filetype = 'off'; else delete root.dataset.filetype;
    state.expandResults = store.get('lexicon.expandResults', 'no') === 'yes';
  }
  applyPrefs();

  const ORDER_LABELS = {
    name: ['A to Z', 'Z to A'],
    added: ['Oldest first', 'Newest first'],
    modified: ['Oldest first', 'Newest first'],
    size: ['Smallest first', 'Largest first'],
    pages: ['Fewest first', 'Most first'],
  };

  const hashes = {
    browse: (path = '') => (path ? `#/browse/${enc(path)}` : '#/'),
    settings: () => '#/settings',
    search: (q, folder = '') => `#/search/${enc(q)}${folder ? `?in=${enc(folder)}` : ''}`,
    doc: (id, page = 1, q = '') => `#/doc/${id}/${page || 1}${q ? `?q=${enc(q)}` : ''}`,
  };

  function parseHash() {
    const raw = location.hash.replace(/^#/, '') || '/';
    const [path, query = ''] = raw.split('?');
    const seg = path.split('/').filter(Boolean).map(dec);
    const params = new URLSearchParams(query);
    if (seg[0] === 'search') return { name: 'search', q: seg[1] || '', folder: params.get('in') || '' };
    if (seg[0] === 'doc') return { name: 'doc', id: Number(seg[1]), page: Number(seg[2]) || 1, q: params.get('q') || '' };
    if (seg[0] === 'settings') return { name: 'settings' };
    return { name: 'browse', path: seg[0] === 'browse' ? seg[1] || '' : '' };
  }

  const viewKey = (v) => JSON.stringify(v) + state.sort + state.order;

  async function route() {
    const r = parseHash();
    if (r.name === 'doc') {
      if (!state.view) {
        state.view = { name: 'browse', path: '' };
        await render(state.view);
      }
      openViewer(r);
      return;
    }
    closeViewerUI();
    const searchBox = $('#q');
    // The page only fills the box when the address and the box disagree (back button, a link). Searching runs on the
    // trimmed text, so writing it back while someone is typing would eat the space they just typed.
    if (r.name === 'search') { if (searchBox.value.trim() !== r.q) searchBox.value = r.q; }
    else if (document.activeElement !== searchBox) searchBox.value = '';
    state.view = r;
    const shelfChanged = state.viewedChanged && r.name === 'browse' && r.path === '';
    state.viewedChanged = false;
    if (state.renderedKey === viewKey(r) && !shelfChanged) { markTree(); return; } // came back from a document: keep scroll position
    await render(r, { keepScroll: shelfChanged });
  }

  async function render(view, { keepScroll = false } = {}) {
    const token = ++state.token;
    const main = $('#main');
    const scroll = main.scrollTop;
    let node;
    try {
      if (view.name === 'search') node = await buildSearch(view);
      else if (view.name === 'settings') node = await buildSettings();
      else node = await buildBrowse(view);
    } catch (err) {
      node = errorView(err);
    }
    if (token !== state.token) return;
    main.replaceChildren(node);
    main.scrollTop = keepScroll ? scroll : 0;
    state.renderedKey = viewKey(view);
    markTree();
  }

  function errorView(err) {
    if (err.status === 404) {
      return el('div', { class: 'empty' },
        el('h1', null, 'That folder is gone'),
        el('p', null, 'It may have been moved or deleted. Pick another folder from the list, or go back to the index.'),
        el('a', { class: 'btn', href: '#/' }, 'Open the index'));
    }
    return el('div', { class: 'empty' },
      el('h1', null, 'Lexicon can’t reach the server'),
      el('p', null, 'Check that the container is running, then reload this page.'));
  }

  // ---------------------------------------------------------------- documents

  function thumb(doc) {
    const placeholder = () => el('span', { class: 'ph', html: ICONS.page });
    if (!doc.thumb) return placeholder();
    const img = el('img', { src: doc.thumb, alt: '', loading: 'lazy', decoding: 'async' });
    img.addEventListener('error', () => img.replaceWith(placeholder()));
    return img;
  }

  // PDF, DOCX, PNG...: a small label for what kind of file it is. Settings can hide it.
  const typeTag = (doc) => el('span', { class: 'tag' }, doc.filename.split('.').pop().toUpperCase());

  // The name shown for a document. A file saved as air-compressor-manual.pdf reads as "Air Compressor Manual", with the
  // real file name kept in view underneath, unless Settings turned that off.
  const tidyOn = () => store.get('lexicon.tidy', 'yes') !== 'no';
  const nameOf = (doc) => (tidyOn() && doc.tidy) || doc.title;
  const fileLine = (doc, className) => (tidyOn() && doc.tidy ? el('div', { class: className }, doc.filename) : null);

  function docCard(doc) {
    let note = null;
    if (doc.status === 'error') note = el('div', { class: 'note is-warn', title: doc.error || '' }, doc.error || 'This file can’t be read.');
    else if (doc.status === 'ocr') note = el('div', { class: 'note' }, `Reading scans, ${doc.ocr_done} of ${doc.ocr_total} pages`);
    else if (doc.status === 'queued' || doc.status === 'indexing') note = el('div', { class: 'note' }, 'Waiting to be indexed');
    return el('a', { class: 'card', href: hashes.doc(doc.id), title: doc.path },
      el('div', { class: 'cover' }, thumb(doc)),
      el('div', { class: 'card-title' }, nameOf(doc)),
      fileLine(doc, 'card-file'),
      doc.status === 'error' ? null : el('div', { class: 'card-meta' }, el('span', null, plural(doc.pages, 'page')), el('span', null, fmtSize(doc.size)), typeTag(doc)),
      note);
  }

  function folderTile(folder) {
    return el('a', { class: 'folder', href: hashes.browse(folder.path) },
      el('span', { html: ICONS.folder }),
      el('span', { class: 'folder-name' }, folder.name),
      el('span', { class: 'count' }, folder.count));
  }

  function breadcrumbs(crumbs) {
    const nodes = [el('a', { href: '#/' }, 'Index')];
    for (const crumb of crumbs) {
      nodes.push(el('span', { class: 'sep', 'aria-hidden': 'true' }, '/'));
      nodes.push(el('a', { href: hashes.browse(crumb.path) }, crumb.name));
    }
    return el('nav', { class: 'crumbs', 'aria-label': 'Breadcrumb' }, nodes);
  }

  // A row of the documents opened lately, scrolling sideways. On a computer the arrows do the scrolling.
  async function recentlyViewed() {
    if (!viewed.on()) return null;
    await viewed.refresh();
    const ids = viewed.ids();
    if (!ids.length) return null;
    let docs;
    try { docs = (await api(`api/documents?ids=${ids.join(',')}`)).documents; } catch { return null; }
    if (docs.length !== ids.length) viewed.save(docs.map((d) => d.id)); // forget documents that were removed
    docs = docs.slice(0, 12);
    if (!docs.length) return null;

    const row = el('div', { class: 'shelf-row' }, docs.map(docCard));
    const prev = el('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Scroll left', html: CHEVRONS.prev });
    const next = el('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Scroll right', html: CHEVRONS.next });
    const nav = el('div', { class: 'shelf-nav' }, prev, next);
    const slow = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
    const by = (dir) => row.scrollBy({ left: dir * row.clientWidth * 0.85, behavior: slow ? 'auto' : 'smooth' });
    prev.addEventListener('click', () => by(-1));
    next.addEventListener('click', () => by(1));
    const update = () => {
      nav.hidden = row.scrollWidth <= row.clientWidth + 1;
      prev.disabled = row.scrollLeft <= 1;
      next.disabled = row.scrollLeft + row.clientWidth >= row.scrollWidth - 1;
    };
    row.addEventListener('scroll', update, { passive: true });
    if (window.ResizeObserver) new ResizeObserver(update).observe(row); else requestAnimationFrame(update);

    return el('section', { class: 'shelf', 'aria-label': 'Recently viewed' },
      el('div', { class: 'shelf-head' }, el('h2', null, 'Recently viewed'), nav),
      row);
  }

  async function buildBrowse({ path }) {
    state.lastFolder = path;
    const data = await api(`api/browse?path=${enc(path)}&sort=${state.sort}&order=${state.order}`);
    const atRoot = path === '';
    const page = el('div', { class: 'page' });

    const title = atRoot ? 'Index' : data.breadcrumbs[data.breadcrumbs.length - 1].name;
    const tools = el('div', { class: 'tools' });
    if (data.documents.length > 1) {
      const select = el('select', { class: 'select', 'aria-label': 'Sort by' },
        [['name', 'Name'], ['added', 'Date added'], ['modified', 'Date modified'], ['size', 'Size'], ['pages', 'Pages']]
          .map(([value, label]) => el('option', { value, selected: value === state.sort }, label)));
      select.addEventListener('change', () => {
        state.sort = select.value;
        state.order = state.sort === 'name' ? 'asc' : 'desc'; // dates, sizes and page counts read best biggest or newest first
        store.set('lexicon.sort', state.sort);
        store.set('lexicon.order', state.order);
        render(state.view);
      });
      const labels = ORDER_LABELS[state.sort];
      const order = el('button', { class: 'btn', type: 'button', 'aria-label': `Order: ${state.order === 'asc' ? labels[0] : labels[1]}. Click to reverse.` },
        state.order === 'asc' ? labels[0] : labels[1]);
      order.addEventListener('click', () => { state.order = state.order === 'asc' ? 'desc' : 'asc'; store.set('lexicon.order', state.order); render(state.view); });
      tools.append(select, order);
    }

    page.append(el('div', { class: 'head' },
      el('div', null,
        atRoot ? null : breadcrumbs(data.breadcrumbs.slice(0, -1)),
        el('h1', null, title),
        el('div', { class: 'sub' }, plural(data.total, 'document'))),
      tools));

    if (data.total === 0) {
      page.append(emptyLibrary(atRoot));
      return page;
    }

    if (data.folders.length) page.append(el('div', { class: 'folders' }, data.folders.map(folderTile)));

    if (atRoot) {
      const shelf = await recentlyViewed();
      if (shelf) page.append(shelf);
    }

    let showedRecent = false;
    if (atRoot && data.total >= 6) {
      const recent = await api('api/recent?limit=12');
      if (recent.documents.length) {
        showedRecent = true;
        page.append(el('h2', null, 'Recently added'), el('div', { class: 'grid' }, recent.documents.map(docCard)));
      }
    }

    if (data.documents.length) {
      if (data.folders.length || showedRecent) page.append(el('h2', null, atRoot ? 'Documents at the top level' : 'Documents in this folder'));
      page.append(el('div', { class: 'grid' }, data.documents.map(docCard)));
    }
    return page;
  }

  function emptyLibrary(atRoot) {
    if (!atRoot) {
      return el('div', { class: 'empty' }, el('h1', null, 'No documents here'), el('p', null, 'This folder is empty. Pick another one from the list.'));
    }
    const interval = state.status && state.status.scan_interval;
    const every = interval ? `Lexicon checks for new files every ${interval >= 120 ? `${Math.round(interval / 60)} minutes` : `${interval} seconds`}, or you can` : 'You can';
    return el('div', { class: 'empty' },
      el('h1', null, 'Your index is empty'),
      el('p', null, 'Put PDFs, Word files, images or text files in the folder you mounted at ', el('code', null, (state.status && state.status.library) || '/manuals'), '. Subfolders become folders here.'),
      el('p', null, `${every} look for them now.`),
      el('button', { class: 'btn', type: 'button', onclick: rescan }, 'Look for files'));
  }

  // ---------------------------------------------------------------- settings

  const panel = (title, ...children) => el('section', { class: 'panel' }, el('h2', null, title), ...children);
  const row = (title, help, control) => el('div', { class: 'row' },
    el('div', { class: 'row-text' }, title ? el('div', { class: 'row-title' }, title) : null, help ? el('div', { class: 'row-help' }, help) : null),
    control);

  function segmented(label, options, current, onPick) {
    const group = el('div', { class: 'seg', role: 'radiogroup', 'aria-label': label });
    const buttons = options.map(([value, text]) => {
      const button = el('button', { type: 'button', role: 'radio', 'aria-checked': String(value === current) }, text);
      button.addEventListener('click', () => {
        if (button.getAttribute('aria-checked') === 'true') return;
        buttons.forEach((b) => b.setAttribute('aria-checked', 'false'));
        button.setAttribute('aria-checked', 'true');
        onPick(value);
      });
      return button;
    });
    group.append(...buttons);
    return group;
  }

  function toggle(label, checked, onChange) {
    const input = el('input', { type: 'checkbox', role: 'switch', checked, 'aria-label': label });
    input.addEventListener('change', () => onChange(input.checked));
    return el('label', { class: 'switch' }, input, el('span', { class: 'track', 'aria-hidden': 'true' }));
  }

  const remember = (key, value) => { store.set(`lexicon.${key}`, value); applyPrefs(); toast('Saved'); };

  function libraryFacts(st) {
    const every = st.scan_interval
      ? `Every ${st.scan_interval >= 120 ? plural(Math.round(st.scan_interval / 60), 'minute') : plural(st.scan_interval, 'second')}`
      : 'Only at startup, and when you press Rescan';
    const facts = [
      ['Documents', `${plural(st.documents, 'document')}, ${plural(st.pages, 'page')}`],
      ['Reading scanned pages', st.ocr_enabled ? `On (${(st.ocr_langs || 'eng').split('+').join(', ')})` : 'Off'],
      ['Looks for new files', every],
      ['Version', st.version],
    ];
    return el('dl', { class: 'about' }, facts.flatMap(([k, v]) => [el('dt', null, k), el('dd', null, v)]));
  }

  function clearViewed() {
    const button = el('button', { class: 'btn', type: 'button', disabled: viewed.ids().length === 0 }, 'Clear');
    button.addEventListener('click', () => {
      viewed.clear();
      button.disabled = true;
      state.viewedChanged = true;
      toast('Cleared');
    });
    return button;
  }

  async function buildSettings() {
    const [st, who] = await Promise.all([api('api/status'), api('api/auth/state')]);
    state.status = st;
    state.auth = who;
    viewed.synced = !!who.auth;
    if (viewed.synced) await viewed.refresh();
    const people = who.auth && who.user.admin ? await usersPanel(who.user) : null;

    return el('div', { class: 'page settings' },
      el('div', { class: 'head' }, el('div', null,
        el('h1', null, 'Settings'),
        el('div', { class: 'sub' }, 'Saved in this browser, so each device keeps its own.'))),

      panel('Appearance',
        row('Theme', 'System follows your device’s light or dark setting.',
          segmented('Theme', [['system', 'System'], ['dark', 'Dark'], ['light', 'Light']], store.get('lexicon.theme', 'system'),
            (value) => remember('theme', value))),
        row('Card size', 'Compact fits more documents on the screen.',
          segmented('Card size', [['comfortable', 'Comfortable'], ['compact', 'Compact']], store.get('lexicon.density', 'comfortable'),
            (value) => remember('density', value))),
        row('Details under each document', 'Show the page count and file size.',
          toggle('Show details under each document', store.get('lexicon.details', 'yes') !== 'no',
            (on) => remember('details', on ? 'yes' : 'no'))),
        row('File type', 'Label each document PDF, DOCX, PNG and so on.',
          toggle('Show file type', store.get('lexicon.filetype', 'yes') !== 'no',
            (on) => remember('filetype', on ? 'yes' : 'no'))),
        row('Tidy up file names', 'Show air-compressor-manual.pdf as Air Compressor Manual. The real file name stays visible underneath.',
          toggle('Tidy up file names', tidyOn(), (on) => remember('tidy', on ? 'yes' : 'no'))),
        row('Recently viewed', viewed.synced
          ? 'Remember the documents you open and show them at the top of the index. Your list follows you to every device you sign in on, and this switch is for this device.'
          : 'Remember the documents you open and show them at the top of the index.',
          toggle('Show recently viewed', viewed.on(), (on) => remember('history', on ? 'yes' : 'no')))),

      panel('Search',
        row('Open previews automatically', 'Show the matching text in every search result, without pressing View.',
          toggle('Open previews automatically', state.expandResults,
            (on) => remember('expandResults', on ? 'yes' : 'no')))),

      panel('Reading',
        row('Document viewer', 'Automatic uses Lexicon’s own page reader on phones and tablets, where browsers can’t scroll or zoom a PDF shown inside a page, and your browser’s viewer on a computer.',
          segmented('Document viewer', [['auto', 'Automatic'], ['native', 'Browser’s own'], ['reader', 'Lexicon’s reader']], store.get('lexicon.viewer', 'auto'),
            (value) => remember('viewer', value)))),

      panel('Index',
        libraryFacts(st),
        row('Rescan now', 'Look for new, changed and removed files. Lexicon also checks on its own.',
          el('button', { class: 'btn', type: 'button', onclick: () => { rescan(); toast('Looking for changes'); } }, 'Rescan')),
        el('p', { class: 'row-help foot' }, 'To change how Lexicon scans or reads scans, edit your compose file and restart. ',
          el('a', { href: 'https://github.com/thornygravy/lexicon#configuration', target: '_blank', rel: 'noopener' }, 'What each option does'))),

      who.auth ? accountPanel(who.user) : openPanel(),
      people,

      panel('This device',
        who.auth ? null : row('Clear recently viewed', 'Forget which documents you opened on this device. Nothing is deleted.', clearViewed()),
        row('Reset settings', 'Go back to the defaults on this device. Your files and index aren’t touched.',
          el('button', {
            class: 'btn',
            type: 'button',
            onclick: () => {
              ['theme', 'density', 'details', 'filetype', 'tidy', 'expandResults', 'viewer', 'history', 'sort', 'order'].forEach((k) => store.remove(`lexicon.${k}`));
              state.sort = 'name';
              state.order = 'asc';
              applyPrefs();
              render(state.view);
              toast('Settings reset');
            },
          }, 'Reset'))));
  }

  // ---------------------------------------------------------------- search

  async function buildSearch({ q, folder }) {
    const page = el('div', { class: 'page' });
    const scopeFolder = folder || state.lastFolder;
    const first = await api(`api/search?q=${enc(q)}&folder=${enc(folder)}&limit=30&offset=0`);

    const head = el('div', null,
      el('h1', null, `“${q}”`),
      el('div', { class: 'sub' }, first.total ? plural(first.total, 'document') + (folder ? ` in ${folder}` : '') : `Nothing found${folder ? ` in ${folder}` : ''}`));
    if (scopeFolder) {
      const box = el('input', { type: 'checkbox', checked: !!folder });
      box.addEventListener('change', () => { location.hash = hashes.search(q, box.checked ? scopeFolder : ''); });
      head.append(el('label', { class: 'scope' }, box, `Only search in ${scopeFolder}`));
    }
    page.append(el('div', { class: 'head' }, head));

    if (!first.total) {
      const working = state.status && (state.status.queued || state.status.ocr_pages_left);
      page.append(el('div', { class: 'empty', style: 'margin-top:4vh' },
        el('p', null, 'No document has those words in its text or its file name. Check the spelling, or try fewer words.'),
        working ? el('p', null, 'Lexicon is still reading some files. Scanned pages become searchable as soon as they’re read.') : null));
      return page;
    }

    const list = el('div', { class: 'results' });
    first.results.forEach((r) => list.append(resultItem(r, q)));
    page.append(list);

    let offset = first.results.length;
    if (offset < first.total) {
      const button = el('button', { class: 'btn', type: 'button' }, `Show more results`);
      const wrap = el('div', { class: 'load-more' }, button);
      button.addEventListener('click', async () => {
        button.disabled = true;
        const next = await api(`api/search?q=${enc(q)}&folder=${enc(folder)}&limit=30&offset=${offset}`);
        next.results.forEach((r) => list.append(resultItem(r, q)));
        offset += next.results.length;
        if (offset >= first.total) wrap.remove(); else button.disabled = false;
      });
      page.append(wrap);
    }
    return page;
  }

  function excerpt(pageNumber, snippetHtml, href) {
    return el('a', { class: 'excerpt', href },
      el('span', { class: 'pg' }, `p. ${pageNumber}`),
      el('span', { class: 'tx', html: snippetHtml }));
  }

  function resultItem(doc, q) {
    const href = hashes.doc(doc.id, doc.page || 1, q);
    const hasText = !!doc.snippet; // a file whose name matches but whose pages don't has nothing to preview
    const pagesHit = doc.matches || 1;

    const meta = el('div', { class: 'result-meta' },
      el('span', null, doc.folder || 'Index'),
      typeTag(doc),
      el('span', { class: 'hits' }, hasText ? (pagesHit === 1 ? '1 page matches' : `${pagesHit.toLocaleString()} pages match`) : 'File name matches'));

    const main = el('div', { class: 'result-main' }, el('a', { class: 'result-title', href }, nameOf(doc)), fileLine(doc, 'result-file'), meta);
    const row = el('article', { class: 'result' },
      el('a', { class: 'cover', href, tabindex: '-1', 'aria-hidden': 'true' }, thumb(doc)),
      main);
    if (!hasText) return row;

    // The matching text: the best page first, and the rest of the matching pages on request.
    const excerpts = el('div', { class: 'excerpts' }, excerpt(doc.page, doc.snippet, href));
    const detail = el('div', { class: 'result-detail', id: `result-${doc.id}`, hidden: !state.expandResults }, excerpts);

    if (doc.matches > 1) {
      const more = el('button', { class: 'more', type: 'button', 'aria-expanded': 'false' }, `Show ${plural(doc.matches - 1, 'more page')}`);
      let expanded = false;
      more.addEventListener('click', async () => {
        if (!expanded) {
          const data = await api(`api/documents/${doc.id}/matches?q=${enc(q)}`);
          excerpts.replaceChildren(...data.pages.map((p) => excerpt(p.page, p.snippet, hashes.doc(doc.id, p.page, q))));
          more.textContent = 'Show fewer pages';
        } else {
          excerpts.replaceChildren(excerpt(doc.page, doc.snippet, href));
          more.textContent = `Show ${plural(doc.matches - 1, 'more page')}`;
        }
        expanded = !expanded;
        more.setAttribute('aria-expanded', String(expanded));
      });
      detail.append(more);
    }

    const label = el('span', null, state.expandResults ? 'Hide' : 'View');
    const see = el('button', {
      class: 'btn btn-small see', type: 'button', 'aria-expanded': String(state.expandResults), 'aria-controls': detail.id,
    }, label, el('span', { html: ICONS.chevronDown }));
    see.addEventListener('click', () => {
      const open = detail.hidden;
      detail.hidden = !open;
      label.textContent = open ? 'Hide' : 'View';
      see.setAttribute('aria-expanded', String(open));
    });

    row.append(el('div', { class: 'result-action' }, see), detail);
    return row;
  }

  const searchBox = $('#q');
  let searchTimer = null;

  function goSearch(value) {
    const text = value.trim();
    const current = parseHash();
    if (!text) {
      if (current.name === 'search') location.hash = hashes.browse(state.lastFolder);
      return;
    }
    const target = hashes.search(text, current.name === 'search' ? current.folder : '');
    if (current.name === 'search') {
      history.replaceState(null, '', target); // typing shouldn't fill the back button with one entry per letter
      route();
    } else {
      location.hash = target;
    }
  }

  // The X in the search box: empty it, leave the results and go back to the folder you were in.
  $('#searchClear').addEventListener('click', () => {
    clearTimeout(searchTimer);
    searchBox.value = '';
    goSearch('');
    searchBox.focus();
  });

  searchBox.addEventListener('input', () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => goSearch(searchBox.value), 260); });
  $('#searchForm').addEventListener('submit', (e) => { e.preventDefault(); clearTimeout(searchTimer); goSearch(searchBox.value); searchBox.blur(); });

  // ---------------------------------------------------------------- folder tree

  async function loadTree() {
    state.tree = await api('api/folders');
    renderTree();
  }

  function treeItem(node, isRoot) {
    const kids = node.children || [];
    const open = isRoot || state.expanded.has(node.path);
    const li = el('li');
    const row = el('div', { class: 'tree-row', 'data-path': node.path });
    if (kids.length && !isRoot) {
      const chev = el('button', { class: 'chev', type: 'button', 'aria-expanded': String(open), 'aria-label': `Show folders inside ${node.name}`, html: ICONS.chevron });
      chev.addEventListener('click', () => {
        const nowOpen = chev.getAttribute('aria-expanded') !== 'true';
        chev.setAttribute('aria-expanded', String(nowOpen));
        if (nowOpen) state.expanded.add(node.path); else state.expanded.delete(node.path);
        const sub = li.querySelector(':scope > ul');
        if (sub) sub.hidden = !nowOpen;
      });
      row.append(chev);
    } else {
      row.append(el('span', { class: 'chev-gap' }));
    }
    row.append(el('a', { class: 'tree-link', href: hashes.browse(node.path), onclick: () => document.body.classList.remove('nav-open') },
      el('span', { class: 'tree-name' }, node.name),
      el('span', { class: 'count' }, node.count)));
    li.append(row);
    if (kids.length) {
      const ul = el('ul', null, kids.map((k) => treeItem(k, false)));
      ul.hidden = !open;
      li.append(ul);
    }
    return li;
  }

  function renderTree() {
    if (!state.tree) return;
    const root = { name: 'Index', path: '', count: state.tree.total, children: state.tree.folders };
    $('#tree').replaceChildren(el('ul', null, treeItem(root, true)));
    markTree();
  }

  function markTree() {
    const onSettings = state.view && state.view.name === 'settings';
    const cog = $('#settingsLink');
    cog.classList.toggle('is-current', !!onSettings);
    if (onSettings) cog.setAttribute('aria-current', 'page'); else cog.removeAttribute('aria-current');
    if (!state.tree) return;
    const current = state.view && state.view.name === 'browse' ? state.view.path : null;
    if (current) {
      const parts = current.split('/');
      let changed = false;
      for (let i = 1; i < parts.length; i++) {
        const ancestor = parts.slice(0, i).join('/');
        if (!state.expanded.has(ancestor)) { state.expanded.add(ancestor); changed = true; }
      }
      if (changed) { renderTree(); return; }
    }
    $$('.tree-row').forEach((row) => {
      const here = current !== null && row.dataset.path === current;
      row.classList.toggle('is-current', here);
      if (here) row.querySelector('.tree-link').setAttribute('aria-current', 'page');
      else row.querySelector('.tree-link').removeAttribute('aria-current');
    });
  }

  // ---------------------------------------------------------------- status

  function renderStatus(s) {
    const box = $('#status');
    box.classList.remove('is-warn');
    if (!s) { box.textContent = 'Can’t reach the server'; box.classList.add('is-warn'); return; }
    let text;
    let busy = false;
    if (s.last_scan_error) { text = s.last_scan_error; box.classList.add('is-warn'); }
    else if (s.last_scan === null) { text = 'Looking for files'; busy = true; }
    else if (s.queued) { text = `Indexing ${plural(s.queued, 'file')}`; busy = true; }
    else if (s.ocr_pages_left) { text = `Reading scans, ${plural(s.ocr_pages_left, 'page')} left`; busy = true; }
    else { text = `${plural(s.documents, 'document')}, ${plural(s.pages, 'page')}`; }
    box.replaceChildren(...[busy ? el('span', { class: 'dot' }) : null, el('span', null, text)].filter(Boolean));
  }

  async function pollStatus() {
    clearTimeout(state.pollTimer);
    let busy = false;
    try {
      const s = await api('api/status');
      state.status = s;
      renderStatus(s);
      busy = !!(s.scanning || s.queued || s.ocr_pages_left);
      if (state.revision !== null && s.revision !== state.revision) {
        await loadTree();
        const v = state.view;
        if (v && v.name === 'browse' && $('#viewer').hidden) await render(v, { keepScroll: true });
      }
      state.revision = s.revision;
    } catch {
      renderStatus(null);
    }
    if (!state.signIn) state.pollTimer = setTimeout(pollStatus, busy ? 2500 : 15000);
  }

  async function rescan() {
    try { await api('api/scan', { method: 'POST' }); } catch { /* status line shows the problem */ }
    setTimeout(pollStatus, 400);
  }
  $('#rescan').addEventListener('click', rescan);

  // ---------------------------------------------------------------- next and previous document

  // The viewer steps through the list a document was opened from: a search's results, a folder, a row of cards.
  // The list is remembered for the tab, so a reload keeps it. A document opened cold (a bookmark, a shared link)
  // falls back to the other documents in its own folder.
  const NAV_KEY = 'lexicon.nav';
  const saveNav = () => { try { sessionStorage.setItem(NAV_KEY, JSON.stringify(state.nav)); } catch { /* private mode */ } };
  function loadNav() {
    try {
      const nav = JSON.parse(sessionStorage.getItem(NAV_KEY) || 'null');
      if (nav && Array.isArray(nav.items) && nav.items.every((it) => Number.isInteger(it.id) && Number.isInteger(it.page))) return nav;
    } catch { /* nothing usable saved */ }
    return null;
  }
  state.nav = loadNav();

  const docRef = (href) => {
    const m = /^#\/doc\/(\d+)\/(\d+)/.exec(href || '');
    return m ? { id: Number(m[1]), page: Number(m[2]) || 1 } : null;
  };

  // Opening a document from a list records that list, in the order it is on the screen.
  document.addEventListener('click', (e) => {
    const link = e.target.closest && e.target.closest('a[href^="#/doc/"]');
    if (!link) return;
    const list = link.closest('.results, .grid, .shelf-row');
    let items = [];
    let q = '';
    if (list && list.classList.contains('results')) {
      q = state.view && state.view.name === 'search' ? state.view.q : '';
      items = [...list.querySelectorAll('.result-title')].map((a) => docRef(a.getAttribute('href')));
    } else if (list) {
      items = [...list.querySelectorAll('a.card')].map((a) => docRef(a.getAttribute('href')));
    }
    items = items.filter(Boolean);
    state.nav = items.length > 1 ? { q, items } : null;
    saveNav();
  }, true);

  function neighbour(dir) {
    const nav = state.nav;
    if (!nav || state.viewerId === null) return null;
    const at = nav.items.findIndex((it) => it.id === state.viewerId);
    return at < 0 ? null : nav.items[at + dir] || null;
  }

  // "Folder, 4 pages, 3 of 9": where the document is in the list that can be stepped through.
  function renderViewerSub() {
    const doc = state.viewerDoc;
    if (!doc) return;
    const nav = state.nav;
    const at = nav ? nav.items.findIndex((it) => it.id === doc.id) : -1;
    const place = at >= 0 && nav.items.length > 1 ? `, ${at + 1} of ${nav.items.length}` : '';
    const file = tidyOn() && doc.tidy ? `${doc.filename}, ` : ''; // the real name, when the title above is the tidied one
    $('#viewerPath').textContent = `${file}${doc.folder || 'Index'}, ${plural(doc.pages, 'page')}${place}`;
  }

  async function ensureNeighbours(doc, key) {
    if (state.nav && state.nav.items.some((it) => it.id === doc.id)) return;
    try {
      const data = await api(`api/browse?path=${enc(doc.folder || '')}&sort=${state.sort}&order=${state.order}`);
      if (state.viewerKey !== key) return;
      state.nav = data.documents.length > 1 ? { q: '', items: data.documents.map((d) => ({ id: d.id, page: 1 })) } : null;
      saveNav();
      renderViewerSub();
    } catch { /* no neighbours: stepping just does nothing */ }
  }

  const calm = () => !!(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches);

  // Go to the next (1) or previous (-1) document. The address is replaced rather than added to, so Close and Back
  // still return to the list instead of stepping back through every document swiped past.
  function stepDocument(dir) {
    const viewer = $('#viewer');
    if (viewer.hidden || state.stepping) return;
    const from = state.viewerId;
    const target = neighbour(dir);
    if (!target) {
      if (state.nav && state.nav.items.some((it) => it.id === from)) toast(dir > 0 ? 'That’s the last one' : 'That’s the first one');
      return;
    }
    state.stepping = true;
    setTimeout(() => { state.stepping = false; }, 1500); // never stay stuck if the address didn't change
    const body = $('#viewerBody');
    const go = () => {
      if (viewer.hidden || state.viewerId !== from) { body.classList.remove('out-left', 'out-right'); state.stepping = false; return; }
      state.replacing = true;
      state.stepIn = dir > 0 ? 'in-from-right' : 'in-from-left';
      location.replace(hashes.doc(target.id, target.page, state.nav.q));
    };
    if (calm()) { go(); return; }
    body.classList.add(dir > 0 ? 'out-left' : 'out-right');
    setTimeout(go, 130);
  }

  // Swipe sideways to step. Only in Lexicon's own reader (the browser's PDF viewer handles its own touches), and
  // only for a clear, deliberate flick: one finger, not zoomed in (then a sideways drag pans the page), not starting
  // at a screen edge (those belong to the browser's back gesture), mostly sideways, and the page itself didn't
  // scroll up or down meanwhile. Swiping left goes to the next document, like turning a page.
  (function swipeToStep() {
    const body = $('#viewerBody');
    const zoomed = () => !!window.visualViewport && window.visualViewport.scale > 1.02;
    let t = null;
    body.addEventListener('touchstart', (e) => {
      t = null;
      if (!body.classList.contains('is-reader') || e.touches.length !== 1 || zoomed()) return;
      const p = e.touches[0];
      if (p.clientX < 28 || p.clientX > window.innerWidth - 28) return;
      t = { x: p.clientX, y: p.clientY, at: Date.now(), top: body.scrollTop };
    }, { passive: true });
    body.addEventListener('touchmove', (e) => { if (t && (e.touches.length !== 1 || zoomed())) t = null; }, { passive: true });
    body.addEventListener('touchcancel', () => { t = null; }, { passive: true });
    body.addEventListener('touchend', (e) => {
      const s = t;
      t = null;
      if (!s || zoomed() || !e.changedTouches.length) return;
      const dx = e.changedTouches[0].clientX - s.x;
      const dy = e.changedTouches[0].clientY - s.y;
      const far = Math.min(120, Math.max(64, window.innerWidth * 0.2));
      if (Math.abs(dx) < far || Math.abs(dx) < Math.abs(dy) * 2.2) return;
      if (Math.abs(body.scrollTop - s.top) > 24 || Date.now() - s.at > 800) return;
      stepDocument(dx < 0 ? 1 : -1);
    }, { passive: true });
  })();

  // ---------------------------------------------------------------- viewer

  // Browsers on phones and tablets can't be relied on to show a PDF inside a page: iOS draws the first page at
  // its own size and won't flip or scroll it, and Android offers a download instead. So there Lexicon draws the
  // pages itself (server-made pictures, one per page, as wide as the screen). Computers keep the browser's viewer.
  function useReader() {
    const choice = store.get('lexicon.viewer', 'auto');
    if (choice === 'reader') return true;
    if (choice === 'native') return false;
    const touch = !!(window.matchMedia && matchMedia('(pointer: coarse)').matches);
    const ios = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    return touch || ios || navigator.pdfViewerEnabled === false;
  }

  const CHEVRONS = {
    prev: '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m15 6-6 6 6 6"/></svg>',
    next: '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>',
  };
  const BLANK_GIF = 'data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==';

  function teardownReader() {
    const r = state.reader;
    if (!r) return;
    state.reader = null;
    r.io.disconnect();
    clearTimeout(r.saveTimer);
    r.body.removeEventListener('scroll', r.onScroll);
    window.removeEventListener('resize', r.onResize);
    if (r.find) r.find.destroy();
    r.pill.remove();
    r.body.classList.remove('is-reader');
  }

  async function mountReader(body, doc, startPage, q, key) {
    const layout = await api(`api/documents/${doc.id}/layout`);
    if (state.viewerKey !== key) return;
    const sizes = layout.pages.flatMap(([w, h, n]) => Array.from({ length: n }, () => [w, h]));
    const total = sizes.length;
    if (!total) { body.replaceChildren(el('div', { class: 'viewer-msg' }, 'This file has no pages to show.')); return; }

    const reader = el('div', { class: total === 1 ? 'reader is-single' : 'reader' });
    const pages = sizes.map((_, i) => el('div', { class: 'rpage' }, el('span', { class: 'rnum', 'aria-hidden': 'true' }, i + 1)));
    reader.append(...pages);

    const input = el('input', { class: 'rp-num', type: 'text', inputmode: 'numeric', pattern: '[0-9]*', autocomplete: 'off', 'aria-label': 'Page number' });
    const prev = el('button', { class: 'rp-btn', type: 'button', 'aria-label': 'Previous page', html: CHEVRONS.prev });
    const next = el('button', { class: 'rp-btn', type: 'button', 'aria-label': 'Next page', html: CHEVRONS.next });
    const pill = el('div', { class: 'reader-pill', hidden: total < 2 }, prev, input, el('span', { class: 'rp-of' }, `of ${total.toLocaleString()}`), next);

    body.classList.add('is-reader');
    body.replaceChildren(reader);
    $('#viewer').append(pill);

    let tops = [];
    let width = 0;
    let current = 0;

    const pictureWidth = () => {
      const wanted = reader.clientWidth * Math.min(window.devicePixelRatio || 1, 3) * 1.25;
      return Math.max(800, Math.min(2000, Math.ceil(wanted / 200) * 200));
    };
    const pictureUrl = (n) => `api/documents/${doc.id}/pages/${n}.jpg?w=${pictureWidth()}&v=${doc.version}${q ? `&q=${enc(q)}` : ''}`;

    function measure() {
      width = reader.clientWidth;
      pages.forEach((node, i) => { node.style.height = `${Math.round(width * sizes[i][1] / sizes[i][0])}px`; });
      const origin = body.getBoundingClientRect().top - body.scrollTop;
      tops = pages.map((node) => node.getBoundingClientRect().top - origin);
    }

    let finder = null;

    function load(node) {
      const n = Number(node.dataset.n);
      if (finder) finder.near(n); // a scanned page's find boxes are only worked out for pages that are about to be seen
      if (node.querySelector('img')) return;
      const img = el('img', { alt: `Page ${n}`, decoding: 'async', draggable: 'false' });
      img.addEventListener('load', () => node.classList.add('is-loaded'));
      img.addEventListener('error', () => {
        node.classList.add('is-failed');
        node.querySelector('.rnum').textContent = 'This page didn’t load. Tap to try again.';
        node.addEventListener('click', () => {
          node.classList.remove('is-failed');
          node.querySelector('.rnum').textContent = String(n);
          img.removeAttribute('src');
          img.src = pictureUrl(n);
        }, { once: true });
      });
      img.src = pictureUrl(n);
      node.prepend(img);
    }

    function unload(node) {
      const img = node.querySelector('img');
      if (!img) return;
      img.src = BLANK_GIF; // Safari keeps a removed picture's memory until it is pointed at something else
      img.remove();
      node.classList.remove('is-loaded', 'is-failed');
    }

    pages.forEach((node, i) => { node.dataset.n = String(i + 1); });
    // Only the pages near the screen are kept as pictures, so a long book can't use up a phone's memory.
    const io = new IntersectionObserver((entries) => {
      for (const entry of entries) (entry.isIntersecting ? load : unload)(entry.target);
    }, { root: body, rootMargin: '200% 0px' });
    pages.forEach((node) => io.observe(node));

    function pageAtTop() {
      if (body.scrollTop + body.clientHeight >= body.scrollHeight - 4) return total;
      const y = body.scrollTop + body.clientHeight * 0.3;
      let lo = 0;
      let hi = total - 1;
      while (lo < hi) {
        const mid = (lo + hi + 1) >> 1;
        if (tops[mid] <= y) lo = mid; else hi = mid - 1;
      }
      return lo + 1;
    }

    function show(n) {
      current = n;
      if (document.activeElement !== input) input.value = String(n);
      prev.disabled = n <= 1;
      next.disabled = n >= total;
    }

    function goTo(n) {
      n = Math.max(1, Math.min(total, Math.round(n) || 1));
      body.scrollTop = Math.max(0, tops[n - 1] - 6);
      show(n);
      saveSpot();
    }

    // Keep the address in step with the page on screen, so a reload or a shared link comes back to it.
    function saveSpot() {
      const r = state.reader;
      if (!r) return;
      clearTimeout(r.saveTimer);
      r.saveTimer = setTimeout(() => {
        if (state.viewerKey !== key) return;
        history.replaceState(history.state, '', hashes.doc(doc.id, current, q));
      }, 300);
    }

    let frame = 0;
    const onScroll = () => {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        const n = pageAtTop();
        if (n !== current) { show(n); saveSpot(); }
      });
    };
    const onResize = () => {
      if (reader.clientWidth === width) return;
      const keep = current;
      measure();
      body.scrollTop = Math.max(0, tops[keep - 1] - 6);
    };

    prev.addEventListener('click', () => goTo(current - 1));
    next.addEventListener('click', () => goTo(current + 1));
    input.addEventListener('focus', () => input.select());
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') input.blur(); });
    input.addEventListener('blur', () => { const n = parseInt(input.value, 10); if (n) goTo(n); else show(current); });
    body.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('resize', onResize);
    state.reader = { io, body, pill, onScroll, onResize, saveTimer: 0 };

    measure();
    const first = Math.max(1, Math.min(total, startPage || 1));
    show(first);
    body.scrollTop = Math.max(0, tops[first - 1] - 6);
    finder = setupFind({ doc, body, pages, tops: () => tops, current: () => current });
    state.reader.find = finder;
  }

  // ---------------------------------------------------------------- find in a document

  // Find works like a browser's: type a word or phrase and every match on the pages is boxed, Enter (or the
  // arrows) steps through them, and the box in the bar says which one you are on. Pages with a text layer arrive
  // with their boxes. A scanned page has none until it is about to be seen, because its boxes come from reading
  // the picture, so those are asked for one page at a time and the count for them firms up as they arrive.
  function setupFind({ doc, body, pages, tops, current }) {
    const form = $('#findForm');
    const input = $('#findInput');
    const count = $('#findCount');
    const prevBtn = $('#findPrev');
    const nextBtn = $('#findNext');
    const touch = () => !!(window.matchMedia && matchMedia('(pointer: coarse)').matches);
    const squash = (text) => text.split(/\s+/).filter(Boolean).join(' ');

    let q = '';
    let list = []; // the pages with matches, in order: { page, count, rects: [] | null (not read yet), asked }
    const byPage = new Map();
    let at = null; // where we are: { e: an entry of list, k: which match on that page }
    let truncated = false;
    let run = 0; // numbers each search, so a late answer to an old one is dropped
    let abort = null;
    let timer = 0;
    let alive = true;
    const listeners = [];
    const listen = (target, type, fn, options) => { target.addEventListener(type, fn, options); listeners.push([target, type, fn, options]); };

    const total = () => list.reduce((n, e) => n + e.count, 0);

    form.hidden = false;
    input.value = '';
    refresh();

    function position() {
      let n = 0;
      for (const e of list) {
        if (e === at.e) return n + at.k + 1;
        n += e.count;
      }
      return 0;
    }

    function refresh() {
      const n = total();
      if (!q) count.textContent = '';
      else if (!n) count.textContent = '0/0';
      else count.textContent = `${at ? position() : 0}/${n.toLocaleString()}${truncated ? '+' : ''}`;
      prevBtn.disabled = nextBtn.disabled = n < 1;
    }

    function paint(entry) {
      const node = pages[entry.page - 1];
      if (!node) return;
      const old = $('.find-hits', node);
      if (old) old.remove();
      if (!entry.rects || !entry.rects.length) return;
      const layer = el('div', { class: 'find-hits', 'aria-hidden': 'true' });
      for (const [x0, y0, x1, y1] of entry.rects) {
        const box = el('div', { class: 'find-hit' });
        box.style.cssText = `left:${x0 * 100}%;top:${y0 * 100}%;width:${(x1 - x0) * 100}%;height:${(y1 - y0) * 100}%`;
        layer.append(box);
      }
      node.append(layer);
      if (at && at.e === entry) mark();
    }

    function clearBoxes() {
      $$('.find-hits', body).forEach((n) => n.remove());
    }

    function mark() {
      $$('.find-hit.is-current', body).forEach((n) => n.classList.remove('is-current'));
      const layer = at && pages[at.e.page - 1] && $('.find-hits', pages[at.e.page - 1]);
      const box = layer && layer.children[at.k];
      if (box) box.classList.add('is-current');
    }

    // The part of the viewer that isn't under a phone's keyboard.
    function visibleHeight() {
      const vv = window.visualViewport;
      const room = vv ? vv.offsetTop + vv.height - body.getBoundingClientRect().top : body.clientHeight;
      return Math.max(120, Math.min(body.clientHeight, room));
    }

    // Show the current match: mark it, say which one it is, and scroll to it only if it isn't already comfortably in view.
    function reveal() {
      refresh();
      if (!at) return;
      mark();
      const { e, k } = at;
      const node = pages[e.page - 1];
      if (!node) return;
      const top = tops()[e.page - 1];
      const height = node.offsetHeight;
      const room = visibleHeight();
      const rect = e.rects && e.rects[k];
      if (rect) {
        const from = top + rect[1] * height - body.scrollTop;
        const to = top + rect[3] * height - body.scrollTop;
        if (from < room * 0.1 || to > room * 0.75) body.scrollTop = Math.max(0, top + rect[1] * height - room * 0.33);
      } else {
        const from = top - body.scrollTop;
        if (from + height < room * 0.1 || from > room * 0.75) body.scrollTop = Math.max(0, top - 6);
        if (e.rects === null) resolve(e);
      }
    }

    function drop(entry) {
      const i = list.indexOf(entry);
      if (i < 0) return;
      list.splice(i, 1);
      byPage.delete(entry.page);
      if (at && at.e === entry) at = list.length ? { e: list[Math.min(i, list.length - 1)], k: 0 } : null;
    }

    // A scanned page: fetch where its matches are, now that the page is about to be seen.
    async function resolve(entry) {
      if (entry.asked) return;
      entry.asked = true;
      const mine = run;
      try {
        const res = await api(`api/documents/${doc.id}/pages/${entry.page}/find?q=${enc(q)}`, { signal: abort && abort.signal });
        if (!alive || mine !== run) return;
        entry.rects = res.rects || [];
        if (!res.unavailable) entry.count = entry.rects.length; // the stored text said roughly; now it's exact
      } catch {
        if (!alive || mine !== run) return;
        entry.rects = []; // the page still counts, it just can't be boxed
      }
      // The stored text promised a match on this page and the picture had none: if it was the one being shown,
      // the count has already moved on to another match, so go there, don't sit on a page with nothing on it.
      const shown = !!at && at.e === entry;
      if (!entry.count) drop(entry);
      else if (shown && at.k >= entry.count) at.k = entry.count - 1;
      paint(entry);
      if (shown) reveal(); else refresh();
    }

    function step(dir) {
      if (!list.length) return;
      if (!at) {
        at = { e: dir > 0 ? list[0] : list[list.length - 1], k: 0 };
        if (dir < 0) at.k = at.e.count - 1;
      } else {
        let { e, k } = at;
        k += dir;
        if (k >= e.count || k < 0) {
          e = list[(list.indexOf(e) + dir + list.length) % list.length];
          k = dir > 0 ? 0 : e.count - 1;
        }
        at = { e, k };
      }
      reveal();
    }

    async function search(text) {
      const next = squash(text);
      if (next === q) return;
      q = next;
      const mine = ++run;
      if (abort) abort.abort();
      abort = new AbortController();
      clearBoxes();
      list = [];
      byPage.clear();
      at = null;
      truncated = false;
      if (!q) { refresh(); return; }
      const slow = setTimeout(() => { if (mine === run) count.textContent = '…'; }, 250);
      let res;
      try {
        res = await api(`api/documents/${doc.id}/find?q=${enc(q)}`, { signal: abort.signal });
      } catch {
        if (alive && mine === run) { q = ''; count.textContent = 'Error'; }
        return;
      } finally {
        clearTimeout(slow);
      }
      if (!alive || mine !== run) return;
      truncated = !!res.truncated;
      list = res.pages.filter((p) => pages[p.page - 1]).map((p) => ({ page: p.page, count: p.count, rects: p.rects, asked: p.rects !== null }));
      for (const e of list) { byPage.set(e.page, e); paint(e); }
      // Start from where you are reading: the first match on this page or after it.
      const from = current();
      const first = list.find((e) => e.page >= from) || list[0];
      at = first ? { e: first, k: 0 } : null;
      reveal();
    }

    // Enter: a computer steps to the next match. On a phone it just puts the keyboard away so the page is visible.
    function enter(back) {
      clearTimeout(timer);
      if (touch()) { search(input.value); input.blur(); return; }
      if (squash(input.value) !== q) search(input.value);
      else step(back ? -1 : 1);
    }

    listen(input, 'input', () => { clearTimeout(timer); timer = setTimeout(() => search(input.value), 200); });
    listen(input, 'keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); enter(e.shiftKey); }
      else if (e.key === 'Escape' && input.value) { e.preventDefault(); e.stopPropagation(); input.value = ''; search(''); }
    });
    listen(form, 'submit', (e) => { e.preventDefault(); enter(false); }); // some phone keyboards submit instead of sending Enter
    listen($('#findClear'), 'click', () => { input.value = ''; search(''); input.focus(); });
    for (const [button, dir] of [[prevBtn, -1], [nextBtn, 1]]) {
      listen(button, 'pointerdown', (e) => { if (!touch()) e.preventDefault(); }); // a mouse click shouldn't take focus from the box
      listen(button, 'click', () => { clearTimeout(timer); if (squash(input.value) !== q) search(input.value); else step(dir); if (touch()) input.blur(); });
    }
    // Ctrl+F / Cmd+F lands in this box instead of the browser's, which can't see inside the pictures. F3 and Ctrl+G step.
    listen(document, 'keydown', (e) => {
      const key = e.key.toLowerCase();
      if ((e.ctrlKey || e.metaKey) && !e.altKey && key === 'f') { e.preventDefault(); input.focus(); input.select(); }
      else if (key === 'f3' || ((e.ctrlKey || e.metaKey) && !e.altKey && key === 'g')) { e.preventDefault(); step(e.shiftKey ? -1 : 1); }
    });

    return {
      near(n) {
        const e = byPage.get(n);
        if (e && e.rects === null) resolve(e);
      },
      destroy() {
        alive = false;
        clearTimeout(timer);
        if (abort) abort.abort();
        for (const [target, type, fn, options] of listeners) target.removeEventListener(type, fn, options);
        form.hidden = true;
        input.value = '';
        count.textContent = '';
        prevBtn.disabled = nextBtn.disabled = true;
      },
    };
  }

  async function openViewer({ id, page, q }) {
    const key = `${id}:${page}:${q}`;
    const viewer = $('#viewer');
    if (!viewer.hidden && state.viewerKey === key) return;
    teardownReader();
    state.viewerKey = key;
    state.viewerId = id;
    state.viewerDoc = null;
    state.stepping = false;
    viewer.hidden = false;
    document.body.classList.remove('nav-open');
    document.body.style.overflow = 'hidden';
    const stage = $('#viewerBody');
    stage.replaceChildren(); // moving from one document to another: don't leave the old pages up while the new ones load
    stage.classList.remove('out-left', 'out-right', 'in-from-left', 'in-from-right');
    if (state.stepIn && !calm()) {
      void stage.offsetWidth; // restart the slide-in
      stage.classList.add(state.stepIn);
      stage.addEventListener('animationend', () => stage.classList.remove('in-from-left', 'in-from-right'), { once: true });
    }
    state.stepIn = null;

    let doc = null;
    try { doc = await api(`api/documents/${id}`); } catch { /* handled below */ }
    if (state.viewerKey !== key) return;

    const body = $('#viewerBody');
    if (!doc) {
      $('#viewerName').textContent = 'Document not found';
      $('#viewerPath').textContent = '';
      body.replaceChildren(el('div', { class: 'viewer-msg' }, 'This document is no longer in the index. Close this and rescan to refresh the list.'));
    } else {
      const original = `api/documents/${doc.id}/file`;
      const pdf = doc.kind === 'pdf' ? original : `api/documents/${doc.id}/pdf`; // what a PDF viewer can open
      if (doc.status !== 'error' && viewed.add(doc.id)) state.viewedChanged = true;
      $('#viewerName').textContent = nameOf(doc);
      state.viewerDoc = doc;
      renderViewerSub();
      ensureNeighbours(doc, key);
      // New tab: a picture opens as the picture, everything else as a PDF the browser can show. Download: the original.
      $('#viewerOpen').href = doc.kind === 'image' ? original : `${pdf}#page=${page}`;
      $('#viewerDownload').href = `${original}?download=true`;
      if (doc.status === 'error') {
        body.replaceChildren(el('div', { class: 'viewer-msg' }, doc.error || 'This file can’t be opened.'));
      } else if (useReader()) {
        body.replaceChildren(el('div', { class: 'viewer-msg' }, 'Opening…'));
        try {
          await mountReader(body, doc, page, q, key);
        } catch (err) {
          if (state.viewerKey === key) body.replaceChildren(el('div', { class: 'viewer-msg' }, err.detail || 'This file can’t be opened.'));
        }
      } else {
        const hash = `#page=${page}${q ? `&search=${enc(q)}` : ''}`;
        body.replaceChildren(el('iframe', { src: pdf + hash, title: nameOf(doc) }));
      }
    }
    // Keyboard users land on Close. On a touch screen it would only show a focus ring nobody asked for.
    if (state.viewerKey === key && !(window.matchMedia && matchMedia('(pointer: coarse)').matches)) $('#viewerClose').focus({ preventScroll: true });
  }

  function closeViewerUI() {
    const viewer = $('#viewer');
    if (viewer.hidden) return;
    teardownReader();
    viewer.hidden = true;
    state.viewerKey = null;
    state.viewerId = null;
    state.viewerDoc = null;
    $('#viewerBody').classList.remove('out-left', 'out-right', 'in-from-left', 'in-from-right');
    $('#viewerBody').replaceChildren();
    document.body.style.overflow = '';
  }

  function closeViewer() {
    if (state.navCount > 0) history.back();
    else location.hash = state.view && state.view.name === 'search' ? hashes.search(state.view.q, state.view.folder) : hashes.browse(state.lastFolder);
  }
  $('#viewerClose').addEventListener('click', closeViewer);

  // ---------------------------------------------------------------- wiring

  $('#menuBtn').addEventListener('click', () => document.body.classList.toggle('nav-open'));
  $('#settingsLink').addEventListener('click', () => document.body.classList.remove('nav-open'));
  $('#scrim').addEventListener('click', () => document.body.classList.remove('nav-open'));

  document.addEventListener('keydown', (e) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
    if (e.key === 'Escape') {
      if (!$('#viewer').hidden) closeViewer();
      else if (document.activeElement === searchBox) searchBox.blur();
      else document.body.classList.remove('nav-open');
    } else if (e.key === '/' && !typing && !e.metaKey && !e.ctrlKey && !e.altKey && $('#viewer').hidden) {
      e.preventDefault();
      searchBox.focus();
      searchBox.select();
    } else if ((e.key === '[' || e.key === ']') && !typing && !e.metaKey && !e.ctrlKey && !e.altKey && !$('#viewer').hidden) {
      e.preventDefault();
      stepDocument(e.key === ']' ? 1 : -1);
    }
  });

  window.addEventListener('hashchange', () => {
    if (state.replacing) state.replacing = false; // a step to another document replaced the address: no new place in the history
    else state.navCount++;
    route();
  });

  // ---------------------------------------------------------------- signing in

  const field = (label, input) => el('label', { class: 'field' }, el('span', null, label), input);

  const brandLockup = () => el('div', { class: 'signin-brand', 'aria-label': 'Lexicon', role: 'img' },
    el('span', { class: 'brand-mark' }), el('span', { class: 'brand-word' }));

  function showSignIn() {
    if (state.signIn) return;
    state.signIn = true;
    clearTimeout(state.pollTimer);
    document.body.classList.remove('booting');
    document.body.classList.add('signing-in');
    const screen = el('div', { class: 'signin', id: 'signin' });
    document.body.append(screen);
    askPassword(screen);
  }

  // Reloading is the simplest way to start clean as the person who just signed in. The address stays, so a
  // session that ran out while reading brings them back to the same document.
  const finishSignIn = () => location.reload();

  function askPassword(screen, note = '') {
    const username = el('input', { class: 'input', name: 'username', autocomplete: 'username', autocapitalize: 'none', autocorrect: 'off', spellcheck: 'false', required: true });
    const password = el('input', { class: 'input', name: 'password', type: 'password', autocomplete: 'current-password', required: true });
    const message = el('p', { class: 'form-note', role: 'alert' }, note);
    const submit = el('button', { class: 'btn btn-primary', type: 'submit' }, 'Sign in');
    const form = el('form', { class: 'signin-form' },
      field('Username', username),
      field('Password', password),
      message,
      submit);
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (submit.disabled) return;
      submit.disabled = true;
      message.textContent = '';
      try {
        const reply = await post('api/auth/login', { username: username.value, password: password.value }, { quiet: true });
        if (reply.needs_code) askCode(screen, reply.challenge); else finishSignIn();
      } catch (err) {
        message.textContent = why(err);
        submit.disabled = false;
        password.focus();
        password.select();
      }
    });
    screen.replaceChildren(el('div', { class: 'signin-card' }, brandLockup(), form));
    username.focus();
  }

  function askCode(screen, challenge) {
    let recovery = false;
    const input = el('input', { class: 'input code', name: 'code', inputmode: 'numeric', autocomplete: 'one-time-code', autocapitalize: 'none', autocorrect: 'off', spellcheck: 'false', maxlength: '8', required: true });
    const label = el('span', null);
    const message = el('p', { class: 'form-note', role: 'alert' });
    const submit = el('button', { class: 'btn btn-primary', type: 'submit' }, 'Submit');
    const swap = el('button', { class: 'link', type: 'button' });
    const back = el('button', { class: 'link', type: 'button' }, 'Back to sign in');
    const form = el('form', { class: 'signin-form' },
      el('label', { class: 'field' }, label, input),
      message,
      submit,
      el('div', { class: 'signin-links' }, swap, back));

    const mode = () => {
      label.textContent = recovery ? 'Recovery code' : 'Code from your authenticator app';
      swap.textContent = recovery ? 'Use the authenticator app instead' : 'Use a recovery code instead';
      input.inputMode = recovery ? 'text' : 'numeric';
      input.maxLength = recovery ? 16 : 8;
      input.autocomplete = recovery ? 'off' : 'one-time-code';
      input.placeholder = recovery ? 'xxxxx-xxxxx' : '';
      input.value = '';
      input.focus();
    };
    const send = async () => {
      if (submit.disabled) return;
      submit.disabled = true;
      message.textContent = '';
      try {
        await post('api/auth/code', { challenge, code: input.value }, { quiet: true });
        finishSignIn();
      } catch (err) {
        if (err.status === 401 && /timed out/i.test(err.detail || '')) { askPassword(screen, err.detail); return; }
        message.textContent = why(err);
        submit.disabled = false;
        input.select();
      }
    };
    form.addEventListener('submit', (e) => { e.preventDefault(); send(); });
    input.addEventListener('input', () => { if (!recovery && /^\d{6}$/.test(input.value.replace(/\s/g, ''))) send(); });
    swap.addEventListener('click', () => { recovery = !recovery; mode(); });
    back.addEventListener('click', () => askPassword(screen));
    screen.replaceChildren(el('div', { class: 'signin-card' }, brandLockup(), form));
    mode();
  }

  async function signOut() {
    try { await post('api/auth/logout', undefined, { quiet: true }); } catch { /* the cookie is cleared by the next sign-in anyway */ }
    try { sessionStorage.removeItem(NAV_KEY); } catch { /* private mode */ }
    history.replaceState(null, '', location.pathname);
    location.reload();
  }

  // ---------------------------------------------------------------- accounts, in Settings

  function ago(seconds) {
    const diff = Math.max(0, Date.now() / 1000 - seconds);
    if (diff < 90) return 'just now';
    if (diff < 5400) return `${Math.round(diff / 60)} minutes ago`;
    if (diff < 129600) return `${Math.round(diff / 3600)} hours ago`;
    if (diff < 5184000) return `${Math.round(diff / 86400)} days ago`;
    return `on ${new Date(seconds * 1000).toLocaleDateString()}`;
  }

  const redoSettings = () => render(state.view, { keepScroll: true });

  // A small form that opens under a row of Settings (and closes again on a second press). Fields are
  // { name, label, type, autocomplete, inputmode, max }; run() gets the values and does the work.
  function openForm(host, { intro, fields, submitText, run }) {
    const existing = host.nextElementSibling;
    if (existing && existing.classList.contains('row-form')) { existing.remove(); return; }
    $$('.row-form').forEach((f) => f.remove());
    const inputs = fields.map((f) => el('input', {
      class: f.type === 'checkbox' ? null : 'input', type: f.type || 'text', name: f.name, autocomplete: f.autocomplete || 'off',
      inputmode: f.inputmode, autocapitalize: 'none', autocorrect: 'off', spellcheck: 'false', maxlength: f.max,
      required: f.type === 'checkbox' ? null : true,
    }));
    const message = el('p', { class: 'form-note', role: 'alert' });
    const go = el('button', { class: 'btn btn-primary', type: 'submit' }, submitText);
    const cancel = el('button', { class: 'btn', type: 'button' }, 'Cancel');
    const form = el('form', { class: 'row-form' },
      intro ? el('p', { class: 'row-help' }, intro) : null,
      fields.map((f, i) => (f.type === 'checkbox'
        ? el('label', { class: 'check' }, inputs[i], el('span', null, f.label))
        : field(f.label, inputs[i]))),
      message,
      el('div', { class: 'row-form-actions' }, go, cancel));
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      go.disabled = true;
      message.textContent = '';
      try {
        const values = Object.fromEntries(fields.map((f, i) => [f.name, f.type === 'checkbox' ? inputs[i].checked : inputs[i].value]));
        await run(values, form);
      } catch (err) {
        message.textContent = why(err);
        go.disabled = false;
      }
    });
    cancel.addEventListener('click', () => form.remove());
    host.after(form);
    inputs[0].focus();
  }

  // A button that asks a second time before doing something that can't be undone.
  function sureButton(text, sure, action) {
    const button = el('button', { class: 'btn btn-small', type: 'button' }, text);
    let timer = null;
    const reset = () => { clearTimeout(timer); delete button.dataset.armed; button.textContent = text; };
    button.addEventListener('click', async () => {
      if (!button.dataset.armed) { button.dataset.armed = '1'; button.textContent = sure; timer = setTimeout(reset, 4000); return; }
      reset();
      button.disabled = true;
      try { await action(); } catch (err) { toast(why(err)); button.disabled = false; }
    });
    return button;
  }

  function showCodes(host, codes) {
    $$('.row-form').forEach((f) => f.remove());
    const list = el('ul', { class: 'codes' }, codes.map((c) => el('li', null, c)));
    const copy = el('button', { class: 'btn', type: 'button' }, 'Copy');
    copy.addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(codes.join('\n')); toast('Copied'); } catch { toast('Select the codes and copy them'); }
    });
    const done = el('button', { class: 'btn btn-primary', type: 'button' }, 'I’ve saved them');
    done.addEventListener('click', redoSettings);
    host.after(el('div', { class: 'row-form' },
      el('p', { class: 'row-help' }, 'Keep these recovery codes somewhere safe, such as a password manager. If you lose your phone, each one signs you in once. They won’t be shown again.'),
      list,
      el('div', { class: 'row-form-actions' }, copy, done)));
  }

  function setUpTwoStep(host) {
    openForm(host, {
      intro: 'Enter your password to begin.',
      fields: [{ name: 'password', label: 'Password', type: 'password', autocomplete: 'current-password' }],
      submitText: 'Continue',
      run: async ({ password }, form) => {
        const start = await post('api/auth/two-step/start', { password });
        const code = el('input', { class: 'input code', name: 'code', inputmode: 'numeric', autocomplete: 'one-time-code', maxlength: '8', required: true });
        const message = el('p', { class: 'form-note', role: 'alert' });
        const go = el('button', { class: 'btn btn-primary', type: 'submit' }, 'Turn on');
        const cancel = el('button', { class: 'btn', type: 'button' }, 'Cancel');
        const next = el('form', { class: 'row-form' },
          el('p', { class: 'row-help' }, 'Scan this with an authenticator app, such as Aegis, 1Password, Google Authenticator or Authy.'),
          el('div', { class: 'qr', html: start.qr, role: 'img', 'aria-label': 'QR code to scan with your authenticator app' }),
          el('p', { class: 'row-help' }, 'Can’t scan it? Type this key into the app instead:'),
          el('code', { class: 'secret' }, start.secret.replace(/(.{4})/g, '$1 ').trim()),
          field('Then enter the 6-digit code the app shows', code),
          message,
          el('div', { class: 'row-form-actions' }, go, cancel));
        next.addEventListener('submit', async (e) => {
          e.preventDefault();
          go.disabled = true;
          message.textContent = '';
          try {
            const done = await post('api/auth/two-step/enable', { code: code.value });
            next.remove();
            showCodes(host, done.recovery_codes);
          } catch (err) {
            message.textContent = why(err);
            go.disabled = false;
          }
        });
        cancel.addEventListener('click', () => next.remove());
        form.replaceWith(next);
        code.focus();
      },
    });
  }

  function accountPanel(me) {
    const rows = [];
    const signedAs = row(`Signed in as ${me.username}`, me.admin ? 'An admin: you can add people and manage their access below.' : 'Your Recently viewed follows you to every device you sign in on.',
      el('button', { class: 'btn', type: 'button', onclick: signOut }, 'Sign out'));
    rows.push(signedAs);

    const passwordRow = row('Password', 'Changing it signs you out on every other device.',
      el('button', { class: 'btn', type: 'button' }, 'Change'));
    $('button', passwordRow).addEventListener('click', () => openForm(passwordRow, {
      fields: [
        { name: 'current', label: 'Current password', type: 'password', autocomplete: 'current-password' },
        { name: 'new', label: 'New password', type: 'password', autocomplete: 'new-password', max: 256 },
        { name: 'again', label: 'New password again', type: 'password', autocomplete: 'new-password', max: 256 },
      ],
      submitText: 'Change password',
      run: async (v) => {
        if (v.new !== v.again) throw Object.assign(new Error('mismatch'), { detail: 'The two new passwords don’t match.' });
        await post('api/auth/password', { current: v.current, new: v.new });
        toast('Password changed');
        redoSettings();
      },
    }));
    rows.push(passwordRow);

    if (me.two_step) {
      const offRow = row('Two-step sign-in is on', 'Signing in also asks for a code from your authenticator app.',
        el('button', { class: 'btn', type: 'button' }, 'Turn off'));
      $('button', offRow).addEventListener('click', () => openForm(offRow, {
        fields: [
          { name: 'password', label: 'Password', type: 'password', autocomplete: 'current-password' },
          { name: 'code', label: 'Code from your app, or a recovery code', autocomplete: 'one-time-code', max: 16 },
        ],
        submitText: 'Turn off',
        run: async (v) => { await post('api/auth/two-step/disable', v); toast('Two-step sign-in is off'); redoSettings(); },
      }));
      rows.push(offRow);

      const codesRow = row('Recovery codes', `${plural(me.recovery_left, 'code')} left. Each signs you in once if you can’t use your app.`,
        el('button', { class: 'btn', type: 'button' }, 'Get new codes'));
      $('button', codesRow).addEventListener('click', () => openForm(codesRow, {
        intro: 'New codes replace the ones you have now.',
        fields: [
          { name: 'password', label: 'Password', type: 'password', autocomplete: 'current-password' },
          { name: 'code', label: 'Code from your app, or a recovery code', autocomplete: 'one-time-code', max: 16 },
        ],
        submitText: 'Get new codes',
        run: async (v) => { const r = await post('api/auth/two-step/codes', v); showCodes(codesRow, r.recovery_codes); },
      }));
      rows.push(codesRow);
    } else {
      const onRow = row('Two-step sign-in', 'Also ask for a code from an authenticator app when you sign in. Worth turning on if Lexicon is reachable from the internet.',
        el('button', { class: 'btn', type: 'button' }, 'Set up'));
      $('button', onRow).addEventListener('click', () => setUpTwoStep(onRow));
      rows.push(onRow);
    }

    if (me.devices > 1) {
      rows.push(row(`Signed in on ${me.devices} devices`, 'Sign out everywhere except here, for a lost phone or a shared computer.',
        el('button', { class: 'btn', type: 'button', onclick: async () => {
          try { const r = await post('api/auth/logout-others'); toast(`Signed out ${plural(r.signed_out, 'device')}`); redoSettings(); } catch (err) { toast(why(err)); }
        } }, 'Sign out others')));
    }
    rows.push(row('Clear recently viewed', 'Forget the documents you opened, on every device you sign in on. Nothing is deleted.', clearViewed()));
    return panel('Account', ...rows);
  }

  async function usersPanel(me) {
    const { users } = await api('api/users');
    const rows = users.map((u) => {
      const isMe = u.id === me.id;
      const tags = [u.admin && 'Admin', u.two_step && 'Two-step', u.disabled && 'Disabled'].filter(Boolean);
      const holder = row(null, null, null);
      const title = el('div', { class: 'row-title' }, u.username, isMe ? el('span', { class: 'pill' }, 'You') : null, tags.map((t) => el('span', { class: 'pill' }, t)));
      const seen = u.last_seen ? `Last active ${ago(u.last_seen)}` : 'Never signed in';
      holder.firstChild.replaceChildren(title, el('div', { class: 'row-help' }, seen));
      if (!isMe) {
        const act = (call) => async () => { await call(); redoSettings(); };
        const reset = el('button', { class: 'btn btn-small', type: 'button' }, 'New password');
        reset.addEventListener('click', () => openForm(holder, {
          intro: `Set a new password for ${u.username}. It signs them out everywhere.`,
          fields: [{ name: 'password', label: 'New password', type: 'password', autocomplete: 'new-password', max: 256 }],
          submitText: 'Set password',
          run: async (v) => { await post(`api/users/${u.id}/password`, v); toast('Password set'); redoSettings(); },
        }));
        const buttons = [
          reset,
          u.two_step ? sureButton('Turn off two-step', 'Sure?', act(() => post(`api/users/${u.id}/reset-two-step`))) : null,
          el('button', { class: 'btn btn-small', type: 'button', onclick: async () => {
            try { await api(`api/users/${u.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ admin: !u.admin }) }); redoSettings(); } catch (err) { toast(why(err)); }
          } }, u.admin ? 'Remove admin' : 'Make admin'),
          el('button', { class: 'btn btn-small', type: 'button', onclick: async () => {
            try { await api(`api/users/${u.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ disabled: !u.disabled }) }); redoSettings(); } catch (err) { toast(why(err)); }
          } }, u.disabled ? 'Allow' : 'Block'),
          sureButton('Remove', 'Remove them?', act(() => api(`api/users/${u.id}`, { method: 'DELETE' }))),
        ].filter(Boolean);
        holder.append(el('div', { class: 'row-actions' }, buttons));
      }
      return holder;
    });
    const addRow = row('Add a person', 'They sign in with the username and password you choose here, and can change the password themselves.',
      el('button', { class: 'btn', type: 'button' }, 'Add'));
    $('button', addRow).addEventListener('click', () => openForm(addRow, {
      fields: [
        { name: 'username', label: 'Username', autocomplete: 'off', max: 64 },
        { name: 'password', label: 'Password', type: 'password', autocomplete: 'new-password', max: 256 },
        { name: 'admin', label: 'Can manage the other people', type: 'checkbox' },
      ],
      submitText: 'Add person',
      run: async (v) => { await post('api/users', v); toast(`Added ${v.username}`); redoSettings(); },
    }));
    return panel('People', ...rows, addRow);
  }

  function openPanel() {
    return panel('Sign-in',
      row('Nobody has to sign in',
        'Anyone who can open this address can read your library. To ask for a sign-in, add LEXICON_USER and LEXICON_PASSWORD to your compose file and restart. That makes the first account. After that you can add more people here, each with their own Recently viewed that follows them between devices.',
        null),
      el('p', { class: 'row-help foot' }, 'Do this before you put Lexicon on the internet. ',
        el('a', { href: 'https://github.com/thornygravy/lexicon#signing-in-and-going-online', target: '_blank', rel: 'noopener' }, 'How to set it up safely')));
  }

  // ---------------------------------------------------------------- start

  async function boot() {
    let who = null;
    try { who = await (await fetch('api/auth/state')).json(); } catch { /* the server is down: the page says so */ }
    state.auth = who;
    if (who && who.auth && !who.user) { showSignIn(); return; }
    viewed.synced = !!(who && who.auth);
    document.body.classList.remove('booting');
    loadTree().catch(() => {});
    pollStatus();
    route();
  }

  boot();
})();
