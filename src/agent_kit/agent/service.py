"""``AgentService``: the object the gateway and the worker call.

It owns the graph nodes, the ports, the hooks and the subagents. One call processes
one conversation batch (``handle_batch``), one scheduled job (``handle_job``) or one
human approval (``resume_approval``), and returns everything the caller needs to send
the reply and to audit the run.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command

from agent_kit.agent.decider import (
    ContentReviewer,
    Decider,
    DecisionContext,
    LLMDecider,
    ReplyComposer,
    fallback_reply,
    render_transcript,
)
from agent_kit.agent.graph import NodeResult, build_graph, checkpointer_for
from agent_kit.agent.hooks import Hooks
from agent_kit.agent.permissions import PermissionPolicy
from agent_kit.agent.prompts import PromptLibrary, prompts_dir
from agent_kit.agent.schedule import ScheduleDecision, next_agent_window, utc_now
from agent_kit.agent.skills import Content, SkillLibrary, load_content
from agent_kit.agent.state import Estado
from agent_kit.agent.tools import ToolContext, ToolRegistry, build_tool_registry
from agent_kit.config import Settings
from agent_kit.domain import (
    Approval,
    ApprovalStatus,
    AuditEvent,
    AuditEventType,
    BusinessProfile,
    Contact,
    ConversationRef,
    HandoffSummary,
    InboundMessage,
    InboxStatus,
    JobKind,
    LeadQualification,
    Message,
    OutboundMessage,
    ScheduledJob,
    ToolCallRecord,
    ToolStatus,
)
from agent_kit.domain.business import BusinessHours
from agent_kit.guardrails.base import BLOCK, MODIFY
from agent_kit.guardrails.content.abuse import ABUSE_DETECTED
from agent_kit.guardrails.content.model_review import MODEL_REVIEW_FLAGGED, Reviewer
from agent_kit.guardrails.content.off_topic import OFF_TOPIC_DETECTED
from agent_kit.guardrails.content.prompt_injection import PROMPT_INJECTION_DETECTED
from agent_kit.guardrails.context import GuardrailContext
from agent_kit.guardrails.factory import build_guardrail_pipeline
from agent_kit.guardrails.inbound.availability import AVAILABILITY, Availability
from agent_kit.guardrails.inbound.human_in_control import HUMAN_IN_CONTROL
from agent_kit.guardrails.inbound.rate_limit import RATE_LIMIT_REACHED
from agent_kit.guardrails.loader import GuardrailsConfig, load_guardrails_config
from agent_kit.guardrails.model.resilience import DeciderGuard
from agent_kit.guardrails.outbound.honesty import HONESTY_DENIAL
from agent_kit.guardrails.outbound.prices_from_erp import PRICE_NOT_FROM_ERP
from agent_kit.guardrails.registry import GuardrailOutcome
from agent_kit.guardrails.tool.erp_availability import ERP_UNAVAILABLE
from agent_kit.observability.events import (
    approval_event,
    decision_event,
    error_event,
    handoff_event,
    message_event,
    skip_event,
)
from agent_kit.observability.recorder import (
    AuditRecorder,
    current_recorder,
    reset_recorder,
    use_recorder,
)
from agent_kit.ports import Ports
from agent_kit.subagents.erp_consultant import ERPConsultant
from agent_kit.subagents.follow_up import FollowUpBuilder
from agent_kit.subagents.qualifier import LeadQualifier, Qualifier
from agent_kit.subagents.scheduler import AppointmentScheduler

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class HandleResult:
    """Everything one handler produced: the reply, the handoff and the audit trail."""

    reply: OutboundMessage | None = None
    handoff: HandoffSummary | None = None
    events: list[AuditEvent] = field(default_factory=list)
    status: InboxStatus = InboxStatus.PENDING


#: How the availability guardrail asks the service to hold a batch.
ScheduleMode = Literal["handoff", "silent"]

#: What the team reads in the private note of a guardrail handoff, per reason.
_GUARDRAIL_NOTES: dict[str, str] = {
    RATE_LIMIT_REACHED: "el cliente alcanzó el límite de respuestas del agente",
    ABUSE_DETECTED: "el cliente usó lenguaje abusivo o amenazas",
    OFF_TOPIC_DETECTED: "el cliente preguntó por un tema que el negocio no asesora",
    PROMPT_INJECTION_DETECTED: "el mensaje intentó cambiar las instrucciones del agente",
    MODEL_REVIEW_FLAGGED: "el mensaje parece abusivo, fuera de tema o una manipulación",
    ERP_UNAVAILABLE: "el cliente pidió stock, precios, pedidos o saldos y no hay ERP conectado",
    PRICE_NOT_FROM_ERP: "el agente repitió un precio que no vino del ERP",
    HONESTY_DENIAL: "el agente no pudo responder sin negar que es un asistente digital",
    HUMAN_IN_CONTROL: "una persona del equipo tiene la conversación abierta",
}


class AgentService:
    """Runs the agent loop for one conversation at a time."""

    def __init__(
        self,
        *,
        settings: Settings,
        ports: Ports,
        content: Content,
        tools: ToolRegistry,
        policy: PermissionPolicy,
        decider: Decider,
        qualifier: LeadQualifier,
        appointment_scheduler: AppointmentScheduler,
        erp_consultant: ERPConsultant,
        follow_up: FollowUpBuilder,
        checkpointer: BaseCheckpointSaver[Any] | None = None,
        clock: Callable[[], datetime] | None = None,
        guardrails: GuardrailsConfig | None = None,
        model_reviewer: Reviewer | None = None,
    ) -> None:
        self.settings = settings
        self.ports = ports
        self.business = content.business
        self.skills = content.skills
        self.prompts = content.prompts
        self.tools = tools
        self.policy = policy
        self.qualifier = qualifier
        self.appointment_scheduler = appointment_scheduler
        self.erp_consultant = erp_consultant
        self.follow_up = follow_up
        #: The availability schedule reads the time from here (tests inject one).
        self._clock: Callable[[], datetime] = clock or utc_now
        self.recorder = AuditRecorder(ports.audit)
        self.hooks = Hooks(tools=tools, policy=policy)
        # --- guardrails (S11): one pipeline, four stages -------------------
        self.guardrail_config = guardrails or GuardrailsConfig()
        #: The availability rule, kept here so ``handle_job`` asks the same instance.
        self.availability = Availability()
        self.guardrails = build_guardrail_pipeline(
            audit=ports.audit,
            store=ports.store,
            config=self.guardrail_config,
            tools=tools,
            policy=policy,
            availability=self.availability,
            model_reviewer=model_reviewer,
        )
        self.model_guard = DeciderGuard(
            decider, pipeline=self.guardrails, config=self.guardrail_config, clock=self._clock
        )
        self.decider: Decider = self.model_guard
        self.composer: ReplyComposer | None = (
            self.model_guard if isinstance(decider, ReplyComposer) else None
        )
        self.graph = build_graph(self, checkpointer=checkpointer or checkpointer_for(settings))

    # --- public API -------------------------------------------------------

    def register_mcp_tools(self, server: str, tools: Sequence[BaseTool]) -> list[str]:
        """Register an MCP server's tools as ``<server>__<tool>``."""
        return self.tools.register_langchain_tools(server, tools)

    def handoff_phrase(self, *, rng: random.Random | None = None) -> str:
        """The natural phrase the customer reads when the handoff starts.

        Picks one of the business ``handoff_phrases`` so the agent does not repeat
        the same line every time, and falls back to ``handoff_message`` when the
        profile lists none. ``rng`` is injectable so tests can pin the choice.
        """
        phrases = self.business.handoff_phrases
        if not phrases:
            return str(self.business.extra.get("handoff_message") or "")
        return (rng or random.Random()).choice(phrases)

    async def handle_batch(
        self,
        conversation: ConversationRef,
        messages: Sequence[InboundMessage],
    ) -> HandleResult:
        """Process one debounced batch of inbound messages for ``conversation``.

        The batch is stored first, then the ``inbound`` guardrails decide: they may
        permit it (the six-node graph runs), ``block`` it (a blocked contact or a human
        who owns the conversation: nothing is sent) or ``handoff`` it (availability,
        rate limit, abuse, off topic, missing ERP: the team gets the conversation).
        """
        recorder = self.recorder.child()
        token = use_recorder(recorder)
        try:
            now = self._clock()
            self.model_guard.start_turn()
            await self.ports.store.upsert(conversation)
            for message in messages:
                await recorder.record(message_event(conversation, message, direction="in"))
            if messages:
                await self.ports.store.append_history(conversation, list(messages))

            stored = await self.ports.store.get(conversation)
            history: list[Message] = list(stored.history) if stored is not None else list(messages)
            status = stored.status if stored is not None else InboxStatus.PENDING
            inbound = await self.guardrails.run(
                "inbound",
                self._guardrail_context(
                    conversation,
                    now=now,
                    messages=messages,
                    history=history,
                    status=status,
                ),
            )
            if inbound.stopped:
                return await self._apply_inbound_stop(
                    conversation, messages, inbound, now, recorder, status
                )

            final = await self.graph.ainvoke(
                _initial_state(conversation, history),
                config={"configurable": {"thread_id": conversation.key}},
            )
            return await self._finish(conversation, final, recorder)
        finally:
            reset_recorder(token)

    async def handle_job(self, job: ScheduledJob) -> HandleResult:
        """Run one scheduled follow-up or reminder.

        A job that comes due while the agent is off is not sent: it is scheduled
        again for the next opening of the agent window.
        """
        recorder = self.recorder.child()
        token = use_recorder(recorder)
        try:
            conversation = job.conversation
            stored = await self.ports.store.upsert(conversation)
            now = self._clock()
            self.model_guard.start_turn()
            decision = self.availability.schedule(
                self._guardrail_context(conversation, now=now, status=stored.status)
            )
            if decision.action != "answer":
                return await self._defer_job(job, stored.status, decision, now, recorder)
            if job.kind is JobKind.FOLLOW_UP:
                scheduled_at = _scheduled_at(job)
                if _customer_replied_after(stored.history, scheduled_at):
                    await recorder.record(
                        skip_event(
                            conversation,
                            what="follow_up",
                            reason="customer_replied",
                            job_id=job.id,
                        )
                    )
                    return HandleResult(events=list(recorder.events), status=stored.status)
                contact = await self.ports.crm.find_contact(conversation.customer_id)
                outcome = await self.follow_up.run(job, contact=contact)
                if outcome.message is None:
                    await recorder.record(
                        skip_event(
                            conversation,
                            what="follow_up",
                            reason="no_template",
                            job_id=job.id,
                        )
                    )
                    return HandleResult(events=list(recorder.events), status=stored.status)
                return await self._deliver(conversation, outcome.message, recorder)

            text = job.payload.get("text")
            if not isinstance(text, str) or not text.strip():
                await recorder.record(
                    error_event(
                        conversation,
                        f"reminder job {job.id} carries no text",
                        where="handle_job",
                        code="reminder_missing_text",
                    )
                )
                return HandleResult(events=list(recorder.events), status=stored.status)
            return await self._deliver(conversation, text, recorder)
        finally:
            reset_recorder(token)

    async def resume_approval(self, approval_id: str) -> HandleResult:
        """Continue a conversation after a human approved or rejected a tool call.

        Raises:
            LookupError: when the approval id is unknown.
            ValueError: when the approval is still pending.
        """
        recorder = self.recorder.child()
        token = use_recorder(recorder)
        try:
            approval = await self.ports.approvals.get(approval_id)
            if approval is None:
                raise LookupError(f"unknown approval: {approval_id}")
            if approval.status is ApprovalStatus.PENDING:
                raise ValueError(f"approval {approval_id} is still pending")
            conversation = approval.conversation
            self.model_guard.start_turn()
            await recorder.record(approval_event(conversation, approval))

            stored = await self.ports.store.upsert(conversation)
            state: Estado = _initial_state(conversation, list(stored.history))
            state["contact"] = await self.ports.crm.find_contact(conversation.customer_id)

            if approval.status is ApprovalStatus.REJECTED:
                await recorder.record(
                    error_event(
                        conversation,
                        f"approval rejected for {approval.tool}",
                        where="approval",
                        code="approval_rejected",
                    )
                )
                summary = self._approval_handoff(state, approval, outcome="rejected")
                await self._hand_off(state, summary, summary.labels, "approval_rejected")
                return HandleResult(events=list(recorder.events), status=InboxStatus.OPEN)

            record = await self.hooks.execute_approved(
                approval.tool,
                approval.args,
                approval=approval,
                context=ToolContext(conversation=conversation),
                conversation=conversation,
            )
            if record.status is not ToolStatus.OK:
                summary = self._approval_handoff(
                    state, approval, outcome="failed", detail=record.error or ""
                )
                await self._hand_off(state, summary, summary.labels, "approval_failed")
                return HandleResult(events=list(recorder.events), status=InboxStatus.OPEN)

            state["tool_call"] = record
            state["tool_result"] = record.result if isinstance(record.result, dict) else None
            reply_text = ""
            if self.composer is not None:
                reply_text = await self.composer.compose(state, self._context(state))
            reply_text = reply_text.strip() or fallback_reply(self.business)
            if not reply_text:
                return HandleResult(events=list(recorder.events), status=InboxStatus.PENDING)
            return await self._deliver(conversation, reply_text, recorder)
        finally:
            reset_recorder(token)

    # --- graph nodes ------------------------------------------------------

    async def node_contexto(self, state: Estado) -> dict[str, Any]:
        """Load the business profile, the transcript and the CRM contact."""
        conversation = state["conversation"]
        recorder = current_recorder()
        async with recorder.measure(conversation=conversation, node="contexto"):
            stored = await self.ports.store.get(conversation)
            if stored is None:
                stored = await self.ports.store.upsert(conversation)
            messages = list(stored.history)
            contact = await self.ports.crm.find_contact(conversation.customer_id)
            transcript = render_transcript(messages)
            qualification = await self.qualifier.qualify(transcript, self.business)
            skills = self.skills.select(transcript)
        return {
            "messages": messages,
            "contact": contact,
            "business": self.business,
            "skills": skills,
            "qualification": qualification,
        }

    async def node_decidir(self, state: Estado) -> dict[str, Any]:
        """Ask the decider what to do next."""
        conversation = state["conversation"]
        recorder = current_recorder()
        async with recorder.measure(conversation=conversation, node="decidir"):
            decision = await self.decider.decide(state, self._context(state))
            await recorder.record(decision_event(conversation, decision))
        return {
            "decision": decision,
            "reply": decision.reply,
            "iteration": state.get("iteration", 0) + 1,
        }

    async def node_herramienta(self, state: Estado) -> NodeResult:
        """Run the decided tool through the hooks, or hand off.

        The ``tool`` guardrails see the call first (that is where the permission verdict
        is audited); ``hooks.execute`` runs the same rule through ``run_pre`` and adds
        the effects — the approval request or the blocked record — so a refusal still
        reaches ``persona`` exactly as it did before the guardrails package existed.
        """
        conversation = state["conversation"]
        decision = state.get("decision")
        tool = (decision.tool if decision is not None else None) or ""
        args: dict[str, Any] = dict(decision.tool_args or {}) if decision is not None else {}
        recorder = current_recorder()
        async with recorder.measure(conversation=conversation, node="herramienta"):
            await self.guardrails.run(
                "tool",
                replace(
                    self._guardrail_context(conversation, now=self._clock()),
                    tool=tool,
                    tool_args=args,
                ),
            )
            record = await self.hooks.execute(
                tool,
                args,
                context=ToolContext(conversation=conversation, now=datetime.now(UTC)),
                conversation=conversation,
            )
            if record.status is ToolStatus.NEEDS_APPROVAL:
                approval = Approval(id=uuid4().hex, conversation=conversation, tool=tool, args=args)
                await self.ports.approvals.create(approval)
                await recorder.record(approval_event(conversation, approval))
                return _handoff_command(
                    record,
                    self._handoff_summary(state, reason="approval", detail=record.error or ""),
                )
            if record.status is ToolStatus.BLOCKED:
                await recorder.record(
                    error_event(
                        conversation,
                        record.error or f"{tool} is not permitted",
                        where="herramienta",
                        code="tool_blocked",
                    )
                )
                return _handoff_command(
                    record,
                    self._handoff_summary(state, reason="blocked", detail=record.error or ""),
                )
        return {
            "tool_call": record,
            "tool_result": record.result if record.status is ToolStatus.OK else None,
            "verification": None,
        }

    async def node_verificar(self, state: Estado) -> dict[str, Any]:
        """Check that the tool returned a usable result of the expected shape."""
        conversation = state["conversation"]
        record = state.get("tool_call")
        result = state.get("tool_result")
        recorder = current_recorder()
        async with recorder.measure(conversation=conversation, node="verificar"):
            if record is None:
                verification: dict[str, Any] = {
                    "status": "reintentar",
                    "reason": "no tool call to verify",
                }
            elif record.status is not ToolStatus.OK:
                verification = {
                    "status": "reintentar",
                    "reason": record.error or f"{record.tool} did not succeed",
                }
            else:
                verification = self._verify_result(record.tool, result)
                if verification["status"] != "ok":
                    await recorder.record(
                        error_event(
                            conversation,
                            str(verification["reason"]),
                            where="verificar",
                            code="invalid_tool_result",
                        )
                    )
        return {"verification": verification}

    async def node_responder(self, state: Estado) -> dict[str, Any]:
        """Write the reply the customer will read."""
        conversation = state["conversation"]
        recorder = current_recorder()
        async with recorder.measure(conversation=conversation, node="responder"):
            reply = self._drafted_reply(state)
            if reply is None and self.composer is not None:
                reply = (await self.composer.compose(state, self._context(state))).strip() or None
            if reply is None:
                reply = fallback_reply(self.business) or None
        return {"reply": reply}

    async def node_persona(self, state: Estado) -> dict[str, Any]:
        """Hand the conversation to a human and audit it.

        The customer reads the text the decision already wrote when there is one (the
        model guard degrades to a handoff with the business ``fallback_reply``), and the
        business handoff phrase otherwise.
        """
        conversation = state["conversation"]
        recorder = current_recorder()
        async with recorder.measure(conversation=conversation, node="persona"):
            summary = state.get("handoff") or self._handoff_summary(state, reason="requested")
            reason = summary.labels[1] if len(summary.labels) > 1 else "requested"
            await self._hand_off(state, summary, summary.labels, reason)
            reply = state.get("reply") or self.handoff_phrase()
        return {"handoff": summary, "reply": reply or None}

    async def _hand_off(
        self,
        state: Estado,
        summary: HandoffSummary,
        labels: Sequence[str],
        reason: str,
    ) -> None:
        """Apply every S7 handoff effect, shared by ``persona`` and approval resumes.

        Store and inbox go ``OPEN``, the inbox gets a private note, the labels and a
        human notification, the notifier and the CRM are told, and a ``handoff`` audit
        event records why it happened.
        """
        conversation = state["conversation"]
        note = self._handoff_note(summary, reason)
        await self.ports.store.set_status(conversation, InboxStatus.OPEN)
        inbox = self.ports.inbox
        if inbox is not None:
            await inbox.set_status(conversation, InboxStatus.OPEN)
            await inbox.add_private_note(conversation, note)
            await inbox.add_labels(conversation, labels)
            await inbox.notify_human(conversation, summary)
        await self.ports.notifier.notify(self._human_recipient(), note)
        await self._record_handoff_in_crm(state, note)
        await current_recorder().record(handoff_event(conversation, summary))

    async def _hold_for_the_team(
        self,
        conversation: ConversationRef,
        messages: Sequence[InboundMessage],
        mode: ScheduleMode,
        reason: str,
        now: datetime,
        recorder: AuditRecorder,
    ) -> HandleResult:
        """Apply a non-answer availability decision to one inbound batch.

        ``handoff`` sends the business ``away_message`` (when set) and runs the shared
        handoff effects with the ``horario-equipo`` label; ``silent`` records the batch
        and leaves the conversation pending for the team. The graph never runs.
        """
        hours = self.business.business_hours()
        note = _availability_note(hours, now)
        await recorder.record(
            skip_event(
                conversation,
                what="team_hours",
                reason=reason,
                mode=mode,
                count=len(messages),
            )
        )

        if mode == "silent":
            await recorder.record(
                AuditEvent(
                    id=uuid4().hex,
                    conversation=conversation,
                    type=AuditEventType.MESSAGE,
                    data={
                        "skipped": "team_hours",
                        "mode": "silent",
                        "count": len(messages),
                        "reason": reason,
                        "hours": hours.describe(),
                    },
                )
            )
            await self.ports.store.set_status(conversation, InboxStatus.PENDING)
            return HandleResult(events=list(recorder.events), status=InboxStatus.PENDING)

        reply: OutboundMessage | None = None
        away = self.business.away_message.strip()
        if away:
            away, _ = await self._guarded_reply(conversation, away)
            reply = OutboundMessage(conversation=conversation, text=away)
            await self.ports.store.append_history(conversation, [reply])
            await recorder.record(message_event(conversation, reply, direction="out"))
        summary = self._availability_handoff(conversation, messages, note)
        await self._hand_off(
            _initial_state(conversation, []), summary, summary.labels, "horario del equipo"
        )
        return HandleResult(
            reply=reply,
            handoff=summary,
            events=list(recorder.events),
            status=InboxStatus.OPEN,
        )

    async def _apply_inbound_stop(
        self,
        conversation: ConversationRef,
        messages: Sequence[InboundMessage],
        outcome: GuardrailOutcome,
        now: datetime,
        recorder: AuditRecorder,
        status: InboxStatus,
    ) -> HandleResult:
        """Apply an inbound guardrail stop: block the turn or give it to a person."""
        if outcome.guardrail == AVAILABILITY:
            mode: ScheduleMode = "silent" if outcome.action == BLOCK else "handoff"
            return await self._hold_for_the_team(
                conversation, messages, mode, outcome.reason, now, recorder
            )
        if outcome.action == BLOCK:
            # Nothing goes out: the customer is blocked or a human already owns the
            # conversation, so the batch stays in the transcript with its status.
            await self.ports.store.set_status(conversation, status)
            return HandleResult(events=list(recorder.events), status=status)
        return await self._guardrail_handoff(conversation, messages, outcome, recorder)

    async def _guardrail_handoff(
        self,
        conversation: ConversationRef,
        messages: Sequence[InboundMessage],
        outcome: GuardrailOutcome,
        recorder: AuditRecorder,
    ) -> HandleResult:
        """Hand a batch over with the standard handoff, noting why the rule fired."""
        note = _guardrail_note(outcome.reason)
        summary = HandoffSummary(
            who=conversation.customer_id,
            wants=messages[-1].text if messages else "",
            stage_and_score="sin calificar",
            offered=[],
            requested=[note],
            suggested_next_step=str(self.business.extra.get("handoff_next_step") or ""),
            labels=["handoff", outcome.reason],
        )
        reply: OutboundMessage | None = None
        phrase = self.handoff_phrase().strip()
        if phrase:
            text, _ = await self._guarded_reply(conversation, phrase)
            reply = OutboundMessage(conversation=conversation, text=text)
            await self.ports.store.append_history(conversation, [reply])
            await recorder.record(message_event(conversation, reply, direction="out"))
        await self._hand_off(
            _initial_state(conversation, []), summary, summary.labels, outcome.reason
        )
        return HandleResult(
            reply=reply,
            handoff=summary,
            events=list(recorder.events),
            status=InboxStatus.OPEN,
        )

    async def _guarded_reply(
        self,
        conversation: ConversationRef,
        text: str,
        *,
        state: Estado | None = None,
    ) -> tuple[str, GuardrailOutcome | None]:
        """Run the ``outbound`` stage over ``text`` before it is stored or sent.

        Returns the text to use and, when a guardrail forced it, the outcome that says
        the conversation must go to a person instead. The honesty rule gets one more
        draft from the reply composer before it gives up.
        """
        now = self._clock()
        tool_calls: tuple[ToolCallRecord, ...] = ()
        if state is not None:
            tool_call = state.get("tool_call")
            if tool_call is not None:
                tool_calls = (tool_call,)
        context = self._guardrail_context(
            conversation,
            now=now,
            state=state,
            reply=text,
            can_recompose=state is not None and self.composer is not None,
            tool_calls=tool_calls,
        )
        outcome = await self.guardrails.run("outbound", context)
        if (
            outcome.action == MODIFY
            and outcome.reason == HONESTY_DENIAL
            and state is not None
            and self.composer is not None
        ):
            draft = await self.composer.compose(state, self._context(state))
            retry = replace(context, reply=draft, compose_retries=1)
            outcome = await self.guardrails.run("outbound", retry)
            text = draft
        if outcome.modified is not None:
            text = outcome.modified
        if outcome.stopped:
            return text, outcome
        return text, None

    def _guardrail_context(
        self,
        conversation: ConversationRef,
        *,
        now: datetime,
        messages: Sequence[InboundMessage] = (),
        history: Sequence[Message] = (),
        status: InboxStatus = InboxStatus.PENDING,
        reply: str | None = None,
        state: Estado | None = None,
        can_recompose: bool = False,
        tool_calls: Sequence[ToolCallRecord] = (),
    ) -> GuardrailContext:
        """The snapshot of one turn the guardrails judge."""
        return GuardrailContext(
            conversation=conversation,
            now=now,
            messages=messages,
            history=history,
            business=(state.get("business") if state is not None else None) or self.business,
            settings=self.settings,
            status=status,
            reply=reply,
            tool_calls=tool_calls,
            can_recompose=can_recompose,
        )

    async def _defer_job(
        self,
        job: ScheduledJob,
        status: InboxStatus,
        decision: ScheduleDecision,
        now: datetime,
        recorder: AuditRecorder,
    ) -> HandleResult:
        """Send no job while the agent is off: schedule it for the next agent window."""
        target = next_agent_window(self.business, now)
        await self.ports.scheduler.schedule(target, replace(job, due=target))
        await recorder.record(
            skip_event(
                job.conversation,
                what=job.kind.value,
                reason=decision.reason,
                job_id=job.id,
                rescheduled_for=target.isoformat(),
            )
        )
        return HandleResult(events=list(recorder.events), status=status)

    def _availability_handoff(
        self,
        conversation: ConversationRef,
        messages: Sequence[InboundMessage],
        note: str,
    ) -> HandoffSummary:
        """Summarise a batch that arrived while the team was on duty."""
        return HandoffSummary(
            who=conversation.customer_id,
            wants=messages[-1].text if messages else "",
            stage_and_score="sin calificar",
            offered=[],
            requested=[note],
            suggested_next_step=str(self.business.extra.get("handoff_next_step") or ""),
            labels=["handoff", "horario-equipo"],
        )

    # --- helpers ----------------------------------------------------------

    def _verify_result(self, tool: str, result: Any) -> dict[str, Any]:
        spec = self.tools.get(tool)
        problem = spec.validate_result(result) if spec is not None else None
        if problem is not None:
            return {"status": "reintentar", "reason": problem}
        return {"status": "ok", "reason": f"{tool} result accepted"}

    def _context(self, state: Estado) -> DecisionContext:
        business = state.get("business") or self.business
        return DecisionContext(
            business=business,
            skills=state.get("skills") or (),
            contact=state.get("contact"),
            qualification=state.get("qualification"),
            tools=self.tools.describe(),
        )

    @staticmethod
    def _drafted_reply(state: Estado) -> str | None:
        reply = state.get("reply")
        if reply:
            return reply
        decision = state.get("decision")
        if decision is not None and decision.action == "respond" and decision.reply:
            return decision.reply
        return None

    def _handoff_summary(self, state: Estado, *, reason: str, detail: str = "") -> HandoffSummary:
        conversation = state["conversation"]
        contact: Contact | None = state.get("contact")
        qualification: LeadQualification | None = state.get("qualification")
        who = contact.name if contact is not None and contact.name else conversation.customer_id
        wants = qualification.intention if qualification is not None else _last_inbound(state)
        stage = contact.stage if contact is not None else "unknown"
        if qualification is not None:
            stage_and_score = f"{stage} / {qualification.score} ({qualification.temperature.value})"
        else:
            stage_and_score = f"{stage} / unknown"
        labels = ["handoff", reason]
        if qualification is not None:
            labels.append(qualification.temperature.value)
        return HandoffSummary(
            who=who,
            wants=wants,
            stage_and_score=stage_and_score,
            offered=[],
            requested=[detail] if detail else [],
            suggested_next_step=str(self.business.extra.get("handoff_next_step") or ""),
            labels=labels,
        )

    def _approval_handoff(
        self,
        state: Estado,
        approval: Approval,
        *,
        outcome: str,
        detail: str = "",
    ) -> HandoffSummary:
        """Summarise a rejected or failed approved call for the human taking over."""
        decided_by = approval.decided_by or "unknown"
        summary = self._handoff_summary(state, reason=f"approval_{outcome}", detail=detail)
        wants = (
            f"Approval {outcome} by {decided_by}: {approval.tool} called with {approval.args or {}}"
        )
        return replace(summary, wants=wants)

    def _human_recipient(self) -> str:
        return str(self.business.extra.get("handoff_recipient") or "human-inbox")

    def _handoff_note(self, summary: HandoffSummary, reason: str = "") -> str:
        """The note the team reads, rendered from ``prompts/resumir-handoff.md``."""
        detalle: list[str] = []
        if summary.wants:
            detalle.append(f"Quiere: {summary.wants}")
        if summary.requested:
            detalle.append(f"Pidi\u00f3: {'; '.join(summary.requested)}")
        if summary.offered:
            detalle.append(f"Se le ofreci\u00f3: {'; '.join(summary.offered)}")
        if summary.suggested_next_step:
            detalle.append(f"Pr\u00f3ximo paso: {summary.suggested_next_step}")
        if reason:
            detalle.append(f"Motivo: {reason}")
        return self.prompts.render(
            "resumir-handoff",
            quien=summary.who,
            etapa_y_puntaje=summary.stage_and_score,
            detalle=detalle,
        )

    async def _record_handoff_in_crm(self, state: Estado, note: str) -> None:
        contact: Contact | None = state.get("contact")
        if contact is None or contact.id is None:
            return
        await self.ports.crm.add_note(contact.id, note)
        qualification: LeadQualification | None = state.get("qualification")
        stage = qualification.suggested_stage if qualification is not None else "handoff"
        await self.ports.crm.set_stage(contact.id, stage)

    async def _finish(
        self,
        conversation: ConversationRef,
        final: Any,
        recorder: AuditRecorder,
    ) -> HandleResult:
        reply_text = _text_of(final.get("reply"))
        handoff: HandoffSummary | None = final.get("handoff")
        reply: OutboundMessage | None = None
        if reply_text:
            reply_text, forced = await self._guarded_reply(conversation, reply_text, state=final)
            if forced is not None:
                summary = self._handoff_summary(
                    final, reason=forced.reason, detail=_guardrail_note(forced.reason)
                )
                if handoff is None:
                    handoff = summary
                    await self._hand_off(final, summary, summary.labels, forced.reason)
                reply_text = self.handoff_phrase() or fallback_reply(self.business) or reply_text
        if reply_text:
            reply = OutboundMessage(conversation=conversation, text=reply_text)
            await self.ports.store.append_history(conversation, [reply])
            await recorder.record(message_event(conversation, reply, direction="out"))
        status = InboxStatus.OPEN if handoff is not None else InboxStatus.PENDING
        await self.ports.store.set_status(conversation, status)
        return HandleResult(
            reply=reply, handoff=handoff, events=list(recorder.events), status=status
        )

    async def _deliver(
        self, conversation: ConversationRef, text: str, recorder: AuditRecorder
    ) -> HandleResult:
        text, forced = await self._guarded_reply(conversation, text)
        status = InboxStatus.PENDING
        if forced is not None:
            summary = self._handoff_summary(
                _initial_state(conversation, []),
                reason=forced.reason,
                detail=_guardrail_note(forced.reason),
            )
            await self._hand_off(
                _initial_state(conversation, []), summary, summary.labels, forced.reason
            )
            status = InboxStatus.OPEN
            text = self.handoff_phrase() or fallback_reply(self.business) or text
            if not text:
                return HandleResult(events=list(recorder.events), status=status)
        reply = OutboundMessage(conversation=conversation, text=text)
        await self.ports.store.append_history(conversation, [reply])
        await recorder.record(message_event(conversation, reply, direction="out"))
        await self.ports.store.set_status(conversation, status)
        return HandleResult(reply=reply, events=list(recorder.events), status=status)


