# 08 · Interface plan

**Planned.** The [existing demo](../twiggy/web/genie.html) supports a synthetic Bengaluru profile, a streamed chat and a cart. The polished interface should expose provider errors, expired approvals and changed totals without requiring a developer console.

Test mobile, tablet and desktop layouts with keyboard navigation and long dish names. Reserve space for images and totals, add skeletons and empty states, and respect reduced-motion preferences. Use optimistic updates only on reversible edits and restore the previous view after a rejected mutation. Keep order placement server-confirmed.

The walkthrough should demonstrate a quantity edit, a rejected allergy conflict and a new preview. Record keyboard focus and layout shift checks at each viewport.
