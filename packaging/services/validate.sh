#!/usr/bin/env bash
# Smoke-test for drift daemon running as an OS service.
# Run after `drift service install && drift service enable`.
set -euo pipefail

API="http://127.0.0.1:7733"

detect_os() {
    case "$(uname -s)" in
        Linux*)  echo linux ;;
        Darwin*) echo macos ;;
        *)       echo unknown ;;
    esac
}

OS=$(detect_os)

echo "=== Driftwatch service smoke-test ==="

if [[ "$OS" == "linux" ]]; then
    echo ""
    echo "--- systemd unit status ---"
    systemctl --user status driftwatch --no-pager || true
    echo ""
    echo "--- last 20 log lines ---"
    journalctl --user -u driftwatch -n 20 --no-pager || true

elif [[ "$OS" == "macos" ]]; then
    echo ""
    echo "--- launchd service info ---"
    launchctl print "gui/$(id -u)/dev.driftwatch.daemon" 2>/dev/null | head -30 || true
    echo ""
    echo "--- last 20 log lines ---"
    LOG="$HOME/.local/share/driftwatch/driftwatch.log"
    if [[ -f "$LOG" ]]; then
        tail -n 20 "$LOG"
    else
        echo "(log file not found: $LOG)"
    fi
else
    echo "Unsupported OS; only manual validation is possible."
fi

echo ""
echo "--- API health check ---"
if curl -fsS "${API}/api/health" 2>/dev/null | grep -q '"ok"'; then
    echo "PASS: ${API}/api/health returned ok"
else
    echo "FAIL: could not reach ${API}/api/health"
    echo "      Make sure the daemon is running: drift service status"
    exit 1
fi

echo ""
echo "All checks passed."
