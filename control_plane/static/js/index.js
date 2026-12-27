// Extracted from templates/index.html so the page needs no inline script.
// The Content-Security-Policy deliberately omits 'unsafe-inline':
// a console that renders an organisation's incident history is
// exactly the page where an injected <script> must not run.

const SOURCE_DISPLAY = {
  claude_code: 'Claude Code',
  cursor:      'Cursor',
  codex:       'Codex CLI',
  codex_cli:   'Codex CLI',
};

const ACTION_CLASSES = {
  block:     'badge-block',
  'mask-send':'badge-mask',
  'auto-mask':'badge-mask',
  mask:      'badge-mask',
  skip:      'badge-skip',
  'keys-only':'badge-keys-only',
  'let-go':  'badge-let-go',
  allow:     'badge-allow',
};

const CHART_COLORS = ['#6d5ae6','#059669','#dc2626','#ca8a04','#2563eb','#ea580c','#7c3aed','#db2777','#0284c7','#16a34a'];

function makeChart(id, type, labels, data, opts={}) {
  const el = document.getElementById(id);
  if (!el) return null;
  const existing = Chart.getChart(el);
  if (existing) existing.destroy();
  return new Chart(el, {
    type,
    data: {
      labels,
      datasets: [{
        data,
        backgroundColor: CHART_COLORS,
        borderColor:     type === 'line' ? '#6d5ae6' : CHART_COLORS,
        borderWidth:     type === 'line' ? 2 : 1,
        fill:            type === 'line',
        tension:         0.4,
        pointRadius:     type === 'line' ? 3 : undefined,
        ...opts.dataset,
      }]
    },
    options: {
      responsive: true,
      plugins: {
        legend: { display: type === 'doughnut', labels: { color:'#4b5563', boxWidth:12, padding:16, font:{size:11} } },
        tooltip: { callbacks: { labelColor: ctx => ({ backgroundColor: CHART_COLORS[ctx.dataIndex % CHART_COLORS.length] }) } }
      },
      scales: type !== 'doughnut' ? {
        x: { ticks: { color:'#6b7280', font:{size:10} }, grid: { color:'#f3f4f6' } },
        y: { ticks: { color:'#6b7280', font:{size:10} }, grid: { color:'#f3f4f6' }, beginAtZero:true },
      } : {},
      ...opts.options,
    }
  });
}

