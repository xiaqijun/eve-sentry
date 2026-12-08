# SeAT 接入与结算

| 模式 | 客户端密钥签发方 |
| --- | --- |
| 独立版 | Sentry「用户管理」，创建用户时自动签发，每个账号一把有效密钥 |
| SeAT 版 | GloryNavy_Seat，Sentry 可同步昵称 |

接入需要启用了 Sentry 模块的兼容平台，例如 [GloryNavy_Seat](https://github.com/xiaqijun/GloryNavy_Seat)。如果你的 SeAT 页面没有 `/sentry` 和「Sentry 接入设置」，请先确认所用版本是否带有兼容模块。[配套接入说明](https://github.com/xiaqijun/GloryNavy_Seat/blob/main/docs/integrations/sentry-keys.zh-CN.md)

两种模式的 Web 管理员均通过 Sentry 本地账号登录。

## 网页配置

1. **Sentry**。「SeAT 接入」复制现有服务令牌并启用接入。首次接入时点「更新令牌」生成。
2. **SeAT**。在 `/sentry` 打开「Sentry 接入设置」，填入自己的 Sentry HTTPS 地址（如 `https://sentry.example.com`）和同一枚令牌，点「测试并保存」。
3. **确认结果**。在 Sentry 查看鉴权日志，再到 SeAT 签发客户端密钥并填入 Windows 客户端。

服务令牌用于两端鉴权，轮换时在两端同步更新。客户端填写该模式签发的设备密钥。[鉴权约定](authentication.md#seat-业务认证) · [接口参考](api-reference.md#web-管理员切换-seat-接入)

## 日志

| Sentry 日志 | 显示内容 |
| --- | --- |
| 接入 | 时间、操作人或可确认的归属账号 |
| 消费 | 时间、账号和预警用时 |
| 异常 | 时间、失败原因和可关联账号 |

金额和余额在 SeAT 的 exchange 查看。

## 计量和结算

- **预警消费**按认证在线时长和所选中心星系计算。同一客户端的同一时段内，每个中心星系计一份。未选角色和邻近星系不计费。
- **监控奖励**按各星系主节点的有效贡献时间计算。备用节点接任主节点后开始计量。
- 收费默认关闭。暂停期间的用量恢复后不补扣。SeAT 按生效价格入账，Sentry 按区间去重。

验收时核对 Sentry 用量、星系归因及 SeAT 游标和入账。[服务间接口](api-reference.md#seat-预警时间上报协议认证心跳在线时长默认关闭)
