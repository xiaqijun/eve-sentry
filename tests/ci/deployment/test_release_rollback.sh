#!/usr/bin/env bash
set -euo pipefail

if [[ ! -f /.dockerenv ]]; then
    echo "Run the release rollback test in its disposable Docker container." >&2
    exit 2
fi

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
scratch="$(mktemp -d)"
export TEST_BACKEND="$scratch/backend"
export TEST_FRONTEND="$scratch/frontend"
export TEST_SERVICE="eve-sentry-regression"
export TEST_RESTART_LOG="$scratch/restarts"
export TEST_READINESS_LOG="$scratch/readiness"
service_file="/etc/systemd/system/$TEST_SERVICE.service"
revision_file="/var/lib/eve-sentry/deployed-revision"
previous_revision="1111111111111111111111111111111111111111"
next_revision="2222222222222222222222222222222222222222"
readiness_url="http://127.0.0.1:8765/api/readyz"
payload="$scratch/payload"
archive="$scratch/release.tar.gz"
stubs="$scratch/stubs"

mkdir -p "$TEST_BACKEND/app/server" "$TEST_BACKEND/.venv-server/bin" \
    "$TEST_FRONTEND/assets" "$stubs" "$(dirname "$service_file")" "$(dirname "$revision_file")" \
    "$payload/backend/app/server" "$payload/backend/scripts" "$payload/backend/bot/src/eve_risk" \
    "$payload/backend/deploy/ci" "$payload/backend/deploy/linux" "$payload/frontend/assets"

printf '%s\n' "old backend" > "$TEST_BACKEND/app/server/__main__.py"
printf '%s\n' "old frontend" > "$TEST_FRONTEND/index.html"
printf '%s\n' "old asset" > "$TEST_FRONTEND/assets/old.js"
printf '%s\n' "old service" > "$service_file"
printf '%s\n' "$previous_revision" > "$revision_file"

# Make the release sizes differ so rsync's size/mtime shortcut cannot skip the write.
printf '%s\n' "new backend revision" > "$payload/backend/app/server/__main__.py"
printf '%s\n' "new frontend revision" > "$payload/frontend/index.html"
printf '%s\n' "new asset" > "$payload/frontend/assets/new.js"
printf '%s\n' "new service" > "$payload/backend/deploy/linux/eve-sentry.service"
touch "$payload/backend/scripts/run_server.py" "$payload/backend/bot/src/eve_risk/bot.py" \
    "$payload/backend/requirements-server.txt" "$payload/backend/intel_map.json"
tar -czf "$archive" -C "$payload" .

# Stub only machine services and network checks. The release script still copies,
# replaces and restores real files using rsync.
for command in runuser journalctl sleep; do
    printf '#!/bin/sh\nexit 0\n' > "$stubs/$command"
done
printf '#!/bin/sh\nexit 0\n' > "$TEST_BACKEND/.venv-server/bin/python"
cat > "$stubs/systemctl" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
case "$1" in
    daemon-reload) ;;
    restart)
        test "$2" = "$TEST_SERVICE"
        printf '%s | %s\n' "$(cat "$TEST_BACKEND/app/server/__main__.py")" \
            "$(cat "$TEST_FRONTEND/index.html")" >> "$TEST_RESTART_LOG"
        ;;
    *) exit 2 ;;
esac
EOF
cat > "$stubs/curl" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "${@: -1}" >> "$TEST_READINESS_LOG"
exit 22
EOF
chmod +x "$stubs/"* "$TEST_BACKEND/.venv-server/bin/python"

status=0
PATH="$stubs:$PATH" bash "$repo/deploy/ci/deploy_release.sh" \
    "$archive" "$next_revision" "$TEST_BACKEND" "$TEST_FRONTEND" \
    "$readiness_url" "$TEST_SERVICE" > "$scratch/deploy.log" 2>&1 || status=$?
cat "$scratch/deploy.log"

test "$status" -eq 1
grep -Fq 'Readiness check failed after deployment.' "$scratch/deploy.log"
test "$(sort -u "$TEST_READINESS_LOG")" = "$readiness_url"
diff -u <(printf 'new backend revision | new frontend revision\nold backend | old frontend\n') "$TEST_RESTART_LOG"
test "$(cat "$TEST_BACKEND/app/server/__main__.py")" = "old backend"
test "$(cat "$TEST_FRONTEND/index.html")" = "old frontend"
test "$(cat "$TEST_FRONTEND/assets/old.js")" = "old asset"
test ! -e "$TEST_FRONTEND/assets/new.js"
test "$(cat "$service_file")" = "old service"
test "$(cat "$revision_file")" = "$previous_revision"
echo "Failed release restored the previous backend, frontend, service, and revision."
