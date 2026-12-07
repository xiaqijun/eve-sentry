# SeAT 接入与结算

Sentry 支持独立版和 SeAT 版。独立版在「用户管理」创建账号时自动签发客户端密钥，每个账号只有一把有效密钥。
SeAT 版使用 GloryNavy_Seat 签发的客户端密钥，Sentry 可同步并展示 SeAT 昵称。两种模式的 Web 管理员均通过
Sentry 本地账号登录。

## 网页配置

1. Sentry 管理员打开「SeAT 接入」，复制已配置的服务令牌并启用接入。首次配置可选择「更新令牌」生成，再连通 SeAT。
2. 在 SeAT 的 `/sentry` 打开「Sentry 接入设置」，填写 SeAT 能访问的 Sentry HTTPS 地址和同一枚服务令牌，选择「测试并保存」。
3. 核对接入和鉴权结果。Sentry 的接入日志记录操作人或可确认的归属账号；消费日志显示预警用时；异常日志记录时间、
   原因和可关联账号。币额和余额由 SeAT 的 exchange 管理。

更换服务令牌时需在两端同步新值。服务令牌只用于服务间调用，客户端使用各自签发的密钥。
管理员接口与服务间鉴权参见[认证说明](authentication.md#seat-业务认证)和
[Web 管理员切换 SeAT 接入](api-reference.md#web-管理员切换-seat-接入)。

## 计量和结算

- **预警消费**按认证客户端的有效在线时长计量，并按预警选择的中心星系归因。客户端在
  `details.alert_scope` 明确上报范围，服务端按地图校验。一个星系只生成一份该区间的用量；
  多选时按各星系分别生成。未选账号、邻近星系和其他机器的监控范围不加入用量。
- **监控奖励**使用每个星系主节点的确认贡献区间。备用节点进入主位后才产生新的主节点贡献。
- **区间幂等**按账号、密钥、客户端、星系及时间边界隔离。认证、连接和范围修订变化会切断原区间。缺少有效星系
  归因的记录不创建新费用，重复提交按原身份重放。
- SeAT 根据 UTC 区间秒数和生效的小时价格入账或扣款，Sentry 记录用量。关闭收费期间继续维持暂停保护，
  恢复后不补扣暂停期间的用量。默认关闭收费，由 SeAT 管理员启用。

| 服务间接口 | 用途 |
| --- | --- |
| `GET /api/v1/integrations/seat/auth-check` | 核对服务鉴权 |
| `PUT /api/v1/integrations/seat/account-nicknames` | 同步客户端账号昵称 |
| `GET/PUT /api/v1/integrations/seat/alert-consumption` | 读取或同步收费开关 |
| `GET /api/v1/integrations/seat/monitor-contributions` | 导出主节点监控贡献 |
| `GET /api/v1/integrations/seat/client-usage` | 导出认证客户端用量 |

上线验收同时检查有效区间、星系归因、SeAT 游标和 exchange 入账。范围归因需要 Windows 客户端 1.0.78 或更高版本。
已结算记录与历史币账沿用原幂等身份。

[早期接入设计与账目验收记录](seat-integration-plan.md)
