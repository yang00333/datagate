// datagate's access rules in JavaScript, for the web demo and the demo agent worker.
// Mirrors datagate/gate.py and datagate/query.py; tests/test_js_parity.py keeps them in step.
// `demo` is the object in docs/demo-data.json (built by scripts/build_site_data.py).

const OPS = new Set(["=", "!=", ">", ">=", "<", "<="]);
const FUNCS = ["count", "sum", "avg", "min", "max"];
const NUMERIC = new Set(["float", "int", "integer", "double", "number", "decimal"]);
const TIME_TYPES = new Set(["timestamp", "datetime", "date"]);
const TEXT_TYPES = new Set(["text", "string", "varchar"]);
const BUCKETS = ["hour", "day", "week", "month", "year"];
const FILTER_OPS = [...OPS, "in", "not_in", "between", "contains", "is_null"];
const HAVING_OPS = [...OPS, "between"];
const MAX_LIST = 100;

// Time bucket from an ISO timestamp/date text, matching bucket_sql in datagate/query.py.
function bucketOf(v, bucket) {
  if (v === null || v === undefined) return null;
  const s = String(v);
  if (bucket === "hour") return s.slice(0, 13).replace("T", " ") + ":00";
  if (bucket === "day") return s.slice(0, 10);
  if (bucket === "month") return s.slice(0, 7);
  if (bucket === "year") return s.slice(0, 4);
  const d = new Date(s.slice(0, 10) + "T00:00:00Z");
  if (Number.isNaN(d.getTime())) return null;
  d.setUTCDate(d.getUTCDate() - ((d.getUTCDay() + 6) % 7));   // back to Monday
  return d.toISOString().slice(0, 10);
}

// One filter condition -> predicate on a value, matching _filter_sql in datagate/query.py.
function filterTest(colName, ds, op, value, ops) {
  if (!ops.includes(op)) throw new QueryError(`Unknown operator '${op}'. Use one of: ${ops.join(", ")}.`);
  if (OPS.has(op)) { const x = castValue(value, colName, ds); return v => matches(v, op, x); }
  if (op === "is_null") {
    if (value === "true" || value === "false") value = value === "true";
    if (typeof value !== "boolean") throw new QueryError("'is_null' needs value true or false.");
    return v => (v === null || v === undefined) === value;
  }
  if (op === "contains") {
    const type = ds.columns[colName][0];
    if (!TEXT_TYPES.has(type.toLowerCase())) throw new QueryError(`'contains' works on text columns; '${colName}' is ${type}.`);
    if (typeof value !== "string" || !value) throw new QueryError("'contains' needs a non-empty text value.");
    const x = value.toLowerCase();
    return v => v !== null && v !== undefined && String(v).toLowerCase().includes(x);
  }
  if (!Array.isArray(value) || !value.length || value.length > MAX_LIST || value.some(v => v === null || v === undefined)) {
    throw new QueryError(`'${op}' needs a list of 1 to ${MAX_LIST} values, without nulls.`);
  }
  if (op === "between") {
    if (value.length !== 2) throw new QueryError("'between' needs a list of two values: [low, high].");
    const [lo, hi] = value.map(v => castValue(v, colName, ds));
    return v => v !== null && v !== undefined && cmp(v, lo) >= 0 && cmp(v, hi) <= 0;
  }
  const xs = value.map(v => castValue(v, colName, ds));
  const hit = v => xs.some(x => cmp(v, x) === 0);
  return op === "in" ? (v => v !== null && v !== undefined && hit(v)) : (v => v !== null && v !== undefined && !hit(v));
}
export const DEFAULT_LIMIT = 50;
export const MAX_LIMIT = 100;
export const MAX_SAMPLE_ROWS = 20;

export class NotFound extends Error {}
export class QueryError extends Error {}

const round4 = v => (typeof v === "number" && !Number.isInteger(v) ? Math.round(v * 1e4) / 1e4 : v);

