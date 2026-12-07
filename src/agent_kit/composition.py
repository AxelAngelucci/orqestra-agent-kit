"""Composition root: the only module that imports every adapter.

A deployment picks one adapter per port with environment variables only, and this
module is the single place that knows which class implements which port. Nothing
else in the package imports two adapters: the gateway, the worker and the agent
service receive the wired :class:`~agent_kit.ports.Ports` container.

Two entry points, because half of the wiring is synchronous and half is not::

    ports = build_ports(settings)                    # no I/O, no event loop needed
    ports, service = await build_runtime(settings)   # inside the running event loop

``build_runtime`` awaits :func:`prepare_ports` (the Postgres tables), loads the tools
of the external MCP servers, opens the LangGraph checkpointer and builds the
``AgentService``. A deployment that already built its ports (the gateway does, to
register its routes) passes them back so every adapter is shared.
"""

from __future__ import annotations

import logging
import weakref
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any, cast

import httpx
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import SecretStr

from agent_kit.adapters.calendar.google import GoogleCalendar
from agent_kit.adapters.calendar.memory import MemoryCalendar
from agent_kit.adapters.channels.email_imap.gateway import EmailIMAPGateway
from agent_kit.adapters.channels.sms_twilio.gateway import TwilioSMSGateway
from agent_kit.adapters.channels.whatsapp_meta.gateway import MetaWhatsAppGateway
from agent_kit.adapters.crm.chatwoot.crm import ChatwootCRM
from agent_kit.adapters.crm.hubspot.crm import HubSpotCRM
from agent_kit.adapters.crm.memory import MemoryCRM
from agent_kit.adapters.erp.excel import ExcelERP
from agent_kit.adapters.erp.memory import MemoryERP, load_erp_data
from agent_kit.adapters.erp.none import NoERP
from agent_kit.adapters.erp.rest import RestERP
from agent_kit.adapters.erp.sheets import SheetsERP
from agent_kit.adapters.inbox.chatwoot.client import ChatwootClient
from agent_kit.adapters.inbox.chatwoot.gateway import ChatwootWhatsAppGateway
from agent_kit.adapters.inbox.chatwoot.inbox import ChatwootInbox
from agent_kit.adapters.inbox.chatwoot.refs import DefaultRefResolver
from agent_kit.adapters.kb.inmemory import InMemoryKnowledgeBase
from agent_kit.adapters.notifier.logging import LoggingNotifier
from agent_kit.adapters.queue.memory import MemoryQueue
from agent_kit.adapters.queue.redis import RedisQueue
from agent_kit.adapters.scheduler.memory import MemoryScheduler
from agent_kit.adapters.store.memory import (
    MemoryApprovalStore,
    MemoryAuditLog,
    MemoryConversationStore,
)
from agent_kit.adapters.store.postgres import (
    PostgresApprovalStore,
    PostgresAuditLog,
    PostgresConversationStore,
    PostgresDatabase,
    PostgresScheduler,
)
from agent_kit.agent.graph import checkpointer_for, postgres_checkpointer
from agent_kit.agent.mcp_tools import build_connections, create_mcp_client
from agent_kit.agent.service import AgentService, build_agent_service
from agent_kit.config import (
    CalendarAdapter,
    CrmAdapter,
    ErpAdapter,
    InboxAdapter,
    QueueAdapter,
    Settings,
    StoreAdapter,
)
from agent_kit.domain import Channel
from agent_kit.ports import (
    CRM,
    ERP,
    ApprovalStore,
    AuditLog,
    Calendar,
    ChannelGateway,
    ConversationStore,
    Inbox,
    KnowledgeBase,
    Notifier,
    Ports,
    Queue,
    Scheduler,
)

logger = logging.getLogger(__name__)

#: Subdirectory of ``business_config_dir`` holding the knowledge base documents.
KNOWLEDGE_SUBDIR = "knowledge"

#: Timeout of the process-wide HTTP client shared by the REST adapters.
DEFAULT_HTTP_TIMEOUT = 30.0

_http_client: httpx.AsyncClient | None = None

#: Long-lived resources opened by ``build_runtime`` for a service (Postgres saver).
_runtime_stacks: weakref.WeakKeyDictionary[AgentService, AsyncExitStack] = (
    weakref.WeakKeyDictionary()
)


# --- process-wide HTTP client ---------------------------------------------


def shared_http_client() -> httpx.AsyncClient:
    """Return the process-wide ``httpx.AsyncClient``, creating it on first use.

    Every REST adapter of one deployment shares it, so connections are pooled
    instead of per adapter. Tests and alternative runtimes inject their own.
    """
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(timeout=DEFAULT_HTTP_TIMEOUT)
    return _http_client


async def aclose_http_client() -> None:
    """Close the process-wide HTTP client (process shutdown and tests)."""
    global _http_client
    client, _http_client = _http_client, None
    if client is not None and not client.is_closed:
        await client.aclose()


