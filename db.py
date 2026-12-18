import os
import hashlib
import re
from contextlib import contextmanager
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")


@contextmanager
def get_tenant_conn(user_id: str):
    """
    Opens a PostgreSQL connection scoped strictly to one user_id via RLS.
    Automatically rolls back on error and closes the connection.
    """
    conn = psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)
    try:
        with conn.cursor() as cur:
            # Sets the session variable used by our PostgreSQL RLS policies
            cur.execute("SELECT set_config('app.current_user_id', %s, true)", (str(user_id),))
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def mask_pii(text: str) -> str:
    """Strip 10 to 18 digit numbers (UPI refs, phone numbers, account numbers)."""
    return re.sub(r"\d{10,18}", "XXXX_MASKED_XXXX", text)


def make_txn_hash(txn_date: str, narration: str, amount: float, txn_type: str) -> str:
    payload = f"{txn_date}|{narration.strip().upper()}|{amount:.2f}|{txn_type}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()