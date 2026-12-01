/**
 * Every setting project.yaml can hold, as a form generated from the pipeline's
 * own schema.
 *
 * The board panel's hand-written fields cover the outline, the stackup and the
 * net classes' widths. Everything else a board is tuned with (planes, via
 * sizes, placement hints, test points, the routing settings) could only be
 * edited as text, by someone who already knew the key existed. This form walks
 * project_config.v1.json and gives each property a control, so a key added to
 * the schema appears here without anyone writing a field for it.
 *
 * Beside each control are the setting's name, what it does and a hint on when
 * to change it, from project_config.help.v1.json, and the key as it is written
 * in the file, so the form and the text stay recognisably the same thing.
 *
 * Two rules it keeps:
 *
 * - A setting left empty is removed from the file, not written as a blank or
 *   as its default. The file says only what someone decided.
 * - An empty list is not the same as no list (`fanout: []` turns fan-out off;
 *   no `fanout` leaves it automatic), so a list is unset only by its own
 *   "Not set" button, never by removing its last entry.
 */

import { useMemo, useState, type ReactNode } from "react";

type Schema = Record<string, unknown>;

export type SettingHelp = {
  label: string;
  help: string;
  hint?: string;
  unit?: string;
  default?: string;
};

type Ctx = {
  root: Schema;
  help: Record<string, SettingHelp>;
  errors: string[];
  /** Lower-cased search text; empty shows everything. */
  filter: string;
  /** A search is on, and this part of the form matched it as a whole. */
  searching?: boolean;
};

type Prop = { key: string; schema: Schema; helpPath: string };

const isMap = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === "object" && !Array.isArray(v);

/** A `$ref` into `$defs`, followed. The definition's name is returned so its
 *  properties are helped under `$name.key`, once, wherever it is used. */
function deref(node: Schema, root: Schema): { node: Schema; def: string | null } {
  const ref = node.$ref;
  if (typeof ref !== "string" || !ref.startsWith("#/$defs/")) return { node, def: null };
  const name = ref.slice("#/$defs/".length);
  const target = (root.$defs as Record<string, Schema> | undefined)?.[name] ?? {};
  // The referring node's own keys win: its description is about this use.
  const own = { ...node };
  delete own.$ref;
  return { node: { ...target, ...own, properties: undefined, __own: node.properties, __def: target.properties }, def: name };
}

/** The properties of an object schema: the definition's, then its own. */
function propsOf(raw: Schema, helpPath: string, root: Schema): Prop[] {
  const { node, def } = deref(raw, root);
  const out: Prop[] = [];
  const add = (props: unknown, base: string) => {
    if (!isMap(props)) return;
    for (const [key, schema] of Object.entries(props)) {
      if (out.some((p) => p.key === key)) continue;
      out.push({ key, schema: schema as Schema, helpPath: base ? `${base}.${key}` : key });
    }
  };
  if (def) {
    add(node.__def, `$${def}`);
    add(node.__own, helpPath);
  } else {
    add(raw.properties, helpPath);
  }
  return out;
}

/** Where the help for what is inside a setting lives: under the definition's
 *  name when the setting is one, under its own path otherwise. */
function baseOf(raw: Schema, helpPath: string, root: Schema): string {
  const { def } = deref(raw, root);
  return def ? `$${def}` : helpPath;
}

type Kind =
  | "variant" | "enum" | "boolean" | "number" | "string" | "pair" | "points"
  | "multi" | "array" | "object" | "map" | "json";

function typesOf(node: Schema): string[] {
  const t = node.type;
  return Array.isArray(t) ? (t as string[]) : typeof t === "string" ? [t] : [];
}

function isPair(node: Schema, root: Schema): boolean {
  const n = deref(node, root).node;
  return typesOf(n).includes("array") && n.minItems === 2 && n.maxItems === 2 &&
    isMap(n.items) && typesOf(n.items as Schema).includes("number");
}

