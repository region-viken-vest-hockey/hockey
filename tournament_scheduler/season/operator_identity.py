"""Who made a change, in a form that may be stored in the public repository."""

from __future__ import annotations

import os
import re
from typing import Any, Mapping

DEFAULT_OPERATOR = "operator"
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_GUEST_SLOT_PEOPLE = frozenset({"reserved_by", "filled_by", "released_by"})


def public_identity(identity: str) -> str:
    """A user name is kept; an email address becomes the neutral operator name."""

    return DEFAULT_OPERATOR if "@" in identity else identity


def without_addresses(text: str) -> str:
    """Replace every email address in *text* with the operator name; web links are left as they are."""

    return text if "@" not in text or "://" in text else _ADDRESS.sub(DEFAULT_OPERATOR, text)


def operator_identity(actor: str | None) -> str:
    """The named *actor*, or the operator this process runs as."""

    names = (actor, os.environ.get("RVV_OPERATOR"), os.environ.get("USER"), os.environ.get("USERNAME"))
    return public_identity(next((name for name in names if name), DEFAULT_OPERATOR))


def public_guest_slot(record: Mapping[str, Any]) -> dict[str, Any]:
    """Copy a guest reservation without the address of whoever reserved, filled or released it."""

    return {
        key: public_identity(value) if key in _GUEST_SLOT_PEOPLE and isinstance(value, str) else value
        for key, value in record.items()
    }


__all__ = ["DEFAULT_OPERATOR", "operator_identity", "public_guest_slot", "public_identity", "without_addresses"]
