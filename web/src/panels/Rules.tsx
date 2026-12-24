import { useApp } from "../store";
import type { CatalogItem, Condition, Group, Operand } from "../types";
import { Button, Info, NumberInput, Segmented, Select } from "../ui";

export const ind = (name: string, params: Record<string, number | string>): Operand => ({ kind: "indicator", name, params, output: "value", bars_ago: 0 });
const PRICES = ["open", "high", "low", "close", "volume"], cap = (s: string) => s[0].toUpperCase() + s.slice(1);

function OperandInput({ value, onChange, catalog, label }: { value: Operand; onChange: (o: Operand) => void; catalog: CatalogItem[]; label: string }) {
  const figures = useApp((s) => s.figures);
  const pick = value.kind === "number" ? "number" : value.kind === "price" ? `price:${value.field}` : value.kind === "company" ? `company:${value.name}` : `ind:${value.name}:${value.output}`;
  const options: [string, string][] = [["number", "A number"], ...PRICES.map((p): [string, string] => [`price:${p}`, cap(p) + (p === "volume" ? "" : " price")]),
    ...catalog.flatMap((c) => c.outputs.map((o): [string, string] => [`ind:${c.name}:${o}`, c.outputs.length > 1 ? `${c.label}, ${o}` : c.label])), ...figures.map((f): [string, string] => [`company:${f.name}`, `${f.label}, US companies`])];
  const change = (v: string) => {
    const [kind, name, output] = v.split(":");
    if (kind === "number") onChange({ kind: "number", value: 50 });
    else if (kind === "price") onChange({ kind: "price", field: name, bars_ago: 0 });
    else if (kind === "company") onChange({ kind: "company", name, bars_ago: 0 });
    else onChange({ kind: "indicator", name, output, params: value.name === name ? value.params : { ...catalog.find((c) => c.name === name)!.params }, bars_ago: 0 });
  };
  return <div className="operand"><Select wide label={label} value={pick} onChange={change} options={options} />
    {value.kind === "number" && <NumberInput label="Number" value={value.value ?? null} onChange={(v) => onChange({ ...value, value: v })} />}
    {value.kind === "indicator" && Object.entries(value.params ?? {}).filter(([k]) => k !== "source").map(([k, v]) => <NumberInput key={k} className="tiny" label={k} unit={k === "length" ? "bars" : k} value={v as number} min={0.1} max={1000} onChange={(x) => onChange({ ...value, params: { ...value.params, [k]: x ?? 0 } })} />)}</div>;
}
/** A list of conditions built from menus, for strategies and alerts. */
export function Rules({ title, info, group, onChange, catalog }: { title: string; info: string; group: Group; onChange: (g: Group) => void; catalog: CatalogItem[] }) {
  const set = (i: number, c: Partial<Condition>) => onChange({ ...group, conditions: group.conditions.map((x, n) => (n === i ? { ...x, ...c } : x)) });
  return <section className="rules"><header><h3>{title} <Info about={title}>{info}</Info></h3>{group.conditions.length > 1 && <Segmented small label="How rules combine" value={group.match} onChange={(match) => onChange({ ...group, match })} options={[["all", "All must be true"], ["any", "Any one is enough"]]} />}</header>
    {group.conditions.map((c, i) => <div className="rule" key={i}><OperandInput label="Compare" value={c.left} catalog={catalog} onChange={(left) => set(i, { left })} />
      <Select label="Comparison" value={c.op} onChange={(op) => set(i, { op })} options={[["above", "is above"], ["below", "is below"], ["crosses_above", "crosses above"], ["crosses_below", "crosses below"]]} />
      <OperandInput label="With" value={c.right} catalog={catalog} onChange={(right) => set(i, { right })} /><Button kind="ghost" small icon="trash" aria-label="Remove rule" onClick={() => onChange({ ...group, conditions: group.conditions.filter((_, n) => n !== i) })} /></div>)}
    <Button small icon="plus" onClick={() => onChange({ ...group, conditions: [...group.conditions, { left: ind("rsi", { length: 14, source: "close" }), op: "below", right: { kind: "number", value: 30 } }] })}>Add a rule</Button></section>;
}
