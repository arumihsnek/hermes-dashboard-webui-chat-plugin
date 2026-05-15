# Changelog

## [1.0.0] — 2026-05-15

### Added
- Plugin `hermes-chat` as a native Dashboard tab
- Same-origin iframe via `/webui/` proxy in `web_server.py`
- CSS/JS injection into the iframe (sidebar-nav, overlay, panels)
- Dynamic theme: inherits `--background-base`, `--midground-base`, `--foreground-base` from parent dashboard
- MutationObserver for sidebar class changes (no polling)
- Floating `>` / `<` button with `position: fixed`
- Dynamic positioning at screen edge / sidebar edge
- Animated `left 0.25s ease` transition
- Horizontal swipe from 20-80px zone to open sidebar (mobile)
- Swipe left or tap outside to close
- Resize listener for mobile (< 1024px) vs desktop
- User bubble with `color-mix()` 50/50 background
- `install.sh` and `uninstall.sh` with state detection
- CSS: hide sidebar-nav, hide panel-head, symmetric padding
- `ensure_proxy_css()` — guarantees CSS rules in proxy even if already patched
- Example plugin stub (prevents 404 in console)

### Fixed
- `install.sh`: reliable `.join('\n')` for CSS injection (no literal `\n`)
- `uninstall.sh`: uses `python3 re.sub` instead of fragile `sed`
- Mobile overlay: `display: block !important` when `.visible`
- Missing `box-sizing: border-box` prevented symmetric padding from fitting

### Changed
- `web_server.py`: proxy is minimal (~70 lines), all customization moved to plugin
- Plugin is 100% self-contained — only external change is the proxy
- Proxy CSS uses `ensure_proxy_css()` to always inject rules even if proxy exists

## [1.0.0-beta] — 2026-05-14

Initial beta release. Proof of concept with iframe embed, theme sync, and swipe gestures.
