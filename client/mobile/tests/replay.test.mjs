import assert from 'node:assert/strict'
import test from 'node:test'
import { createMonitor } from '../src/lib/monitor.js'

const origin = 'https://sentry.example.test'
const frame = (id, type, data) => 'id: ' + id + '\r\nevent: ' + type + '\r\ndata: ' + JSON.stringify(data) + '\r\n\r\n'
const snapshot = (id, count = 0) => frame(id, 'bootstrap', {
    schema_version: 'intel_bootstrap.v1', alerts: [], active_intel: [],
    map: { systems: count ? [{ name: 'Tama', hostile_count: count }] : [] },
})
const alert = (id, count, extra = {}) => frame(id, count ? 'alert' : 'safe', {
    system_name: 'Tama', hostile_count: count, event_type: count ? 'alert.entered' : 'alert.cleared', ...extra,
})

async function setup(t, id = 'state:0') {
    const notices = [], requests = []
    let body = snapshot(id)
    const monitor = createMonitor({ uni: {
        request(options) {
            requests.push(options)
            const data = options.method === 'GET' ? body : { heartbeat: { client_id: options.data.client_id } }
            queueMicrotask(() => options.success({ statusCode: 200, data }))
        },
        getStorageSync() {}, setStorageSync() {},
        showToast({ title }) { notices.push(title) },
    }, onChange() {} })
    t.after(() => monitor.stop())
    monitor.setWatchlist(['tama'])
    monitor.start()
    assert.equal(await monitor.connect(origin, 'fixture'), true)
    assert.equal(requests[0].header['Last-Event-ID'], undefined)
    assert.equal(requests[1].header['Last-Event-ID'], undefined)
    return {
        notices, monitor, requests,
        async poll(data) { body = data; return monitor.refresh() },
        last: () => requests.filter(r => r.method === 'GET').at(-1).header['Last-Event-ID'],
    }
}

test('brief watched threats are acknowledged once without undoing a clear', async t => {
    const h = await setup(t)
    const replay = alert('state:1', 2) + alert('state:2', 0) + snapshot('state:2') + 'id: state:999\n\n'
    assert.equal(await h.poll(replay), true)
    assert.equal(h.last(), 'state:0')
    assert.deepEqual(h.monitor.state.systems, [])
    assert.equal(h.notices.length, 1)
    assert.match(h.notices[0], /Tama.*曾.*2/)
    assert.equal(await h.poll(replay), true)
    assert.equal(h.last(), 'state:2')
    assert.equal(h.notices.length, 1)
})

test('partial, malformed and stale responses never acknowledge events or generate duplicates', async t => {
    const h = await setup(t, 'state:9007199254740992')
    const event = alert('state:9007199254740993', 1)
    const next = snapshot('state:9007199254740993', 1)
    for (const bad of [event, event + next.trimEnd(), event.replace('data: {', 'data: ?') + next,
        event + snapshot('state:9007199254740992'), snapshot('state:12')]) {
        assert.equal(await h.poll(bad), false)
        assert.equal(h.last(), 'state:9007199254740992')
        assert.equal(h.notices.length, 0)
    }
    assert.equal(await h.poll(event + next), true)
    assert.equal(h.notices.length, 1)
    assert.equal(h.notices[0], 'Tama 出现 1 名敌对')
    await h.poll(next)
    assert.equal(h.last(), 'state:9007199254740993')
    assert.equal(h.notices.length, 1)
})

test('filter unknown, synthetic and unwatched events and reset the cursor on foreground entry', async t => {
    const h = await setup(t)
    await h.poll(alert('state:1', 2, { freshness: 'unknown' }) + alert('state:2', 2, { system_name: 'Jita' })
        + alert('presence_x', 4) + 'id: state:3\n\n' + snapshot('state:4'))
    assert.equal(h.notices.length, 0)
    await h.poll(alert('state:5', 3) + alert('state:6', 4, { event_type: 'alert.updated' }) + snapshot('state:6', 4))
    assert.equal(h.last(), 'state:4')
    assert.deepEqual(h.notices, ['Tama 出现 4 名敌对'])
    h.monitor.stop()
    await h.monitor.start()
    assert.equal(h.last(), undefined)
    assert.equal(h.notices.length, 1)
})

test('legacy servers only use snapshot comparison and long interruptions establish a new baseline', async t => {
    const h = await setup(t, 'evt_abc')
    await h.poll(snapshot('evt_xyz', 1))
    assert.equal(h.last(), undefined)
    assert.equal(h.notices.length, 1)
    await h.poll(snapshot('state:9', 1))
    const now = Date.now()
    t.mock.method(Date, 'now', () => now + 61000)
    await h.poll(alert('state:10', 9) + snapshot('state:10', 9))
    assert.equal(h.last(), undefined)
    assert.equal(h.notices.length, 1)
})
