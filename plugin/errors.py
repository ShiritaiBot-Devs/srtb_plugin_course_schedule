"""Expected failures that carry a catalog key instead of text."""

from __future__ import annotations

from typing import Any, Callable

Translate = Callable[..., str]


class UserError(ValueError):
    """A failure the user should see, as a catalog key plus parameters.

    The pure modules raise it without knowing the chat language; the service
    turns it into text with ``render(t)`` at the point where it replies.
    """

    def __init__(self, key: str, /, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params

    def render(self, t: Translate) -> str:
        params = {
            name: value.render(t) if isinstance(value, UserError) else value
            for name, value in self.params.items()
        }
        return t(self.key, **params)