def _initial_state(conversation: ConversationRef, history: Sequence[Message]) -> Estado:
    return Estado(
        conversation=conversation,
        messages=list(history),
        decision=None,
        qualification=None,
        contact=None,
        business=None,
        skills=[],
        tool_call=None,
        tool_result=None,
        verification=None,
        reply=None,
        handoff=None,
        iteration=0,
    )


def _handoff_command(record: ToolCallRecord, summary: HandoffSummary) -> Command[Any]:
    return Command(
        goto="persona",
        update={
            "tool_call": record,
            "tool_result": None,
            "handoff": summary,
            "verification": {"status": "handoff", "reason": record.error},
        },
    )


def _availability_note(hours: BusinessHours, now: datetime) -> str:
    """The line the team reads about a batch that arrived while the agent was off."""
    window = hours.describe()
    if hours.is_within(now):
        return f"llegó en horario de atención · {window}"
    return f"llegó fuera del horario de atención del agente · {window}"


def _guardrail_note(reason: str) -> str:
    """The private note the team reads when a guardrail hands the conversation over."""
    return _GUARDRAIL_NOTES.get(reason, f"un guardrail derivó la conversación ({reason})")


def _last_inbound(state: Estado) -> str:
    for message in reversed(state.get("messages") or []):
        if isinstance(message, InboundMessage):
            return message.text
    return ""