// SQLite-like ordering: NULL first, numbers before text.
function cmp(a, b) {
  if (a === b) return 0;
  if (a === null || a === undefined) return -1;
  if (b === null || b === undefined) return 1;
  const ta = typeof a === "number", tb = typeof b === "number";
  if (ta !== tb) return ta ? -1 : 1;
  return a < b ? -1 : 1;
}

function matches(v, op, x) {
  if (v === null || v === undefined || x === null || x === undefined) return false;
  const c = cmp(v, x);
  return { "=": c === 0, "!=": c !== 0, ">": c > 0, ">=": c >= 0, "<": c < 0, "<=": c <= 0 }[op];
}

const show = v => (typeof v === "boolean" ? (v ? "true" : "false") : String(v));

// Cast a filter value the way datagate/query.py does (booleans as text, numbers for numeric columns).
function castValue(v, c, ds) {
  if (typeof v === "boolean") return v ? "true" : "false";
  if (NUMERIC.has(ds.columns[c][0].toLowerCase()) && typeof v === "string") {
    const n = Number(v);
    if (v.trim() === "" || Number.isNaN(n)) throw new QueryError(`Column '${c}' is numeric; '${v}' is not a number.`);
    return n;
  }
  if (v !== null && v !== undefined && !["string", "number"].includes(typeof v)) {
    throw new QueryError(`Filter value for '${c}' must be a string, number or boolean.`);
  }
  return v;
}

export class Gate {
  constructor(demo, apiKey) {
    this.demo = demo;
    this.client = demo.clients[apiKey] || null;
    if (!this.client) throw new NotFound("DATAGATE_API_KEY does not match any client in the catalog.");
    this.links = demo.links || [];
    this.metrics = demo.metrics || {};
    this.index = new Map();   // "dataset.column" -> Map(key -> rows), for following links
  }

  // ---------- ontology helpers (mirror datagate/catalog.py) ----------

  rules(dataset) { return (this.client.rows || {})[dataset] || []; }

  linkFrom(dataset, name) { return this.links.find(l => l.source === dataset && l.name === name); }

  visibleLinks(dataset) {
    const g = this.client.grants;
    return this.links.filter(l => l.source === dataset && g[l.source] && g[l.target]
      && g[l.source].includes(l.source_column) && g[l.target].includes(l.target_column));
  }

  visibleMetrics(dataset) {
    const allowed = this.client.grants[dataset];
    if (!allowed) return [];
    return Object.entries(this.metrics).filter(([, m]) => m.dataset === dataset
      && (m.column === null || allowed.includes(m.column)) && m.where.every(f => allowed.includes(f.column)))
      .map(([name, m]) => ({ name, ...m }));
  }

  lookup(dataset, column, key) {
    const id = `${dataset}.${column}`;
    if (!this.index.has(id)) {
      const m = new Map();
      for (const r of this.demo.datasets[dataset].rows) {
        const k = JSON.stringify(r[column] ?? null);
        if (!m.has(k)) m.set(k, []);
        m.get(k).push(r);
      }
      this.index.set(id, m);
    }
    if (key === null || key === undefined) return [];
    return this.index.get(id).get(JSON.stringify(key)) || [];
  }

  // Does one row rule hold for a row? A rule `via` links holds if some linked row satisfies the rest (SQL IN).
  ruleHolds(dataset, row, rule) {
    const ds = this.demo.datasets[dataset];
    if (!rule.via.length) return matches(row[rule.column], rule.op, castValue(rule.value, rule.column, ds));
    const link = this.linkFrom(dataset, rule.via[0]);
    const rest = { ...rule, via: rule.via.slice(1) };
    return this.lookup(link.target, link.target_column, row[link.source_column]).some(r => this.ruleHolds(link.target, r, rest));
  }

  visibleRow(dataset, row) { return this.rules(dataset).every(rule => this.ruleHolds(dataset, row, rule)); }

  visibleRows(dataset) { return this.demo.datasets[dataset].rows.filter(r => this.visibleRow(dataset, r)); }

  rowAccess(dataset) { return this.rules(dataset).length ? "only the rows you are entitled to" : "all rows"; }

