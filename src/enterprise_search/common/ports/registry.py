"""Creates implementations by kind and name, so a new extractor or adapter is one registration."""
from collections.abc import Callable
from typing import Any


class Registry:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str], Callable[..., Any]] = {}

    def register(self, kind: str, name: str, factory: Callable[..., Any], *, replace: bool = False) -> None:
        if (kind, name) in self._items and not replace:
            raise ValueError(f"{kind} {name!r} is already registered")
        self._items[(kind, name)] = factory

    def create(self, kind: str, name: str, **kw: Any) -> Any:
        try:
            factory = self._items[(kind, name)]
        except KeyError:
            raise KeyError(f"unknown {kind} {name!r}; known: {self.names(kind)}") from None
        return factory(**kw)

    def names(self, kind: str) -> list[str]:
        return sorted(n for k, n in self._items if k == kind)
