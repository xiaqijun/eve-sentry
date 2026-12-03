import { useEffect, useRef, useState } from "react";
import { ChevronRight, Crosshair, ExternalLink, Orbit, Radio, UserRound, Users, Waypoints, X } from "lucide-react";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/mira/avatar";
import { Button } from "@/components/ui/mira/button";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia } from "@/components/ui/mira/empty";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/mira/sheet";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/mira/tabs";
import type { TacticalGraphNode, TacticalHostileIntel } from "./tacticalGraph";
import "./system-inspector.css";

interface InspectorProps {
  system: TacticalGraphNode;
  neighbors: Array<{ name: string; systemId: number; online: number; hostiles: number | null }>;
  onSelect: (systemId: number) => void;
  onClose: () => void;
  restoreFocus: () => void;
}

function PilotFace({ name, id }: { name: string; id: number | null }) {
  return <Avatar aria-hidden="true" className="system-pilot-face">
    {id && <AvatarImage alt="" loading="lazy" decoding="async" referrerPolicy="no-referrer"
      src={`https://images.evetech.net/characters/${id}/portrait?size=64`} />}
    <AvatarFallback>{name.split(/\s+/).map(word => word[0]).slice(0, 2).join("").toUpperCase()}</AvatarFallback>
  </Avatar>;
}

function SystemTitle({ system }: Pick<InspectorProps, "system">) {
  const monitoring = system.onlinePilots?.some(pilot => pilot.monitoring);
  return <span className="system-title">
    <span className="system-title-orbit"><Orbit size={24} aria-hidden="true" /></span>
    <span><strong>{system.name}</strong><small>
      {[system.region, monitoring ? "监控中" : "无在线监控"].filter(Boolean).join(" · ")}
    </small></span>
  </span>;
}

function SystemRoster({ system, neighbors, onSelect }: Pick<InspectorProps, "system" | "neighbors" | "onSelect">) {
  const [choice, setChoice] = useState<"online" | "hostile" | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const onlineControl = useRef<HTMLButtonElement>(null);
  const online = system.onlinePilots ?? [];
  const known = system.currentHostileKnown ?? (system.hostileCount > 0);
  const roster = choice ?? (system.hostileCount > 0 ? "hostile" : "online");
  const hostiles = known ? (system.hostileMembers ?? []).slice(0, system.hostileCount) : [];
  const unresolved = known ? Math.max(0, system.hostileCount - hostiles.length) : 0;
  const personKey = (person: TacticalHostileIntel) => String(person.characterId ?? person.name.toLowerCase());
  const detail = roster === "hostile" ? hostiles.find(person => personKey(person) === expanded) : undefined;
  const empty = roster === "online" ? online.length === 0 : hostiles.length === 0 && unresolved === 0;
  const previewOnline = choice === null && roster === "hostile" && !detail && online.length > 0
    && hostiles.length + Number(unresolved > 0) <= 3;
  const rosterContent = <>
    {empty ? <Empty className="system-roster-empty" role="status">
      <EmptyHeader>
        <EmptyMedia variant="icon">{roster === "online" ? <UserRound aria-hidden="true" /> : <Radio aria-hidden="true" />}</EmptyMedia>
        <EmptyDescription>{roster === "online" ? "暂无在线角色" : known ? "暂无来敌" : "暂无敌情数据"}</EmptyDescription>
      </EmptyHeader>
    </Empty> : <ul className="system-roster-list" aria-label={roster === "online" ? "在线角色" : "敌对人员"}>
      {roster === "online" ? online.map(pilot => <li key={pilot.characterId ?? pilot.name}>
        <PilotFace name={pilot.name} id={pilot.characterId} /><span className="system-pilot-caption">{pilot.name}
          <small>{[pilot.monitoring ? "监控中" : "", pilot.alerts == null ? "" : pilot.alerts ? "预警开" : "预警关"].filter(Boolean).join(" · ")}</small>
        </span>
      </li>) : hostiles.map(person => <li key={personKey(person)}>
        <Button type="button" variant="ghost" className="system-person" aria-expanded={detail === person}
          onClick={() => setExpanded(detail === person ? null : personKey(person))}>
          <PilotFace name={person.name} id={person.characterId} /><span className="system-pilot-caption">{person.name}</span>
        </Button>
      </li>)}
      {roster === "hostile" && unresolved > 0 && <li aria-label={`${unresolved} 人待识别`}>
        <strong className="system-pending-count">+{unresolved}</strong><span>待识别</span>
      </li>}
    </ul>}
    {previewOnline && <Button type="button" variant="ghost" className="system-online-preview" aria-label={`查看全部 ${online.length} 名在线角色`}
      onClick={() => { setChoice("online"); onlineControl.current?.focus({ preventScroll: true }); }}>
      <span className="system-preview-heading"><Users size={15} aria-hidden="true" />在线角色
        <span>{online.length}</span><ChevronRight size={14} aria-hidden="true" />
      </span>
      <span className="system-preview-faces">
        {online.slice(0, online.length > 4 ? 3 : 4).map(pilot => <span key={pilot.characterId ?? pilot.name}>
          <PilotFace name={pilot.name} id={pilot.characterId} /><span className="system-preview-name">{pilot.name}</span>
        </span>)}
        {online.length > 4 && <span className="system-preview-more">+{online.length - 3}</span>}
      </span>
    </Button>}
  </>;
  return <>
    <Tabs className="system-roster-tabs" value={roster} onValueChange={kind => {
      if (kind !== "online" && kind !== "hostile") return;
      setChoice(kind);
      setExpanded(null);
    }}>
      <TabsList className="system-roster-switch" aria-label="人员名单">
        {(["online", "hostile"] as const).map(kind => {
          const isOnline = kind === "online";
          const Icon = isOnline ? Users : Crosshair;
          const label = isOnline ? "在线" : "敌对";
          const count = isOnline ? online.length : known ? system.hostileCount : "—";
          return <TabsTrigger key={kind} ref={isOnline ? onlineControl : undefined} value={kind} data-kind={kind}
            aria-label={`${label} · ${count === "—" ? "未知" : count + " 人"}`}>
            <Icon data-icon="inline-start" aria-hidden="true" />{label}<strong>{count}</strong>
          </TabsTrigger>;
        })}
      </TabsList>
      <TabsContent value="online" className="system-roster-scroll">{roster === "online" && rosterContent}</TabsContent>
      <TabsContent value="hostile" className="system-roster-scroll">{roster === "hostile" && rosterContent}</TabsContent>
    </Tabs>
    {detail && <div className="system-person-details">
      <strong>{detail.name}</strong>
      <dl><dt>军团</dt><dd>{detail.corporation || "—"}</dd><dt>联盟</dt><dd>{detail.alliance || "—"}</dd></dl>
      {detail.characterId && <a href={`https://zkillboard.com/character/${detail.characterId}/`}
        aria-label={`查看 ${detail.name} 的 zKillboard 战报`} rel="noopener noreferrer" target="_blank">
        zKillboard <ExternalLink size={13} aria-hidden="true" />
      </a>}
    </div>}
    {neighbors.length > 0 && <section className="system-gates" aria-label="相邻星系">
      <h3><Waypoints size={15} aria-hidden="true" />相邻星系 <span>{neighbors.length}</span></h3>
      <ul>{neighbors.map(neighbor => <li key={neighbor.systemId}>
        <Button type="button" variant="ghost" className="system-gate-row" aria-label={`查看相邻星系 ${neighbor.name}`}
          aria-describedby={`gate-state-${neighbor.systemId}`} onClick={() => onSelect(neighbor.systemId)}>
          <span className="system-gate-name">{neighbor.name}</span>
          <span className="system-gate-stats" aria-hidden="true">
            {neighbor.online > 0 && <span className="system-gate-online"><Users size={14} />{neighbor.online}</span>}
            {neighbor.hostiles !== null
              ? <span className={neighbor.hostiles > 0 ? "system-gate-alert" : ""}><Crosshair size={14} />{neighbor.hostiles}</span>
              : <span title="敌情未知">—</span>}
          </span>
          <ChevronRight size={14} aria-hidden="true" />
        </Button>
        <span id={`gate-state-${neighbor.systemId}`} className="sr-only">
          {neighbor.online} 人在线，{neighbor.hostiles === null ? "敌情未知" : `${neighbor.hostiles} 名敌对`}
        </span>
      </li>)}</ul>
    </section>}
  </>;
}