  allowed(dataset) {
    if (!(dataset in this.client.grants) || !(dataset in this.demo.datasets)) {
      throw new NotFound(`No dataset named '${dataset}' is available to you.`);
    }
    return this.client.grants[dataset];
  }

  listDatasets() {
    return Object.keys(this.client.grants).map(name => {
      const ds = this.demo.datasets[name];
      return { name, description: ds.description, freshness: ds.freshness, has_quality_report: !!ds.quality };
    });
  }

  describeDataset(dataset, sampleRows = 5) {
    const allowed = this.allowed(dataset);
    const ds = this.demo.datasets[dataset];
    const n = Math.max(0, Math.min(parseInt(sampleRows, 10) || 0, MAX_SAMPLE_ROWS));
    const rows = this.visibleRows(dataset);
    const out = {
      name: dataset, description: ds.description, freshness: ds.freshness, row_count: rows.length,
      columns: allowed.map(c => ({ name: c, type: ds.columns[c][0], description: ds.columns[c][1] })),
      sample_rows: rows.slice(0, n).map(r => Object.fromEntries(allowed.map(c => [c, round4(r[c] ?? null)]))),
    };
    if (ds.object) out.object = ds.object;
    const links = this.visibleLinks(dataset);
    if (links.length) out.links = links.map(l => ({ name: l.name, to: l.target, description: l.description, use_as: `${l.name}.<column>` }));
    const metrics = this.visibleMetrics(dataset);
    if (metrics.length) out.metrics = metrics.map(m => ({ name: m.name, description: m.description }));
    if (this.rules(dataset).length) out.row_access = this.rowAccess(dataset);
    return out;
  }

  describeOntology() {
    const names = Object.keys(this.client.grants);
    const obj = n => this.demo.datasets[n].object || n;
    return {
      objects: names.map(n => ({ object: obj(n), dataset: n, description: this.demo.datasets[n].description, row_access: this.rowAccess(n) })),
      links: names.flatMap(n => this.visibleLinks(n).map(l => ({
        name: l.name, from: l.source, to: l.target, from_object: obj(l.source), to_object: obj(l.target),
        joins_on: `${l.source}.${l.source_column} = ${l.target}.${l.target_column}`, description: l.description }))),
      metrics: names.flatMap(n => this.visibleMetrics(n).map(m => ({ name: m.name, dataset: m.dataset, description: m.description, definition: m.definition }))),
      how_to_use: "In query, read a linked object's column as <link>.<column> (for example pond.species; links chain, like pond.farm.region). "
        + 'Use a metric with aggregate: [{"metric": "<name>"}]. Results only cover rows you are entitled to; say so when you report totals.',
    };
  }

  getDataQuality(dataset) {
    this.allowed(dataset);
    const q = this.demo.datasets[dataset].quality;
    return q || { name: dataset, status: "unknown", note: "No quality report is configured." };
  }

