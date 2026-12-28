# EVE Sentry 移动预警客户端

微信小程序、Android 和 iOS 共用这一套 uni-app 工程。连接预警服务后即可查看当前有敌对活动的星系、服务端确认的人数和人员名单。

界面预览使用本地测试数据。[连接设置](docs/connect.png) · [星系预警](docs/alerts.png)

## 安装 Android 测试版

把 `eve-sentry-0.1.0-debug.apk` 传到手机并打开，按系统提示完成安装。应用名称为 **EVE Sentry**，测试包名为 `io.github.xiaqijun.evesentry.test`。打开后按下方步骤连接自己的预警服务。通过 USB 测试时也可使用 `adb install -r dist/eve-sentry-0.1.0-debug.apk`。

## 连接与关注

1. 独立版在 Sentry「用户管理」创建用户并复制设备密钥。SeAT 版使用同时具有 `alert`（预警）和 `monitor`（监控）权限的设备密钥，由 SeAT 管理计费规则。
2. 微信小程序使用构建时配置的服务器地址，只需填写密钥。开启“在此设备记住密钥”并成功连接后，密钥会保存在当前微信小程序的本地缓存。下次打开仍需点击“连接服务”。关闭开关或服务器拒绝该密钥后，客户端会清除这份本地记录。App 和浏览器版还需要填写服务器的 HTTPS 地址（协议、域名及可选端口），密钥只保留在当前运行会话。
3. “星系预警”按敌对人数排序。“实时情报”按最近观测时间列出当前人员信息与频道观察。频道可以报告尚未出现敌对计数的星系。图标已经触发预警时，名单可能仍在等待身份确认。“监控节点”显示采集窗口的星系和在线状态，已开始监控但尚未上报星系的窗口会显示等待识别。
4. 点星系旁的“关注”，或在“我的关注”输入星系名称，可通过“仅看关注”筛选。保持页面在前台时，关注星系新出现敌对或人数增加会弹出提示。首次连接、返回前台或超过 30 秒未同步时先建立当前状态。关注列表和上次成功连接的地址保存在本机。

## 数据更新

页面打开期间约每 5 秒刷新一次。支持事件回放的服务器会补回两次刷新间的短暂敌情。关注星系已经清空时只提示“曾出现”，不会恢复旧人数。同一轮的多次变化合并提醒。页面进入后台会停止请求、取消正在进行的同步并清除屏幕上的实时状态。手机锁屏或小程序关闭期间没有系统推送。

客户端读取 `GET /api/v1/events?bootstrap=1&heartbeat=0&timeout=0`。每次用完整 `bootstrap` 替换上次结果，从 `map.systems` 读取人数，从 `hostile_personnel` 读取当前名单。采集失联或超出监控范围的星系会消失。“暂无预警”只代表当前监控范围内没有可展示的敌情。网络错误会标明上次同步时间，密钥失效会清空数据并要求重新连接。

首次同步和前台持续使用时，客户端按约 10 秒间隔向 `POST /api/v1/clients/heartbeats` 发送 `client_type=alert_client` 心跳。认证使用 HTTPS 请求的 Bearer 头。接口行为见[预警接入指南](../../docs/alert-api.md)和[SeAT 认证与在线用量协议](../../docs/api-reference.md)。

## 开发与打包

在本目录使用 Node.js 22 或更高版本及 npm。`npm test` 包含跨组件 HTTP 测试，该测试优先使用仓库根目录的 Python 虚拟环境。服务端依赖的安装方式见[仓库开发说明](../../README.md)。

```sh
npm ci
npm test
```

### 配置微信小程序

将 `.env.example` 复制为 `.env.local`，把 `SENTRY_WECHAT_APP_ID` 改为自己的 AppID，把 `SENTRY_WECHAT_SERVER_URL` 改为自己的 HTTPS 服务端地址，例如 `https://sentry.example.com`。在微信公众平台将同一地址加入 request 合法域名，再运行 `npm run build:mp-weixin`。开发模式使用 `npm run dev:mp-weixin`，修改配置后重新启动。

| 目标 | 如何运行 |
| --- | --- |
| 微信小程序 | 按下方配置 AppID 和服务器地址，再构建并用微信开发者工具导入 `dist/build/mp-weixin`。 |
| Android 测试 APK | 配置 JDK 21 的 `JAVA_HOME` 和 Android SDK 的 `ANDROID_HOME`，安装 SDK Platform 35 与 Build Tools 34.0.0。运行 `npm run build:apk`，生成 `dist/eve-sentry-<版本号>-debug.apk`。构建使用工程内的 Gradle Wrapper 和本机 Android 调试签名。手机上覆盖安装后续版本需要使用同一签名。 |
| uni-app 原生资源（Android / iOS） | 使用 HBuilderX 打开本目录，配置 DCloud AppID 后运行至手机或模拟器。`npm run build:app` 的产物位于 `dist/build/app`；使用该路线发行 APK / IPA 还需设置包标识及对应签名。 |
| 浏览器调试 | 使用 `npm run dev:h5` 启动，或用 `npm run build:h5` 生成静态资源。浏览器遵守同源策略，调试跨域 HTTPS 服务时需要该服务允许对应来源、请求头与方法。 |

构建与发行操作可查阅 [uni-app 工程结构](https://uniapp.dcloud.net.cn/tutorial/project.html)和[官方 CLI 文档](https://uniapp.dcloud.net.cn/worktile/CLI.html)。

Android 测试 APK 将同一套页面打包到 Capacitor 本地 WebView。HTTPS 请求由原生 HTTP 客户端发送，页面退到后台即停止轮询和心跳，并丢弃在途请求的迟到回包。服务端地址和设备密钥均由使用者在手机端填写。