function kindOf(raw: Schema, root: Schema): Kind {
  const { node, def } = deref(raw, root);
  const types = typesOf(node);
  const hasProps = def ? isMap(node.__def) || isMap(node.__own) : isMap(raw.properties);
  if (Array.isArray(node.enum)) return "enum";
  if (types.includes("boolean")) return "boolean";
  if (types.includes("number") || types.includes("integer")) {
    return types.includes("string") ? "string" : "number";
  }
  if (types.includes("string")) return "string";
  if (types.includes("array")) {
    if (isPair(raw, root)) return "pair";
    const items = isMap(node.items) ? (node.items as Schema) : {};
    if (isPair(items, root)) return "points";
    if (Array.isArray(deref(items, root).node.enum)) return "multi";
    return "array";
  }
  if (hasProps) return "object";
  if (Array.isArray(node.oneOf)) return "variant";
  if (isMap(node.additionalProperties)) return "map";
  return "json";
}

/** Text a search can match for one setting, and for everything under it. */
function searchText(raw: Schema, helpPath: string, ctx: Ctx, depth = 0): string {
  const h = ctx.help[helpPath];
  let text = `${helpPath} ${h?.label ?? ""} ${h?.help ?? ""} ${h?.hint ?? ""}`;
  if (depth > 8) return text;
  const { node } = deref(raw, ctx.root);
  const base = baseOf(raw, helpPath, ctx.root);
  for (const p of propsOf(raw, helpPath, ctx.root)) text += " " + searchText(p.schema, p.helpPath, ctx, depth + 1);
  if (isMap(node.items)) text += " " + searchText(node.items as Schema, `${base}[]`, ctx, depth + 1);
  if (isMap(node.additionalProperties)) {
    text += " " + searchText(node.additionalProperties as Schema, `${base}.*`, ctx, depth + 1);
  }
  for (const b of (node.oneOf as Schema[] | undefined) ?? []) text += " " + inside(b, base, ctx, depth + 1);
  return text.toLowerCase();
}

/** A oneOf branch is the same setting written another way: only what is
 *  inside it adds anything to search. */
function inside(branch: Schema, base: string, ctx: Ctx, depth: number): string {
  let text = "";
  for (const p of propsOf(branch, base, ctx.root)) text += " " + searchText(p.schema, p.helpPath, ctx, depth + 1);
  const node = deref(branch, ctx.root).node;
  if (isMap(node.items)) text += " " + searchText(node.items as Schema, `${base}[]`, ctx, depth + 1);
  return text;
}

function shows(raw: Schema, helpPath: string, ctx: Ctx): boolean {
  return !ctx.filter || searchText(raw, helpPath, ctx).includes(ctx.filter);
}

/** When a setting's own name or help matches, everything under it is shown. */
function under(raw: Schema, helpPath: string, ctx: Ctx): Ctx {
  if (!ctx.filter) return ctx;
  const h = ctx.help[helpPath];
  const own = `${helpPath} ${h?.label ?? ""} ${h?.help ?? ""} ${h?.hint ?? ""}`.toLowerCase();
  return own.includes(ctx.filter) ? { ...ctx, filter: "", searching: true } : ctx;
}

const errorsAt = (ctx: Ctx, path: string) =>
  ctx.errors.filter((e) => e.startsWith(`${path}: `)).map((e) => e.slice(path.length + 2));
const errorsUnder = (ctx: Ctx, path: string) =>
  ctx.errors.some((e) => e.startsWith(`${path}: `) || e.startsWith(`${path}.`));

const join = (path: string, key: string | number) => (path ? `${path}.${key}` : String(key));

function isSet(v: unknown): boolean {
  return v !== undefined && v !== null;
}

type FieldProps = {
  schema: Schema;
  value: unknown;
  onChange: (v: unknown) => void;
  /** Where the value is in the file: `routing.retry.0.max_ripup`. */
  path: string;
  /** Where its help is: `$krt_search.max_ripup`. */
  helpPath: string;
  ctx: Ctx;
  /** Shown in place of the help's label: an entry's name or number. */
  title?: string;
  /** An empty object stays `{}` rather than being removed (a required key,
   *  a list entry, a named entry of a map). */
  keepEmpty?: boolean;
  onRemove?: () => void;
};

