#!/usr/bin/env bash
set -euo pipefail

umask 077
state=/var/lib/eve-sentry
password_file="$EVE_SENTRY_SERVER_AUTH_BOOTSTRAP_PASSWORD_FILE"
if [[ ! -s "$password_file" ]]; then
    password_tmp=$(mktemp "$state/.bootstrap-password.XXXXXX")
    printf '%s\n' "$SENTRY_BOOTSTRAP_PASSWORD" > "$password_tmp"
    mv -- "$password_tmp" "$password_file"
fi
unset SENTRY_BOOTSTRAP_PASSWORD

sde_marker="$state/sde/current"
sde_path=
if [[ -s "$sde_marker" ]]; then
    read -r sde_path < "$sde_marker"
fi
if [[ ! -d "$sde_path" ]]; then
    printf 'Downloading official EVE star map data...\n'
    sde_path=$(timeout 400 python scripts/sync_sde.py --force --target "$state/sde")
    printf '%s\n' "$sde_path" > "$sde_marker.tmp"
    mv -- "$sde_marker.tmp" "$sde_marker"
fi
export EVE_SENTRY_SERVER_MAP_SDE_PATH="$sde_path"

exec python scripts/run_server.py
