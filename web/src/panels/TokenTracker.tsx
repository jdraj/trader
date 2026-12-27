import { useState } from "react";
import { api, usePolled } from "../api";
import { compact } from "../format";
import { useApp } from "../store";
import type { AiUsage } from "../types";
import { type Column, Info, Segmented, Select, Table } from "../ui";

type Row = Omit<AiUsage, "work">;
interface Report { rows: AiUsage[]; work: Record<string, string>; since: number | null }
const DAYS = [["1", "24 hours"], ["7", "7 days"], ["30", "30 days"], ["0", "All"]] as const;
const SUMS = ["tasks", "requests", "failed", "input", "cached", "written", "output", "cost", "seconds"] as const;
const dollars = (v: number) => (v === 0 ? "$0" : v < 0.0001 ? "<$0.0001" : `$${v.toFixed(v < 0.1 ? 4 : 2)}`);
const read = (r: Row) => r.input + r.cached + r.written;
const each = (r: Row, v: number) => (r.tasks ? v / r.tasks : 0);

function perModel(rows: AiUsage[]): Row[] {
  const found = new Map<string, Row>();
  for (const { work: _, ...r } of rows) {
    const key = `${r.provider}|${r.model}`, sum = found.get(key);
    if (sum) for (const k of SUMS) sum[k] += r[k];
    else found.set(key, { ...r });
  }
  return [...found.values()];
}

/** The tokens, time and cost of each AI model, to compare them. */
export function TokenTracker() {
  const [days, setDays] = useState<(typeof DAYS)[number][0]>("30"), [work, setWork] = useState("");
  const { data, error } = usePolled<Report>(() => api(`ai/usage?days=${days}`), days, 15000), ai = useApp((s) => s.ai);
  const rows = perModel((data?.rows ?? []).filter((r) => !work || r.work === work));
  const average = (key: string, title: string, value: (r: Row) => number, show: (v: number) => string): Column<Row> =>
    ({ key, title, num: true, sort: (r) => each(r, value(r)), cell: (r) => (r.tasks ? show(each(r, value(r))) : "n/a") });
  const columns: Column<Row>[] = [
    { key: "model", title: "Model", sort: (r) => r.model, cell: (r) => <div className="usage-model"><b>{r.model}</b><small>{ai.find((p) => p.id === r.provider)?.label ?? r.provider}{r.failed > 0 && `, ${r.failed} failed`}</small></div> },
    { key: "tasks", title: "Answers", num: true, sort: (r) => r.tasks, cell: (r) => r.tasks.toLocaleString("en-US") },
    { key: "read", title: "Tokens in", num: true, sort: read, cell: (r) => compact(read(r)) },
    { key: "output", title: "Tokens out", num: true, sort: (r) => r.output, cell: (r) => compact(r.output) },
    average("each", "Tokens / answer", (r) => read(r) + r.output, compact),
    average("time", "Time / answer", (r) => r.seconds, (v) => `${v.toFixed(1)} s`),
    average("price", "Cost / answer", (r) => r.cost, dollars),
    { key: "cost", title: "Total cost", num: true, sort: (r) => r.cost, cell: (r) => dollars(r.cost) },
  ];
  return <>
    <h2 className="group">Token tracker <Info about="the token tracker">Counts every request Trader sends to an AI from the version that added this tracker. One answer can take several requests, because the model looks things up in between. Thinking counts as tokens out. Cost is an estimate from list prices: free tokens and discounts aren't taken off, so your provider's bill is what counts. Compare models on the same kind of work, because a chart analysis uses far fewer tokens than a long question.</Info></h2>
    <section className="panel usage"><header><Select label="Kind of work" value={work} onChange={setWork} options={[["", "All work"], ...Object.entries(data?.work ?? {})]} /><Segmented small label="Period" value={days} onChange={setDays} options={DAYS} /></header>
      {error && !data ? <p className="error pad">{error}</p> : data && <Table label="Tokens used by each model" rows={rows} columns={columns} id={(r) => `${r.provider}|${r.model}`} start={["cost", -1]} empty={data.since ? "Nothing was used for this in this period." : "Nothing yet. Ask the assistant something, and what it used shows up here."} />}</section>
  </>;
}