export function Field(props: FieldProps): ReactNode {
  const { schema, path, helpPath, ctx } = props;
  if (!shows(schema, helpPath, ctx)) return null;
  const kind = kindOf(schema, ctx.root);
  const inner = { ...props, ctx: under(schema, helpPath, ctx) };
  if (kind === "object" || kind === "map" || kind === "array" || kind === "variant") {
    return <Group {...inner} kind={kind} />;
  }
  return (
    <Leaf {...props} kind={kind}>
      {kind === "enum" ? <EnumControl {...props} />
        : kind === "boolean" ? <BooleanControl {...props} />
        : kind === "number" ? <NumberControl {...props} />
        : kind === "string" ? <StringControl {...props} />
        : kind === "pair" ? <PairControl {...props} />
        : kind === "points" ? <PointsControl {...props} />
        : kind === "multi" ? <MultiControl {...props} />
        : <JsonControl {...props} />}
      {errorsAt(ctx, path).map((e) => (
        <p key={e} className="sf-error" role="alert">{e}</p>
      ))}
    </Leaf>
  );
}

/** The words round a control: name, the key in the file, help and hint. */
function Chrome({ helpPath, path, ctx, title, schema }: FieldProps) {
  const h = ctx.help[helpPath];
  // A schema description is written for maintainers; it is the fallback for
  // a setting the help file has not caught up with, never the first choice.
  const help = h?.help ?? (typeof schema.description === "string" ? schema.description : "");
  return {
    label: title ?? h?.label ?? path.split(".").pop() ?? path,
    head: (
      <>
        {path && <code className="sf-key">{path}</code>}
        {h?.unit && <span className="sf-unit">{h.unit}</span>}
        {h?.default && <span className="sf-default">default: {h.default}</span>}
      </>
    ),
    notes: (
      <>
        {help && <p className="sf-help">{help}</p>}
        {h?.hint && (
          <p className="sf-hint">
            <strong>Hint.</strong> {h.hint}
          </p>
        )}
      </>
    ),
  };
}

function Leaf(props: FieldProps & { kind: Kind; children: ReactNode }) {
  const c = Chrome(props);
  return (
    <div className={`sf-field${isSet(props.value) ? " sf-set" : ""}`} data-setting={props.path}>
      <div className="sf-head">
        <span className="sf-label">{c.label}</span>
        {c.head}
        {props.onRemove && (
          <button type="button" className="sf-mini" onClick={props.onRemove} aria-label={`Remove ${c.label}`}>
            Remove
          </button>
        )}
      </div>
      {props.children}
      {c.notes}
    </div>
  );
}

function EnumControl({ schema, value, onChange, path, helpPath, ctx }: FieldProps) {
  const raw = deref(schema, ctx.root).node.enum as unknown[];
  // 0 and 0.0 are one value once parsed; the schema lists both for YAML's sake.
  const options = raw.filter((v, i) => raw.findIndex((o) => o === v) === i);
  const at = options.findIndex((o) => o === value);
  const dflt = ctx.help[helpPath]?.default;
  return (
    <select
      aria-label={path}
      value={at >= 0 ? String(at) : isSet(value) ? "other" : ""}
      onChange={(e) => onChange(e.target.value === "" ? undefined : options[Number(e.target.value)])}
    >
      <option value="">{dflt ? `Not set (${dflt})` : "Not set"}</option>
      {at < 0 && isSet(value) && <option value="other">{JSON.stringify(value)} (not allowed)</option>}
      {options.map((o, i) => (
        <option key={i} value={i}>{String(o)}</option>
      ))}
    </select>
  );
}

