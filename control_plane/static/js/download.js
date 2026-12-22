// Extracted from templates/download.html so the page needs no inline script.
// The Content-Security-Policy deliberately omits 'unsafe-inline':
// a console that renders an organisation's incident history is
// exactly the page where an injected <script> must not run.

function dl(){ return {
  server: window.location.origin,
  oses: [
    {id:'macos', name:'macOS', short:'macOS', icon:'', avail:false, installer:false, pkgext:'.pkg', version:'', size:'',
      run:'Double-click JarvisGuardian.pkg and follow the installer.'},
    {id:'windows', name:'Windows', short:'Windows', icon:'⊞', avail:false, installer:false, pkgext:'.msi', version:'', size:'',
      run:'Right-click install-jarvis-guardian.ps1  ->  Run with PowerShell'},
    {id:'linux', name:'Linux', short:'Linux', icon:'🐧', avail:false, installer:false, pkgext:'', version:'', size:'',
      run:'bash ~/Downloads/install-jarvis-guardian.sh'},
  ],
  fmtSize(b){ if(!b) return ''; const m=b/1048576; return m>=1?m.toFixed(1)+' MB':(b/1024).toFixed(0)+' KB'; },
  async init(){
    try{
      const d = await fetch('/download/manifest').then(r=>r.json());
      const inst = d.installers||{};
      this.oses.forEach(o=>{ const e=inst[o.id]; if(e){
        o.avail=true; o.version=e.version; o.size=this.fmtSize(e.size); o.installer=!!e.has_installer;
        if(o.installer && o.id==='macos') o.run='Double-click JarvisGuardian.pkg and follow the installer.';
        else if(o.id==='macos') o.run='Double-click install-jarvis-guardian.command (or: bash ~/Downloads/install-jarvis-guardian.command)';
      }});
    }catch(e){}
  },
}; }
