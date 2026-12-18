import * as duckdb from "@duckdb/duckdb-wasm";
import ehWasm from "@duckdb/duckdb-wasm/dist/duckdb-eh.wasm?url";
import ehWorker from "@duckdb/duckdb-wasm/dist/duckdb-browser-eh.worker.js?url";
import mvpWasm from "@duckdb/duckdb-wasm/dist/duckdb-mvp.wasm?url";
import mvpWorker from "@duckdb/duckdb-wasm/dist/duckdb-browser-mvp.worker.js?url";

export interface PublishedManifest {
  published_at_utc: string;
  latest_ipca_month: string | null;
  live_nowcast_month: string | null;
  as_of_date: string | null;
  total_size_mb: number;
  files: Array<{
    filename: string;
    row_count: number;
    size_bytes: number;
    sha256: string;
  }>;
}

export interface AgentTraceStep {
  step_order: number;
  agent_id: string;
  agent_label: string;
  status: "completed" | "revised" | "fallback";
  summary: string;
  tools_used: string[];
  highlights: string[];
}

export interface FactCheckAuditEntry {
  extracted_value: number;
  matched_metric_key: string | null;
  reference_value: number | null;
  abs_diff: number | null;
  status: "verified" | "allowed_constant" | "unmatched";
}

export interface BulletinItem {
  bulletin_id: string;
  ref_month: string;
  target_nowcast_month: string;
  as_of_date: string;
  region_code: string;
  audience_layer: "citizen" | "technical";
  title: string;
  summary_md: string;
  cited_metrics: Record<string, number>;
  fact_check_passed: boolean;
  revision_count: number;
  used_fallback: boolean;
  writer_mode: string;
  created_at_utc: string;
  agent_trace?: AgentTraceStep[];
  fact_check_audit?: FactCheckAuditEntry[];
}

export interface RegionRow {
  region_code: string;
  region_name: string;
  region_level: string;
  ibge_area_type: string;
  uf_code: string;
  is_headline_brazil: boolean;
}

const PARQUET_TABLES = [
  "dim_region",
  "dim_regional_stratum_weights",
  "fact_ipca_groups",
  "mart_shock_decomposition",
  "mart_diffusion_index",
  "mart_income_gap",
  "mart_structural_shocks",
  "mart_nowcast_runs",
  "mart_nowcast_group_forecasts",
  "mart_nowcast_metrics",
  "mart_nowcast_regional",
  "mart_nowcast_regional_metrics",
] as const;

let dbPromise: Promise<{ db: duckdb.AsyncDuckDB; conn: duckdb.AsyncDuckDBConnection }> | null =
  null;

function dataBaseUrl(): string {
  const base = import.meta.env.BASE_URL || "/";
  const normalized = base.endsWith("/") ? base : `${base}/`;
  return `${window.location.origin}${normalized}data`;
}

export async function initDuckDB(): Promise<{
  db: duckdb.AsyncDuckDB;
  conn: duckdb.AsyncDuckDBConnection;
}> {
  if (dbPromise) return dbPromise;

  dbPromise = (async () => {
    const bundle = await duckdb.selectBundle({
      mvp: { mainModule: mvpWasm, mainWorker: mvpWorker },
      eh: { mainModule: ehWasm, mainWorker: ehWorker },
    });
    if (!bundle.mainWorker) {
      throw new Error("DuckDB-WASM worker bundle unavailable in this browser.");
    }

    const worker = new Worker(bundle.mainWorker, { type: "module" });
    const logger = new duckdb.ConsoleLogger(duckdb.LogLevel.WARNING);
    const db = new duckdb.AsyncDuckDB(logger, worker);
    await db.instantiate(bundle.mainModule, bundle.pthreadWorker);

    const conn = await db.connect();
    const baseUrl = dataBaseUrl();

    for (const table of PARQUET_TABLES) {
      const fileUrl = `${baseUrl}/${table}.parquet`;
      const virtualFile = `${table}.parquet`;
      await db.registerFileURL(virtualFile, fileUrl, duckdb.DuckDBDataProtocol.HTTP, false);
      await conn.query(
        `CREATE OR REPLACE VIEW ${table} AS SELECT * FROM read_parquet('${virtualFile}')`
      );
    }

    return { db, conn };
  })();

  return dbPromise;
}

export async function queryRows<T extends object>(
  sql: string,
  params: unknown[] = []
): Promise<T[]> {
  const { conn } = await initDuckDB();
  let table;
  if (params.length > 0) {
    const stmt = await conn.prepare(sql);
    try {
      table = await stmt.query(...params);
    } finally {
      await stmt.close();
    }
  } else {
    table = await conn.query(sql);
  }

  const rawRows = table.toArray() as Array<{ toJSON(): Record<string, unknown> }>;
  return rawRows.map((row) => {
    const obj = row.toJSON();
    const clean: Record<string, unknown> = {};
    for (const [key, val] of Object.entries(obj)) {
      clean[key] = typeof val === "bigint" ? Number(val) : val;
    }
    return clean as T;
  });
}

export async function loadManifest(): Promise<PublishedManifest | null> {
  const res = await fetch(`${dataBaseUrl()}/manifest.json`);
  if (!res.ok) return null;
  return (await res.json()) as PublishedManifest;
}

export async function loadBulletins(): Promise<BulletinItem[]> {
  const res = await fetch(`${dataBaseUrl()}/bulletins.json`);
  if (!res.ok) return [];
  return (await res.json()) as BulletinItem[];
}

export interface ProfilesCatalogPayload {
  methodology_note: string;
  groups: Array<{
    code: string;
    label: string;
    shortLabel: string;
  }>;
  profiles: Array<{
    id: string;
    label: string;
    shortLabel: string;
    tagline: string;
    description: string;
    iconKey: "scale" | "wallet" | "briefcase" | "building" | "users" | "sparkles";
    topCategories: string[];
    weights: Record<string, number> | null;
  }>;
}

export async function loadProfilesCatalog(): Promise<ProfilesCatalogPayload | null> {
  try {
    const res = await fetch(`${dataBaseUrl()}/profiles.json`);
    if (!res.ok) return null;
    return (await res.json()) as ProfilesCatalogPayload;
  } catch {
    return null;
  }
}
