"""The loop cap: how many times one turn may go back to ``decidir``.

``MAX_ITERATIONS`` lives here because it is a guardrail value, not a shape of the
graph: the model stage enforces it (a turn that already spent its budget degrades to a
handoff) and :mod:`agent_kit.agent.graph` reads it to route a failed verification to
``responder`` instead of retrying forever.
"""

from __future__ import annotations

#: How many times the loop may go back to ``decidir`` after a failed verification.
MAX_ITERATIONS = 4

__all__ = ["MAX_ITERATIONS"]
