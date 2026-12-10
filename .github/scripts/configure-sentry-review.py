"""Install the isolated mobile review handler on an existing managed HTTPS site."""

import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time


REVIEW_HANDLER = '''
local auth = ngx.var.http_authorization or ""
local scheme, key = auth:match("^(%S+)%s+(%S+)%s*$")
if not scheme or scheme:lower() ~= "bearer" or key:sub(1, 10) ~= "wx-review." then
    return
end

local json = require "cjson.safe"
local sha256 = require "resty.sha256"
local hex = require "resty.string".to_hex

ngx.header["Cache-Control"] = "no-store"
ngx.header["X-Sentry-Data"] = "review"

local function respond(status, payload)
    ngx.status = status
    ngx.header["Content-Type"] = "application/json; charset=utf-8"
    ngx.print(json.encode(payload))
    return ngx.exit(status)
end

local digest = sha256:new()
if ngx.time() >= @EXPIRES@ or #key ~= 53 or not digest then
    return respond(401, {error = "invalid_review_key"})
end
digest:update(key)
if hex(digest:final()) ~= "@KEY_HASH@" then
    return respond(401, {error = "invalid_review_key"})
end

local method = ngx.req.get_method()
local path = ngx.var.uri
if method == "POST" and path == "/api/v1/clients/heartbeats" then
    if (tonumber(ngx.var.content_length) or 0) > 4096 then
        return respond(413, {error = "review_heartbeat_too_large"})
    end
    ngx.req.read_body()
    local body = ngx.req.get_body_data() or ""
    if #body > 4096 then
        return respond(413, {error = "review_heartbeat_too_large"})
    end
    local request = json.decode(body)
    if type(request) ~= "table" or request.client_type ~= "alert_client" or
       type(request.client_id) ~= "string" or #request.client_id > 128 or
       not request.client_id:match("^[%w:_%-]+$") then
        return respond(400, {error = "invalid_review_heartbeat"})
    end
    return respond(200, {ok = true, heartbeat = {client_id = request.client_id}})
end
if method ~= "GET" or path ~= "/api/v1/events" then
    return respond(403, {error = "review_route_denied"})
end

local updated = ngx.utctime():gsub(" ", "T") .. "Z"
local roster = {{name = "演示驾驶员 A"}}
if math.floor(ngx.time() / 20) % 2 == 1 then
    roster[2] = {name = "演示驾驶员 B"}
end
local sample = {
    schema_version = "intel_bootstrap.v1",
    generated_at = updated,
    map = {systems = {{system_name = "9UY4-H", hostile_count = #roster, last_seen_at = updated}}},
    active_intel = {{id = "review-observation", source = "intel_channel", system_name = "B-DBYQ",
                     name = "演示频道观察", last_seen_at = updated}},
    alerts = {{system_name = "9UY4-H", created_at = updated}},
    hostile_personnel = {{system_name = "9UY4-H", personnel = roster}},
    monitoring_nodes = {
        {system_name = "9UY4-H", health_status = "online"},
        {system_name = "B-DBYQ", health_status = "degraded"}
    }
}
ngx.header["Content-Type"] = "text/event-stream; charset=utf-8"
ngx.print("event: bootstrap\\ndata: ", json.encode(sample), "\\n\\n")
return ngx.exit(200)
'''
CONFIG_PATH = "/usr/local/openresty/nginx/conf/conf.d"
MANAGED_MARKER = "# Managed by the Sentry HTTPS workflow\n"
SITE_LOCATION = "    location /api/ {\n"


def command(*args):
    return subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE, timeout=35).stdout


