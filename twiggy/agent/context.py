"""Database-backed conversational context, turn classification, and isolated approval storage.

Extends the existing ``chat_states`` table rather than creating a competing state store.
Order approval metadata is stored separately from conversational preferences and never
shared across users or reused after expiry or unrelated new intents.
"""
import re
import time
from dataclasses import dataclass, field

from sqlalchemy import JSON, Column, Integer, String, Table, delete, insert, select

from twiggy.catalog import schema

IDLE_TTL_SECONDS = 1800
_SENSITIVE_CONVERSATION_KEYS = frozenset({"pending", "confirmation_id", "challenge"})
_SAFETY_PREF_KEYS = ("veg", "jain", "avoid")


class SessionContextStore:
    """One existing table, keyed by credential digest. Keep consent out of preferences."""

    def __init__(self, engine, idle_ttl=IDLE_TTL_SECONDS):
        self.engine, self.idle_ttl = engine, idle_ttl
        self.table = Table("chat_states", schema,
                           Column("session_key", String, primary_key=True),
                           Column("data", JSON, nullable=False),
                           Column("updated", Integer, nullable=False), keep_existing=True)
        schema.create_all(engine, tables=[self.table])
        self.last_cleanup = 0

    def load(self, session_key, owner, now=None):
        ts = int(time.time()) if now is None else now
        t = self.table
        with self.engine.begin() as db:
            if ts - self.last_cleanup >= 60:
                db.execute(delete(t).where(t.c.updated < ts - self.idle_ttl))
                self.last_cleanup = ts
            data = db.scalar(select(t.c.data).where(t.c.session_key == session_key,
                                                     t.c.updated >= ts - self.idle_ttl))
        if not data or data.get("_owner", owner) != owner:
            return {}, None
        # A pre-release record has no owner tag. Keep its preferences but re-preview.
        approval = data.pop("_approval", None) if data.pop("_owner", None) == owner else None
        if approval and approval.get("expires", 0) <= ts:
            approval = None
        return self.clean(data), approval

    @staticmethod
    def clean(data):
        return {k: v for k, v in data.items()
                if k not in _SENSITIVE_CONVERSATION_KEYS and not k.startswith("_")}

    def save(self, session_key, owner, conversation, approval=None, now=None):
        ts = int(time.time()) if now is None else now
        t = self.table
        data = dict(self.clean(conversation), _owner=owner, _approval=approval)
        with self.engine.begin() as db:
            previous = db.scalar(select(t.c.data).where(t.c.session_key == session_key))
            if previous and previous.get("_owner", owner) != owner:
                raise PermissionError("Session belongs to a different user")
            db.execute(delete(t).where(t.c.session_key == session_key))
            db.execute(insert(t).values(session_key=session_key, data=data, updated=ts))

    def clear_approval(self, session_key, owner, now=None):
        conversation, _ = self.load(session_key, owner, now)
        self.save(session_key, owner, conversation, now=now)


def get_order_history_preferences(engine, owner, limit=5):
    """Derive preferences strictly from actual non-cancelled user orders; never fabricate favourites."""
    if "orders" not in schema.tables:
        return {"total_orders": 0, "usual_single_dish": None, "recent_dishes": [], "recent_venues": []}
    orders = schema.tables["orders"]
    with engine.connect() as db:
        rows = db.scalars(
            select(orders.c.data)
            .where(
                orders.c.owner == owner,
                orders.c.data["cancelled"].as_boolean().is_(False),
            )
            .order_by(orders.c.data["placed"].as_integer().desc(), orders.c.id.desc())
            .limit(limit)
        ).all()
    if not rows:
        return {"total_orders": 0, "usual_single_dish": None, "recent_dishes": [], "recent_venues": []}

    usual_single = None
    first_items = rows[0].get("items", [])
    if len(first_items) == 1:
        usual_single = (first_items[0]["id"], first_items[0]["quantity"])

    recent_dishes = []
    seen_dishes = set()
    recent_venues = []
    seen_venues = set()
    for order in rows:
        venue = order.get("restaurant")
        if venue and venue not in seen_venues:
            seen_venues.add(venue)
            recent_venues.append(venue)
        for item in order.get("items", []):
            dish_id = item.get("id")
            if dish_id and dish_id not in seen_dishes:
                seen_dishes.add(dish_id)
                recent_dishes.append({"id": dish_id, "name": item.get("name"), "quantity": item.get("quantity")})
    return {
        "total_orders": len(rows),
        "usual_single_dish": usual_single,
        "recent_dishes": recent_dishes,
        "recent_venues": recent_venues,
    }


