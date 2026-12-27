"""Lightweight in-memory catalog retrieval for fuzzy and synonym dish queries."""
from difflib import SequenceMatcher
import re

_STOPWORDS = {"a", "an", "the", "and", "or", "with", "of", "in", "for", "style", "special"}

_SYNONYMS = {
    "cold": {"iced", "chilled", "lime", "soda", "cola", "lassi", "shake", "juice", "buttermilk"},
    "drink": {"coffee", "tea", "chai", "lassi", "juice", "soda", "cola", "shake", "buttermilk", "mojito", "cooler"},
    "beverage": {"coffee", "tea", "chai", "lassi", "juice", "soda", "cola", "shake", "buttermilk"},
    "sweet": {"jamun", "halwa", "kheer", "cake", "ice", "brownie", "payasam", "barfi", "ladoo", "gulab"},
    "dessert": {"jamun", "halwa", "kheer", "cake", "ice", "brownie", "payasam", "barfi", "ladoo", "gulab"},
    "curry": {"masala", "gravy", "korma", "makhani", "kadai", "tikka", "butter"},
    "spicy": {"chili", "chilli", "masala", "pepper", "schezwan", "tandoori", "kolhapuri"},
}


def _tokens(text):
    return [w for w in re.findall(r"[a-z0-9]+", text.casefold()) if w not in _STOPWORDS]


def score_dish(query, dish_name, venue_name=""):
    """Score how well a dish matches a query via tokens, culinary synonyms, and fuzzy typos."""
    q_tokens = _tokens(query)
    if not q_tokens:
        return 0.0
    d_tokens = _tokens(dish_name)
    v_tokens = _tokens(venue_name)
    if not d_tokens:
        return 0.0

    d_set = set(d_tokens)
    all_set = d_set | set(v_tokens)
    matched = 0.0
    for token in q_tokens:
        if token in d_set:
            matched += 1.0
        elif any(syn in d_set for syn in _SYNONYMS.get(token, ())):
            matched += 0.85
        elif any(SequenceMatcher(None, token, cand).ratio() >= 0.82 for cand in d_tokens if len(cand) >= 4):
            matched += 0.8
        elif token in all_set:
            matched += 0.3

    token_score = matched / len(q_tokens)
    phrase_ratio = SequenceMatcher(None, " ".join(q_tokens), " ".join(d_tokens)).ratio()
    return max(token_score, phrase_ratio if phrase_ratio >= 0.78 else 0.0)


def retrieve_matches(query, candidates, threshold=0.65):
    """Return candidates meeting the relevance threshold, ordered by relevance then ETA and price."""
    scored = []
    for row, venue_name in candidates:
        score = score_dish(query, row["name"], venue_name)
        if score >= threshold:
            scored.append((score, row, venue_name))
    scored.sort(key=lambda item: (-round(item[0], 2), item[1]["eta"], item[1]["price"], item[1]["id"]))
    return [(row, venue_name) for _, row, venue_name in scored]
