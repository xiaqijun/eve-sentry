<template>
    <view class="screen">
        <view class="content">
            <view class="header">
                <view>
                    <text class="title">情报中心</text>
                    <view class="status" aria-live="polite">
                        <view class="dot" :class="{ online: state.updatedAt && !state.error, issue: state.error }" aria-hidden="true" />
                        <text>{{ statusLabel }}</text>
                    </view>
                </view>
                <button v-if="state.keyConfigured" class="button quiet" @tap="toggleSettings">
                    {{ editingConnection ? '返回情报' : '连接设置' }}
                </button>
            </view>

            <view v-if="!state.keyConfigured || editingConnection" class="panel connection">
                <text class="heading">连接预警服务</text>
                <text class="hint intro">请使用同时具备预警和监控权限的 SeAT 客户端密钥。</text>
                <!-- #ifndef MP-WEIXIN -->
                <text class="label">服务器地址</text>
                <input v-model="serverDraft" class="field" aria-label="服务器地址" placeholder="https://…" placeholder-class="placeholder" />
                <!-- #endif -->
                <text class="label">预警密钥</text>
                <input v-model="keyDraft" class="field" password :maxlength="-1" aria-label="预警密钥" :placeholder="state.hasRememberedKey ? '已保存，可直接连接' : '粘贴 SeAT 密钥'" placeholder-class="placeholder" confirm-type="done" @confirm="submitConnection" />
                <!-- #ifdef MP-WEIXIN -->
                <view class="remember-key">
                    <text>在此设备记住密钥</text>
                    <switch :checked="rememberKey" :disabled="connecting" aria-label="在此设备记住密钥" @change="setRememberKey" />
                </view>
                <!-- #endif -->
                <text class="hint usage">前台连接期间会上报在线时长，费用按 SeAT 设置计算。</text>
                <text v-if="formError || state.error" class="error" aria-live="polite">{{ formError || state.error }}</text>
                <button class="button primary connect" :disabled="connecting" @tap="submitConnection">
                    {{ connecting ? '正在连接…' : '连接服务' }}
                </button>
                <button v-if="state.keyConfigured" class="button disconnect" @tap="disconnect">断开连接</button>
            </view>

            <template v-else>
                <view class="summary">
                    <view class="summary-top">
                        <text class="summary-label">{{ state.error && state.updatedAt ? '上次同步的预警星系' : '预警星系' }}</text>
                        <button class="button refresh" :disabled="state.loading" @tap="monitor.refresh()">
                            {{ state.loading ? '同步中…' : '刷新' }}
                        </button>
                    </view>
                    <text class="metric" :class="{ threat: state.updatedAt && state.systems.length }">{{ state.updatedAt ? state.systems.length : '—' }}</text>
                    <text class="timestamp">{{ state.updatedAt ? '最近同步 ' + formatTime(state.updatedAt) : '等待首次同步' }}</text>
                </view>
                <view v-if="state.error" class="notice" aria-live="polite">
                    <text class="notice-title">情报更新失败</text>
                    <text>{{ state.error }}{{ state.updatedAt ? ' 下方为上次同步的记录。' : '' }}</text>
                </view>

                <view class="tabs">
                    <button v-for="tab in tabs" :key="tab.value" class="button tab" :class="{ selected: activeTab === tab.value }"
                        :aria-label="tab.label + (activeTab === tab.value ? '，已选中' : '')" @tap="activeTab = tab.value">
                        {{ tab.label }}
                    </button>
                </view>
                <view v-if="activeTab === 'monitors'" class="panel">
                    <view class="list-head">
                        <text class="heading">监控节点</text>
                        <text v-if="state.monitoringNodes?.length" class="row-time">{{ onlineMonitorCount }} 个监控中</text>
                    </view>
                    <text v-if="!state.updatedAt" class="empty">{{ state.error ? '尚未取得监控状态' : '正在同步监控状态…' }}</text>
                    <text v-else-if="state.monitoringNodes === null" class="empty">服务端尚未提供监控节点状态</text>
                    <text v-else-if="!state.monitoringNodes.length" class="empty">暂无监控节点</text>
                    <view v-for="node in state.monitoringNodes" :key="node.id" class="row">
                        <text class="system-name grow">{{ node.systemName || '未识别星系' }}</text>
                        <text class="node-status" :class="{ threat: node.health === 'degraded', monitoring: node.health === 'online' && node.systemName }">
                            {{ node.health === 'online' && node.systemName ? '监控中' : monitoringStatus[node.health] }}
                        </text>
                    </view>
                </view>

                <view v-else-if="activeTab === 'watch'" class="panel">
                    <text class="heading">关注星系</text>
                    <text class="hint intro">按星系名称筛选预警和情报。</text>
                    <view class="add-row">
                        <input v-model="watchDraft" class="field" aria-label="关注的星系名称" placeholder="输入星系名称" placeholder-class="placeholder" :maxlength="64" confirm-type="done" @confirm="addWatch" />
                        <button class="button add" @tap="addWatch">添加</button>
                    </view>
                    <text v-if="watchMessage" class="feedback" aria-live="polite">{{ watchMessage }}</text>
                    <text v-if="!state.watchlist.length" class="empty">还没有关注的星系</text>
                    <view v-for="name in state.watchlist" :key="name" class="row">
                        <text class="system-name grow">{{ name }}</text>
                        <button class="button quiet" :aria-label="'移除关注 ' + name" @tap="toggleWatch(name)">移除</button>
                    </view>
                </view>
                <view v-else class="panel">
                    <view class="list-head">
                        <text class="heading">{{ activeTab === 'systems' ? '星系预警' : '实时情报' }}</text>
                        <button class="button filter" :class="{ active: onlyWatched }" :aria-label="onlyWatched ? '仅看关注，点击显示全部' : '显示全部，点击仅看关注'"
                            @tap="onlyWatched = !onlyWatched">
                            {{ onlyWatched ? '仅看关注 ✓' : '仅看关注' }}
                        </button>
                    </view>
                    <text v-if="!visibleRows.length" class="empty">{{ emptyLabel }}</text>
                    <view v-for="item in visibleRows" :key="item.id" class="row">
                        <view class="grow">
                            <text class="system-name">{{ item.name }}</text>
                            <text v-if="activeTab === 'systems'" class="row-detail threat">{{ item.count }} 名敌对</text>
                            <text v-else class="row-detail">{{ item.summary }}</text>
                            <text v-if="item.updatedAt" class="row-time">{{ formatTime(item.updatedAt) }}</text>
                        </view>
                        <button class="button quiet follow" :class="{ active: isWatched(item.name) }"
                            :aria-label="(isWatched(item.name) ? '取消关注 ' : '关注 ') + item.name" @tap="toggleWatch(item.name)">
                            {{ isWatched(item.name) ? '已关注' : '关注' }}
                        </button>
                    </view>
                </view>
            </template>
        </view>
    </view>
