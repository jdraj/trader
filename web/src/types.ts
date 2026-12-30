export type Params = Record<string, number | string>;
export interface Study { name: string; params: Params }
export interface StudyData extends Study { overlay: boolean; lines: Record<string, (number | null)[]> }
export interface Instrument { symbol: string; name: string; currency: string; timezone: string; kind: string; source: string; delay_note: string; lot: number; fractional: boolean }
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
export interface Operand { kind: "price" | "number" | "indicator" | "company"; field?: string | null; value?: number | null; name?: string | null; params?: Params; output?: string | null; bars_ago?: number }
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
export type AlertSpec = { kind: "price"; side: "above" | "below"; value: number } | { kind: "move"; percent: number } | { kind: "rules"; interval: string; rules: Group; wait_for_close: boolean } | { kind: "news"; words: string } | { kind: "filing"; topics: FilingTopic[] };
export type FilingTopic = "results" | "leaders" | "deals" | "shares" | "trouble";
export interface Alert { id: number; symbol: string | null; name: string; spec: AlertSpec; text: string; active: boolean; created: number; fired: number | null; problem: string | null; waiting: string | null }
export interface AlertEvent { id: number; alert_id: number | null; kind: string; symbol: string | null; title: string; text: string; url: string | null; created: number; ticket_id: number | null }
export interface AiProvider { id: string; label: string; stored_in: string | null; model: string | null; filter: string | null }
/** What one model used for one kind of work. A task is one answer or review, which can take several requests. */
export interface AiUsage { provider: string; model: string; work: string; tasks: number; requests: number; failed: number; input: number; cached: number; written: number; output: number; cost: number; seconds: number }
export interface Level { price: number; label: string }
export type ShapeKind = "level" | "trend" | "ray" | "channel" | "box" | "fib" | "vertical" | "text" | "measure";
export interface ShapePoint { t: number; p: number }
export interface Shape { id: string; kind: ShapeKind; points: ShapePoint[]; color?: number; text?: string; /** Drawn by the assistant and not changed since. */ by?: "ai" }
/** One of the charts on the chart page. */
export interface Cell { symbol: string; interval: string; studies: Study[] }
export type Grid = "1" | "2" | "2r" | "3" | "4";
export interface Layout { name: string; grid: Grid; cells: Cell[]; active: number; linked: boolean; watchOpen: boolean; sideOpen: boolean; bottomOpen: boolean }
export interface Story { id: number; source: string; publisher: string; kind: string; title: string; url: string; summary: string; published: number; symbols: string[] }
export interface Source { id: string; name: string; kind: string; url: string; custom: boolean; on: boolean; error: string | null }
export interface Odds { id: string; title: string; topic: string; url: string; volume_day: number; volume: number; ends: string; outcomes: { name: string; chance: number; change: number }[]; more: number; biggest_move: number }
export interface Idea {
  id: number; symbol: string; name: string; currency: string; direction: "long" | "short"; title: string; thesis: string; risk: string; horizon: string; strength: "weak" | "fair" | "strong";
  price: number; stop: number; target: number; created: number; evidence: { title: string; url?: string; publisher?: string }[];
  status: "open" | "target" | "stopped"; last: number | null; result: number | null; market: number | null; ended: string | null; error?: string; origin: "chat" | "news"; since_news: string | null;
}
export interface IdeaRecord { count: number; open: number; target: number; stopped: number; average: number | null; against_market: number | null }
export interface IdeaList { ideas: Idea[]; record: IdeaRecord; news_record: IdeaRecord }
export interface Highlight { id: number; review: number; title: string; why: string; symbols: string[]; strength: number; evidence: { title: string; url?: string; publisher?: string }[]; state: "listed" | "studying" | "idea" | "note" | "passed" | "limit" | "problem"; detail: string | null; idea_id: number | null }
export interface Review { items: Highlight[]; reviewed: number | null; running: boolean; error: string | null; /** Headlines the AI service's content filter refused in the last review. */ left_out: { count: number; of: number; by: string } | null; hours: number; spent: number; limit: number }
export interface FundMove { name: string; option: string | null; traded: number; action: string; change: number | null; weight: number }
export interface Fund { name: string; period: string; previous: string; filed: string; url: string; total: number; positions: number; moves: FundMove[]; top: { name: string; option: string | null; weight: number }[] }
export interface Insiders { symbol: string; since: string; reports: number; more: boolean; trades: { name: string; role: string; side: "buy" | "sell"; date: string; shares: number; price: number; value: number; planned: boolean }[] }
export interface FilingsSetup { contact: string | null; funds: { id: string; name: string }[]; companies: { symbol: string; name: string }[] }
export type NoteView = "good" | "avoid" | "watch";
export interface NewsNote { id: number; view: NoteView; reason: string; created: number; evidence: { title: string; url?: string; publisher?: string }[] }
export interface NoteGroup { key: string; symbol: string | null; name: string; view: NoteView; since: number; last: number | null; change: number | null; currency: string | null; notes: NewsNote[] }
export interface NoteList { items: NoteGroup[]; averages: Record<NoteView, number | null> }
export interface BrainStatus { connected: boolean; stored_in: string | null; repo: string; ready: boolean; checking: boolean; updated: number | null; problems: Record<string, string>; message: string | null; tables: { name: string; rows: number; updated: number }[] }
export interface MoomooAccount { id: string; real: boolean; shares: boolean; options: boolean; label: string; markets: string[]; currency: string }
export interface MoomooStatus { on: boolean; port: number; real: boolean; real_options: boolean; largest: number; day_loss: number; risk_trade: number; risk_share: number; risk_open: number; real_day_loss: number; real_week_loss: number; loss_streak: number; connected: boolean; message: string | null; accounts: MoomooAccount[]; waiting: number }
export interface MoomooPosition { symbol: string; code: string; name: string; qty: number; can_sell: number; cost: number | null; last: number | null; value: number | null; gain: number | null; currency: string; side: string }
export interface MoomooOrder { id: string; symbol: string; name: string; side: "buy" | "sell"; type: string; qty: number; price: number | null; trigger: number | null; filled: number; fill_price: number | null; status: string; open: boolean; time: string; currency: string; message: string | null }
export interface MoomooDetail extends MoomooAccount { total: number | null; cash: number | null; invested: number | null; power: number | null; positions: MoomooPosition[]; orders: MoomooOrder[] }
export interface Run { id: number; account: string; env: "real" | "paper"; label: string; name: string; symbol: string; currency: string; interval: string; budget: number; active: boolean; message: string; created: number; held: number; result: number | null; waiting: { id: number } | null; prices: string | null }
export interface RunDay { result: number | null; hit: boolean }
export interface RunList { runs: Run[]; today: { limit: number; paper: RunDay; real: RunDay } }
export interface PlanSpec { kind: "trend" | "dip"; steps: number; budget: number; max_loss: number; step_percent: number; stop_percent: number; target_percent: number | null }
export interface PlanOrder { id: number; plan_id: number; step: number | null; side: "buy" | "sell"; why: string; qty: number; price: number; stop: number | null; target: number | null; reason: string | null; status: "waiting" | "sending" | "sent" | "filled" | "cancelled" | "failed" | "skipped" | "withdrawn"; message: string | null; created: number; ticket_id: number | null; filled: number; fill_price: number | null }
export interface StepPlan {
  id: number; account: string; env: "sim" | "paper"; label: string; symbol: string; name: string; currency: string; kind: PlanSpec["kind"]; plan: PlanSpec; active: boolean; message: string; created: number;
  held: number; done: number; price: number | null; average: number | null; spent: number; stop: number | null; target: number | null; next: number | null; result: number | null; waiting: PlanOrder | null; orders: PlanOrder[];
}
export interface PlanStep extends Omit<PlanOrder, "plan_id"> { plan: StepPlan; if_stopped: number | null }
export interface PlanPreview { symbol: string; currency: string; price: number; open: boolean; lot: number; rows: { step: number; price: number; qty: number; spent: number; stop: number; if_stopped: number; target: number | null }[] }
/** `steps` says how many plans got as far as each step. */
export interface PlanTest { symbol: string; interval: string; instrument: Instrument; start_time: number; end_time: number; bars: number; budget: number; summary: Metrics; worst: number; steps: number[]; equity: Point[]; buy_hold: Point[]; plans: Trade[]; warnings: string[] }
export interface Busy { automations: number; runs: number; plans: number; /** Simulated steps waiting for approval. */ steps: { id: number; symbol: string }[]; stops: number; waiting: number; buying: number; real: boolean }
/** The last checks of a real buy. `refused` stops it, and `accept` needs the user to type `phrase`. */
export interface OrderChecks { rows: { name: string; percent: number; limit: number; over: boolean }[]; refused: string[]; accept: string[]; notes: string[]; warnings: string[]; phrase: string }
interface LossLimit { result: number; percent: number; limit: number; hit: boolean }
export interface AccountLimits { open: { percent: number; limit: number; loose: number }; losses: { day: LossLimit; week: LossLimit; streak: { count: number; limit: number; hit: boolean } } | null; problem: string | null; paused: string | null }
export interface LiveTicket {
  id: number; account: string; env: "real" | "paper"; label: string; symbol: string; name: string; currency: string; side: "buy" | "sell"; type: "market" | "limit"; qty: number; price: number; price_source: string;
  stop_loss: number | null; reason: string | null; source: string; created: number; status: "waiting" | "sending" | "sent" | "filled" | "cancelled" | "failed" | "unclear" | "dismissed" | "expired"; message: string | null;
  filled: number; fill_price: number | null; stop_state: "waiting" | "sending" | "placed" | "failed" | "unclear" | "releasing" | "released" | "filled" | "gone" | null; stop_message: string | null;
  watch_stop: number | null; target: number | null; run_id: number | null; multiplier: number;
}
/** A trade the assistant suggested in the chat. `plan` holds the size and figures for one account at the price right now. */
export interface Suggestion {
  id: number; symbol: string; name: string; currency: string; side: "buy" | "sell"; type: "market" | "limit" | "stop"; price: number | null; seen: number; stop_loss: number | null; take_profit: number | null; reason: string; created: number;
  can_place: boolean; order: (Order & { account_name: string }) | null; ticket: LiveTicket | null; accounts: { key: string; label: string; real: boolean }[];
  plan: { account: string; price: number; entry: number; qty: number | null; holding: number; equity: number | null; problem: string | null; notes: string[] } | null;
}
export interface OptionSide { symbol: string; bid: number | null; ask: number | null; last: number | null; volume: number | null; open_interest: number | null; price: number | null; breakeven: number | null; iv: number | null; delta: number | null; theta: number | null; chance: number | null }
export interface OptionChain {
  symbol: string; name: string; currency: string; price: number; expiry: string; days: number; years: number; rate: number; size: number; source: string; open: boolean; quoted: boolean;
  dates: { expiry: string; days: number }[]; rows: { strike: number; call: OptionSide | null; put: OptionSide | null }[];
}
export interface WorldItem { symbol: string; name: string; at: [number, number] | null; price: number; change: number; change_percent: number; day: string; spark: number[] }
export interface World { updated: number; groups: { name: string; items: WorldItem[] }[] }
export interface MapShare { symbol: string; name: string; sector: string; size: number; change_1d: number | null; change_1w: number | null; change_1m: number | null; change_3m: number | null; change_6m: number | null; change_1y: number | null; above_200_day: number | null; pe: number | null; revenue_growth: number | null; net_margin: number | null }
export interface MarketMap { day: string; size: string; currency: string; shares: MapShare[]; sectors: ({ sector: string; shares: number; rising: number; pe: number | null } & Record<string, number | string | null>)[] }
export interface SwingRow {
  symbol?: string; name?: string; market?: string; sector: string | null; shares?: number; top?: string[]; results?: number; chance: number; times_usual: number; expected_move: number; big_move?: number; results_day?: string | null; why?: string;
}
export interface Swings { group: string; day: string; rows: SwingRow[]; test: { any_time: number; flagged: number; since: number; until: number } | null }
export interface Economy {
  series: { country: string; name: string; unit: string; points: [string, number][] }[]; yields: { day: string; us_3m: number | null; us_2y: number | null; us_10y: number | null }[];
  futures: { name: string; symbol: string | null; day: string; net_percent: number; crowding: number }[];
}
export interface Figure { name: string; label: string; unit: string; about: string }
export interface Period { end: string; revenue: number | null; net_income: number | null; free_cash: number | null }
export interface Company {
  symbol: string; name: string; sector: string | null; industry: string | null; about: string | null; shariah: boolean | null; source: "sec" | "yahoo"; currency: string; price: number | null; price_day: string | null; to: string;
  ratios: Record<string, number | null>; sector_range: Record<string, number[]>; years: Period[]; quarters: Period[]; balance: { end: string; cash: number | null; long_term_debt: number | null; equity: number | null }[];
  margins: { end: string; net: number | null; operating: number | null }[]; value: { day: string; pe: number }[]; reports: { day: string; kind: string }[]; next_report: { day: string; estimate: boolean } | null;
  peers: { symbol: string; name: string; market_value: number; pe: number | null; revenue_growth: number | null; net_margin: number | null; return_on_equity: number | null; debt_to_equity: number | null; change_1y: number | null }[];
}
export interface ScreenField extends Figure { group: string }
export interface ScreenOptions { ready: boolean; markets: { name: string; sectors: string[]; day: string }[]; fields: ScreenField[] }
export interface ScreenRule { field: string; side: "min" | "max"; value: number | null }
export interface Screen { market: string; sector: string; shariah: boolean; all_shares: boolean; rules: ScreenRule[] }
export interface ScreenRow { symbol: string; name: string; sector: string | null; [field: string]: number | string | null }
export type JournalKind = "real" | "paper" | "sim";
export type JournalBy = "setup" | "entry" | "market" | "time" | "weekday" | "held" | "symbol" | "direction";
export interface JournalSum { trades: number; wins: number; win_rate: number | null; total: number; average: number | null; average_win: number | null; average_loss: number | null; profit_factor: number | null; best: number | null; worst: number | null; few: boolean }
export interface JournalGroup extends JournalSum { name: string; /** The average of the trades outside this group. */ others: number | null; /** It differs from those by more than luck easily explains. */ clear: boolean }
export interface JournalTrade { key: string; symbol: string; name: string; currency: string; direction: "long" | "short"; opened: number; closed: number; setup: string | null; auto: string | null; note: string; qty: number; entry: number; exit: number; fees: number; ended: boolean; /** In the journal's currency. */ net: number; /** In the trade's own currency. */ own: number; return_percent: number | null; times_risk: number | null;
  verdict: Verdict | null; own_verdict: Verdict | null; why: string | null; reviewed: boolean; entry_names: string[]; measured: { move_before?: number; trend?: number; best_percent?: number; worst_percent?: number; after_percent?: number } }
