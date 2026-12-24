# EVE Sentry

**EVE Online 本地频道监控与零安预警**

监控多个角色的本地频道，把敌情汇到一张星图。发现敌对时先上报人数，识别后补上名单。队友可在 Web 星图、Windows 浮窗、QQ 和飞书查看预警。

[官网](https://evesentrydownload.kisectool.com/) · [下载 Windows 客户端](https://evesentrydownload.kisectool.com/download/latest) · [在线手册](https://evesentrydownload.kisectool.com/docs) · [自建服务器](#服务器端) · [项目文档](docs/README.md)

[![Web 星图演示，显示敌对星系、监控节点和人员名单](docs/images/web-starmap.png)](docs/images/web-starmap.png)

*Web 星图，演示数据。*

<details>
<summary>查看 Windows 预警浮窗和 QQ 通知</summary>

[![Windows 预警浮窗](docs/images/windows-alert-overlay.png)](docs/images/windows-alert-overlay.png)
[![QQ 来敌和敌对事件的通知示例](docs/images/qq-hostile-notice-preview.png)](docs/images/qq-hostile-notice-preview.png)

*QQ 图为通知样式示例。*

</details>

## 快速开始

### 服务器端

**Docker 安装**。脚本可在使用 systemd 的 Debian 和 Ubuntu 上按需安装 Docker。已有 Docker 和 Compose 的 Linux 主机可直接运行。

```bash
git clone https://github.com/xiaqijun/eve-sentry.git
cd eve-sentry
bash scripts/install-server.sh
```

**Linux 二进制安装**。适用于 Debian 12+ 或 Ubuntu 22.04+。下载 `server-v1.0.0` 中同一架构的安装包和校验文件，放在同一目录。

| 架构 | 安装包 | SHA-256 校验文件 |
| --- | --- | --- |
| amd64 | [下载 amd64 安装包](https://github.com/xiaqijun/eve-sentry/releases/download/server-v1.0.0/eve-sentry-server-linux-amd64.tar.gz) | [下载 amd64 校验文件](https://github.com/xiaqijun/eve-sentry/releases/download/server-v1.0.0/eve-sentry-server-linux-amd64.tar.gz.sha256) |
| arm64 | [下载 arm64 安装包](https://github.com/xiaqijun/eve-sentry/releases/download/server-v1.0.0/eve-sentry-server-linux-arm64.tar.gz) | [下载 arm64 校验文件](https://github.com/xiaqijun/eve-sentry/releases/download/server-v1.0.0/eve-sentry-server-linux-arm64.tar.gz.sha256) |

以下以 amd64 为例。

```bash
sha256sum -c eve-sentry-server-linux-amd64.tar.gz.sha256 &&
tar -xzf eve-sentry-server-linux-amd64.tar.gz &&
sudo bash eve-sentry-server/install.sh
```

打开安装脚本输出的地址，用 `admin` 和初始密码登录。在「用户管理」新建用户并复制设备密钥。

[本机试用与公网部署](docs/server-deployment.md#选择访问方式) · [源码部署](docs/server-operations.md#源码部署) · [SeAT 与通知接入](docs/server-deployment.md#可选接入)

### Windows 客户端

1. 解压完整便携包并运行 `EVE-Sentry-Monitor.exe`。填入自建服务端地址和刚复制的设备密钥。
2. 勾选监控范围内的零安角色窗口，框选本地频道成员列表，点「开始监控」。在 Web「星图态势」打开角色所在星系，确认角色在线且节点显示「监控中」。有敌对时，可在同一节点查看人数和名单。
3. 需要 Windows 浮窗提醒时，点「开启预警」，选择角色和预警范围。

[Windows 操作指南](client/docs/client.md)

## 仓库组件

| 组件 | 用途 |
| --- | --- |
| [Windows 客户端](client/README.md) | 多窗口监控、星图预警浮窗、频道日志上传 |
| [移动预警客户端](client/mobile/README.md) | 手机端查看当前敌情、关注星系和接收前台提醒 |
| [情报服务端](app/server/) | 按星系汇总敌情，主节点离线时由备用节点接替 |
| [Web 管理台](docs/web-console.md) | 实时星图、敌对名单、监控范围和账号管理 |
| [通知](bot/README.md) | QQ 和飞书接收来敌、敌对事件和清空通知 |
| [ESI Gateway](esi-gateway/README.md) | 可独立部署的公共 ESI 网关 |
| [下载站](download-site/README.md) | 客户端下载、更新和在线手册 |

## 反馈与贡献

反馈问题时，请提供版本、复现步骤和必要的脱敏截图。

[提交 Issue](https://github.com/xiaqijun/eve-sentry/issues) · [开发与测试](docs/monorepo-development.md) · [API 文档](docs/api-reference.md)

## 许可证

[GPL-3.0-only](LICENSE) · [第三方许可](THIRD_PARTY_NOTICES.md)
