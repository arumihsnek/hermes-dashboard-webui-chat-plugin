#!/usr/bin/env bash
# test.sh — Test full install/uninstall cycle
# Usage: bash test.sh

set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
BOLD='\033[1m'
NC='\033[0m'

pass() { echo -e "  ${GREEN}✓${NC} $1"; }
fail() { echo -e "  ${RED}✗${NC} $1"; exit 1; }

DASHBOARD_URL="http://localhost:9119"

# ─── Step 1: Verify dashboard is running ──────────────────────────
echo -e "${BOLD}Step 1: Checking dashboard...${NC}"
curl -sf -o /dev/null "$DASHBOARD_URL/" && pass "Dashboard is running" || fail "Dashboard not running at $DASHBOARD_URL"

# ─── Step 2: Uninstall ────────────────────────────────────────────
echo -e "${BOLD}Step 2: Uninstalling plugin...${NC}"
bash uninstall.sh 2>&1 | tail -1
sleep 2

# ─── Step 3: Restart dashboard ────────────────────────────────────
echo -e "${BOLD}Step 3: Restarting dashboard...${NC}"
pkill -f 'hermes dashboard' 2>/dev/null || true
sleep 2
source "$HOME/.hermes/hermes-agent/venv/bin/activate"
hermes dashboard --no-open &
sleep 5
curl -sf -o /dev/null "$DASHBOARD_URL/" && pass "Dashboard restarted" || fail "Dashboard failed to restart"

# ─── Step 4: Verify plugin removed ────────────────────────────────
echo -e "${BOLD}Step 4: Verifying plugin removed...${NC}"
if [ -d "$HOME/.hermes/plugins/hermes-chat" ]; then
  fail "Plugin directory still exists after uninstall"
else
  pass "Plugin directory removed"
fi

# ─── Step 5: Install ──────────────────────────────────────────────
echo -e "${BOLD}Step 5: Installing plugin...${NC}"
bash install.sh 2>&1 | tail -1

# ─── Step 6: Restart dashboard ────────────────────────────────────
echo -e "${BOLD}Step 6: Restarting dashboard...${NC}"
pkill -f 'hermes dashboard' 2>/dev/null || true
sleep 2
source "$HOME/.hermes/hermes-agent/venv/bin/activate"
hermes dashboard --no-open &
sleep 5
curl -sf -o /dev/null "$DASHBOARD_URL/" && pass "Dashboard restarted" || fail "Dashboard failed to restart"

# ─── Step 7: Verify plugin installed ──────────────────────────────
echo -e "${BOLD}Step 7: Verifying plugin installed...${NC}"
if [ -f "$HOME/.hermes/plugins/hermes-chat/dashboard/dist/index.js" ]; then
  pass "Plugin JS file exists"
else
  fail "Plugin JS file not found"
fi
if [ -f "$HOME/.hermes/plugins/hermes-chat/dashboard/manifest.json" ]; then
  pass "Plugin manifest exists"
else
  fail "Plugin manifest not found"
fi

# Verify plugin is registered via API
sleep 2
curl -sf "$DASHBOARD_URL/api/dashboard/plugins" 2>/dev/null | grep -q "hermes-chat" && pass "Plugin registered in dashboard" || fail "Plugin not registered"

# ─── Step 8: Verify WebUI proxy works ─────────────────────────────
echo -e "${BOLD}Step 8: Verifying WebUI proxy...${NC}"
curl -sf -o /dev/null "$DASHBOARD_URL/webui/" && pass "/webui/ proxy responds" || fail "/webui/ proxy failed"

# ─── Done ─────────────────────────────────────────────────────────
echo ""
echo -e "${GREEN}${BOLD}All tests passed.${NC}"
