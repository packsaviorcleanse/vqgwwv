import { useEffect, useMemo, useState } from "react";
import { useStore } from "../../store/useStore";
import { Glass } from "../Glass";
import { Mt5StatusCard } from "../Mt5Panels";
import { api, del, post, put } from "../../lib/api";
import { registerDigits, usd } from "../../lib/format";
import type { AccountInfo, InstrumentEntry } from "../../lib/types";
import { ENV_CHIP, Modal, Msg, Switch, Tip } from "./common";

type Field = { key: string; label: string; secret?: boolean; kind?: "text" | "number" | "select" | "check" | "textarea"; options?: [string, string][];
  placeholder?: string; help?: string };

const FIELDS: Record<string, Field[]> = {
  paper: [
    { key: "data_source", label: "Prices from", kind: "select", help: "Demo replays synthetic markets. A broker account gives real prices while orders stay simulated." },
    { key: "starting_balance", label: "Starting balance (USD)", kind: "number", placeholder: "10000" },
  ],
  mt5: [
    { key: "login", label: "Login (account number)", kind: "number", placeholder: "e.g. 5012345678" },
    { key: "password", label: "Password (master)", secret: true, placeholder: "trading password" },
    { key: "server", label: "Server", placeholder: "e.g. Exness-MT5Trial9", help: "Exactly as MetaTrader 5 shows it in File → Login." },
    { key: "path", label: "Terminal path (optional)", placeholder: "C:\\Program Files\\MetaTrader 5\\terminal64.exe" },
  ],
  delta: [
    { key: "region", label: "Region", kind: "select", options: [["india", "India (api.india.delta.exchange)"], ["global", "Global (api.delta.exchange)"]],
      help: "Keys only work on the region where they were created." },
    { key: "testnet", label: "Testnet (demo account)", kind: "check", help: "Demo-account keys only work on testnet. Turn this off only for real-money keys." },
    { key: "api_key", label: "API key", secret: true },
    { key: "api_secret", label: "API secret", secret: true },
  ],
  coindcx: [
    { key: "api_key", label: "API key", secret: true },
    { key: "api_secret", label: "API secret", secret: true },
  ],
  coinbase: [
    { key: "key_name", label: "API key name", secret: true, placeholder: "organizations/…/apiKeys/…", help: "Create a CDP API key (ECDSA) in Coinbase Developer Platform with View + Trade permission." },
    { key: "private_key", label: "Private key (PEM)", secret: true, kind: "textarea", placeholder: "-----BEGIN EC PRIVATE KEY-----" },
  ],
};

const BROKER_NOTE: Record<string, string> = {
  paper: "Simulated orders. Always safe.",
  mt5: "One MT5 account can be enabled at a time (its Python API drives one terminal). Windows only.",
  delta: "Perpetual futures, long and short, with exchange-held SL/TP. Start on testnet.",
  coindcx: "USDT-margined futures. CoinDCX has no testnet: orders need the live unlock. Until then use it for prices with a paper account.",
  coinbase: "Spot, long only: SHORT setups are vetoed. No testnet: orders need the live unlock.",
};

