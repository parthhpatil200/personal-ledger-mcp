import re

DEFAULT_RULES = [
    ("SWIGGYINSTAMART", "Swiggy Instamart", "Groceries", False),
    ("SWIGGY", "Swiggy", "Food Delivery", False),
    ("ZOMATO", "Zomato", "Food Delivery", False),
    ("DMART", "DMart", "Groceries", False),
    ("NETFLIX", "Netflix", "Subscriptions", False),
    ("SPOTIFY", "Spotify", "Subscriptions", False),
    ("UBER", "Uber", "Transport", False),
    ("OLA", "Ola", "Transport", False),
    ("BLINKIT", "Blinkit", "Groceries", False),
    ("AMAZON", "Amazon", "Shopping", False),
]

P2P_HANDLES = ("@okaxis", "@okicici", "@oksbi", "@okhdfcbank", "@ybl", "@ibl", "@axl")


def seed_user_rules(cur, user_id: str) -> None:
    """Insert starter merchant rules scoped strictly to one user_id."""
    for kw, name, cat, is_p2p in DEFAULT_RULES:
        cur.execute(
            """
            INSERT INTO merchant_rules (user_id, keyword, merchant_name, category, is_p2p)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (user_id, keyword) DO NOTHING
            """,
            (user_id, kw, name, cat, is_p2p),
        )


def categorize_for_user(cur, narration_masked: str) -> tuple[str | None, str, bool]:
    """
    Runs inside an RLS-scoped cursor (user_id already set via set_config).
    Returns: (merchant_name, category, is_p2p)
    """
    upper_text = narration_masked.upper()

    # Tier 1: User's own merchant rules (longest keyword match wins, so SWIGGYINSTAMART beats SWIGGY)
    cur.execute(
        """
        SELECT keyword, merchant_name, category, is_p2p
        FROM merchant_rules
        ORDER BY LENGTH(keyword) DESC
        """
    )
    for rule in cur.fetchall():
        if rule["keyword"].upper() in upper_text:
            return rule["merchant_name"], rule["category"], bool(rule["is_p2p"])

    # Tier 2: P2P UPI handle heuristic
    lower_text = narration_masked.lower()
    if any(handle in lower_text for handle in P2P_HANDLES):
        # Extract payee name from UPI/REF/NAME/... if present
        parts = narration_masked.split("/")
        payee = parts[2].strip().title() if len(parts) >= 3 else "Individual"
        return payee, "P2P Transfer", True

    # Tier 3: Unresolved fallback
    return None, "Uncategorized", False