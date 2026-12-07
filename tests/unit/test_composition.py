"""Tests for the composition root: one adapter selection per ``Settings``.

Every test injects an ``httpx.AsyncClient`` whose transport refuses any request, so
wiring an adapter never touches the network; the adapters that need credentials
receive placeholders only.
"""

from __future__ import annotations

import importlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from tests.unit.adapters.test_calendar_google import service_account_file as service_account_file
from tests.unit.adapters.test_channels_sms_twilio import (
    AUTH_TOKEN,
    KNOWN_PARAMS,
    form_body,
    twilio_signature,
)

from agent_kit.adapters.calendar.google import GoogleCalendar
from agent_kit.adapters.calendar.memory import MemoryCalendar
from agent_kit.adapters.channels.email_imap.gateway import EmailIMAPGateway
from agent_kit.adapters.channels.sms_twilio.gateway import TwilioSMSGateway
from agent_kit.adapters.channels.whatsapp_meta.gateway import MetaWhatsAppGateway
from agent_kit.adapters.crm.chatwoot.crm import ChatwootCRM
from agent_kit.adapters.crm.hubspot.crm import HubSpotCRM
from agent_kit.adapters.crm.memory import MemoryCRM
from agent_kit.adapters.erp.excel import ExcelERP
from agent_kit.adapters.erp.memory import MemoryERP
from agent_kit.adapters.erp.none import NoERP
from agent_kit.adapters.erp.rest import RestERP
from agent_kit.adapters.erp.sheets import SheetsERP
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
from agent_kit.agent.service import AgentService
from agent_kit.agent.tools import ERP_TOOL_NAMES
from agent_kit.composition import (
    aclose_http_client,
    build_ports,
    build_runtime,
    prepare_ports,
    shared_http_client,
)
from agent_kit.config import Settings
from agent_kit.domain import Channel
from agent_kit.ports import Ports

REPO_CONFIG = Path(__file__).resolve().parents[2] / "config"
ERP_MAPPING = REPO_CONFIG / "erp" / "rest.example.yaml"
EXCEL_ERP_FILE = REPO_CONFIG / "erp" / "productos.example.csv"

CHATWOOT: dict[str, Any] = {
    "chatwoot_base_url": "https://chatwoot.example.com",
    "chatwoot_account_id": 1,
    "chatwoot_api_token": "chatwoot-api-token",
    "chatwoot_webhook_secret": "chatwoot-webhook-secret",
}
META: dict[str, Any] = {
    "meta_verify_token": "meta-verify-token",
    "meta_access_token": "meta-access-token",
    "meta_phone_number_id": "109876543210",
    "meta_app_secret": "meta-app-secret",
}
EMAIL: dict[str, Any] = {
    "imap_host": "imap.example.com",
    "imap_user": "bot@example.com",
    "imap_password": "imap-password",
    "smtp_host": "smtp.example.com",
    "email_from": "ventas@example.com",
}
TWILIO: dict[str, Any] = {
    "twilio_account_sid": "AC11111111111111111111111111111111",
    "twilio_auth_token": AUTH_TOKEN,
    "twilio_phone_number": "+15550000000",
    "twilio_webhook_url": "https://agent.example.com/webhooks/sms",
}


def wiring(**overrides: Any) -> Settings:
    """Settings that ignore ``.env``, so the developer environment cannot leak in."""
    return Settings(_env_file=None, **overrides)


def refuse(request: httpx.Request) -> httpx.Response:
    """Fail the test when wiring an adapter reaches the network."""
    raise AssertionError(f"unexpected HTTP request: {request.method} {request.url}")


@pytest.fixture()
async def http() -> AsyncIterator[httpx.AsyncClient]:
    """Offline HTTP client shared by the ports of one test."""
    async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as client:
        yield client


@pytest.fixture(autouse=True)
async def closed_shared_client() -> AsyncIterator[None]:
    """Leave no process-wide HTTP client behind between tests."""
    yield
    await aclose_http_client()


class TestDefaultDeployment:
    async def test_default_settings_wire_every_memory_adapter(
        self, http: httpx.AsyncClient
    ) -> None:
        ports = build_ports(wiring(), http=http)

        assert isinstance(ports.crm, MemoryCRM)
        assert isinstance(ports.erp, MemoryERP)
        assert isinstance(ports.calendar, MemoryCalendar)
        assert isinstance(ports.knowledge, InMemoryKnowledgeBase)
        assert isinstance(ports.store, MemoryConversationStore)
        assert isinstance(ports.audit, MemoryAuditLog)
        assert isinstance(ports.approvals, MemoryApprovalStore)
        assert isinstance(ports.scheduler, MemoryScheduler)
        assert isinstance(ports.queue, MemoryQueue)
        assert isinstance(ports.notifier, LoggingNotifier)
        assert ports.channels == {}
        assert ports.inbox is None

    async def test_default_deployment_has_no_channel_to_answer(
        self, http: httpx.AsyncClient
    ) -> None:
        ports = build_ports(wiring(), http=http)

        with pytest.raises(LookupError):
            ports.gateway_for(Channel.WHATSAPP)

    async def test_prepare_ports_runs_nothing_without_a_database(
        self, http: httpx.AsyncClient
    ) -> None:
        ports = build_ports(wiring(), http=http)

        await prepare_ports(ports)

        assert isinstance(ports.queue, MemoryQueue)


