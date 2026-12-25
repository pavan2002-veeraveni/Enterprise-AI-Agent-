import pathlib
import re
import sqlite3
from typing import Any

DATA_DIR = pathlib.Path(__file__).resolve().parent.parent / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "enterprise.db"

SAFE_TABLES: frozenset[str] = frozenset({"tickets", "documents", "invoices"})
TABLE_COLUMNS: dict[str, frozenset[str]] = {
    "tickets": frozenset({"id", "subject", "status", "tags"}),
    "documents": frozenset({"id", "title", "content"}),
    "invoices": frozenset({"id", "amount_usd", "status"}),
}
MAX_REFUND_USD = 500.0
_PREDICATE_RE = re.compile(r"^\s*([a-z_]+)\s*(=|!=|<|<=|>|>=|like)\s*\?\s*$", re.IGNORECASE)
_TAG_RE = re.compile(r"^[A-Za-z0-9_-]{1,50}$")


def get_connection(db_path: pathlib.Path | None = None) -> sqlite3.Connection:
    target = db_path if db_path is not None else DB_PATH
    conn = sqlite3.connect(str(target), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: pathlib.Path | None = None) -> None:
    target = db_path if db_path is not None else DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = get_connection(target)
    cur = conn.cursor()
    cur.executescript("""
        CREATE TABLE IF NOT EXISTS tickets (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            subject TEXT NOT NULL,
            status TEXT NOT NULL,
            tags TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS invoices (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            amount_usd REAL NOT NULL,
            status TEXT NOT NULL
        );
    """)
    if cur.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0:
        cur.executemany(
            "INSERT INTO tickets (id, tenant_id, subject, status, tags) VALUES (?, ?, ?, ?, ?)",
            [
                ("T-1001", "tenant_a", "VPN login timeout", "open", "network"),
                ("T-1002", "tenant_a", "Invoice #INV-A1 duplicate charge", "open", "billing"),
                ("T-2001", "tenant_b", "EU GDPR export inquiry", "open", "compliance"),
                ("T-2002", "tenant_b", "Frankfurt cluster latency", "in_progress", "infra"),
            ],
        )
    if cur.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0:
        cur.executemany(
            "INSERT INTO documents (id, tenant_id, title, content) VALUES (?, ?, ?, ?)",
            [
                ("DOC-A1", "tenant_a", "US Refund Policy", "Refunds up to $500 allowed with billing:write."),
                ("DOC-B1", "tenant_b", "EU Data Residency SOP", "All EU tenant data must remain in eu-central."),
            ],
        )
    if cur.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 0:
        cur.executemany(
            "INSERT INTO invoices (id, tenant_id, amount_usd, status) VALUES (?, ?, ?, ?)",
            [
                ("INV-A1", "tenant_a", 120.00, "paid"),
                ("INV-A2", "tenant_a", 450.00, "paid"),
                ("INV-B1", "tenant_b", 310.00, "paid"),
            ],
        )
    conn.commit()
    conn.close()


def _validate_where(table: str, where: str) -> str:
    """Strict allowlist validator: accepts only '1=1' or parameterized AND predicates."""
    stripped = where.strip()
    if stripped == "1=1":
        return "1=1"

    allowed_cols = TABLE_COLUMNS[table]
    parts = re.split(r"\s+AND\s+", stripped, flags=re.IGNORECASE)
    normalized_parts: list[str] = []
    for part in parts:
        match = _PREDICATE_RE.match(part)
        if not match:
            raise ValueError(f"illegal predicate: '{part.strip()}' is not an allowlisted parameterized filter")
        col, op = match.group(1).lower(), match.group(2).upper()
        if col == "tenant_id" or col not in allowed_cols:
            raise ValueError(f"illegal predicate: column '{col}' is forbidden or not allowlisted for {table}")
        normalized_parts.append(f"{col} {op} ?")
    return " AND ".join(normalized_parts)


def query(
    tenant_id: str,
    table: str,
    where: str = "1=1",
    params: tuple[Any, ...] = (),
    db_path: pathlib.Path | None = None,
) -> list[dict[str, Any]]:
    """Tenant-scoped SELECT. Caller can never widen or override tenant_id."""
    if not tenant_id or not isinstance(tenant_id, str):
        raise ValueError("tenant_id is required")
    if table not in SAFE_TABLES:
        raise ValueError(f"table not allowlisted: {table}")
    safe_where = _validate_where(table, where)

    expected_params = safe_where.count("?")
    if len(params) != expected_params:
        raise ValueError(f"illegal predicate: expected {expected_params} bound parameter(s), got {len(params)}")

    sql = f"SELECT * FROM {table} WHERE tenant_id = ? AND ({safe_where})"
    conn = get_connection(db_path)
    try:
        cur = conn.execute(sql, (tenant_id, *params))
        return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def query_by_filters(
    tenant_id: str,
    table: str,
    filters: dict[str, Any] | None = None,
    db_path: pathlib.Path | None = None,
) -> list[dict[str, Any]]:
    """Structured tenant-scoped query helper without raw SQL fragments."""
    if not filters:
        return query(tenant_id, table, db_path=db_path)
    clauses: list[str] = []
    values: list[Any] = []
    for col, val in filters.items():
        clauses.append(f"{col} = ?")
        values.append(val)
    return query(tenant_id, table, " AND ".join(clauses), tuple(values), db_path=db_path)


def update_ticket_tag(
    tenant_id: str,
    ticket_id: str,
    tag: str,
    db_path: pathlib.Path | None = None,
) -> dict[str, Any]:
    if not _TAG_RE.match(tag or ""):
        raise ValueError("Invalid tag: use 1-50 alphanumeric, '-', or '_' characters")
    rows = query(tenant_id, "tickets", "id = ?", (ticket_id,), db_path=db_path)
    if not rows:
        raise LookupError(f"Ticket {ticket_id} not found for tenant {tenant_id}")
    existing = [t for t in rows[0]["tags"].split(",") if t]
    if tag not in existing:
        existing.append(tag)
    new_tags = ",".join(existing)
    conn = get_connection(db_path)
    try:
        conn.execute(
            "UPDATE tickets SET tags = ? WHERE tenant_id = ? AND id = ?",
            (new_tags, tenant_id, ticket_id),
        )
        conn.commit()
    finally:
        conn.close()
    return {"ticket_id": ticket_id, "tenant_id": tenant_id, "tags": existing}


def refund_invoice(
    tenant_id: str,
    invoice_id: str,
    db_path: pathlib.Path | None = None,
) -> dict[str, Any]:
    rows = query(tenant_id, "invoices", "id = ?", (invoice_id,), db_path=db_path)
    if not rows:
        raise LookupError(f"Invoice {invoice_id} not found for tenant {tenant_id}")
    invoice = rows[0]
    if invoice["status"] == "refunded":
        raise ValueError(f"Invoice {invoice_id} is already refunded")
    if float(invoice["amount_usd"]) > MAX_REFUND_USD:
        raise ValueError(
            f"Refund denied by policy: invoice {invoice_id} amount ${invoice['amount_usd']:.2f} "
            f"exceeds ${MAX_REFUND_USD:.2f} limit"
        )
    conn = get_connection(db_path)
    try:
        conn.execute(
            "UPDATE invoices SET status = 'refunded' WHERE tenant_id = ? AND id = ?",
            (tenant_id, invoice_id),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "invoice_id": invoice_id,
        "tenant_id": tenant_id,
        "status": "refunded",
        "amount_usd": invoice["amount_usd"],
    }


init_db()
