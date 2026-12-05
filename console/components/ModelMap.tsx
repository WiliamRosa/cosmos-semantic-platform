"use client";

// The model map: data models as boxes and joins as lines labelled with their cardinality,
// laid out left to right like the process graph (the "many" side on the left, the "one" side
// on the right). A box shows how much the model holds; selecting it opens a panel with the
// metrics it feeds, its measures and its business rules, each with its health. Under the
// drawing, the same content as a table for screen readers and small screens.

import dagre from "@dagrejs/dagre";
import {
  Background,
  Controls,
  type Edge,
  Handle,
  MarkerType,
  type Node,
  type NodeProps,
  Position,
  ReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Filter, ShieldAlert } from "lucide-react";
import { useMemo, useState } from "react";
import type { ModelMap, ModelMapMember, ModelMapModel } from "@/lib/api";
import { type Key, useI18n } from "@/lib/i18n";
import { Code, MemberLink, Reasons, STATE_STYLE, StateBadge } from "./ui";

const WIDTH = 220;
const HEIGHT = 104;

type BoxData = { model: ModelMapModel; selected: boolean };

function Flags({ model }: { model: ModelMapModel }) {
  const { t } = useI18n();
  const personal = model.personal_data || model.sensitive_data;
  if (!personal && !model.row_filters) return null;
  return (
    <span className="ml-auto flex items-center gap-1 text-amber-600 dark:text-amber-400">
      {personal && (
        <span title={t(model.sensitive_data ? "model.sensitive" : "model.personal")}>
          <ShieldAlert className="h-3.5 w-3.5" aria-hidden />
        </span>
      )}
      {model.row_filters && (
        <span title={t("model.rowFilters")}>
          <Filter className="h-3.5 w-3.5" aria-hidden />
        </span>
      )}
    </span>
  );
}

function Box({ data }: NodeProps<Node<BoxData>>) {
  const { t, count, label } = useI18n();
  const { model, selected } = data;
  const style = STATE_STYLE[model.state];
  const title = label(model.label ?? undefined, model.name);
  return (
    <div
      className={`cursor-pointer rounded-lg border-2 bg-white px-3 py-2 text-left shadow-sm dark:bg-slate-900 ${style.ring} ${
        selected ? "ring-2 ring-sky-400" : ""
      }`}
      style={{ width: WIDTH, height: HEIGHT }}
    >
      <Handle type="target" position={Position.Left} className="!bg-slate-300" />
      <div className="flex items-center gap-1.5 text-[10px] font-medium uppercase tracking-wide text-slate-500">
        <span className={`h-1.5 w-1.5 rounded-full ${style.dot}`} />
        {t("kind.model")}
        <Flags model={model} />
      </div>
      <div className="truncate text-sm font-semibold text-slate-900 dark:text-slate-100" title={model.name}>
        {model.name}
      </div>
      {title !== model.name && <div className="truncate text-[11px] text-slate-500">{title}</div>}
      <div className="mt-1 grid grid-cols-2 gap-x-2 text-[11px] tabular-nums text-slate-600 dark:text-slate-400">
        <span>{count(model.metrics.length, "model.metric", "model.metrics")}</span>
        <span>{count(model.measures.length, "model.measure", "model.measures")}</span>
        <span>{count(model.dimensions, "model.dimension", "model.dimensions")}</span>
        <span>{count(model.rules.length, "model.rule", "model.rules")}</span>
      </div>
      <Handle type="source" position={Position.Right} className="!bg-slate-300" />
    </div>
  );
}

const nodeTypes = { box: Box };

function layout(map: ModelMap, selected: string | null, cardinality: string) {
  const g = new dagre.graphlib.Graph({ multigraph: true });
  // Right to left: a join points from the "many" model to the "one" model, so the models
  // everything else refers to (customers, products) end up on the right.
  g.setGraph({ rankdir: "RL", nodesep: 28, ranksep: 140 });
  g.setDefaultEdgeLabel(() => ({}));
  map.models.forEach((m) => g.setNode(m.name, { width: WIDTH, height: HEIGHT }));
  map.joins.forEach((j, i) => g.setEdge(j.to, j.from, {}, String(i)));
  dagre.layout(g);
  const nodes: Node<BoxData>[] = map.models.map((m) => {
    const p = g.node(m.name);
    return {
      id: m.name,
      type: "box",
      position: { x: p.x - WIDTH / 2, y: p.y - HEIGHT / 2 },
      data: { model: m, selected: m.name === selected },
    };
  });
  const edges: Edge[] = map.joins.map((j, i) => {
    const active = selected === j.from || selected === j.to;
    return {
      id: `${j.from}->${j.to}-${i}`,
      source: j.from,
      target: j.to,
      label: cardinality,
      labelStyle: { fontSize: 11, fill: "#475569" },
      labelBgStyle: { fill: "#ffffff", fillOpacity: 0.9 },
      labelBgPadding: [4, 2] as [number, number],
      markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14 },
      style: { stroke: active ? "#0ea5e9" : "#94a3b8", strokeWidth: active ? 2 : 1 },
    };
  });
  return { nodes, edges };
}