  query(dataset, spec = {}) {
    const allowed = this.allowed(dataset);
    const ds = this.demo.datasets[dataset];
    const unknown = ref => new QueryError(`Unknown column '${ref}'. Call describe_dataset or describe_ontology to see the columns you can use.`);
    // A reference is a column ("feed_kg") or a linked column ("pond.species", "pond.farm.region").
    // Returns {ref, steps (links to follow), column, ds (where the column lives)}.
    const col = ref => {
      if (typeof ref !== "string" || !ref) throw unknown(ref);
      const parts = ref.split("."), column = parts.pop();
      let here = dataset, grants = allowed;
      const steps = [];
      for (const name of parts) {
        const link = this.visibleLinks(here).find(l => l.name === name);
        if (!link) throw unknown(ref);
        steps.push(link);
        here = link.target; grants = this.client.grants[here];
      }
      if (!grants.includes(column)) throw unknown(ref);
      return { ref, steps, column, ds: this.demo.datasets[here] };
    };
    // Read a reference from a base row, following links like a LEFT JOIN (hidden or missing -> null).
    const read = (row, c) => {
      let cur = row;
      for (const link of c.steps) {
        const hit = this.lookup(link.target, link.target_column, cur[link.source_column]).find(r => this.visibleRow(link.target, r));
        if (!hit) return null;
        cur = hit;
      }
      return cur[c.column] ?? null;
    };

    const select = spec.select || [], where = spec.where || [], groupBy = spec.group_by || [];
    const aggregate = spec.aggregate || [], orderBy = spec.order_by, having = spec.having || [];
    for (const [name, v] of [["select", select], ["where", where], ["group_by", groupBy], ["aggregate", aggregate], ["having", having]]) {
      if (!Array.isArray(v)) throw new QueryError(`'${name}' must be a list.`);
    }
    let limit = spec.limit === undefined || spec.limit === null ? DEFAULT_LIMIT : Number(spec.limit);
    if (!Number.isFinite(limit)) throw new QueryError("'limit' must be a whole number.");
    limit = Math.max(1, Math.min(Math.trunc(limit), MAX_LIMIT));

    // Validate in the same order as datagate/query.py so the first error reported is the same.
    if (having.length && !aggregate.length) throw new QueryError("'having' filters on aggregate results; add 'aggregate' too.");
    let outCols, groups = [], aggs = [];
    if (groupBy.length || aggregate.length) {
      if (select.length) throw new QueryError("Use 'group_by' and 'aggregate' instead of 'select' when summarizing.");
      groups = groupBy.map(g => {
        if (typeof g === "string" && g.includes(":")) {          // short form "ts:day"
          const i = g.lastIndexOf(":");
          g = { column: g.slice(0, i), bucket: g.slice(i + 1) };
        }
        if (g && typeof g === "object" && !Array.isArray(g)) {
          const c = col(g.column);
          if (!BUCKETS.includes(g.bucket)) throw new QueryError(`Unknown bucket '${g.bucket}'. Use one of: ${BUCKETS.join(", ")}.`);
          const type = c.ds.columns[c.column][0];
          if (!TIME_TYPES.has(type.toLowerCase())) throw new QueryError(`Time buckets work on date or timestamp columns; '${g.column}' is ${type}.`);
          return { ...c, ref: `${g.column}_${g.bucket}`, bucket: g.bucket };
        }
        return col(g);
      });
      aggs = aggregate.map(a => {
        if (!a || typeof a !== "object") throw new QueryError('Each aggregate must be an object like {"fn": "avg", "column": "ph"} or {"metric": "total_feed_kg"}.');
        if ("metric" in a) {
          const m = typeof a.metric === "string" ? this.visibleMetrics(dataset).find(x => x.name === a.metric) : null;
          if (!m) throw new QueryError(`Unknown metric '${a.metric}'. Call describe_ontology to see the metrics you can use.`);
          const conds = m.where.map(f => [f.column, f.op, castValue(f.value, f.column, ds)]);
          return { fn: m.fn, column: m.column ? col(m.column) : null, name: m.name,
                   keep: r => conds.every(([c, op, x]) => matches(r[c], op, x)), metric: true };
        }
        const fn = String(a.fn || "").toLowerCase();
        if (!FUNCS.includes(fn)) throw new QueryError(`Unknown aggregate '${a.fn}'. Use one of: ${FUNCS.join(", ")}.`);
        if (fn === "count" && [undefined, null, "", "*"].includes(a.column)) return { fn, column: null, name: "count" };
        const c = col(a.column);
        return { fn, column: c, name: `${fn}_${c.ref}` };
      });
    } else {
      groups = (select.length ? select : allowed).map(col);
    }
    const filters = where.map(f => {
      if (!f || typeof f !== "object") throw new QueryError('Each filter must be an object like {"column": "pond_id", "op": "=", "value": "P1"}.');
      const c = col(f.column);
      return [c, filterTest(c.column, c.ds, f.op === undefined ? "=" : f.op, "values" in f ? f.values : f.value, FILTER_OPS)];
    });
    const aggNames = aggs.map(a => a.name);
    const havings = having.map(h => {
      if (!h || typeof h !== "object" || !aggNames.includes(h.column)) {
        throw new QueryError(`Each 'having' filter needs a column that is an aggregate result: ${aggNames.join(", ") || "none"}.`);
      }
      const op = h.op === undefined ? "=" : h.op;
      if ("values" in h) h = { ...h, value: h.values };
      if (!HAVING_OPS.includes(op)) throw new QueryError(`Unknown operator '${op}'. Use one of: ${HAVING_OPS.join(", ")}.`);
      const vals = op === "between" ? h.value : [h.value];
      if ((op === "between" && (!Array.isArray(h.value) || h.value.length !== 2))
          || vals.some(v => typeof v === "boolean" || !["number", "string"].includes(typeof v))) {
        throw new QueryError("'having' values must be numbers ('between' takes [low, high]).");
      }
      const nums = vals.map(v => (typeof v === "string" && v.trim() === "" ? NaN : Number(v)));
      if (nums.some(Number.isNaN)) throw new QueryError("'having' values must be numbers.");
      const test = op === "between" ? (v => v !== null && v !== undefined && cmp(v, nums[0]) >= 0 && cmp(v, nums[1]) <= 0)
                                    : (v => matches(v, op, nums[0]));
      return [h.column, test];
    });
    let rows = this.visibleRows(dataset).filter(r => filters.every(([c, test]) => test(read(r, c))));

    if (groupBy.length || aggregate.length) {
      const buckets = new Map();
      for (const r of rows) {
        const key = JSON.stringify(groups.map(g => (g.bucket ? bucketOf(read(r, g), g.bucket) : read(r, g))));
        if (!buckets.has(key)) buckets.set(key, []);
        buckets.get(key).push(r);
      }
      if (!groups.length && !buckets.size) buckets.set("[]", []);
      const keys = [...buckets.keys()].sort((a, b) => {
        const ka = JSON.parse(a), kb = JSON.parse(b);
        for (let i = 0; i < ka.length; i++) { const c = cmp(ka[i], kb[i]); if (c) return c; }
        return 0;
      });
      rows = keys.map(key => {
        const members = buckets.get(key), out = {};
        groups.forEach((g, i) => { out[g.ref] = JSON.parse(key)[i]; });
        for (const a of aggs) {
          const kept = a.keep ? members.filter(a.keep) : members;
          if (!a.column) { out[a.name] = kept.length; continue; }
          const vals = kept.map(m => read(m, a.column)).filter(v => v !== null && v !== undefined);
          if (a.fn === "count") out[a.name] = vals.length;
          else if (!vals.length) out[a.name] = null;
          else if (a.fn === "sum") out[a.name] = vals.reduce((s, v) => s + v, 0);
          else if (a.fn === "avg") out[a.name] = vals.reduce((s, v) => s + v, 0) / vals.length;
          else out[a.name] = vals.reduce((m, v) => (cmp(v, m) * (a.fn === "min" ? -1 : 1) > 0 ? v : m));
        }
        return out;
      }).filter(out => havings.every(([name, test]) => test(out[name])));
      outCols = [...groups.map(g => g.ref), ...aggNames];
    } else {
      outCols = groups.map(c => c.ref);
      rows = rows.map(r => Object.fromEntries(groups.map(c => [c.ref, read(r, c)])));
    }

    if (orderBy) {
      if (typeof orderBy !== "object" || !outCols.includes(orderBy.column)) {
        throw new QueryError(`'order_by.column' must be one of the returned columns: ${outCols.join(", ")}.`);
      }
      const dir = orderBy.desc ? -1 : 1;
      rows = rows.map((r, i) => [r, i]).sort(([a, i], [b, j]) => dir * cmp(a[orderBy.column], b[orderBy.column]) || i - j).map(([r]) => r);
    }
    const truncated = rows.length > limit;
    rows = rows.slice(0, limit).map(r => Object.fromEntries(Object.entries(r).map(([k, v]) => [k, round4(v)])));
    return { dataset, rows, row_count: rows.length, truncated };
  }

