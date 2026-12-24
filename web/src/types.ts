export type Params = Record<string, number | string>;
export interface Study { name: string; params: Params }
export interface StudyData extends Study { overlay: boolean; lines: Record<string, (number | null)[]> }
export interface Instrument { symbol: string; name: string; currency: string; timezone: string; kind: string; source: string; delay_note: string; lot: number }
export interface ChartData {
  instrument: Instrument; times: number[]; studies: StudyData[];
  open: number[]; high: number[]; low: number[]; close: number[]; volume: number[];
}
export interface CatalogItem { name: string; label: string; params: Params; outputs: string[]; overlay: boolean }
export interface Point { time: number; value: number }
export interface Position { symbol: string; qty: number; avg_price: number; last_price: number; value: number; unrealized: number }
export interface Costs { per_order: number; percent: number; per_unit: number; slippage_bps: number }
export interface Account {
  id: number; name: string; currency: string; starting_cash: number; cash: number; equity: number; buying_power: number;
  costs: Costs; created: number; positions: Position[];
  stats: { n: number; realized: number; fees: number; wins: number; closed: number };
}
export interface Order {
  id: number; account_id: number; symbol: string; side: "buy" | "sell"; type: string; qty: number; price: number | null;
  stop_loss: number | null; take_profit: number | null; role: "entry" | "stop" | "target" | "close"; status: string;
  reason: string | null; source: string; created: number; filled_at: number | null; fill_price: number | null;
  fees: number | null; realized: number | null;
}
export interface Operand { kind: "price" | "number" | "indicator"; field?: string | null; value?: number | null; name?: string | null; params?: Params; output?: string | null; bars_ago?: number }
export interface Condition { left: Operand; op: string; right: Operand }
export interface Group { match: "all" | "any"; conditions: Condition[] }
export interface Spec {
  kind: "rules" | "python"; direction: "long" | "short"; entry: Group; exit: Group; code: string;
  stop: { type: string; value: number } | null; target: { type: string; value: number } | null; sizing: { type: string; value: number };
}
export interface Strategy { id: number; name: string; author: string; updated: number; spec: Spec; needs_approval: boolean }
export interface Metrics {
  final_equity: number; total_return: number; annual_return: number | null; max_drawdown: number; sharpe: number | null; sortino: number | null;
  trades: number; win_rate: number | null; profit_factor: number | null; average_win: number | null; average_loss: number | null;
  average_trade: number | null; fees: number; time_in_market: number; buy_hold_return: number; buy_hold_drawdown?: number;
}
export interface Trade { entry_time: number; exit_time: number; direction: string; qty: number; entry_price: number; exit_price: number; fees: number; pnl: number; return_percent: number; reason: string }
export interface Backtest {
  symbol: string; interval: string; instrument: Instrument; cash: number; costs: Costs; bars: number; start_time: number; end_time: number;
  split_time: number | null; summary: Metrics; parts: { tuning?: Metrics; unseen?: Metrics };
  equity: Point[]; buy_hold: Point[]; drawdown: Point[]; monthly: { month: string; value: number }[]; trades: Trade[]; warnings: string[];
}
export interface Automation { id: number; account_id: number; strategy_id: number; name: string; symbol: string; interval: string; active: number; message: string }
export interface AiProvider { id: string; label: string; stored_in: string | null; model: string | null }
export interface Level { price: number; label: string }
export interface TrendLine { t1: number; p1: number; t2: number; p2: number }
export interface Drawings { levels: Level[]; trends: TrendLine[] }
