// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import { motion } from "framer-motion";
import { Wordmark } from "./Logo";
import { Magnetic } from "./Magnetic";
import { SOCIAL, openSocial } from "../config/social";
import { useStore } from "../store/useStore";
import { post } from "../lib/api";
import { useEffect, useRef, useState } from "react";
import { requestSwitch } from "./SwitchStrategyModal";

const MODE_STYLE: Record<string, string> = {
  DEMO: "border-cyan-neon/50 text-cyan-200 bg-cyan-500/10",
  PAPER: "border-violet-neon/50 text-violet-200 bg-violet-500/10",
};
const modeStyle = (mode: string) =>
  MODE_STYLE[mode] ?? (/LIVE/.test(mode) ? "border-loss text-white bg-loss/70 shadow-loss" : "border-profit/60 text-emerald-200 bg-emerald-500/10");

export function ModePill() {
  const mode = useStore((s) => s.mode);
  const accounts = useStore((s) => s.accounts);
  const analystMode = useStore((s) => s.analystMode);
  const aiProvider = useStore((s) => s.aiProvider);
  const armed = accounts.filter((a) => a.broker !== "paper" && a.enabled && a.armed);
  const paused = armed.filter((a) => !a.ready);
  const autoLabel = armed.length ? (paused.length ? "AUTO PAUSED" : "AUTO ON") : null;
  return (
    <span className="inline-flex items-center gap-1.5">
      <span data-cursor="Mode" title="Where orders go: Demo/Paper simulation, or a broker account" className={`chip font-mono tracking-widest ${modeStyle(mode)}`}>
        <span className={`h-1.5 w-1.5 rounded-full ${/LIVE/.test(mode) ? "bg-white animate-pulse" : "bg-current"}`} />
        {mode}
      </span>
      {autoLabel && (
        <span title={paused.length ? paused.map((a) => `${a.label}: ${a.ready_reason}`).join("\n") : "Auto-trading on your broker account(s)"}
          className={`chip font-mono text-[10px] tracking-widest ${paused.length ? "border-warn/50 text-amber-200" : "border-profit/60 text-emerald-200"}`}>
          {autoLabel}
        </span>
      )}
      <span title="AI judge for each setup" className="chip hidden text-[10px] tracking-wide text-violet-200 border-violet-neon/40 md:inline-flex">
        AI · {analystMode === "mock" ? "Rules" : aiProvider}
      </span>
    </span>
  );
}

const STATE_DOT: Record<string, string> = { running: "bg-profit", paused: "bg-warn animate-pulse", stopped: "bg-slate-600" };

