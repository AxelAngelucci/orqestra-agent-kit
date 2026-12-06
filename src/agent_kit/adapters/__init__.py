"""Concrete adapters: one package per port, one module per backend.

Adapters only import ``agent_kit.domain``, ``agent_kit.ports`` and
``agent_kit.config``; they never import each other.
"""

from __future__ import annotations
