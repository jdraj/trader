import { type ButtonHTMLAttributes, type ReactNode, useEffect, useId, useLayoutEffect, useRef, useState } from "react";

const PATHS: Record<string, string> = {
  chart: "M4 20V4M4 20h16M8 15v-4M8 8v0M12 16V7M16 13V9M8 11h0M20 11V6",
  markets: "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16ZM4 12h16M12 4c5 5 5 11 0 16M12 4c-5 5-5 11 0 16", company: "M5 20V5h9v15M14 10h5v10M3 20h18M8 9h3M8 13h3M8 16h3", screener: "M4 6h16l-6 7v6l-4-2v-4Z",
  options: "M4 16h7l9-10M4 20h16M11 13v6",
  strategies: "M5 6h9M18 6h1M5 12h1M10 12h9M5 18h7M16 18h3M16 4v4M8 10v4M14 16v4",
  news: "M12 4a5.5 5.5 0 0 0-3 10.1V17h6v-2.9A5.5 5.5 0 0 0 12 4ZM10 20h4",
  accounts: "M4 8a2 2 0 0 1 2-2h12v4M4 8v9a2 2 0 0 0 2 2h14v-9H6a2 2 0 0 1-2-2ZM16.5 14.5h0",
  portfolio: "M11 5a7.5 7.5 0 1 0 8 8h-8ZM15 4a6 6 0 0 1 5 5h-5Z",
  journal: "M7 4h11v16H7a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM9 4v16M12 9h3M12 13h3",
  settings: "M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM12 3v3M12 18v3M4.2 7.5l2.6 1.5M17.2 15l2.6 1.5M4.2 16.5 6.8 15M17.2 9l2.6-1.5",
  search: "M11 5a6 6 0 1 0 0 12 6 6 0 0 0 0-12ZM15.5 15.5 20 20", plus: "M12 5v14M5 12h14", close: "M6 6l12 12M18 6 6 18",
  sun: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8ZM12 3v1M12 20v1M3 12h1M20 12h1M5.6 5.6l.7.7M17.7 17.7l.7.7M5.6 18.4l.7-.7M17.7 6.3l.7-.7",
  moon: "M19 14.5A7.5 7.5 0 0 1 9.5 5 7.5 7.5 0 1 0 19 14.5Z", fold: "M5 5h14v14H5zM10 5v14", down: "m7 10 5 5 5-5",
  level: "M4 12h16M8 12h0M16 12h0", trend: "M5 18 19 6", ray: "M5 17v0M5 17 20 7M16 6l4 1-2 4", channel: "M4 14 16 5M8 20 20 11", box: "M5 7h14v10H5z", fib: "M4 5h16M4 10h16M4 14h16M4 19h16", vertical: "M12 4v16", text: "M6 6h12M12 6v13",
  measure: "M4 15 15 4l5 5L9 20ZM8 11l2 2M11 8l2 2", pencil: "M5 19l1-4L16 5l3 3L9 18Z", trash: "M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12", send: "M12 19V6M6 11l6-6 6 6",
  stop: "M8 8h8v8H8z", spark: "M12 4c.6 4.6 3.4 7.4 8 8-4.6.6-7.4 3.4-8 8-.6-4.6-3.4-7.4-8-8 4.6-.6 7.4-3.4 8-8Z", check: "m5 12 5 5 9-10",
  warn: "M12 4 3 19h18L12 4ZM12 10v4M12 16.5v0", history: "M5 12a7 7 0 1 0 2.3-5.2L5 9M5 4.5V9h4.5M12 8.5V12l2.5 1.5", play: "M8 5v14l11-7Z",
  bell: "M6.5 16.5V11a5.5 5.5 0 0 1 11 0v5.5l1.5 1.5H5ZM10 20.5h4", alerts: "M6.5 16.5V11a5.5 5.5 0 0 1 11 0v5.5l1.5 1.5H5ZM10 20.5h4",
  indicator: "M3 14c3 0 3-7 6-7s3 10 6 10 3-6 6-6", copy: "M9 9h10v10H9zM15 9V5H5v10h4", more: "M6 12h0M12 12h0M18 12h0", download: "M12 4v11M7 11l5 5 5-5M5 20h14",
};
export const Icon = ({ name, size = 18 }: { name: string; size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={PATHS[name]} /></svg>
);

type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & { kind?: "primary" | "soft" | "ghost" | "buy" | "sell" | "danger"; small?: boolean; icon?: string; busy?: boolean };
export const Button = ({ kind = "soft", small, icon, busy, children, className = "", ...p }: BtnProps) => (
  <button type="button" {...p} disabled={p.disabled || busy} aria-busy={busy || undefined} className={`btn ${kind} ${small ? "small" : ""} ${children ? "" : "square"} ${className}`}>
    {busy ? <span className="spinner" /> : icon && <Icon name={icon} size={small ? 16 : 18} />}{children}
  </button>
);

export function Segmented<T extends string>({ value, options, onChange, label, small }: { value: T; options: readonly (readonly [T, ReactNode])[]; onChange: (v: T) => void; label: string; small?: boolean }) {
  return (
    <div className={`segmented ${small ? "small" : ""}`} role="group" aria-label={label}>
      {options.map(([v, text]) => <button key={v} type="button" aria-pressed={v === value} onClick={() => onChange(v)}>{text}</button>)}
    </div>
  );
}

export const Select = ({ value, options, onChange, label, wide, disabled }: { value: string; options: readonly (readonly [string, string])[]; onChange: (v: string) => void; label: string; wide?: boolean; disabled?: boolean }) => (
  <span className={`select ${wide ? "wide" : ""}`}>
    <select value={value} onChange={(e) => onChange(e.target.value)} aria-label={label} disabled={disabled}>
      {options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}
    </select><Icon name="down" size={14} />
  </span>
);

export const Switch = ({ on, onChange, label }: { on: boolean; onChange: (v: boolean) => void; label: string }) => (
  <button type="button" role="switch" aria-checked={on} aria-label={label} className="switch" onClick={() => onChange(!on)} />
);

/** Explanations live behind a small (i) so screens stay calm. Works by mouse, keyboard and touch. */
export function Info({ children, about }: { children: ReactNode; about: string }) {
  const id = useId();
  const [at, setAt] = useState<{ x: number; y: number; below: boolean } | null>(null);
  const show = (el: HTMLElement) => {
    const r = el.getBoundingClientRect(), below = r.top < 150;
    setAt({ x: Math.min(Math.max(r.left + r.width / 2, 150), innerWidth - 150), y: below ? r.bottom + 8 : r.top - 8, below });
  };
  return (
    <button type="button" className="info" aria-label={`About ${about}`} aria-describedby={at ? id : undefined}
      onMouseEnter={(e) => show(e.currentTarget)} onMouseLeave={() => setAt(null)} onFocus={(e) => show(e.currentTarget)} onBlur={() => setAt(null)}
      onClick={(e) => show(e.currentTarget)} onKeyDown={(e) => e.key === "Escape" && setAt(null)}>
      <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" aria-hidden="true"><circle cx="8" cy="8" r="7" strokeWidth="1" opacity=".55" /><path d="M8 7.5v4M8 4.75v0" strokeWidth="1.7" strokeLinecap="round" /></svg>{at && <span role="tooltip" id={id} className={`tip ${at.below ? "below" : ""}`} style={{ left: at.x, top: at.y }}>{children}</span>}
    </button>
  );
}

export const Field = ({ label, info, children, hint }: { label: string; info?: ReactNode; children: ReactNode; hint?: ReactNode }) => (
  <div className="field"><div className="field-label"><span>{label}</span>{info && <Info about={label}>{info}</Info>}</div>{children}{hint && <small>{hint}</small>}</div>
);

/** Keeps what's typed as text, so clearing the box or typing "0." works. */
export function NumberInput({ value, onChange, label, min, max, unit, placeholder, className = "" }: { value: number | null; onChange: (v: number | null) => void; label: string; min?: number; max?: number; unit?: string; placeholder?: string; className?: string }) {
  const [text, setText] = useState(value == null ? "" : String(value));
  const parsed = text.trim() === "" ? null : Number(text);
  useEffect(() => { if (value !== parsed) setText(value == null ? "" : String(value)); }, [value]); // eslint-disable-line
  const bad = parsed !== null && (!Number.isFinite(parsed) || (min !== undefined && parsed < min) || (max !== undefined && parsed > max));
  return (
    <span className={`input ${className} ${bad ? "bad" : ""}`}>
      <input inputMode="decimal" value={text} placeholder={placeholder} aria-label={label} aria-invalid={bad || undefined}
        onChange={(e) => { const t = e.target.value; setText(t); const n = t.trim() === "" ? null : Number(t); if (n === null || Number.isFinite(n)) onChange(n); }} />
      {unit && <span className="unit">{unit}</span>}
    </span>
  );
}
export const TextInput = ({ value, onChange, label, ...p }: { value: string; onChange: (v: string) => void; label: string; type?: string; placeholder?: string; autoFocus?: boolean; maxLength?: number; onBlur?: () => void }) => (
  <span className="input"><input value={value} onChange={(e) => onChange(e.target.value)} aria-label={label} autoComplete="off" spellCheck={false} {...p} /></span>
);

export function Modal({ title, onClose, children, actions, wide }: { title: string; onClose: () => void; children: ReactNode; actions?: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); ref.current?.querySelector<HTMLElement>(".modal-body input, footer button")?.focus(); }, []); // not the close button
  return (
    <dialog ref={ref} className={wide ? "wide" : ""} onClose={onClose} onMouseDown={(e) => e.target === ref.current && ref.current?.close()}>
      <header><h2>{title}</h2><Button kind="ghost" small icon="close" aria-label="Close" onClick={() => ref.current?.close()} /></header>
      <div className="modal-body">{children}</div>{actions && <footer>{actions}</footer>}
    </dialog>
  );
}
export const Confirm = ({ title, text, action, onYes, onClose, kind = "danger" }: { title: string; text: string; action: string; kind?: "danger" | "primary"; onYes: () => void; onClose: () => void }) => (
  <Modal title={title} onClose={onClose} actions={<><Button onClick={onClose}>Cancel</Button><Button kind={kind} onClick={() => { onClose(); onYes(); }}>{action}</Button></>}><p>{text}</p></Modal>
);

