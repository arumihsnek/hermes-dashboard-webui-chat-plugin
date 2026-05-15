#!/usr/bin/env bash
# install.sh — Instala el plugin hermes-chat en Hermes Dashboard
# Uso: bash install.sh [--dry-run]

set -euo pipefail
DRY_RUN="${1:-}"
if [ "$DRY_RUN" = "--dry-run" ]; then DRY=true; else DRY=false; fi

HERMES_AGENT="$HOME/.hermes/hermes-agent"
PLUGIN_DIR="$HOME/.hermes/plugins/hermes-chat/dashboard"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PLUGIN_SRC="$SCRIPT_DIR/plugin"

info()  { echo -e "\\033[1;34m•\\033[0m" "$@"; }
ok()    { echo -e "\\033[1;32m✓\\033[0m" "$@"; }
skip()  { echo -e "\\033[1;33m−\\033[0m" "$@"; }
err()   { echo -e "\\033[1;31m✗\\033[0m" "$@" >&2; }
run()   { if $DRY; then echo -e "  \\033[2m(dry-run) $*\\033[0m"; else "$@"; fi; }

# ─── 1. Proxy /webui/ en web_server.py ──────────────────────────────
info "Patching web_server.py (proxy /webui/)…"
WS="$HERMES_AGENT/hermes_cli/web_server.py"

# Claves CSS que debemos garantizar en el proxy
PROXY_REQUIRED_CSS=(
  "nav.rail { display: none !important; }"
  "body { padding-top: 0 !important; }"
)

ensure_proxy_css() {
  local inserted=0
  for rule in "${PROXY_REQUIRED_CSS[@]}"; do
    if grep -Fq "$rule" "$WS" 2>/dev/null; then
      skip "CSS rule already present: ${rule%% *}"
    else
      # Insertar dentro del bloque _WEBUI_EMBED_STYLE, antes de </style>
      run sed -i "/^_WEBUI_EMBED_STYLE/a\\\\$rule" "$WS"
      ok "added CSS: ${rule%% *}"
      inserted=1
    fi
  done
  return $inserted
}

if grep -q "proxy_webui" "$WS" 2>/dev/null; then
  skip "proxy /webui/ already present — ensuring CSS rules"
  ensure_proxy_css
else
  # Add import httpx
  if grep -q "^import httpx" "$WS" 2>/dev/null; then
    skip "httpx already imported"
  else
    run sed -i '/^import yaml$/a import httpx' "$WS"
    ok "added import httpx"
  fi

  # Find where to inject (before mount_spa(app))
  LINE=$(grep -n "^mount_spa(app)" "$WS" | head -1 | cut -d: -f1)
  if [ -z "$LINE" ]; then
    err "Could not find mount_spa(app) in $WS"
    exit 1
  fi

  run sed -i "$((LINE-1))r /dev/stdin" "$WS" <<'PATCH'

# ── WebUI proxy: same-origin embed ─────────────────────────────────
_WEBUI_TARGET = "http://localhost:8787"
_STRIPPED_HEADERS = frozenset({
    "transfer-encoding", "content-encoding", "content-length",
    "x-frame-options", "content-security-policy",
})

_WEBUI_EMBED_STYLE = """<style>
nav.rail { display: none !important; }
body { padding-top: 0 !important; }
</style>"""

@app.api_route("/webui/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"])
async def proxy_webui(path: str, request: Request):
    target_url = f"{_WEBUI_TARGET}/{path}" if path else _WEBUI_TARGET
    if request.url.query:
        target_url += f"?{request.url.query}"
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.request(
                method=request.method,
                url=target_url,
                headers={k: v for k, v in request.headers.items()
                         if k.lower() not in ("host", "content-length", "origin", "referer")},
                content=await request.body(),
                follow_redirects=True,
            )
    except Exception as exc:
        _log.warning("WebUI proxy error: %s", exc)
        return HTMLResponse(
            "<h2>WebUI no disponible</h2>"
            "<p>Inicia el WebUI con: <code>cd ~/.hermes/hermes-webui && python3 -m hermes_webui</code></p>",
            status_code=502,
        )
    content = resp.content
    ct = (resp.headers.get("content-type") or "").lower()
    if "text/html" in ct:
        text = content.decode("utf-8", errors="replace")
        text = text.replace("</head>", f"{_WEBUI_EMBED_STYLE}</head>")
        content = text.encode("utf-8")
    return Response(
        content=content,
        status_code=resp.status_code,
        headers={k: v for k, v in resp.headers.items()
                 if k.lower() not in _STRIPPED_HEADERS},
    )

PATCH
  ok "proxy /webui/ patched"
  ensure_proxy_css
fi

# ─── 2. Stub para plugin example (evita 404 en consola) ──────────
info "Fixing example plugin stub…"
EXAMPLE_DIST="$HERMES_AGENT/plugins/example-dashboard/dashboard/dist"
if [ -f "$EXAMPLE_DIST/index.js" ]; then
  skip "example stub already exists"
else
  run mkdir -p "$EXAMPLE_DIST"
  run cat > "$EXAMPLE_DIST/index.js" << 'STUB'
(function(){'use strict';var PLUGINS=window.__HERMES_PLUGINS__;if(PLUGINS)PLUGINS.register('example',function(){return null;});})();
STUB
  ok "example stub created"
fi

# ─── 3. httpx dependency ───────────────────────────────────────────
info "Checking httpx…"
if python3 -c "import httpx" 2>/dev/null; then
  skip "httpx already installed"
else
  run "$HERMES_AGENT/venv/bin/pip3" install httpx
  ok "httpx installed"
fi

# ─── 4. Instalar plugin ────────────────────────────────────────────
info "Installing plugin files…"
if [ -d "$PLUGIN_DIR" ]; then
  skip "plugin dir already exists at $PLUGIN_DIR"
else
  run mkdir -p "$PLUGIN_DIR/dist"
  run cp "$PLUGIN_SRC/manifest.json" "$PLUGIN_DIR/"
  run cp "$PLUGIN_SRC/plugin_api.py" "$PLUGIN_DIR/"
  run cp "$PLUGIN_SRC/dist/index.js" "$PLUGIN_DIR/dist/"
  run cp "$PLUGIN_SRC/dist/style.css" "$PLUGIN_DIR/dist/"
  ok "plugin installed"
fi

# ─── 5. Rescan plugins ─────────────────────────────────────────────
info "Rescanning dashboard plugins…"
if $DRY; then
  skip "rescan (dry-run)"
else
  sleep 2
  curl -s -X POST http://localhost:9119/api/dashboard/plugins/rescan \
    && ok "plugins rescanned" \
    || err "could not rescan — is dashboard running?"
fi

# ─── Done ──────────────────────────────────────────────────────────
echo ""
ok "Instalación completa. Abre http://localhost:9119/hermes-chat"
