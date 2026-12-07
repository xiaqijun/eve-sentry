# EVE Sentry

**EVE Online 预警监控网**

Windows 客户端识别本地频道的敌对标记，服务端汇总各星系的敌情。Web 星图实时更新，预警可推送到 Windows 浮窗、QQ 和飞书。

[Windows 下载](https://github.com/xiaqijun/eve-sentry/releases/latest) · [服务端部署](#服务器端) · [文档](docs/README.md)

## 界面预览

[![Web 星图展示 R-YWID 的敌对名单、监控节点和邻近星系](docs/images/web-starmap.png)](docs/images/web-starmap.png)

*Web 星图使用演示数据，星门连线来自 EVE 官方 SDE。*

<details>
<summary>Windows 预警浮窗和 QQ 来敌通知</summary>

[![Windows 预警浮窗](docs/images/windows-alert-overlay.png)](docs/images/windows-alert-overlay.png)

[![QQ 来敌通知中的星系、人数和名单](docs/images/qq-hostile-notice-preview.png)](docs/images/qq-hostile-notice-preview.png)

QQ 通知为机器人消息的渲染示例。

</details>

## 快速开始

### Windows 客户端

军团已有服务器时，向管理员获取地址和设备密钥。[下载 Windows 便携包](https://github.com/xiaqijun/eve-sentry/releases/latest)并解压，运行 `EVE-Sentry-Monitor.exe`，填入地址和密钥。

- **上报敌情**。把 EVE 切到窗口化或无边框模式，在「监控窗口」菜单勾选游戏窗口，框选本地频道成员列表。预览确认后点「开始监控」。在服务端监控范围内，节点会出现在星图上。
- **接收预警**。点「开启预警」，选择角色和预警范围。浮窗显示该角色当前星系周围设定跳数内的敌情。

[Windows 操作手册](client/docs/client.md)

### 服务器端

Docker 和二进制安装任选其一。安装脚本会启动情报服务、PostgreSQL 和 Web 管理台，并下载星图数据。本机试用可省略 `--domain`，打开 `http://127.0.0.1:8080`。公网部署时，把示例域名换成指向本机的域名，开放 TCP 80 和 443，脚本会配置 HTTPS。

#### Docker 快装

使用 systemd 的 Debian 或 Ubuntu 主机可以由脚本安装 Docker Engine 和 Compose。首次安装系统软件包需要 sudo 或 root 权限。已有 Docker 和 Compose 的 Linux 主机可直接运行。

```bash
git clone https://github.com/xiaqijun/eve-sentry.git
cd eve-sentry
bash scripts/install-server.sh --domain sentry.example.com
```

在仓库根目录运行 `bash scripts/install-server.sh --password` 查看初始密码。

#### Linux 二进制快装

适用于使用 systemd 的 Debian 12+ 或 Ubuntu 22.04+。下载服务端压缩包及校验文件，在下载目录执行。ARM64 主机把文件名中的 `amd64` 换成 `arm64`。[服务器发行包](https://github.com/xiaqijun/eve-sentry/releases?q=server-v) · [CI 构建](https://github.com/xiaqijun/eve-sentry/actions/workflows/server-quickstart.yml)

```bash
sha256sum -c eve-sentry-server-linux-amd64.tar.gz.sha256
tar -xzf eve-sentry-server-linux-amd64.tar.gz
sudo bash eve-sentry-server/install.sh --domain sentry.example.com
```

运行 `sudo bash /opt/eve-sentry-binary/install.sh --password` 查看初始密码。

#### 首次登录

安装脚本会检查 `/api/readyz` 并输出管理台地址。用 `admin` 和初始密码登录后，到「用户管理」新建用户并复制该用户的设备密钥。团队也可以接入已有的 SeAT，由 SeAT 签发密钥。[部署手册](docs/server-deployment.md) · [SeAT 接入](docs/seat-integration.md)

## 监控与预警

- Windows 客户端可同时监控多个游戏窗口。在本机识别敌对标记后，先上报人数，再补充识别出的角色名单。
- 服务端按星系汇总情报。同一星系由主节点上报的敌情为准，主节点下线时可由备用节点接替。团队可按星域或星系设置零安监控范围。[监控范围](docs/monitoring-regions.md)
- 星图显示在线角色、监控状态和敌对名单。浮窗按所选角色周边的跳数提醒，QQ 和飞书可接收来敌、敌对事件和清空通知。QQ 群支持查询星系人员。[通知配置](docs/server-deployment.md#上线顺序)

军团也可以通过[频道日志客户端](docs/channel-client.md)接入已有的情报频道。

## 仓库组件

| 目录 | 用途 |
| --- | --- |
| [`client/`](client/README.md) | Windows 监控、预警浮窗和频道日志客户端 |
| [`app/server/`](app/server/) | 选取监控节点、汇总各星系的情报并提供实时 API |
| [`frontend/`](frontend/) | Web 星图和管理台，随服务端安装 |
| [`bot/`](bot/README.md) | 随服务端运行的 QQ 机器人，可按需启用 |
| [`esi-gateway/`](esi-gateway/README.md) | 可单独部署的公共 ESI 转发与缓存 |
| [`download-site/`](download-site/README.md) | 客户端下载、更新入口和用户手册 |

飞书和 SeAT 接入在 Web 管理台配置。QQ 需要机器人数据库和 Redis。[管理台指南](docs/web-console.md)

## 开发与反馈

[本地开发和测试](docs/monorepo-development.md) · [系统架构](docs/architecture.md) · [API 参考](docs/api-reference.md) · [提交问题](https://github.com/xiaqijun/eve-sentry/issues)

反馈时请附上客户端或服务端版本、复现步骤和相关日志。

## 许可证

[GPL-3.0-only](LICENSE) · [第三方许可说明](THIRD_PARTY_NOTICES.md)