def _text_of(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _scheduled_at(job: ScheduledJob) -> datetime:
    raw = job.payload.get("scheduled_at")
    if isinstance(raw, str):
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            pass
        else:
            return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed
    return job.due


def _customer_replied_after(history: Sequence[Message], cutoff: datetime) -> bool:
    replies = [
        message.received_at
        for message in history
        if isinstance(message, InboundMessage) and message.received_at > cutoff
    ]
    return bool(replies)


def build_agent_service(
    settings: Settings,
    ports: Ports,
    *,
    decider: Decider | None = None,
    qualifier: LeadQualifier | None = None,
    business: BusinessProfile | None = None,
    skills: SkillLibrary | None = None,
    prompts: PromptLibrary | None = None,
    policy: PermissionPolicy | None = None,
    registry: ToolRegistry | None = None,
    mcp_tools: Mapping[str, Sequence[BaseTool]] | None = None,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
    clock: Callable[[], datetime] | None = None,
    guardrails: GuardrailsConfig | None = None,
) -> AgentService:
    """Wire the service from settings and ports.

    Business content, the permission policy and the guardrail limits are read from
    ``config/`` unless they are passed in (tests, alternative deployments). The prompt
    templates are loaded here, once, so a missing folder or a broken template stops the
    startup instead of failing in the middle of a conversation. A missing
    ``config/guardrails.yaml`` falls back to the shipped defaults; a broken one stops the
    startup, so a typo cannot silently open a rule.
    """
    if business is None or skills is None:
        loaded = load_content(settings)
        business = business if business is not None else loaded.business
        skills = skills if skills is not None else loaded.skills
    if prompts is None:
        prompts = PromptLibrary.load(prompts_dir(settings))

    policy = policy or PermissionPolicy.from_yaml(
        Path(settings.business_config_dir) / "permissions.yaml"
    )
    tools = registry or build_tool_registry(ports, settings=settings)
    for server, server_tools in (mcp_tools or {}).items():
        tools.register_langchain_tools(server, server_tools)

    guardrails = guardrails or _load_guardrails(settings)
    resolved_decider: Decider = decider or LLMDecider(settings, prompts=prompts)
    model_reviewer = (
        resolved_decider.review_content
        if guardrails.model_review_enabled and isinstance(resolved_decider, ContentReviewer)
        else None
    )
    if qualifier is None:
        if settings.llm_configured and isinstance(resolved_decider, LLMDecider):
            qualifier = Qualifier(model=resolved_decider.chat_model(), prompts=prompts)
        else:
            qualifier = Qualifier(prompts=prompts)

    return AgentService(
        settings=settings,
        ports=ports,
        content=Content(business=business, skills=skills, prompts=prompts),
        tools=tools,
        policy=policy,
        decider=resolved_decider,
        qualifier=qualifier,
        appointment_scheduler=AppointmentScheduler(ports.calendar, prompts=prompts),
        erp_consultant=ERPConsultant(ports.erp, prompts=prompts),
        follow_up=FollowUpBuilder(
            ports.scheduler,
            skills,
            schedule_hours=settings.follow_up_schedule_hours,
            prompts=prompts,
        ),
        checkpointer=checkpointer,
        clock=clock,
        guardrails=guardrails,
        model_reviewer=model_reviewer,
    )


def _load_guardrails(settings: Settings) -> GuardrailsConfig:
    """Read ``GUARDRAILS_CONFIG_PATH``, falling back to the shipped defaults.

    Raises:
        ValueError: when the file exists but is not a valid guardrails file, so a typo
            in a limit stops the deployment instead of leaving a rule open.
    """
    path = Path(settings.guardrails_config_path)
    if not path.exists():
        logger.warning(
            "no guardrails file at %s: using the shipped defaults", settings.guardrails_config_path
        )
        return GuardrailsConfig()
    return load_guardrails_config(path)


__all__ = ["AgentService", "HandleResult", "build_agent_service"]