function BooleanControl({ value, onChange, path, helpPath, ctx }: FieldProps) {
  const dflt = ctx.help[helpPath]?.default;
  return (
    <select
      aria-label={path}
      value={value === true ? "yes" : value === false ? "no" : ""}
      onChange={(e) => onChange(e.target.value === "" ? undefined : e.target.value === "yes")}
    >
      <option value="">{dflt ? `Not set (${dflt})` : "Not set"}</option>
      <option value="yes">Yes</option>
      <option value="no">No</option>
    </select>
  );
}

function NumberControl({ schema, value, onChange, path, helpPath, ctx }: FieldProps) {
  const node = deref(schema, ctx.root).node;
  const integer = typesOf(node).includes("integer");
  return (
    <input
      type="number"
      aria-label={path}
      value={typeof value === "number" ? value : ""}
      min={(node.minimum ?? node.exclusiveMinimum) as number | undefined}
      max={(node.maximum ?? node.exclusiveMaximum) as number | undefined}
      step={integer ? 1 : "any"}
      placeholder={ctx.help[helpPath]?.default ?? ""}
      onChange={(e) => onChange(e.target.value === "" ? undefined : Number(e.target.value))}
    />
  );
}

function StringControl({ value, onChange, path, helpPath, ctx }: FieldProps) {
  return (
    <input
      type="text"
      aria-label={path}
      value={isSet(value) ? String(value) : ""}
      placeholder={ctx.help[helpPath]?.default ?? ""}
      onChange={(e) => onChange(e.target.value === "" ? undefined : e.target.value)}
    />
  );
}

function PairControl({ value, onChange, path }: FieldProps) {
  const pair = Array.isArray(value) ? value : [];
  const set = (i: 0 | 1, text: string) => {
    const next = [pair[0], pair[1]];
    next[i] = text === "" ? undefined : Number(text);
    // Both emptied is the setting removed; one emptied is a pair mid-edit.
    onChange(next[0] === undefined && next[1] === undefined ? undefined : [next[0] ?? 0, next[1] ?? 0]);
  };
  return (
    <span className="sf-pair">
      {[0, 1].map((i) => (
        <input
          key={i}
          type="number"
          step="any"
          aria-label={`${path} ${i === 0 ? "first" : "second"} value`}
          value={typeof pair[i] === "number" ? pair[i] : ""}
          onChange={(e) => set(i as 0 | 1, e.target.value)}
        />
      ))}
      {/* An emptied box reads as 0 while the other holds a number, so the
          pair could never be emptied box by box: a shape kept its origin for
          good, and a polygon is refused while it has one (Codex, PR #119). */}
      {Array.isArray(value) && (
        <button type="button" className="sf-mini" onClick={() => onChange(undefined)} aria-label={`Unset ${path}`}>
          Not set
        </button>
      )}
    </span>
  );
}

/** A list of points, one `x, y` per line. */
function PointsControl({ value, onChange, path }: FieldProps) {
  const asText = (v: unknown) =>
    Array.isArray(v) ? v.map((p) => (Array.isArray(p) ? p.join(", ") : "")).join("\n") : "";
  const [text, setText] = useState(() => asText(value));
  const [bad, setBad] = useState<string | null>(null);
  // The value this text stands for. List entries are keyed by position, so
  // after a reorder or a removal this control is handed another entry's
  // value: left showing the old text, the next keystroke wrote the old
  // shape's points over the new one (Codex, PR #119).
  const [mine, setMine] = useState(value);
  if (!same(value, mine)) {
    setMine(value);
    setText(asText(value));
    setBad(null);
  }
  return (
    <>
      <textarea
        aria-label={path}
        rows={Math.min(10, Math.max(3, text.split("\n").length))}
        value={text}
        placeholder={"0, 0\n10, 0\n10, 5"}
        onChange={(e) => {
          setText(e.target.value);
          const parsed = parsePoints(e.target.value);
          setBad(parsed.error);
          if (!parsed.error) {
            setMine(parsed.points);
            onChange(parsed.points);
          }
        }}
      />
      {bad && <p className="sf-error" role="alert">{bad}</p>}
    </>
  );
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

export function parsePoints(text: string): { points: number[][] | undefined; error: string | null } {
  const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);
  if (!lines.length) return { points: undefined, error: null };
  const points: number[][] = [];
  for (const [i, line] of lines.entries()) {
    const parts = line.split(/[\s,]+/).filter(Boolean).map(Number);
    if (parts.length !== 2 || parts.some((n) => !Number.isFinite(n))) {
      return { points: undefined, error: `Line ${i + 1} is not two numbers: "${line}"` };
    }
    points.push(parts);
  }
  return { points, error: null };
}

