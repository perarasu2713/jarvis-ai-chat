"""Data types for structured desktop actions.

Jarvis never runs free-form shell commands. Every request is turned into one
``Action`` from a fixed catalog (see ``catalog.ACTION_SPECS``), its
parameters are validated, and its risk level decides whether it runs at once,
needs a spoken "yes", or needs a typed "yes" at the keyboard.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional


class Risk(str, Enum):
    SAFE = "safe"  # runs immediately (open app/site, create file, volume...)
    CONFIRM = "confirm"  # asks "Should I ...?" and waits for a spoken yes
    CRITICAL = "critical"  # spoken yes is not enough: typed "yes" required


@dataclass
class Action:
    name: str
    params: Dict[str, Any] = field(default_factory=dict)
    source: str = "rules"  # "rules" or "llm"

    def describe(self) -> str:
        from openjarvis.desktop.catalog import describe_action

        return describe_action(self)


@dataclass
class ActionResult:
    ok: bool
    message: str
    data: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Reply:
    """What the assistant says back after handling one utterance."""

    text: str
    kind: str = "info"  # info | done | error | confirm | stopped | chat | ignored
    action: Optional[Action] = None
    result: Optional[ActionResult] = None


class ActionError(Exception):
    """Raised for invalid parameters or a request the policy refuses."""