</template>

<script setup>
import { computed, ref, shallowRef } from 'vue'
import { onHide, onShow, onUnload } from '@dcloudio/uni-app'
import { createMonitor } from '../../lib/monitor.js'
// #ifdef H5
import { Capacitor, CapacitorHttp } from '@capacitor/core'
import { createAndroidRequest } from '../../lib/android-request.js'
// #endif

let pageVisible = false
let appVisible = true
let androidResumed = true
// Keep the explicit uni.method() call for the mini-program and App compilers.
let request = options => uni.request(options)
// #ifdef H5
const androidShell = Capacitor.getPlatform() === 'android'
if (androidShell) request = createAndroidRequest(CapacitorHttp, inForeground)
// #endif

function inForeground() {
    // #ifdef H5
    if (androidShell && document.hidden) return false
    // #endif
    return pageVisible && appVisible && androidResumed
}

let fixedServerOrigin = ''
// #ifdef MP-WEIXIN
fixedServerOrigin = __SENTRY_WECHAT_SERVER_ORIGIN__
// #endif
const state = shallowRef()
const monitor = createMonitor({
    uni: {
        request,
        getStorageSync: key => uni.getStorageSync(key),
        setStorageSync: (key, value) => uni.setStorageSync(key, value),
        removeStorageSync: key => uni.removeStorageSync(key),
        showToast: options => uni.showToast(options),
    },
    rememberKeyOrigin: fixedServerOrigin,
    onChange: next => { state.value = { ...next } },
})
state.value = monitor.state

const tabs = [
    { value: 'systems', label: '星系预警' },
    { value: 'intel', label: '实时情报' },
    { value: 'monitors', label: '监控节点' },
    { value: 'watch', label: '我的关注' },
]
const monitoringStatus = { online: '等待识别星系', degraded: '心跳延迟', offline: '离线', unknown: '状态未知' }
const onlineMonitorCount = computed(() => state.value.monitoringNodes?.filter(node => node.health === 'online' && node.systemName).length ?? 0)
const activeTab = ref('systems')
const onlyWatched = ref(false)
const editingConnection = ref(false)
const connecting = ref(false)
const serverDraft = ref(state.value.server)
const keyDraft = ref('')
const rememberKey = ref(state.value.hasRememberedKey)
const formError = ref('')
const watchDraft = ref('')
const watchMessage = ref('')

function showApp() {
    appVisible = true
    if (inForeground()) monitor.start()
}

