// datagate's access rules in JavaScript, for the web demo and the demo agent worker.
// Mirrors datagate/gate.py and datagate/query.py; tests/test_js_parity.py keeps them in step.
// `demo` is the object in docs/demo-data.json (built by scripts/build_site_data.py).

const OPS = new Set(["=", "!=", ">", ">=", "<", "<="]);
const FUNCS = ["count", "sum", "avg", "min", "max"];
const NUMERIC = new Set(["float", "int", "integer", "double", "number", "decimal"]);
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

export class Gate {
  constructor(demo, apiKey) {
    this.demo = demo;
    this.client = demo.clients[apiKey] || null;
    if (!this.client) throw new NotFound("DATAGATE_API_KEY does not match any client in the catalog.");
  }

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
    return {
      name: dataset, description: ds.description, freshness: ds.freshness, row_count: ds.rows.length,
      columns: allowed.map(c => ({ name: c, type: ds.columns[c][0], description: ds.columns[c][1] })),
      sample_rows: ds.rows.slice(0, n).map(r => Object.fromEntries(allowed.map(c => [c, round4(r[c])]))),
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
    const col = name => {
      if (typeof name !== "string" || !allowed.includes(name)) {
        throw new QueryError(`Unknown column '${name}'. Call describe_dataset to see the columns you can use.`);
      }
      return name;
    };
    const value = (v, c) => {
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
    };

    const select = spec.select || [], where = spec.where || [], groupBy = spec.group_by || [];
    const aggregate = spec.aggregate || [], orderBy = spec.order_by;
    for (const [name, v] of [["select", select], ["where", where], ["group_by", groupBy], ["aggregate", aggregate]]) {
      if (!Array.isArray(v)) throw new QueryError(`'${name}' must be a list.`);
    }
    let limit = spec.limit === undefined || spec.limit === null ? DEFAULT_LIMIT : Number(spec.limit);
    if (!Number.isFinite(limit)) throw new QueryError("'limit' must be a whole number.");
    limit = Math.max(1, Math.min(Math.trunc(limit), MAX_LIMIT));

    const filters = where.map(f => {
      if (!f || typeof f !== "object") throw new QueryError('Each filter must be an object like {"column": "pond_id", "op": "=", "value": "P1"}.');
      const c = col(f.column), op = f.op === undefined ? "=" : f.op;
      if (!OPS.has(op)) throw new QueryError(`Unknown operator '${op}'. Use one of: ${[...OPS].join(", ")}.`);
      return [c, op, value(f.value, c)];
    });
    let rows = ds.rows.filter(r => filters.every(([c, op, x]) => matches(r[c], op, x)));

    let outCols;
    if (groupBy.length || aggregate.length) {
      if (select.length) throw new QueryError("Use 'group_by' and 'aggregate' instead of 'select' when summarizing.");
      const groups = groupBy.map(col);
      const aggs = aggregate.map(a => {
        if (!a || typeof a !== "object") throw new QueryError('Each aggregate must be an object like {"fn": "avg", "column": "ph"}.');
        const fn = String(a.fn || "").toLowerCase();
        if (!FUNCS.includes(fn)) throw new QueryError(`Unknown aggregate '${a.fn}'. Use one of: ${FUNCS.join(", ")}.`);
        if (fn === "count" && [undefined, null, "", "*"].includes(a.column)) return { fn, column: null, name: "count" };
        const c = col(a.column);
        return { fn, column: c, name: `${fn}_${c}` };
      });
      const buckets = new Map();
      for (const r of rows) {
        const key = JSON.stringify(groups.map(g => r[g] ?? null));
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
        groups.forEach((g, i) => { out[g] = JSON.parse(key)[i]; });
        for (const a of aggs) {
          if (!a.column) { out[a.name] = members.length; continue; }
          const vals = members.map(m => m[a.column]).filter(v => v !== null && v !== undefined);
          if (a.fn === "count") out[a.name] = vals.length;
          else if (!vals.length) out[a.name] = null;
          else if (a.fn === "sum") out[a.name] = vals.reduce((s, v) => s + v, 0);
          else if (a.fn === "avg") out[a.name] = vals.reduce((s, v) => s + v, 0) / vals.length;
          else out[a.name] = vals.reduce((m, v) => (cmp(v, m) * (a.fn === "min" ? -1 : 1) > 0 ? v : m));
        }
        return out;
      });
      outCols = [...groups, ...aggs.map(a => a.name)];
    } else {
      outCols = select.length ? select.map(col) : [...allowed];
      rows = rows.map(r => Object.fromEntries(outCols.map(c => [c, r[c] ?? null])));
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
  { name: "get_data_quality", description: "How far to trust a dataset: when it was last validated, which checks passed, and how many rows were held back and why. Call before relying on a dataset.",
    parameters: { type: "object", properties: { dataset: { type: "string" } }, required: ["dataset"] } },
  { name: "query", description: "Read-only question over one dataset, without SQL. Only your granted columns are usable. Filters all must match. Aggregate results are named like min_do_mg_l or count.",
    parameters: { type: "object", properties: {
      dataset: { type: "string" },
      select: { type: "array", items: { type: "string" }, description: "columns to return (omit for all; not with group_by/aggregate)" },
      where: { type: "array", items: { type: "object", properties: {
        column: { type: "string" }, op: { type: "string", enum: ["=", "!=", ">", ">=", "<", "<="] },
        value: { type: "string", description: "compared value; numbers may be written as text" } },
        required: ["column", "op", "value"] } },
      group_by: { type: "array", items: { type: "string" } },
      aggregate: { type: "array", items: { type: "object", properties: {
        fn: { type: "string", enum: FUNCS }, column: { type: "string", description: "omit for count of rows" } },
        required: ["fn"] } },
      order_by: { type: "object", properties: { column: { type: "string" }, desc: { type: "boolean" } }, required: ["column"] },
      limit: { type: "integer", description: "1-100, default 50" } },
      required: ["dataset"] } },
];
