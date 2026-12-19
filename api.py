import csv
import io
import os
from fastapi import FastAPI, Depends, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel
import psycopg2
from psycopg2.extras import RealDictCursor
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from google import genai
from google.genai import types
from gmail_sync import sync_gmail_for_user

from db import DATABASE_URL, get_tenant_conn, mask_pii, make_txn_hash
from auth import hash_password, verify_password, create_access_token, decode_access_token
from categorizer_pg import seed_user_rules, categorize_for_user

app = FastAPI(title="Personal Ledger API (Multi-Tenant)")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Lock this down to your frontend URL in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

MCP_SERVER_URL = os.getenv("MCP_SERVER_URL", "http://127.0.0.1:8001/mcp")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
gemini_client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))


class AuthRequest(BaseModel):
    email: str
    password: str


class ChatRequest(BaseModel):
    message: str


security = HTTPBearer()


def get_current_user_id(
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> str:
    """Extract verified user_id strictly from the Bearer JWT."""
    token = credentials.credentials
    try:
        payload = decode_access_token(token)
        return payload["sub"]
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired token")


@app.post("/auth/signup")
def signup(req: AuthRequest):
    conn = psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users (email, password_hash) VALUES (%s, %s) RETURNING id, email",
                (req.email.lower().strip(), hash_password(req.password)),
            )
            user = cur.fetchone()
        conn.commit()
    except psycopg2.errors.UniqueViolation:
        conn.rollback()
        raise HTTPException(status_code=400, detail="Email already registered")
    finally:
        conn.close()

    # Seed starter merchant rules scoped strictly to this new user via RLS
    with get_tenant_conn(user["id"]) as tconn:
        with tconn.cursor() as tcur:
            seed_user_rules(tcur, str(user["id"]))

    token = create_access_token(user["id"], user["email"])
    return {"access_token": token, "token_type": "bearer", "user_id": str(user["id"])}


@app.post("/auth/login")
def login(req: AuthRequest):
    conn = psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, email, password_hash FROM users WHERE email = %s",
                (req.email.lower().strip(),),
            )
            user = cur.fetchone()
    finally:
        conn.close()

    if not user or not verify_password(req.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    token = create_access_token(user["id"], user["email"])
    return {"access_token": token, "token_type": "bearer", "user_id": str(user["id"])}


@app.post("/transactions/upload-csv")
async def upload_csv(
    file: UploadFile = File(...),
    user_id: str = Depends(get_current_user_id),
):
    content = (await file.read()).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(content))

    inserted = 0
    skipped = 0

    with get_tenant_conn(user_id) as conn:
        with conn.cursor() as cur:
            for row in reader:
                txn_date = (row.get("Date") or "").strip()
                raw_narration = (row.get("Narration") or "").strip()
                debit_str = (row.get("Debit") or "").strip().replace(",", "")
                credit_str = (row.get("Credit") or "").strip().replace(",", "")

                if not txn_date or not raw_narration:
                    continue

                if debit_str and float(debit_str) > 0:
                    amount = float(debit_str)
                    txn_type = "DEBIT"
                elif credit_str and float(credit_str) > 0:
                    amount = float(credit_str)
                    txn_type = "CREDIT"
                else:
                    continue

                txn_hash = make_txn_hash(txn_date, raw_narration, amount, txn_type)
                masked = mask_pii(raw_narration)
                merchant, category, is_p2p = categorize_for_user(cur, masked)

                cur.execute(
                    """
                    INSERT INTO transactions
                    (user_id, txn_hash, txn_date, raw_narration_masked, merchant, category, is_p2p, amount, txn_type, source)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'csv')
                    ON CONFLICT (user_id, txn_hash) DO NOTHING
                    """,
                    (user_id, txn_hash, txn_date, masked, merchant, category, is_p2p, amount, txn_type),
                )
                if cur.rowcount == 1:
                    inserted += 1
                else:
                    skipped += 1

    return {"inserted": inserted, "skipped_duplicates": skipped}


