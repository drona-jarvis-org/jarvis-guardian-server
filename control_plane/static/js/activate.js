// Extracted from templates/activate.html so the page needs no inline script.
// The Content-Security-Policy deliberately omits 'unsafe-inline':
// a console that renders an organisation's incident history is
// exactly the page where an injected <script> must not run.

  const r = __RESULT__;
  const host = document.getElementById('host'), who = document.getElementById('who');
  if (r && r.ok) {
    host.textContent = r.hostname || 'this machine';
    who.textContent = r.username || '';
    if (r.already) {
      document.getElementById('title').textContent = 'Already activated';
      document.getElementById('msg').textContent = 'This machine was already signed in. You can close this tab.';
    }
  } else {
    document.getElementById('icon').style.background = 'linear-gradient(135deg,#f97066,#dc2626)';
    document.getElementById('icon').innerHTML = '<svg class="w-9 h-9 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/></svg>';
    document.getElementById('title').textContent = 'Activation failed';
    document.getElementById('msg').textContent = (r && r.error) || 'This activation link is invalid or expired. Start sign-in again from the app.';
    host.parentElement.style.display = 'none';
  }