@dataclass
class TurnResolution:
    kind: str  # new_order | add_dish | quantity_edit | swap | constraint_update | ambiguous | clarify
    prefs: dict = field(default_factory=dict)
    keep_cart: bool = False
    invalidate_approval: bool = True
    clarify_message: str | None = None


_PRONOUN_EDIT = re.compile(
    r"^(?:make it|make that|set it to|change it to|one more|another one|same|more of it|swap it)\b"
)
_ADD_VERB = re.compile(r"\b(?:add|also|plus|with a)\b")
_SEARCH_VERB = re.compile(
    r"\b(?:order|find|get me|want|craving|show me|give me|looking for|something|switch to|recommend|suggest|recommendations|suggestions)\b"
)


def resolve_turn_context(text, change, conversation, has_cart=False, *, answering=False, additive=False):
    """Resolve turn intent, safety carryover, ambiguous pronouns, and stale-state resets."""
    normalized = " ".join(text.casefold().strip(" .!?").split())
    old_prefs = dict(conversation.get("prefs", {}))
    selected = conversation.get("selected")
    safety = {k: old_prefs[k] for k in _SAFETY_PREF_KEYS if k in old_prefs}

    def merge_safety(target):
        target["avoid"] = sorted(set(old_prefs.get("avoid", [])) | set(change.get("avoid", [])))
        for flag in ("veg", "jain"):
            target[flag] = bool(old_prefs.get(flag, False) or change.get(flag, False))
        return target

    swap = bool(re.search(r"\b(swap|replace)\b", normalized)
                or (selected and re.search(r"\b(less spicy|milder)\b", normalized)))

    # 1. Ambiguous pronoun / referential turn without active dish or cart
    if _PRONOUN_EDIT.search(normalized) and not selected and not has_cart:
        return TurnResolution(
            kind="ambiguous",
            prefs=old_prefs,
            invalidate_approval=True,
            clarify_message="Which dish do you mean? Search for a dish first.",
        )

    # 2. Quantity edit via pronoun or explicit "one more"
    if selected and re.fullmatch(r"(?:one more|another one|add another)", normalized):
        current_qty = int(old_prefs.get("quantity", 1))
        if current_qty >= 30:
            return TurnResolution("ambiguous", old_prefs, clarify_message="The limit is 30 portions. What quantity would you like?")
        new_qty = current_qty + 1
        updated = merge_safety({**old_prefs, "quantity": new_qty})
        return TurnResolution(kind="quantity_edit", prefs=updated, keep_cart=has_cart)

    if selected and re.match(r"(?:make it|make that|set it to|change it to)\b", normalized):
        if "quantity" not in change:
            return TurnResolution(
                kind="ambiguous",
                prefs=old_prefs,
                clarify_message="What quantity would you like for that dish?",
            )
        updated = merge_safety({**old_prefs, **change})
        return TurnResolution(kind="quantity_edit", prefs=updated, keep_cart=has_cart)

    # 3. Dish swap (requires active selection)
    if swap:
        if not selected:
            return TurnResolution(
                kind="ambiguous",
                prefs=old_prefs,
                clarify_message="Which dish should I replace?",
            )
        updated = merge_safety({**old_prefs, **change})
        if "dish" not in change:
            updated.pop("dish", None)
        if "milder" in normalized or "less spicy" in normalized:
            updated["spicy"] = False
        return TurnResolution(kind="swap", prefs=updated, keep_cart=False)

    # 4. Additive dish request on an existing cart
    if (has_cart and _ADD_VERB.search(normalized)) or additive:
        updated = merge_safety({**(old_prefs if answering else safety), **change})
        for cap in ("budget", "minutes"):
            if cap in old_prefs:
                updated[cap] = min(old_prefs[cap], change.get(cap, old_prefs[cap]))
        return TurnResolution(kind="add_dish", prefs=updated, keep_cart=True)

    # 5. Unrelated new order intent clears stale selection/venue/dish/quantity
    is_new = bool(any(k in change for k in ("dish", "venue", "cuisine")) or _SEARCH_VERB.search(normalized))
    if is_new and not answering:
        updated = merge_safety({**safety, **change})
        return TurnResolution(kind="new_order", prefs=updated, keep_cart=False)

    # 6. Budget / ETA / dietary refinement on active selection or limits
    if change:
        updated = merge_safety({**old_prefs, **change})
        return TurnResolution(kind="constraint_update", prefs=updated, keep_cart=False)

    return TurnResolution(
        kind="clarify",
        prefs=old_prefs,
        clarify_message="Would you like to search for a dish, edit the cart, or preview it?",
    )