function hideApp() {
    appVisible = false
    monitor.stop()
}

uni.onAppShow(showApp)
uni.onAppHide(hideApp)
// #ifdef H5
if (androidShell) {
    const pause = () => {
        androidResumed = false
        monitor.stop()
    }
    const resume = () => {
        androidResumed = true
        if (inForeground()) monitor.start()
    }
    document.addEventListener('pause', pause)
    document.addEventListener('resume', resume)
    onUnload(() => {
        document.removeEventListener('pause', pause)
        document.removeEventListener('resume', resume)
    })
}
// #endif
onShow(() => {
    pageVisible = true
    if (inForeground()) monitor.start()
})
onHide(() => {
    pageVisible = false
    monitor.stop()
})
onUnload(() => {
    pageVisible = false
    uni.offAppShow(showApp)
    uni.offAppHide(hideApp)
    monitor.stop()
})

const statusLabel = computed(() => {
    if (state.value.error) return '连接异常'
    if (!state.value.keyConfigured) return '等待连接'
    if (state.value.loading) return '正在同步'
    return state.value.updatedAt ? '已同步' : '等待同步'
})

const watched = computed(() => new Set(state.value.watchlist.map(name => name.toLowerCase())))
const isWatched = name => watched.value.has(name.toLowerCase())
const visibleRows = computed(() => {
    const rows = activeTab.value === 'systems' ? state.value.systems : state.value.intel
    return onlyWatched.value ? rows.filter(item => isWatched(item.name)) : rows
})
const emptyLabel = computed(() => {
    if (!state.value.updatedAt) return state.value.error ? '尚未取得情报' : '正在获取星系动态…'
    if (onlyWatched.value && !state.value.watchlist.length) return '可在“我的关注”中添加星系'
    const subject = onlyWatched.value ? '关注范围内' : '监控范围内'
    const item = activeTab.value === 'systems' ? '星系预警' : '活跃情报'
    return (state.value.error ? '上次同步时，' : '') + subject + '暂无' + item
})

function formatTime(value) {
    const date = new Date(value)
    const two = number => String(number).padStart(2, '0')
    return two(date.getMonth() + 1) + '-' + two(date.getDate()) + ' ' +
        two(date.getHours()) + ':' + two(date.getMinutes()) + ':' + two(date.getSeconds())
}

function toggleSettings() {
    editingConnection.value = !editingConnection.value
    serverDraft.value = state.value.server
    keyDraft.value = ''
    formError.value = ''
}

// #ifdef MP-WEIXIN
function setRememberKey(event) {
    rememberKey.value = event.detail.value
    if (!rememberKey.value) monitor.forgetRememberedKey()
}
// #endif

async function submitConnection() {
    if (connecting.value) return
    formError.value = ''
    const server = fixedServerOrigin || serverDraft.value.trim()
    const key = keyDraft.value.trim()
    if (!server || (!key && !state.value.hasRememberedKey)) {
        formError.value = fixedServerOrigin ? '请填写预警密钥' : '请填写服务器地址和预警密钥'
        return
    }
    connecting.value = true
    editingConnection.value = true
    try {
        if (await monitor.connect(server, key, { remember: rememberKey.value })) {
            keyDraft.value = ''
            editingConnection.value = false
        }
    } finally {
        connecting.value = false
    }
}

function disconnect() {
    monitor.disconnect()
    keyDraft.value = ''
    editingConnection.value = false
    formError.value = ''
    activeTab.value = 'systems'
}

function toggleWatch(name) {
    watchMessage.value = ''
    if (isWatched(name)) {
        monitor.setWatchlist(state.value.watchlist.filter(entry => entry.toLowerCase() !== name.toLowerCase()))
        return
    }
    if (state.value.watchlist.length >= 100) {
        uni.showToast({ title: '最多关注 100 个星系', icon: 'none' })
        return
    }
    monitor.setWatchlist([...state.value.watchlist, name])
}

function addWatch() {
    const name = watchDraft.value.trim()
    if (!name) {
        watchMessage.value = '请输入星系名称'
        return
    }
    if (isWatched(name)) {
        watchMessage.value = '已关注该星系'
        return
    }
    toggleWatch(name)
    if (isWatched(name)) watchDraft.value = ''
}
</script>

