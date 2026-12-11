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
  };

  async function api(url, options) {
    const res = await fetch(url, options);
    if (!res.ok) {
      const err = new Error(`HTTP ${res.status}`);
      err.status = res.status;
      try { const body = await res.json(); if (typeof body.detail === 'string') err.detail = body.detail; } catch { /* no readable body */ }
      throw err;
    }
    return res.json();
  }

  const send = (method, url, body) => api(url, {
    method,
    headers: body === undefined ? undefined : { 'content-type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

  let toastTimer = null;
  function toast(text, { warn = false } = {}) {
    const box = $('#toast');
    box.textContent = text;
    box.classList.toggle('is-warn', warn);
    box.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => box.classList.remove('show'), warn ? 5000 : 1800);
  }

  function applyTheme(theme) {
    if (theme === 'dark' || theme === 'light') document.documentElement.dataset.theme = theme;
    else delete document.documentElement.dataset.theme; // follow the device
  }

  const ICONS = {
    folder: '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 7.2c0-.9.7-1.7 1.7-1.7h4l2 2.2h7.6c.9 0 1.7.8 1.7 1.7v7.9c0 .9-.8 1.7-1.7 1.7H5.2c-1 0-1.7-.8-1.7-1.7V7.2Z"/></svg>',
    page: '<svg viewBox="0 0 24 24" width="34" height="34" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" aria-hidden="true"><path d="M6 2.75h8.2L19 7.55V20a1.25 1.25 0 0 1-1.25 1.25H6A1.25 1.25 0 0 1 4.75 20V4A1.25 1.25 0 0 1 6 2.75Z"/><path d="M14 2.9v4.7h4.8"/></svg>',
    chevron: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>',
    chevronDown: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>',
  };

  // ---------------------------------------------------------------- state and routes

  const state = {
    view: null,          // the page on screen (a document opens on top of it)
    mode: 'folders',     // which list the sidebar shows: folders | categories
    renderedKey: null,
    dirty: false,        // set when categories change, so the page underneath is rebuilt when it comes back into view
    token: 0,            // lets a slow response be dropped when the person has already moved on
    sort: store.get('lexicon.sort', 'name'),
    order: store.get('lexicon.order', 'asc'),
    settings: { default_view: 'folders', expand_results: false }, // kept on the server; see loadSettings()
    system: null,        // read-only facts about the install, shown under Settings > About
    expandResults: false, // whether search results open their preview by themselves
    tree: null,
    cats: null,
    expanded: new Set(),
    status: null,
    revision: null,
    lastFolder: '',
    lastCategory: '',
    navCount: 0,
    viewerKey: null,
    viewerDocId: null,
    pollTimer: null,
  };

  const ORDER_LABELS = {
    name: ['A to Z', 'Z to A'],
    added: ['Oldest first', 'Newest first'],
    modified: ['Oldest first', 'Newest first'],
    size: ['Smallest first', 'Largest first'],
    pages: ['Fewest first', 'Most first'],
  };

  const hashes = {
    browse: (path = '') => (path ? `#/browse/${enc(path)}` : '#/browse'),
    categories: (key = '') => (key ? `#/categories/${enc(key)}` : '#/categories'),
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
    if (seg[0] === 'categories') return { name: 'categories', key: seg[1] || '' };
    if (seg[0] === 'settings') return { name: 'settings' };
    if (seg[0] === 'browse') return { name: 'browse', path: seg[1] || '' };
    return { name: 'home' }; // a bare address opens whichever view the settings say to start in
  }

  const viewKey = (v) => JSON.stringify(v) + state.sort + state.order;
  const rootView = () => (state.settings.default_view === 'categories' ? { name: 'categories', key: '' } : { name: 'browse', path: '' });

  // Where "back to where I was" goes, for the page currently underneath a document or search.
  function hashFor(view) {
    if (view.name === 'categories') return hashes.categories(view.key);
    if (view.name === 'settings') return hashes.settings();
    if (view.name === 'search') return hashes.search(view.q, view.folder);
    return hashes.browse(view.path);
  }

  // The last folder or category page, for when there's no page underneath to return to.
  const homeHash = () => (state.mode === 'categories' ? hashes.categories(state.lastCategory) : hashes.browse(state.lastFolder));

  function setMode(view) {
    const mode = view.name === 'categories' ? 'categories' : view.name === 'browse' ? 'folders' : state.mode;
    if (mode !== state.mode) { state.mode = mode; renderNav(); }
  }

  async function route() {
    let r = parseHash();
    if (r.name === 'home') {
      history.replaceState(null, '', hashFor(rootView())); // replaceState doesn't fire hashchange, so no extra history entry
      r = parseHash();
    }
    if (r.name === 'doc') {
      if (!state.view) {
        state.view = rootView();
        setMode(state.view);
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
    setMode(r);
    const same = state.renderedKey === viewKey(r);
    if (same && !state.dirty) { markNav(); return; } // came back from a document: keep scroll position
    state.dirty = false;
    await render(r, { keepScroll: same }); // categories changed behind the document: rebuild, but stay where you were
  }

  async function render(view, { keepScroll = false } = {}) {
    const token = ++state.token;
    const main = $('#main');
    const scroll = main.scrollTop;
    let node;
    try {
      if (view.name === 'search') node = await buildSearch(view);
      else if (view.name === 'categories') node = await buildCategories(view);
      else if (view.name === 'settings') node = await buildSettings();
      else node = await buildBrowse(view);
    } catch (err) {
      node = errorView(err, view);
    }
    if (token !== state.token) return;
    main.replaceChildren(node);
    main.scrollTop = keepScroll ? scroll : 0;
    state.renderedKey = viewKey(view);
    markNav();
  }

  function errorView(err, view = {}) {
    if (err.status === 404) {
      const category = view.name === 'categories';
      return el('div', { class: 'empty' },
        el('h1', null, category ? 'That category is gone' : 'That folder is gone'),
        el('p', null, category
          ? 'It may have been deleted. Pick another one from the list, or go back to all categories.'
          : 'It may have been moved or deleted. Pick another folder from the list, or go back to the whole library.'),
        el('a', { class: 'btn', href: category ? hashes.categories() : hashes.browse() }, category ? 'Open all categories' : 'Open the library'));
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

  function docCard(doc) {
    let note = null;
    if (doc.status === 'error') note = el('div', { class: 'note is-warn', title: doc.error || '' }, doc.error || 'This file can’t be read.');
    else if (doc.status === 'ocr') note = el('div', { class: 'note' }, `Reading scans, ${doc.ocr_done} of ${doc.ocr_total} pages`);
    else if (doc.status === 'queued' || doc.status === 'indexing') note = el('div', { class: 'note' }, 'Waiting to be indexed');
    return el('a', { class: 'card', href: hashes.doc(doc.id), title: doc.path },
      el('div', { class: 'cover' }, thumb(doc)),
      el('div', { class: 'card-title' }, doc.title),
      doc.status === 'error' ? null : el('div', { class: 'card-meta' }, el('span', null, plural(doc.pages, 'page')), el('span', null, fmtSize(doc.size))),
      note);
  }

  function folderTile(folder) {
    return el('a', { class: 'folder', href: hashes.browse(folder.path) },
      el('span', { html: ICONS.folder }),
      el('span', { class: 'folder-name' }, folder.name),
      el('span', { class: 'count' }, folder.count));
  }

  function breadcrumbs(crumbs) {
    const nodes = [el('a', { href: hashes.browse() }, 'Library')];
    for (const crumb of crumbs) {
      nodes.push(el('span', { class: 'sep', 'aria-hidden': 'true' }, '/'));
      nodes.push(el('a', { href: hashes.browse(crumb.path) }, crumb.name));
    }
    return el('nav', { class: 'crumbs', 'aria-label': 'Breadcrumb' }, nodes);
  }

  function sortTools(count) {
    const tools = el('div', { class: 'tools' });
    if (count < 2) return tools;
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
    return tools;
  }

  async function buildBrowse({ path }) {
    state.lastFolder = path;
    const data = await api(`/api/browse?path=${enc(path)}&sort=${state.sort}&order=${state.order}`);
    const atRoot = path === '';
    const page = el('div', { class: 'page' });

    const title = atRoot ? 'Library' : data.breadcrumbs[data.breadcrumbs.length - 1].name;
    const tools = sortTools(data.documents.length);

    page.append(el('div', { class: 'head' },
      el('div', null,
        atRoot ? null : breadcrumbs(data.breadcrumbs.slice(0, -1)),
        el('h1', null, title),
        el('div', { class: 'sub' }, plural(data.total, 'PDF'))),
      tools));

    if (data.total === 0) {
      page.append(emptyLibrary(atRoot));
      return page;
    }

    if (data.folders.length) page.append(el('div', { class: 'folders' }, data.folders.map(folderTile)));

    let showedRecent = false;
    if (atRoot && data.total >= 6) {
      const recent = await api('/api/recent?limit=12');
      if (recent.documents.length) {
        showedRecent = true;
        page.append(el('h2', null, 'Recently added'), el('div', { class: 'grid' }, recent.documents.map(docCard)));
      }
    }

    if (data.documents.length) {
      if (data.folders.length || showedRecent) page.append(el('h2', null, atRoot ? 'PDFs in the library folder' : 'PDFs in this folder'));
      page.append(el('div', { class: 'grid' }, data.documents.map(docCard)));
    }
    return page;
  }

  function emptyLibrary(atRoot) {
    if (!atRoot) {
      return el('div', { class: 'empty' }, el('h1', null, 'No PDFs here'), el('p', null, 'This folder is empty. Pick another one from the list.'));
    }
    const interval = state.status && state.status.scan_interval;
    const every = interval ? `Lexicon checks for new files every ${interval >= 120 ? `${Math.round(interval / 60)} minutes` : `${interval} seconds`}, or you can` : 'You can';
    return el('div', { class: 'empty' },
      el('h1', null, 'Your library is empty'),
      el('p', null, 'Put PDFs in the folder you mounted at ', el('code', null, '/pdfs'), '. Subfolders become folders here.'),
      el('p', null, `${every} look for them now.`),
      el('button', { class: 'btn', type: 'button', onclick: rescan }, 'Look for PDFs'));
  }

  // ---------------------------------------------------------------- categories

  function shelf(title, href, count, docs) {
    return el('section', { class: 'shelf' },
      el('div', { class: 'shelf-head' },
        el('h2', null, href ? el('a', { href }, title) : title),
        href ? el('a', { class: 'see-all', href }, `See all ${count.toLocaleString()}`) : null),
      el('div', { class: 'shelf-row' }, docs.map(docCard))); // a row that scrolls sideways; "See all" opens the whole category
  }

  function addExamplesButton(label = 'Add example categories') {
    const button = el('button', { class: 'btn', type: 'button' }, label);
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        await send('POST', '/api/categories/examples');
        state.dirty = true;
        await loadCats();
        await render(state.view, { keepScroll: true });
        toast('Added');
      } catch {
        button.disabled = false;
        toast('Couldn’t add the examples.', { warn: true });
      }
    });
    return button;
  }

  function emptyCategories() {
    return el('div', { class: 'empty' },
      el('h1', null, 'Sort your PDFs by topic'),
      el('p', null, 'Make categories like Automotive, Appliances or Home Theater. Lexicon files each PDF under the ones its name matches, and you can add or remove any PDF by hand.'),
      el('div', { class: 'actions' }, addExamplesButton(), el('a', { class: 'btn', href: hashes.settings() }, 'Make my own')));
  }

  async function buildCategories({ key }) {
    state.lastCategory = key;
    if (key) return buildCategoryPage(key);

    const data = await api('/api/library?limit=10');
    const page = el('div', { class: 'page' });
    const made = data.categories.length;
    page.append(el('div', { class: 'head' }, el('div', null,
      el('h1', null, 'Categories'),
      el('div', { class: 'sub' }, plural(data.total, 'PDF') + (made ? ` in ${plural(made, 'category', 'categories')}` : '')))));

    if (data.total === 0) { page.append(emptyLibrary(true)); return page; }
    if (!made) { page.append(emptyCategories()); return page; }

    if (data.total >= 6) {
      const recent = await api('/api/recent?limit=10');
      if (recent.documents.length) page.append(shelf('Recently added', null, 0, recent.documents));
    }
    const filled = data.categories.filter((c) => c.count > 0);
    filled.forEach((c) => page.append(shelf(c.name, hashes.categories(c.id), c.count, c.documents)));
    if (data.uncategorized.count) page.append(shelf('Uncategorized', hashes.categories('uncategorized'), data.uncategorized.count, data.uncategorized.documents));
    if (!filled.length) {
      page.append(el('p', { class: 'sub' }, 'None of your categories match a PDF yet. Add keywords under Settings, or open a PDF and use its Categories button.'));
    }
    return page;
  }

  async function buildCategoryPage(key) {
    const data = await api(`/api/library/${enc(key)}?sort=${state.sort}&order=${state.order}`);
    const cat = data.category;
    const real = key !== 'uncategorized';
    const tools = sortTools(data.documents.length);
    if (real) tools.append(el('a', { class: 'btn', href: hashes.settings() }, 'Edit categories'));

    const page = el('div', { class: 'page' });
    const words = real ? [cat.name, ...cat.keywords].join(', ') : '';
    page.append(el('div', { class: 'head' },
      el('div', null,
        el('nav', { class: 'crumbs', 'aria-label': 'Breadcrumb' }, el('a', { href: hashes.categories() }, 'Categories')),
        el('h1', null, cat.name),
        el('div', { class: 'sub' }, plural(data.total, 'PDF')),
        real ? el('div', { class: 'sub fine' }, `Matches: ${words}${cat.in_text ? ', also inside the PDFs' : ''}`) : null),
      tools));

    if (!data.documents.length) {
      page.append(el('div', { class: 'empty' },
        el('h1', null, real ? 'Nothing here yet' : 'Everything is sorted'),
        el('p', null, real
          ? 'No PDF has one of these words in its file or folder name. Add keywords under Settings, or open a PDF and use its Categories button.'
          : 'Every PDF is in at least one category.'),
        real ? el('a', { class: 'btn', href: hashes.settings() }, 'Edit categories') : null));
      return page;
    }
    page.append(el('div', { class: 'grid' }, data.documents.map(docCard)));
    return page;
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

  async function saveSetting(patch) {
    try {
      const data = await send('PUT', '/api/settings', patch);
      state.settings = data.settings;
      state.expandResults = data.settings.expand_results;
      toast('Saved');
    } catch (err) {
      toast(err.detail || 'Couldn’t save that. Check that Lexicon is still running.', { warn: true });
      render(state.view); // put the controls back to what's really saved
    }
  }

  function categoryRow(cat, changed) {
    let current = cat;
    let savedWords = cat.keywords.join(', ');
    const count = el('a', { class: 'cat-count', href: hashes.categories(cat.id) }, plural(cat.count, 'PDF'));
    const name = el('input', { class: 'field cat-name', value: cat.name, maxlength: '60', 'aria-label': 'Category name' });
    const words = el('textarea', { class: 'field', rows: '2', placeholder: 'car, truck, vehicle', 'aria-label': `Keywords for ${cat.name}` }, savedWords);
    const inside = el('input', { type: 'checkbox', checked: cat.in_text });
    const remove = el('button', { class: 'btn btn-small', type: 'button' }, 'Delete');

    async function save(patch) {
      try {
        current = await send('PATCH', `/api/categories/${cat.id}`, patch);
        count.textContent = plural(current.count, 'PDF');
        savedWords = current.keywords.join(', ');
        state.dirty = true;
        loadCats();
        toast('Saved');
      } catch (err) {
        toast(err.detail || 'Couldn’t save that.', { warn: true });
        name.value = current.name;
        words.value = savedWords;
        inside.checked = current.in_text;
      }
    }

    name.addEventListener('change', () => { if (name.value.trim() !== current.name) save({ name: name.value }); });
    let timer = null;
    const saveWords = () => { clearTimeout(timer); if (words.value.trim() !== savedWords) save({ keywords: words.value }); };
    words.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(saveWords, 900); });
    words.addEventListener('change', saveWords);
    inside.addEventListener('change', () => save({ in_text: inside.checked }));

    let armed = null; // the first press only asks "Really delete?"; a second press within a few seconds does it
    remove.addEventListener('click', async () => {
      if (!armed) {
        remove.textContent = 'Really delete?';
        remove.classList.add('is-danger');
        armed = setTimeout(() => { armed = null; remove.textContent = 'Delete'; remove.classList.remove('is-danger'); }, 3500);
        return;
      }
      clearTimeout(armed);
      try {
        await send('DELETE', `/api/categories/${cat.id}`);
        toast('Deleted');
        changed();
      } catch {
        toast('Couldn’t delete that.', { warn: true });
      }
    });

    return el('div', { class: 'cat', 'data-cat': cat.id },
      el('div', { class: 'cat-top' }, name, count, remove),
      el('label', { class: 'cat-field' },
        el('span', { class: 'row-help' }, 'Also match these words (one per line, or separated by commas). The name counts too.'),
        words),
      el('label', { class: 'check' }, inside,
        el('span', null, 'Also look inside the PDFs',
          el('span', { class: 'row-help' }, 'Finds PDFs whose text mentions these words, scans included. Can pull in extras; take any out by hand.'))));
  }

  function categoryEditor() {
    const box = el('div', { class: 'cat-editor' });
    const reload = async () => { state.dirty = true; await loadCats(); draw(); };

    function draw() {
      const cats = state.cats ? state.cats.categories : [];
      const input = el('input', { class: 'field', placeholder: 'New category, like Home Theater', maxlength: '60', 'aria-label': 'New category name' });
      const form = el('form', { class: 'cat-add' }, input, el('button', { class: 'btn', type: 'submit' }, 'Add category'));
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const text = input.value.trim();
        if (!text) return;
        try {
          const created = await send('POST', '/api/categories', { name: text });
          await reload();
          toast('Added');
          const keywords = box.querySelector(`[data-cat="${created.id}"] textarea`);
          if (keywords) keywords.focus();
        } catch (err) {
          toast(err.detail || 'Couldn’t add that.', { warn: true });
        }
      });

      const children = [el('p', { class: 'row-help intro' }, 'Categories group PDFs by topic, whatever folder they’re in. A PDF joins a category when its file or folder name contains the category’s name or one of its keywords. Open any PDF and use its Categories button to add or remove it by hand.')];
      if (!cats.length) {
        children.push(el('div', { class: 'cat-empty' },
          el('p', null, 'No categories yet. The examples are Automotive, Appliances, Networking, Car Stereo and Home Theater; rename or delete them any time. Or start your own below.'),
          addExamplesButton('Add the examples')));
      }
      children.push(...cats.map((c) => categoryRow(c, reload)), form);
      box.replaceChildren(...children);
    }
    draw();
    return box;
  }

  function aboutList() {
    const sys = state.system || {};
    const st = state.status;
    const every = sys.scan_interval
      ? `Every ${sys.scan_interval >= 120 ? `${Math.round(sys.scan_interval / 60)} minutes` : `${sys.scan_interval} seconds`}`
      : 'Only at startup, and when you press Rescan';
    const facts = [
      ['Version', sys.version],
      ['PDFs', st ? `${plural(st.documents, 'PDF')}, ${plural(st.pages, 'page')}` : null],
      ['Library folder', sys.library ? el('code', null, sys.library) : null],
      ['Config folder', sys.config ? el('code', null, sys.config) : null],
      ['Reading scanned pages', sys.ocr_enabled ? `On (${(sys.ocr_langs || []).join(', ')})` : 'Off'],
      ['Looks for new PDFs', every],
      ['Login', sys.login ? 'Required' : 'Not required'],
    ].filter(([, value]) => value);
    return el('div', null,
      el('dl', { class: 'about' }, facts.flatMap(([k, v]) => [el('dt', null, k), el('dd', null, v)])),
      el('p', { class: 'row-help' }, 'These come from your container’s settings. To change one, edit your compose file and restart. ',
        el('a', { href: 'https://github.com/thornygravy/lexicon', target: '_blank', rel: 'noopener' }, 'Lexicon on GitHub')));
  }

  async function buildSettings() {
    const [info, cats] = await Promise.all([api('/api/settings'), api('/api/categories')]);
    state.settings = info.settings;
    state.system = info.system;
    state.expandResults = info.settings.expand_results;
    state.cats = cats;

    const expand = el('input', { type: 'checkbox', role: 'switch', checked: info.settings.expand_results, 'aria-label': 'Open search previews automatically' });
    expand.addEventListener('change', () => saveSetting({ expand_results: expand.checked }));

    return el('div', { class: 'page settings' },
      el('div', { class: 'head' }, el('div', null, el('h1', null, 'Settings'), el('div', { class: 'sub' }, 'Changes save as you make them.'))),
      panel('Appearance',
        row('Theme', 'Applies to this device only.',
          segmented('Theme', [['system', 'System'], ['dark', 'Dark'], ['light', 'Light']], store.get('lexicon.theme', 'system'),
            (value) => { store.set('lexicon.theme', value); applyTheme(value); toast('Saved'); }))),
      panel('Browsing',
        row('Default view', 'Folders shows your PDFs exactly as they’re arranged on disk. Categories groups them by topic, using the categories below. Either way, you can switch from the top of the sidebar.',
          segmented('Default view', [['folders', 'Folders'], ['categories', 'Categories']], info.settings.default_view,
            (value) => saveSetting({ default_view: value }))),
        row('Search previews', 'Show the matching text in search results without pressing See.',
          el('label', { class: 'switch' }, expand, el('span', { class: 'track', 'aria-hidden': 'true' })))),
      panel('Categories', categoryEditor()),
      panel('About', aboutList()));
  }

  // ---------------------------------------------------------------- search

  async function buildSearch({ q, folder }) {
    const page = el('div', { class: 'page' });
    const scopeFolder = folder || (state.mode === 'folders' ? state.lastFolder : '');
    const first = await api(`/api/search?q=${enc(q)}&folder=${enc(folder)}&limit=30&offset=0`);

    const head = el('div', null,
      el('h1', null, `“${q}”`),
      el('div', { class: 'sub' }, first.total ? plural(first.total, 'PDF') + (folder ? ` in ${folder}` : '') : `Nothing found${folder ? ` in ${folder}` : ''}`));
    if (scopeFolder) {
      const box = el('input', { type: 'checkbox', checked: !!folder });
      box.addEventListener('change', () => { location.hash = hashes.search(q, box.checked ? scopeFolder : ''); });
      head.append(el('label', { class: 'scope' }, box, `Only search in ${scopeFolder}`));
    }
    page.append(el('div', { class: 'head' }, head));

    if (!first.total) {
      const working = state.status && (state.status.queued || state.status.ocr_pages_left);
      page.append(el('div', { class: 'empty', style: 'margin-top:4vh' },
        el('p', null, 'No PDF has those words in its text or its file name. Check the spelling, or try fewer words.'),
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
      el('span', null, doc.folder || 'Library'),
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

    const label = el('span', null, state.expandResults ? 'Hide' : 'See');
    const see = el('button', {
      class: 'btn btn-small see', type: 'button', 'aria-expanded': String(state.expandResults), 'aria-controls': detail.id,
    }, label, el('span', { html: ICONS.chevronDown }));
    see.addEventListener('click', () => {
      const open = detail.hidden;
      detail.hidden = !open;
      label.textContent = open ? 'Hide' : 'See';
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
      if (current.name === 'search') location.hash = homeHash();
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

  async function loadCats() {
    try { state.cats = await api('/api/categories'); } catch { /* keep what we had */ }
    if (state.mode === 'categories') renderNav();
  }

  function catRow(key, name, count, { dim = false } = {}) {
    const link = el('a', { class: 'tree-link', href: hashes.categories(key), onclick: () => document.body.classList.remove('nav-open') },
      el('span', { class: 'tree-name' }, name),
      el('span', { class: 'count' }, count));
    return el('li', null, el('div', { class: `tree-row${dim ? ' is-dim' : ''}`, 'data-key': key }, el('span', { class: 'chev-gap' }), link));
  }

  function renderCatList() {
    const box = $('#tree');
    if (!state.cats) { box.replaceChildren(); return; }
    const { categories, total, uncategorized } = state.cats;
    const list = el('ul', null, catRow('', 'All categories', total));
    categories.forEach((c) => list.append(catRow(String(c.id), c.name, c.count, { dim: c.count === 0 })));
    if (categories.length && uncategorized) list.append(catRow('uncategorized', 'Uncategorized', uncategorized));
    box.replaceChildren(list);
    if (!categories.length) {
      box.append(el('p', { class: 'nav-note' }, 'No categories yet. ', el('a', { href: hashes.settings(), onclick: () => document.body.classList.remove('nav-open') }, 'Make some in Settings')));
    }
    markNav();
  }

  function renderNav() {
    const cats = state.mode === 'categories';
    [['#modeFolders', !cats], ['#modeCategories', cats]].forEach(([id, on]) => {
      const link = $(id);
      link.classList.toggle('is-on', on);
      if (on) link.setAttribute('aria-current', 'true'); else link.removeAttribute('aria-current');
    });
    $('#sidebar').setAttribute('aria-label', cats ? 'Categories' : 'Folders');
    if (cats) renderCatList(); else renderTree();
  }

  function markNav() {
    const v = state.view;
    if (state.mode === 'folders') { markTree(); return; }
    const key = v && v.name === 'categories' ? v.key : null;
    $$('.tree-row[data-key]').forEach((row) => {
      const here = key !== null && row.dataset.key === key;
      row.classList.toggle('is-current', here);
      if (here) row.querySelector('.tree-link').setAttribute('aria-current', 'page');
      else row.querySelector('.tree-link').removeAttribute('aria-current');
    });
  }

  function renderTree() {
    if (!state.tree) return;
    const root = { name: 'Library', path: '', count: state.tree.total, children: state.tree.folders };
    if (state.mode !== 'folders') return; // the tree is rebuilt when the sidebar switches back
    $('#tree').replaceChildren(el('ul', null, treeItem(root, true)));
    markTree();
  }

  function markTree() {
    if (!state.tree || state.mode !== 'folders') return;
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
    else if (s.last_scan === null) { text = 'Looking for PDFs'; busy = true; }
    else if (s.queued) { text = `Indexing ${plural(s.queued, 'PDF')}`; busy = true; }
    else if (s.ocr_pages_left) { text = `Reading scans, ${plural(s.ocr_pages_left, 'page')} left`; busy = true; }
    else { text = `${plural(s.documents, 'PDF')}, ${plural(s.pages, 'page')}`; }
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
        await Promise.all([loadTree(), loadCats()]);
        const v = state.view;
        if (v && (v.name === 'browse' || v.name === 'categories') && $('#viewer').hidden) await render(v, { keepScroll: true });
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

  async function openViewer({ id, page, q }) {
    const key = `${id}:${page}:${q}`;
    const viewer = $('#viewer');
    if (!viewer.hidden && state.viewerKey === key) return;
    state.viewerKey = key;
    viewer.hidden = false;
    document.body.classList.remove('nav-open');
    document.body.style.overflow = 'hidden';

    let doc = null;
    try { doc = await api(`/api/documents/${id}`); } catch { /* handled below */ }
    if (state.viewerKey !== key) return;

    const body = $('#viewerBody');
    state.viewerDocId = doc ? doc.id : null;
    catButton.hidden = !doc;
    closeCatMenu();
    if (!doc) {
      $('#viewerName').textContent = 'Document not found';
      $('#viewerPath').textContent = '';
      body.replaceChildren(el('div', { class: 'viewer-msg' }, 'This PDF is no longer in the library. Close this and rescan to refresh the list.'));
    } else {
      const url = `/api/documents/${doc.id}/file`;
      $('#viewerName').textContent = doc.title;
      $('#viewerPath').textContent = `${doc.folder || 'Library'}, ${plural(doc.pages, 'page')}`;
      $('#viewerOpen').href = `${url}#page=${page}`;
      $('#viewerDownload').href = `${url}?download=true`;
      if (doc.status === 'error') {
        body.replaceChildren(el('div', { class: 'viewer-msg' }, doc.error || 'This file can’t be opened.'));
      } else {
        const hash = `#page=${page}${q ? `&search=${enc(q)}` : ''}`;
        body.replaceChildren(el('iframe', { src: url + hash, title: doc.title }));
      }
    }
    $('#viewerClose').focus({ preventScroll: true });
  }

  // One checkbox per category. Ticking puts the PDF in by hand; unticking keeps it out, even if its name matches.
  const catMenu = $('#catMenu');
  const catButton = $('#viewerCats');

  function closeCatMenu({ focus = false } = {}) {
    if (catMenu.hidden) return;
    catMenu.hidden = true;
    catButton.setAttribute('aria-expanded', 'false');
    if (focus) catButton.focus();
  }

  function drawCatMenu(list, docId) {
    if (!list.length) {
      catMenu.replaceChildren(el('p', { class: 'menu-note' }, 'No categories yet. ',
        el('a', { href: hashes.settings(), onclick: () => closeCatMenu() }, 'Make some in Settings')));
      return;
    }
    const items = list.map((c) => {
      const box = el('input', { type: 'checkbox', checked: c.member });
      const why = c.member ? (c.how === 'manual' ? 'Added by you' : 'Matches the name') : (c.kept_out ? 'Kept out by you' : '');
      const label = el('label', { class: 'menu-item' }, box,
        el('span', null, c.name, why ? el('span', { class: 'row-help' }, why) : null));
      box.addEventListener('change', async () => {
        box.disabled = true;
        try {
          const data = await send('PUT', `/api/documents/${docId}/categories/${c.id}`, { member: box.checked });
          if (state.viewerDocId !== docId) return;
          drawCatMenu(data.categories, docId);
          state.dirty = true;
          loadCats();
          const next = catMenu.querySelector(`input[data-id="${c.id}"]`);
          if (next) next.focus();
        } catch {
          box.checked = !box.checked;
          box.disabled = false;
          toast('Couldn’t change that.', { warn: true });
        }
      });
      box.dataset.id = c.id;
      return label;
    });
    catMenu.replaceChildren(el('div', { class: 'menu-title' }, 'Categories for this PDF'), ...items);
  }

  catButton.addEventListener('click', async () => {
    if (!catMenu.hidden) { closeCatMenu(); return; }
    const docId = state.viewerDocId;
    if (!docId) return;
    catMenu.hidden = false;
    catButton.setAttribute('aria-expanded', 'true');
    catMenu.replaceChildren(el('p', { class: 'menu-note' }, 'Loading'));
    try {
      const data = await api(`/api/documents/${docId}/categories`);
      if (state.viewerDocId === docId) {
        drawCatMenu(data.categories, docId);
        const first = catMenu.querySelector('input');
        if (first) first.focus({ preventScroll: true });
      }
    } catch {
      catMenu.replaceChildren(el('p', { class: 'menu-note' }, 'Couldn’t load the categories.'));
    }
  });
  document.addEventListener('click', (e) => {
    if (!catMenu.hidden && !catMenu.contains(e.target) && !catButton.contains(e.target)) closeCatMenu();
  });

  function closeViewerUI() {
    const viewer = $('#viewer');
    if (viewer.hidden) return;
    closeCatMenu();
    state.viewerDocId = null;
    viewer.hidden = true;
    state.viewerKey = null;
    $('#viewerBody').replaceChildren();
    document.body.style.overflow = '';
  }

  function closeViewer() {
    if (state.navCount > 0) history.back();
    else location.hash = state.view ? hashFor(state.view) : homeHash();
  }
  $('#viewerClose').addEventListener('click', closeViewer);

  // ---------------------------------------------------------------- wiring

  $('#menuBtn').addEventListener('click', () => document.body.classList.toggle('nav-open'));
  $('#scrim').addEventListener('click', () => document.body.classList.remove('nav-open'));

  document.addEventListener('keydown', (e) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
    if (e.key === 'Escape') {
      if (!catMenu.hidden) closeCatMenu({ focus: true });
      else if (!$('#viewer').hidden) closeViewer();
      else if (document.activeElement === searchBox) searchBox.blur();
      else document.body.classList.remove('nav-open');
    } else if (e.key === '/' && !typing && !e.metaKey && !e.ctrlKey && !e.altKey && $('#viewer').hidden) {
      e.preventDefault();
      searchBox.focus();
      searchBox.select();
    }
  });

  window.addEventListener('hashchange', () => { state.navCount++; route(); });

  async function loadSettings() {
    try {
      const info = await api('/api/settings');
      state.settings = info.settings;
      state.system = info.system;
      state.expandResults = info.settings.expand_results;
    } catch { /* the defaults are fine; the first real request will show the error */ }
  }

  (async () => {
    applyTheme(store.get('lexicon.theme', 'system'));
    renderNav();
    await loadSettings(); // the first page depends on the default view
    loadTree().catch(() => {});
    loadCats();
    pollStatus();
    route();
  })();
})();
