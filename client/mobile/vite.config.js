import { defineConfig, loadEnv } from 'vite'
import uniCompiler from '@dcloudio/vite-plugin-uni'

export default defineConfig(({ mode }) => {
    const plugins = [uniCompiler.default()]
    if (process.env.UNI_PLATFORM !== 'mp-weixin') return { plugins }

    const env = loadEnv(mode, process.cwd(), 'SENTRY_WECHAT_')
    const appId = env.SENTRY_WECHAT_APP_ID?.trim()
    const address = env.SENTRY_WECHAT_SERVER_URL?.trim()
    const server = address && URL.canParse(address) ? new URL(address) : null
    if (!/^wx[0-9a-f]{16}$/i.test(appId || '')) {
        throw new Error('请在 .env.local 配置有效的 SENTRY_WECHAT_APP_ID。')
    }
    if (server?.protocol !== 'https:' || server.pathname !== '/' ||
            server.username || server.password || server.search || server.hash) {
        throw new Error('请在 .env.local 将 SENTRY_WECHAT_SERVER_URL 配置为 HTTPS 源地址，例如 https://sentry.example.com。')
    }

    plugins.push({
        name: 'sentry-wechat-app-id',
        enforce: 'post',
        generateBundle(_options, bundle) {
            const project = bundle['project.config.json']
            if (!project) return
            const config = JSON.parse(project.source)
            config.appid = appId
            project.source = JSON.stringify(config, null, 2)
        },
    })
    return { plugins, define: { __SENTRY_WECHAT_SERVER_ORIGIN__: JSON.stringify(server.origin) } }
})
