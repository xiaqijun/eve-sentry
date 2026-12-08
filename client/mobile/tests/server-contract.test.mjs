import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'
import test from 'node:test'
import { createMonitor } from '../src/lib/monitor.js'

const root = fileURLToPath(new URL('../../../', import.meta.url))
const venv = process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python'
const python = [process.env.PYTHON, root + '.venv/' + venv, 'python3', 'python']
    .filter(Boolean)
    .find(candidate => spawnSync(candidate, ['--version'], { windowsHide: true }).status === 0)
const origin = 'https://sentry.example.test'

// Start the same HTTP handler used in production on an ephemeral loopback port.
const fixture = `
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json, secrets, sys
from app.server.auth import AuthService
from app.server.auth_store import AuthRepository
from app.server.http_server import IntelHTTPServer
from tests.auth_test_store import AuthTestStore

with TemporaryDirectory() as directory:
    store = AuthTestStore(Path(directory) / "intel.json", systems={}, links=[])
    auth = AuthService(AuthRepository(store._connect), None, seat_auth_mode="enforce")
    key = "eve_seat_" + secrets.token_hex(24)
    auth.repository.create_seat_integration_key({
        "key_id": "mobile-test", "account_id": "local-fixture", "name": "Mobile test",
        "key_prefix": key[:12], "key_hash": sha256(key.encode()).hexdigest(),
        "permissions_json": '["alert","monitor"]', "protocol_version": 1,
        "status": "active", "created_at": "2026-01-01T00:00:00Z",
        "revoked_at": "", "revoked_reason": "",
    }, "local-key", "local-request", auth._audit_record("local", "mobile-test", "seat_key.created", {}))
    server = IntelHTTPServer(store, host="127.0.0.1", port=0, auth_service=auth)
    server.start()
    try:
        print(json.dumps({"url": server.url, "key": key}), flush=True)
        sys.stdin.readline()
    finally:
        server.stop()
`

test('reads monitoring nodes and enemy counts from the SeAT-authenticated Python server', {
    skip: python ? false : 'Python is required for the cross-component HTTP test',
    timeout: 60000,
}, async t => {
    const child = spawn(python, ['-B', '-c', fixture], { cwd: root, windowsHide: true })
    const closed = once(child, 'close')
    let errors = ''
    child.stderr.on('data', chunk => { errors += chunk })
    t.after(async () => {
        child.stdin.end()
        const [code] = await closed
        assert.equal(code, 0, errors)
    })
    const lines = createInterface({ input: child.stdout })
    const [line] = await Promise.race([
        once(lines, 'line'),
        closed.then(() => { throw new Error('Fixture exited during startup. ' + errors) }),
    ])
    const server = JSON.parse(line)
    const storage = new Map()
    const uni = {
        getStorageSync: key => storage.get(key),
        setStorageSync: (key, value) => storage.set(key, value),
        showToast() {},
        request(options) {
            const url = new URL(options.url)
            assert.equal(url.origin, origin)
            const controller = new AbortController()
            fetch(server.url + url.pathname + url.search, {
                method: options.method,
                headers: options.header,
                body: options.method === 'POST' ? JSON.stringify(options.data) : undefined,
                signal: controller.signal,
            }).then(async response => {
                const type = response.headers.get('content-type') || ''
                const data = type.includes('application/json') ? await response.json() : await response.text()
                options.success({ statusCode: response.status, data })
            }).catch(error => options.fail({ errMsg: error.message }))
            return { abort: () => controller.abort() }
        },
    }
    const monitor = createMonitor({ uni, onChange() {} })
    t.after(() => monitor.stop())
    monitor.start()
    assert.equal(await monitor.connect(origin, server.key), true, monitor.state.error)
    assert.deepEqual(monitor.state.systems, [])

    const headers = { Authorization: 'Bearer ' + server.key, 'Content-Type': 'application/json' }
    const clients = await fetch(server.url + '/api/v1/clients', { headers })
    assert.equal(clients.status, 200)
    const { clients: { heartbeats } } = await clients.json()
    assert.ok(heartbeats.some(heartbeat =>
        heartbeat.client_type === 'alert_client' && heartbeat.client_id && heartbeat.online))

    const detector = await fetch(server.url + '/api/v1/clients/heartbeats', {
        method: 'POST',
        headers,
        body: JSON.stringify({
            client_id: 'test-detector', client_type: 'detector_client', heartbeat_interval_seconds: 10,
            details: { monitoring: true, targets: [
                { client_id: 'test-detector:first', system_name: 'Tama', capture_online: true },
                { client_id: 'test-detector:second', system_name: '未知星系', capture_online: true },
            ] },
        }),
    })
    assert.ok(detector.ok, await detector.text())
    assert.equal(await monitor.refresh(), true, monitor.state.error)
    assert.deepEqual(monitor.state.systems, [])
    assert.deepEqual(monitor.state.monitoringNodes.map(node => [node.systemName, node.health]), [
        ['Tama', 'online'], ['', 'online'],
    ])

    const presence = await fetch(server.url + '/api/v1/hostile-presence', {
        method: 'POST',
        headers,
        body: JSON.stringify({
            client_id: 'test-detector', source_instance: 'synthetic-window',
            system_name: 'Tama', hostile_icon_count: 2,
        }),
    })
    assert.equal(presence.status, 201)
    assert.equal(await monitor.refresh(), true, monitor.state.error)
    assert.deepEqual(monitor.state.systems.map(({ name, count }) => [name, count]), [['Tama', 2]])
})