export function ModelMapView({ map }: { map: ModelMap }) {
  const { t } = useI18n();
  const [selected, setSelected] = useState<string | null>(null);
  const model = map.models.find((m) => m.name === selected) ?? null;
  return (
    <div className="space-y-6">
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
        <Flow map={map} selected={selected} onSelect={setSelected} />
        <aside
          aria-live="polite"
          className="rounded-xl border border-slate-200 bg-white p-4 text-sm dark:border-slate-800 dark:bg-slate-900"
        >
          {model ? (
            <ModelPanel model={model} map={map} />
          ) : (
            <p className="text-slate-600 dark:text-slate-400">{t("model.pick")}</p>
          )}
        </aside>
      </div>
      <ModelTable map={map} onSelect={setSelected} />
    </div>
  );
}

function Flow({
  map,
  selected,
  onSelect,
}: {
  map: ModelMap;
  selected: string | null;
  onSelect: (name: string) => void;
}) {
  const { t } = useI18n();
  const cardinality = t("model.manyToOne");
  const { nodes, edges } = useMemo(
    () => layout(map, selected, cardinality),
    [map, selected, cardinality],
  );
  return (
    <div
      className="h-[420px] min-w-0 rounded-xl border border-slate-200 bg-white sm:h-[540px] dark:border-slate-800 dark:bg-slate-900"
      aria-hidden // the table below carries the same content for assistive technology
    >
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.08, maxZoom: 1.1 }}
        minZoom={0.2}
        nodesDraggable={false}
        nodesConnectable={false}
        onNodeClick={(_, node) => onSelect(node.id)}
      >
        <Background gap={20} color="#e2e8f0" />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}

function joinKeys(keys: { from: string; to: string }[]): string {
  return keys.map((k) => (k.from === k.to ? k.from : `${k.from} = ${k.to}`)).join(", ");
}

function ModelPanel({ model, map }: { model: ModelMapModel; map: ModelMap }) {
  const { t, label } = useI18n();
  const title = label(model.label ?? undefined, model.name);
  const out = map.joins.filter((j) => j.from === model.name);
  const into = map.joins.filter((j) => j.to === model.name);
  return (
    <div className="space-y-4">
      <div>
        <div className="text-xs font-medium uppercase tracking-wide text-slate-500">{t("kind.model")}</div>
        <div className="text-base font-semibold">{model.name}</div>
        {title !== model.name && <div className="text-slate-600 dark:text-slate-400">{title}</div>}
        <div className="mt-1.5">
          <StateBadge state={model.state} />
        </div>
      </div>
      {model.description && <p className="text-slate-700 dark:text-slate-300">{model.description}</p>}
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
        <dt className="text-slate-500">{t("model.table")}</dt>
        <dd className="truncate">
          <Code>{model.table}</Code>
        </dd>
        <dt className="text-slate-500">{t("model.source")}</dt>
        <dd>{model.data_source ?? t("model.defaultSource")}</dd>
        <dt className="text-slate-500">{t("common.owner")}</dt>
        <dd>{model.owner ?? t("common.noOwner")}</dd>
      </dl>
      <Protection model={model} />
      {(out.length > 0 || into.length > 0) && (
        <div>
          <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">{t("model.joins")}</h3>
          <ul className="space-y-0.5 text-slate-700 dark:text-slate-300">
            {out.map((j, i) => (
              <li key={`o${i}`}>
                → {t("model.joinTo", { to: j.to, keys: joinKeys(j.keys) })}{" "}
                <span className="text-slate-500">({t("model.manyToOne")})</span>
              </li>
            ))}
            {into.map((j, i) => (
              <li key={`i${i}`}>← {t("model.joinedBy", { from: j.from })}</li>
            ))}
          </ul>
        </div>
      )}
      <Members title="model.metricsTitle" empty="model.noMetrics" kind="metric" items={model.metrics} />
      <Members title="model.measuresTitle" empty="model.noMeasures" kind="measure" items={model.measures} />
      <Members title="model.rulesTitle" empty="model.noRules" kind="rule" items={model.rules} />
    </div>
  );
}