/** Add or edit a broker account. Secrets are never shown back: leave them blank to keep the stored ones. */
export function AccountWizard({ open, onClose, edit }: { open: boolean; onClose: () => void; edit?: AccountInfo }) {
  const brokers = useStore((s) => s.brokers);
  const accounts = useStore((s) => s.accounts);
  const [broker, setBroker] = useState(edit?.broker ?? "paper");
  const [label, setLabel] = useState(edit?.label ?? "");
  const [vals, setVals] = useState<Record<string, any>>({});
  const [busy, setBusy] = useState<"" | "test" | "save">("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [tested, setTested] = useState<{ env_label?: string; instruments?: number } | null>(null);

  useEffect(() => {
    if (!open) return;
    setBroker(edit?.broker ?? "paper");
    setLabel(edit?.label ?? "");
    setVals({ ...(edit?.config ?? {}), ...(edit ? {} : { testnet: true, region: "india", data_source: "demo", starting_balance: 10000 }) });
    setMsg(null);
    setTested(null);
  }, [open, edit]);

  const fields = FIELDS[broker] ?? [];
  const secretKeys = brokers[broker]?.secrets ?? fields.filter((f) => f.secret).map((f) => f.key);
  const split = () => {
    const config: Record<string, any> = {};
    const secrets: Record<string, string> = {};
    for (const f of fields) {
      const v = vals[f.key];
      if (secretKeys.includes(f.key)) { if (v && String(v).trim()) secrets[f.key] = String(v); }
      else if (v !== undefined && v !== "") config[f.key] = f.kind === "number" ? Number(v) : v;
    }
    return { config, secrets };
  };
  const missing = fields.filter((f) => {
    if (f.kind === "check" || f.key === "path" || f.kind === "select" || f.key === "starting_balance") return false;
    if (f.secret && edit && edit.secrets?.[f.key]) return false; // stored already
    return !String(vals[f.key] ?? "").trim();
  });

  const test = async () => {
    setBusy("test");
    setMsg(null);
    try {
      const { config, secrets } = split();
      const r = await post<{ ok: boolean; message: string; env_label?: string; instruments?: number }>(
        edit ? `/api/accounts/${edit.id}/test` : "/api/accounts/test", { broker, config, secrets });
      setMsg({ ok: r.ok, text: r.ok ? `${r.message} · ${r.env_label ?? ""} · ${r.instruments ?? 0} instruments` : r.message });
      if (r.ok) setTested({ env_label: r.env_label, instruments: r.instruments });
    } catch { /* toast */ } finally { setBusy(""); }
  };
  const save = async () => {
    setBusy("save");
    setMsg(null);
    try {
      const { config, secrets } = split();
      const r = edit
        ? await put<{ ok: boolean; message?: string }>(`/api/accounts/${edit.id}`, { broker, label, config, secrets })
        : await post<{ ok: boolean; message?: string }>("/api/accounts", { broker, label, config, secrets });
      if (r.ok) onClose();
      else setMsg({ ok: false, text: r.message ?? "Not saved." });
    } catch { /* toast */ } finally { setBusy(""); }
  };

  const sourceOptions: [string, string][] = [["demo", "Demo data (synthetic)"],
    ...accounts.filter((a) => a.broker !== "paper" && a.id !== edit?.id).map((a) => [a.id, `${a.label} (${a.broker_label})`] as [string, string])];

  return (
    <Modal open={open} onClose={onClose} title={edit ? `Edit ${edit.label}` : "Add an account"}>
      {!edit && (
        <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
          {Object.entries(brokers).map(([k, b]) => (
            <button key={k} onClick={() => { setBroker(k); setMsg(null); setTested(null); }}
              className={`rounded-xl border p-2 text-left text-[12px] ${broker === k ? "border-cyan-400/60 bg-cyan-500/10 text-white" : "border-white/10 text-slate-300 hover:bg-white/[0.04]"}`}>
              <div className="font-semibold">{b.label}</div>
              <div className="mt-0.5 text-[10px] leading-snug text-slate-500">{b.products}</div>
            </button>
          ))}
        </div>
      )}
      <p className="mt-3 text-[11.5px] text-slate-400">{BROKER_NOTE[broker]}</p>
      <div className="mt-3 grid grid-cols-1 gap-2 md:grid-cols-2">
        <label className="text-[11.5px] text-slate-400 md:col-span-2">Name
          <input className="input mt-1 py-1.5" value={label} onChange={(e) => setLabel(e.target.value)} placeholder={brokers[broker]?.label ?? "My account"} maxLength={60} />
        </label>
        {fields.map((f) => {
          const stored = f.secret && edit?.secrets?.[f.key];
          const common = { id: `f-${f.key}`, className: "input mt-1 py-1.5", value: vals[f.key] ?? "", autoComplete: f.secret ? "off" : undefined,
            onChange: (e: { target: { value: string } }) => setVals({ ...vals, [f.key]: e.target.value }) };
          return (
            <label key={f.key} htmlFor={`f-${f.key}`} className={`text-[11.5px] text-slate-400 ${f.kind === "textarea" ? "md:col-span-2" : ""}`}>
              <span className="flex items-center">{f.label}{f.help && <Tip text={f.help} />}</span>
              {f.kind === "select" ? (
                <select {...common} className="input mt-1 py-1.5 [&>option]:bg-slate-900">
                  {(f.key === "data_source" ? sourceOptions : f.options ?? []).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </select>
              ) : f.kind === "check" ? (
                <div className="mt-2"><Switch label={f.label} on={!!vals[f.key]} onClick={() => setVals({ ...vals, [f.key]: !vals[f.key] })} /></div>
              ) : f.kind === "textarea" ? (
                <textarea {...common} rows={4} spellCheck={false} placeholder={stored ? `Stored (${stored}) · leave blank to keep` : f.placeholder} className="input mt-1 font-mono text-[11px]" />
              ) : (
                <input {...common} type={f.secret ? "password" : "text"} inputMode={f.kind === "number" ? "decimal" : undefined}
                  placeholder={stored ? `Stored (${stored}) · leave blank to keep` : f.placeholder} />
              )}
            </label>
          );
        })}
      </div>
      {broker !== "paper" && (
        <p className="mt-2 text-[11px] text-slate-500">Keys are kept in the Windows Credential Manager (or an encrypted local file), never in the database, logs or .env. Use trade-only keys without withdrawal rights.</p>
      )}
      <Msg m={msg} />
      <div className="mt-4 flex justify-end gap-2">
        <button className="btn-ghost px-4 py-1.5 text-xs" onClick={onClose}>Cancel</button>
        {broker !== "paper" && (
          <button className="btn-ghost px-4 py-1.5 text-xs" disabled={!!busy || missing.length > 0} onClick={test}>{busy === "test" ? "Testing…" : "Test connection"}</button>
        )}
        <button className="btn-primary px-4 py-1.5 text-xs" disabled={!!busy || missing.length > 0} onClick={save}
          title={missing.length ? `Fill in: ${missing.map((m) => m.label).join(", ")}` : ""}>
          {busy === "save" ? "Saving…" : edit ? "Save" : tested || broker === "paper" ? "Add account" : "Add without testing"}
        </button>
      </div>
    </Modal>
  );
}

/** Map canonical instruments to this broker's own symbols (e.g. XAUUSD → GOLD). */
function SymbolMap({ acc }: { acc: AccountInfo }) {
  const [rows, setRows] = useState<InstrumentEntry[]>([]);
  const [map, setMap] = useState<Record<string, string>>(acc.symbol_map ?? {});
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const load = (refresh = false) => {
    setBusy(true);
    api<{ ok: boolean; instruments: InstrumentEntry[]; message?: string }>(`/api/instruments?account=${encodeURIComponent(acc.id)}${refresh ? "&refresh=true" : ""}`)
      .then((r) => { if (r.ok) { setRows(r.instruments); registerDigits(r.instruments); } else useStore.getState().pushToast({ level: "warning", title: "Instruments", message: r.message ?? "" }); })
      .catch(() => undefined).finally(() => setBusy(false));
  };
  useEffect(() => { load(); }, [acc.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const shown = useMemo(() => rows.filter((r) => !q || `${r.canonical} ${r.symbol} ${r.description}`.toLowerCase().includes(q.toLowerCase())).slice(0, 60), [rows, q]);
  const save = async () => {
    const r = await put<{ ok: boolean; message?: string }>(`/api/accounts/${acc.id}/symbols`, { mapping: map });
    useStore.getState().pushToast({ level: r.ok ? "success" : "warning", title: r.ok ? "Symbol mapping saved" : "Not saved", message: r.message ?? acc.label });
    if (r.ok) load();
  };
  return (
    <div className="mt-3 rounded-xl border border-white/10 bg-black/20 p-3">
      <div className="flex items-center gap-2">
        <div className="label">Instruments at {acc.broker_label} · {rows.length}</div>
        <input className="input ml-auto w-44 py-1 text-xs" placeholder="Search…" value={q} onChange={(e) => setQ(e.target.value)} />
        <button className="btn-ghost px-2 py-1 text-[11px]" disabled={busy} onClick={() => load(true)}>{busy ? "…" : "↻ Refresh"}</button>
      </div>
      <div className="mt-2 max-h-64 overflow-y-auto text-[12px]">
        {shown.map((r) => (
          <div key={r.canonical} className="flex items-center gap-2 border-b border-white/[0.04] py-1">
            <span className="w-20 font-semibold text-white">{r.canonical}</span>
            <span className="w-14 text-[10px] uppercase text-slate-500">{r.asset_class}</span>
            <input className="input w-36 py-0.5 text-[11px]" value={map[r.canonical] ?? r.symbol} aria-label={`${r.canonical} broker symbol`}
              onChange={(e) => setMap({ ...map, [r.canonical]: e.target.value })} />
            <span className={`ml-auto text-[10.5px] ${r.tradable ? "text-emerald-300" : "text-slate-500"}`} title={r.note}>{r.tradable ? "tradable" : r.note || "view only"}</span>
          </div>
        ))}
        {!rows.length && <p className="py-3 text-center text-slate-500">{busy ? "Loading…" : acc.connected ? "No instruments found." : "Connect the account to load its instruments."}</p>}
      </div>
      <button className="btn-ghost mt-2 px-3 py-1 text-xs" onClick={save}>Save mapping</button>
    </div>
  );
}

function LiveUnlock({ acc }: { acc: AccountInfo }) {
  const phraseNeeded = useStore((s) => s.confirmPhrase);
  const [phrase, setPhrase] = useState("");
  const run = async (enable: boolean) => {
    const r = await post<{ ok: boolean; message: string }>(`/api/accounts/${acc.id}/live`, { enable, phrase });
    useStore.getState().pushToast({ level: r.ok ? (enable ? "error" : "success") : "warning", title: "Live trading", message: r.message });
    if (r.ok) setPhrase("");
  };
  return (
    <div className="mt-3 rounded-xl border border-loss/30 bg-loss/[0.06] p-3">
      <div className="flex items-center justify-between gap-2">
        <div>
          <div className="font-display text-sm font-semibold text-rose-200">Live (real-money) trading</div>
          <div className="text-[11px] text-slate-400">
            {!acc.live_env_allowed ? `Hard-disabled. To allow it, set ${acc.broker === "mt5" ? "MT5_MODE=live" : "TRADING_MODE=live"} in .env and restart.`
              : acc.live_unlocked ? "Unlocked for this account (remembered across restarts)."
              : "Type the confirmation phrase once for this account."}
          </div>
        </div>
        <span className={`chip ${acc.live_unlocked ? "border-loss bg-loss/70 text-white" : "border-profit/50 text-emerald-300"}`}>{acc.live_unlocked ? "LIVE UNLOCKED" : "LOCKED"}</span>
      </div>
      {!acc.live_unlocked ? (
        <div className="mt-2 flex gap-2">
          <input className="input py-1.5" placeholder={`Type: ${phraseNeeded}`} value={phrase} onChange={(e) => setPhrase(e.target.value)} disabled={!acc.live_env_allowed} />
          <button className="btn-danger whitespace-nowrap px-3 py-1.5 text-xs" disabled={!acc.live_env_allowed || phrase.trim() !== phraseNeeded} onClick={() => run(true)}>Unlock live</button>
        </div>
      ) : (
        <button className="btn-ghost mt-2 px-3 py-1.5 text-xs" onClick={() => run(false)}>Lock again</button>
      )}
    </div>
  );
}

function AccountCard({ acc, onEdit }: { acc: AccountInfo; onEdit: () => void }) {
  const deployments = useStore((s) => s.deployments.filter((d) => d.account_id === acc.id));
  const [more, setMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const toast = useStore.getState().pushToast;
  const act = async (fn: () => Promise<{ ok: boolean; message?: string }>, okTitle?: string) => {
    setBusy(true);
    try {
      const r = await fn();
      if (!r.ok) toast({ level: "warning", title: acc.label, message: r.message ?? "Not changed." });
      else if (okTitle) toast({ level: "success", title: okTitle, message: r.message ?? acc.label });
    } catch { /* toast */ } finally { setBusy(false); }
  };
  const k = acc.kpis;
  const env = acc.env_label;
  const running = deployments.filter((d) => d.status === "active");
  return (
    <Glass className="p-4" glow={acc.real_money && acc.armed ? "loss" : acc.ready && acc.armed ? "profit" : undefined}>
      <div className="flex flex-wrap items-center gap-2">
        <span className={`h-2 w-2 rounded-full ${acc.broker === "paper" ? "bg-violet-400" : acc.connected ? "bg-profit" : "bg-warn animate-pulse"}`}
          title={acc.connected ? "Connected" : "Not connected"} />
        <span className="font-display text-sm font-semibold text-white">{acc.label}</span>
        <span className="text-[11px] text-slate-500">{acc.broker_label}{acc.broker === "paper" ? ` · prices: ${acc.data_label}` : ""}</span>
        <span className={`chip text-[10px] ${ENV_CHIP[env] ?? ENV_CHIP.UNKNOWN}`}>{env}</span>
        {!acc.enabled && <span className="chip border-white/15 text-[10px] text-slate-400">DISABLED</span>}
        <span className="num ml-auto text-sm text-cyan-200">{k.known ? `${usd(k.equity)}${k.currency && !["USD", "USDT", "USDC"].includes(k.currency) ? ` ${k.currency}` : ""}` : "—"}</span>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11.5px] text-slate-400">
        <span>Strategies: {running.length ? running.map((d) => d.strategy_label).join(", ") : "none"}</span>
        <span>Open trades: {acc.positions}</span>
        {acc.broker !== "paper" && acc.account?.login && <span>#{acc.account.login}</span>}
      </div>
      {acc.issues.length > 0 && acc.enabled && (
        <ul className="mt-2 space-y-1 rounded-lg border border-warn/30 bg-warn/[0.06] p-2 text-[11.5px]">
          {acc.issues.slice(0, 4).map((i) => <li key={i.code}><span className="text-amber-200">{i.message}</span>{i.fix && <span className="text-slate-400"> · {i.fix}</span>}</li>)}
        </ul>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {acc.broker !== "paper" && (
          <label className="flex items-center gap-2 text-[12px] text-slate-300" title={acc.ready_reason || "Place orders automatically when a strategy finds a setup"}>
            <Switch label="Auto-trading" on={acc.armed} disabled={busy || !acc.enabled}
              onClick={() => act(() => post(`/api/accounts/${acc.id}/arm`, { armed: !acc.armed }))} />
            Auto-trading {acc.armed && !acc.ready ? <span className="text-amber-200">(paused: {acc.ready_reason})</span> : null}
          </label>
        )}
        <label className="flex items-center gap-2 text-[12px] text-slate-300">
          <Switch label="Enabled" on={acc.enabled} disabled={busy}
            onClick={() => act(() => put(`/api/accounts/${acc.id}`, { broker: acc.broker, enabled: !acc.enabled }))} />
          Enabled
        </label>
        <div className="ml-auto flex gap-1.5">
          {acc.broker !== "paper" && <button className="btn-ghost px-2.5 py-1 text-[11px]" disabled={busy} onClick={() => act(() => post(`/api/accounts/${acc.id}/reconnect`), "Reconnected")}>Reconnect</button>}
          <button className="btn-ghost px-2.5 py-1 text-[11px]" onClick={onEdit}>Edit</button>
          {acc.broker !== "paper" && <button className="btn-ghost px-2.5 py-1 text-[11px]" onClick={() => setMore(!more)}>{more ? "Less" : "Symbols & live"}</button>}
          <button className="btn-ghost px-2.5 py-1 text-[11px] text-rose-300" disabled={busy}
            onClick={() => window.confirm(`Delete ${acc.label}? Its saved keys are removed too.`) && act(() => del(`/api/accounts/${acc.id}`), "Account deleted")}>Delete</button>
        </div>
      </div>
      {more && acc.broker !== "paper" && (
        <>
          <SymbolMap acc={acc} />
          <LiveUnlock acc={acc} />
        </>
      )}
    </Glass>
  );
}

export function AccountsSection() {
  const accounts = useStore((s) => s.accounts);
  const [wizard, setWizard] = useState<{ open: boolean; edit?: AccountInfo }>({ open: false });
  const hasMt5 = accounts.some((a) => a.broker === "mt5" && a.enabled);
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <p className="text-[12.5px] text-slate-400">Your trading accounts. Several can trade at once; each has its own AEGIS limits, and the kill switch covers all of them.</p>
        <button className="btn-primary whitespace-nowrap px-4 py-1.5 text-xs" onClick={() => setWizard({ open: true })}>＋ Add account</button>
      </div>
      {accounts.map((a) => <AccountCard key={a.id} acc={a} onEdit={() => setWizard({ open: true, edit: a })} />)}
      {!accounts.length && <Glass className="p-8 text-center text-sm text-slate-400">No accounts yet.</Glass>}
      {hasMt5 && <Mt5StatusCard />}
      <AccountWizard open={wizard.open} edit={wizard.edit} onClose={() => setWizard({ open: false })} />
    </div>
  );
}