/** "N strategies active": a quick menu to stop, start or switch strategies (always through the confirmation popup). */
export function StrategySwitch() {
  const deployments = useStore((s) => s.deployments);
  const positions = useStore((s) => s.positions);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const off = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    window.addEventListener("mousedown", off);
    return () => window.removeEventListener("mousedown", off);
  }, [open]);
  const active = deployments.filter((d) => d.status === "active");
  const warn = active.some((d) => d.demo_only) || active.some((d) => d.state === "paused");
  const label = active.length === 0 ? "No strategy active" : active.length === 1 ? active[0].strategy_label : `${active.length} strategies active`;
  const pick = (fn: () => void) => { setOpen(false); fn(); };
  return (
    <div ref={ref} className="relative">
      <button data-cursor="Strategies" onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-haspopup="menu"
        className={`flex items-center gap-1.5 rounded-lg border bg-black/30 px-2.5 py-1 text-[11px] font-semibold ${warn ? "border-amber-400/50 text-amber-100" : "border-white/10 text-white"}`}>
        <span className={`h-1.5 w-1.5 rounded-full ${active.length ? (warn ? "bg-warn" : "bg-profit") : "bg-slate-500"}`} />
        <span className="max-w-[200px] truncate">{label}</span>
        {active.length === 1 && <span className="num text-slate-400">{active[0].timeframe}</span>}
        <span className="text-slate-500">▾</span>
      </button>
      {open && (
        <div role="menu" className="glass-strong absolute right-0 top-9 z-50 w-[360px] p-2 text-[12px]">
          {deployments.length === 0 && <p className="px-2 py-3 text-slate-400">No strategies yet.</p>}
          {deployments.map((d) => {
            const others = active.filter((x) => x.account_id === d.account_id && x.id !== d.id);
            return (
              <div key={d.id} className="rounded-lg px-2 py-1.5 hover:bg-white/[0.04]">
                <div className="flex items-center gap-2">
                  <span className={`h-2 w-2 flex-none rounded-full ${STATE_DOT[d.state]}`} title={d.state_reason || d.state} />
                  <span className="min-w-0 flex-1 truncate text-white">{d.strategy_label}</span>
                  <span className="num text-slate-500">{d.timeframe}</span>
                  {d.status === "active" ? (
                    <button className="btn-ghost px-2 py-0.5 text-[11px]" onClick={() => pick(() => requestSwitch({ stop: [d.id] }))}>Stop</button>
                  ) : (
                    <>
                      <button className="btn-ghost px-2 py-0.5 text-[11px]" onClick={() => pick(() => requestSwitch({ stop: [], startId: d.id }))}>Start</button>
                      {others.length > 0 && (
                        <button className="btn-ghost px-2 py-0.5 text-[11px] text-cyan-200" title={`Stop ${others.map((o) => o.strategy_label).join(", ")} and start this one`}
                          onClick={() => pick(() => requestSwitch({ stop: others.map((o) => o.id), startId: d.id }))}>Switch to</button>
                      )}
                    </>
                  )}
                </div>
                <div className="ml-4 truncate text-[10.5px] text-slate-500">
                  {d.account_label} · {d.instruments.join(", ")}{(() => { const n = positions.filter((p) => p.deployment_id === d.id).length; return n ? ` · ${n} open` : ""; })()}
                  {d.state === "paused" && d.state_reason ? <span className="text-amber-300"> · {d.state_reason}</span> : null}
                </div>
              </div>
            );
          })}
          <button className="mt-1 w-full rounded-lg border border-white/10 px-2 py-1.5 text-left text-cyan-200 hover:bg-white/[0.04]"
            onClick={() => pick(() => useStore.getState().set({ view: "settings", settingsTab: "strategies" }))}>
            ＋ Activate a strategy / manage in Settings
          </button>
        </div>
      )}
    </div>
  );
}

/** Session badge with a day/night arc: the sun travels across the UTC day. */
export function SessionBadge() {
  const s = useStore((st) => st.session);
  if (!s) return <div className="skeleton h-9 w-40 rounded-xl" />;
  const p = s.day_progress;
  const ang = Math.PI * (1 - p);
  const cx = 22 + Math.cos(ang) * 18;
  const cy = 22 - Math.sin(ang) * 14;
  const night = p < 0.25 || p > 0.875;
  const color = s.session === "LONDON" ? "#22d3ee" : s.session === "NEW_YORK" ? "#8b5cf6" : s.session === "ASIAN" ? "#f59e0b" : "#64748b";
  return (
    <div data-cursor="Session" className="glass flex items-center gap-2 rounded-xl px-2.5 py-1">
      <svg width="44" height="26" viewBox="0 0 44 26" aria-hidden>
        <path d="M4 22 A18 14 0 0 1 40 22" fill="none" stroke="rgba(255,255,255,.15)" strokeDasharray="2 3" />
        <circle cx={cx} cy={cy} r="4" fill={night ? "#c7d2fe" : "#fcd34d"} style={{ filter: `drop-shadow(0 0 4px ${night ? "#a5b4fc" : "#fbbf24"})` }} />
        <line x1="2" x2="42" y1="22.5" y2="22.5" stroke="rgba(255,255,255,.2)" />
      </svg>
      <div className="leading-tight">
        <div className="text-[11px] font-semibold" style={{ color }}>{s.session.replace("_", " ")}</div>
        <div className="num text-[10px] text-slate-400">{s.utc} UTC · {s.ist} IST</div>
      </div>
    </div>
  );
}