@app.post("/transactions/recategorize")
def recategorize_existing(user_id: str = Depends(get_current_user_id)):
    updated = 0
    with get_tenant_conn(user_id) as conn:
        with conn.cursor() as cur:
            seed_user_rules(cur, user_id)
            cur.execute(
                "SELECT id, raw_narration_masked FROM transactions WHERE user_id = %s",
                (user_id,),
            )
            rows = cur.fetchall()
            for r in rows:
                merchant, category, is_p2p = categorize_for_user(cur, r["raw_narration_masked"])
                cur.execute(
                    """
                    UPDATE transactions
                    SET merchant = %s, category = %s, is_p2p = %s
                    WHERE id = %s AND user_id = %s
                    """,
                    (merchant, category, is_p2p, r["id"], user_id),
                )
                updated += 1
    return {"recategorized": updated}


@app.post("/sync/gmail")
def sync_gmail(user_id: str = Depends(get_current_user_id)):
    try:
        return sync_gmail_for_user(user_id)
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Gmail sync failed: {str(e)}")


@app.get("/transactions/summary")
def spending_summary(include_p2p: bool = False, user_id: str = Depends(get_current_user_id)):
    where = "user_id = %s AND txn_type = 'DEBIT'" + ("" if include_p2p else " AND is_p2p = FALSE")
    with get_tenant_conn(user_id) as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT category, COUNT(*) AS txn_count, ROUND(SUM(amount), 2) AS total_amount
                FROM transactions
                WHERE {where}
                GROUP BY category
                ORDER BY total_amount DESC
                """,
                (user_id,),
            )
            breakdown = cur.fetchall()
            cur.execute(
                f"""
                SELECT ROUND(COALESCE(SUM(amount), 0), 2) AS grand_total
                FROM transactions
                WHERE {where}
                """,
                (user_id,),
            )
            grand_total = cur.fetchone()["grand_total"]

    return {"grand_total_inr": float(grand_total), "breakdown": breakdown}


@app.post("/chat")
async def chat_with_ledger(
    req: ChatRequest,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """
    MCP Host using Gemini: forwards the user's JWT to the remote FastMCP server,
    exposes MCP tools as Gemini FunctionDeclarations, executes tool calls, and
    returns the final natural-language answer.
    """
    token = credentials.credentials
    try:
        decode_access_token(token)
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    transport = StreamableHttpTransport(
        url=MCP_SERVER_URL,
        headers={"Authorization": f"Bearer {token}"},
    )

    async with Client(transport) as mcp_client:
        mcp_tools = await mcp_client.list_tools()

        declarations = [
            types.FunctionDeclaration(
                name=t.name,
                description=t.description or "",
                parameters_json_schema=t.input_schema,
            )
            for t in mcp_tools
        ]
        tool_config = types.GenerateContentConfig(
            system_instruction=(
                "You are a concise personal finance assistant. "
                "Always use the provided tools for transaction data and math."
            ),
            tools=[types.Tool(function_declarations=declarations)],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )

        user_content = types.Content(
            role="user",
            parts=[types.Part.from_text(text=req.message)],
        )
        first_resp = gemini_client.models.generate_content(
            model=GEMINI_MODEL,
            contents=[user_content],
            config=tool_config,
        )

        function_calls = first_resp.function_calls
        if not function_calls:
            return {"reply": first_resp.text, "tools_used": []}

        tools_used = []
        response_parts = []
        for fc in function_calls:
            args = dict(fc.args or {})
            result = await mcp_client.call_tool(fc.name, args)
            tools_used.append(fc.name)
            response_parts.append(
                types.Part.from_function_response(
                    name=fc.name,
                    response={"result": str(result)},
                )
            )

        final_resp = gemini_client.models.generate_content(
            model=GEMINI_MODEL,
            contents=[
                user_content,
                first_resp.candidates[0].content,
                types.Content(role="user", parts=response_parts),
            ],
            config=tool_config,
        )
        return {
            "reply": final_resp.text or "I checked your transactions, but couldn't generate a summary for that question. Try asking more specifically (e.g. 'Show my recent transactions').",
            "tools_used": tools_used,
        }