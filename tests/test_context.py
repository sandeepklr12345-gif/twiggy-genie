"""Tests for Phase 11D persistent SessionContextStore, turn resolution, and isolation."""
import time

import pytest
from sqlalchemy import create_engine, insert

from tests.fixtures import sample
from twiggy.agent.context import (
    SessionContextStore,
    get_order_history_preferences,
    resolve_turn_context,
)
from twiggy.agent.intent import Preferences, parse
from twiggy.catalog import schema
from twiggy.identity import create_app


def test_session_restart_ttl_and_separate_approval(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'ctx_restart.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    sample.seed(create_engine(url))

    # Boot app #1 (creates existing 3-column chat_states if present)
    with _AppEngineContext(url) as engine:
        store = SessionContextStore(engine, idle_ttl=1800)
        now = 1_800_000_000
        store.save(
            "digest-a",
            "user-a",
            conversation={"prefs": {"veg": True, "avoid": ["peanut"], "dish": "rice"}, "pending": "should-strip"},
            approval={"confirmation_id": "conf-1", "expires": now + 300},
            now=now,
        )

    # Re-open on a fresh engine (simulating worker restart)
    restarted = create_engine(url)
    try:
        store2 = SessionContextStore(restarted, idle_ttl=1800)
        convo, approval = store2.load("digest-a", "user-a", now=1_800_000_100)
        assert convo["prefs"]["dish"] == "rice"
        # Sensitive approval fields never leak into conversational memory
        assert "pending" not in convo and "confirmation_id" not in convo
        assert approval == {"confirmation_id": "conf-1", "expires": 1_800_000_300}

        # Clearing approval leaves conversational preferences intact
        store2.clear_approval("digest-a", "user-a", now=1_800_000_200)
        convo_after, approval_after = store2.load("digest-a", "user-a", now=1_800_000_250)
        assert convo_after["prefs"]["avoid"] == ["peanut"]
        assert approval_after is None

        # 30-minute idle policy expires stale context
        expired_convo, expired_approval = store2.load("digest-a", "user-a", now=1_800_002_100)
        assert expired_convo == {} and expired_approval is None
    finally:
        restarted.dispose()


def test_cross_user_isolation_prevents_leakage(tmp_path):
    url = f"sqlite:///{tmp_path / 'ctx_iso.db'}"
    engine = create_engine(url)
    try:
        store = SessionContextStore(engine)
        now = int(time.time())
        store.save(
            "shared-or-guessed-key",
            "owner-1",
            conversation={"prefs": {"dish": "dosa", "avoid": ["peanut"]}},
            approval={"confirmation_id": "secret-conf"},
            now=now,
        )
        # Different owner cannot read or overwrite owner-1's session state
        assert store.load("shared-or-guessed-key", "owner-2", now=now + 1) == ({}, None)
        with pytest.raises(PermissionError):
            store.save("shared-or-guessed-key", "owner-2", {"prefs": {}}, now=now + 2)
    finally:
        engine.dispose()


def test_turn_resolution_new_intent_edits_swaps_and_ambiguous_pronouns():
    # 1. Ambiguous pronouns with no active dish ask for clarification instead of guessing
    ambig = resolve_turn_context("make it two", {"quantity": 2}, {"prefs": {"dish": "dosa"}})
    assert ambig.kind == "ambiguous" and ambig.clarify_message and ambig.invalidate_approval

    # 2. Quantity edit and "one more" resolve against selected dish
    convo = {
        "prefs": {"veg": True, "avoid": ["peanut"], "dish": "rice", "quantity": 1, "budget": 500},
        "selected": {"id": "d", "name": "Rice", "price": 150, "spice": 3},
    }
    qty = resolve_turn_context("make it 2", parse("make it 2", Preferences()).model_dump(exclude_unset=True), convo, has_cart=True)
    assert qty.kind == "quantity_edit" and qty.prefs["quantity"] == 2 and qty.prefs["dish"] == "rice"

    more = resolve_turn_context("one more", {}, convo, has_cart=True)
    assert more.kind == "quantity_edit" and more.prefs["quantity"] == 2

    # 3. Dish swap keeps safety constraints & clears previous dish when unspecified
    swap = resolve_turn_context("swap for something less spicy", {}, convo, has_cart=True)
    assert swap.kind == "swap" and "dish" not in swap.prefs
    assert swap.prefs["spicy"] is False and swap.prefs["veg"] is True and swap.prefs["avoid"] == ["peanut"]

    # 4. Additional dish on active cart preserves safety constraints & sets keep_cart=True
    add = resolve_turn_context(
        "add filter coffee under 200",
        parse("add filter coffee under 200", Preferences()).model_dump(exclude_unset=True),
        convo,
        has_cart=True,
    )
    assert add.kind == "add_dish" and add.keep_cart is True and add.prefs["dish"] == "filter coffee"
    assert add.prefs["avoid"] == ["peanut"]

    # 5. Unrelated new order clears stale dish, quantity, and budget while keeping safety constraints
    new_ord = resolve_turn_context(
        "order paneer",
        parse("order paneer", Preferences()).model_dump(exclude_unset=True),
        {
            "prefs": {"veg": True, "avoid": ["peanut"], "dish": "rice", "quantity": 3, "budget": 200},
            "selected": {"id": "d", "name": "Rice", "price": 150, "spice": 3},
        },
        has_cart=True,
    )
    assert new_ord.kind == "new_order" and new_ord.keep_cart is False
    assert new_ord.prefs["dish"] == "paneer" and "quantity" not in new_ord.prefs and "budget" not in new_ord.prefs
    assert new_ord.prefs["veg"] is True and new_ord.prefs["avoid"] == ["peanut"]

    # 6. Budget refinement updates budget while preserving active dish
    budget_upd = resolve_turn_context(
        "under 120",
        parse("under 120", Preferences()).model_dump(exclude_unset=True),
        convo,
        has_cart=True,
    )
    assert budget_upd.kind == "constraint_update" and budget_upd.prefs["budget"] == 120
    assert budget_upd.prefs["dish"] == "rice"


def test_order_history_uses_real_orders_never_fabricated(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'history.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    engine = create_engine(url)
    sample.seed(engine)
    app = create_app()
    app.state.db_engine.dispose()
    try:
        # User with no orders gets empty history, never fabricated favourites
        empty_hist = get_order_history_preferences(engine, "new-user")
        assert empty_hist == {"total_orders": 0, "usual_single_dish": None, "recent_dishes": [], "recent_venues": []}

        orders = schema.tables["orders"]
        with engine.begin() as db:
            db.execute(insert(orders).values(
                id="ord-cancelled", owner="user-1",
                data={"restaurant": "r", "placed": 200, "cancelled": True,
                      "items": [{"id": "meat", "name": "Chicken", "quantity": 1}]},
            ))
            db.execute(insert(orders).values(
                id="ord-real", owner="user-1",
                data={"restaurant": "r", "placed": 100, "cancelled": False,
                      "items": [{"id": "d", "name": "Rice", "quantity": 2}]},
            ))
        hist = get_order_history_preferences(engine, "user-1")
        assert hist["total_orders"] == 1
        assert hist["usual_single_dish"] == ("d", 2)
        assert hist["recent_dishes"][0]["id"] == "d"
    finally:
        engine.dispose()


class _AppEngineContext:
    """Context manager bootstrapping an existing 3-column chat_states table via create_app."""

    def __init__(self, url):
        self.url = url
        self.app = None

    def __enter__(self):
        self.app = create_app()
        return self.app.state.db_engine

    def __exit__(self, exc_type, exc, tb):
        if self.app is not None:
            self.app.state.db_engine.dispose()
