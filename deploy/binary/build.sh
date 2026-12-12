#!/usr/bin/env bash
set -euo pipefail

output=$(realpath -m "${1:?Usage: bash deploy/binary/build.sh OUTPUT_DIRECTORY}")
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
case "$(uname -s):$(uname -m)" in
    Linux:x86_64) arch=amd64 ;;
    Linux:aarch64) arch=arm64 ;;
    *) printf 'Build on Linux x86_64 or aarch64.\n' >&2; exit 1 ;;
esac

workspace=$(mktemp -d)
trap 'rm -rf -- "$workspace"' EXIT
bundle="$workspace/eve-sentry-server"
mkdir -p "$bundle/web" "$workspace/caddy" "$output"

python -m PyInstaller --noconfirm --onedir --name eve-sentry-server \
    --specpath "$workspace" --workpath "$workspace/work" --distpath "$workspace/dist" \
    --paths "$PWD" --paths "$PWD/bot/src" \
    --add-data "$PWD/bot/src/eve_risk:bot/src/eve_risk" \
    --add-data "$PWD/app/combat_analysis/data:app/combat_analysis/data" \
    --collect-submodules eve_risk --collect-submodules psycopg_binary \
    --hidden-import app.server.__main__ --hidden-import sqlalchemy.dialects.postgresql.asyncpg \
    deploy/binary/entrypoint.py
mv "$workspace/dist/eve-sentry-server" "$bundle/server"
"$bundle/server/eve-sentry-server" check-runtime
"$bundle/server/eve-sentry-server" sync-sde --help >/dev/null
cp -a frontend/dist/. "$bundle/web/"
test -s "$bundle/web/index.html"

caddy_version=2.11.9
caddy_url="https://github.com/caddyserver/caddy/releases/download/v$caddy_version"
caddy_asset="caddy_${caddy_version}_linux_$arch.tar.gz"
curl --fail --silent --show-error --location --retry 3 \
    "$caddy_url/$caddy_asset" -o "$workspace/caddy/$caddy_asset"
curl --fail --silent --show-error --location --retry 3 \
    "$caddy_url/caddy_${caddy_version}_checksums.txt" -o "$workspace/caddy/checksums.txt"
(
    cd -- "$workspace/caddy"
    awk -v name="$caddy_asset" '$2 == name { print; found = 1 } END { exit !found }' checksums.txt |
        sha512sum --check --strict
    tar -xzf "$caddy_asset" caddy LICENSE
)
install -m 0755 "$workspace/caddy/caddy" "$bundle/caddy"
install -m 0644 "$workspace/caddy/LICENSE" "$bundle/LICENSE-Caddy"
{
    printf '{\n\tadmin off\n}\n\n'
    sed -e '/^{\$SENTRY_SITE_ADDRESS} {/a\	{$SENTRY_SITE_BIND}' \
        -e 's|server:8765|127.0.0.1:18765|' \
        -e 's|/srv/eve-sentry|/opt/eve-sentry-binary/web|' \
        deploy/docker/Caddyfile
} > "$bundle/Caddyfile"
SENTRY_SITE_ADDRESS=http://:8080 SENTRY_SITE_BIND='bind 127.0.0.1' \
    "$bundle/caddy" validate --config "$bundle/Caddyfile" --adapter caddyfile

git rev-parse HEAD > "$bundle/REVISION"
install -m 0755 deploy/binary/install.sh "$bundle/install.sh"
install -m 0644 deploy/binary/*.service LICENSE THIRD_PARTY_NOTICES.md "$bundle/"
archive="eve-sentry-server-linux-$arch.tar.gz"
tar -czf "$output/$archive" -C "$workspace" eve-sentry-server
(
    cd -- "$output"
    sha256sum "$archive" > "$archive.sha256"
)
printf 'Created %s\n' "$output/$archive"
