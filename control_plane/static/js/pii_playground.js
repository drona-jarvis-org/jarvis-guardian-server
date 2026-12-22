// Extracted from templates/pii_playground.html so the page needs no inline script.
// The Content-Security-Policy deliberately omits 'unsafe-inline':
// a console that renders an organisation's incident history is
// exactly the page where an injected <script> must not run.

function playground() {
  return {
    text: '', submitted: '', result: null, error: '', busy: false,
    username: '', enabled: null, elapsed: 0, _timer: null,

    SAMPLE: [
      'Customer: Ravindra Kulkarni',
      'Email: ravindra.k@example.com    Mobile: +91 98005 90185',
      'PAN AAAPZ1234C    Aadhaar 3456 7890 9012    Date of Birth: 15/08/1988',
      'Card 4111 1111 1111 1111  exp 09/2029  CVV 481',
      'A/c No 50100294837162, IFSC HDFC0001234, UPI ravindra@okhdfcbank',
      'Address: 742 Evergreen Terrace, Springfield, PIN Code 400050',
    ].join('\n'),

    get totalRestored() {
      const r = this.result && this.result.deanonymise.restored || {};
      return Object.values(r).reduce((a, b) => a + b, 0);
    },
    get elapsedLabel() {
      return this.elapsed < 1 ? 'Running…' : `Running… ${this.elapsed}s`;
    },

    async init() {
      const me = await fetch('/api/v1/auth/me').then(r => r.json()).catch(() => ({}));
      this.username = me.username || '';
      const p = await fetch('/api/v1/pii/events?limit=1').then(r => r.json()).catch(() => ({}));
      if (typeof p.enabled === 'boolean') this.enabled = p.enabled;
    },

    loadFile(ev) {
      const f = ev.target.files && ev.target.files[0];
      if (!f) return;
      const reader = new FileReader();
      reader.onload = () => { this.text = String(reader.result || ''); this.result = null; this.error = ''; };
      reader.onerror = () => { this.error = 'Could not read that file.'; };
      reader.readAsText(f);
      ev.target.value = '';   // so picking the same file again re-fires change
    },

    async run() {
      this.busy = true; this.error = ''; this.result = null;
      this.submitted = this.text;
      this.elapsed = 0;
      this._timer = setInterval(() => { this.elapsed += 1; }, 1000);
      try {
        // No client-side timeout: a cold guard server plus a slow model can
        // take minutes on a long document, and aborting here would report a
        // failure that did not happen. The elapsed counter is what tells you
        // it is still working.
        const r = await fetch('/api/v1/pii/playground', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text: this.text, source: 'playground' }),
        });
        if (r.status === 401) { window.location = '/login?next=/pii-playground'; return; }
        const d = await r.json();
        if (!d.ok) { this.error = d.error || d.detail || 'The request failed.'; return; }
        this.result = d;
        if (typeof d.enabled === 'boolean') this.enabled = d.enabled;
      } catch (e) {
        this.error = 'Could not reach the server: ' + e;
      } finally {
        clearInterval(this._timer);
        this.busy = false;
      }
    },
  };
}
