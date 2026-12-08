"use client";

import Image from "next/image";
import { ArrowUpRight, BellRing, Monitor, Waypoints } from "lucide-react";
import { useRef, useState, type KeyboardEvent } from "react";

const previews = [
  {
    id: "map",
    label: "Web 星图",
    icon: Waypoints,
    src: "/docs/images/web-starmap.png",
    width: 1370,
    height: 820,
    alt: "星图中显示在线节点、敌对人数和识别出的飞行员",
  },
  {
    id: "overlay",
    label: "Windows 浮窗",
    icon: Monitor,
    src: "/docs/images/windows-alert-overlay.png",
    width: 1178,
    height: 664,
    alt: "游戏内预警浮窗显示角色所在位置和范围内来敌的星系",
  },
  {
    id: "qq",
    label: "QQ 通知",
    icon: BellRing,
    src: "/docs/images/qq-hostile-notice-preview.png",
    width: 645,
    height: 444,
    alt: "QQ 来敌通知示例，包含敌对人数、飞行员名单和星系",
  },
];

export function ProductPreview() {
  const [active, setActive] = useState(0);
  const tabs = useRef<(HTMLButtonElement | null)[]>([]);

  function onTabKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    let next: number;
    switch (event.key) {
      case "ArrowRight":
        next = (index + 1) % previews.length;
        break;
      case "ArrowLeft":
        next = (index + previews.length - 1) % previews.length;
        break;
      case "Home":
        next = 0;
        break;
      case "End":
        next = previews.length - 1;
        break;
      default:
        return;
    }
    event.preventDefault();
    setActive(next);
    tabs.current[next]?.focus();
  }

  return (
    <div id="product-preview" className="home-preview">
      <div className="home-preview-tabs" role="tablist" aria-label="产品界面演示">
        {previews.map(({ id, label, icon: Icon }, index) => (
          <button
            key={id}
            ref={(element) => { tabs.current[index] = element; }}
            id={"preview-tab-" + id}
            type="button"
            role="tab"
            aria-selected={active === index}
            aria-controls={"preview-panel-" + id}
            tabIndex={active === index ? 0 : -1}
            onClick={() => setActive(index)}
            onKeyDown={(event) => onTabKeyDown(event, index)}
          >
            <Icon size={16} aria-hidden="true" />
            <span>{label}</span>
          </button>
        ))}
      </div>
      {previews.map(({ id, label, src, width, height, alt }, index) => (
        <div
          key={id}
          id={"preview-panel-" + id}
          role="tabpanel"
          aria-labelledby={"preview-tab-" + id}
          hidden={index !== active}
        >
          <div className="home-preview-stage" data-preview={id}>
            <Image
              src={src}
              alt={alt}
              width={width}
              height={height}
              priority={index === 0}
              sizes="(max-width: 800px) 100vw, 58vw"
            />
          </div>
          <div className="home-preview-caption">
            <span>演示数据</span>
            <a href={src} target="_blank" rel="noreferrer" aria-label={"查看" + label + "原图（在新标签页打开）"}>
              查看原图 <ArrowUpRight size={14} aria-hidden="true" />
            </a>
          </div>
        </div>
      ))}
    </div>
  );
}