function Protection({ model }: { model: ModelMapModel }) {
  const { t } = useI18n();
  const flags: { key: Key; hint: Key }[] = [];
  if (model.sensitive_data) flags.push({ key: "model.sensitive", hint: "model.sensitiveHint" });
  else if (model.personal_data) flags.push({ key: "model.personal", hint: "model.personalHint" });
  if (model.row_filters) flags.push({ key: "model.rowFilters", hint: "model.rowFiltersHint" });
  if (!flags.length) return null;
  return (
    <ul className="space-y-1.5">
      {flags.map((f) => (
        <li
          key={f.key}
          className="rounded-lg bg-amber-50 px-2.5 py-1.5 text-amber-900 dark:bg-amber-950 dark:text-amber-200"
        >
          <span className="font-medium">{t(f.key)}.</span> {t(f.hint)}
          {f.key === "model.rowFilters" && model.row_filter_rules && (
            <ul className="mt-1 space-y-0.5">
              {model.row_filter_rules.map((r) => (
                <li key={r.name}>
                  {r.name}: <Code>{r.filter}</Code>
                </li>
              ))}
            </ul>
          )}
        </li>
      ))}
    </ul>
  );
}

function Members({
  title,
  empty,
  kind,
  items,
}: {
  title: Key;
  empty: Key;
  kind: "metric" | "measure" | "rule";
  items: ModelMapMember[];
}) {
  const { t } = useI18n();
  return (
    <div>
      <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
        {t(title)} <span className="tabular-nums">({items.length})</span>
      </h3>
      {items.length === 0 ? (
        <p className="text-slate-500">{t(empty)}</p>
      ) : (
        <ul className="divide-y divide-slate-100 dark:divide-slate-800">
          {items.map((item) => (
            <li key={item.name} className="py-1.5">
              <div className="flex items-start justify-between gap-2">
                <MemberLink id={`${kind}:${item.name}`}>{item.name}</MemberLink>
                <StateBadge state={item.state} />
              </div>
              {item.description && (
                <p className="line-clamp-2 text-xs text-slate-500 dark:text-slate-400">{item.description}</p>
              )}
              {item.state !== "healthy" && <Reasons reasons={item.reasons} />}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ModelTable({ map, onSelect }: { map: ModelMap; onSelect: (name: string) => void }) {
  const { t, count, label } = useI18n();
  const th = "px-4 py-2.5 text-left text-xs font-semibold uppercase tracking-wide text-slate-500";
  return (
    <section className="rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <h2 className="px-4 pt-4 text-sm font-semibold text-slate-900 dark:text-slate-100">{t("model.list")}</h2>
      <div className="overflow-x-auto">
        <table className="mt-2 w-full min-w-[640px] text-sm">
          <thead className="border-b border-slate-200 dark:border-slate-800">
            <tr>
              <th scope="col" className={th}>{t("model.colModel")}</th>
              <th scope="col" className={th}>{t("model.colContents")}</th>
              <th scope="col" className={th}>{t("model.colJoins")}</th>
              <th scope="col" className={th}>{t("model.colProtection")}</th>
              <th scope="col" className={th}>{t("table.status")}</th>
            </tr>
          </thead>
          <tbody>
            {map.models.map((m) => {
              const title = label(m.label ?? undefined, m.name);
              const joins = map.joins.filter((j) => j.from === m.name);
              const protection = [
                m.sensitive_data ? t("model.sensitive") : m.personal_data ? t("model.personal") : null,
                m.row_filters ? t("model.rowFilters") : null,
              ].filter(Boolean);
              return (
                <tr key={m.name} className="border-b border-slate-100 align-top last:border-0 dark:border-slate-800">
                  <th scope="row" className="px-4 py-3 text-left font-normal">
                    <button
                      type="button"
                      onClick={() => {
                        onSelect(m.name);
                        window.scrollTo({ top: 0, behavior: "smooth" });
                      }}
                      className="font-semibold text-sky-700 hover:underline dark:text-sky-400"
                      title={t("model.show")}
                    >
                      {m.name}
                    </button>
                    {title !== m.name && <div className="text-xs text-slate-500">{title}</div>}
                    <div className="text-xs text-slate-500">
                      <Code>{m.table}</Code>
                    </div>
                  </th>
                  <td className="px-4 py-3 tabular-nums text-slate-700 dark:text-slate-300">
                    <div>{count(m.metrics.length, "model.metric", "model.metrics")}</div>
                    <div>{count(m.measures.length, "model.measure", "model.measures")}</div>
                    <div>{count(m.dimensions, "model.dimension", "model.dimensions")}</div>
                    <div>{count(m.rules.length, "model.rule", "model.rules")}</div>
                  </td>
                  <td className="px-4 py-3 text-slate-700 dark:text-slate-300">
                    {joins.length === 0
                      ? t("common.none")
                      : joins.map((j, i) => (
                          <div key={i}>
                            {t("model.joinTo", { to: j.to, keys: joinKeys(j.keys) })}{" "}
                            <span className="text-slate-500">({t("model.manyToOne")})</span>
                          </div>
                        ))}
                  </td>
                  <td className="px-4 py-3 text-slate-700 dark:text-slate-300">
                    {protection.length ? protection.join(", ") : t("common.none")}
                  </td>
                  <td className="px-4 py-3">
                    <StateBadge state={m.state} />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
