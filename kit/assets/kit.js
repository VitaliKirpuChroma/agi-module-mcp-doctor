// The kit's page helpers (window.kit): calls to the module's own routes with relative URLs (the AGI serves the page under its own address), elements, tabs, tables, toasts, a folder picker drawn in the page, job watching, and saving files to the person's work folder (a page in the AGI window cannot download). Never opens popups or OS dialogs.
(function () {
  'use strict';
  const base = new URL('./', document.baseURI).href;
  if (document.querySelector('link#agi-theme') && location.pathname.includes('/modui/')) document.documentElement.setAttribute('data-agi', '');

  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'text') el.textContent = v;
      else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
      else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? '' : v);
    }
    for (const kid of kids.flat(Infinity)) {
      if (kid == null || kid === false) continue;
      el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }

  async function api(path, opts = {}) {
    const init = { method: opts.method || (opts.body !== undefined ? 'POST' : 'GET'), headers: {} };
    if (opts.body !== undefined) {
      if (opts.body instanceof Blob || opts.body instanceof ArrayBuffer || opts.body instanceof FormData) init.body = opts.body;
      else { init.body = JSON.stringify(opts.body); init.headers['Content-Type'] = 'application/json'; }
    }
    let url = new URL(path.replace(/^\//, ''), base);
    for (const [k, v] of Object.entries(opts.query || {})) if (v != null && v !== '') url.searchParams.set(k, v);
    const res = await fetch(url, init);
    const type = res.headers.get('Content-Type') || '';
    const data = type.includes('json') ? await res.json() : (opts.raw ? await res.blob() : await res.text());
    if (!res.ok) throw new Error((data && data.error) || (typeof data === 'string' && data) || res.statusText);
    return data;
  }

  function url(path, query) {
    const u = new URL(path.replace(/^\//, ''), base);
    for (const [k, v] of Object.entries(query || {})) if (v != null && v !== '') u.searchParams.set(k, v);
    return u.href;
  }

  function toast(text, level = 'info', ms = 4000) {
    const box = document.getElementById('k-toasts') || document.body.appendChild(h('div', { class: 'k-toasts', id: 'k-toasts' }));
    const el = h('div', { class: 'k-toast k-toast--' + level, text });
    box.append(el);
    setTimeout(() => el.remove(), ms);
  }

  async function guard(fn, okText) {
    try { const r = await fn(); if (okText) toast(okText, 'ok'); return r; }
    catch (e) { toast(e.message || String(e), 'error', 7000); return undefined; }
  }

  function tabs(list, onShow, opts = {}) {
    const nav = document.getElementById('k-tabs');
    nav.hidden = false;
    nav.replaceChildren();
    const known = (id) => list.some(([k]) => k === id);
    let current = null;
    const show = (id, quiet) => {
      if (!known(id)) id = list[0][0];
      for (const b of nav.children) b.classList.toggle('is-on', b.dataset.id === id);
      if (location.hash.slice(1) !== id) history.replaceState(null, '', '#' + id);
      current = id;
      if (!quiet) onShow(id);
    };
    for (const [id, label] of list) nav.append(h('button', { 'data-id': id, text: label, onclick: () => show(id) }));
    window.addEventListener('hashchange', () => { const id = location.hash.slice(1); if (known(id) && id !== current) show(id); });
    const first = location.hash.slice(1);
    show(known(first) ? first : list[0][0], !!opts.quiet);
    return show;
  }

  function table(rows, columns, opts = {}) {
    if (!rows || !rows.length) return empty(opts.empty || 'Nothing here yet.');
    const head = h('tr', null, columns.map((c) => h('th', { class: c.num ? 'num' : null, text: c.label })));
    const body = rows.map((r) => h('tr', { class: opts.onclick ? 'is-click' : null, onclick: opts.onclick ? () => opts.onclick(r) : null },
      columns.map((c) => { const v = c.render ? c.render(r) : r[c.key]; return h('td', { class: c.num ? 'num' : null }, cellOf(v)); })));
    return h('div', { class: 'k-table-wrap', style: opts.height ? { maxHeight: opts.height } : null }, h('table', { class: 'k-table' }, h('thead', null, head), h('tbody', null, body)));
  }

  function cellOf(v) {
    if (v == null || v === false) return '';
    if (v instanceof Node) return v;
    if (Array.isArray(v)) return v.map(cellOf);
    return String(v);
  }

  function empty(text, hint, action) {
    return h('div', { class: 'k-empty' }, h('b', { text }), hint ? h('span', { text: hint }) : null, action || null);
  }

  function badge(text, kind) { return h('span', { class: 'k-badge' + (kind ? ' k-badge--' + kind : ''), text }); }
  function stat(value, label) { return h('div', { class: 'k-stat' }, h('b', { text: value }), h('span', { text: label })); }
  function bar(part, whole) { return h('div', { class: 'k-bar' }, h('i', { style: { width: Math.max(0, Math.min(100, whole ? 100 * part / whole : 0)) + '%' } })); }
  function actions(...buttons) { const box = document.getElementById('k-actions'); box.replaceChildren(...buttons.flat()); }
  function subtitle(text) { const p = document.getElementById('k-subtitle'); if (p) p.textContent = text; }
  function bytes(n) { const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; n = Number(n) || 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return (i ? n.toFixed(n < 100 ? 1 : 0) : n) + ' ' + u[i]; }
  function num(n, digits) { return Number(n || 0).toLocaleString(undefined, { maximumFractionDigits: digits == null ? 2 : digits }); }
  function when(t) { if (!t) return ''; const d = new Date(typeof t === 'number' ? t * 1000 : t); return isNaN(d) ? String(t) : d.toLocaleString(); }

  function sheet(title, content, buttons, opts = {}) {
    return new Promise((resolve) => {
      const onKey = (e) => { if (e.key === 'Escape') close(undefined); };
      const close = (v) => { document.removeEventListener('keydown', onKey); root.remove(); resolve(v); };
      const root = h('div', { class: 'k-sheet', onclick: (e) => { if (e.target === root) close(undefined); } },
        h('div', { class: 'k-sheet__box', role: 'dialog', 'aria-modal': 'true', 'aria-label': title, style: opts.width ? { width: 'min(' + opts.width + ', 100%)' } : null },
          h('header', null, h('h3', { class: 'k-grow', text: title }), h('button', { class: 'k-btn k-btn--ghost', text: '✕', onclick: () => close(undefined) })),
          h('div', null, content),
          h('footer', null, (buttons || [['Close', undefined]]).map(([label, value, kind]) => h('button', { class: 'k-btn' + (kind ? ' k-btn--' + kind : ''), text: label, onclick: () => close(typeof value === 'function' ? value() : value) })))));
      document.body.append(root);
      document.addEventListener('keydown', onKey);
      const first = root.querySelector('input, select, textarea, footer button:last-child');
      if (first) first.focus();
    });
  }

  function confirm(text, yes = 'Yes', kind = 'primary') {
    return sheet('Are you sure?', h('p', { text }), [['Cancel', false], [yes, true, kind]]);
  }

  async function pickPath(opts = {}) {
    const files = !!opts.files;
    let current = opts.start || '';
    const list = h('ul', { class: 'k-list' });
    const where = h('input', { class: 'k-input k-grow', value: current });
    const roots = h('div', { class: 'k-row k-small' });
    let chosen = null;
    async function go(path) {
      const got = await guard(() => api('api/_kit/fs', { query: { path, files: files ? '1' : '' } }));
      if (!got) return;
      current = got.path; where.value = got.path; chosen = files ? null : got.path;
      roots.replaceChildren(...got.roots.map((r) => h('button', { class: 'k-btn k-btn--ghost', text: r.name, onclick: () => go(r.path) })));
      list.replaceChildren(
        got.parent ? h('li', { onclick: () => go(got.parent) }, '⬑ ..') : null,
        ...got.dirs.map((d) => h('li', { onclick: () => go(d.path) }, '📁 ' + d.name)),
        ...got.files.map((f) => h('li', { onclick: () => { chosen = f.path; where.value = f.path; } }, '📄 ' + f.name, h('span', { class: 'k-muted', text: bytes(f.size) }))));
    }
    where.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(where.value); });
    const box = h('div', { style: { display: 'grid', gap: '8px' } }, roots, h('div', { class: 'k-row' }, where, h('button', { class: 'k-btn', text: 'Go', onclick: () => go(where.value) })), h('div', { style: { maxHeight: '50vh', overflow: 'auto' } }, list));
    go(current);
    return sheet(opts.title || (files ? 'Choose a file' : 'Choose a folder'), box, [['Cancel', undefined], [files ? 'Choose this file' : 'Choose this folder', () => chosen || where.value, 'primary']]);
  }

  function dropZone(el, onFiles) {
    el.classList.add('k-drop');
    el.addEventListener('dragover', (e) => { e.preventDefault(); el.classList.add('is-over'); });
    el.addEventListener('dragleave', () => el.classList.remove('is-over'));
    el.addEventListener('drop', (e) => { e.preventDefault(); el.classList.remove('is-over'); if (e.dataTransfer.files.length) onFiles([...e.dataTransfer.files]); });
    const input = h('input', { type: 'file', multiple: true, hidden: true, onchange: () => { if (input.files.length) onFiles([...input.files]); input.value = ''; } });
    el.append(input);
    el.addEventListener('click', (e) => { if (e.target === el || e.target.closest('[data-pick]')) input.click(); });
    return el;
  }

  async function watchJob(id, onUpdate, every = 700) {
    for (;;) {
      const job = await api('api/_kit/jobs/' + encodeURIComponent(id));
      if (onUpdate) onUpdate(job);
      if (['done', 'failed', 'cancelled'].includes(job.state)) return job;
      await new Promise((r) => setTimeout(r, every));
    }
  }

  async function saveFile(name, body) {
    const got = await api('api/_kit/save', { method: 'POST', body: body instanceof Blob ? body : new Blob([body]), query: { name } });
    toast('Saved ' + got.path, 'ok', 8000);
    return got;
  }

  async function download(path, query, name) {
    const res = await fetch(url(path, query));
    if (!res.ok) { const t = await res.text(); throw new Error(t || res.statusText); }
    const cd = res.headers.get('Content-Disposition') || '';
    const star = /filename\*=UTF-8''([^;]+)/i.exec(cd), plain = /filename="?([^";]+)"?/i.exec(cd);
    const fromHeader = star ? decodeURIComponent(star[1]) : plain && plain[1];
    return saveFile(name || fromHeader || path.split('/').pop() || 'file', await res.blob());
  }

  function svgText(svg) { return svg instanceof Node ? new XMLSerializer().serializeToString(svg) : svg; }

  function svgDownload(svg, name) { return saveFile(name || 'image.svg', new Blob([svgText(svg)], { type: 'image/svg+xml' })); }

  async function pngBlob(svg, scale = 2) {
    const img = new Image();
    img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svgText(svg));
    await img.decode();
    const c = h('canvas', { width: img.width * scale, height: img.height * scale });
    c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
    return new Promise((resolve) => c.toBlob(resolve, 'image/png'));
  }

  async function pngDownload(svg, name, scale = 2) { return saveFile(name || 'image.png', await pngBlob(svg, scale)); }

  function cssVar(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }

  window.kit = { h, api, url, toast, guard, tabs, table, empty, badge, stat, bar, actions, subtitle, bytes, num, when, sheet, confirm, pickPath, dropZone, watchJob, saveFile, download, svgDownload, pngBlob, pngDownload, cssVar };
})();
