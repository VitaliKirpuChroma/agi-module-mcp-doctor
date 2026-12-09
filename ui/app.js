// MCP Doctor's page: saved servers, a tool explorer that turns schemas into forms and runs tools, the lint report with its grade, the snapshot timeline with diffs, and fuzz runs.
(function () {
  'use strict';
  const { h, api, guard, toast, badge, stat, empty, actions, when, num } = window.kit;
  const root = document.getElementById('app');
  const S = { servers: [], name: '', detail: null, tool: '', view: 'explorer', sev: '', snap: null };
  const SEV = { critical: 'crit', error: 'bad', warning: 'warn', info: 'info' };
  const enc = encodeURIComponent;
  const base = () => 'api/servers/' + enc(S.name);

  function grade(g, size) { return h('div', { class: 'md-g md-g--' + size + ' md-g--' + (g || 'none') }, g || '–'); }
  function spinner(text) { return h('div', { class: 'k-row k-muted' }, h('span', { class: 'k-spin' }), text || 'Working…'); }
  function kindBadge(kind) { return badge(kind, kind === 'read-only' ? 'ok' : kind === 'changes things' ? 'info' : 'bad'); }

  actions(h('button', { class: 'k-btn k-btn--primary', text: '+ Add server', onclick: addServer }));
  const show = kit.tabs([['explorer', 'Tools'], ['report', 'Lint report'], ['snapshots', 'Snapshots'], ['fuzz', 'Fuzz']], (id) => { S.view = id; render(); });

  async function load(select) {
    const list = await guard(() => api('api/servers'));
    if (!list) return;
    S.servers = list;
    S.loaded = true;
    if (select) S.name = select;
    if (!S.servers.some((s) => s.name === S.name)) S.name = S.servers.length ? S.servers[0].name : '';
    S.detail = null;
    if (S.name) S.detail = await guard(() => api(base()));
    render();
  }

  function render() {
    if (!S.loaded) { root.replaceChildren(spinner('Loading servers…')); return; }
    if (!S.servers.length) {
      root.replaceChildren(h('div', { class: 'k-card' }, empty('Add your first MCP server',
        'Give an HTTP address (like http://127.0.0.1:47401/mcp with its key) or a command that starts a stdio server (like npx -y @modelcontextprotocol/server-everything). MCP Doctor lists its tools, grades them A–F, and watches them for quiet changes.',
        h('button', { class: 'k-btn k-btn--primary', text: '+ Add server', onclick: addServer }))));
      return;
    }
    const side = h('aside', { class: 'md-side' }, h('h3', { text: 'Servers' }), S.servers.map((s) =>
      h('button', { class: 'md-srv' + (s.name === S.name ? ' is-on' : ''), onclick: () => { S.tool = ''; S.snap = null; load(s.name); } },
        grade(s.grade, 's'), h('div', null, h('b', { text: s.name }), h('span', { text: `${s.tools} tools · ${s.kind}` + (s.score != null ? ` · ${s.score}/100` : '') })))));
    const main = h('section', { style: { display: 'grid', gap: '12px', minWidth: 0 } });
    root.replaceChildren(h('div', { class: 'md' }, side, main));
    if (!S.detail) { main.append(spinner('Loading…')); return; }
    main.append(header());
    ({ explorer, report, snapshots, fuzz })[S.view](main);
  }

  function header() {
    const d = S.detail, info = (d.info && d.info.serverInfo) || {};
    return h('div', { class: 'k-card md-head' },
      h('div', { class: 'k-grow' }, h('h2', { text: d.name }),
        h('div', { class: 'k-muted k-small', text: `${d.spec.target} · ${info.name || '?'} ${info.version || ''} · protocol ${d.info.protocolVersion || '?'}` + (d.info.session ? ' · session' : '') })),
      badge(d.kind), (d.info.notes || []).length ? badge(d.info.notes.length + ' protocol note(s)', 'warn') : null,
      h('button', { class: 'k-btn', text: '↻ Refresh', onclick: async () => { const r = await guard(() => api(base() + '/refresh', { method: 'POST' }), 'Listed again'); if (r) load(S.name); } }),
      h('button', { class: 'k-btn k-btn--danger', text: 'Remove', onclick: async () => {
        if (!(await kit.confirm(`Remove ${d.name} and its reports and snapshots from MCP Doctor? The server itself is not touched.`, 'Remove', 'danger'))) return;
        if (await guard(() => api(base(), { method: 'DELETE' }), 'Removed')) load('');
      } }));
  }

  function explorer(main) {
    const d = S.detail;
    if (!d.tools.length) { main.append(h('div', { class: 'k-card' }, empty('This server lists no tools.', 'Press Refresh after you change it.'))); return; }
    if (!d.tools.some((t) => t.name === S.tool)) S.tool = d.tools[0].name;
    const filter = h('input', { class: 'k-input', placeholder: `Filter ${d.tools.length} tools…`, style: { width: '100%' } });
    const list = h('div', { class: 'md-tools' });
    const pane = h('div', { class: 'k-card', style: { minWidth: 0 } });
    const total = d.tools.reduce((a, t) => a + t._tokens, 0);
    function draw() {
      const q = filter.value.toLowerCase();
      list.replaceChildren(...d.tools.filter((t) => !q || (t.name + ' ' + (t.description || '')).toLowerCase().includes(q)).map((t) =>
        h('div', { class: 'md-tool' + (t.name === S.tool ? ' is-on' : ''), onclick: () => { S.tool = t.name; draw(); } },
          h('b', { text: t.name }), h('span', null, kindBadge(t._kind), `${t._tokens} tokens`))));
      pane.replaceChildren(toolView(d.tools.find((t) => t.name === S.tool)));
    }
    filter.addEventListener('input', draw);
    main.append(h('div', { class: 'md-explorer' },
      h('div', { class: 'k-card', style: { display: 'grid', gap: '8px' } }, filter,
        h('div', { class: 'k-muted k-small', text: `about ${num(total, 0)} tokens for the whole list · ${(d.prompts || []).length} prompts · ${(d.resources || []).length} resources` }), list),
      pane));
    draw();
  }

  function field(name, spec, required) {
    spec = spec || {};
    const type = Array.isArray(spec.type) ? spec.type.find((t) => t !== 'null') : spec.type;
    let input, get;
    if (Array.isArray(spec.enum)) {
      input = h('select', { class: 'k-select' }, required ? null : h('option', { value: '', text: '(leave out)' }), spec.enum.map((v) => h('option', { value: JSON.stringify(v), text: String(v) })));
      if (spec.default !== undefined) input.value = JSON.stringify(spec.default);
      get = () => input.value === '' ? undefined : JSON.parse(input.value);
    } else if (type === 'boolean') {
      input = h('select', { class: 'k-select' }, h('option', { value: '', text: '(leave out)' }), h('option', { value: 'true', text: 'true' }), h('option', { value: 'false', text: 'false' }));
      if (spec.default !== undefined) input.value = String(spec.default);
      get = () => input.value === '' ? undefined : input.value === 'true';
    } else if (type === 'integer' || type === 'number') {
      input = h('input', { class: 'k-input', type: 'number', step: type === 'integer' ? '1' : 'any', placeholder: spec.default !== undefined ? 'default ' + spec.default : '', min: spec.minimum, max: spec.maximum });
      get = () => input.value === '' ? undefined : Number(input.value);
    } else if (type === 'string' || (!type && !spec.properties && !spec.items)) {
      input = h('input', { class: 'k-input', placeholder: spec.default !== undefined ? 'default ' + spec.default : (spec.format || '') });
      get = () => input.value === '' ? undefined : input.value;
    } else {
      input = h('textarea', { class: 'k-textarea', rows: 3, placeholder: type === 'array' ? '[ … ] as JSON' : '{ … } as JSON' });
      get = () => { if (!input.value.trim()) return undefined; try { return JSON.parse(input.value); } catch (e) { throw new Error(`${name}: not valid JSON`); } };
    }
    const label = h('span', null, h('code', { text: name }), required ? h('span', { class: 'md-req', text: ' *' }) : null, type ? h('span', { class: 'k-muted', text: ' ' + type }) : null);
    return { el: h('label', { class: 'k-field' }, label, input, spec.description ? h('span', { class: 'k-muted k-small', text: spec.description }) : null), get };
  }

  function toolView(t) {
    if (!t) return empty('Pick a tool.');
    const schema = t.inputSchema || {}, props = schema.properties || {}, req = schema.required || [];
    const fields = Object.entries(props).map(([n, s]) => [n, field(n, s, req.includes(n))]);
    const raw = h('textarea', { class: 'k-textarea', rows: 6, hidden: true, value: '{}' });
    const out = h('div', { style: { display: 'grid', gap: '8px' } });
    let rawMode = false;
    const seg = h('div', { class: 'md-seg' },
      h('button', { class: 'is-on', text: 'Form', onclick: (e) => mode(false, e) }), h('button', { text: 'JSON', onclick: (e) => mode(true, e) }));
    function collect() {
      if (rawMode) { try { return JSON.parse(raw.value || '{}'); } catch (e) { throw new Error('The arguments are not valid JSON'); } }
      const args = {};
      for (const [n, f] of fields) { const v = f.get(); if (v !== undefined) args[n] = v; }
      return args;
    }
    function mode(on, e) {
      if (on) { try { raw.value = JSON.stringify(collect(), null, 2); } catch (err) { toast(err.message, 'error'); return; } }
      rawMode = on; raw.hidden = !on; form.hidden = on;
      for (const b of seg.children) b.classList.toggle('is-on', b === e.target);
    }
    async function run(confirm) {
      let args;
      try { args = collect(); } catch (e) { toast(e.message, 'error'); return; }
      if (t._kind !== 'read-only' && !confirm) {
        if (!(await kit.confirm(`${t.name} is ${t._kind}. It may change or delete data on ${S.name}. Run it?`, 'Run it', 'danger'))) return;
        confirm = true;
      }
      out.replaceChildren(spinner('Calling ' + t.name + '…'));
      try { out.replaceChildren(resultView(await api(base() + '/call', { body: { tool: t.name, arguments: args, confirm: !!confirm } }))); }
      catch (e) { out.replaceChildren(h('div', { class: 'k-badge k-badge--bad', text: e.message })); }
    }
    const form = h('div', { class: 'md-form' }, fields.length ? fields.map(([, f]) => f.el) : h('div', { class: 'k-muted', text: 'It takes no arguments.' }));
    const ann = t.annotations || {};
    return h('div', { style: { display: 'grid', gap: '12px' } },
      h('div', { class: 'md-head' }, h('h2', { class: 'mono', text: t.name }), kindBadge(t._kind), badge(t._tokens + ' tokens'),
        ...['readOnlyHint', 'destructiveHint', 'idempotentHint', 'openWorldHint'].filter((k) => k in ann).map((k) => badge(k.replace('Hint', '') + ': ' + ann[k]))),
      t.description ? h('div', { class: 'md-desc', text: t.description }) : h('div', { class: 'k-badge k-badge--warn', text: 'No description' }),
      h('div', { class: 'k-row' }, h('h3', { class: 'k-grow', text: 'Arguments' }), seg),
      form, raw,
      h('div', { class: 'k-row' }, h('button', { class: 'k-btn k-btn--primary', text: '▶ Run ' + t.name, onclick: () => run(false) }),
        h('details', null, h('summary', { class: 'k-muted k-small', text: 'Schema' }), h('pre', { class: 'md-pre', text: JSON.stringify(schema, null, 2) }))),
      out);
  }

  function resultView(r) {
    const kinds = { ok: ['ok', 'ok'], tool_error: ['tool error (isError)', 'warn'], rejected: ['rejected (-32602)', 'warn'], protocol_error: ['protocol error', 'bad'], timeout: ['timeout', 'bad'], crash: ['crash', 'bad'] };
    const [label, tone] = kinds[r.outcome] || [r.outcome, ''];
    const res = r.result || {};
    return h('div', { class: 'k-card', style: { display: 'grid', gap: '8px', background: 'var(--bg)' } },
      h('div', { class: 'k-row' }, badge(label, tone), h('span', { class: 'k-muted', text: `${r.ms} ms` })),
      r.detail && !['ok', 'tool_error'].includes(r.outcome) ? h('div', { text: r.detail }) : null,
      r.text ? h('pre', { class: 'md-pre', text: r.text }) : null,
      res.structuredContent !== undefined ? h('details', { open: true }, h('summary', { text: 'Structured content' }), h('pre', { class: 'md-pre', text: JSON.stringify(res.structuredContent, null, 2) })) : null,
      r.result ? h('details', null, h('summary', { class: 'k-muted k-small', text: 'Raw result' }), h('pre', { class: 'md-pre', text: JSON.stringify(r.result, null, 2) })) : null);
  }

  async function runJob(path, body, box, label) {
    const started = await guard(() => api(path, { body }));
    if (!started) return null;
    const bar = h('div', { class: 'k-bar' }, h('i', { style: { width: '0%' } }));
    const msg = h('span', { class: 'k-muted', text: label });
    box.replaceChildren(h('div', { class: 'k-card', style: { display: 'grid', gap: '8px' } }, h('div', { class: 'k-row' }, h('span', { class: 'k-spin' }), msg), bar));
    const job = await kit.watchJob(started.job, (j) => { msg.textContent = j.message || label; bar.firstChild.style.width = (j.total ? 100 * j.done / j.total : 10) + '%'; });
    if (job.state !== 'done') toast(job.text || job.state, 'error', 8000);
    return job;
  }

  async function report(main) {
    const box = h('div', { style: { display: 'grid', gap: '12px' } }, spinner('Loading the report…'));
    main.append(box);
    const got = await guard(() => api(base() + '/report'));
    if (!got) return;
    const probes = h('input', { type: 'checkbox', checked: true });
    const lint = async () => { const job = await runJob(base() + '/lint', { probes: probes.checked }, box, 'Linting…'); if (job) { await load(S.name); } };
    const lintBtn = h('button', { class: 'k-btn k-btn--primary', text: got.report ? '↻ Lint again' : 'Lint and grade', onclick: lint });
    const probeBox = h('label', { class: 'k-row k-small' }, probes, 'live probes (bad input on read-only tools, no key)');
    if (!got.report) {
      box.replaceChildren(h('div', { class: 'k-card' }, empty('Not graded yet', 'Lint checks naming, descriptions, schemas, annotations, duplicates, token cost, hidden instructions, error handling and open access, then grades it A–F.', h('div', { class: 'k-row' }, lintBtn, probeBox))));
      return;
    }
    const r = got.report, c = r.counts || {}, st = r.stats || {};
    const trend = h('div', { class: 'md-trend', title: 'Score over the last lints' }, got.grades.slice().reverse().map((g) => h('i', { style: { height: Math.max(3, g.score * 0.34) + 'px' }, title: `${g.grade} ${g.score} · ${when(g.created)}` })));
    const hero = h('div', { class: 'k-card md-hero' }, grade(r.grade, 'l'),
      h('div', null, h('div', { class: 'md-head' }, h('h2', { text: `Grade ${r.grade} · ${r.score}/100` }), h('img', { src: base() + '/badge.svg', alt: 'grade badge' }), h('span', { class: 'k-grow' }), trend),
        h('div', { class: 'k-muted k-small', text: `Linted ${when(r.created)}` + (r.auth ? ` · without the key: ${r.auth}` : '') + (r.probed ? '' : ' · without live probes') }),
        h('div', { class: 'md-stats' }, stat(String(c.critical || 0), 'critical'), stat(String(c.error || 0), 'errors'), stat(String(c.warning || 0), 'warnings'), stat(String(c.info || 0), 'info'),
          stat(String(st.tools || 0), 'tools'), stat(num(st.tokens || 0, 0), 'tokens (est.)')),
        h('div', { class: 'k-row', style: { marginTop: '12px' } }, lintBtn, probeBox,
          h('button', { class: 'k-btn', text: 'Export report', onclick: async () => { const r2 = await guard(() => api(base() + '/export', { method: 'POST' })); if (r2) toast('Saved: ' + r2.files.join(', '), 'ok', 9000); } }))));
    const groups = r.groups || [];
    const chips = h('div', { class: 'md-chips' }, ['', 'critical', 'error', 'warning', 'info'].map((s) =>
      h('button', { class: 'md-chip' + (S.sev === s ? ' is-on' : ''), text: s || `all (${groups.length} rules)`, onclick: () => { S.sev = s; render(); } })));
    const shown = groups.filter((g) => !S.sev || g.severity === S.sev);
    box.replaceChildren(hero, chips, ...(shown.length ? shown.map((g) => h('div', { class: 'k-card md-group md-group--' + g.severity },
      h('div', { class: 'md-head' }, badge(g.severity, SEV[g.severity]), h('b', { text: g.title }), h('code', { class: 'k-muted', text: g.rule }), h('span', { class: 'k-muted', text: '× ' + g.items.length })),
      h('div', { class: 'md-fix', text: 'Fix: ' + g.fix }),
      h('ul', null, g.items.map((f) => h('li', null, h('code', { text: f.tool }), ' ', f.message))))) :
      [h('div', { class: 'k-card' }, empty(groups.length ? 'Nothing at this level.' : 'No findings: every rule passed.'))]));
    if (r.probes && r.probes.length) {
      box.append(h('div', { class: 'k-card' }, h('h3', { text: 'Live probes' }), kit.table(r.probes, [{ key: 'tool', label: 'Tool' }, { key: 'case', label: 'Input' }, { key: 'kind', label: 'Outcome' }, { key: 'ms', label: 'ms', num: true }, { key: 'detail', label: 'Detail' }], { height: '320px' })));
    }
  }

  function diffLines(text) {
    return h('div', { class: 'md-diff' }, text.split('\n').map((l) => h('div', { class: l.startsWith('+++') || l.startsWith('---') ? 'meta' : l.startsWith('@@') ? 'hunk' : l.startsWith('+') ? 'add' : l.startsWith('-') ? 'del' : '', text: l || ' ' })));
  }

  function diffView(d) {
    if (d.same) return h('div', { class: 'k-badge k-badge--ok', text: 'No change: every tool definition is the same.' });
    const smell = (s) => h('div', { class: 'k-badge k-badge--crit', text: `${s.title}: ${s.message}` });
    return h('div', { style: { display: 'grid', gap: '10px' } },
      d.added.length ? h('div', null, h('b', { text: 'Added ' }), d.added.map((n) => badge(n, 'ok'))) : null,
      d.removed.length ? h('div', null, h('b', { text: 'Removed ' }), d.removed.map((n) => badge(n, 'bad'))) : null,
      (d.added_smells || []).map(smell),
      d.changed.map((c) => h('div', { style: { display: 'grid', gap: '6px' } }, h('div', { class: 'md-head' }, h('b', { class: 'mono', text: c.name }), c.fields.map((f) => badge(f, 'warn'))),
        c.new_smells.map(smell), Object.values(c.diff).map(diffLines))));
  }

  async function snapshots(main) {
    const box = h('div', { class: 'md-split' });
    const detail = h('div', { class: 'k-card', style: { minWidth: 0 } });
    main.append(h('div', { class: 'k-card k-row' }, h('div', { class: 'k-grow' }, h('b', { text: 'Rug-pull watch' }),
      h('div', { class: 'k-muted k-small', text: 'A snapshot hashes every tool definition. Take one now and again later (or set “Watch every” in the settings): any added, removed or quietly reworded tool shows up here, and the AGI hears “server_changed”.' })),
      h('button', { class: 'k-btn k-btn--primary', text: '📸 Take snapshot', onclick: async () => {
        const r = await guard(() => api(base() + '/snapshot', { method: 'POST' }));
        if (r) { toast(r.diff ? (r.diff.same ? 'No change since the last snapshot' : 'Changed since the last snapshot') : 'First snapshot taken', r.diff && !r.diff.same ? 'error' : 'ok'); S.snap = r.id; load(S.name); }
      } })), box);
    const list = await guard(() => api(base() + '/snapshots'));
    if (!list) return;
    if (!list.length) { box.replaceChildren(h('div', { class: 'k-card', style: { gridColumn: '1 / -1' } }, empty('No snapshots yet', 'Take the first one to start watching this server.'))); return; }
    if (!list.some((s) => s.id === S.snap)) S.snap = list[0].id;
    const timeline = h('div', { class: 'md-timeline' }, list.map((s) => h('div', { class: 'md-snap' + (s.id === S.snap ? ' is-on' : '') + (s.change !== 'no change' && s.change !== 'first snapshot' ? ' is-change' : ''), onclick: () => { S.snap = s.id; render(); } },
      h('div', { class: 'k-row' }, h('b', { text: '#' + s.id }), h('span', { class: 'k-muted k-small', text: when(s.created) })),
      h('div', { class: 'k-small', text: s.change }), h('div', { class: 'k-muted k-small mono', text: `${s.tool_count} tools · ${s.digest}` }))));
    box.replaceChildren(h('div', { class: 'k-card' }, timeline), detail);
    const idx = list.findIndex((s) => s.id === S.snap);
    if (idx === list.length - 1) { detail.replaceChildren(empty('The first snapshot', 'Nothing earlier to compare with.')); return; }
    detail.replaceChildren(spinner('Comparing…'));
    const d = await guard(() => api(base() + '/diff', { query: { from: list[idx + 1].id, to: S.snap } }));
    if (d) detail.replaceChildren(h('div', { style: { display: 'grid', gap: '10px' } }, h('h3', { text: `#${d.from.id} → #${d.to.id}` }), diffView(d.diff)));
  }

  async function fuzz(main) {
    const box = h('div', { style: { display: 'grid', gap: '12px' } });
    const rounds = h('input', { class: 'k-input', type: 'number', min: 1, max: 50, value: 10, style: { width: '70px' } });
    const changing = h('input', { type: 'checkbox' });
    main.append(h('div', { class: 'k-card k-row' }, h('div', { class: 'k-grow' }, h('b', { text: 'Fuzz the tools' }),
      h('div', { class: 'k-muted k-small', text: 'Calls each read-only tool with inputs made from its schema: valid, missing, wrong-typed, empty, huge, odd Unicode, injection strings, out of range. Reports crashes, timeouts and protocol errors.' })),
      h('label', { class: 'k-row k-small' }, 'inputs per tool', rounds), h('label', { class: 'k-row k-small' }, changing, 'also tools that change data'),
      h('button', { class: 'k-btn k-btn--primary', text: '▶ Fuzz', onclick: async () => {
        if (changing.checked && !(await kit.confirm('Tools that are not read-only may change or delete data on this server. Fuzz them anyway?', 'Fuzz them', 'danger'))) return;
        const job = await runJob(base() + '/fuzz', { rounds: Number(rounds.value) || 10, include_changing: changing.checked }, box, 'Fuzzing…');
        if (job) draw();
      } })), box);
    async function draw() {
      const r = await guard(() => api(base() + '/fuzz'));
      if (!r) return;
      if (!r.tools) { box.replaceChildren(h('div', { class: 'k-card' }, empty('Not fuzzed yet', 'Press Fuzz to try its tools with generated input.'))); return; }
      box.replaceChildren(
        h('div', { class: 'k-card' }, h('div', { class: 'md-stats' }, stat(String(r.calls), 'calls'), stat(String(r.problems.length), 'problems'), stat(String(r.restarts || 0), 'restarts'), stat(when(r.created), 'when'))),
        h('div', { class: 'k-card' }, h('h3', { text: 'Per tool' }), kit.table(r.tools, [{ key: 'tool', label: 'Tool' }, { key: 'calls', label: 'Calls', num: true }, { key: 'ok', label: 'OK', num: true }, { key: 'tool_error', label: 'Tool errors', num: true }, { key: 'rejected', label: 'Rejected', num: true }, { key: 'protocol_error', label: 'Protocol', num: true }, { key: 'timeout', label: 'Timeouts', num: true }, { key: 'crash', label: 'Crashes', num: true }, { key: 'slowest_ms', label: 'Slowest ms', num: true }])),
        h('div', { class: 'k-card' }, h('h3', { text: 'Problems' }), kit.table(r.problems, [{ key: 'tool', label: 'Tool' }, { key: 'case', label: 'Input kind' }, { key: 'kind', label: 'What happened', render: (p) => badge(p.kind, 'bad') }, { key: 'detail', label: 'Detail' }, { key: 'args', label: 'Input', render: (p) => h('code', { text: p.args }) }], { empty: 'No crashes, timeouts or protocol errors.', height: '360px' })),
        r.skipped && r.skipped.length ? h('div', { class: 'k-muted k-small', text: 'Skipped (not read-only): ' + r.skipped.join(', ') }) : null);
    }
    draw();
  }

  async function addServer() {
    let kind = 'http';
    const name = h('input', { class: 'k-input', placeholder: 'weather (leave empty to make one up)' });
    const url = h('input', { class: 'k-input', placeholder: 'http://127.0.0.1:47401/mcp' });
    const key = h('input', { class: 'k-input', type: 'password', placeholder: 'sent as Authorization: Bearer …', autocomplete: 'off' });
    const headers = h('textarea', { class: 'k-textarea', rows: 2, placeholder: '{"X-Api-Key": "…"}' });
    const command = h('input', { class: 'k-input', placeholder: 'npx -y @modelcontextprotocol/server-everything' });
    const cwd = h('input', { class: 'k-input', placeholder: 'folder to start it in (optional)' });
    const env = h('textarea', { class: 'k-textarea', rows: 2, placeholder: '{"API_TOKEN": "…"}' });
    const httpBox = h('div', { class: 'md-form' }, lab('Address', url), lab('Key or token', key), lab('Extra headers (JSON)', headers));
    const cwdRow = h('div', { class: 'k-row' }, cwd, h('button', { class: 'k-btn', text: 'Browse…', onclick: async () => { const p = await kit.pickPath({ start: cwd.value }); if (p) cwd.value = p; } }));
    cwd.classList.add('k-grow');
    const stdioBox = h('div', { class: 'md-form', hidden: true }, lab('Command', command), lab('Folder', cwdRow), lab('Environment (JSON)', env));
    const seg = h('div', { class: 'md-seg' }, ['http', 'stdio'].map((k) => h('button', { class: k === kind ? 'is-on' : '', text: k === 'http' ? 'HTTP' : 'stdio (command)', onclick: (e) => {
      kind = k; httpBox.hidden = k !== 'http'; stdioBox.hidden = k !== 'stdio';
      for (const b of seg.children) b.classList.toggle('is-on', b === e.target);
    } })));
    function lab(text, input) { return h('label', { class: 'k-field' }, h('span', { text }), input); }
    function json(area, what) { if (!area.value.trim()) return undefined; try { return JSON.parse(area.value); } catch (e) { throw new Error(what + ' is not valid JSON'); } }
    const body = await kit.sheet('Add an MCP server', h('div', { class: 'md-form' }, seg, lab('Name', name), httpBox, stdioBox,
      h('div', { class: 'k-muted k-small', text: 'To test one of your AGI modules, give its address (…/mcp) and its key. Keys and headers are kept in MCP Doctor\'s data folder on this PC.' })),
      [['Cancel', undefined], ['Connect and save', () => {
        try {
          return kind === 'http' ? { name: name.value, url: url.value, key: key.value, headers: json(headers, 'Headers') } : { name: name.value, command: command.value, cwd: cwd.value, env: json(env, 'Environment') };
        } catch (e) { toast(e.message, 'error'); return undefined; }
      }, 'primary']]);
    if (!body) return;
    const wait = h('div', { class: 'k-toast' }, h('span', { class: 'k-spin' }), ' Connecting…');
    document.getElementById('k-toasts').append(wait);
    const got = await guard(() => api('api/servers', { body }));
    wait.remove();
    if (got) { toast(`Saved ${got.name}: ${got.tools.length} tools`, 'ok'); S.view = 'explorer'; show('explorer'); load(got.name); }
  }

  load('');
})();