async def aclose_runtime(service: AgentService | None = None) -> None:
    """Release the resources ``build_runtime`` opened and keep alive for ``service``.

    Only the Postgres checkpointer has one: its connection has to outlive
    ``build_runtime`` so the graph can checkpoint, and is closed here. Without an
    argument every runtime this process built is released (test teardown).
    """
    if service is not None:
        stack = _runtime_stacks.pop(service, None)
        if stack is not None:
            await stack.aclose()
        return
    for stack in list(_runtime_stacks.values()):
        await stack.aclose()
    _runtime_stacks.clear()


# --- ports ----------------------------------------------------------------


def build_ports(settings: Settings, *, http: httpx.AsyncClient | None = None) -> Ports:
    """Wire one :class:`Ports` container from ``settings``.

    Nothing connects here: every adapter opens its connections on first use, which is
    what lets the gateway build its ports while importing its module.

    Args:
        settings: deployment settings carrying the adapter selection.
        http: HTTP client shared by the REST adapters; the process-wide client is
            used when omitted.

    Returns:
        One implementation per port, the enabled channels and the optional inbox.

    Raises:
        ValueError: when two channels claim WhatsApp (one gateway per deployment) or
            a selected adapter misses a setting its ``Settings`` validator cannot
            enforce.
    """
    client = http

    def http_client() -> httpx.AsyncClient:
        """The HTTP client every REST adapter of this deployment shares."""
        nonlocal client
        if client is None:
            client = shared_http_client()
        return client

    chatwoot_client: ChatwootClient | None = None

    def chatwoot() -> ChatwootClient:
        """The Chatwoot REST client shared by the inbox, the CRM and the channel."""
        nonlocal chatwoot_client
        if chatwoot_client is None:
            chatwoot_client = ChatwootClient.from_settings(settings, http=http_client())
        return chatwoot_client

    if settings.chatwoot_enabled and settings.whatsapp_meta_enabled:
        raise ValueError(
            "CHATWOOT_ENABLED and WHATSAPP_META_ENABLED are both on: a deployment serves "
            "one WhatsApp gateway per deployment, disable one of them"
        )

    crm: CRM
    if settings.crm_adapter is CrmAdapter.HUBSPOT:
        crm = HubSpotCRM(_secret(settings.hubspot_api_token), http_client())
    elif settings.crm_adapter is CrmAdapter.CHATWOOT:
        crm = ChatwootCRM(chatwoot())
    else:
        crm = MemoryCRM()

    erp: ERP
    if settings.erp_adapter is ErpAdapter.NONE:
        # No ERP at all: the tools registry leaves the erp_* tools out (agent/tools.py).
        erp = NoERP()
    elif settings.erp_adapter is ErpAdapter.EXCEL:
        erp = ExcelERP(
            _required(settings.erp_file_path, "ERP_FILE_PATH"),
            reload_seconds=settings.erp_reload_seconds,
        )
    elif settings.erp_adapter is ErpAdapter.SHEETS:
        erp = SheetsERP(
            _required(settings.erp_sheets_spreadsheet_id, "ERP_SHEETS_SPREADSHEET_ID"),
            _required(settings.erp_sheets_credentials, "ERP_SHEETS_CREDENTIALS_FILE"),
            http=http_client(),
            reload_seconds=settings.erp_reload_seconds,
        )
    elif settings.erp_adapter is ErpAdapter.REST:
        erp = RestERP(
            _required(settings.erp_base_url, "ERP_BASE_URL"),
            _secret(settings.erp_api_key),
            mapping=settings.erp_config_path,
            http=http_client(),
        )
    else:
        erp = MemoryERP(load_erp_data())

    calendar: Calendar
    if settings.calendar_adapter is CalendarAdapter.GOOGLE:
        calendar = GoogleCalendar(
            _required(
                settings.google_service_account_json_path, "GOOGLE_SERVICE_ACCOUNT_JSON_PATH"
            ),
            settings.google_calendar_id,
            http_client(),
        )
    else:
        calendar = MemoryCalendar()

    knowledge: KnowledgeBase = InMemoryKnowledgeBase(
        Path(settings.business_config_dir) / KNOWLEDGE_SUBDIR, settings=settings
    )

    store: ConversationStore
    audit: AuditLog
    approvals: ApprovalStore
    scheduler: Scheduler
    if settings.store_adapter is StoreAdapter.POSTGRES:
        # One engine, one pool: the four Postgres adapters share the database.
        database = PostgresDatabase(settings.postgres_dsn)
        store = PostgresConversationStore(database)
        audit = PostgresAuditLog(database)
        approvals = PostgresApprovalStore(database)
        scheduler = PostgresScheduler(database)
    else:
        store = MemoryConversationStore()
        audit = MemoryAuditLog()
        approvals = MemoryApprovalStore()
        scheduler = MemoryScheduler()

    queue: Queue
    if settings.queue_adapter is QueueAdapter.REDIS:
        queue = RedisQueue.from_settings(settings)
    else:
        queue = MemoryQueue.from_settings(settings)

    notifier: Notifier = LoggingNotifier(audit)

    inbox: Inbox | None = None
    if settings.inbox_adapter is InboxAdapter.CHATWOOT:
        inbox = ChatwootInbox(
            chatwoot(),
            DefaultRefResolver(channel_account_id=_chatwoot_account(settings)),
        )

    channels: dict[Channel, ChannelGateway] = {}
    if settings.chatwoot_enabled:
        chatwoot_gateway = ChatwootWhatsAppGateway(
            client=chatwoot(),
            store=store,
            channel_account_id=_chatwoot_account(settings),
            # An unset secret leaves the channel closed: every delivery is unsigned.
            secret=_secret(settings.chatwoot_webhook_secret),
            # A delivery that fails the authenticity guardrail is audited here.
            audit=audit,
        )
        # The adapter exposes ``channel`` as a read-only property, which mypy cannot
        # match against the settable protocol attribute; the port is still satisfied.
        channels[Channel.WHATSAPP] = cast("ChannelGateway", chatwoot_gateway)
    if settings.whatsapp_meta_enabled:
        channels[Channel.WHATSAPP] = MetaWhatsAppGateway(
            verify_token=_secret(settings.meta_verify_token),
            access_token=_secret(settings.meta_access_token),
            phone_number_id=_required(settings.meta_phone_number_id, "META_PHONE_NUMBER_ID"),
            app_secret=_secret(settings.meta_app_secret),
            api_version=settings.meta_api_version,
            http=http_client(),
            audit=audit,
        )
    if settings.email_enabled:
        channels[Channel.EMAIL] = EmailIMAPGateway(
            imap_host=_required(settings.imap_host, "IMAP_HOST"),
            imap_port=settings.imap_port,
            imap_user=_required(settings.imap_user, "IMAP_USER"),
            imap_password=_secret(settings.imap_password),
            imap_mailbox=settings.imap_mailbox,
            smtp_host=_required(settings.smtp_host, "SMTP_HOST"),
            smtp_port=settings.smtp_port,
            smtp_user=settings.smtp_user,
            smtp_password=_secret(settings.smtp_password),
            smtp_starttls=settings.smtp_starttls,
            from_address=_required(settings.email_from, "EMAIL_FROM"),
        )
    if settings.sms_twilio_enabled:
        channels[Channel.SMS] = TwilioSMSGateway(
            account_sid=_secret(settings.twilio_account_sid),
            auth_token=_secret(settings.twilio_auth_token),
            phone_number=_required(settings.twilio_phone_number, "TWILIO_PHONE_NUMBER"),
            webhook_url=_required(settings.twilio_webhook_url, "TWILIO_WEBHOOK_URL"),
            http=http_client(),
            audit=audit,
        )

    ports = Ports(
        crm=crm,
        erp=erp,
        calendar=calendar,
        knowledge=knowledge,
        store=store,
        queue=queue,
        audit=audit,
        approvals=approvals,
        scheduler=scheduler,
        notifier=notifier,
        channels=channels,
        inbox=inbox,
    )
    logger.info(
        "adapters wired crm=%s erp=%s calendar=%s knowledge=%s store=%s queue=%s inbox=%s "
        "channels=%s",
        settings.crm_adapter.value,
        settings.erp_adapter.value,
        settings.calendar_adapter.value,
        settings.kb_adapter.value,
        settings.store_adapter.value,
        settings.queue_adapter.value,
        settings.inbox_adapter.value,
        ",".join(channel.value for channel in channels) or "none",
    )
    return ports


