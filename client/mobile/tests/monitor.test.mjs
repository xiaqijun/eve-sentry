import assert from 'node:assert/strict'
import test from 'node:test'
import { createMonitor } from '../src/lib/monitor.js'

const origin = 'https://sentry.example.test'
const key = 'synthetic-seat-key'
const observed = '2026-09-08T12:00:00+00:00'
const bootstrap = (systems, items = [], alerts = []) => ({
    schema_version: 'intel_bootstrap.v1',
    generated_at: observed,
    map: { systems },
    alerts,
    active_intel: items,
})
const system = (name, count) => ({ name, hostile_count: count, latest_seen: observed })
const stream = snapshot => ': connected\r\n\r\nid: state:12\r\nevent: bootstrap\r\ndata: ' +
    JSON.stringify(snapshot) + '\r\n\r\nid: state:12\r\n\r\n'

function setup({ storage = new Map(), rememberKeyOrigin, confirmClientId = id => id } = {}) {
    const attempts = [], notices = []
    let body = stream(bootstrap([])), status = 200, hold = false, heartbeatStatus = 200
    const uni = {
        getStorageSync: name => storage.get(name),
        setStorageSync: (name, value) => storage.set(name, value),
        removeStorageSync: name => storage.delete(name),
        showToast: value => notices.push(value.title),
        request(options) {
            const heartbeat = options.method === 'POST'
            const reply = {
                statusCode: heartbeat ? heartbeatStatus : status,
                data: heartbeat ? { heartbeat: { client_id: confirmClientId(options.data.client_id) } } : body,
            }
            const finish = () => options.success(reply)
            attempts.push({ options, finish })
            if (!hold) queueMicrotask(finish)
            return { abort() {} } // Some platforms can still deliver a queued callback after abort.
        },
    }
    const model = createMonitor({ uni, onChange() {}, rememberKeyOrigin })
    model.start()
    return {
        model, attempts, notices, storage,
        snapshot: value => { body = stream(value) },
        wire: value => { body = value },
        status: value => { status = value },
        heartbeatStatus: value => { heartbeatStatus = value },
        hold: value => { hold = value },
        connect: () => model.connect(origin, key),
    }
}

test('uses the bounded event snapshot and an authenticated alert-client heartbeat', async t => {
    const h = setup()
    t.after(() => h.model.stop())
    h.snapshot({
        ...bootstrap([system('Tama', 3)]),
        hostile_personnel: [{ system_name: 'Tama', personnel: [{ name: 'Test Pilot', character_id: 33 }] }],
    })
    assert.equal(await h.connect(), true)
    const get = h.attempts.find(a => a.options.method === 'GET').options
    const post = h.attempts.find(a => a.options.method === 'POST').options
    assert.equal(new URL(get.url).pathname, '/api/v1/events')
    assert.equal(new URL(get.url).searchParams.get('timeout'), '0')
    assert.equal(get.header.Accept, 'text/event-stream')
    assert.equal(post.url, origin + '/api/v1/clients/heartbeats')
    assert.equal(post.data.client_type, 'alert_client')
    assert.ok(post.data.client_id)
    assert.equal(post.header.Authorization, 'Bearer ' + key)
    assert.equal(get.header.Authorization, post.header.Authorization)
    assert.equal(JSON.stringify([...h.storage]).includes(key), false)
    assert.equal(JSON.stringify(h.model.state).includes(key), false)
    assert.equal(h.model.state.systems[0].count, 3)
    assert.match(h.model.state.intel.map(r => r.summary).join(' '), /Test Pilot/)
    h.snapshot(bootstrap([system('Tama', 2)], [{ system_name: 'Tama', metadata: { freshness: 'unknown' } }]))
    await h.model.refresh()
    assert.deepEqual(h.model.state.systems, [])
    assert.deepEqual(h.model.state.intel, [])
})

test('accepts a standalone heartbeat only for the requested client ID', async t => {
    const namespace = 'local:' + 'a'.repeat(64) + ':'
    const valid = setup({ confirmClientId: id => namespace + id })
    const different = setup({ confirmClientId: id => namespace + 'other-' + id })
    const malformed = setup({ confirmClientId: id => 'local:unknown:' + id })
    t.after(() => {
        valid.model.stop()
        different.model.stop()
        malformed.model.stop()
    })

    assert.equal(await valid.connect(), true, valid.model.state.error)
    assert.equal(await different.connect(), false)
    assert.equal(await malformed.connect(), false)
})