function MultiControl({ schema, value, onChange, path, ctx }: FieldProps) {
  const items = deref(deref(schema, ctx.root).node.items as Schema, ctx.root).node;
  const options = items.enum as unknown[];
  const chosen = Array.isArray(value) ? value : [];
  return (
    <span className="sf-multi" role="group" aria-label={path}>
      {options.map((o) => (
        <label key={String(o)} className="inline">
          <input
            type="checkbox"
            checked={chosen.includes(o)}
            onChange={(e) => {
              // In the schema's order, whatever order they were ticked in.
              const next = options.filter((x) => (x === o ? e.target.checked : chosen.includes(x)));
              onChange(next.length ? next : undefined);
            }}
          />
          {String(o)}
        </label>
      ))}
    </span>
  );
}

/** Anything the form has no control for: the value itself, as JSON. */
function JsonControl({ value, onChange, path }: FieldProps) {
  const [text, setText] = useState(() => (isSet(value) ? JSON.stringify(value) : ""));
  const [bad, setBad] = useState(false);
  // As in PointsControl: the text follows a value that changed under it.
  const [mine, setMine] = useState(value);
  if (!same(value, mine)) {
    setMine(value);
    setText(isSet(value) ? JSON.stringify(value) : "");
    setBad(false);
  }
  return (
    <>
      <input
        type="text"
        aria-label={path}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          if (e.target.value.trim() === "") {
            setBad(false);
            setMine(undefined);
            onChange(undefined);
            return;
          }
          try {
            const parsed = JSON.parse(e.target.value);
            setMine(parsed);
            onChange(parsed);
            setBad(false);
          } catch {
            setBad(true);
          }
        }}
      />
      {bad && <p className="sf-error" role="alert">Not valid JSON yet; nothing is changed until it is.</p>}
    </>
  );
}

function Group(props: FieldProps & { kind: Kind }) {
  const { schema, value, path, helpPath, ctx, kind } = props;
  const c = Chrome(props);
  const body =
    kind === "object" ? <ObjectBody {...props} />
    : kind === "map" ? <MapBody {...props} />
    : kind === "array" ? <ArrayBody {...props} />
    : <VariantBody {...props} />;
  const count =
    Array.isArray(value) ? `${value.length} ${value.length === 1 ? "entry" : "entries"}`
    : isMap(value) ? (props.onRemove ? preview(value) : "set") : isSet(value) ? String(value) : "not set";
  // Open when searching, when it holds a problem, or when it is an entry the
  // user is in the middle of; otherwise closed, so the page starts as a list
  // of headings rather than a wall of 135 fields.
  const forced = !!ctx.filter || !!ctx.searching || errorsUnder(ctx, path);
  // An entry just added is empty, and is opened so its fields are there to
  // fill in; one that holds something starts closed behind its summary.
  const [opened, setOpened] = useState(!!props.onRemove && isMap(value) && Object.keys(value).length === 0);
  return (
    <details
      className={`sf-group${isSet(value) ? " sf-set" : ""}`}
      open={forced || opened}
      onToggle={(e) => setOpened((e.currentTarget as HTMLDetailsElement).open)}
      data-setting={path}
    >
      <summary>
        <span className="sf-label">{c.label}</span>
        {c.head}
        <span className="sf-count">{count}</span>
        {errorsUnder(ctx, path) && <span className="sf-flag">needs attention</span>}
      </summary>
      {props.onRemove && (
        <button type="button" className="sf-mini" onClick={props.onRemove} aria-label={`Remove ${c.label}`}>
          Remove
        </button>
      )}
      {c.notes}
      {errorsAt(ctx, path).map((e) => (
        <p key={e} className="sf-error" role="alert">{e}</p>
      ))}
      {body}
    </details>
  );
}

