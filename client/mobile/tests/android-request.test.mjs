import assert from 'node:assert/strict'
import test from 'node:test'
import { createAndroidRequest } from '../src/lib/android-request.js'
import { createMonitor } from '../src/lib/monitor.js'
import { readSnapshot } from '../src/lib/snapshot.js'

const origin = 'https://fixture.test'
const snapshot = {
    schema_version: 'intel_bootstrap.v1',
    map: { systems: [{ name: '测试星系', hostile_count: 1 }] },
    alerts: [], active_intel: [],
}
const frame = 'event: bootstrap\r\ndata: ' + JSON.stringify(snapshot) + '\r\n\r\n'
const base64 = value => Buffer.from(value).toString('base64').match(/.{1,76}/g).join('\n')
const options = {
    method: 'GET', url: origin + '/api/v1/events?bootstrap=1&heartbeat=0&timeout=0',
    timeout: 12000, header: { Authorization: 'Bearer fixture', Accept: 'text/event-stream' },
}

function perform(request, changes = {}) {
    return new Promise((resolve, reject) => {
        request({ ...options, ...changes, success: resolve, fail: () => reject(new Error('request failed')) })
    })
}

test('preserves UTF-8, frame boundaries, and truncation from the Android binary response', async () => {
    const calls = []
    let bytes = frame
    const request = createAndroidRequest({ request: async native => {
        calls.push(native)
        return { status: 200, data: base64(bytes) }
    } }, () => true)
    const response = await perform(request)
    assert.deepEqual(calls[0], {
        method: 'GET', url: options.url, headers: options.header, responseType: 'arraybuffer',
        connectTimeout: 12000, readTimeout: 12000, disableRedirects: true,
    })
    assert.equal(response.data, frame)
    assert.equal(readSnapshot(response.data).systems[0].name, '测试星系')
    bytes = frame.slice(0, -2)
    const truncated = await perform(request)
    assert.throws(() => readSnapshot(truncated.data), /快照/)
})

test('sends heartbeats as JSON and forwards HTTP failures without decoding their body as SSE', async () => {
    const data = { client_id: 'fixture', label: '移动预警' }
    const request = createAndroidRequest({ request: async native => {
        if (native.method === 'GET') return { status: 403, data: { error: 'forbidden' } }
        assert.deepEqual(native.data, data)
        assert.equal(native.headers['Content-Type'], 'application/json')
        assert.equal(native.headers.Authorization, 'Bearer fixture')
        assert.equal(native.disableRedirects, true)
        assert.equal(native.responseType, 'json')
        return { status: 200, data: { heartbeat: data } }
    } }, () => true)
    assert.equal((await perform(request)).statusCode, 403)
    const result = await perform(request, { method: 'POST', url: origin + '/api/v1/clients/heartbeats', data })
    assert.deepEqual(result.data, { heartbeat: data })
})

test('suppresses callbacks after abort and after a timed-out native request finishes', async () => {
    let finishNative
    const request = createAndroidRequest({ request: () => new Promise(resolve => { finishNative = resolve }) }, () => true)
    let callbacks = 0
    const task = request({ ...options, success: () => callbacks++, fail: () => callbacks++ })
    task.abort()
    finishNative({ status: 200, data: base64(frame) })
    await new Promise(resolve => setImmediate(resolve))
    assert.equal(callbacks, 0)
    await new Promise(resolve => request({ ...options, timeout: 1,
        success: () => callbacks++, fail: () => { callbacks++; resolve() },
    }))
    finishNative({ status: 200, data: base64(frame) })
    await new Promise(resolve => setImmediate(resolve))
    assert.equal(callbacks, 1)
})

test('a paused monitor skips a pending snapshot heartbeat and opens no background requests', async () => {
    const calls = []
    let visible = true
    let deliver
    const request = createAndroidRequest({ request: native => {
        calls.push(native.method)
        return new Promise(resolve => { deliver = resolve })
    } }, () => visible)
    const model = createMonitor({
        uni: { request, getStorageSync() {}, setStorageSync() {}, showToast() {} }, onChange() {},
    })
    await model.start()
    const connecting = model.connect(origin, 'fixture')
    visible = false
    model.stop()
    deliver({ status: 200, data: base64(frame) })
    assert.equal(await connecting, false)
    await assert.rejects(perform(request), /request failed/)
    assert.deepEqual(calls, ['GET'])
})
