#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

hostname_to_configure="${1:?Sentry hostname is required}"
[[ "$hostname_to_configure" =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ && "$hostname_to_configure" == *.* ]]
[[ $(id -u) == 0 ]]
exec 9>/var/lock/eve-sentry-deploy.lock
flock -w 180 9

readiness() {
    curl -fsS --connect-timeout 5 --max-time 10 "$@" |
        python3 -c 'import json, sys; sys.exit(0 if json.load(sys.stdin).get("ok") is True else 1)'
}

readiness http://127.0.0.1:8765/api/readyz

mapfile -t proxies < <(docker ps --format '{{.ID}} {{.Image}}' | awk 'tolower($2) ~ /openresty/ {print $1}')
if [[ ${#proxies[@]} != 1 ]]; then
    echo 'Expected one running OpenResty container.' >&2
    exit 1
fi
proxy="${proxies[0]}"
[[ $(docker inspect --format '{{.HostConfig.NetworkMode}}' "$proxy") == host ]]
conf_path=/usr/local/openresty/nginx/conf/conf.d
mounts="$(docker inspect --format '{{range .Mounts}}{{println .Destination .Source}}{{end}}' "$proxy")"
conf_dir="$(awk -v path="$conf_path" '$1 == path {print $2}' <<<"$mounts")"
www_dir="$(awk '$1 == "/www" {print $2}' <<<"$mounts")"
[[ "$conf_dir" == /* && "$www_dir" == /* && -d "$conf_dir" && -f "$www_dir/eve-sentry/index.html" ]]
site="eve-sentry-https-$hostname_to_configure"
config_file="$conf_dir/$site.conf"
tls_dir="$www_dir/.eve-sentry-https/$hostname_to_configure"
container_tls_dir="/www/.eve-sentry-https/$hostname_to_configure"
hook="/etc/letsencrypt/renewal-hooks/deploy/$site"
lineage="/etc/letsencrypt/live/$hostname_to_configure"
marker='# Managed by the Sentry HTTPS workflow'

active_configs="$(docker exec "$proxy" nginx -T 2>/dev/null)"
if ! awk -v host="$hostname_to_configure" -v managed="$conf_path/$site.conf" '
    /^# configuration file / { file=$4; sub(/:$/, "", file) }
    $1=="server_name" && file!=managed {
        for (i=2; i<=NF; i++) {
            found=$i; sub(/;$/, "", found)
            if (found==host) exit 1
        }
    }
' <<<"$active_configs"; then
    echo 'The hostname is already bound by a different site. Leaving it in place.' >&2
    exit 1
fi
if [[ -e "$config_file" ]]; then
    [[ $(head -n 1 "$config_file") == "$marker" ]] || exit 1
    if [[ -x "$hook" ]] && systemctl is-active --quiet certbot.timer \
        && cmp -s "$lineage/fullchain.pem" "$tls_dir/fullchain.pem" \
        && readiness --resolve "$hostname_to_configure:443:127.0.0.1" \
        "https://$hostname_to_configure/api/readyz"; then
        echo 'The managed HTTPS site is already healthy.'
        exit 0
    fi
fi

if ! command -v certbot >/dev/null; then
    echo 'Installing Certbot from the operating system package repository.'
    command -v apt-get >/dev/null || { echo 'Certbot is required on this host.' >&2; exit 1; }
    apt-get -o DPkg::Lock::Timeout=120 update -qq
    DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=120 install -y -qq certbot
fi

scratch="$(mktemp -d)"
if [[ -e "$config_file" ]]; then
    cp -a -- "$config_file" "$scratch/config"
fi
if [[ -e "$hook" ]]; then
    cp -a -- "$hook" "$scratch/hook"
fi
if [[ -d "$tls_dir" ]]; then
    cp -a -- "$tls_dir" "$scratch/tls"
fi
challenge=''
finish() {
    local status=$?
    trap - EXIT
    if [[ "$status" != 0 ]]; then
        echo 'HTTPS setup failed. Restoring the original site files.' >&2
        if [[ -f "$scratch/config" ]]; then cp -a -- "$scratch/config" "$config_file"; else rm -f -- "$config_file"; fi
        if [[ -f "$scratch/hook" ]]; then cp -a -- "$scratch/hook" "$hook"; else rm -f -- "$hook"; fi
        for certificate_file in fullchain.pem privkey.pem; do
            if [[ -f "$scratch/tls/$certificate_file" ]]; then
                cp -a -- "$scratch/tls/$certificate_file" "$tls_dir/$certificate_file"
            else
                rm -f -- "$tls_dir/$certificate_file"
            fi
        done
        if ! docker exec "$proxy" nginx -t || ! docker exec "$proxy" nginx -s reload; then
            echo 'OpenResty could not reload the restored configuration.' >&2
        fi
    fi
    if [[ -n "$challenge" ]]; then rm -f -- "$challenge"; fi
    rm -rf -- "$scratch"
    exit "$status"
}
trap finish EXIT

write_site() {
    local phase="$1"
    cat > "$scratch/site.conf" <<NGINX
$marker
server {
    listen 80;
    server_name $hostname_to_configure;
    location ^~ /.well-known/acme-challenge/ {
        root /www/.eve-sentry-acme;
        try_files \$uri =404;
    }
NGINX
    if [[ "$phase" == challenge ]]; then
        printf '    location / { return 503; }\n}\n' >> "$scratch/site.conf"
    else
        cat >> "$scratch/site.conf" <<NGINX
    location / { return 301 https://$hostname_to_configure\$request_uri; }
}
server {
    listen 443 ssl;
    server_name $hostname_to_configure;
    ssl_certificate $container_tls_dir/fullchain.pem;
    ssl_certificate_key $container_tls_dir/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    add_header Strict-Transport-Security "max-age=31536000" always;
    root /www/eve-sentry;
    index index.html;
    client_max_body_size 1m;
    location /api/ {
        proxy_pass http://127.0.0.1:8765;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Request-ID \$request_id;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$remote_addr;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 3600s;
    }
    location / {
        try_files \$uri \$uri/ /index.html;
    }
}
NGINX
    fi
    install -m 0644 "$scratch/site.conf" "$config_file"
    active_configs="$(docker exec "$proxy" nginx -T 2>/dev/null)"
    [[ "$active_configs" == *"# configuration file $conf_path/$site.conf:"* ]]
    docker exec "$proxy" nginx -s reload
}

webroot="$www_dir/.eve-sentry-acme"
install -d -m 0755 "$webroot/.well-known/acme-challenge"
challenge="$(mktemp "$webroot/.well-known/acme-challenge/probe.XXXXXXXX")"
printf '%s\n' eve-sentry-acme > "$challenge"
chmod 0644 "$challenge"
write_site challenge
for attempt in {1..8}; do
    if [[ $(curl -fsS --connect-timeout 3 --max-time 5 \
        --resolve "$hostname_to_configure:80:127.0.0.1" \
        "http://$hostname_to_configure/.well-known/acme-challenge/${challenge##*/}") == eve-sentry-acme ]]; then
        break
    fi
    if [[ "$attempt" == 8 ]]; then exit 1; fi
    sleep 1
done
certbot certonly --non-interactive --agree-tos --register-unsafely-without-email \
    --webroot --webroot-path "$webroot" --cert-name "$hostname_to_configure" \
    -d "$hostname_to_configure" --keep-until-expiring --no-directory-hooks

openssl x509 -in "$lineage/fullchain.pem" -noout -checkhost "$hostname_to_configure" -checkend 86400
install -d -m 0700 "$tls_dir"
install -m 0600 "$lineage/fullchain.pem" "$tls_dir/fullchain.pem"
install -m 0600 "$lineage/privkey.pem" "$tls_dir/privkey.pem"
write_site https

for attempt in {1..8}; do
    if readiness --resolve "$hostname_to_configure:443:127.0.0.1" "https://$hostname_to_configure/api/readyz" \
        && readiness "https://$hostname_to_configure/api/readyz"; then
        break
    fi
    if [[ "$attempt" == 8 ]]; then exit 1; fi
    sleep 2
done
event_status="$(curl -sS --resolve "$hostname_to_configure:443:127.0.0.1" --connect-timeout 5 --max-time 10 \
    -o /dev/null -w '%{http_code}' \
    "https://$hostname_to_configure/api/v1/events?bootstrap=1&heartbeat=0&timeout=0")"
[[ "$event_status" == 401 || "$event_status" == 403 ]]

install -d -m 0755 "$(dirname "$hook")"
cat > "$scratch/renew" <<HOOK
#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
[[ "\${RENEWED_LINEAGE:-}" == "$lineage" ]] || exit 0
exec 9>/var/lock/eve-sentry-deploy.lock
flock -w 180 9
HOOK
printf 'tls_dir=%q\n' "$tls_dir" >> "$scratch/renew"
cat >> "$scratch/renew" <<'HOOK'
mapfile -t proxies < <(docker ps --format '{{.ID}} {{.Image}}' | awk 'tolower($2) ~ /openresty/ {print $1}')
[[ ${#proxies[@]} == 1 ]]
proxy="${proxies[0]}"
backup="$(mktemp -d)"
cp -a -- "$tls_dir/." "$backup/"
finish() {
    local status=$?
    if [[ "$status" != 0 ]]; then
        cp -a -- "$backup/." "$tls_dir/"
        docker exec "$proxy" nginx -t && docker exec "$proxy" nginx -s reload
    fi
    rm -rf -- "$backup"
    exit "$status"
}
trap finish EXIT
install -m 0600 "$RENEWED_LINEAGE/fullchain.pem" "$tls_dir/fullchain.pem"
install -m 0600 "$RENEWED_LINEAGE/privkey.pem" "$tls_dir/privkey.pem"
docker exec "$proxy" nginx -t
docker exec "$proxy" nginx -s reload
HOOK
bash -n "$scratch/renew"
install -m 0700 "$scratch/renew" "$hook"
systemctl enable --now certbot.timer
systemctl is-active --quiet certbot.timer
echo 'HTTPS ingress is ready and Certbot renewal is scheduled.'
