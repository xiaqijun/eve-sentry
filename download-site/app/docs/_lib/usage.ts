export const productSummary =
  "EVE Sentry 是《星战前夜》（EVE Online）的第三方开源预警软件。Windows 客户端监控本地频道，军团可自建零安预警网，在星图上共享敌情。";

export const usageModes = [
  {
    name: "本地监控",
    capture: true,
    connect: false,
    result: "识别当前窗口的敌对人数和名单",
    href: "/docs/client#开始监控",
  },
  {
    name: "团队上报",
    capture: true,
    connect: true,
    result: "把监控范围内的零安敌情同步到星图",
    href: "/docs/server#上线顺序",
  },
  {
    name: "只收预警",
    capture: false,
    connect: true,
    result: "按角色和星门跳数接收浮窗提醒",
    href: "/docs/client#开启预警",
  },
];

export const requirements = {
  client: "Windows 10/11 x64，解压便携包即可运行。每个游戏窗口单独框选。",
  server: "Linux 可用 Docker Compose 部署，也可安装 amd64 或 arm64 二进制包。",
};