export function Menu({ button, children, label, align = "left" }: { button: ReactNode; children: (close: () => void) => ReactNode; label: string; align?: "left" | "right" }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null), panel = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => { // keep it on the page, wherever the button ended up
    if (!open || !panel.current) return;
    const r = panel.current.getBoundingClientRect(), from = (ref.current!.closest("main")?.getBoundingClientRect().left ?? 0) + 4;
    const shift = r.left < from ? from - r.left : Math.min(innerWidth - 8 - r.right, 0);
    if (shift) panel.current.style.transform = `translateX(${shift}px)`;
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => !ref.current?.contains(e.target as Node) && setOpen(false);
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); ref.current?.querySelector("button")?.focus(); } };
    document.addEventListener("pointerdown", away); document.addEventListener("keydown", key);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", key); };
  }, [open]);
  return (
    <div className="menu" ref={ref}>
      <button type="button" className="btn soft small" aria-expanded={open} aria-label={label} onClick={() => setOpen(!open)}>{button}<Icon name="down" size={14} /></button>
      {open && <div ref={panel} className={`menu-panel ${align}`}>{children(() => setOpen(false))}</div>}
    </div>
  );
}

export function Tabs<T extends string>({ value, options, onChange, label, end }: { value: T; options: readonly (readonly [T, string, number?])[]; onChange: (v: T) => void; label: string; end?: ReactNode }) {
  const move = (e: React.KeyboardEvent, i: number) => {
    const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    const next = (i + step + options.length) % options.length;
    onChange(options[next][0]);
    (e.currentTarget.parentElement?.children[next] as HTMLElement)?.focus();
  };
  return (
    <div className="tabs"><div role="tablist" aria-label={label}>
      {options.map(([v, text, count], i) => (
        <button key={v} role="tab" type="button" aria-selected={v === value} tabIndex={v === value ? 0 : -1} onClick={() => onChange(v)} onKeyDown={(e) => move(e, i)}>
          {text}{count ? <span className="count">{count}</span> : null}</button>))}
    </div>{end && <div className="tabs-end">{end}</div>}</div>
  );
}