export function SocialPills({ small = false }: { small?: boolean }) {
  return (
    <div className="flex items-center gap-2">
      <Magnetic
        cursor="Subscribe"
        onClick={() => openSocial("youtube")}
        className={`btn rounded-full border border-red-500/50 bg-red-600/15 text-red-100 shadow-[0_0_18px_rgba(239,68,68,.45)] hover:bg-red-600/30 ${small ? "px-3 py-1 text-xs" : "px-3.5 py-1.5 text-xs"}`}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden><path d="M23 7.2a3 3 0 0 0-2.1-2.1C19 4.6 12 4.6 12 4.6s-7 0-8.9.5A3 3 0 0 0 1 7.2 31 31 0 0 0 .5 12a31 31 0 0 0 .5 4.8 3 3 0 0 0 2.1 2.1c1.9.5 8.9.5 8.9.5s7 0 8.9-.5a3 3 0 0 0 2.1-2.1 31 31 0 0 0 .5-4.8 31 31 0 0 0-.5-4.8ZM9.7 15.1V8.9L15.5 12l-5.8 3.1Z" /></svg>
        {SOCIAL.youtube.label}
      </Magnetic>
      <Magnetic
        cursor="Follow"
        onClick={() => openSocial("instagram")}
        className={`btn rounded-full bg-gradient-to-r from-pink-500/80 via-fuchsia-500/80 to-violet-600/80 text-white shadow-[0_0_18px_rgba(217,70,239,.45)] hover:brightness-110 ${small ? "px-3 py-1 text-xs" : "px-3.5 py-1.5 text-xs"}`}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden><rect x="3" y="3" width="18" height="18" rx="5" /><circle cx="12" cy="12" r="4" /><circle cx="17.5" cy="6.5" r="1" fill="currentColor" /></svg>
        {SOCIAL.instagram.label}
      </Magnetic>
    </div>
  );
}

export function TopBar() {
  const { beginner, sound, toggle, set, wsConnected } = useStore();
  const demoRunning = useStore((s) => s.deployments.some((d) => d.state === "running" && s.accounts.find((a) => a.id === d.account_id)?.data_source === "demo"));
  const runScenario = async () => {
    const r = await post<{ ok: boolean; message?: string; instrument?: string }>("/api/demo/scenario", {});
    if (!r.ok) useStore.getState().pushToast({ level: "warning", title: "Scenario", message: r.message ?? "Unavailable" });
    else useStore.getState().set({ instrument: r.instrument ?? "XAUUSD", chartSource: "demo" });
  };
  return (
    <header className="relative z-40 flex h-14 items-center gap-3 border-b border-white/[0.06] bg-space-900/70 px-4 backdrop-blur-xl">
      <Wordmark compact />
      <div className="ml-2 hidden items-center gap-2 md:flex">
        <ModePill />
        <span title={wsConnected ? "Live stream connected" : "Reconnecting"} className={`h-2 w-2 rounded-full ${wsConnected ? "bg-profit shadow-profit" : "bg-warn animate-pulse"}`} />
      </div>
      <div className="mx-auto hidden lg:block"><SessionBadge /></div>
      <div className="ml-auto flex items-center gap-2">
        <StrategySwitch />
        <motion.button
          data-tour="scenario"
          data-cursor="Play"
          whileHover={{ scale: 1.04 }}
          whileTap={{ scale: 0.95 }}
          disabled={!demoRunning}
          title={demoRunning ? "Plant a textbook setup in the Demo market" : "Needs a strategy running on a Demo-data paper account"}
          onClick={runScenario}
          className="btn-primary px-3 py-1.5 text-xs"
        >
          ▶ Run Demo Scenario
        </motion.button>
        <div className="hidden xl:block"><SocialPills small /></div>
        <button onClick={() => toggle("beginner")} data-cursor="Toggle" className="btn-ghost px-2.5 py-1.5 text-xs">
          <span className={beginner ? "text-cyan-200" : "text-slate-500"}>Beginner</span>
          <span className="text-slate-600">/</span>
          <span className={!beginner ? "text-violet-200" : "text-slate-500"}>Pro</span>
        </button>
        <button onClick={() => toggle("sound")} data-cursor={sound ? "Mute" : "Sound"} aria-label="Toggle sound" className="btn-ghost px-2.5 py-1.5 text-xs">
          {sound ? "🔊" : "🔇"}
        </button>
        <button onClick={() => set({ paletteOpen: true })} data-cursor="Search" className="btn-ghost hidden px-2.5 py-1.5 font-mono text-[11px] md:inline-flex">
          Ctrl K
        </button>
      </div>
    </header>
  );
}