def write_atomic(path, data):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".review-")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            os.fchmod(stream.fileno(), 0o644)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def check_ingress(host, enabled):
    def curl(*args):
        return command("curl", "-sS", "--noproxy", "*", "--connect-timeout", "4", "--max-time", "7",
                       "--resolve", f"{host}:443:127.0.0.1", *args)

    url = f"https://{host}"
    if json.loads(curl(f"{url}/api/readyz")).get("ok") is not True:
        raise RuntimeError("Sentry ingress is not ready")
    route = f"{url}/api/v1/events?bootstrap=1&heartbeat=0&timeout=0"
    if curl("-o", "/dev/null", "-w", "%{http_code}", route) not in {"401", "403"}:
        raise RuntimeError("Anonymous event access was not rejected")
    status = curl("-o", "/dev/null", "-w", "%{http_code} %{header_json}",
                  "-H", "Authorization: Bearer wx-review.invalid", route)
    code, headers = status.split(" ", 1)
    scoped = json.loads(headers).get("x-sentry-data") == ["review"]
    if enabled and (code != "401" or not scoped):
        raise RuntimeError("Invalid review credential did not reach the isolated verifier")
    if not enabled and scoped:
        raise RuntimeError("Review handler is still enabled")


def configure(host, action, digest, expiration):
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host) or "." not in host or len(host) > 253:
        raise ValueError("Invalid hostname")
    enabled = action == "enable"
    if action not in {"enable", "disable"}:
        raise ValueError("Expected enable or disable")
    if enabled and (not re.fullmatch(r"[0-9a-f]{64}", digest) or
                    not re.fullmatch(r"\d{10}", expiration) or
                    not time.time() < int(expiration) <= time.time() + 30 * 86400):
        raise ValueError("Provide a SHA-256 digest and an expiration within 30 days")
    proxy_list = command("docker", "ps", "--format", "{{.ID}} {{.Image}}")
    candidates = [line.split()[0] for line in proxy_list.splitlines() if "openresty" in line.lower()]
    if len(candidates) != 1:
        raise RuntimeError("Expected one OpenResty container")
    proxy = candidates[0]
    mounts = json.loads(command("docker", "inspect", "--format", "{{json .Mounts}}", proxy))
    conf_dir = Path(next(m["Source"] for m in mounts if m["Destination"] == CONFIG_PATH))
    site = conf_dir / f"eve-sentry-https-{host}.conf"
    lua = conf_dir / f".eve-sentry-review-{host}.lua"
    directive = f"        access_by_lua_file {CONFIG_PATH}/{lua.name};\n"
    old_site = site.read_bytes()
    old_lua = lua.read_bytes() if lua.exists() else None
    text = old_site.decode("utf-8")
    if not text.startswith(MANAGED_MARKER) or text.count(SITE_LOCATION) != 1:
        raise RuntimeError("Expected the managed HTTPS site's API location")
    if "access_by_lua" in text.replace(directive, ""):
        raise RuntimeError("HTTPS site already defines an access handler")

    def reload_proxy():
        command("docker", "exec", proxy, "nginx", "-t")
        command("docker", "exec", proxy, "nginx", "-s", "reload")

    try:
        if enabled:
            handler = REVIEW_HANDLER.replace("@KEY_HASH@", digest).replace("@EXPIRES@", expiration)
            write_atomic(lua, handler.encode("utf-8"))
        changed_site = text.replace(directive, "")
        if enabled:
            changed_site = changed_site.replace(SITE_LOCATION, SITE_LOCATION + directive)
        write_atomic(site, changed_site.encode("utf-8"))
        reload_proxy()
        # Let new workers adopt the site before checking the ingress.
        time.sleep(1)
        check_ingress(host, enabled)
        if not enabled:
            lua.unlink(missing_ok=True)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        if old_lua is None:
            lua.unlink(missing_ok=True)
        else:
            write_atomic(lua, old_lua)
        write_atomic(site, old_site)
        reload_proxy()
        raise

    print(f"Review {action} verified on the HTTPS ingress.")


if __name__ == "__main__":
    if os.getuid() != 0 or len(sys.argv) != 5:
        sys.exit("Run as root with hostname, action, digest, and expiration")
    with Path("/var/lock/eve-sentry-deploy.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        configure(*sys.argv[1:])
