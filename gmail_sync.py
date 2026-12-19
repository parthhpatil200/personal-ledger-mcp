import base64
import os
import re
from datetime import datetime, timezone
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from db import get_tenant_conn, mask_pii, make_txn_hash
from categorizer_pg import categorize_for_user

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
CREDENTIALS_FILE = "credentials.json"
TOKENS_DIR = "tokens"

# Matches common Indian bank / UPI alert formats (Rs. 450.00, INR 1,200, ₹349)
AMOUNT_RE = re.compile(r"(?:Rs\.?|INR|₹)\s*([0-9,]+(?:\.[0-9]{1,2})?)", re.IGNORECASE)
DEBIT_RE = re.compile(r"\b(debited|spent|paid|sent|purchase|withdrawn)\b", re.IGNORECASE)
CREDIT_RE = re.compile(r"\b(credited|received|refund|deposited)\b", re.IGNORECASE)


def _token_path(user_id: str) -> str:
    """Return an isolated OAuth token file path scoped strictly to one user_id."""
    os.makedirs(TOKENS_DIR, exist_ok=True)
    return os.path.join(TOKENS_DIR, f"gmail_{user_id}.json")


def get_gmail_service(user_id: str):
    token_file = _token_path(user_id)
    creds = None
    if os.path.exists(token_file):
        creds = Credentials.from_authorized_user_file(token_file, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(CREDENTIALS_FILE):
                raise FileNotFoundError(
                    "Missing credentials.json. Download it from Google Cloud Console (OAuth Desktop App)."
                )
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)
        with open(token_file, "w") as f:
            f.write(creds.to_json())
    return build("gmail", "v1", credentials=creds)


def _extract_body(payload: dict) -> str:
    """Extract plain text body (falls back to snippet if multipart HTML-only)."""
    if payload.get("body", {}).get("data"):
        return base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", errors="ignore")
    for part in payload.get("parts", []):
        if part.get("mimeType") == "text/plain" and part.get("body", {}).get("data"):
            return base64.urlsafe_b64decode(part["body"]["data"]).decode("utf-8", errors="ignore")
    return ""


def parse_transaction_email(msg: dict) -> dict | None:
    """Parse an Indian bank/UPI alert email into a normalized transaction dict."""
    text = f"{msg.get('snippet', '')} {_extract_body(msg.get('payload', {}))}"
    amt_match = AMOUNT_RE.search(text)
    if not amt_match:
        return None

    amount = float(amt_match.group(1).replace(",", ""))
    if amount <= 0:
        return None

    if DEBIT_RE.search(text):
        txn_type = "DEBIT"
    elif CREDIT_RE.search(text):
        txn_type = "CREDIT"
    else:
        return None

    internal_ms = int(msg.get("internalDate", "0"))
    txn_date = datetime.fromtimestamp(internal_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
    raw_narration = (msg.get("snippet") or "").strip()[:300]

    return {
        "txn_date": txn_date,
        "raw_narration": raw_narration,
        "amount": amount,
        "txn_type": txn_type,
        "internal_sec": internal_ms // 1000,
    }


def sync_gmail_for_user(user_id: str) -> dict:
    """
    Incremental Gmail sync using a per-user epoch watermark in sync_state.
    Returns counts of fetched, inserted, and skipped duplicate transactions.
    """
    service = get_gmail_service(user_id)

    # 1. Read last watermark (epoch seconds) under PostgreSQL RLS
    with get_tenant_conn(user_id) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT FLOOR(EXTRACT(EPOCH FROM last_synced_at))::BIGINT AS last_epoch
                FROM sync_state
                WHERE user_id = %s
                """,
                (user_id,),
            )
            row = cur.fetchone()
            last_epoch = int(row["last_epoch"] or 0) if row else 0

    # 2. Build incremental Gmail query
    base_query = '(debited OR credited OR UPI OR "spent" OR "paid") (Rs OR INR OR ₹)'
    query = f"{base_query} after:{last_epoch}" if last_epoch > 0 else base_query

    res = service.users().messages().list(userId="me", q=query, maxResults=50).execute()
    messages = res.get("messages", [])

    inserted = 0
    skipped = 0
    parsed_count = 0
    max_epoch = last_epoch

    with get_tenant_conn(user_id) as conn:
        with conn.cursor() as cur:
            for item in messages:
                msg = service.users().messages().get(userId="me", id=item["id"], format="full").execute()
                parsed = parse_transaction_email(msg)
                if not parsed:
                    continue

                parsed_count += 1
                max_epoch = max(max_epoch, parsed["internal_sec"])

                txn_hash = make_txn_hash(
                    parsed["txn_date"],
                    parsed["raw_narration"],
                    parsed["amount"],
                    parsed["txn_type"],
                )
                masked = mask_pii(parsed["raw_narration"])
                merchant, category, is_p2p = categorize_for_user(cur, masked)

                cur.execute(
                    """
                    INSERT INTO transactions
                    (user_id, txn_hash, txn_date, raw_narration_masked, merchant, category, is_p2p, amount, txn_type, source)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'gmail')
                    ON CONFLICT (user_id, txn_hash) DO NOTHING
                    """,
                    (
                        user_id,
                        txn_hash,
                        parsed["txn_date"],
                        masked,
                        merchant,
                        category,
                        is_p2p,
                        parsed["amount"],
                        parsed["txn_type"],
                    ),
                )
                if cur.rowcount == 1:
                    inserted += 1
                else:
                    skipped += 1

            # 3. Advance the watermark
            cur.execute(
                """
                INSERT INTO sync_state (user_id, last_synced_at)
                VALUES (%s, TO_TIMESTAMP(%s))
                ON CONFLICT (user_id) DO UPDATE
                SET last_synced_at = EXCLUDED.last_synced_at,
                    updated_at = NOW()
                """,
                (user_id, max_epoch),
            )

    return {
        "emails_scanned": len(messages),
        "transactions_parsed": parsed_count,
        "inserted": inserted,
        "skipped_duplicates": skipped,
        "new_watermark_epoch": max_epoch,
    }