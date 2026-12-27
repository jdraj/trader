export const minus = (s: string) => s.replace("-", "−");
export function money(v: number, currency = "", digits = 2) {
  const n = Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return `${v < 0 && Number(v.toFixed(digits)) !== 0 ? "−" : ""}${currency ? currency + " " : ""}${n}`;
}
export const signedMoney = (v: number, c = "") => (v > 0 ? "+" : "") + money(v, c);
export const percent = (v: number | null | undefined, digits = 2) => (v == null ? "n/a" : minus(`${v.toFixed(digits)}%`));
export const signedPercent = (v: number | null | undefined, digits = 2) => (v == null ? "n/a" : (Number(v.toFixed(digits)) > 0 ? "+" : "") + percent(v, digits));
export const decimals = (p: number) => (Math.abs(p) >= 20 ? 2 : Math.abs(p) >= 1 ? 3 : Math.abs(p) >= 0.01 ? 5 : 8);
export const price = (p: number | null | undefined) =>
  p == null ? "" : minus(p.toLocaleString("en-US", { minimumFractionDigits: Math.min(2, decimals(p)), maximumFractionDigits: decimals(p) }));
/** A change in price, with as many decimals as the price itself. */
export const change = (v: number, p: number) => (v > 0 ? "+" : "") + minus(v.toFixed(Math.max(2, Math.min(decimals(p), 4))));
export const day = (iso: string) => new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB", { timeZone: "UTC", day: "numeric", month: "short", year: "numeric" });
export const qty = (q: number) => minus(q.toLocaleString("en-US", { maximumFractionDigits: 6 }));
export function compact(v: number) {
  return minus(Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(v));
}
export const tone = (v: number | null | undefined) => (v == null || Math.abs(v) < 0.005 ? "" : v > 0 ? "up" : "down");
/** For real timestamps, in the user's own time zone. */
export const when = (t: number) => new Date(t * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
/** For chart times, which already read as exchange wall-clock time. */
export const chartDate = (t: number, intraday = false) =>
  new Date(t * 1000).toLocaleString("en-GB", { timeZone: "UTC", day: "numeric", month: "short", year: "numeric", ...(intraday && { hour: "2-digit", minute: "2-digit" }) });
/** Real timestamp to chart time for an exchange's time zone. */
export function toChartTime(t: number, timeZone: string) {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-CA", { timeZone, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" })
    .formatToParts(new Date(t * 1000)).map((x) => [x.type, x.value]));
  return Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second) / 1000;
}
export const sourceName = (s: string) => (s === "you" ? "You" : s === "ai" ? "Assistant" : s.replace(/^(automation|strategy|step plan): /, ""));
