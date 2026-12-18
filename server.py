from fastmcp import FastMCP
from fastmcp.server.dependencies import get_http_headers
from db import get_tenant_conn
from auth import decode_access_token

mcp = FastMCP("Personal Ledger (Multi-Tenant)")


def _require_user_id() -> str:
    """
    Extract verified user_id strictly from the HTTP Authorization Bearer JWT.
    Never accept user_id as an LLM tool parameter (prevents prompt-injection leakage).
    """
    headers = get_http_headers(include_all=True)
    auth = headers.get("authorization") or headers.get("Authorization") or ""
    if not auth.startswith("Bearer "):
        raise ValueError("Missing or invalid Authorization Bearer token")
    token = auth.split(" ", 1)[1].strip()
    payload = decode_access_token(token)
    return payload["sub"]


@mcp.tool()
def query_spending(include_p2p: bool = False) -> dict:
    """
    Calculate spending totals by category for the authenticated user directly
    in PostgreSQL (with Row-Level Security). Set include_p2p=True to include
    personal transfers to friends.
    """
    user_id = _require_user_id()
    where = "txn_type = 'DEBIT'" + ("" if include_p2p else " AND is_p2p = FALSE")

    with get_tenant_conn(user_id) as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT category, COUNT(*) AS txn_count, ROUND(SUM(amount), 2) AS total_amount
                FROM transactions
                WHERE {where}
                GROUP BY category
                ORDER BY total_amount DESC
                """
            )
            breakdown = [dict(r) for r in cur.fetchall()]

            cur.execute(
                f"SELECT ROUND(COALESCE(SUM(amount), 0), 2) AS grand_total FROM transactions WHERE {where}"
            )
            grand_total = float(cur.fetchone()["grand_total"])

    return {
        "include_p2p": include_p2p,
        "grand_total_inr": grand_total,
        "breakdown": breakdown,
    }


@mcp.tool()
def get_recent_transactions(limit: int = 10) -> list[dict]:
    """Fetch the authenticated user's most recent masked transactions."""
    user_id = _require_user_id()
    safe_limit = max(1, min(limit, 50))

    with get_tenant_conn(user_id) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, txn_date::text, raw_narration_masked, merchant,
                       category, is_p2p, amount::float, txn_type
                FROM transactions
                ORDER BY txn_date DESC, id DESC
                LIMIT %s
                """,
                (safe_limit,),
            )
            return [dict(r) for r in cur.fetchall()]


@mcp.tool()
def save_merchant_rule(keyword: str, merchant_name: str, category: str, is_p2p: bool = False) -> dict:
    """
    Save a private merchant categorization rule scoped strictly to this user,
    and immediately apply it to their matching transactions.
    """
    user_id = _require_user_id()
    kw = keyword.upper().strip()

    with get_tenant_conn(user_id) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO merchant_rules (user_id, keyword, merchant_name, category, is_p2p)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (user_id, keyword) DO UPDATE
                SET merchant_name = EXCLUDED.merchant_name,
                    category = EXCLUDED.category,
                    is_p2p = EXCLUDED.is_p2p
                """,
                (user_id, kw, merchant_name.strip(), category.strip(), is_p2p),
            )
            cur.execute(
                """
                UPDATE transactions
                SET merchant = %s, category = %s, is_p2p = %s
                WHERE UPPER(raw_narration_masked) LIKE %s
                """,
                (merchant_name.strip(), category.strip(), is_p2p, f"%{kw}%"),
            )
            updated = cur.rowcount

    return {"status": "saved", "keyword": kw, "transactions_updated": updated}


if __name__ == "__main__":
    # Runs as a remote MCP server over Streamable HTTP
    mcp.run(transport="http", host="127.0.0.1", port=8001)