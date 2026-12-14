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

  // Recently viewed: the ids of the documents opened in this browser, newest first. Switched off in Settings.
  const viewed = {
    max: 24,
    on: () => store.get('lexicon.history', 'yes') !== 'no',
    ids() {
      try {
        const list = JSON.parse(store.get('lexicon.recent', '[]'));
        return Array.isArray(list) ? list.filter((n) => Number.isInteger(n)) : [];
      } catch { return []; }
    },
    save(list) { store.set('lexicon.recent', JSON.stringify(list.slice(0, this.max))); },
    add(id) {
      const list = this.ids();
      if (!this.on() || list[0] === id) return false;
      this.save([id, ...list.filter((n) => n !== id)]);
      return true;
    },
    clear() { store.remove('lexicon.recent'); },
  };

  let toastTimer = null;
  function toast(text) {
    const box = $('#toast');
    box.textContent = text;
    box.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => box.classList.remove('show'), 1800);
  }

  async function api(url, options) {
    const res = await fetch(url, options);
    if (!res.ok) {
      const err = new Error(`HTTP ${res.status}`);
      err.status = res.status;
      try { err.detail = (await res.json()).detail; } catch { /* no explanation sent */ }
      throw err;
    }
    return res.json();
  }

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
    reader: null,        // the page reader's working parts while a document is open in it
    pollTimer: null,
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
    if (r.name === 'search') searchBox.value = r.q;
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

  function docCard(doc) {
    let note = null;
    if (doc.status === 'error') note = el('div', { class: 'note is-warn', title: doc.error || '' }, doc.error || 'This file can’t be read.');
    else if (doc.status === 'ocr') note = el('div', { class: 'note' }, `Reading scans, ${doc.ocr_done} of ${doc.ocr_total} pages`);
    else if (doc.status === 'queued' || doc.status === 'indexing') note = el('div', { class: 'note' }, 'Waiting to be indexed');
    return el('a', { class: 'card', href: hashes.doc(doc.id), title: doc.path },
      el('div', { class: 'cover' }, thumb(doc)),
      el('div', { class: 'card-title' }, doc.title),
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
    const ids = viewed.ids();
    if (!viewed.on() || !ids.length) return null;
    let docs;
    try { docs = (await api(`/api/documents?ids=${ids.join(',')}`)).documents; } catch { return null; }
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
    const data = await api(`/api/browse?path=${enc(path)}&sort=${state.sort}&order=${state.order}`);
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
      const recent = await api('/api/recent?limit=12');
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
      el('p', null, 'Put PDFs, Word files, images or text files in the folder you mounted at ', el('code', null, '/pdfs'), '. Subfolders become folders here.'),
      el('p', null, `${every} look for them now.`),
      el('button', { class: 'btn', type: 'button', onclick: rescan }, 'Look for files'));
  }

  // ---------------------------------------------------------------- settings

  const panel = (title, ...children) => el('section', { class: 'panel' }, el('h2', null, title), ...children);
  const row = (title, help, control) => el('div', { class: 'row' },
    el('div', { class: 'row-text' }, el('div', { class: 'row-title' }, title), help ? el('div', { class: 'row-help' }, help) : null),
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
    const st = await api('/api/status');
    state.status = st;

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
        row('Recently viewed', 'Remember the documents you open and show them at the top of the index.',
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

      panel('This device',
        row('Clear recently viewed', 'Forget which documents you opened on this device. Nothing is deleted.', clearViewed()),
        row('Reset settings', 'Go back to the defaults on this device. Your files and index aren’t touched.',
          el('button', {
            class: 'btn',
            type: 'button',
            onclick: () => {
              ['theme', 'density', 'details', 'filetype', 'expandResults', 'viewer', 'history', 'sort', 'order'].forEach((k) => store.remove(`lexicon.${k}`));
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
    const first = await api(`/api/search?q=${enc(q)}&folder=${enc(folder)}&limit=30&offset=0`);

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
        const next = await api(`/api/search?q=${enc(q)}&folder=${enc(folder)}&limit=30&offset=${offset}`);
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

    const main = el('div', { class: 'result-main' }, el('a', { class: 'result-title', href }, doc.title), meta);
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
          const data = await api(`/api/documents/${doc.id}/matches?q=${enc(q)}`);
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
    state.tree = await api('/api/folders');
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
      const s = await api('/api/status');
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
    state.pollTimer = setTimeout(pollStatus, busy ? 2500 : 15000);
  }

  async function rescan() {
    try { await api('/api/scan', { method: 'POST' }); } catch { /* status line shows the problem */ }
    setTimeout(pollStatus, 400);
  }
  $('#rescan').addEventListener('click', rescan);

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
    r.pill.remove();
    r.body.classList.remove('is-reader');
  }

  async function mountReader(body, doc, startPage, q, key) {
    const layout = await api(`/api/documents/${doc.id}/layout`);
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
    const pictureUrl = (n) => `/api/documents/${doc.id}/pages/${n}.jpg?w=${pictureWidth()}&v=${doc.version}${q ? `&q=${enc(q)}` : ''}`;

    function measure() {
      width = reader.clientWidth;
      pages.forEach((node, i) => { node.style.height = `${Math.round(width * sizes[i][1] / sizes[i][0])}px`; });
      const origin = body.getBoundingClientRect().top - body.scrollTop;
      tops = pages.map((node) => node.getBoundingClientRect().top - origin);
    }

    function load(node) {
      if (node.querySelector('img')) return;
      const n = Number(node.dataset.n);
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
  }

  async function openViewer({ id, page, q }) {
    const key = `${id}:${page}:${q}`;
    const viewer = $('#viewer');
    if (!viewer.hidden && state.viewerKey === key) return;
    teardownReader();
    state.viewerKey = key;
    viewer.hidden = false;
    document.body.classList.remove('nav-open');
    document.body.style.overflow = 'hidden';
    $('#viewerBody').replaceChildren(); // moving from one document to another: don't leave the old pages up while the new ones load

    let doc = null;
    try { doc = await api(`/api/documents/${id}`); } catch { /* handled below */ }
    if (state.viewerKey !== key) return;

    const body = $('#viewerBody');
    if (!doc) {
      $('#viewerName').textContent = 'Document not found';
      $('#viewerPath').textContent = '';
      body.replaceChildren(el('div', { class: 'viewer-msg' }, 'This document is no longer in the index. Close this and rescan to refresh the list.'));
    } else {
      const original = `/api/documents/${doc.id}/file`;
      const pdf = doc.kind === 'pdf' ? original : `/api/documents/${doc.id}/pdf`; // what a PDF viewer can open
      if (doc.status !== 'error' && viewed.add(doc.id)) state.viewedChanged = true;
      $('#viewerName').textContent = doc.title;
      $('#viewerPath').textContent = `${doc.folder || 'Index'}, ${plural(doc.pages, 'page')}`;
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
        body.replaceChildren(el('iframe', { src: pdf + hash, title: doc.title }));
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
    }
  });

  window.addEventListener('hashchange', () => { state.navCount++; route(); });

  loadTree().catch(() => {});
  pollStatus();
  route();
})();
