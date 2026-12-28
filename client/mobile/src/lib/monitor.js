import { readEventBatch } from './snapshot.js'

const preferences = 'eve-sentry.mobile.'
const pollMs = 5000
const replayWindowMs = 30000
const heartbeatMs = 10000
const empty = () => ({ systems: [], intel: [], monitoringNodes: null, updatedAt: 0 })

function serverOrigin(input) {
    // URL is not available in all mini-program JS engines. Accept an HTTPS origin only.
    const match = /^https:\/\/(\[[a-f\d:]+\]|[a-z\d](?:[a-z\d.-]*[a-z\d])?)(?::(\d{1,5}))?\/?$/i.exec(input.trim())
    if (!match || (match[2] && (+match[2] === 0 || +match[2] > 65535))) return ''
    return 'https://' + match[1].toLowerCase() + (match[2] ? ':' + match[2] : '')
}

function watchedNames(names) {
    const unique = new Map()
    for (const value of Array.isArray(names) ? names : []) {
        const name = typeof value === 'string' ? value.trim() : ''
        if (name && name.length <= 64 && !unique.has(name.toLowerCase())) unique.set(name.toLowerCase(), name)
        if (unique.size === 100) break
    }
    return [...unique.values()]
}

function requestError(status, heartbeat) {
    const messages = {
        401: '密钥无效或已撤销，请重新连接。',
        403: heartbeat ? '心跳权限不足，请使用同时具有预警与监控权限的 SeAT 密钥。' : '无法读取预警，请检查 SeAT 密钥的预警权限。',
        404: '未找到预警接口，请检查服务器地址。',
        429: '请求过于频繁，请稍后重试。',
    }
    const error = new Error(messages[status] || '服务暂时不可用，请检查网络和服务器地址。')
    error.status = status
    return error
}

