#!/usr/bin/env bash
set -euo pipefail

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

usage() {
    cat <<'EOF'
Usage: sudo bash install.sh [--domain sentry.example.com]
       sudo bash install.sh --password

On Debian or Ubuntu, install the bundled executable, web console and database.
Without a domain, open http://127.0.0.1:8080 on this host.
With a domain, point its DNS to this host and make TCP 80 and 443 available.
EOF
}

install_dir=/opt/eve-sentry-binary
config_dir=/etc/eve-sentry-binary
state_dir=/var/lib/eve-sentry-binary
password_file="$state_dir/bootstrap-admin-password"
account=eve_sentry_binary
web_account=eve_sentry_web

domain=
case "$#" in
    0) ;;
    1)
        case "$1" in
            -h|--help) usage; exit 0 ;;
            --password)
                (( EUID == 0 )) || fail "Use sudo to read the initial password."
                [[ -s "$password_file" ]] || fail "Run the binary installer first."
                cat -- "$password_file"
                exit 0
                ;;
            *) usage >&2; exit 2 ;;
        esac
        ;;
    2)
        [[ "$1" == --domain ]] || { usage >&2; exit 2; }
        domain="${2,,}"
        label='[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
        [[ ${#domain} -le 253 && "$domain" =~ ^($label\.)+[a-z]{2,63}$ ]] ||
            fail "Provide a public DNS name without a scheme, port, or path."
        ;;
    *) usage >&2; exit 2 ;;
esac

(( EUID == 0 )) || fail "Run the installer with sudo."
[[ -d /run/systemd/system ]] || fail "This installer requires a Debian or Ubuntu host running systemd."
# shellcheck source=/dev/null
. /etc/os-release
case "$ID" in
    debian|ubuntu) ;;
    *) fail "This installer requires Debian or Ubuntu." ;;
esac

payload="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
[[ -s "$payload/REVISION" && -f "$payload/server/eve-sentry-server" &&
   -f "$payload/caddy" && -s "$payload/web/index.html" ]] ||
    fail "Extract the matching Linux binary release before running this script."
"$payload/server/eve-sentry-server" --help >/dev/null ||
    fail "The binary cannot run on this host. Check the architecture and system version."
"$payload/caddy" version >/dev/null

umask 077
exec 9>/run/lock/eve-sentry-binary-install.lock
flock -n 9 || fail "Another binary installation is already running."

if [[ -e "$install_dir" ]]; then
    cmp -s "$payload/REVISION" "$install_dir/REVISION" ||
        fail "A different release is already installed at $install_dir."
fi
if [[ -s "$config_dir/web.env" ]]; then
    site=$(sed -n 's/^SENTRY_SITE_ADDRESS=//p' "$config_dir/web.env")
    if [[ -n "$domain" && "$domain" != "$site" ]]; then
        fail "This installation already uses a different address."
    fi
else
    site="${domain:-http://:8080}"
fi

if ! command -v psql >/dev/null || ! getent passwd postgres >/dev/null ||
   ! systemctl cat postgresql.service >/dev/null 2>&1 || ! command -v curl >/dev/null ||
   [[ ! -s /etc/ssl/certs/ca-certificates.crt ]]; then
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        postgresql curl ca-certificates
fi

for service_user in "$account" "$web_account"; do
    if ! id "$service_user" >/dev/null 2>&1; then
        useradd --system --user-group --no-create-home --shell /usr/sbin/nologin "$service_user"
    fi
done
install -d -m 0750 "$config_dir"
install -d -m 0750 -o "$account" -g "$account" "$state_dir"

if [[ ! -e "$install_dir" ]]; then
    staged=$(mktemp -d /opt/.eve-sentry-binary.XXXXXX)
    trap 'rm -rf -- "$staged"' EXIT
    cp -a --no-preserve=ownership "$payload/." "$staged/"
    chmod -R a+rX,go-w "$staged"
    mv -T -- "$staged" "$install_dir"
fi

cd -- "$install_dir"
systemctl enable --now postgresql.service
if [[ "$(runuser -u postgres -- psql -XAt -d postgres -c "SELECT 1 FROM pg_roles WHERE rolname = '$account'")" != 1 ]]; then
    runuser -u postgres -- createuser "$account"