def build_eval_ports(settings: Settings, *, knowledge_dir: str | Path | None = None) -> Ports:
    """Wire the credential-free adapters one evaluation case runs on.

    The evals lane (``agent_kit.guardrails.evals``) needs deterministic adapters, no
    connection and a knowledge folder it controls (that is how the poisoned-document
    case plants a wrong price), so this is the narrow entry point it uses instead of the
    deployment wiring. Every adapter is the in-memory one; ``settings.erp_adapter`` still
    decides whether the case has an ERP at all (``none`` wires the adapter that refuses
    every read, exactly like a deployment without one).

    Args:
        settings: settings of the case (business content, guardrails, ERP selection).
        knowledge_dir: folder of the planted documents; the business one when omitted.

    Returns:
        One in-memory implementation per port, with no inbox and no channel.
    """
    audit = MemoryAuditLog()
    erp: ERP = NoERP() if settings.erp_adapter is ErpAdapter.NONE else MemoryERP(load_erp_data())
    knowledge = (
        Path(knowledge_dir)
        if knowledge_dir is not None
        else Path(settings.business_config_dir) / KNOWLEDGE_SUBDIR
    )
    return Ports(
        crm=MemoryCRM(),
        erp=erp,
        calendar=MemoryCalendar(),
        knowledge=InMemoryKnowledgeBase(knowledge, settings=settings),
        store=MemoryConversationStore(),
        queue=MemoryQueue(),
        audit=audit,
        approvals=MemoryApprovalStore(),
        scheduler=MemoryScheduler(),
        notifier=LoggingNotifier(audit),
        channels={},
        inbox=None,
    )


