// free signals: https://194-242-56-10.sslip.io/m/gh
import { AnimatePresence, motion } from "framer-motion";
import { useEffect, useState } from "react";
import { useStore } from "../store/useStore";
import { Glass } from "../components/Glass";
import { Mt5ExecutionLog, Mt5StatusCard } from "../components/Mt5Panels";
import { api, post } from "../lib/api";
import { dateTime, px, usd } from "../lib/format";
import type { JournalRow, Position } from "../lib/types";

function Positions() {
  const all = useStore((s) => s.positions);
  const accounts = useStore((s) => s.accounts);
  const strategyInfo = useStore((s) => s.strategyInfo);
  const [acc, setAcc] = useState("");
  const [strat, setStrat] = useState("");
  const positions = all.filter((p) => (!acc || p.account_id === acc) && (!strat || (strat === "manual" ? !p.ours : p.strategy === strat)));
  const stratLabel = (k: string | null) => (k ? strategyInfo.find((x) => x.key === k)?.label ?? k : "Manual");
  const close = async (p: Position) => {
    const r = await post<{ ok: boolean; message?: string }>(`/api/accounts/${encodeURIComponent(p.account_id)}/positions/${encodeURIComponent(p.id)}/close`);
    if (!r.ok) useStore.getState().pushToast({ level: "warning", title: "Close failed", message: r.message ?? "" });
  };
  const usedStrats = Array.from(new Set(all.map((p) => p.strategy ?? "manual")));
  return (
    <Glass className="p-4" title="Open positions"
      right={
        <div className="flex items-center gap-1.5">
          {accounts.filter((a) => a.enabled).length > 1 && (
            <select aria-label="Filter by account" value={acc} onChange={(e) => setAcc(e.target.value)} className="input w-auto py-0.5 text-[11px] [&>option]:bg-slate-900">
              <option value="">All accounts</option>
              {accounts.filter((a) => a.enabled).map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}
            </select>
          )}
          {usedStrats.length > 1 && (
            <select aria-label="Filter by strategy" value={strat} onChange={(e) => setStrat(e.target.value)} className="input w-auto py-0.5 text-[11px] [&>option]:bg-slate-900">
              <option value="">All strategies</option>
              {usedStrats.map((k) => <option key={k} value={k}>{k === "manual" ? "Manual" : stratLabel(k)}</option>)}
            </select>
          )}
          <span className="num text-xs text-slate-400">{positions.length}</span>
        </div>
      }>
      {!positions.length && <p className="py-6 text-center text-sm text-slate-500">Flat. Approved signals will animate in here.</p>}
      <div className="mt-2 space-y-2">
        <AnimatePresence initial={false}>
          {positions.map((p) => {
            const pnl = p.unrealized_pnl;
            return (
              <motion.div key={`${p.account_id}:${p.id}`} layout initial={{ opacity: 0, y: 24, scale: 0.96 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, x: 80 }}
                transition={{ type: "spring", stiffness: 300, damping: 24 }}
                className="flex items-center gap-3 rounded-xl border border-white/[0.07] bg-black/25 p-3">
                <span className={`chip ${p.direction === "LONG" ? "border-profit/50 text-emerald-300" : "border-loss/50 text-rose-300"}`}>{p.direction}</span>
                <div className="min-w-0 flex-1">
                  <div className="font-display text-sm font-semibold text-white">
                    {p.instrument} <span className="num text-xs text-slate-400">{p.volume} {p.venue === "mt5" || p.venue === "paper" ? "lots" : "units"} · #{p.id}</span>
                    {p.tp1_hit && <span className="chip ml-2 border-profit/40 text-[9px] text-emerald-300">TP1 ✓</span>}
                    {p.breakeven && <span className="chip ml-1 border-cyan-neon/40 text-[9px] text-cyan-200">BE</span>}
                  </div>
                  <div className="num mt-0.5 text-[11px] text-slate-400">
                    @ {px(p.entry_price, p.instrument)} · SL {px(p.stop_loss, p.instrument)} · TP {p.take_profit_1 ? `${px(p.take_profit_1, p.instrument)} / ` : ""}{px(p.take_profit_2 ?? p.take_profit, p.instrument)}
                  </div>
                  <div className="mt-0.5 truncate text-[10.5px] text-slate-500">{p.account_label ?? p.account_id} · {stratLabel(p.strategy)}</div>
                </div>
                <div className={`num text-sm font-semibold ${pnl >= 0 ? "text-profit" : "text-loss"}`}>{pnl >= 0 ? "+" : ""}{usd(pnl)}</div>
                <button onClick={() => void close(p)} data-cursor="Close trade" className="btn-danger px-2.5 py-1 text-xs">Close</button>
              </motion.div>
            );
          })}
        </AnimatePresence>
      </div>
    </Glass>
  );
}