export function SystemInspector({ system, neighbors, onSelect, onClose, restoreFocus }: InspectorProps) {
  const [compact, setCompact] = useState(() => window.matchMedia?.("(max-width: 767px)")?.matches ?? false);
  const closeButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const media = window.matchMedia?.("(max-width: 767px)");
    if (!media) return;
    const update = () => setCompact(media.matches);
    update();
    media.addEventListener?.("change", update);
    return () => media.removeEventListener?.("change", update);
  }, []);
  useEffect(() => {
    if (compact) return;
    closeButton.current?.focus({ preventScroll: true });
  }, [compact, system.id]);
  useEffect(() => {
    if (compact) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || document.querySelector('[role="dialog"], [role="menu"]')) return;
      onClose();
    };
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [compact, onClose]);
  const content = <SystemRoster key={system.id} system={system} neighbors={neighbors} onSelect={onSelect} />;
  const title = <SystemTitle system={system} />;
  if (compact) return <Sheet open onOpenChange={next => { if (!next) onClose(); }}>
    <SheetContent side="bottom" className="system-inspector-sheet" aria-describedby={undefined}
      onCloseAutoFocus={event => { event.preventDefault(); restoreFocus(); }}>
      <SheetHeader>
        <SheetTitle className="sr-only">{system.name} 星系详情</SheetTitle>
        {title}
      </SheetHeader>
      <div className="system-inspector-body">{content}</div>
    </SheetContent>
  </Sheet>;
  return <aside className="system-inspector" aria-label={`${system.name} 星系详情`}>
    <header>{title}<Button ref={closeButton} type="button" size="icon-sm" variant="ghost" aria-label="关闭星系详情"
      onClick={onClose}><X aria-hidden="true" /></Button></header>
    <div className="system-inspector-body">{content}</div>
  </aside>;
}
