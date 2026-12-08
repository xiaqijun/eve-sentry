# 历史归档

[当前文档](../README.md)

## 发布记录

- [1.0.72 联动发布](release-1.0.72.md)
- [1.0.73 实时视图与重连](release-1.0.73.md)
- [1.0.74 服务端补丁](release-1.0.74.md)
- [1.0.75 SeAT 客户端兼容](release-1.0.75.md)

## 实施记录

原项目备用链路的源地址切换由 [ESI Transport Rollout](../../.github/workflows/configure-esi-transport.yml) 的 `prefer-old-source` 和 `restore-route` 操作维护。规则针对当时的网络拓扑，重启不保留。运维参数从[受保护配置](../server-operations.md#受保护的-esi-转发切换)读取。

- [SeAT 接入历史方案](seat-integration-plan.md)
- [2026-09-11 人员档案压测](personnel-refresh-load-test-2026-09-11.md)
- [GitCode 发布镜像记录](gitcode-release-mirror.md)
