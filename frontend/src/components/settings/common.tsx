import { AnimatePresence, motion } from "framer-motion";
import { useEffect, useState, type ReactNode } from "react";

export function Tip({ text }: { text: string }) {
  return (
    <span className="group relative ml-1 inline-flex h-3.5 w-3.5 cursor-help items-center justify-center rounded-full border border-white/20 text-[9px] text-slate-400" data-cursor="Info">
      ?
      <span className="pointer-events-none absolute bottom-5 left-1/2 z-20 w-56 -translate-x-1/2 rounded-lg border border-white/10 bg-space-800 p-2 text-[11px] normal-case leading-snug tracking-normal text-slate-200 opacity-0 shadow-xl transition-opacity group-hover:opacity-100">
        {text}
      </span>
    </span>
  );
}

export function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), ms);
    return () => window.clearTimeout(t);
  }, [value, ms]);
  return v;
}

export function Switch({ on, onClick, disabled, label }: { on: boolean; onClick: () => void; disabled?: boolean; label: string }) {
  return (
    <button role="switch" aria-checked={on} aria-label={label} disabled={disabled} onClick={onClick}
      className={`relative h-5 w-9 flex-none rounded-full transition-colors disabled:opacity-40 ${on ? "bg-cyan-500/70" : "bg-white/10"}`}>
      <motion.span layout className="absolute top-0.5 h-4 w-4 rounded-full bg-white" style={{ left: on ? 18 : 2 }} />
    </button>
  );
}

export function Modal({ open, onClose, title, children, width = 620 }: { open: boolean; onClose: () => void; title: string; children: ReactNode; width?: number }) {
  useEffect(() => {
    if (!open) return;
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [open, onClose]);
  return (
    <AnimatePresence>
      {open && (
        <motion.div className="fixed inset-0 z-[90] flex items-start justify-center overflow-y-auto bg-black/60 p-4 pt-[8vh] backdrop-blur-sm"
          initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onMouseDown={onClose}>
          <motion.div role="dialog" aria-modal="true" aria-label={title} onMouseDown={(e) => e.stopPropagation()}
            initial={{ y: 20, scale: 0.97 }} animate={{ y: 0, scale: 1 }} exit={{ y: 10, opacity: 0 }}
            className="glass-strong max-w-full p-5" style={{ width }}>
            <div className="mb-3 flex items-center justify-between">
              <h2 className="font-display text-lg font-bold text-white">{title}</h2>
              <button aria-label="Close" className="btn-ghost px-2 py-0.5 text-sm" onClick={onClose}>✕</button>
            </div>
            {children}
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

export function Msg({ m }: { m: { ok: boolean; text: string } | null }) {
  if (!m) return null;
  return <div className={`mt-2 rounded-lg border p-2 text-[12px] ${m.ok ? "border-profit/40 bg-profit/10 text-emerald-200" : "border-loss/40 bg-loss/10 text-rose-200"}`}>{m.text}</div>;
}

export const ENV_CHIP: Record<string, string> = {
  DEMO: "border-profit/50 text-emerald-300", TESTNET: "border-cyan-neon/50 text-cyan-200", PAPER: "border-violet-neon/50 text-violet-200",
  LIVE: "border-loss bg-loss/60 text-white", REAL: "border-loss bg-loss/60 text-white", UNKNOWN: "border-white/15 text-slate-400",
};
