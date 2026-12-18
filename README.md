# Personal Ledger MCP

A **local-first, privacy-preserving Model Context Protocol (MCP) server** that turns messy Indian bank/UPI CSV exports into queryable financial analytics inside Claude Desktop (or any MCP client)—with zero credentials stored and no cloud uploads.

## Architecture

```text
CSV Bank Export (inbox/)
        │
        ▼
  PII Masking Middleware      (strips 10–18 digit UPI refs, phone & account IDs)
        │
        ▼
  SHA-256 Deduplication       (idempotent ingestion; re-running skips duplicates)
        │
        ▼
  Hybrid Categorization       (Tier 1: SQLite rules → Tier 2: P2P handle heuristic
        │                      → Tier 3: Unresolved / LLM fallback + rule learning)
        ▼
  Local SQLite (ledger.db)    (SQL handles all aggregations — no LLM arithmetic)
        │
        ▼
  FastMCP Server (stdio)  ◄── Claude Desktop / MCP Client


Key FeaturesPrivacy by Design: Runs locally over stdio. UPI reference IDs, phone numbers, and long account numbers are masked before storage or LLM exposure.Idempotent Ingestion: Deterministic SHA-256 transaction hashing ensures re-importing overlapping bank statements never creates duplicates.Hybrid UPI Categorization: Deterministic SQLite merchant rules + Indian P2P UPI handle heuristics (@okaxis, @okicici, @oksbi, @okhdfcbank) resolve most transactions locally in milliseconds, reserving LLM fallback only for unseen merchants.Human-in-the-Loop Learning: correct_transaction saves new merchant rules back into SQLite and re-applies them automatically.SQL-Backed Math: query_spending runs aggregations directly in SQLite so the model never hallucinates sums.Evaluation (eval.py)Run python eval.py to benchmark the hybrid pipeline against an LLM-only baseline on a labelled UPI dataset:Resolved locally (LLM calls saved): 11/15 (73.3%)Local accuracy on resolved rows: 100.0%Sent to Tier 3 (LLM fallback): 4/15(Expand LABELED_DATA in eval.py with 50–100 anonymized rows from your own statement for stronger benchmarks.)Setup (Windows + Claude Desktop)Install dependencies:PowerShellpython -m venv .venv
.venv\Scripts\activate
pip install fastmcp pytest
Add the server to your claude_desktop_config.json:{
  "mcpServers": {
    "personal-ledger": {
      "command": "D:\\personal-ledger-mcp\\.venv\\Scripts\\python.exe",
      "args": ["D:\\personal-ledger-mcp\\server.py"]
    }
  }
}
Restart Claude Desktop and ask:"Ingest the statements in my inbox folder, then show my spending breakdown without P2P transfers."TestsPowerShellpytest -v

---

### Step 3: Add a `.gitignore` (Do Not Leak Personal Data!)
Create `D:\personal-ledger-mcp\.gitignore` so you never accidentally push your real bank statements or SQLite database to GitHub:

```gitignore
.venv/
__pycache__/
*.pyc
data/*.db
inbox/*.csv
!inbox/sample_upi_dec2026.csv