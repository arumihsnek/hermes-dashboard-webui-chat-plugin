#!/usr/bin/env bash
# uninstall.sh — Desinstala el plugin hermes-chat del Hermes Dashboard
# Uso: bash uninstall.sh [--dry-run]

set -euo pipefail
DRY_RUN="${1:-}"
if [ "$DRY_RUN" = "--dry-run" ]; then DRY=true; else DRY=false; fi

HERMES_AGENT="$HOME/.hermes/hermes-agent"
PLUGIN_DIR="$HOME/.hermes/plugins/hermes-chat"

info()  { echo -e "\\033[1;34m•\\033[0m" "$@"; }
ok()    { echo -e "\\033[1;32m✓\\033[0m" "$@"; }
skip()  { echo -e "\\033[1;33m−\\033[0m" "$@"; }
warn()  { echo -e "\\033[1;33m!\\033[0m" "$@" >&2; }
run()   { if $DRY; then echo -e "  \\033[2m(dry-run) $*\\033[0m"; else "$@"; fi; }

# ─── 1. Quitar proxy /webui/ de web_server.py ───────────────────────
info "Removing /webui/ proxy from web_server.py…"
WS="$HERMES_AGENT/hermes_cli/web_server.py"
if grep -q "proxy_webui" "$WS" 2>/dev/null; then
  # Remove proxy block: from '# ── WebUI proxy' to the line before 'mount_spa(app)'
  run python3 -c "
ws = '$WS'
with open(ws) as f: c = f.read()
import re
# Remove the WebUI proxy block (from '# ── WebUI proxy' to blank line before mount_spa)
c = re.sub(r'\\n# ── WebUI proxy.*?\\n(?=\\n?mount_spa\\(app\\))', '', c, flags=re.DOTALL)
# Also remove 'import httpx' at top level (before any function def)
c = re.sub(r'^import httpx\\n', '', c, flags=re.MULTILINE)
with open(ws, 'w') as f: f.write(c)
print('proxy removed')
"
  ok "proxy /webui/ removed"
else
  skip "proxy /webui/ not present"
fi

# Remove import httpx if it was only used by the proxy
if grep -q "^import httpx" "$WS" 2>/dev/null; then
  # Only remove if httpx isn't used elsewhere in the file
  if grep -c "httpx" "$WS" | grep -q "^1$"; then
    run sed -i '/^import httpx$/d' "$WS"
    ok "removed unused import httpx"
  else
    skip "import httpx still used elsewhere, keeping it"
  fi
else
  skip "import httpx not present"
fi

# ─── 2. Limpiar stub del plugin example bundled ────────────────────
info "Removing example plugin stub…"
EXAMPLE_DIST="$HERMES_AGENT/plugins/example-dashboard/dashboard/dist"
if [ -f "$EXAMPLE_DIST/index.js" ]; then
  run rm -f "$EXAMPLE_DIST/index.js"
  run rmdir "$EXAMPLE_DIST" 2>/dev/null || true
  ok "example stub removed"
else
  skip "example stub not present"
fi

# ─── 3. Eliminar plugin files ──────────────────────────────────────
info "Removing plugin files…"
if [ -d "$PLUGIN_DIR" ]; then
  run rm -rf "$PLUGIN_DIR"
  ok "plugin files removed from $PLUGIN_DIR"
else
  skip "plugin dir not found at $PLUGIN_DIR"
fi

# ─── 4. (Opcional) Limpiar httpx si ya no lo necesita nadie ────────
# Lo dejamos instalado por si otros plugins lo usan.

# ─── 5. Rescan plugins ─────────────────────────────────────────────
info "Rescanning dashboard plugins…"
if $DRY; then
  skip "rescan (dry-run)"
else
  sleep 2
  curl -s -X POST http://localhost:9119/api/dashboard/plugins/rescan \
    && ok "plugins rescanned" \
    || warn "could not rescan — is dashboard running?"
fi

# ─── 6. Sugerir reinicio ───────────────────────────────────────────
echo ""
ok "Desinstalación completa."
echo ""
echo "Para que los cambios surtan efecto, reinicia el dashboard:"
echo "  pkill -f 'hermes dashboard'"
echo "  hermes dashboard --no-open"
echo ""
echo "(o simplemente cierra y vuelve a abrir el dashboard)"