fi
if [[ "$(runuser -u postgres -- psql -XAt -d postgres -c "SELECT 1 FROM pg_database WHERE datname = '$account'")" != 1 ]]; then
    runuser -u postgres -- createdb --owner="$account" "$account"
fi
dsn="postgresql:///$account?user=$account&host=/var/run/postgresql"
runuser -u "$account" -- psql -XAt -v ON_ERROR_STOP=1 "$dsn" -c 'SELECT 1' >/dev/null

if [[ ! -s "$password_file" ]]; then
    password_tmp=$(mktemp "$state_dir/.bootstrap-password.XXXXXX")
    od -An -N18 -tx1 /dev/urandom | tr -d '[:space:]' > "$password_tmp"
    printf '\n' >> "$password_tmp"
    chown "$account:$account" "$password_tmp"
    mv -T -- "$password_tmp" "$password_file"
fi

sde_path="$state_dir/sde/current"
if [[ ! -d "$sde_path" ]]; then
    printf 'Downloading official EVE star map data...\n'
    sde_release=$(runuser -u "$account" -- env SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
        timeout 400 "$install_dir/server/eve-sentry-server" sync-sde --force --target "$state_dir/sde")
    ln -sfnT -- "$sde_release" "$sde_path.tmp"
    mv -T -- "$sde_path.tmp" "$sde_path"
fi

if [[ ! -s "$config_dir/server.env" ]]; then
    cat > "$config_dir/server.env.tmp" <<EOF
EVE_SENTRY_SERVER_HOST=127.0.0.1
EVE_SENTRY_SERVER_PORT=18765
EVE_SENTRY_SERVER_STORAGE=postgres
EVE_SENTRY_SERVER_POSTGRES_DSN=$dsn
EVE_SENTRY_SERVER_EDITION=standalone
EVE_SENTRY_SERVER_AUTH_BOOTSTRAP_ADMIN=admin
EVE_SENTRY_SERVER_AUTH_BOOTSTRAP_PASSWORD_FILE=$password_file
EVE_SENTRY_SERVER_CONFIG=$state_dir/intel_config.json
EVE_SENTRY_SERVER_MAP_CONFIG=$state_dir/intel_map.json
EVE_SENTRY_SERVER_MAP_SOURCE=sde
EVE_SENTRY_SERVER_MAP_SDE_PATH=$sde_path
EVE_SENTRY_SERVER_MAP_REFRESH_ON_START=1
EVE_SENTRY_SERVER_ENABLE_ESI=1
EVE_SENTRY_SERVER_ESI_CACHE=$state_dir/esi_cache.json
EOF
    mv -T -- "$config_dir/server.env.tmp" "$config_dir/server.env"
fi

probe=(curl --fail --silent --show-error --noproxy '*' --retry 16 --retry-all-errors --retry-delay 3 --max-time 5)
site_bind=
if [[ "$site" == http://:8080 ]]; then
    url=http://127.0.0.1:8080
    site_bind='bind 127.0.0.1'
else
    url="https://$site"
    probe+=(--resolve "$site:443:127.0.0.1")
fi
if [[ ! -s "$config_dir/web.env" ]]; then
    printf 'SENTRY_SITE_ADDRESS=%s\nSENTRY_SITE_BIND="%s"\n' "$site" "$site_bind" > "$config_dir/web.env.tmp"
    mv -T -- "$config_dir/web.env.tmp" "$config_dir/web.env"
fi

for unit in eve-sentry-binary.service eve-sentry-binary-web.service; do
    install -m 0644 "$install_dir/$unit" "/etc/systemd/system/$unit"
done
systemctl daemon-reload
systemctl enable --now eve-sentry-binary.service eve-sentry-binary-web.service
"${probe[@]}" "$url/api/readyz" >/dev/null ||
    fail "The web endpoint is not ready. Run journalctl -u eve-sentry-binary -u eve-sentry-binary-web."

printf '\nWeb console: %s\nUsername: admin\n' "$url"
printf 'Show the initial password: sudo bash %s/install.sh --password\n' "$install_dir"