/** An entry's contents on one line, for its closed heading. */
function preview(obj: Record<string, unknown>): string {
  const text = Object.entries(obj)
    .map(([k, v]) => `${k}: ${isMap(v) || Array.isArray(v) ? JSON.stringify(v) : String(v)}`)
    .join(", ");
  return !text ? "empty" : text.length > 70 ? text.slice(0, 69) + "…" : text;
}

function ObjectBody({ schema, value, onChange, path, helpPath, ctx, keepEmpty }: FieldProps) {
  const obj = isMap(value) ? value : {};
  const required = (deref(schema, ctx.root).node.required as string[] | undefined) ?? [];
  const props = propsOf(schema, helpPath, ctx.root);
  const set = (key: string, v: unknown) => {
    const next = { ...obj };
    if (v === undefined) delete next[key];
    else next[key] = v;
    onChange(Object.keys(next).length || keepEmpty ? next : undefined);
  };
  const known = new Set(props.map((p) => p.key));
  const extra = Object.keys(obj).filter((k) => !known.has(k));
  return (
    <div className="sf-body">
      {props.map((p) => (
        <Field
          key={p.key}
          schema={p.schema}
          value={obj[p.key]}
          onChange={(v) => set(p.key, v)}
          path={join(path, p.key)}
          helpPath={p.helpPath}
          ctx={ctx}
          keepEmpty={required.includes(p.key)}
        />
      ))}
      {extra.length > 0 && !ctx.filter && (
        <p className="sf-help">
          Also in the file here, and kept as it is: {extra.map((k) => <code key={k}>{k} </code>)}
        </p>
      )}
    </div>
  );
}

/** Named entries: net classes by name, placement hints by part. */
function MapBody({ schema, value, onChange, path, helpPath, ctx, keepEmpty }: FieldProps) {
  const obj = isMap(value) ? value : {};
  const node = deref(schema, ctx.root).node;
  const item = node.additionalProperties as Schema;
  const required = (node.required as string[] | undefined) ?? [];
  const [name, setName] = useState("");
  const emit = (next: Record<string, unknown>) =>
    onChange(Object.keys(next).length || keepEmpty ? next : undefined);
  const base = baseOf(schema, helpPath, ctx.root);
  return (
    <div className="sf-body">
      {Object.keys(obj).map((key) => (
        <Field
          key={key}
          schema={item}
          value={obj[key]}
          // An entry emptied of its value is still an entry until removed.
          onChange={(v) => emit({ ...obj, [key]: v === undefined ? seed(item, ctx.root) : v })}
          path={join(path, key)}
          helpPath={`${base}.*`}
          ctx={ctx}
          title={key}
          keepEmpty
          onRemove={
            required.includes(key)
              ? undefined
              : () => {
                  const next = { ...obj };
                  delete next[key];
                  emit(next);
                }
          }
        />
      ))}
      {!ctx.filter && (
        <div className="sf-add">
          <input
            type="text"
            aria-label={`New entry name for ${path}`}
            placeholder="name"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <button
            type="button"
            disabled={!name.trim() || name.trim() in obj}
            onClick={() => {
              emit({ ...obj, [name.trim()]: seed(item, ctx.root) });
              setName("");
            }}
          >
            Add
          </button>
        </div>
      )}
    </div>
  );
}

