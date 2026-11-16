"""Read-only access to the warehouse snapshot.

The CSVs in data/ are the source of truth. On first use they are loaded into a database file under
.cache/ (rebuilt automatically when the CSVs change), which every query opens read-only.
DuckDB is the engine; if DuckDB is not installed, stdlib SQLite is used instead (different SQL dialect).
"""

from __future__ import annotations

import csv
import hashlib
import os
import sqlite3
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from router.kit.context import DATA_DIR, KIT_ROOT, Trace

CACHE_DIR = KIT_ROOT / ".cache"
DEFAULT_MAX_ROWS = 10_000

SCHEMA: dict[str, list[tuple[str, str]]] = {
    "product_signups": [
        ("signup_id", "VARCHAR"), ("signed_up_at", "TIMESTAMP"), ("email", "VARCHAR"), ("full_name", "VARCHAR"),
        ("org_id", "VARCHAR"),
    ],
    "product_orgs": [
        ("org_id", "VARCHAR"), ("org_name", "VARCHAR"), ("created_at", "TIMESTAMP"), ("verified_domain", "VARCHAR"),
        ("sso_connection", "VARCHAR"), ("api_requests_7d", "INTEGER"),
    ],
    "hubspot_contacts": [
        ("hs_contact_id", "VARCHAR"), ("email", "VARCHAR"), ("hs_company_id", "VARCHAR"),
        ("lifecycle_stage", "VARCHAR"), ("hs_email_optout", "BOOLEAN"), ("hs_email_optout_at", "TIMESTAMP"),
        ("original_source", "VARCHAR"), ("created_at", "TIMESTAMP"),
    ],
    "hubspot_companies": [
        ("hs_company_id", "VARCHAR"), ("name", "VARCHAR"), ("domain", "VARCHAR"),
        ("salesforce_account_id", "VARCHAR"), ("created_at", "TIMESTAMP"),
    ],
    "salesforce_accounts": [
        ("account_id", "VARCHAR"), ("name", "VARCHAR"), ("website", "VARCHAR"), ("type", "VARCHAR"),
        ("owner_id", "VARCHAR"), ("created_date", "DATE"), ("last_modified", "TIMESTAMP"),
    ],
    "salesforce_contacts": [
        ("contact_id", "VARCHAR"), ("account_id", "VARCHAR"), ("email", "VARCHAR"), ("title", "VARCHAR"),
        ("has_opted_out_of_email", "BOOLEAN"), ("opted_out_at", "TIMESTAMP"), ("last_modified", "TIMESTAMP"),
    ],
    "salesforce_users": [
        ("user_id", "VARCHAR"), ("name", "VARCHAR"), ("role", "VARCHAR"), ("territory", "VARCHAR"),
        ("is_active", "BOOLEAN"), ("deactivated_on", "DATE"),
    ],
    "territories": [
        ("territory", "VARCHAR"), ("rule", "VARCHAR"), ("reps", "VARCHAR"),
    ],
    "cargo_enrichment": [
        ("run_id", "VARCHAR"), ("signup_email", "VARCHAR"), ("input_domain", "VARCHAR"), ("status", "VARCHAR"),
        ("matched_domain", "VARCHAR"), ("company_name", "VARCHAR"), ("employee_count", "INTEGER"),
        ("hq_region", "VARCHAR"), ("industry", "VARCHAR"), ("match_confidence", "DOUBLE"), ("source", "VARCHAR"),
        ("source_fetched_at", "TIMESTAMP"), ("enriched_at", "TIMESTAMP"),
    ],
    "fit_scores": [
        ("company_domain", "VARCHAR"), ("fit_score", "INTEGER"), ("tier", "VARCHAR"), ("scored_at", "TIMESTAMP"),
        ("model_version", "VARCHAR"),
    ],
    "suppression_list": [
        ("value", "VARCHAR"), ("kind", "VARCHAR"), ("reason", "VARCHAR"), ("added_at", "DATE"),
    ],
    "campaign_touches": [
        ("email", "VARCHAR"), ("campaign", "VARCHAR"), ("recorded_in", "VARCHAR"), ("touched_at", "TIMESTAMP"),
    ],
}
SCHEMA_VERSION = "1"


class QueryError(Exception):
    pass


class Result(list):
    """Rows as dicts (in column order), plus .columns, .truncated and helpers."""

    def __init__(self, columns: list[str], rows: list[tuple], truncated: bool = False) -> None:
        super().__init__(dict(zip(columns, row)) for row in rows)
        self.columns = columns
        self.truncated = truncated

    def tuples(self) -> list[tuple]:
        return [tuple(row[c] for c in self.columns) for row in self]

    def scalar(self) -> Any:
        return self[0][self.columns[0]] if self else None

    def to_markdown(self, max_rows: int = 50) -> str:
        if not self.columns:
            return "(no columns)"
        lines = ["| " + " | ".join(self.columns) + " |",
                 "|" + "|".join("---" for _ in self.columns) + "|"]
        for row in self[:max_rows]:
            lines.append("| " + " | ".join(_cell(row[c]) for c in self.columns) + " |")
        hidden = len(self) - max_rows
        if hidden > 0:
            lines.append(f"({hidden} more rows not shown)")
        if self.truncated:
            lines.append("(result truncated by the row limit)")
        return "\n".join(lines)


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:,.4g}" if abs(value) < 1000 else f"{value:,.0f}"
    return str(value).replace("|", "\\|")


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (date, datetime)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return str(value)