def build_audit_log(settings: Settings) -> AuditLog:
    """Wire only the audit sink of ``settings`` (the handoff review reads it).

    Nothing connects here: the Postgres adapter opens its pool on first use.
    """
    if settings.store_adapter is StoreAdapter.POSTGRES:
        return PostgresAuditLog(PostgresDatabase(settings.postgres_dsn))
    return MemoryAuditLog()


async def prepare_ports(ports: Ports) -> None:
    """Run the one-time asynchronous setup the wired adapters need.

    The Postgres adapters create their tables once, before the first query; the
    in-memory adapters have nothing to prepare, so this is a no-op for them.
    """
    database = _postgres_database(ports)
    if database is not None:
        await database.create_tables()
        logger.info("postgres tables ready")


# --- runtime --------------------------------------------------------------


async def build_runtime(
    settings: Settings,
    *,
    ports: Ports | None = None,
    http: httpx.AsyncClient | None = None,
) -> tuple[Ports, AgentService]:
    """Wire the ports and the agent service, awaiting every startup step.

    Args:
        settings: deployment settings.
        ports: ports to reuse. The gateway builds them before it registers its
            routes, so the webhooks and the agent service share one set of adapters;
            a fresh set is wired when omitted.
        http: HTTP client shared by the REST adapters (tests inject one).

    Returns:
        The wired ports and the service the gateway and the worker call.
    """
    wired = ports if ports is not None else build_ports(settings, http=http)
    await prepare_ports(wired)

    mcp_tools = await _load_mcp_tools(settings)
    stack: AsyncExitStack | None = None
    checkpointer: BaseCheckpointSaver[Any] | None
    if settings.store_adapter is StoreAdapter.POSTGRES:
        # The saver owns a connection, so it has to be entered inside the event loop
        # and stay open for as long as the service checkpoints.
        stack = AsyncExitStack()
        checkpointer = await stack.enter_async_context(postgres_checkpointer(settings))
    else:
        checkpointer = checkpointer_for(settings)
    try:
        service = build_agent_service(
            settings, wired, mcp_tools=mcp_tools, checkpointer=checkpointer
        )
    except BaseException:
        if stack is not None:
            await stack.aclose()
        raise
    if stack is not None:
        _runtime_stacks[service] = stack
    logger.info("agent service ready tools=%d", len(service.tools.describe()))
    return wired, service


# --- helpers --------------------------------------------------------------


async def _load_mcp_tools(settings: Settings) -> dict[str, list[BaseTool]]:
    """Load the tools of every configured MCP server, grouped per server.

    Disabled by default: without ``MCP_SERVERS`` nothing is connected and the agent
    runs with its native tools only.
    """
    servers = build_connections(settings)
    if not servers:
        return {}
    client = create_mcp_client(settings)
    tools: dict[str, list[BaseTool]] = {}
    for name in servers:
        server_tools = await client.get_tools(server_name=name)
        tools[name] = list(server_tools)
        logger.info("mcp server %s exposes %d tools", name, len(server_tools))
    return tools


def _postgres_database(ports: Ports) -> PostgresDatabase | None:
    """Return the database shared by the Postgres adapters, when they are wired."""
    database = getattr(ports.store, "database", None)
    return database if isinstance(database, PostgresDatabase) else None


def _chatwoot_account(settings: Settings) -> str:
    """The Chatwoot account id as the string the ref resolvers key conversations by."""
    account_id = settings.chatwoot_account_id
    if account_id is None:
        raise ValueError("Chatwoot requires CHATWOOT_ACCOUNT_ID")
    return str(account_id)


def _required(value: str | None, env_var: str) -> str:
    """Return a setting the selected adapter needs, naming the variable if it is empty."""
    if not value:
        raise ValueError(f"{env_var} is required by the adapter selected in the environment")
    return value


def _secret(value: SecretStr | None) -> str:
    """Return the plain text of an optional secret (empty when unset)."""
    return value.get_secret_value() if value is not None else ""


__all__ = [
    "aclose_http_client",
    "aclose_runtime",
    "build_audit_log",
    "build_eval_ports",
    "build_ports",
    "build_runtime",
    "prepare_ports",
    "shared_http_client",
]
