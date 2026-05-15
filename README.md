# Hermes Dashboard — Chat Plugin

> **hermes-chat** — Embed [Hermes WebUI](https://github.com/nousresearch/hermes-webui) as a native tab in the [Hermes Dashboard](https://github.com/nousresearch/hermes-agent).

![version](https://img.shields.io/badge/version-1.0.0-blue)
![license](https://img.shields.io/badge/license-MIT-green)
![hermes-agent](https://img.shields.io/badge/hermes--agent-%3E%3D0.13.0-8A2BE2)

---

## 📋 Overview

This plugin adds a **Chat** tab to the Hermes Dashboard that loads Hermes WebUI inside a **same-origin iframe**. All chat functionality — sessions, messages, streaming, composer — works exactly as in the standalone WebUI, but integrated as a native dashboard tab.

**Key differences from standalone WebUI:**
- No duplicate navigation (dashboard already has its own)
- Dynamic theme: inherits colors from the active dashboard theme
- Floating `>` / `<` button to toggle the session sidebar
- Swipe gesture from the left edge to open/close sidebar on mobile
- Touch overlay to close sidebar by tapping outside

## 🏗 Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                    Hermes Dashboard (localhost:9119)              │
│                                                                   │
│  ┌─────────────────────┐    ┌──────────────────────────────────┐ │
│  │  web_server.py      │    │  Plugin: hermes-chat              │ │
│  │  ─────────────────  │    │  ├─ dist/index.js (React IIFE)   │ │
│  │  /webui/{path} ─────┼────┼─▶│  ├─ dist/style.css             │ │
│  │  (proxy → localhost  │    │  └─ plugin_api.py (FastAPI)     │ │
│  │   :8787)            │    └──────────────────────────────────┘ │
│  └─────────────────────┘                                         │
│                                                                   │
│  ┌─────────────────────────────────────────────────────────────┐ │
│  │  iframe (same-origin) → /webui/                              │ │
│  │  ┌───────────────────────────────────────────────────────┐  │ │
│  │  │  Hermes WebUI (localhost:8787 via proxy)               │  │ │
│  │  │  ├─ aside.sidebar (sessions, collapsible)             │  │ │
│  │  │  ├─ main (messages + composer)                        │  │ │
│  │  │  └─ .mobile-overlay (touch to close)                  │  │ │
│  │  └───────────────────────────────────────────────────────┘  │ │
│  └─────────────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────┘
```

**Data flow:**
1. User opens `/hermes-chat` tab
2. Plugin renders iframe → `/webui/`
3. Dashboard proxy (`web_server.py`) forwards to `localhost:8787`
4. Proxy injects minimal CSS (hide rail, body padding)
5. Plugin `index.js` injects into iframe (same-origin):
   - `<style>` — sidebar-nav hiding, mobile overlay, panel adjustments
   - `<script>` — `forceTheme()` inherits CSS vars from dashboard
6. Plugin monitors sidebar state via MutationObserver
7. Floating `>` / `<` button positions dynamically
8. Touch swipe opens/closes sidebar as flyout overlay

## 📦 Requirements

| Requirement | Version | Notes |
|-------------|---------|-------|
| [Hermes Agent](https://github.com/nousresearch/hermes-agent) | ≥ v0.13.0 | Dashboard running on `:9119` |
| [Hermes WebUI](https://github.com/nousresearch/hermes-webui) | any | Running on `localhost:8787` |
| Python | ≥ 3.10 | For proxy and plugin API |
| httpx | ≥ 0.27 | For `/webui/` proxy |

## 🚀 Installation

```bash
git clone https://github.com/YOUR_USER/hermes-dashboard-webui-chat-plugin.git
cd hermes-dashboard-webui-chat-plugin
bash install.sh
```

The script:
1. Patches `hermes_cli/web_server.py` — adds `/webui/` proxy + `import httpx`
2. Installs `httpx` if missing
3. Creates plugin example stub (prevents 404 in console)
4. Copies plugin to `~/.hermes/plugins/hermes-chat/dashboard/`
5. Rescans plugins via API

After install, restart the dashboard:

```bash
pkill -f 'hermes dashboard'
hermes dashboard --no-open
```

## 🗑 Uninstallation

```bash
cd hermes-dashboard-webui-chat-plugin
bash uninstall.sh
```

The script:
1. Removes `/webui/` proxy from `web_server.py`
2. Removes `import httpx` (only if unused)
3. Removes plugin example stub
4. Removes plugin files
5. Rescans plugins

After uninstall, restart the dashboard:

```bash
pkill -f 'hermes dashboard'
hermes dashboard --no-open
```

## 🎮 Usage

| Action | Desktop | Mobile / PWA |
|--------|---------|-------------|
| View session sidebar | Visible by default | Hidden, tap `>` |
| Hide sidebar | `Cmd+B` or active rail tab | — |
| Open sidebar (flyout) | `>` button (sidebar collapsed) | `>` button or swipe → |
| Close sidebar (flyout) | `<` button | `<` button, swipe ←, or tap outside |
| Change dashboard theme | Theme selector | Auto-reflects in iframe |

### Swipe gestures (mobile)

| Gesture | Action |
|---------|--------|
| ➡️ Swipe right from 20-80px zone | Open sidebar flyout |
| ⬅️ Swipe left (with flyout open) | Close sidebar |
| 👆 Tap outside sidebar (overlay) | Close sidebar |

The detection zone starts at 20px from the left edge to **avoid conflicting with Android's system back gesture**.

## 📁 Repo Structure

```
hermes-dashboard-webui-chat-plugin/
│
├── plugin/                          ← Self-contained plugin
│   ├── manifest.json                ← Plugin metadata
│   ├── plugin_api.py                ← FastAPI backend (928 lines)
│   └── dist/
│       ├── index.js                 ← React IIFE (all frontend)
│       └── style.css                ← Floating button styles
│
├── webui_proxy.patch                ← Git diff for web_server.py
├── install.sh                       ← Automated installer
├── uninstall.sh                     ← Automated uninstaller
├── test.sh                          ← Basic install/uninstall test
├── README.md                        ← This file
├── CHANGELOG.md                     ← Version history
├── LICENSE                          ← MIT License
└── .gitignore                       ← Git ignore rules
```

## 🔧 Development

### Quick edit → preview loop

```bash
# Edit plugin
vim plugin/dist/index.js

# Copy to dashboard
cp plugin/dist/index.js ~/.hermes/plugins/hermes-chat/dashboard/dist/

# Rescan
curl -s http://localhost:9119/api/dashboard/plugins/rescan

# Refresh browser (F5)
```

### Debugging

The plugin injects `<style id="hermes-chat-overlay-css">` and `<script id="hermes-chat-theme">` into the iframe. Inspect from browser console:

```js
var doc = document.querySelector('iframe').contentDocument;
// Check injected styles
doc.getElementById('hermes-chat-overlay-css').textContent
// Check theme
getComputedStyle(doc.documentElement).getPropertyValue('--sidebar')
```

### Testing install/uninstall cycle

```bash
bash test.sh
```

This will:
1. Run `uninstall.sh`
2. Restart dashboard
3. Verify the page loads without the plugin
4. Run `install.sh`
5. Restart dashboard
6. Verify the plugin loads correctly

## 🧪 Testing

```bash
bash test.sh
```

The test script runs the full install/uninstall cycle and verifies:
- Dashboard responds after uninstall
- Plugin files are removed
- Dashboard responds after reinstall
- Plugin files are present again

## 📄 License

MIT © 2026 [julitointhenight](https://github.com/julitointhenight)

## 🙏 Acknowledgments

- [Hermes Agent](https://github.com/nousresearch/hermes-agent) — The AI agent platform this plugin extends
- [Hermes WebUI](https://github.com/nousresearch/hermes-webui) — The web interface embedded by this plugin
- All contributors and users who helped refine the installation and CSS