function app() {
  return {
    tabs: [
      { id:'overview',  label:'Overview'  },
      { id:'incidents', label:'Incidents' },
      { id:'pii',       label:'Anonymise / De-anonymise' },
      { id:'urls',      label:'URLs'      },
      { id:'agents',    label:'Agents'    },
      { id:'machines',  label:'Machines'  },
      { id:'analytics', label:'Analytics' },
      { id:'users',     label:'Users',    adminOnly: true },
    ],
    activeTab:   'overview',
    loading:     false,
    lastRefresh: '—',
    currentUser: {},
    analytics:   {},
    incidents:   [],
    agents:      [],
    machines:    [],
    users:       [],
    stats:       [],
    globalEnabled: true,
    piiEvents:   [],
    piiStats:    {},
    piiEnabled:  true,
    piiFilter:   { kind:'', username:'' },
    urlEvents:   [],
    urlWhitelist:[],
    urlStats:    {},
    urlEnabled:  true,
    urlFilter:   { action:'' },
    newUrlEntry: { entry:'', note:'' },
    incFilter:   { source:'', action:'', data_type:'' },
    newUser:     { username:'', password:'', role:'viewer' },
    userMsg:     '',
    userMsgOk:   false,
    resetModal:  { open:false, id:null, username:'', password:'', error:'' },
    keysModal:   { open:false, id:null, username:'', keys:[], newKey:'', warning:'', copied:false },

    async init() {
      const me = await fetch('/api/v1/auth/me').then(r => r.json());
      if (!me.authenticated) { window.location.href = '/login'; return; }
      this.currentUser = me;
      // The tab lives in the URL hash so a link can point at one (the PII
      // round-trip test page's "Back to PII" is /#pii) and so a reload keeps
      // you where you were instead of dropping you on Overview.
      this.applyHash();
      window.addEventListener('hashchange', () => this.applyHash());
      await this.loadAll();
      setInterval(() => this.loadAll(), 15000);
    },

    applyHash() {
      const id = (window.location.hash || '').replace('#', '');
      if (id && this.tabs.some(t => t.id === id)) this.activeTab = id;
      this.resizeCharts();
    },

    selectTab(id) {
      this.activeTab = id;
      // replaceState, not a hash assignment: writing location.hash pushes a
      // history entry per click, so Back would walk the tabs instead of
      // leaving the dashboard.
      history.replaceState(null, '', '#' + id);
      this.resizeCharts();
    },

    resizeCharts() {
      // Chart.js measures the canvas's parent at construction time. Hidden
      // tabs are display:none, so every chart NOT on the tab that happened to
      // be open when the data loaded measured a zero-sized parent and stayed
      // a thumbnail -- the whole Analytics tab rendered as four tiny glyphs.
      // Re-measure once the tab is actually on screen. Two frames: the first
      // lets Alpine apply x-show, the second lets layout settle.
      requestAnimationFrame(() => requestAnimationFrame(() => {
        document.querySelectorAll('canvas').forEach(c => {
          const chart = Chart.getChart(c);
          if (chart) chart.resize();
        });
      }));
    },

    async doLogout() {
      await fetch('/api/v1/auth/logout', { method:'POST' });
      window.location.href = '/login';
    },

    async loadAll() {
      this.loading = true;
      try {
        const tasks = [this.loadAnalytics(), this.loadIncidents(), this.loadPii(), this.loadUrls(), this.loadAgents(), this.loadMachines()];
        if (this.currentUser.role === 'admin') tasks.push(this.loadUsers());
        await Promise.all(tasks);
        this.lastRefresh = new Date().toLocaleTimeString();
      } finally {
        this.loading = false;
      }
    },

    async loadAnalytics() {
      const r = await fetch('/api/v1/analytics');
      this.analytics = await r.json();
      this.stats = [
        { label:'Total Events', value: this.analytics.total  || 0, color:'#6d5ae6' },
        { label:'Blocked',      value: this.analytics.blocks || 0, color:'#dc2626' },
        { label:'Masked',       value: this.analytics.masks  || 0, color:'#ca8a04' },
        { label:'Skipped',      value: this.analytics.skips  || 0, color:'#2563eb' },
      ];
      this.$nextTick(() => this.renderCharts());
    },

    async loadIncidents() {
      const p = new URLSearchParams();
      if (this.incFilter.source)    p.set('source',    this.incFilter.source);
      if (this.incFilter.action)    p.set('action',    this.incFilter.action);
      if (this.incFilter.data_type) p.set('data_type', this.incFilter.data_type);
      p.set('limit', '200');
      const r = await fetch('/api/v1/incidents?' + p);
      this.incidents = await r.json();
    },

    async loadPii() {
      const p = new URLSearchParams();
      if (this.piiFilter.kind)     p.set('kind',     this.piiFilter.kind);
      if (this.piiFilter.username) p.set('username', this.piiFilter.username);
      p.set('limit', '200');
      const r = await fetch('/api/v1/pii/events?' + p);
      const d = await r.json();
      this.piiEvents  = d.events || [];
      this.piiStats   = d.stats  || {};
      this.piiEnabled = !!d.enabled;
    },

    async togglePii() {
      const next = !this.piiEnabled;
      await fetch('/api/v1/pii/toggle', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({ enabled: next }),
      });
      this.piiEnabled = next;
    },

    async loadUrls() {
      const p = new URLSearchParams();
      if (this.urlFilter.action) p.set('action', this.urlFilter.action);
      p.set('limit', '200');
      const [ev, wl] = await Promise.all([
        fetch('/api/v1/urls/events?' + p).then(r => r.json()),
        fetch('/api/v1/urls/whitelist').then(r => r.json()).catch(() => ({})),
      ]);
      this.urlEvents    = ev.events || [];
      this.urlStats     = ev.stats  || {};
      this.urlEnabled   = !!ev.enabled;
      this.urlWhitelist = wl.entries || [];
    },

    async toggleUrl() {
      const next = !this.urlEnabled;
      await fetch('/api/v1/urls/toggle', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({ enabled: next }),
      });
      this.urlEnabled = next;
    },

    async addUrlEntry() {
      if (!this.newUrlEntry.entry.trim()) return;
      await fetch('/api/v1/urls/whitelist', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify(this.newUrlEntry),
      });
      this.newUrlEntry = { entry:'', note:'' };
      await this.loadUrls();
    },

    async deleteUrlEntry(w) {
      if (!confirm(`Remove "${w.entry}" from the whitelist?`)) return;
      await fetch(`/api/v1/urls/whitelist/${w.id}`, { method:'DELETE' });
      await this.loadUrls();
    },

    urlActionClass(a) {
      return { allow:'badge-allow', ask:'badge-mask', proceed:'badge-skip', stop:'badge-block' }[a] || 'badge-let-go';
    },
    urlActionLabel(a) {
      return { allow:'allowed', ask:'prompted', proceed:'proceeded', stop:'stopped' }[a] || a;
    },

    async loadAgents() {
      const r = await fetch('/api/v1/agents');
      this.agents = await r.json();
    },

    async loadMachines() {
      const r = await fetch('/api/v1/machines');
      this.machines = await r.json();
    },

    async openKeys(u) {
      // Metadata only: the server has no plaintext to return for an existing
      // key, so this lists prefix/status/dates and offers to mint a new one.
      this.keysModal = { open:true, id:u.id, username:u.username,
                         keys:[], newKey:'', warning:'', copied:false };
      const r = await fetch(`/api/v1/users/${u.id}/api-keys`).then(r => r.json()).catch(() => ({}));
      this.keysModal.keys = r.keys || [];
    },

    async issueKey() {
      if (!confirm(`Issue a new API key for ${this.keysModal.username}?\n\n`
                 + `Their current key is revoked immediately — anything still using it stops working.`)) return;
      const r = await fetch(`/api/v1/users/${this.keysModal.id}/api-key`, { method:'POST' })
                      .then(r => r.json()).catch(() => ({}));
      if (!r.ok) { alert(r.error || 'Could not issue a key'); return; }
      this.keysModal.newKey  = r.api_key;   // shown once; never retrievable again
      this.keysModal.warning = r.warning || '';
      this.keysModal.copied  = false;
      const h = await fetch(`/api/v1/users/${this.keysModal.id}/api-keys`).then(r => r.json()).catch(() => ({}));
      this.keysModal.keys = h.keys || [];
      this.loadUsers();
    },

    async revokeKey(k) {
      // Keeps the row: the history still shows the key existed and when it was
      // last used. Use Delete when you want it gone from the history too.
      if (!confirm(`Revoke key ${k.key_prefix}…?\n\n`
                 + `Anything still using it stops working immediately.`)) return;
      const r = await fetch(`/api/v1/users/${this.keysModal.id}/api-keys/${k.id}/revoke`,
                            { method:'POST' }).then(r => r.json()).catch(() => ({}));
      if (!r.ok) { alert(r.error || 'Could not revoke the key'); return; }
      this.keysModal.keys = r.keys || [];
      this.loadUsers();
    },

    async deleteKey(k) {
      const extra = k.status === 'active'
        ? 'This key is ACTIVE — deleting it stops it working immediately.\n\n' : '';
      if (!confirm(`${extra}Delete key ${k.key_prefix}… permanently?\n\n`
                 + `The row is removed, so it disappears from this history.`)) return;
      const r = await fetch(`/api/v1/users/${this.keysModal.id}/api-keys/${k.id}`,
                            { method:'DELETE' }).then(r => r.json()).catch(() => ({}));
      if (!r.ok) { alert(r.error || 'Could not delete the key'); return; }
      this.keysModal.keys = r.keys || [];
      this.loadUsers();
    },

    async purgeKeys() {
      const n = this.keysModal.keys.filter(k => k.status !== 'active').length;
      if (!confirm(`Delete ${n} revoked/expired key row(s) for ${this.keysModal.username}?\n\n`
                 + `They authenticate nothing already; this only clears the history. `
                 + `The active key is untouched.`)) return;
      const r = await fetch(`/api/v1/users/${this.keysModal.id}/api-keys`,
                            { method:'DELETE' }).then(r => r.json()).catch(() => ({}));
      if (!r.ok) { alert(r.error || 'Could not delete the keys'); return; }
      this.keysModal.keys = r.keys || [];
    },

    async copyKey() {
      try {
        await navigator.clipboard.writeText(this.keysModal.newKey);
      } catch (e) {
        // clipboard API needs a secure context; fall back to selecting the input
        this.$refs.newKeyInput.select();
        document.execCommand('copy');
      }
      this.keysModal.copied = true;
      setTimeout(() => { this.keysModal.copied = false; }, 2000);
    },

    async loadUsers() {
      const r = await fetch('/api/v1/users');
      const d = await r.json();
      if (Array.isArray(d)) this.users = d;
      const e = await fetch('/api/v1/users/enablement').then(r => r.json()).catch(() => null);
      if (e && typeof e.global === 'boolean') this.globalEnabled = e.global;
    },

    fmtEpoch(sec) {
      if (!sec) return '—';
      return new Date(sec * 1000).toLocaleDateString(undefined, { year:'numeric', month:'short', day:'numeric' });
    },

    async toggleGlobal() {
      const next = !this.globalEnabled;
      await fetch('/api/v1/users/enablement', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({ scope:'global', enabled: next }),
      });
      this.globalEnabled = next;
    },

    async toggleUserGuardian(u) {
      const next = !u.guardian_enabled;
      await fetch('/api/v1/users/enablement', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({ scope: u.username, enabled: next }),
      });
      await this.loadUsers();
    },

    // ── User management ───────────────────────────────────────────────────

    async createUser() {
      this.userMsg = '';
      const r = await fetch('/api/v1/users', {
        method: 'POST',
        headers: {'Content-Type':'application/json'},
        body: JSON.stringify(this.newUser),
      });
      const d = await r.json();
      this.userMsgOk = d.ok;
      this.userMsg = d.ok ? `User "${this.newUser.username}" created.` : (d.error || 'Failed');
      if (d.ok) { this.newUser = {username:'', password:'', role:'viewer'}; await this.loadUsers(); }
    },

    async toggleActive(u) {
      await fetch(`/api/v1/users/${u.id}`, {
        method: 'PUT',
        headers: {'Content-Type':'application/json'},
        body: JSON.stringify({ is_active: !u.is_active }),
      });
      await this.loadUsers();
    },

    async toggleRole(u) {
      await fetch(`/api/v1/users/${u.id}`, {
        method: 'PUT',
        headers: {'Content-Type':'application/json'},
        body: JSON.stringify({ role: u.role === 'admin' ? 'viewer' : 'admin' }),
      });
      await this.loadUsers();
    },

    resetPassword(u) {
      this.resetModal = { open:true, id:u.id, username:u.username, password:'', error:'' };
    },

    async confirmReset() {
      if (this.resetModal.password.length < 8) {
        this.resetModal.error = 'Minimum 8 characters'; return;
      }
      const r = await fetch(`/api/v1/users/${this.resetModal.id}`, {
        method: 'PUT',
        headers: {'Content-Type':'application/json'},
        body: JSON.stringify({ password: this.resetModal.password }),
      });
      const d = await r.json();
      if (!d.ok) { this.resetModal.error = d.error || 'Failed'; return; }
      this.resetModal.open = false;
      await this.loadUsers();
    },

    async deleteUser(u) {
      if (!confirm(`Delete user "${u.username}"? This cannot be undone.`)) return;
      await fetch(`/api/v1/users/${u.id}`, { method: 'DELETE' });
      await this.loadUsers();
    },

    // ── Charts ────────────────────────────────────────────────────────────

    renderCharts() {
      const a = this.analytics;
      if (!a.by_day) return;
      makeChart('chartDay', 'bar',
        a.by_day.map(d => d.date.slice(5)),
        a.by_day.map(d => d.count),
        { dataset:{ backgroundColor:'#c7d2fe', borderColor:'#6d5ae6', borderWidth:1 } }
      );
      makeChart('chartType', 'bar',
        a.by_type.map(d => d.label),
        a.by_type.map(d => d.count)
      );
      makeChart('chartSource', 'bar',
        a.by_source.map(d => d.label),
        a.by_source.map(d => d.count),
        { dataset:{ backgroundColor:'#bfdbfe', borderColor:'#2563eb', borderWidth:1 } }
      );
      makeChart('chartAction', 'bar',
        a.by_action.map(d => d.label),
        a.by_action.map(d => d.count),
        { dataset:{ backgroundColor:'#e9d5ff', borderColor:'#7c3aed', borderWidth:1 } }
      );
      makeChart('chartTypeDonut', 'doughnut',
        a.by_type.map(d => d.label),
        a.by_type.map(d => d.count)
      );
      makeChart('chartActionDonut', 'doughnut',
        a.by_action.map(d => d.label),
        a.by_action.map(d => d.count)
      );
      makeChart('chartDayLine', 'line',
        a.by_day.map(d => d.date.slice(5)),
        a.by_day.map(d => d.count),
        { dataset:{ backgroundColor:'rgba(99,102,241,0.1)', borderColor:'#6d5ae6' } }
      );
      if (a.by_hook) {
        makeChart('chartHook', 'bar',
          a.by_hook.map(d => d.label),
          a.by_hook.map(d => d.count),
          { dataset:{ backgroundColor:'#bbf7d0', borderColor:'#059669', borderWidth:1 } }
        );
      }
    },

    fmtTime(ts) {
      if (!ts) return '—';
      try { return new Date(ts).toLocaleString(); } catch { return ts; }
    },
    fmtSource(s) { return SOURCE_DISPLAY[s] || s || '—'; },
    actionClass(a) { return ACTION_CLASSES[a] || 'badge-allow'; },
    agentColor(id) {
      const m = { claude_code:'background:#e0e7ff;color:#6d5ae6;', cursor:'background:#dcfce7;color:#16a34a;', codex:'background:#fee2e2;color:#dc2626;', codex_cli:'background:#fee2e2;color:#dc2626;' };
      return m[id] || 'background:#f3f4f6;color:#4b5563;';
    },
    agentIcon(id) {
      const m = { claude_code:'CC', cursor:'CR', codex:'CX', codex_cli:'CX' };
      return m[id] || id.slice(0,2).toUpperCase();
    },
    isRecent(ts) {
      return ts && (Date.now() - new Date(ts).getTime()) < 5 * 60 * 1000;
    },
  };
}