function SignalFeed() {
  const [rows, setRows] = useState<JournalRow[]>([]);
  const cycleKey = useStore((s) => Object.values(s.lastCycle).map((c) => c.cycle_id).sort().join(","));
  const strategyInfo = useStore((s) => s.strategyInfo);
  useEffect(() => {
    api<{ decisions: JournalRow[] }>("/api/journal?limit=25").then((d) => setRows(d.decisions)).catch(() => undefined);
  }, [cycleKey]);
  const tone: Record<string, string> = { taken: "border-profit/50 text-emerald-300", vetoed: "border-loss/50 text-rose-300", skipped: "border-warn/50 text-amber-200", error: "border-loss/50 text-rose-300" };
  return (
    <Glass className="flex h-full min-h-0 flex-col p-4" title="Signal feed">
      <div className="mt-2 min-h-0 flex-1 space-y-1.5 overflow-y-auto pr-1">
        {!rows.length && <p className="py-6 text-center text-sm text-slate-500">No signals yet. Sweeps appear here the moment the Hunter finds one.</p>}
        <AnimatePresence initial={false}>
          {rows.map((r) => (
            <motion.div key={r.id} layout initial={{ opacity: 0, x: -20 }} animate={{ opacity: 1, x: 0 }}
              className="flex items-start gap-2 rounded-lg border border-white/[0.05] bg-black/20 px-3 py-2 text-[12px]">
              <span className={`chip flex-none ${tone[r.outcome] ?? "border-white/10 text-slate-300"}`}>{r.outcome}</span>
              <div className="min-w-0">
                <div className="text-slate-200"><b>{r.instrument}</b>{r.strategy ? <span className="text-slate-500"> · {strategyInfo.find((x) => x.key === r.strategy)?.label ?? r.strategy}</span> : null} · <span className="num text-slate-500">{dateTime(r.ts)}</span></div>
                <div className="truncate text-slate-400">{r.summary}</div>
              </div>
            </motion.div>
          ))}
        </AnimatePresence>
      </div>
    </Glass>
  );
}

function Mt5Sync() {
  const pos = useStore((s) => s.mt5Positions);
  const deals = useStore((s) => s.mt5Deals);
  const connected = useStore((s) => s.mt5?.connected);
  if (!connected) return null;
  return (
    <Glass className="p-4" title="MT5 terminal sync (every 2s)" glow="none">
      <div className="mt-2 text-[11.5px] text-slate-400">{pos.length} open position(s) in the terminal · {deals.length} recent deal(s). Manual changes in MT5 show up here.</div>
      <div className="mt-2 max-h-40 overflow-y-auto">
        {deals.slice(0, 12).map((d) => (
          <div key={d.ticket} className="num flex justify-between border-b border-white/[0.04] py-1 text-[11px] text-slate-300">
            <span>#{d.ticket} {d.symbol} {d.type} {d.entry}</span>
            <span>{d.volume} @ {px(d.price)}</span>
            <span className={d.profit >= 0 ? "text-profit" : "text-loss"}>{usd(d.profit)}</span>
            {d.quantpilot && <span className="text-cyan-300">QP</span>}
          </div>
        ))}
      </div>
    </Glass>
  );
}

export function SignalsView() {
  return (
    <div className="grid h-full grid-cols-1 gap-3 overflow-y-auto pb-2 xl:grid-cols-2">
      <div className="flex min-h-0 flex-col gap-3">
        <Positions />
        <Mt5Sync />
        <div className="min-h-[300px] flex-1"><SignalFeed /></div>
      </div>
      <div className="flex min-h-0 flex-col gap-3">
        <Mt5StatusCard />
        <div className="min-h-[280px] flex-1"><Mt5ExecutionLog /></div>
      </div>
    </div>
  );
}
