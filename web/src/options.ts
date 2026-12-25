import { day } from "./format";

export type Kind = "call" | "put";
export interface Contract { underlying: string; expiry: string; kind: Kind; strike: number }
const TWO_CLASSES: Record<string, string> = { BRKB: "BRK-B", BFB: "BF-B" };

/** AAPL270108C00300000 is Apple, 8 January 2027, a call at 300. Anything else isn't an option. */
export function parseOption(symbol: string): Contract | null {
  const m = /^([A-Z]{1,5})(\d\d)(\d\d)(\d\d)([CP])(\d{8})$/.exec(symbol);
  return m && { underlying: TWO_CLASSES[m[1]] ?? m[1], expiry: `20${m[2]}-${m[3]}-${m[4]}`, kind: m[5] === "C" ? "call" : "put", strike: +m[6] / 1000 };
}
export const named = (symbol: string) => { const o = parseOption(symbol); return o ? `${o.underlying} ${o.strike} ${o.kind}, ${day(o.expiry)}` : symbol; };
export const isShare = (symbol: string) => /^[A-Z]{1,5}(-[A-Z])?$/.test(symbol);
export const contracts = (n: number) => `${n} ${n === 1 ? "contract" : "contracts"}`;

/** Share of a normal distribution below x (Abramowitz and Stegun 26.2.17). */
function below(x: number): number {
  if (x < 0) return 1 - below(-x);
  const t = 1 / (1 + 0.2316419 * x);
  return 1 - (Math.exp((-x * x) / 2) / Math.sqrt(2 * Math.PI)) * t * (0.31938153 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
}
/** The Black-Scholes value, the same estimate as in trader/options.py. */
export function worth(kind: Kind, share: number, strike: number, years: number, rate: number, iv: number): number {
  const sign = kind === "call" ? 1 : -1;
  if (years <= 0 || iv <= 0 || share <= 0) return Math.max(0, sign * (share - strike * (years > 0 ? Math.exp(-rate * years) : 1)));
  const wide = iv * Math.sqrt(years), d1 = (Math.log(share / strike) + (rate + (iv * iv) / 2) * years) / wide;
  return sign * (share * below(sign * d1) - strike * Math.exp(-rate * years) * below(sign * (d1 - wide)));
}