export function createMonitor({ uni, onChange, rememberKeyOrigin = '' }) {
    function saved(name) {
        try { return uni.getStorageSync(preferences + name) } catch { return undefined }
    }
    function save(name, value) {
        try { uni.setStorageSync(preferences + name, value) } catch { /* Session use still works. */ }
    }
    let deviceId = saved('device')
    if (typeof deviceId !== 'string' || !/^mobile-[a-z\d-]{12,50}$/.test(deviceId)) {
        deviceId = 'mobile-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2)
        save('device', deviceId)
    }
    const rememberedOrigin = serverOrigin(rememberKeyOrigin)
    const storedCredential = rememberedOrigin ? saved('seatCredential') : undefined
    let rememberedKey = storedCredential?.origin === rememberedOrigin && typeof storedCredential.key === 'string'
        ? storedCredential.key : ''
    let state = {
        server: serverOrigin(String(saved('server') || '')), keyConfigured: false,
        hasRememberedKey: Boolean(rememberedKey),
        loading: false, error: '', watchlist: watchedNames(saved('watchlist')), ...empty(),
    }
    let key = '', generation = 0, foreground = false, baseline = false
    let cursor = ''
    let timer, pending, cancelRequest, lastHeartbeat = 0, retryMs = pollMs
    let heartbeatSlot = -1, temporaryId = ''

    function heartbeatClientId() {
        if (temporaryId) return temporaryId
        const stored = saved('heartbeatSlots')
        const slots = Array.isArray(stored) ? stored : []
        const now = Date.now()
        if (heartbeatSlot < 0) {
            heartbeatSlot = slots.findIndex(availableAt => availableAt <= now)
            if (heartbeatSlot < 0) heartbeatSlot = slots.length
        }
        // The server pairs receipts up to 30s apart. Allow for the 12s request timeout too.
        // Reuse idle identities to keep the number of server heartbeat records bounded.
        slots[heartbeatSlot] = now + 60000
        try {
            uni.setStorageSync(preferences + 'heartbeatSlots', slots)
            return deviceId + '-' + heartbeatSlot
        } catch {
            temporaryId = deviceId + '-' + now.toString(36) + '-' + Math.random().toString(36).slice(2)
            return temporaryId
        }
    }

    function update(fields) {
        state = { ...state, ...fields }
        onChange(state)
    }

    function storeRememberedKey(nextKey) {
        try {
            if (nextKey) uni.setStorageSync(preferences + 'seatCredential', { origin: rememberedOrigin, key: nextKey })
            else uni.removeStorageSync(preferences + 'seatCredential')
        } catch {
            uni.showToast({ title: nextKey ? '未能保存密钥' : '未能清除密钥，请清理小程序缓存', icon: 'none' })
            if (nextKey) return
        }
        rememberedKey = nextKey
        update({ hasRememberedKey: Boolean(rememberedKey) })
    }

    function interrupt() {
        generation++
        clearTimeout(timer)
        cancelRequest?.()
        cancelRequest = undefined
        pending = undefined
        baseline = false
        cursor = ''
        lastHeartbeat = 0
        heartbeatSlot = -1
        temporaryId = ''
        retryMs = pollMs
    }

    function request(path, data, after = '') {
        const heartbeat = Boolean(data)
        return new Promise((resolve, reject) => {
            const task = uni.request({
                url: state.server + path, method: heartbeat ? 'POST' : 'GET',
                timeout: 12000, dataType: heartbeat ? 'json' : 'text',
                header: {
                    Authorization: 'Bearer ' + key,
                    Accept: heartbeat ? 'application/json' : 'text/event-stream',
                    ...(!heartbeat && after ? { 'Last-Event-ID': after } : {}),
                },
                ...(heartbeat ? { data } : {}),
                success(response) {
                    const status = Number(response.statusCode)
                    if (status >= 200 && status < 300) resolve(response.data)
                    else reject(requestError(status, heartbeat))
                },
                fail() { reject(requestError(0, heartbeat)) },
            })
            cancelRequest = () => {
                reject(requestError(0, heartbeat))
                task?.abort?.()
            }
        })
    }

    function notifyIncrease(systems, transitions) {
        const watching = new Set(state.watchlist.map(name => name.toLowerCase()))
        if (!watching.size) return
        const previous = new Map(state.systems.map(row => [row.id, row.count]))
        const peaks = new Map()
        for (const row of [...transitions, ...systems]) {
            if (!watching.has(row.id)) continue
            if (row.count > (previous.get(row.id) || 0) && row.count > (peaks.get(row.id)?.count || 0)) {
                peaks.set(row.id, row)
            }
            previous.set(row.id, row.count)
        }
        if (!peaks.size) return
        const first = peaks.values().next().value
        const current = systems.find(row => row.id === first.id)
        const verb = current?.count === first.count ? ' 出现 ' : ' 曾出现 '
        const title = peaks.size === 1 ? first.name + verb + first.count + ' 名敌对' : peaks.size + ' 个关注星系出现敌情变化'
        uni.showToast({ title, icon: 'none', duration: 3500 })
    }

    async function sync(current) {
        try {
            const recent = Date.now() - state.updatedAt <= replayWindowMs
            const after = recent ? cursor : ''
            const body = await request('/api/v1/events?bootstrap=1&heartbeat=0&timeout=0', undefined, after)
            if (generation !== current) return false
            const { snapshot, cursor: nextCursor, transitions } = readEventBatch(body, after)
            if (!lastHeartbeat || Date.now() - lastHeartbeat >= heartbeatMs) {
                const clientId = heartbeatClientId()
                const reply = await request('/api/v1/clients/heartbeats', {
                    client_id: clientId, client_type: 'alert_client', label: 'EVE Sentry 移动预警',
                    status: 'running', heartbeat_interval_seconds: heartbeatMs / 1000,
                    details: { mode: 'events', transport: 'events', host: deviceId, last_action: 'mobile_snapshot' },
                })
                if (generation !== current) return false
                const confirmedId = reply?.heartbeat?.client_id
                // Standalone servers prefix client IDs with a SHA-256 account namespace.
                if (typeof confirmedId !== 'string' || confirmedId.replace(/^local:[0-9a-f]{64}:/, '') !== clientId) {
                    throw new Error('服务端未确认预警客户端心跳。')
                }
                lastHeartbeat = Date.now()
            }
            if (recent && (baseline || after)) notifyIncrease(snapshot.systems, transitions)
            cursor = nextCursor
            baseline = true
            retryMs = pollMs
            update({ ...snapshot, updatedAt: Date.now(), error: '', keyConfigured: true })
            return true
        } catch (error) {
            if (generation !== current) return false
            baseline = false
            retryMs = Math.min(retryMs * 2, 60000)
            const rejected = error.status === 401 || error.status === 403
            if (rejected && rememberedKey && state.server === rememberedOrigin && key === rememberedKey) storeRememberedKey('')
            if (!state.keyConfigured || rejected) {
                cursor = ''
                key = ''
                update({ ...empty(), keyConfigured: false })
            }
            update({ error: error.message || '同步失败，请稍后重试。' })
            return false
        } finally {
            if (generation === current) {
                pending = undefined
                cancelRequest = undefined
                update({ loading: false })
                if (foreground && key) timer = setTimeout(refresh, retryMs)
            }
        }
    }

    function refresh() {
        if (!foreground || !key) return Promise.resolve(false)
        if (pending) return pending
        clearTimeout(timer)
        update({ loading: true })
        pending = sync(generation)
        return pending
    }

    return {
        get state() { return state },
        start() {
            if (foreground) return pending
            foreground = true
            return refresh()
        },
        stop() {
            foreground = false
            interrupt()
            update({ ...empty(), loading: false })
        },
        async connect(address, token, { remember = false } = {}) {
            const server = serverOrigin(String(address || ''))
            if (!server) {
                update({ error: '请输入 HTTPS 服务器地址（仅域名和可选端口）。' })
                return false
            }
            const nextKey = String(token || '').trim() || (server === rememberedOrigin ? rememberedKey : '')
            if (!nextKey || /[\s\x00-\x1f\x7f]/.test(nextKey)) {
                update({ error: '请输入有效的 SeAT 密钥。' })
                return false
            }
            interrupt()
            const current = generation
            key = nextKey
            update({ ...empty(), server, keyConfigured: false, loading: false, error: '' })
            const connected = await refresh()
            if (connected && current === generation) {
                save('server', server)
                if (remember && server === rememberedOrigin && nextKey !== rememberedKey) storeRememberedKey(nextKey)
            }
            return connected
        },
        forgetRememberedKey() {
            if (rememberedKey) storeRememberedKey('')
        },
        disconnect() {
            interrupt()
            key = ''
            update({ ...empty(), keyConfigured: false, error: '', loading: false })
        },
        setWatchlist(names) {
            const watchlist = watchedNames(names)
            save('watchlist', watchlist)
            update({ watchlist })
        },
        refresh,
    }
}
