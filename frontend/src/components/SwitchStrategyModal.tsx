import { AnimatePresence, motion } from "framer-motion";
import { useEffect, useState } from "react";
import { api, post } from "../lib/api";
import { px, usd } from "../lib/format";
import type { DeploymentInfo, Position } from "../lib/types";
import { useStore, type SwitchRequest } from "../store/useStore";

type Row = Position & { _dep: string };

/** Ask the trader what to do with the open trades of the strategies being switched off. */
export async function requestSwitch(req: SwitchRequest): Promise<void> {
  useStore.getState().set({ switchReq: req });
}

/** Start a stopped deployment, or switch to it (stopping others) through the confirmation popup. */
export function SwitchStrategyModal() {
  const req = useStore((s) => s.switchReq);
  const deployments = useStore((s) => s.deployments);
  const set = useStore((s) => s.set);
  const [rows, setRows] = useState<Row[] | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!req) return;
    setRows(null);
    let alive = true;
    Promise.all(req.stop.map((id) => api<{ positions: Position[] }>(`/api/deployments/${id}/positions`)
      .then((r) => r.positions.map((p) => ({ ...p, _dep: id })))
      .catch(() => [] as Row[])))
      .then((all) => alive && setRows(all.flat()));
    return () => { alive = false; };
  }, [req]);

  const close = () => !busy && set({ switchReq: null });

  const go = async (closePositions: boolean) => {
    if (!req) return;
    setBusy(true);
    const toast = useStore.getState().pushToast;
    try {
      const r = await post<{ ok: boolean; message?: string; closed?: string[]; failed?: string[] }>("/api/deployments/switch", {
        stop: req.stop, start: req.start ?? null, start_id: req.startId ?? null, close_positions: closePositions,
      });
      if (r.ok) {
        const n = r.closed?.length ?? 0;
        toast({ level: "success", title: starting ? "Strategy switched" : "Strategy stopped",
          message: closePositions ? `Closed ${n} trade(s).` : rows?.length ? "Open trades keep running to their SL/TP." : "Done." });
        req.onDone?.();
        set({ switchReq: null });
      } else {
        toast({ level: "warning", title: "Switch incomplete", message: r.message ?? "Please check Settings → Strategies." });
        if (!r.failed?.length) return; // validation error: keep the dialog open so the trader can cancel
        set({ switchReq: null });
      }
    } catch {
      /* toast shown by api() */
    } finally {
      setBusy(false);
    }
  };

  const stopping = req ? req.stop.map((id) => deployments.find((d) => d.id === id)).filter(Boolean) as DeploymentInfo[] : [];
  const n = rows?.length ?? 0;
  const pnl = (rows ?? []).reduce((a, p) => a + (p.unrealized_pnl || 0), 0);
  const resumed = req?.startId ? deployments.find((d) => d.id === req.startId) : undefined;
  const startPlan = req?.start ?? (resumed ? { strategy: resumed.strategy, account_id: resumed.account_id, instruments: resumed.instruments } : null);
  const startLabel = startPlan ? useStore.getState().strategyInfo.find((s) => s.key === startPlan.strategy)?.label ?? startPlan.strategy : null;
  const starting = !!startPlan;

  return (
    <AnimatePresence>
      {req && (
        <motion.div className="fixed inset-0 z-[96] flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm"
          initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={close}>
          <motion.div role="dialog" aria-modal="true" aria-labelledby="switch-title" onClick={(e) => e.stopPropagation()}
            initial={{ y: 20, scale: 0.97 }} animate={{ y: 0, scale: 1 }} exit={{ y: 10, opacity: 0 }}
            className="glass-strong w-[560px] max-w-full p-5">
            <h2 id="switch-title" className="font-display text-lg font-bold text-white">
              {req.title ?? (starting ? (stopping.length ? "Switch strategy" : "Start strategy") : "Stop strategy")}
            </h2>
            <p className="mt-1 text-sm text-slate-300">
              {stopping.length > 0 && <>Stopping <b className="text-white">{stopping.map((d) => `${d.strategy_label} on ${d.account_label}`).join(", ")}</b>. </>}
              {startPlan && <>{stopping.length ? "Then " : ""}<b className="text-cyan-200">{startLabel}</b> starts on {useStore.getState().accounts.find((a) => a.id === startPlan.account_id)?.label ?? "the account"} ({startPlan.instruments.join(", ")}).</>}
            </p>

            {stopping.length > 0 && (<>
            <div className="mt-4 rounded-xl border border-white/10 bg-black/25">
              {rows === null ? (
                <div className="space-y-2 p-3">{[0, 1].map((i) => <div key={i} className="skeleton h-5 rounded" />)}</div>
              ) : n === 0 ? (
                <p className="p-3 text-sm text-slate-400">No open trades belong to {stopping.length > 1 ? "these strategies" : "this strategy"}.</p>
              ) : (
                <>
                  <div className="border-b border-white/10 px-3 py-2 text-[12px] text-amber-200">
                    {n} open trade{n > 1 ? "s" : ""} from {stopping.length > 1 ? "these strategies" : "this strategy"} · P/L now {usd(pnl)}
                  </div>
                  <ul className="max-h-56 divide-y divide-white/5 overflow-y-auto text-[12.5px]">
                    {rows.map((p) => (
                      <li key={`${p.account_id}-${p.id}`} className="flex items-center gap-3 px-3 py-1.5">
                        <span className={`chip text-[10px] ${p.direction === "LONG" ? "border-profit/50 text-emerald-200" : "border-loss/50 text-rose-200"}`}>{p.direction}</span>
                        <span className="text-white">{p.instrument}</span>
                        <span className="num text-slate-400">{p.volume} @ {px(p.entry_price, p.instrument)}</span>
                        <span className="text-slate-500">{p.account_label ?? useStore.getState().accounts.find((x) => x.id === p.account_id)?.label ?? p.account_id}</span>
                        <span className={`num ml-auto ${p.unrealized_pnl >= 0 ? "text-profit" : "text-loss"}`}>{usd(p.unrealized_pnl)}</span>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </div>
            <p className="mt-2 text-[11.5px] text-slate-500">Manual trades and other strategies' trades are never touched.</p>
            </>)}

            <div className="mt-4 flex flex-wrap justify-end gap-2">
              <button className="btn-ghost px-4 py-2 text-sm" onClick={close} disabled={busy}>Cancel</button>
              {n > 0 ? (
                <>
                  <button className="btn-ghost px-4 py-2 text-sm" disabled={busy || rows === null} onClick={() => go(false)}>
                    {starting ? "Switch" : "Stop"}, keep trades to SL/TP
                  </button>
                  <button className="btn rounded-xl border border-loss/60 bg-loss/80 px-4 py-2 text-sm font-semibold text-white hover:bg-loss"
                    disabled={busy || rows === null} onClick={() => go(true)}>
                    {busy ? "Working…" : `Close these ${n} trade${n > 1 ? "s" : ""} and ${starting ? "switch" : "stop"}`}
                  </button>
                </>
              ) : (
                <button className="btn-primary px-4 py-2 text-sm" disabled={busy || rows === null} onClick={() => go(false)}>
                  {busy ? "Working…" : starting ? (stopping.length ? "Switch strategy" : "Start strategy") : "Stop strategy"}
                </button>
              )}
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
