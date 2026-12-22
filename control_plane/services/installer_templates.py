"""
Self-contained setup scripts, generated per request with the server URL
injected. A machine that downloads from https://X gets a client already pointed
at X. The script pulls the binary from
the same server, installs the IDE hooks + the tray widget, and kicks off the
browser login that fetches the api_key — no paste.
"""
from __future__ import annotations


def macos_setup(server_url: str) -> str:
    return _UNIX.replace("{{SERVER_URL}}", server_url).replace("{{OS}}", "macos")


def linux_setup(server_url: str) -> str:
    return _UNIX.replace("{{SERVER_URL}}", server_url).replace("{{OS}}", "linux")


def windows_setup(server_url: str) -> str:
    return _WINDOWS.replace("{{SERVER_URL}}", server_url)


def macos_uninstall() -> str:
    return _UNIX_UNINSTALL


# ── macOS / Linux setup (bash; also runnable as a double-clickable .command) ──
_UNIX = r"""#!/bin/bash
# Jarvis Guardian — setup. The server URL is baked in below.
set -e
SERVER_URL="{{SERVER_URL}}"
OSN="{{OS}}"
INSTALL_DIR="$HOME/.local/bin"
BIN="$INSTALL_DIR/jarvis-guardian"

echo ""
echo "  Jarvis Guardian — installing"
echo "  Server: $SERVER_URL"
echo ""

mkdir -p "$INSTALL_DIR"
echo "  Downloading client..."
if ! curl -fsSL "$SERVER_URL/download/bin/$OSN" -o "$BIN"; then
  echo "  ERROR: could not download the client from $SERVER_URL/download/bin/$OSN"
  exit 1
fi
chmod +x "$BIN"
xattr -c "$BIN" 2>/dev/null || true

# Ensure ~/.local/bin is on PATH for future shells
for rc in "$HOME/.zshrc" "$HOME/.bashrc" "$HOME/.profile"; do
  [ -e "$rc" ] || continue
  grep -q '.local/bin' "$rc" 2>/dev/null || printf '\n# Jarvis Guardian\nexport PATH="$HOME/.local/bin:$PATH"\n' >> "$rc"
done

# Bake the server URL BEFORE login so it survives a skip
"$BIN" --set-server "$SERVER_URL" || true
# Install IDE hooks (Claude Code / Cursor / Codex) and the tray widget
"$BIN" --guard || true
"$BIN" --install-tray || true

echo ""
echo "  Opening your browser to sign in and fetch your key..."
"$BIN" --login --server-url "$SERVER_URL" || {
  echo ""
  echo "  Login was skipped. You can sign in any time:"
  echo "     - click the Jarvis tray/menu-bar icon  ->  Sign in, or"
  echo "     - run:  jarvis-guardian --login"
}

echo ""
echo "  Installed. Restart your IDE(s) to load the hooks."
echo "  To remove Jarvis Guardian later:  jarvis-guardian --uninstall"
echo ""
"""

# ── macOS / Linux uninstall ──────────────────────────────────────────────────
_UNIX_UNINSTALL = r"""#!/bin/bash
# Jarvis Guardian — uninstall. Disabling Guardian = removing it.
set -e
BIN="$(command -v jarvis-guardian 2>/dev/null || echo "$HOME/.local/bin/jarvis-guardian")"
echo "Removing Jarvis Guardian..."
if [ -x "$BIN" ]; then
  "$BIN" --uninstall-tray 2>/dev/null || true
  "$BIN" --unguard 2>/dev/null || true
  "$BIN" --uninstall-watcher 2>/dev/null || true
fi
rm -f "$HOME/.local/bin/jarvis-guardian" /usr/local/bin/jarvis-guardian /opt/homebrew/bin/jarvis-guardian 2>/dev/null || true
rm -rf "$HOME/.jarvis_guardian" 2>/dev/null || true
echo "Jarvis Guardian removed. Restart your IDE(s)."
"""

# ── Windows setup (PowerShell) ───────────────────────────────────────────────
_WINDOWS = r"""# Jarvis Guardian - setup. The server URL is baked in below.
$ErrorActionPreference = "Stop"
$ServerUrl = "{{SERVER_URL}}"
$InstallDir = Join-Path $env:LOCALAPPDATA "JarvisGuardian"
$Bin = Join-Path $InstallDir "jarvis-guardian.exe"

Write-Host ""
Write-Host "  Jarvis Guardian - installing"
Write-Host "  Server: $ServerUrl"
Write-Host ""

New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
Write-Host "  Downloading client..."
Invoke-WebRequest -Uri "$ServerUrl/download/bin/windows" -OutFile $Bin

# Add install dir to the user PATH
$userPath = [Environment]::GetEnvironmentVariable("PATH", "User")
if ($userPath -notlike "*$InstallDir*") {
  [Environment]::SetEnvironmentVariable("PATH", "$InstallDir;$userPath", "User")
  $env:PATH = "$InstallDir;$env:PATH"
}

& $Bin --set-server "$ServerUrl"
& $Bin --guard
& $Bin --install-tray

Write-Host ""
Write-Host "  Opening your browser to sign in and fetch your key..."
try { & $Bin --login --server-url "$ServerUrl" } catch {
  Write-Host ""
  Write-Host "  Login was skipped. Sign in any time from the tray icon, or run: jarvis-guardian --login"
}

Write-Host ""
Write-Host "  Installed. Restart your IDE(s) to load the hooks."
Write-Host "  To remove Jarvis Guardian later, run the uninstaller in $InstallDir."
Write-Host ""
"""