/** A starting value for a new entry: enough for the control to appear. */
function seed(schema: Schema, root: Schema): unknown {
  const kind = kindOf(schema, root);
  const node = deref(schema, root).node;
  if (kind === "object" || kind === "map") return {};
  if (kind === "array" || kind === "multi" || kind === "points") return [];
  if (kind === "pair") return [0, 0];
  if (kind === "number") return (node.minimum as number | undefined) ?? 0;
  if (kind === "boolean") return true;
  if (kind === "enum") return (node.enum as unknown[])[0];
  if (kind === "variant") {
    const first = variantOptions(schema, root)[0];
    return first.fixed ? first.value : seed(first.schema as Schema, root);
  }
  return "";
}

function ArrayBody({ schema, value, onChange, path, helpPath, ctx }: FieldProps) {
  const item = (deref(schema, ctx.root).node.items as Schema | undefined) ?? {};
  const list = Array.isArray(value) ? value : null;
  const move = (i: number, by: number) => {
    const next = [...(list ?? [])];
    const [taken] = next.splice(i, 1);
    next.splice(i + by, 0, taken);
    onChange(next);
  };
  return (
    <div className="sf-body">
      {(list ?? []).map((entry, i) => (
        <div className="sf-entry" key={i}>
          <Field
            schema={item}
            value={entry}
            onChange={(v) => {
              const next = [...(list ?? [])];
              next[i] = v === undefined ? seed(item, ctx.root) : v;
              onChange(next);
            }}
            path={join(path, i)}
            helpPath={`${baseOf(schema, helpPath, ctx.root)}[]`}
            ctx={ctx}
            title={`Entry ${i + 1}`}
            keepEmpty
            onRemove={() => onChange((list ?? []).filter((_, j) => j !== i))}
          />
          {!ctx.filter && (list ?? []).length > 1 && (
            <span className="sf-order">
              <button type="button" className="sf-mini" disabled={i === 0} onClick={() => move(i, -1)}
                aria-label={`Move entry ${i + 1} of ${path} up`}>Up</button>
              <button type="button" className="sf-mini" disabled={i === (list ?? []).length - 1} onClick={() => move(i, 1)}
                aria-label={`Move entry ${i + 1} of ${path} down`}>Down</button>
            </span>
          )}
        </div>
      ))}
      {!ctx.filter && (
        <div className="sf-add">
          <button type="button" onClick={() => onChange([...(list ?? []), seed(item, ctx.root)])}>
            Add entry
          </button>
          {list !== null && list.length === 0 && (
            <span className="sf-help">An empty list, written as such.</span>
          )}
          {list !== null && (
            <button type="button" className="sf-mini" onClick={() => onChange(undefined)}
              aria-label={`Unset ${path}`}>
              Not set
            </button>
          )}
          {list === null && (
            <button type="button" className="sf-mini" onClick={() => onChange([])}
              aria-label={`Set ${path} to an empty list`}>
              Empty list
            </button>
          )}
        </div>
      )}
    </div>
  );
}

type VariantOption = { label: string; fixed: boolean; value?: unknown; schema?: Schema };

/** The ways a oneOf setting can be written: each fixed word, and each form. */
function variantOptions(schema: Schema, root: Schema): VariantOption[] {
  const out: VariantOption[] = [];
  for (const branch of (deref(schema, root).node.oneOf as Schema[] | undefined) ?? []) {
    const b = deref(branch, root).node;
    if ("const" in b) out.push({ label: word(b.const), fixed: true, value: b.const });
    else if (Array.isArray(b.enum)) for (const v of b.enum) out.push({ label: word(v), fixed: true, value: v });
    else {
      const kind = kindOf(branch, root);
      out.push({
        label: kind === "number" ? "a number" : kind === "array" ? "a list" : kind === "object" ? "in detail" : kind,
        fixed: false,
        schema: branch,
      });
    }
  }
  return out;
}

const word = (v: unknown) => (v === true ? "yes" : v === false ? "no" : String(v));

function fits(v: unknown, schema: Schema, root: Schema): boolean {
  const kind = kindOf(schema, root);
  if (kind === "number") return typeof v === "number";
  if (kind === "array" || kind === "points" || kind === "multi" || kind === "pair") return Array.isArray(v);
  if (kind === "object" || kind === "map") return isMap(v);
  if (kind === "string") return typeof v === "string";
  return false;
}