class TestAdapterSelection:
    async def test_hubspot_crm(self, http: httpx.AsyncClient) -> None:
        ports = build_ports(
            wiring(crm_adapter="hubspot", hubspot_api_token="hubspot-token"), http=http
        )

        assert isinstance(ports.crm, HubSpotCRM)

    async def test_chatwoot_crm_shares_the_chatwoot_client(self, http: httpx.AsyncClient) -> None:
        ports = build_ports(
            wiring(crm_adapter="chatwoot", inbox_adapter="chatwoot", **CHATWOOT), http=http
        )

        assert isinstance(ports.crm, ChatwootCRM)
        assert isinstance(ports.inbox, ChatwootInbox)
        assert ports.crm.client is ports.inbox.client
        assert ports.crm.client.base_url == CHATWOOT["chatwoot_base_url"]

    async def test_none_erp(self, http: httpx.AsyncClient) -> None:
        ports = build_ports(wiring(erp_adapter="none"), http=http)

        assert isinstance(ports.erp, NoERP)

    async def test_excel_erp(self, http: httpx.AsyncClient) -> None:
        ports = build_ports(
            wiring(erp_adapter="excel", erp_file_path=str(EXCEL_ERP_FILE)), http=http
        )

        assert isinstance(ports.erp, ExcelERP)
        level = await ports.erp.stock("sedan-comfort")
        assert level.quantity == 3

    async def test_sheets_erp(self, http: httpx.AsyncClient, service_account_file: Path) -> None:
        ports = build_ports(
            wiring(
                erp_adapter="sheets",
                erp_sheets_spreadsheet_id="sheet-123",
                erp_sheets_credentials_file=str(service_account_file),
            ),
            http=http,
        )

        assert isinstance(ports.erp, SheetsERP)

    async def test_sheets_erp_reuses_the_google_service_account(
        self, http: httpx.AsyncClient, service_account_file: Path
    ) -> None:
        ports = build_ports(
            wiring(
                erp_adapter="sheets",
                erp_sheets_spreadsheet_id="sheet-123",
                google_service_account_json_path=str(service_account_file),
            ),
            http=http,
        )

        assert isinstance(ports.erp, SheetsERP)

    async def test_rest_erp(self, http: httpx.AsyncClient) -> None:
        ports = build_ports(
            wiring(
                erp_adapter="rest",
                erp_base_url="https://erp.example.com/api/v1",
                erp_api_key="erp-api-key",
                erp_config_path=str(ERP_MAPPING),
            ),
            http=http,
        )

        assert isinstance(ports.erp, RestERP)

    async def test_google_calendar(
        self, http: httpx.AsyncClient, service_account_file: Path
    ) -> None:
        ports = build_ports(
            wiring(
                calendar_adapter="google",
                google_service_account_json_path=str(service_account_file),
                google_calendar_id="agenda@example.com",
            ),
            http=http,
        )

        assert isinstance(ports.calendar, GoogleCalendar)

    async def test_postgres_store_and_scheduler_share_one_database(
        self, http: httpx.AsyncClient
    ) -> None:
        ports = build_ports(wiring(store_adapter="postgres"), http=http)
        database = ports.store.database

        try:
            assert isinstance(database, PostgresDatabase)
            assert isinstance(ports.store, PostgresConversationStore)
            assert isinstance(ports.audit, PostgresAuditLog)
            assert isinstance(ports.approvals, PostgresApprovalStore)
            assert isinstance(ports.scheduler, PostgresScheduler)
            assert ports.audit.database is database
            assert ports.approvals.database is database
            assert ports.scheduler.database is database
        finally:
            await database.dispose()

    async def test_redis_queue(self, http: httpx.AsyncClient) -> None:
        ports = build_ports(
            wiring(queue_adapter="redis", redis_url="redis://localhost:6379/0"), http=http
        )

        assert isinstance(ports.queue, RedisQueue)

    async def test_chatwoot_inbox_uses_the_account_resolver(self, http: httpx.AsyncClient) -> None:
        ports = build_ports(wiring(inbox_adapter="chatwoot", **CHATWOOT), http=http)

        assert isinstance(ports.inbox, ChatwootInbox)
        assert isinstance(ports.inbox.ref_resolver, DefaultRefResolver)
        assert ports.inbox.ref_resolver.channel_account_id == str(CHATWOOT["chatwoot_account_id"])

    async def test_knowledge_base_reads_the_business_directory(
        self, http: httpx.AsyncClient
    ) -> None:
        ports = build_ports(wiring(business_config_dir="config"), http=http)

        snippets = await ports.knowledge.search("financiamiento")

        assert snippets


