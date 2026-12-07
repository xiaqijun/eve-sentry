#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: bash scripts/install-server.sh [--domain sentry.example.com]
       bash scripts/install-server.sh --password

The default installation listens on http://127.0.0.1:8080.
With --domain, make sure the domain resolves to this host and ports 80 and 443
are available. The installer obtains a TLS certificate automatically.
--password prints the initial password for the admin account.
EOF
}

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/eve-sentry"
config="$config_dir/quickstart.env"
read_setting() {
    sed -n "s/^$1=//p" "$config"
}

domain=
case $# in
    0) ;;
    1)
        case "$1" in
            -h|--help) usage; exit 0 ;;
            --password)
                [[ -f "$config" ]] || fail "Run the installer first."
                read_setting SENTRY_BOOTSTRAP_PASSWORD
                exit 0
                ;;
            *) usage >&2; exit 2 ;;
        esac
        ;;
    2)
        [[ "$1" == --domain ]] || { usage >&2; exit 2; }
        domain="$2"
        domain="${domain,,}"
        label='[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
        [[ ${#domain} -le 253 && "$domain" =~ ^($label\.)+[a-z]{2,63}$ ]] ||
            fail "Provide a public DNS name without a scheme, port, or path."
        ;;
    *) usage >&2; exit 2 ;;
esac

run_as_root() {
    if (( EUID == 0 )); then
        "$@"
    else
        command -v sudo >/dev/null || fail "Run with root access or install sudo."
        sudo "$@"
    fi
}

install_host_packages() (
    local target=$1 suite architecture repository temporary
    local -a packages

    [[ -r /etc/os-release ]] && command -v apt-get >/dev/null ||
        fail "Automatic package installation requires Debian or Ubuntu."
    # shellcheck source=/dev/null
    . /etc/os-release
    case "${ID:-}" in
        debian|ubuntu) ;;
        *) fail "Automatic package installation requires Debian or Ubuntu. Install Docker, Compose, curl and flock for this system." ;;
    esac

    run_as_root apt-get update
    run_as_root apt-get install -y --no-install-recommends --no-remove ca-certificates curl util-linux
    if [[ "$target" == tools ]]; then
        exit 0
    fi

    suite="${UBUNTU_CODENAME:-${VERSION_CODENAME:-}}"
    [[ "$suite" =~ ^[a-z0-9]+$ ]] || fail "Could not determine the Linux release codename."
    architecture=$(dpkg --print-architecture)
    repository="https://download.docker.com/linux/$ID"
    if ! grep -Eqs "^[[:space:]]*(deb[[:space:]]|URIs:).*https://download\.docker\.com/linux/$ID([[:space:]]|$)" \
        /etc/apt/sources.list /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources; then
        [[ ! -e /etc/apt/sources.list.d/eve-sentry-docker.sources ]] ||
            fail "Check the existing Docker package source in /etc/apt/sources.list.d/eve-sentry-docker.sources."
        temporary=$(mktemp -d)
        trap 'rm -rf -- "$temporary"' EXIT
        curl --fail --silent --show-error --location --proto '=https' --retry 3 \
            "$repository/gpg" -o "$temporary/docker.asc"
        cat > "$temporary/docker.sources" <<EOF
Types: deb
URIs: $repository
Suites: $suite
Components: stable
Architectures: $architecture
Signed-By: /etc/apt/keyrings/eve-sentry-docker.asc
EOF
        run_as_root install -d -m 0755 /etc/apt/keyrings /etc/apt/sources.list.d
        run_as_root install -m 0644 "$temporary/docker.asc" /etc/apt/keyrings/eve-sentry-docker.asc
        run_as_root install -m 0644 "$temporary/docker.sources" /etc/apt/sources.list.d/eve-sentry-docker.sources
        run_as_root apt-get update
    fi

    packages=(docker-compose-plugin)
    if [[ "$target" == engine ]]; then
        packages+=(docker-ce docker-ce-cli containerd.io docker-buildx-plugin)
    elif ! "${docker_command[@]}" buildx version >/dev/null 2>&1; then
        packages+=(docker-buildx-plugin)
    fi
    run_as_root apt-get install -y --no-install-recommends --no-remove --no-upgrade "${packages[@]}"
)

uses_default_docker_socket() {
    [[ "${DOCKER_HOST:-unix:///var/run/docker.sock}" == unix:///var/run/docker.sock &&
       "${DOCKER_CONTEXT:-default}" == default ]] || return 1
    if command -v docker >/dev/null; then
        [[ "$(docker context show 2>/dev/null)" == default ]]
    fi
}