  // Run a tool by name. Returns {result} or {error}; errors are safe to show to the agent.
  call(tool, args = {}) {
    try {
      if (tool === "list_datasets") return { result: this.listDatasets() };
      if (tool === "describe_dataset") return { result: this.describeDataset(args.dataset, args.sample_rows ?? 5) };
      if (tool === "describe_ontology") return { result: this.describeOntology() };
      if (tool === "get_data_quality") return { result: this.getDataQuality(args.dataset) };
      if (tool === "query") {
        const { dataset, ...spec } = args;
        return { result: this.query(dataset, spec) };
      }
      return { error: `Unknown tool '${tool}'.` };
    } catch (e) {
      if (e instanceof NotFound || e instanceof QueryError) return { error: e.message };
      throw e;
    }
  }
}

// Tool definitions in JSON Schema, shared by the agent worker.
export const TOOLS = [
  { name: "list_datasets", description: "List the datasets you can access, with a short description and update frequency.",
    parameters: { type: "object", properties: {} } },
  { name: "describe_dataset", description: "Show a dataset's columns (name, type, meaning), row count, and a few sample rows.",
    parameters: { type: "object", properties: {
      dataset: { type: "string", description: "dataset name from list_datasets" },
      sample_rows: { type: "integer", description: "how many example rows to include (0-20)" } },
      required: ["dataset"] } },
  { name: "describe_ontology", description: "The business objects you can see (Pond, Product, ...), the links between them, and the shared metric definitions. In query, read a linked object's column as <link>.<column>, e.g. pond.species. Prefer a defined metric over computing your own.",
    parameters: { type: "object", properties: {} } },
  { name: "get_data_quality", description: "How far to trust a dataset: when it was last validated, which checks passed, and how many rows were held back and why. Call before relying on a dataset.",
    parameters: { type: "object", properties: { dataset: { type: "string" } }, required: ["dataset"] } },
  { name: "query", description: "Read-only question over one dataset, without SQL. Only your granted columns and rows are usable. Columns of linked objects are written <link>.<column> (see describe_ontology). Filters all must match. Aggregate results are named like min_do_mg_l or count; a metric's result is named after the metric.",
    parameters: { type: "object", properties: {
      dataset: { type: "string" },
      select: { type: "array", items: { type: "string" }, description: "columns to return (omit for all; not with group_by/aggregate)" },
      where: { type: "array", items: { type: "object", properties: {
        column: { type: "string" }, op: { type: "string", enum: FILTER_OPS },
        value: { type: "string", description: "compared value; numbers may be written as text. contains: text to find (text columns). is_null: \"true\" or \"false\"" },
        values: { type: "array", items: { type: "string" }, description: "for in / not_in (up to 100 values) and between ([low, high]), instead of value" } },
        required: ["column", "op"] } },
      group_by: { type: "array", items: { type: "string" }, description: "columns to group by; group a date or timestamp by time with column:bucket, e.g. ts:day (bucket: hour, day, week, month, year)" },
      aggregate: { type: "array", items: { type: "object", properties: {
        fn: { type: "string", enum: FUNCS }, column: { type: "string", description: "omit for count of rows" },
        metric: { type: "string", description: "name of a metric from describe_ontology, instead of fn/column" } } } },
      having: { type: "array", description: "filters on aggregate results, e.g. [{\"column\": \"count\", \"op\": \">\", \"value\": 3}]",
        items: { type: "object", properties: { column: { type: "string", description: "an aggregate result name" },
          op: { type: "string", enum: HAVING_OPS }, value: { type: "number" },
          values: { type: "array", items: { type: "number" }, description: "for between: [low, high]" } }, required: ["column", "op"] } },
      order_by: { type: "object", properties: { column: { type: "string" }, desc: { type: "boolean" } }, required: ["column"] },
      limit: { type: "integer", description: "1-100, default 50" } },
      required: ["dataset"] } },
];
