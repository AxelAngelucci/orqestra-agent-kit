"""``build_guardrail_pipeline``: which guardrail runs at which stage, in which order.

One function so the wiring has exactly one home: the service builds the pipeline with it
and ``docs/guardrails.md`` documents the table this file returns. The order inside a
stage matters — the cheapest and most decisive rule goes first:

``inbound``
    1. ``webhook_authenticity`` — registered by each channel gateway (it runs before a
       message exists, so the inbound stage here starts with the parsed batch);
    2. ``blocked_contacts`` — a blocked customer never gets an answer;
    3. ``human_in_control`` — a person owns the conversation;
    4. ``rate_limit`` — the customer already received too many replies;
    5. ``availability`` — the agent may not answer at this hour;
    6. ``abuse`` / ``off_topic`` — the text needs a person;
    7. ``erp_availability`` — the business has no ERP to answer the question.
``model``
    ``model_resilience`` (loop cap, daily budget, failed call).
``tool``
    ``tool_permissions`` (the policy of ``config/permissions.yaml``).
``outbound``
    ``honesty`` (a reply that denies being an assistant is rewritten), then
    ``reply_length`` (the channel limit).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from agent_kit.agent.permissions import PermissionPolicy
from agent_kit.agent.tools import ToolRegistry
from agent_kit.guardrails.content.abuse import Abuse
from agent_kit.guardrails.content.model_review import ModelReview
from agent_kit.guardrails.content.off_topic import OffTopic
from agent_kit.guardrails.content.prompt_injection import PromptInjection
from agent_kit.guardrails.inbound.availability import Availability
from agent_kit.guardrails.inbound.blocked_contacts import BlockedContacts
from agent_kit.guardrails.inbound.human_in_control import HumanInControl
from agent_kit.guardrails.inbound.rate_limit import RateLimit
from agent_kit.guardrails.loader import GuardrailsConfig
from agent_kit.guardrails.model.resilience import ModelResilience
from agent_kit.guardrails.outbound.honesty import Honesty
from agent_kit.guardrails.outbound.length import ReplyLength
from agent_kit.guardrails.outbound.prices_from_erp import PricesFromErp
from agent_kit.guardrails.registry import GuardrailPipeline
from agent_kit.guardrails.tool.erp_availability import ErpAvailability
from agent_kit.guardrails.tool.permissions import ToolPermissions
from agent_kit.ports.audit import AuditLog
from agent_kit.ports.store import ConversationStore


def build_guardrail_pipeline(
    *,
    audit: AuditLog,
    store: ConversationStore,
    config: GuardrailsConfig,
    tools: ToolRegistry | None = None,
    policy: PermissionPolicy | None = None,
    availability: Availability | None = None,
    model_reviewer: Callable[[str], Awaitable[bool | None]] | None = None,
) -> GuardrailPipeline:
    """Register every guardrail that does not need a running turn.

    ``tools`` and ``policy`` add the ``tool_permissions`` guardrail; without them the
    tool stage stays empty (a bare pipeline for tests and for the gateway).
    ``availability`` lets the caller keep the instance (``handle_job`` asks it whether a
    scheduled job may be sent right now). ``model_reviewer`` registers the optional
    model-based content check, and only when ``model_review_enabled`` is true.
    The webhook authenticity guardrail is registered per channel gateway, because only a
    gateway holds a verifier; the model resilience guardrail is added here so the model
    stage is complete, and :class:`~agent_kit.guardrails.model.resilience.DeciderGuard`
    is the object that runs it.
    """
    pipeline = GuardrailPipeline(audit)

    pipeline.register("inbound", BlockedContacts(config.blocked_contacts))
    pipeline.register("inbound", HumanInControl())
    pipeline.register(
        "inbound",
        RateLimit(
            store=store,
            audit=audit,
            max_replies_per_customer_per_day=config.max_replies_per_customer_per_day,
            max_replies_per_conversation=config.max_replies_per_conversation,
        ),
    )
    pipeline.register("inbound", availability or Availability())
    pipeline.register("inbound", Abuse(config.abuse_keywords))
    pipeline.register("inbound", OffTopic(config.off_topic_keywords))
    if config.model_review_enabled and model_reviewer is not None:
        pipeline.register(
            "inbound",
            ModelReview(model_reviewer, timeout_seconds=config.llm_timeout_seconds),
        )
    pipeline.register("inbound", PromptInjection(config.prompt_injection_patterns))
    pipeline.register("inbound", ErpAvailability(config.erp_request_keywords))

    pipeline.register(
        "model",
        ModelResilience(max_calls_per_day=config.max_model_calls_per_day),
    )

    if tools is not None and policy is not None:
        pipeline.register("tool", ToolPermissions(tools, policy))

    pipeline.register("outbound", Honesty(config.honesty_denial_phrases))
    pipeline.register("outbound", PricesFromErp(config.prices_need_confirmation_phrase))
    pipeline.register("outbound", ReplyLength(config.max_reply_chars))
    return pipeline


__all__ = ["build_guardrail_pipeline"]