docker_command=(docker)
if ! command -v docker >/dev/null; then
    uses_default_docker_socket || fail "Install a Docker client for the configured Docker host."
    [[ -d /run/systemd/system ]] || fail "Automatic Docker Engine installation requires systemd."
    printf 'Installing Docker Engine and Compose from the official Docker APT repository...\n'
    install_host_packages engine
    run_as_root systemctl enable --now docker.service
fi

if ! docker info >/dev/null 2>&1; then
    uses_default_docker_socket || fail "The configured Docker context is unavailable. Check the connection and access."
    if systemctl cat docker.service >/dev/null 2>&1 && ! systemctl is-active --quiet docker.service; then
        run_as_root systemctl start docker.service
    fi
    if ! docker info >/dev/null 2>&1; then
        docker_command=(docker --host unix:///var/run/docker.sock)
        if (( EUID != 0 )); then
            command -v sudo >/dev/null || fail "Use an account with access to the local Docker socket."
            docker_command=(sudo "${docker_command[@]}")
        fi
        "${docker_command[@]}" info >/dev/null || fail "Start the local Docker Engine and check access."
    fi
fi

if ! "${docker_command[@]}" compose version >/dev/null 2>&1; then
    printf 'Installing the Docker Compose and Buildx plugins...\n'
    install_host_packages compose
elif ! command -v curl >/dev/null || ! command -v flock >/dev/null; then
    install_host_packages tools
fi
"${docker_command[@]}" compose version >/dev/null || fail "The Docker Compose plugin could not be loaded."

repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
compose=("${docker_command[@]}" compose -p eve-sentry-quickstart --env-file "$config" -f "$repo/deploy/docker/compose.yaml")
# Compose gives exported variables priority over the persisted installation settings.
unset SENTRY_DOMAIN SENTRY_WEB_BIND SENTRY_HTTP_PORT SENTRY_HTTPS_PORT \
    SENTRY_DB_ROOT_PASSWORD SENTRY_DB_PASSWORD SENTRY_BOOTSTRAP_PASSWORD

umask 077
mkdir -p -- "$config_dir"
exec 9>"$config_dir/quickstart.lock"
flock -n 9 || fail "An installation is already running."

if [[ ! -f "$config" ]]; then
    existing_volumes=$("${docker_command[@]}" volume ls -q --filter label=com.docker.compose.project=eve-sentry-quickstart)
    [[ -z "$existing_volumes" ]] ||
        fail "Existing installation data found. Restore $config before running the installer."

    web_bind=127.0.0.1 http_port=8080 https_port=8443
    if [[ -n "$domain" ]]; then
        web_bind=0.0.0.0 http_port=80 https_port=443
    fi

    db_root_password=$(od -An -N32 -tx1 /dev/urandom | tr -d '[:space:]')
    db_password=$(od -An -N32 -tx1 /dev/urandom | tr -d '[:space:]')
    bootstrap_password=$(od -An -N18 -tx1 /dev/urandom | tr -d '[:space:]')
    temporary=$(mktemp "$config_dir/.quickstart.env.XXXXXX")
    trap 'rm -f -- "$temporary"' EXIT
    printf '%s\n' \
        "SENTRY_DOMAIN=$domain" \
        "SENTRY_WEB_BIND=$web_bind" \
        "SENTRY_HTTP_PORT=$http_port" \
        "SENTRY_HTTPS_PORT=$https_port" \
        "SENTRY_DB_ROOT_PASSWORD=$db_root_password" \
        "SENTRY_DB_PASSWORD=$db_password" \
        "SENTRY_BOOTSTRAP_PASSWORD=$bootstrap_password" > "$temporary"
    mv -- "$temporary" "$config"
fi

saved_domain=$(read_setting SENTRY_DOMAIN)
if [[ -n "$domain" && "$domain" != "$saved_domain" ]]; then
    fail "This installation already uses a different address. See the quick-start deployment guide."
fi

"${compose[@]}" up -d --build --wait --wait-timeout 600

probe=(curl --fail --silent --show-error --noproxy '*' --retry 16 --retry-all-errors --retry-delay 3 --max-time 5)
if [[ -n "$saved_domain" ]]; then
    url="https://$saved_domain"
    probe+=(--resolve "$saved_domain:443:127.0.0.1")
else
    url="http://127.0.0.1:$(read_setting SENTRY_HTTP_PORT)"
fi
"${probe[@]}" "$url/api/readyz" >/dev/null ||
    fail "The containers started, but the web endpoint is not ready. Check the web service logs."

printf '\nWeb console: %s\nUsername: admin\n' "$url"
printf 'Show the initial password: bash scripts/install-server.sh --password\n'
