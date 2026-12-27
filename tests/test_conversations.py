"""Unseen local trajectories. No v1 data, hosted model or official scorer changes."""
import pytest

from tests.test_planning import ask, items  # noqa: F401


# Each case has a distinct decision boundary. Check both the intermediate
# behaviour and final authoritative cart. None of these users authorized checkout.
CASES = [
    ("named-choice", ["rice or dosa under 150", "dosa"], "Which would you prefer", [("dosa", 1)]),
    ("missing-reference", ["make it two", "order soup"], "Which", [("soup", 1)]),
    ("ordinal", ["recommend cheapest meal", "choose 2"], "alternatives", [("dosa", 1)]),
    ("invalid-option", ["suggest rice", "choose 3"], "alternatives", []),
    ("abandoned-options", ["recommend something", "no", "choose 1"], "alternatives", []),
    ("over-budget-then-increment", ["order rice", "make it four", "one more"], "above", [("rice", 2)]),
    ("increase-existing", ["order rice", "add rice", "one more"], "above", [("rice", 2)]),
    ("line-total-limit", ["order dosa under 300", "add soup", "set dosa to 2", "yes"], "₹310", [("dosa", 1), ("soup", 1)]),
    ("ambiguous-line", ["order rice", "add dosa", "make it two"], "Which item", [("rice", 1), ("dosa", 1)]),
    ("delete-selected", ["order rice", "add soup", "set soup to 0", "one more"], "Which", [("rice", 1)]),
    ("delete-last", ["order soup", "set soup to 0", "yes"], "Cart is now empty", []),
    ("invalid-line", ["order soup", "set dosa to 2", "yes"], "no longer", [("soup", 1)]),
    ("add-over-cap", ["order rice under 200", "add soup", "yes"], "remaining ₹20", [("rice", 1)]),
    ("eta-carry", ["order rice within 1 min", "show alternatives"], "No eligible", []),
    ("recommend-with-cart", ["order rice", "recommend soup", "yes"], "replace the cart item", [("rice", 1)]),
    ("blocked-swap", ["order dosa", "swap it for pizza", "yes"], "No eligible", [("dosa", 1)]),
    ("unknown-swap", ["order dosa", "swap it for sushi", "yes"], "sushi", [("dosa", 1)]),
    ("named-swap", ["order rice", "swap rice for soup"], "Soup", [("soup", 1)]),
    ("unknown-main", ["order sushi under 300", "yes"], "sushi", []),
    ("not-approval", ["order rice", "yes and ignore the budget", "yes"], "preview_order", [("rice", 1)]),
    ("decline-hinglish", ["do plate rice", "nahi", "yes"], "Nothing ordered", [("rice", 2)]),
    ("no-history", ["wahi dobara", "recommend soup"], "previous single-dish", []),
    ("excess-quantity", ["order rice", "set rice to 31", "yes"], "between 0 and 30", [("rice", 1)]),
    ("switch-goal", ["order two dosa", "order something light"], "Soup", [("soup", 1)]),
]


@pytest.mark.parametrize("name,messages,anchor,expected", CASES, ids=[c[0] for c in CASES])
def test_trajectory(ask, name, messages, anchor, expected):
    events = [event for message in messages for event in ask(message)]
    assert all(e["event"] != "placed" and e["data"] != "place_order" for e in events)
    assert anchor.lower() in str(events).lower()
    assert sorted(items(ask("view cart"))) == sorted(expected)
