# 自建 EVE 军团零安预警网

军团成员用 Windows 客户端上报零安敌情，队友可在 Web 星图上查看敌对人数和名单，通过浮窗接收附近星系的预警。

EVE Sentry 默认安装独立版，无需 SeAT。安装完成后，在管理台创建用户、复制设备密钥，再连接 Windows 客户端。

| 安装方式 | 环境 |
| --- | --- |
| Docker Compose | Linux，已安装 Docker 和 Compose。使用 systemd 的 Debian 或 Ubuntu 可由脚本按需安装 Docker。 |
| Linux 二进制 | 使用 systemd 的 Debian 12+ 或 Ubuntu 22.04+，支持 amd64 和 arm64。 |

首次安装需联网下载依赖和星图数据。两种方式都会启动 Sentry、PostgreSQL 和 Web 管理台。

## 选择访问方式

- **本机试用**。管理台监听 `http://127.0.0.1:8080`。在远程 Linux 主机上试用时，可以用 SSH 转发到自己的电脑。
- **公网部署**。先解析域名，确认 TCP 80、443 可用，再在首次安装命令末尾加 `--domain sentry.example.com`。Caddy 会申请并续签 HTTPS 证书。

[已有安装换域名](https://github.com/xiaqijun/eve-sentry/blob/main/docs/server-operations.md#变更域名)

## Docker Compose 安装

```bash
git clone https://github.com/xiaqijun/eve-sentry.git
cd eve-sentry
bash scripts/install-server.sh
```

自动安装 Docker 需要 sudo 或 root 权限，脚本使用 Docker 官方软件源。查看初始密码时运行 `bash scripts/install-server.sh --password`。

## Linux 二进制安装

安装脚本 `install.sh` 随二进制包分发。下载 `server-v1.0.0` 中同一架构的安装包和校验文件，放在同一目录。

| 架构 | 安装包 | SHA-256 校验文件 |
| --- | --- | --- |
| amd64 | [下载 amd64 安装包](https://github.com/xiaqijun/eve-sentry/releases/download/server-v1.0.0/eve-sentry-server-linux-amd64.tar.gz) | [下载 amd64 校验文件](https://github.com/xiaqijun/eve-sentry/releases/download/server-v1.0.0/eve-sentry-server-linux-amd64.tar.gz.sha256) |
| arm64 | [下载 arm64 安装包](https://github.com/xiaqijun/eve-sentry/releases/download/server-v1.0.0/eve-sentry-server-linux-arm64.tar.gz) | [下载 arm64 校验文件](https://github.com/xiaqijun/eve-sentry/releases/download/server-v1.0.0/eve-sentry-server-linux-arm64.tar.gz.sha256) |

以下以 amd64 为例。ARM64 主机将文件名中的 `amd64` 换成 `arm64`。

```bash
sha256sum -c eve-sentry-server-linux-amd64.tar.gz.sha256 &&
tar -xzf eve-sentry-server-linux-amd64.tar.gz &&
sudo bash eve-sentry-server/install.sh
```

查看初始密码时运行 `sudo bash /opt/eve-sentry-binary/install.sh --password`。安装脚本可重跑同一版本。[升级与迁移](https://github.com/xiaqijun/eve-sentry/blob/main/docs/server-operations.md#升级和迁移)

## 上线顺序

1. 打开安装脚本输出的地址，使用 `admin` 和初始密码登录。
2. 在「用户管理」新建用户，从列表复制自动签发的设备密钥。[界面图解](https://github.com/xiaqijun/eve-sentry/blob/main/docs/web-console.md#创建设备密钥)
3. 在 [Windows 客户端](https://evesentrydownload.kisectool.com/docs/client)填入地址和设备密钥，选择位于服务端监控范围内的**零安角色**，框选本地频道成员列表，点「开始监控」。
4. 打开 Web「星图态势」，点角色所在星系，确认在线列表中有该角色，节点显示「监控中」。有敌对时，在该节点查看敌对人数和已识别的名单。

远程试用时，在运行浏览器或 Windows 客户端的电脑上建立转发，再填入 `http://127.0.0.1:8080`。

```bash
ssh -N -L 127.0.0.1:8080:127.0.0.1:8080 user@sentry-host.example.com
```

## 监控范围

管理员在 Web「星图态势 → 监控范围」选择星域，也可单独包含或排除星系。排除项优先。例如，选中整片星域后再排除一个星系，这个星系里的窗口仍可本地识别，敌情不会同步到军团星图。

只有确认属于零安的星系才能上报常规敌情。关闭区域限制也不会开放高安、低安或位置未知的窗口。多开时逐个角色判断，详见[监控范围规则](https://github.com/xiaqijun/eve-sentry/blob/main/docs/monitoring-regions.md)。

军团监控范围决定**哪些星系能上报**，成员的预警跳数决定**附近哪些敌情会提醒自己**。如果星图有敌情但队友没收到，请先[核对浮窗角色和星门跳数](https://evesentrydownload.kisectool.com/docs/alerts#检查角色和预警跳数)。

## 可选接入

### 从 Web 管理台接入 SeAT

已启用 Sentry 模块的兼容部署可在 SeAT 签发设备密钥。[SeAT 接入与结算](https://github.com/xiaqijun/eve-sentry/blob/main/docs/seat-integration.md)

### 通知

在「设置 → BOT 接入」配置 QQ 或飞书。QQ 需要另行准备机器人 PostgreSQL 数据库和 Redis。[通知配置](https://github.com/xiaqijun/eve-sentry/blob/main/docs/web-console.md#账号与通知)

### 公共 ESI Gateway

先在服务端启动配置中启用网关，再从「ESI 网关观测」测试连接。[网关部署与接入](https://github.com/xiaqijun/eve-sentry/blob/main/esi-gateway/docs/operations.md#快速接入)

## 验证与维护

安装脚本会检查管理台代理后的 `/api/readyz`。手动验证时，按访问方式选择地址。

```bash
# 本机试用
curl --fail http://127.0.0.1:8080/api/readyz

# 公网部署，替换为自己的域名
curl --fail https://sentry.example.com/api/readyz
```

[日志、备份与源码部署](https://github.com/xiaqijun/eve-sentry/blob/main/docs/server-operations.md)

<a id="受保护的-esi-转发切换"></a>

[受保护的 ESI 转发切换](https://github.com/xiaqijun/eve-sentry/blob/main/docs/server-operations.md#受保护的-esi-转发切换)
