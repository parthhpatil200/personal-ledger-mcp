# Personal Ledger AI — Multi-Tenant Financial MCP Platform

A full-stack, multi-tenant **Model Context Protocol (MCP)** platform that turns Indian bank/UPI CSV exports and Gmail transaction alert emails into private, queryable financial analytics via a **FastAPI + Google Gemini MCP Host**, a remote **FastMCP** server over Streamable HTTP, and **PostgreSQL**.

## Architecture

```text
Browser UI (index.html)
        │  JWT Bearer Auth
        ▼
FastAPI Backend & Gemini MCP Host (api.py :8000)
   ├── /auth/signup & /auth/login       (Stateless JWT authentication)
   ├── /transactions/upload-csv         (PII masking + SHA-256 dedupe + categorization)
   ├── /transactions/recategorize       (Per-user rule re-evaluation)
   ├── /sync/gmail                      (OAuth2 incremental sync w/ sync_state watermark)
   └── /chat                            (Gemini FunctionDeclarations → MCP tool loop)
        │
        ▼  Streamable HTTP + Authorization: Bearer <JWT>
Remote FastMCP Server (server.py :8001/mcp)
   ├── query_spending                   (DEBIT/CREDIT, P2P toggle, days / date range)
   ├── get_recent_transactions          (Masked recent ledger rows)
   └── save_merchant_rule               (Private per-user rule + instant backfill)
        │
        ▼  Parameterized user_id scoping + PostgreSQL RLS
PostgreSQL (personal_ledger)
   ├── users
   ├── transactions
   ├── merchant_rules
   └── sync_state
```

## Key Features

* **Defense-in-Depth Multi-Tenancy:** `user_id` is extracted strictly from verified Bearer JWT tokens (never accepted as an LLM tool parameter to prevent prompt-injection leakage). Every query enforces parameterized `WHERE user_id = %s` scoping alongside PostgreSQL Row-Level Security (`set_config`).
* **Privacy by Design:** UPI reference IDs, phone numbers, and long account numbers are masked before storage or LLM exposure. Per-user Gmail OAuth tokens are stored separately under `tokens/` (gitignored).
* **Idempotent Ingestion:** Deterministic SHA-256 transaction hashing (`ON CONFLICT (user_id, txn_hash) DO NOTHING`) ensures re-importing overlapping CSV exports or re-running Gmail sync skips duplicates.
* **Gmail OAuth2 Incremental Sync:** Uses a read-only `gmail.readonly` scope and a per-user `last_synced_at` epoch watermark in `sync_state` to fetch only new bank/UPI alert emails.
* **3-Tier Hybrid Categorization:** Longest-keyword-first per-user SQL rules (`merchant_rules`) → Indian P2P UPI handle heuristics (`@okaxis`, `@okicici`, `@oksbi`, `@okhdfcbank`, `@ybl`, `@ibl`, `@axl`) → Uncategorized fallback with human-in-the-loop rule learning via `save_merchant_rule`.
* **SQL-Backed Analytics:** `query_spending` runs all `DEBIT`/`CREDIT` aggregations and rolling date filters (`days`, `start_date`, `end_date`) directly in PostgreSQL—avoiding LLM arithmetic errors.

## Evaluation (`eval.py`)

Run `python eval.py` to benchmark the hybrid categorization pipeline against an LLM-only baseline on a labelled UPI dataset:
* **Resolved locally (LLM calls saved):** 11/15 (73.3%)
* **Local accuracy on resolved rows:** 100.0%
* **Sent to Tier 3 (LLM fallback):** 4/15

*(Expand `LABELED_DATA` in `eval.py` with 50–100 anonymized rows from your own statement for stronger benchmarks.)*

## Local Setup

### 1. Environment & Dependencies
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install fastapi uvicorn fastmcp psycopg2-binary pydantic google-genai google-api-python-client google-auth-httplib2 google-auth-oauthlib pytest
```

Create a `.env` file in the project root (never commit this file):
```env
DATABASE_URL=postgresql://<user>:<password>@localhost:5432/personal_ledger
JWT_SECRET=<your-long-random-secret>
GEMINI_API_KEY=<your-gemini-api-key>
GEMINI_MODEL=gemini-3.5-flash-lite
MCP_SERVER_URL=[http://127.0.0.1:8001/mcp](http://127.0.0.1:8001/mcp)
```

### 2. Gmail OAuth Setup (Optional)
1. Enable the **Gmail API** in Google Cloud Console.
2. Configure the OAuth Consent Screen and add your Gmail under **Test users**.
3. Create an **OAuth client ID (Desktop app)**, download the JSON, and save it as `credentials.json` in the project root.

### 3. Run the Platform
Open two terminals with `.venv` activated:

**Terminal 1 — Remote FastMCP Server (port 8001):**
```powershell
python server.py
```

**Terminal 2 — FastAPI Backend & Gemini Host (port 8000):**
```powershell
uvicorn api:app --reload --port 8000
```

Open `index.html` in your browser, sign up, log in, upload a CSV (or click **Sync Gmail**), and start chatting with your ledger.

## Tests
```powershell
pytest -v
```