"""Standalone Roman Hindi + English (Hinglish) normalization preserving original text.

Translates unambiguous ordering, quantity, exclusion, budget, ETA, and explicit
consent/decline phrases while never converting ambiguous agreement into checkout consent.
"""
from dataclasses import dataclass, field
import re

_PHRASE_RULES = [
    # Explicit polite consent / decline (never map ambiguous "theek hai", "achha", "ok", "hmm")
    (r"(?:haan\s*ji|han\s*ji|haanji|hanji)", "haan", "consent"),
    (r"(?:mat karo|rehne do|rahne do|nahi chahiye order|order mat karo)", "no thanks", "decline"),
    (r"(?:order cancel kar(?:o| do)|cancel kar(?:o| do))", "cancel order", "cancel"),
    # Quantity adjustments
    (r"(?:do|2) kar do|(?:do|2) karo|do plate", "make it two", "quantity"),
    (r"(?:ek|1) kar do|(?:ek|1) karo|ek plate", "make it one", "quantity"),
    (r"(?:teen|3) kar do|(?:teen|3) karo|teen plate", "make it three", "quantity"),
    (r"(?:chaar|char|4) kar do|(?:chaar|char|4) karo|char plate", "make it four", "quantity"),
    # Spice & diet descriptors
    (r"kam (?:teekha|tikha|mirch|mirchi)", "less spicy", "spice"),
    (r"teekha|tikha|teekhi|chatpata|masaledar", "spicy", "spice"),
    (r"shuddh shakahari|shakahari|shaakahari", "vegetarian", "diet"),
    # Allergens & exclusions
    (r"moongfali|mungfali|moongphali|singdana", "peanut", "allergen"),
    (r"doodh|dudh", "milk", "allergen"),
    (r"anda|ande|anday", "egg", "allergen"),
    (r"kaju|badam|pista|akhrot", "tree nut", "allergen"),
    (r"(peanuts?|milk|egg|dairy|gluten|soy|tree nuts?|nuts?) (?:ke bina|nahi(?: chahiye)?|mat dalna|hata do)", r"no \1", "exclusion"),
    (r"(?:bina|bagair) (peanuts?|milk|egg|dairy|gluten|soy|tree nuts?|nuts?)", r"without \1", "exclusion"),
    (r"bina", "without", "exclusion"),
    # Budget & ETA
    (r"(\d+) (?:rupaye |rupees |rs\.? )?(?:ke andar|ke neeche|ke niche|se kam|tak)", r"under \1", "budget"),
    (r"budget (\d+) (?:ka|tak)", r"budget \1", "budget"),
    (r"(\d+) (?:minute|minutes|minut|mins?) (?:mein|me|ke andar)", r"\1 minutes", "eta"),
    # Ordering verbs & fillers
    (r"(?:order kar(?:o| do)|mangwa do|manga do|mangao|dila do|bhejo)", "order", "verb"),
]

_AMBIGUOUS_AGREEMENTS = frozenset({
    "ok", "okay", "achha", "accha", "theek hai", "thik hai", "sahi hai",
    "chalo", "hmm", "hmmm", "dekhte hain", "shayad", "shayed", "maybe", "haan shayad",
})


@dataclass(frozen=True)
class NormalizationResult:
    original: str
    normalized: str
    applied: list[str] = field(default_factory=list)


def normalize_hinglish(text):
    """Normalize Hinglish phrases while preserving the original input string untouched."""
    original = text
    current = text.casefold()
    # "do plate rice" starts a selection. Only a standalone adjustment edits the cart.
    current = re.sub(r"^(ek|do|teen|char|chaar) plate (?=\w)",
                     lambda m: "order " + {"ek": "1", "do": "2", "teen": "3",
                                            "char": "4", "chaar": "4"}[m[1]] + " ", current)
    applied = []
    # Do not rewrite standalone ambiguous agreements into affirmative consent.
    if current.strip(" .!?") in _AMBIGUOUS_AGREEMENTS:
        return NormalizationResult(original=original, normalized=current, applied=[])
    for pattern, replacement, tag in _PHRASE_RULES:
        updated = re.sub(r"\b(?:" + pattern + r")\b", replacement, current)
        if updated != current:
            applied.append(tag)
            current = updated
    return NormalizationResult(original=original, normalized=current, applied=applied)


def normalize(text):
    """Return only the normalized string for intent parsing."""
    return normalize_hinglish(text).normalized