<style scoped>
.screen {
    --bg: #0e1820;
    --panel: #16252e;
    --line: #344a55;
    --field: #101d25;
    --muted: #b2c3c9;
    --text: #f0f6f7;
    --mint: #87e4cc;
    --orange: #ffb397;
    min-height: 100vh;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
    font-size: 16px;
    line-height: 1.5;
}
.content { max-width: 640px; margin: 0 auto; padding: 24px 16px 32px; padding-bottom: calc(32px + env(safe-area-inset-bottom)); }
.header, .summary-top, .list-head, .row, .add-row, .tabs, .status { display: flex; align-items: center; }
.header, .summary-top, .list-head, .row { justify-content: space-between; gap: 12px; }
.header { margin-bottom: 22px; }
.title, .heading, .hint, .label, .feedback, .error, .empty, .metric, .timestamp, .row-detail, .row-time, .system-name, .notice-title { display: block; }
.title { font-size: 32px; line-height: 1.2; letter-spacing: -1px; font-weight: 700; }
.status { min-height: 22px; margin-top: 5px; gap: 8px; color: var(--muted); font-size: 13px; }
.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--muted); }
.dot.online { background: var(--mint); }
.dot.issue { background: var(--orange); }
.panel, .summary { padding: 18px; border: 1px solid var(--line); border-radius: 14px; background: var(--panel); }
.connection, .summary { border-top: 3px solid var(--mint); }
.heading { font-size: 20px; line-height: 1.4; font-weight: 650; }
.hint, .timestamp, .empty, .row-time { color: var(--muted); }
.intro { margin: 6px 0 20px; font-size: 15px; }
.usage { margin-top: 12px; font-size: 14px; }
.remember-key { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 48px; margin-top: 8px; font-size: 15px; }
.label { margin: 16px 0 6px; font-weight: 600; font-size: 15px; }
.field { box-sizing: border-box; width: 100%; height: 48px; padding: 0 12px; border: 1px solid #69838d; border-radius: 8px; background: var(--field); color: var(--text); font-size: 16px; }
.placeholder { color: #9fb2ba; }
.button { box-sizing: border-box; min-height: 48px; margin: 0; padding: 0 14px; border: 1px solid transparent; border-radius: 8px; background: transparent; color: var(--text); font-size: 15px; font-weight: 600; line-height: 46px; }
.button::after { border: 0; }
.button:focus-visible, .field:focus-within { outline: 2px solid var(--mint); outline-offset: 2px; }
.button[disabled] { opacity: .66; }
.button:active { opacity: .78; }
.quiet, .refresh, .filter { border-color: var(--line); color: var(--muted); }
.primary, .add { background: var(--mint); color: #102721; }
.connect { width: 100%; margin-top: 22px; }
.disconnect { width: 100%; margin-top: 8px; color: var(--orange); }
.error { margin-top: 12px; color: var(--orange); font-size: 14px; }
.summary { background: #19322f; border-color: #3f685d; border-top-color: var(--mint); }
.summary-top { align-items: flex-start; }
.summary-label { margin-top: 7px; font-weight: 600; }
.refresh { border-color: #50776e; color: #d0ede5; }
.metric { margin: -4px 0 2px; font-size: 48px; font-weight: 650; font-variant-numeric: tabular-nums; line-height: 1.1; }
.threat { color: var(--orange); }
.timestamp, .row-time { font-size: 13px; font-variant-numeric: tabular-nums; }
.notice { margin-top: 12px; padding: 12px 14px; border: 1px solid #8a6354; border-radius: 10px; background: #372c28; color: #ffd3c1; font-size: 14px; }
.notice-title { margin-bottom: 3px; font-weight: 700; }
.tabs { margin: 18px 0 12px; padding: 4px; border-radius: 10px; background: var(--field); }
.tab { flex: 1; min-width: 0; padding: 0 3px; color: var(--muted); }
.selected { background: #2b434b; color: var(--text); }
.active { border-color: #537b70; color: var(--mint); }
.empty { padding: 28px 0 14px; font-size: 15px; text-align: center; }
.row { padding: 14px 0; border-top: 1px solid var(--line); }
.list-head { padding-bottom: 12px; }
.row:last-child { padding-bottom: 0; }
.grow { flex: 1; min-width: 0; overflow-wrap: anywhere; word-break: break-word; }
.system-name { font-size: 18px; font-weight: 650; }
.row-detail { margin-top: 3px; font-size: 15px; }
.row-time { margin-top: 4px; }
.node-status { flex-shrink: 0; color: var(--muted); font-size: 14px; }
.node-status.threat { color: var(--orange); }
.node-status.monitoring { color: var(--mint); }
.follow { flex-shrink: 0; }
.add-row { align-items: stretch; gap: 8px; margin-bottom: 14px; }
.add-row .field { flex: 1; min-width: 0; }
.feedback { margin-bottom: 10px; color: var(--muted); font-size: 14px; }
@media (min-width: 540px) {
    .content { padding-top: 32px; }
    .panel, .summary { padding: 24px; }
}
</style>
