"""Short Norwegian reasons for cancelled tournaments on the public pages.

The recorded reason is an operator's note and is often long, internal or in English. The
public page shows one of a few fixed texts instead. A note that no rule recognises gives no
text, so the page then only says that the tournament is cancelled.
"""

from __future__ import annotations

import re

# The first match wins, so a note about an open question is never shown as a final reason.
_RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), text)
    for pattern, text in (
        (r"\bpending\b|\bavventer\b|\bventer på\b", "Venter på avklaring"),
        (r"team_retirement|\bretir(?:ing|ed|ement)\b|\btrukket\b|\btrekker\b", "Et lag har trukket seg"),
        (r"\bvinterferie\b", "Vinterferie"),
        (r"\bsperret helg\b", "Ingen turneringer denne helgen"),
        (r"\bno confirmed booking\b|\blost ice\b|\bikke istid\b|\bmangler istid\b", "Ingen bekreftet istid"),
        (r"\bunavailable\b|\bcannot field\b|\bkan ikke stille\b", "Et lag kan ikke spille denne helgen"),
    )
)


def public_cancellation_reason(recorded: str | None) -> str:
    """Return the public text for a *recorded* reason, or an empty string."""
    for pattern, text in _RULES:
        if pattern.search(recorded or ""):
            return text
    return ""