export type Verdict = "good" | "mixed" | "bad";
export interface Lesson { id: number; kind: "do" | "avoid"; text: string; origin: "ai" | "you"; about: string | null; trades: number; win_rate: number | null; average: number | null; others: number | null; clear: boolean }
export interface Journal {
  lessons: Lesson[]; reviewing: boolean;
  where: JournalKind; counts: Record<JournalKind, number>; currency: string; converted: boolean; summary: JournalSum; line: Point[]; breakdown: Partial<Record<JournalBy, JournalGroup[]>>; standouts: (JournalGroup & { by: JournalBy })[];
  trades: JournalTrade[]; open: { key: string; symbol: string; held: number; currency: string; taken: number | null }[]; missing: { symbol: string; qty: number }[]; no_fees: number; setups: string[]; few: number;
  sync: { running: boolean; error: string | null; last: number | null; on: boolean; auto: boolean };
}

export type RiskLevel = "low" | "medium" | "high";
export type PortfolioRole = "world" | "country" | "industry" | "bonds" | "gold" | "company" | "coin";
export interface PortfolioAsk { amount: number; currency: string; years: "short" | "middle" | "long"; spending: number | null; most_loss: number | null; markets: string[]; wishes: string; count_owned?: boolean }
export interface PortfolioPlan {
  amount: number; limited: boolean; invested: number; swing: number; bad_year: number; bad_year_money: number; annual: number; annual_without_coins: number | null; worst_fall: number; worst_year: number;
  too_dear: string[]; line: number[]; holdings: { symbol: string; weight: number; value: number; qty: number }[];
}
export interface SuggestedPortfolio {
  id: number; created: number; ask: PortfolioAsk; plans: Record<RiskLevel, PortfolioPlan>; fits: RiskLevel; free: number; aside: number; times: number[]; own?: OwnedThen | null; world: { annual: number; worst_fall: number; worst_year: number; line: number[] };
  holdings: { symbol: string; name: string; role: PortfolioRole; reason: string; currency: string; price: number; lot: number; lot_sure: boolean; smallest: number; swing: number }[];
  words: { summary: string; low: string; medium: string; high: string; risks: string[] } | null; model: string | null; simulated?: Partial<Record<RiskLevel, number[]>>;
}
export type OwnedKey = "cash" | "gold" | "epf" | "deposits" | "asb" | "shares" | "coins" | "prs" | "property" | "other";
export type DebtKey = "home_loan" | "loans" | "cards";
export type IncomeKey = "salary" | "rental" | "dividends" | "business" | "other_income";
export interface Month { income: number; passive: number; spending: number | null; left: number | null }
export interface Wealth { owned: Partial<Record<OwnedKey, number>>; gold_in: "grams" | "ringgit"; debts: Partial<Record<DebtKey, number>>; income: Partial<Record<IncomeKey, number>>; spending: number | null }
export interface WealthPage { entered: Wealth; values: Partial<Record<OwnedKey, number | null>>; total: number; debts: number; net: number; month: Month; gold_gram: { price: number; time: number } | null; epf: { year: number; rate: number } }
/** What a suggestion took into account, in its own currency. changed: percent of the money by the plain mix, and after. */
export interface OwnedThen { values: Partial<Record<OwnedKey, number>>; debts: Partial<Record<DebtKey, number>>; month: Month; covered: number; total: number; changed: Record<RiskLevel, Partial<Record<"gold" | "coin" | "bonds", [number, number]>>> }
export interface PortfolioPage { building: boolean; error: string | null; last_ask: PortfolioAsk | null; saved: { id: number; created: number; amount: number; currency: string }[]; current: SuggestedPortfolio | null }
