/** Number and date formats from the design spec: real minus sign, signed returns, money without cents, 29 Nov 2021. */
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const MINUS = "\u2212";

export const fd = (iso: string): string => { const [y, m, d] = iso.split("-"); return `${+d} ${MONTHS[+m - 1]} ${y}`; };
export const fdShort = (iso: string): string => { const [y, m] = iso.split("-"); return `${MONTHS[+m - 1]} ${y}`; };
export const sgn = (x: number): string => (x < 0 ? MINUS : "+");
export const pct = (x: number | null, dp = 1): string => (x == null ? "\u2014" : sgn(x) + Math.abs(x * 100).toFixed(dp) + "%");
export const pctU = (x: number | null, dp = 1): string => (x == null ? "\u2014" : (x < 0 ? MINUS : "") + Math.abs(x * 100).toFixed(dp) + "%");
export const usd = (x: number): string => (x < 0 ? MINUS : "") + "$" + Math.round(Math.abs(x)).toLocaleString("en-US");
export const price = (x: number | null): string => (x == null ? "\u2014" : "$" + x.toFixed(2));
/** Contribution is delivered in percentage points already (API: contribution_pp). */
export const pp = (x: number): string => sgn(x) + Math.abs(x).toFixed(1) + " pp";
export const cls = (x: number): string => (x < 0 ? "neg" : "pos");
export const num = (x: number, dp = 0): string => x.toLocaleString("en-US", { maximumFractionDigits: dp });
/** "18 Nov": a day without the year, for rows inside the current year. */
export const fdm = (iso: string): string => { const [, m, d] = iso.split("-"); return `${+d} ${MONTHS[+m - 1]}`; };
/** Signed whole dollars for cash effects: +$110, \u2212$142,560, $0. */
export const usdS = (x: number): string => (Math.round(x) === 0 ? "$0" : sgn(x) + "$" + Math.round(Math.abs(x)).toLocaleString("en-US"));