test('only remembers a validated key with consent and waits for an explicit reconnect', async t => {
    const first = setup({ rememberKeyOrigin: origin })
    t.after(() => first.model.stop())
    const credential = 'eve-sentry.mobile.seatCredential'
    assert.equal(await first.connect(), true)
    assert.equal(first.storage.has(credential), false)
    first.heartbeatStatus(403)
    assert.equal(await first.model.connect(origin, key, { remember: true }), false)
    assert.equal(first.storage.has(credential), false)

    first.heartbeatStatus(200)
    assert.equal(await first.model.connect(origin, key, { remember: true }), true)
    assert.deepEqual(first.storage.get(credential), { origin, key })
    assert.equal(JSON.stringify(first.model.state).includes(key), false)
    first.model.stop()

    const reopened = setup({ storage: first.storage, rememberKeyOrigin: origin })
    t.after(() => reopened.model.stop())
    assert.equal(reopened.model.state.hasRememberedKey, true)
    assert.equal(reopened.attempts.length, 0)
    assert.equal(await reopened.model.connect('https://other.example.test', ''), false)
    assert.equal(reopened.attempts.length, 0)
    assert.equal(await reopened.model.connect(origin, ''), true)
    assert.equal(reopened.attempts[0].options.header.Authorization, 'Bearer ' + key)

    reopened.status(401)
    assert.equal(await reopened.model.refresh(), false)
    assert.equal(reopened.model.state.hasRememberedKey, false)
    assert.equal(reopened.storage.has(credential), false)
})

test('forgetting the saved key removes it before the next connection', async t => {
    const h = setup({ rememberKeyOrigin: origin })
    t.after(() => h.model.stop())
    assert.equal(await h.model.connect(origin, key, { remember: true }), true)
    h.model.forgetRememberedKey()
    h.model.disconnect()
    const attempts = h.attempts.length
    assert.equal(h.model.state.hasRememberedKey, false)
    assert.equal(h.storage.has('eve-sentry.mobile.seatCredential'), false)
    assert.equal(await h.model.connect(origin, ''), false)
    assert.equal(h.attempts.length, attempts)
})

test('shows monitoring windows without hostiles and clears them when access is revoked', async t => {
    const h = setup()
    t.after(() => h.model.stop())
    const detector = {
        client_id: 'detector-fixture', client_type: 'detector_client', health_status: 'online',
        details: { monitoring: true, targets: [
            { client_id: 'known', system_name: 'Jita', capture_online: true },
            { client_id: 'starting', system_name: '未知星系' },
            { client_id: 'local', system_name: 'unknown', monitoring: false, local_only: true },
        ] },
    }
    h.snapshot({
        ...bootstrap([]),
        monitoring_nodes: [
            { client_id: 'known', system_name: 'Jita', health_status: 'online' },
            { client_id: 'slow', system_name: 'Tama', health_status: 'degraded' },
            { client_id: 'closed', system_name: 'Amarr', health_status: 'offline' },
            { client_id: 'expired', system_name: 'Dodixie', health_status: 'removed' },
        ],
        clients: { heartbeats: [detector, { ...detector, client_id: 'viewer', client_type: 'alert_client' }] },
    })
    assert.equal(await h.connect(), true)
    assert.deepEqual(h.model.state.systems, [])
    assert.deepEqual(h.model.state.monitoringNodes.map(node => [node.systemName, node.health]), [
        ['Jita', 'online'], ['', 'online'], ['Tama', 'degraded'], ['Amarr', 'offline'],
    ])

    h.wire(': heartbeat\n\n')
    assert.equal(await h.model.refresh(), false)
    assert.equal(h.model.state.monitoringNodes.length, 4)
    h.snapshot({ ...bootstrap([]), monitoring_nodes: [{ system_name: 'Jita', health_status: 'online' }] })
    assert.equal(await h.model.refresh(), true)
    assert.deepEqual(h.model.state.monitoringNodes.map(node => node.systemName), ['Jita'])
    h.status(401)
    assert.equal(await h.model.refresh(), false)
    assert.equal(h.model.state.monitoringNodes, null)
})

test('a comment-only or malformed response never turns previous intel into a clear', async t => {
    const h = setup()
    t.after(() => h.model.stop())
    h.snapshot(bootstrap([system('Tama', 2)]))
    await h.connect()
    for (const body of [': heartbeat\n\n', 'event: bootstrap\ndata: {}\n\n', '<html>Login</html>']) {
        h.wire(body)
        assert.equal(await h.model.refresh(), false)
        assert.ok(h.model.state.error)
        assert.equal(h.model.state.systems[0].count, 2)
    }
    h.snapshot(bootstrap([]))
    await h.model.refresh()
    assert.equal(h.model.state.error, '')
    assert.deepEqual(h.model.state.systems, [])
})

