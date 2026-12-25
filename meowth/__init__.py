"""Meowth: a rules-based index-fund trading agent with hard limits enforced in code."""

__version__ = "2.14.0"

from . import cli as _cli  # noqa: E402  (needs __version__ defined first)

# 1.2.0: every chat system prompt carries the reply-style rule (standing disclaimers once per conversation).
_cli.install_reply_style()

__all__ = ["__version__"]