export interface Column<R> { key: string; title: string; num?: boolean; cell: (r: R) => ReactNode; sort?: (r: R) => number | string }
export function Table<R>({ rows, columns, id, empty, start, label }: { rows: R[]; columns: Column<R>[]; id: (r: R) => string | number; empty: ReactNode; start?: [string, 1 | -1]; label: string }) {
  const [sort, setSort] = useState<[string, 1 | -1] | null>(start ?? null);
  const by = sort && columns.find((c) => c.key === sort[0])?.sort;
  const shown = by ? [...rows].sort((a, b) => { const x = by(a), y = by(b); return (x < y ? -1 : x > y ? 1 : 0) * sort![1]; }) : rows;
  if (!rows.length) return <div className="empty">{empty}</div>;
  return (
    <div className="table-wrap" tabIndex={0} role="region" aria-label={label}><table>
      <thead><tr>{columns.map((c) => {
        const dir = sort?.[0] === c.key ? sort[1] : 0;
        return <th key={c.key} className={c.num ? "num" : ""} aria-sort={dir ? (dir > 0 ? "ascending" : "descending") : undefined}>
          {c.sort ? <button type="button" onClick={() => setSort([c.key, dir === -1 ? 1 : -1])}>{c.title}<span className="arrow">{dir ? (dir > 0 ? "▲" : "▼") : ""}</span></button> : c.title}</th>;
      })}</tr></thead>
      <tbody>{shown.map((r) => <tr key={id(r)}>{columns.map((c) => <td key={c.key} className={c.num ? "num" : ""}>{c.cell(r)}</td>)}</tr>)}</tbody>
    </table></div>
  );
}
export const Note = ({ children, kind = "warn" }: { children: ReactNode; kind?: "warn" | "bad" | "plain" }) => <div className={`note ${kind}`}>{kind !== "plain" && <Icon name="warn" size={16} />}<div>{children}</div></div>;
