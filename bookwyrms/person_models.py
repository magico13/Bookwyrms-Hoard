"""
Models for people who borrow books.

Every name entered at checkout is remembered so the kiosk can offer a
touch-friendly pick list instead of forcing keyboard entry every time.
"""

from dataclasses import dataclass
from typing import Any, Dict, Optional


def person_key(name: str) -> str:
    """Normalize a person's name for de-duplication.

    Whitespace is collapsed and casing is ignored so "  John Smith " and
    "john smith" resolve to the same borrower. Returns an empty string for
    blank input.
    """
    return " ".join(name.split()).casefold()


@dataclass
class Person:
    """A known borrower, with lightweight usage history."""

    name: str
    checkout_count: int = 0
    first_used_at: Optional[str] = None
    last_used_at: Optional[str] = None

    @property
    def key(self) -> str:
        """Case/whitespace-insensitive identity key for this person."""
        return person_key(self.name)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for API payloads."""
        return {
            "name": self.name,
            "key": self.key,
            "checkout_count": self.checkout_count,
            "first_used_at": self.first_used_at,
            "last_used_at": self.last_used_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Person":
        """Create from dictionary."""
        return cls(
            name=data["name"],
            checkout_count=data.get("checkout_count", 0),
            first_used_at=data.get("first_used_at"),
            last_used_at=data.get("last_used_at"),
        )