class TestChannels:
    async def test_chatwoot_whatsapp(self, http: httpx.AsyncClient) -> None:
        ports = build_ports(wiring(chatwoot_enabled=True, **CHATWOOT), http=http)
        gateway = ports.channels[Channel.WHATSAPP]

        assert isinstance(gateway, ChatwootWhatsAppGateway)
        assert gateway.store is ports.store
        assert gateway.channel_account_id == str(CHATWOOT["chatwoot_account_id"])
        assert len(ports.channels) == 1

    async def test_meta_whatsapp(self, http: httpx.AsyncClient) -> None:
        ports = build_ports(wiring(whatsapp_meta_enabled=True, **META), http=http)

        assert isinstance(ports.channels[Channel.WHATSAPP], MetaWhatsAppGateway)

    async def test_email(self, http: httpx.AsyncClient) -> None:
        ports = build_ports(wiring(email_enabled=True, **EMAIL), http=http)
        gateway = ports.channels[Channel.EMAIL]

        assert isinstance(gateway, EmailIMAPGateway)
        assert gateway.channel is Channel.EMAIL

    async def test_sms_twilio_signs_against_the_configured_webhook_url(
        self, http: httpx.AsyncClient
    ) -> None:
        ports = build_ports(wiring(sms_twilio_enabled=True, **TWILIO), http=http)
        gateway = ports.channels[Channel.SMS]

        assert isinstance(gateway, TwilioSMSGateway)
        signature = twilio_signature(TWILIO["twilio_webhook_url"], KNOWN_PARAMS)
        message = await gateway.parse_inbound(
            form_body(KNOWN_PARAMS), {"x-twilio-signature": signature}
        )

        assert message is not None

    async def test_two_whatsapp_gateways_are_rejected(self, http: httpx.AsyncClient) -> None:
        with pytest.raises(ValueError, match="one WhatsApp gateway per deployment"):
            build_ports(
                wiring(chatwoot_enabled=True, whatsapp_meta_enabled=True, **CHATWOOT, **META),
                http=http,
            )

    async def test_every_enabled_channel_is_wired(self, http: httpx.AsyncClient) -> None:
        ports = build_ports(
            wiring(
                whatsapp_meta_enabled=True,
                email_enabled=True,
                sms_twilio_enabled=True,
                **META,
                **EMAIL,
                **TWILIO,
            ),
            http=http,
        )

        assert set(ports.channels) == {Channel.WHATSAPP, Channel.EMAIL, Channel.SMS}


class TestSharedHttpClient:
    async def test_the_process_wide_client_is_reused_and_closed(self) -> None:
        first = shared_http_client()

        assert shared_http_client() is first

        await aclose_http_client()

        assert first.is_closed
        second = shared_http_client()
        assert second is not first
        await aclose_http_client()
        assert second.is_closed


class TestRuntime:
    async def test_build_runtime_without_mcp_or_llm_key_builds_the_service(
        self, http: httpx.AsyncClient
    ) -> None:
        ports, service = await build_runtime(wiring(), http=http)

        assert isinstance(service, AgentService)
        assert service.ports is ports
        assert service.tools.describe()

    async def test_build_runtime_reuses_the_ports_it_is_given(
        self, http: httpx.AsyncClient
    ) -> None:
        ports = build_ports(wiring(), http=http)

        wired_ports, service = await build_runtime(wiring(), ports=ports)

        assert wired_ports is ports
        assert service.ports is ports

    async def test_build_runtime_without_an_erp_registers_no_erp_tool(
        self, http: httpx.AsyncClient
    ) -> None:
        _, service = await build_runtime(wiring(erp_adapter="none"), http=http)

        assert isinstance(service.ports.erp, NoERP)
        assert service.tools.names(), "the rest of the tools stay available"
        for name in ERP_TOOL_NAMES:
            assert name not in service.tools

    async def test_build_runtime_with_an_erp_registers_the_erp_tools(
        self, http: httpx.AsyncClient
    ) -> None:
        _, service = await build_runtime(wiring(), http=http)

        for name in ERP_TOOL_NAMES:
            assert name in service.tools


class TestWorkerDefaultFactories:
    async def test_the_worker_default_runtime_factory_returns_both_objects(self) -> None:
        worker_main = importlib.import_module("agent_kit.worker.__main__")
        ports_factory = worker_main.load_factory(worker_main.DEFAULT_PORTS_FACTORY)
        service_factory = worker_main.load_factory(worker_main.DEFAULT_AGENT_SERVICE_FACTORY)

        ports, service = await worker_main.resolve_runtime(wiring(), ports_factory, service_factory)

        assert isinstance(ports, Ports)
        assert isinstance(service, AgentService)
        assert service.ports is ports
