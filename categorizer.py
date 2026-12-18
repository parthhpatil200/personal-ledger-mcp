import re
from db import get_connection

# Seed rules for common Indian merchants (stored in SQLite so the system can learn more)
DEFAULT_RULES = [
    ("SWIGGYINSTAMART", "Swiggy Instamart", "Groceries", 0),
    ("SWIGGY", "Swiggy", "Food Delivery", 0),
    ("ZOMATO", "Zomato", "Food Delivery", 0),
    ("DMART", "DMart", "Groceries", 0),
    ("UBER", "Uber", "Transport", 0),
    ("NETFLIX", "Netflix", "Subscriptions", 0),
    ("SPOTIFY", "Spotify", "Subscriptions", 0),
]

# Common personal P2P UPI handles (Google Pay, etc.)
P2P_HANDLES = ("@okaxis", "@okicici", "@oksbi", "@okhdfcbank")


def seed_default_rules() -> None:
    """Insert baseline merchant rules without overwriting user-learned rules."""
    with get_connection() as conn:
        for keyword, merchant, category, is_p2p in DEFAULT_RULES:
            conn.execute(
                """
                INSERT OR IGNORE INTO merchant_rules (keyword, merchant_name, category, is_p2p)
                VALUES (?, ?, ?, ?)
                """,
                (keyword, merchant, category, is_p2p),
            )
        conn.commit()


def extract_payee_from_narration(narration: str) -> str:
    """Pull out the payee/merchant segment from UPI/ref/PAYEE/bank/handle."""
    parts = narration.split("/")
    if len(parts) >= 3 and parts[0].upper() == "UPI":
        return parts[2].strip().title()
    return narration[:30].strip()


def categorize_narration(narration: str) -> tuple[str, str, int, str]:
    """
    Returns (merchant_name, category, is_p2p, resolution_tier).
    """
    upper_narr = narration.upper()
    lower_narr = narration.lower()

    # Tier 1: Database rule lookup (deterministic, $0, <1ms)
    with get_connection() as conn:
        rules = conn.execute(
            "SELECT keyword, merchant_name, category, is_p2p FROM merchant_rules ORDER BY LENGTH(keyword) DESC"
        ).fetchall()

    for rule in rules:
        if rule["keyword"].upper() in upper_narr:
            return (
                rule["merchant_name"],
                rule["category"],
                rule["is_p2p"],
                "tier1_rule",
            )

    # Tier 2: P2P handle heuristic (catches personal transfers without an LLM call)
    if any(handle in lower_narr for handle in P2P_HANDLES):
        payee = extract_payee_from_narration(narration)
        return (payee, "P2P Transfer", 1, "tier2_p2p_heuristic")

    # Tier 3: Unresolved (ready for LLM fallback or human labeling)
    payee = extract_payee_from_narration(narration)
    return (payee, "Uncategorized", 0, "unresolved")