test('only a new or increased watched threat raises a foreground reminder', async t => {
    const h = setup()
    t.after(() => h.model.stop())
    h.model.setWatchlist([' Tama ', 'tama', ''])
    assert.deepEqual(h.model.state.watchlist, ['Tama'])
    await h.connect()
    h.snapshot(bootstrap([system('TAMA', 1), system('Jita', 5)]))
    await h.model.refresh()
    await h.model.refresh()
    assert.equal(h.notices.length, 1)
    assert.match(h.notices[0], /TAMA/i)
    h.snapshot(bootstrap([system('Tama', 4)]))
    await h.model.refresh()
    assert.equal(h.notices.length, 2)
    h.model.stop()
    h.snapshot(bootstrap([system('Tama', 8)]))
    await h.model.start()
    assert.equal(h.notices.length, 2)
})

test('rejects unsafe origins, clears revoked data, and rejects missing heartbeat permission', async t => {
    const h = setup()
    t.after(() => h.model.stop())
    for (const url of ['http://example.test', 'https://one.test@two.test', 'https://one.test/#token', 'https://one.test/path', 'https://a.test\\@b.test']) {
        assert.equal(await h.model.connect(url, key), false)
    }
    assert.equal(h.attempts.length, 0)
    h.heartbeatStatus(403)
    assert.equal(await h.connect(), false)
    assert.equal(h.model.state.keyConfigured, false)
    h.heartbeatStatus(200)
    h.snapshot(bootstrap([system('Tama', 2)]))
    await h.connect()
    h.status(401)
    assert.equal(await h.model.refresh(), false)
    assert.deepEqual(h.model.state.systems, [])
    assert.equal(h.model.state.updatedAt, 0)
    assert.equal(h.model.state.keyConfigured, false)
})

test('a late response after disconnect cannot repopulate the screen or start another request', async () => {
    const h = setup()
    h.hold(true)
    const connecting = h.connect()
    assert.equal(h.attempts.length, 1)
    h.model.disconnect()
    h.attempts[0].finish()
    assert.equal(await connecting, false)
    assert.equal(h.model.state.keyConfigured, false)
    assert.equal(h.model.state.updatedAt, 0)
    assert.equal(h.attempts.length, 1)
})

test('active channel sightings appear even when a system has no current hostile count', async t => {
    const h = setup()
    t.after(() => h.model.stop())
    h.snapshot(bootstrap([], [
        { id: 'active-channel', source: 'intel_channel', system_name: 'Jita', name: 'Scout', active: true, last_seen_at: observed },
        { id: 'expired', source: 'intel_channel', system_name: 'Tama', name: 'Old', active: false },
        { id: 'raw-detector', source: 'eve-sentry-detector', system_name: 'Tama', name: 'Unclassified' },
    ]))
    await h.connect()
    assert.deepEqual(h.model.state.systems, [])
    assert.deepEqual(h.model.state.intel.map(item => item.name), ['Jita'])
    assert.match(h.model.state.intel[0].summary, /频道.*Scout/)
})

test('foreground polling sends a heartbeat at ten seconds and stops entirely while hidden', async t => {
    t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: Date.parse(observed) })
    const h = setup()
    t.after(() => h.model.stop())
    await h.connect()
    const methods = () => h.attempts.map(a => a.options.method)
    t.mock.timers.tick(5000)
    await h.model.refresh()
    assert.deepEqual(methods(), ['GET', 'POST', 'GET'])
    t.mock.timers.tick(5000)
    await h.model.refresh()
    assert.deepEqual(methods(), ['GET', 'POST', 'GET', 'GET', 'POST'])
    h.model.stop()
    const total = h.attempts.length
    t.mock.timers.tick(60000)
    assert.equal(h.attempts.length, total)
    assert.equal(h.model.state.updatedAt, 0)
})

test('quick resumes open a distinct billing interval and idle heartbeat identities can be reused', async t => {
    t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: Date.parse(observed) })
    const h = setup()
    t.after(() => h.model.stop())
    await h.connect()
    const heartbeats = () => h.attempts.filter(a => a.options.method === 'POST').map(a => a.options.data)
    const first = heartbeats()[0]
    h.model.stop()
    t.mock.timers.tick(20000)
    await h.model.start()
    const resumed = heartbeats()[1]
    assert.notEqual(resumed.client_id, first.client_id)
    assert.equal(resumed.details.host, first.details.host)
    t.mock.timers.tick(10000)
    await h.model.refresh()
    assert.equal(heartbeats()[2].client_id, resumed.client_id)
    h.model.stop()
    t.mock.timers.tick(90000)
    await h.model.start()
    assert.equal(heartbeats()[3].client_id, first.client_id)
})
