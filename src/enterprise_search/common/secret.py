"""A wrapper that never reveals its value through str, repr, format, JSON or pickling."""
from typing import Any

REDACTED = "***REDACTED***"

# Every Secret value is registered so the log scrubber can remove it from any text, even when a caller
# interpolated the raw value by mistake.
_known_values: set[str] = set()


def known_secret_values() -> frozenset[str]:
    return frozenset(_known_values)


def forget_secret_values() -> None:
    """Test helper."""
    _known_values.clear()


class Secret:
    __slots__ = ("_v",)

    def __init__(self, value: str) -> None:
        object.__setattr__(self, "_v", value)
        if value:
            _known_values.add(value)

    def reveal(self) -> str:
        """Return the raw value. Call only where the value is used, never to log it."""
        v: str = object.__getattribute__(self, "_v")
        return v

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("Secret is immutable")

    def __str__(self) -> str:
        return REDACTED

    __repr__ = __str__

    def __format__(self, spec: str) -> str:
        return REDACTED

    def __reduce__(self) -> Any:
        raise TypeError("Secret cannot be pickled")

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Secret) and self.reveal() == other.reveal()

    def __hash__(self) -> int:
        return hash(("Secret", self.reveal()))

    def __bool__(self) -> bool:
        return bool(self.reveal())
