// Mobile runtimes can all read a bounded SSE response, including its final control frames.
const invalid = '服务端未返回完整的预警快照，请稍后刷新。'

function timestamp(value) {
    return typeof value === 'string' ? Date.parse(value) || 0 : 0
}

const monitoringHealthOrder = { online: 0, degraded: 1, offline: 2, unknown: 3 }

function monitoringLocation(record) {
    const name = String(record.system_name || record.system || '').trim()
    return ['', 'unknown', '未知星系'].includes(name.toLowerCase()) ? '' : name
}

function projectMonitoringNodes(snapshot) {
    if (!Array.isArray(snapshot.monitoring_nodes)) return null

    const nodes = snapshot.monitoring_nodes.flatMap((node, index) => {
        if (!node || node.health_status === 'removed') return []
        const systemName = monitoringLocation(node)
        if (!systemName) return []
        const health = Object.prototype.hasOwnProperty.call(monitoringHealthOrder, node.health_status) ? node.health_status : 'unknown'
        return [{ id: 'node:' + index, systemName, health }]
    })

    // The backend leaves unlocated windows out of monitoring_nodes while their detector heartbeat is visible.
    const heartbeats = Array.isArray(snapshot.clients?.heartbeats) ? snapshot.clients.heartbeats : []
    for (const heartbeat of heartbeats) {
        const details = heartbeat?.details
        if (heartbeat?.client_type !== 'detector_client' || !details?.monitoring || details.local_only) continue
        const health = heartbeat.health_status || (heartbeat.online ? 'online' : 'removed')
        if (health === 'removed') continue
        const parentSystem = monitoringLocation(details)
        if (parentSystem) continue
        const targets = Array.isArray(details.targets) && details.targets.length ? details.targets : [details]
        for (const [index, target] of targets.entries()) {
            if (!target || target.monitoring === false || target.local_only || monitoringLocation(target)) continue
            const targetHealth = target.capture_online === false ? 'offline' : health
            nodes.push({
                id: 'waiting:' + heartbeat.client_id + ':' + index, systemName: '',
                health: Object.prototype.hasOwnProperty.call(monitoringHealthOrder, targetHealth) ? targetHealth : 'unknown',
            })
        }
    }
    return nodes.sort((a, b) => monitoringHealthOrder[a.health] - monitoringHealthOrder[b.health] ||
        Number(!a.systemName) - Number(!b.systemName) || a.systemName.localeCompare(b.systemName))
}

function project(snapshot) {
    if (snapshot?.schema_version !== 'intel_bootstrap.v1' || !Array.isArray(snapshot.map?.systems) ||
            !Array.isArray(snapshot.active_intel) || !Array.isArray(snapshot.alerts)) throw new Error(invalid)

    const unknown = new Set()
    const lastSeen = new Map()
    for (const item of [...snapshot.map.systems, ...snapshot.active_intel, ...snapshot.alerts]) {
        const name = String(item?.system_name || item?.system || item?.name || '').trim().toLowerCase()
        if (item?.freshness === 'unknown' || item?.metadata?.freshness === 'unknown') unknown.add(name)
        const time = timestamp(item?.last_seen_at || item?.latest_seen || item?.seen_at || item?.created_at)
        if (time > (lastSeen.get(name) || 0)) lastSeen.set(name, time)
    }
    const rosters = new Map()
    for (const roster of snapshot.hostile_personnel || []) {
        if (!Array.isArray(roster?.personnel)) continue
        const id = String(roster.system_name || '').trim().toLowerCase()
        rosters.set(id, roster.personnel.map(person => person?.name).filter(Boolean))
    }
    const systems = []
    for (const row of snapshot.map.systems) {
        const name = String(row?.system_name || row?.name || '').trim()
        const id = name.toLowerCase()
        if (unknown.has(id) || row?.active === false) continue
        if (!name || !Number.isSafeInteger(row.hostile_count) || row.hostile_count < 0) throw new Error(invalid)
        if (row.hostile_count > 0) systems.push({ id, name, count: row.hostile_count, updatedAt: lastSeen.get(id) || 0 })
    }
    systems.sort((a, b) => b.count - a.count || a.name.localeCompare(b.name))
    const intel = systems.map(system => {
        const people = rosters.get(system.id)
        const detail = people?.length ? '已确认：' + people.join('、') : '暂无已确认人员名单'
        return { ...system, summary: system.count + ' 名敌对 · ' + detail }
    })
    // Channel sightings have their own lifetime and do not determine a system's hostile count.
    for (const item of snapshot.active_intel) {
        if (item?.source !== 'intel_channel' || item.active === false || !item.id) continue
        const name = String(item.system_name || '').trim()
        if (!name || item.freshness === 'unknown' || item.metadata?.freshness === 'unknown') continue
        intel.push({
            id: 'channel:' + item.id, name,
            summary: item.name ? '频道观察 · ' + item.name : '频道报告了星系活动',
            updatedAt: timestamp(item.last_seen_at || item.first_seen_at),
        })
    }
    intel.sort((a, b) => b.updatedAt - a.updatedAt)
    return { systems, intel, monitoringNodes: projectMonitoringNodes(snapshot) }
}

// Keep BIGSERIAL cursors as decimal strings, including on runtimes without BigInt.
const durable = id => /^state:(0|[1-9]\d{0,18})$/.test(id)
const newer = (a, b) => a.length === b.length ? a > b : a.length > b.length

export function readSnapshot(text) {
    return readEventBatch(text).snapshot
}

export function readEventBatch(text, after = '') {
    if (typeof text !== 'string') throw new Error(invalid)
    let latest, cursor = '', seen = after
    const transitions = []
    // Only complete frames count. A truncated response must not look like an empty snapshot.
    const frames = text.replace(/\r\n?/g, '\n').split('\n\n')
    for (const frame of frames.slice(0, -1)) {
        let type = '', id = ''
        const data = []
        for (const line of frame.split('\n')) {
            if (line.startsWith('id:')) id = line.slice(3).trim()
            if (line.startsWith('event:')) type = line.slice(6).trim()
            if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
        }
        if (!data.length) continue
        const replay = after && (type === 'alert' || type === 'safe') && durable(id)
        if (!replay && type !== 'bootstrap') continue
        let value
        try { value = JSON.parse(data.join('\n')) }
        catch { throw new Error(invalid) }
        if (type === 'bootstrap') {
            cursor = durable(id) ? id : ''
            if (after && (!cursor || newer(seen, cursor))) throw new Error(invalid)
            latest = value
            continue
        }
        if (!newer(id, after)) continue
        if (!newer(id, seen)) throw new Error(invalid)
        seen = id
        const name = String(value?.system_name || value?.system || '').trim()
        if (!name || !Number.isSafeInteger(value.hostile_count) || value.hostile_count < 0) throw new Error(invalid)
        if (value.freshness === 'unknown' || value.metadata?.freshness === 'unknown') continue
        const count = type === 'safe' || value.active === false ? 0 : value.hostile_count
        transitions.push({ id: name.toLowerCase(), name, count })
    }
    // Never acknowledge a standalone control ID, or a partial batch lacking its snapshot.
    if (after && newer(seen, cursor)) throw new Error(invalid)
    return { snapshot: project(latest), cursor, transitions }
}
