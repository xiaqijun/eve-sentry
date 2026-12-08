import { spawnSync } from 'node:child_process'
import { copyFileSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const mobile = new URL('../', import.meta.url)
const android = fileURLToPath(new URL('android/', mobile))
const windows = process.platform === 'win32'
const runner = windows ? (process.env.ComSpec || 'cmd.exe') : 'sh'
const args = windows ? ['/d', '/c', 'gradlew.bat'] : ['./gradlew']
const build = spawnSync(runner, [...args, ':app:assembleDebug', '--console=plain'], {
    cwd: android, stdio: 'inherit', windowsHide: true,
})
if (build.error) throw build.error
if (build.status !== 0) process.exit(build.status ?? 1)

const { versionName } = JSON.parse(readFileSync(new URL('src/manifest.json', mobile), 'utf8'))
const apk = new URL('android/app/build/outputs/apk/debug/app-debug.apk', mobile)
const destination = new URL(`dist/eve-sentry-${versionName}-debug.apk`, mobile)
copyFileSync(apk, destination)
console.log(fileURLToPath(destination))
