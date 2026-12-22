// Extracted from templates/login.html so the page needs no inline script.
// The Content-Security-Policy deliberately omits 'unsafe-inline':
// a console that renders an organisation's incident history is
// exactly the page where an injected <script> must not run.

function _nextDest() {
  try {
    const n = new URLSearchParams(window.location.search).get('next');
    if (n && n.startsWith('/')) return n;
  } catch (e) {}
  return '/';
}
function loginApp() {
  return {
    username: '',
    password: '',
    error: '',
    loading: false,
    mustChange: false,
    cpCurrent: '',
    cpNew: '',
    cpConfirm: '',

    async doLogin() {
      this.error = '';
      this.loading = true;
      try {
        const r = await fetch('/api/v1/auth/login', {
          method: 'POST',
          headers: {'Content-Type':'application/json'},
          body: JSON.stringify({username: this.username, password: this.password}),
        });
        const d = await r.json();
        if (!d.ok) { this.error = d.error || 'Login failed'; return; }
        if (d.must_change_password) {
          this.mustChange = true;
          this.cpCurrent = this.password;
          return;
        }
        window.location.href = _nextDest();
      } catch(e) {
        this.error = 'Server unreachable';
      } finally {
        this.loading = false;
      }
    },

    async doChangePassword() {
      this.error = '';
      if (this.cpNew !== this.cpConfirm) { this.error = 'Passwords do not match'; return; }
      this.loading = true;
      try {
        const r = await fetch('/api/v1/auth/change-password', {
          method: 'POST',
          headers: {'Content-Type':'application/json'},
          body: JSON.stringify({current_password: this.cpCurrent, new_password: this.cpNew}),
        });
        const d = await r.json();
        if (!d.ok) { this.error = d.error || 'Failed'; return; }
        window.location.href = _nextDest();
      } catch(e) {
        this.error = 'Server unreachable';
      } finally {
        this.loading = false;
      }
    },
  };
}
