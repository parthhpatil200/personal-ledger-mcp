import time
from db import init_db
from categorizer import seed_default_rules, categorize_narration

# Ground-truth labelled test set (narration, expected_category, expected_is_p2p)
# Expand this to 50-100 anonymized rows from your real bank CSV for stronger resume numbers!
LABELED_DATA = [
    ("UPI/433612345678/SWIGGYINSTAMART/HDFC/swiggyinstamart@icici", "Groceries", 0),
    ("UPI/433787654321/ZOMATO MEDIA/YESB/zomato@ybl", "Food Delivery", 0),
    ("UPI/433811223344/RAHUL SHARMA/OKAXIS/rahul9876543210@okaxis", "P2P Transfer", 1),
    ("UPI/433955667788/DMART AVENUE/HDFC/dmart@hdfcbank", "Groceries", 0),
    ("UPI/434099887766/NETFLIX/ICIC/netflix.autopay@icici", "Subscriptions", 0),
    ("UPI/434122334455/UBER INDIA/PAYTM/uber@paytm", "Transport", 0),
    ("UPI/434266778899/SWIGGY/HDFC/swiggy@axisbank", "Food Delivery", 0),
    ("UPI/434300112233/PRIYA VERMA/OKICICI/priya.v@okicici", "P2P Transfer", 1),
    ("UPI/434444556677/SPOTIFY INDIA/SBIN/spotify@sbi", "Subscriptions", 0),
    ("UPI/434577889900/ZOMATO/HDFC/zomato.order@hdfcbank", "Food Delivery", 0),
    # Harder / unseen examples that would fall through to Tier 3 (LLM fallback)
    ("UPI/434600001111/CHAI POINT/HDFC/chaipoint@icici", "Food Delivery", 0),
    ("UPI/434700002222/RAPIDO BIKE/YESB/rapido@ybl", "Transport", 0),
    ("UPI/434800003333/AMIT KULKARNI/OKSBI/amit.k@oksbi", "P2P Transfer", 1),
    ("UPI/434900004444/BLINKIT/ICIC/blinkit@icici", "Groceries", 0),
    ("UPI/435000005555/AMAZON PAY/HDFC/amazonpay@apl", "Shopping", 0),
]


def run_eval() -> None:
    init_db()
    seed_default_rules()

    total = len(LABELED_DATA)
    correct_local = 0
    llm_fallbacks = 0
    tier_counts: dict[str, int] = {}

    start = time.perf_counter()
    for narration, expected_cat, expected_p2p in LABELED_DATA:
        _, pred_cat, pred_p2p, tier = categorize_narration(narration)
        tier_counts[tier] = tier_counts.get(tier, 0) + 1

        if tier == "unresolved":
            llm_fallbacks += 1
        elif pred_cat == expected_cat and pred_p2p == expected_p2p:
            correct_local += 1
    elapsed_ms = (time.perf_counter() - start) * 1000

    resolved_locally = total - llm_fallbacks
    llm_calls_saved_pct = (resolved_locally / total) * 100
    local_accuracy = (correct_local / resolved_locally * 100) if resolved_locally else 0

    print("\n=== Personal Ledger MCP — Hybrid Pipeline Eval ===")
    print(f"Total labelled transactions : {total}")
    print(f"Tier breakdown              : {tier_counts}")
    print(f"Resolved locally (no LLM)   : {resolved_locally}/{total} ({llm_calls_saved_pct:.1f}% LLM calls saved)")
    print(f"Local accuracy on resolved  : {correct_local}/{resolved_locally} ({local_accuracy:.1f}%)")
    print(f"Sent to Tier 3 (LLM fallback): {llm_fallbacks}")
    print(f"Total local runtime         : {elapsed_ms:.2f} ms ({elapsed_ms/total:.2f} ms/txn)")


if __name__ == "__main__":
    run_eval()