def requested_engine() -> str:
    engine = os.environ.get("ROUTER_ENGINE", "").lower()
    if engine in ("duckdb", "sqlite"):
        return engine
    try:
        import duckdb  # noqa: F401
        return "duckdb"
    except ImportError:
        return "sqlite"


def _data_fingerprint(engine_tag: str) -> str:
    digest = hashlib.sha256(f"{SCHEMA_VERSION}|{engine_tag}".encode())
    for table in SCHEMA:
        digest.update((DATA_DIR / f"{table}.csv").read_bytes())
    return digest.hexdigest()[:12]


def _build_duckdb(path: Path) -> None:
    import duckdb

    tmp = path.with_suffix(f".tmp{os.getpid()}")
    if tmp.exists():
        tmp.unlink()
    con = duckdb.connect(str(tmp))
    try:
        for table, columns in SCHEMA.items():
            column_sql = ", ".join(f"{name} {kind}" for name, kind in columns)
            con.execute(f"CREATE TABLE {table} ({column_sql})")
            csv_path = str(DATA_DIR / f"{table}.csv").replace("'", "''")
            con.execute(f"COPY {table} FROM '{csv_path}' (HEADER, DELIMITER ',', NULLSTR '')")
    finally:
        con.close()
    os.replace(tmp, path)


def _build_sqlite(path: Path) -> None:
    tmp = path.with_suffix(f".tmp{os.getpid()}")
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(str(tmp))
    try:
        for table, columns in SCHEMA.items():
            sqlite_types = {"INTEGER": "INTEGER", "BOOLEAN": "INTEGER", "DOUBLE": "REAL"}
            column_sql = ", ".join(f"{name} {sqlite_types.get(kind, 'TEXT')}" for name, kind in columns)
            con.execute(f"CREATE TABLE {table} ({column_sql})")
            with (DATA_DIR / f"{table}.csv").open(newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                rows = []
                for record in reader:
                    row = []
                    for name, kind in columns:
                        value = record[name]
                        if value == "":
                            row.append(None)
                        elif kind == "INTEGER":
                            row.append(int(value))
                        elif kind == "DOUBLE":
                            row.append(float(value))
                        elif kind == "BOOLEAN":
                            row.append(1 if value.lower() == "true" else 0)
                        else:
                            row.append(value)
                    rows.append(row)
            placeholders = ", ".join("?" for _ in columns)
            con.executemany(f"INSERT INTO {table} VALUES ({placeholders})", rows)
        con.commit()
    finally:
        con.close()
    os.replace(tmp, path)


def ensure_built(engine: str | None = None) -> Path:
    """Build the warehouse file for this engine if it is missing or the CSVs changed."""
    engine = engine or requested_engine()
    if engine == "duckdb":
        import duckdb
        tag, suffix, build = f"duckdb{duckdb.__version__}", ".duckdb", _build_duckdb
    else:
        tag, suffix, build = f"sqlite{sqlite3.sqlite_version}", ".sqlite", _build_sqlite
    CACHE_DIR.mkdir(exist_ok=True)
    path = CACHE_DIR / f"warehouse-{_data_fingerprint(tag)}{suffix}"
    if not path.exists():
        build(path)
    return path


class Warehouse:
    """Read-only SQL over the warehouse. Every query is recorded in the turn's trace."""

    def __init__(self, trace: Trace | None = None, engine: str | None = None) -> None:
        self.engine = engine or requested_engine()
        self.trace = trace or Trace()
        path = ensure_built(self.engine)
        if self.engine == "duckdb":
            import duckdb
            self.engine_version = duckdb.__version__
            self._con = duckdb.connect(str(path), read_only=True, config={
                "enable_external_access": False,  # SQL cannot read local files such as .env
                "autoload_known_extensions": False, "autoinstall_known_extensions": False})
        else:
            self.engine_version = sqlite3.sqlite_version
            self._con = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
            self._con.execute("PRAGMA query_only = ON")

    def query(self, sql: str, params: list | tuple | dict | None = None,
              max_rows: int = DEFAULT_MAX_ROWS) -> Result:
        started = time.perf_counter()
        entry: dict[str, Any] = {"sql": sql.strip(), "params": _jsonable_params(params)}
        try:
            cursor = self._con.execute(sql, params if params is not None else [])
            columns = [d[0] for d in cursor.description] if cursor.description else []
            rows = cursor.fetchmany(max_rows + 1) if columns else []
            truncated = len(rows) > max_rows
            result = Result(columns, [tuple(r) for r in rows[:max_rows]], truncated)
        except Exception as exc:  # engine-specific error classes
            entry.update(error=f"{type(exc).__name__}: {exc}",
                         ms=round((time.perf_counter() - started) * 1000, 1))
            self.trace.queries.append(entry)
            raise QueryError(f"{self.engine} could not run the query: {exc}") from exc
        entry.update(
            ms=round((time.perf_counter() - started) * 1000, 1), row_count=len(result),
            truncated=truncated, columns=columns,
            preview=[[_jsonable(v) for v in row] for row in result.tuples()[:5]],
        )
        self.trace.queries.append(entry)
        return result

    def tables(self) -> list[str]:
        return list(SCHEMA)

    def columns(self, table: str) -> list[tuple[str, str]]:
        if table not in SCHEMA:
            raise QueryError(f"Unknown table {table!r}. Tables: {', '.join(SCHEMA)}")
        return list(SCHEMA[table])

    def close(self) -> None:
        self._con.close()


def _jsonable_params(params: Any) -> Any:
    if params is None:
        return None
    if isinstance(params, dict):
        return {k: _jsonable(v) for k, v in params.items()}
    return [_jsonable(v) for v in params]
