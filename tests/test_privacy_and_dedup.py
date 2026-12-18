import sys
from pathlib import Path

# Allow importing db.py and categorizer.py from project root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db import mask_pii, make_txn_hash
from categorizer import categorize_narration


def test_mask_pii_hides_upi_ref_and_phone():
    raw = "UPI/433811223344/RAHUL SHARMA/OKAXIS/rahul9876543210@okaxis"
    masked = mask_pii(raw)
    assert "433811223344" not in masked
    assert "9876543210" not in masked
    assert "RAHUL SHARMA" in masked
    assert "XXXX_MASKED_XXXX" in masked


def test_mask_pii_handles_multiple_long_numbers():
    raw = "UPI/123456789012/ACCT/9876543210987654/HDFC"
    masked = mask_pii(raw)
    assert "123456789012" not in masked
    assert "9876543210987654" not in masked
    assert masked.count("XXXX_MASKED_XXXX") == 2


def test_txn_hash_is_deterministic_and_case_insensitive():
    h1 = make_txn_hash("2026-12-01", "UPI/123/SWIGGY", 450.0, "DEBIT")
    h2 = make_txn_hash("2026-12-01", "upi/123/swiggy", 450.00, "DEBIT")
    h3 = make_txn_hash("2026-12-01", "UPI/123/SWIGGY", 451.0, "DEBIT")
    assert h1 == h2
    assert h1 != h3


def test_categorizer_separates_p2p_from_merchants():
    merchant, category, is_p2p, tier = categorize_narration(
        "UPI/XXXX_MASKED_XXXX/SWIGGYINSTAMART/HDFC/swiggyinstamart@icici"
    )
    assert merchant == "Swiggy Instamart"
    assert category == "Groceries"
    assert is_p2p == 0
    assert tier == "tier1_rule"

    _, p2p_cat, p2p_flag, p2p_tier = categorize_narration(
        "UPI/XXXX_MASKED_XXXX/RAHUL SHARMA/OKAXIS/rahul@okaxis"
    )
    assert p2p_cat == "P2P Transfer"
    assert p2p_flag == 1
    assert p2p_tier == "tier2_p2p_heuristic"