function VariantBody({ schema, value, onChange, path, helpPath, ctx }: FieldProps) {
  const options = variantOptions(schema, ctx.root);
  const at = options.findIndex((o) => (o.fixed ? o.value === value : fits(value, o.schema as Schema, ctx.root)));
  const chosen = at >= 0 ? options[at] : null;
  return (
    <div className="sf-body">
      <select
        aria-label={path}
        value={at >= 0 ? String(at) : ""}
        onChange={(e) => {
          if (e.target.value === "") return onChange(undefined);
          const o = options[Number(e.target.value)];
          onChange(o.fixed ? o.value : seed(o.schema as Schema, ctx.root));
        }}
      >
        <option value="">{ctx.help[helpPath]?.default ? `Not set (${ctx.help[helpPath].default})` : "Not set"}</option>
        {options.map((o, i) => (
          <option key={i} value={i}>{o.label}</option>
        ))}
      </select>
      {chosen && !chosen.fixed && (
        <VariantForm schema={chosen.schema as Schema} value={value} onChange={onChange}
          path={path} helpPath={baseOf(schema, helpPath, ctx.root)} ctx={ctx} />
      )}
    </div>
  );
}

/** The chosen form of a oneOf, without a second heading for the same setting. */
function VariantForm(props: FieldProps) {
  const kind = kindOf(props.schema, props.ctx.root);
  const keep = { ...props, keepEmpty: true };
  if (kind === "object") return <ObjectBody {...keep} />;
  if (kind === "array") return <ArrayBody {...keep} />;
  if (kind === "map") return <MapBody {...keep} />;
  if (kind === "number") {
    return <NumberControl {...props} onChange={(v) => props.onChange(v === undefined ? seed(props.schema, props.ctx.root) : v)} />;
  }
  return <JsonControl {...props} />;
}

export function SettingsForm({
  schema,
  help,
  value,
  onChange,
  errors,
}: {
  schema: Schema;
  help: Record<string, SettingHelp>;
  value: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
  errors: string[];
}) {
  const [filter, setFilter] = useState("");
  const ctx: Ctx = useMemo(
    () => ({ root: schema, help, errors, filter: filter.trim().toLowerCase() }),
    [schema, help, errors, filter],
  );
  const props = propsOf(schema, "", schema);
  const shown = props.filter((p) => shows(p.schema, p.helpPath, ctx));
  const known = new Set(props.map((p) => p.key));
  const extra = Object.keys(value).filter((k) => !known.has(k));
  const required = (schema.required as string[] | undefined) ?? [];
  if (!props.length) {
    return <p className="muted small">The settings schema did not load, so there is nothing to build the form from.</p>;
  }
  return (
    <div className="settings-form">
      <p className="muted small">
        Every setting <code>project.yaml</code> can hold. A setting left empty is not written, and
        the pipeline uses its default. The grey name beside each is the key as it appears in the file.
      </p>
      <input
        type="search"
        className="sf-search"
        aria-label="Find a setting"
        placeholder="Find a setting: via, clearance, retry, test point…"
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
      />
      {shown.map((p) => (
        <Field
          key={p.key}
          schema={p.schema}
          value={value[p.key]}
          onChange={(v) => {
            const next = { ...value };
            if (v === undefined) delete next[p.key];
            else next[p.key] = v;
            onChange(next);
          }}
          path={p.key}
          helpPath={p.helpPath}
          ctx={ctx}
          keepEmpty={required.includes(p.key)}
        />
      ))}
      {ctx.filter && shown.length === 0 && <p className="muted small">No setting matches “{filter}”.</p>}
      {extra.length > 0 && !ctx.filter && (
        <p className="muted small">
          Also in the file, outside the schema, and kept as they are:{" "}
          {extra.map((k) => <code key={k}>{k} </code>)}
        </p>
      )}
    </div>
  );
}
