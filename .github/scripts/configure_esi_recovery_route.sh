#!/usr/bin/env bash
# Temporary source selection for the private ESI gateway during a ZeroTier outage.
set -euo pipefail
export LC_ALL=C

if [[ $# -ne 2 ]]; then
  echo "ESI recovery mode and protected route configuration are required" >&2
  exit 2
fi
mode=$1
[[ "$mode" == prefer-old-source || "$mode" == restore-route ]] || exit 2

settings=$(/opt/eve-sentry/.venv-server/bin/python - "$2" <<'PY'
import base64
import ipaddress
import json
import re
import sys

try:
    values = json.loads(base64.b64decode(sys.argv[1], validate=True))
    address_keys = ("source_ip", "gateway_ip", "rescue_peer", "baseline_source")
    if set(values) != {*address_keys, "rescue_interface", "server_health_url"}:
        raise ValueError
    addresses = [ipaddress.IPv4Address(values[key]) for key in address_keys]
    if not all(address.is_private and not address.is_loopback for address in addresses):
        raise ValueError
    interface = values["rescue_interface"]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}", interface):
        raise ValueError
    health_url = values["server_health_url"]
    if health_url not in ("http://127.0.0.1:8765/api/readyz", "http://localhost:8765/api/readyz"):
        raise ValueError
except (IndexError, KeyError, TypeError, ValueError):
    raise SystemExit("Invalid ESI recovery route configuration") from None

print(*addresses, interface, health_url, sep="\n")
PY
)
mapfile -t route_settings <<< "$settings"
source_ip=${route_settings[0]}
gateway_ip=${route_settings[1]}
rescue_peer=${route_settings[2]}
baseline_source=${route_settings[3]}
rescue_interface=${route_settings[4]}
server_health_url=${route_settings[5]}
table=18787
route=("$gateway_ip/32" via "$rescue_peer" dev "$rescue_interface" src "$source_ip" onlink table "$table")
rule=(priority "$table" from all to "$gateway_ip/32" iif lo ipproto tcp dport 8787 lookup "$table")

exec 9>/var/lock/eve-sentry-deploy.lock
flock -n 9
case "$mode" in
  restore-route)
    if [[ -n "$(ip -4 rule show priority "$table")" ]]; then
      ip -4 rule del "${rule[@]}"
    fi
    if [[ -n "$(ip -4 route show table "$table" exact "$gateway_ip/32" 2>/dev/null || true)" ]]; then
      ip -4 route del "${route[@]}"
    fi
    echo "Temporary ESI routing policy removed"
    ;;
  prefer-old-source)
    baseline=$(ip -4 route get "$gateway_ip" ipproto tcp dport 8787)
    [[ "$baseline" == *"via $rescue_peer dev $rescue_interface src $baseline_source "* ]]
    [[ -z "$(ip -4 rule show table "$table")" && -z "$(ip -4 rule show priority "$table")" ]]
    table_contents=$(ip -4 route show table "$table" 2>&1) || [[ "$table_contents" == *"FIB table does not exist"* ]]
    [[ -z "$table_contents" || "$table_contents" == *"FIB table does not exist"* ]]

    ip -4 route add "${route[@]}"
    rule_added=false
    cleanup() {
      if [[ "$rule_added" == true ]]; then ip -4 rule del "${rule[@]}" || true; fi
      ip -4 route del "${route[@]}" || true
    }
    trap cleanup EXIT
    ip -4 rule add "${rule[@]}"
    rule_added=true
    selected=$(ip -4 route get "$gateway_ip" ipproto tcp dport 8787)
    [[ "$selected" == *" src $source_ip "* ]]

    # Reuse the deployed relay preflight without trying to reacquire the deployment lock.
    /opt/eve-sentry/.venv-server/bin/python - "$gateway_ip" "$server_health_url" <<'PY'
import sys
from pathlib import Path
from runpy import run_path

checks = run_path("/opt/eve-sentry/deploy/ci/configure_esi_transport.py")
try:
    env = checks["environment"](Path("/etc/eve-sentry/eve-sentry.env").read_text())
    if (env.get("EVE_SENTRY_ESI_TRANSPORT") != "relay"
            or env.get("EVE_SENTRY_SERVER_ESI_GATEWAY_URL", "").rstrip("/") != f"http://{sys.argv[1]}:8787"):
        raise ValueError("unexpected ESI configuration")
    checks["health"](sys.argv[2])
    checks["preflight"]("server", "relay", env)
except Exception as error:
    raise SystemExit(f"ESI preflight failed ({type(error).__name__})") from None
PY
    trap - EXIT
    echo "ESI relay verified using the recovery source"
    ;;
  *) exit 2 ;;
esac
