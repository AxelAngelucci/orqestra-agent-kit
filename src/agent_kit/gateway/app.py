"""FastAPI gateway: channel webhooks, health and the admin API.

Routes
------
``GET /health``
    Adapter selection, enabled channels, queue depth and the worker heartbeat. Queue
    depth is reported when the ``Queue`` adapter exposes an optional ``depth``
    capability (a coroutine or an integer attribute); otherwise it is ``null``. The
    heartbeat comes from the process this app runs in; when it is absent or stale the
    last snapshot persisted in the audit log is reported instead, and
    ``worker_source`` says which of the two answered (``process`` or ``audit``).
``POST /webhooks/{channel}``
    Generic receiver for every channel in ``ports.channels``: reads the raw body,
    calls ``gateway.parse_inbound(body, headers)`` and enqueues the message. It always
    answers quickly with ``200``: an empty body for Meta (which retries anything
    else), ``{"status": "ok"}`` for the other channels. Invalid signatures, status
    callbacks and malformed payloads are dropped, never retried.
``GET /webhooks/{channel}``
    Webhook verification challenge (Meta ``hub.challenge``); ``404`` for channels
    that do not implement it, ``403`` for a wrong verify token.
``GET /admin/conversations/{key}/audit``
    Audit events of one conversation. ``AuditLog`` adapters may expose
    ``events_for(key)``; the response reports ``supported: false`` when the sink
    cannot be read.
``GET /admin/approvals/{id}`` and ``POST /admin/approvals/{id}/decide``
    Inspect and decide a pending tool call. The body is
    ``{"decision": "approved"|"rejected", "by": "..."}``. When the decision is
    ``approved`` the pending tool call is re-run by the agent service through
    ``agent_service.resume_approval(approval_id)`` — that name is the contract the
    agent core must implement.

Every ``/admin`` route requires ``Authorization: Bearer <admin_api_token>`` and is
hidden (``404``) when no token is configured.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Protocol

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel

from agent_kit.config import Settings
from agent_kit.domain import Approval, AuditEvent, Channel
from agent_kit.guardrails.base import PERMIT
from agent_kit.guardrails.data.pii_masking import install_pii_masking
from agent_kit.guardrails.ops.admin_auth import ADMIN_DISABLED, AdminAuthorization
from agent_kit.guardrails.ops.health import (
    HEARTBEAT_LOOKBACK,
    HEARTBEAT_STALE_AFTER,
    WorkerHealth,
    heartbeat_is_fresh,
    latest_heartbeat,
    worker_health,
)
from agent_kit.ports import AuditLog, ChannelGateway, Ports

logger = logging.getLogger(__name__)


class AgentServiceProtocol(Protocol):
    """The part of ``AgentService`` the admin API needs."""

    async def resume_approval(self, approval_id: str) -> None:
        """Re-run the tool call of an approved request."""
        ...


class DecisionRequest(BaseModel):
    """Body of ``POST /admin/approvals/{id}/decide``."""

    decision: Literal["approved", "rejected"]
    by: str = "admin"


async def require_admin(request: Request) -> None:
    """Enforce the admin bearer token, hiding the routes when it is not configured.

    The rule lives in the ops guardrail
    (:class:`agent_kit.guardrails.ops.admin_auth.AdminAuthorization`); this dependency
    maps its decision onto HTTP: ``404`` when no token is configured, ``401`` otherwise.
    """
    settings: Settings = request.app.state.settings
    decision = AdminAuthorization(settings.admin_api_token).check(
        request.headers.get("authorization")
    )
    if decision.action == PERMIT:
        return
    if decision.reason == ADMIN_DISABLED:
        raise HTTPException(status_code=404, detail="admin API is disabled")
    raise HTTPException(
        status_code=401,
        detail="invalid admin token",
        headers={"WWW-Authenticate": "Bearer"},
    )


def build_app(
    settings: Settings,
    ports: Ports,
    agent_service: AgentServiceProtocol | None = None,
    *,
    health: WorkerHealth | None = None,
    clock: Callable[[], datetime] | None = None,
) -> FastAPI:
    """Build the FastAPI app for one wired set of ports.

    ``health`` is the worker heartbeat the process shares; tests inject a fresh one so
    the response is deterministic. Without it the process-wide status object is read.
    ``clock`` lets a test pin the instant ``/health`` uses to call that heartbeat stale.
    """
    now_of: Callable[[], datetime] = clock or (lambda: datetime.now(UTC))

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        install_pii_masking()
        logger.info(
            "gateway ready channels=%s queue=%s",
            ",".join(channel.value for channel in ports.channels) or "none",
            settings.queue_adapter.value,
        )
        yield

    app = FastAPI(title="agent-kit gateway", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.ports = ports
    app.state.agent_service = agent_service
    app.state.health = health if health is not None else worker_health()

    @app.get("/health")
    async def health_check() -> dict[str, Any]:
        """Report the wired adapters, the channels, the queue depth and the heartbeat."""
        worker, source = await _worker_health(app.state.health, ports.audit, now_of())
        return {
            "status": "ok",
            "adapters": {
                "crm": settings.crm_adapter.value,
                "erp": settings.erp_adapter.value,
                "calendar": settings.calendar_adapter.value,
                "knowledge": settings.kb_adapter.value,
                "store": settings.store_adapter.value,
                "queue": settings.queue_adapter.value,
                "inbox": settings.inbox_adapter.value,
            },
            "channels": [channel.value for channel in ports.channels],
            "queue": {
                "depth": await _queue_depth(ports.queue),
                "debounce_seconds": settings.queue_debounce_seconds,
                "batch_size": settings.queue_batch_size,
            },
            "worker": worker,
            "worker_source": source,
            "agent_service": agent_service is not None,
        }

    @app.post("/webhooks/{channel}")
    async def receive_webhook(channel: str, request: Request) -> Response:
        """Parse one channel payload and enqueue it, always answering quickly."""
        gateway = _gateway_for(ports, channel)
        body = await request.body()
        message = None
        try:
            message = await gateway.parse_inbound(body, dict(request.headers))
        except Exception:
            logger.exception("could not parse a %s webhook payload", channel)
        if message is not None:
            await ports.queue.enqueue(message.conversation, message)
        return _webhook_ack(gateway.channel)

    @app.get("/webhooks/{channel}")
    async def verify_webhook(channel: str, request: Request) -> Response:
        """Answer the webhook verification challenge of channels that use one."""
        gateway = _gateway_for(ports, channel)
        verify: Callable[..., Any] | None = getattr(gateway, "verify_challenge", None)
        if not callable(verify):
            raise HTTPException(status_code=404, detail=f"{channel} has no webhook challenge")
        challenge = verify(dict(request.headers), dict(request.query_params))
        if inspect.isawaitable(challenge):
            challenge = await challenge
        if challenge is None:
            raise HTTPException(status_code=403, detail="invalid verify token")
        return PlainTextResponse(str(challenge))

    @app.get("/admin/conversations/{key}/audit")
    async def conversation_audit(
        key: str, _: Annotated[None, Depends(require_admin)]
    ) -> dict[str, Any]:
        """Return the audit events recorded for one conversation."""
        events, supported = await _audit_events(ports.audit, key)
        return {
            "conversation": key,
            "supported": supported,
            "events": [_event_json(event) for event in events],
        }

    @app.get("/admin/approvals/{approval_id}")
    async def get_approval(
        approval_id: str, _: Annotated[None, Depends(require_admin)]
    ) -> dict[str, Any]:
        """Return one approval request."""
        approval = await ports.approvals.get(approval_id)
        if approval is None:
            raise HTTPException(status_code=404, detail="unknown approval")
        return _approval_json(approval)

    @app.post("/admin/approvals/{approval_id}/decide")
    async def decide_approval(
        approval_id: str, body: DecisionRequest, _: Annotated[None, Depends(require_admin)]
    ) -> dict[str, Any]:
        """Record the human decision and resume the tool call when approved."""
        try:
            approval = await ports.approvals.decide(approval_id, body.decision, body.by)
        except LookupError:
            raise HTTPException(status_code=404, detail="unknown approval") from None
        if body.decision == "approved" and agent_service is not None:
            await agent_service.resume_approval(approval_id)
        return _approval_json(approval)

    return app


def _gateway_for(ports: Ports, channel: str) -> ChannelGateway:
    """Return the gateway of a channel name, or raise ``404``."""
    try:
        parsed = Channel(channel)
    except ValueError:
        raise HTTPException(status_code=404, detail=f"unknown channel: {channel}") from None
    gateway = ports.channels.get(parsed)
    if gateway is None:
        raise HTTPException(status_code=404, detail=f"channel is not enabled: {channel}")
    return gateway


def _webhook_ack(channel: Channel) -> Response:
    """Answer a webhook the way the channel expects (Meta wants an empty body)."""
    if channel is Channel.WHATSAPP:
        return Response(status_code=200, content=b"")
    return JSONResponse({"status": "ok"})


async def _worker_health(
    in_process: WorkerHealth,
    audit: AuditLog,
    now: datetime,
) -> tuple[dict[str, Any], str]:
    """The heartbeat ``/health`` reports, and where it came from.

    A fresh in-process tick is authoritative. When there is none (a gateway that never
    ran a worker) or it is stale, the last snapshot in the audit log is reported
    instead: that is the only cross-process heartbeat the compose topology has. Without
    a stored snapshot either, the in-process view is reported as it stands.
    """
    if heartbeat_is_fresh(in_process, now=now, max_age=HEARTBEAT_STALE_AFTER):
        return in_process.snapshot(), "process"
    stored = await latest_heartbeat(audit, now=now, lookback=HEARTBEAT_LOOKBACK)
    if stored is not None:
        return stored.snapshot(), "audit"
    return in_process.snapshot(), "process"


async def _queue_depth(queue: object) -> int | None:
    """Return the pending depth when the queue adapter exposes it."""
    depth = getattr(queue, "depth", None)
    if depth is None:
        return None
    value: Any = depth() if callable(depth) else depth
    if inspect.isawaitable(value):
        value = await value
    return int(value) if isinstance(value, int) else None


async def _audit_events(audit: object, key: str) -> tuple[list[AuditEvent], bool]:
    """Read the events of one conversation from the configured audit sink."""
    reader: Callable[..., Any] | None = getattr(audit, "events_for", None)
    if callable(reader):
        result: Any = reader(key)
        if inspect.isawaitable(result):
            result = await result
        return list(result), True
    events = getattr(audit, "events", None)
    if isinstance(events, list):
        return [event for event in events if event.conversation.key == key], True
    return [], False


def _event_json(event: AuditEvent) -> dict[str, Any]:
    """Serialize an audit event for the admin API."""
    return {
        "id": event.id,
        "type": event.type.value,
        "data": event.data,
        "at": event.at.isoformat(),
        "duration_ms": event.duration_ms,
    }


def _approval_json(approval: Approval) -> dict[str, Any]:
    """Serialize an approval request for the admin API."""
    return {
        "id": approval.id,
        "conversation": approval.conversation.key,
        "tool": approval.tool,
        "args": approval.args,
        "status": approval.status.value,
        "decided_by": approval.decided_by,
    }


__all__ = ["AgentServiceProtocol", "DecisionRequest", "build_app"]
