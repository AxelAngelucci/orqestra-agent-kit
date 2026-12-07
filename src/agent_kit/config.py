"""Application settings, loaded from the environment (and optionally ``.env``).

Every port has an adapter selector here, so a deployment chooses its adapters with
environment variables only. Defaults are credential-free: the in-memory adapters and
no inbox, which means ``cp .env.example .env`` (or no ``.env`` at all) boots.

Secrets are ``SecretStr`` (masked in reprs and logs) and ``hide_input_in_errors``
keeps them out of validation tracebacks.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from pydantic import BeforeValidator, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _blank_to_none(value: object) -> object:
    """Treat empty environment values as unset (``VAR=`` means "no value")."""
    if isinstance(value, str) and not value.strip():
        return None
    return value


#: Optional secret that accepts an empty string as ``None``.
OptionalSecret = Annotated[SecretStr | None, BeforeValidator(_blank_to_none)]


class AppEnv(StrEnum):
    """Deployment environment."""

    LOCAL = "local"
    TEST = "test"
    PRODUCTION = "production"


class CrmAdapter(StrEnum):
    """Selectable ``CRM`` implementations."""

    MEMORY = "memory"
    CHATWOOT = "chatwoot"
    HUBSPOT = "hubspot"


class ErpAdapter(StrEnum):
    """Selectable ``ERP`` implementations (``none`` when the business has no ERP)."""

    MEMORY = "memory"
    NONE = "none"
    EXCEL = "excel"
    SHEETS = "sheets"
    REST = "rest"


#: Extensions ``ERP_ADAPTER=excel`` reads (a workbook carries the three tabs, a CSV one table).
ERP_FILE_EXTENSIONS: frozenset[str] = frozenset({".xlsx", ".xlsm", ".csv", ".tsv"})


class CalendarAdapter(StrEnum):
    """Selectable ``Calendar`` implementations."""

    MEMORY = "memory"
    GOOGLE = "google"


class KnowledgeBaseAdapter(StrEnum):
    """Selectable ``KnowledgeBase`` implementations."""

    MEMORY = "memory"


class StoreAdapter(StrEnum):
    """Selectable ``ConversationStore`` implementations."""

    MEMORY = "memory"
    POSTGRES = "postgres"


class QueueAdapter(StrEnum):
    """Selectable ``Queue`` implementations."""

    MEMORY = "memory"
    REDIS = "redis"


class InboxAdapter(StrEnum):
    """Selectable ``Inbox`` implementations (``none`` when Chatwoot is absent)."""

    NONE = "none"
    CHATWOOT = "chatwoot"


class Settings(BaseSettings):
    """Typed view of every environment variable the deployment understands."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_env: AppEnv = AppEnv.LOCAL
    log_level: str = "INFO"

    # --- LLM ---------------------------------------------------------------
    llm_provider: str = "openai"
    llm_model: str = "gpt-4o-mini"
    llm_api_key: OptionalSecret = None
    llm_base_url: str | None = None

    # --- Adapter selection per port ---------------------------------------
    crm_adapter: CrmAdapter = CrmAdapter.MEMORY
    erp_adapter: ErpAdapter = ErpAdapter.MEMORY
    calendar_adapter: CalendarAdapter = CalendarAdapter.MEMORY
    kb_adapter: KnowledgeBaseAdapter = KnowledgeBaseAdapter.MEMORY
    store_adapter: StoreAdapter = StoreAdapter.MEMORY
    queue_adapter: QueueAdapter = QueueAdapter.MEMORY
    inbox_adapter: InboxAdapter = InboxAdapter.NONE

    # --- Channel toggles ---------------------------------------------------
    chatwoot_enabled: bool = False
    whatsapp_meta_enabled: bool = False
    email_enabled: bool = False
    sms_twilio_enabled: bool = False

    # --- Chatwoot (inbox and/or WhatsApp channel) --------------------------
    chatwoot_base_url: str | None = None
    chatwoot_account_id: int | None = None
    chatwoot_api_token: OptionalSecret = None
    chatwoot_webhook_secret: OptionalSecret = None
    chatwoot_hmac_token: OptionalSecret = None

    # --- WhatsApp Cloud API (Meta) ----------------------------------------
    meta_verify_token: OptionalSecret = None
    meta_access_token: OptionalSecret = None
    meta_phone_number_id: str | None = None
    meta_app_secret: OptionalSecret = None
    meta_api_version: str = "v21.0"

    # --- SMS (Twilio) ------------------------------------------------------
    twilio_account_sid: OptionalSecret = None
    twilio_auth_token: OptionalSecret = None
    twilio_phone_number: str | None = None
    # Public URL Twilio calls; the signature is computed over it.
    twilio_webhook_url: str | None = None

    # --- Email (IMAP/SMTP polling) ----------------------------------------
    imap_host: str | None = None
    imap_port: int = 993
    imap_user: str | None = None
    imap_password: OptionalSecret = None
    imap_mailbox: str = "INBOX"
    imap_poll_seconds: int = 60
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: OptionalSecret = None
    smtp_starttls: bool = True
    email_from: str | None = None

    # --- Integrations ------------------------------------------------------
    hubspot_api_token: OptionalSecret = None
    google_service_account_json_path: str | None = None
    google_calendar_id: str = "primary"
    erp_base_url: str | None = None
    erp_api_key: OptionalSecret = None
    erp_config_path: str = "config/erp/rest.yaml"
    #: Spreadsheet read by ``ERP_ADAPTER=excel`` (``.xlsx``/``.xlsm`` workbook or CSV/TSV).
    erp_file_path: str | None = None
    #: Spreadsheet id read by ``ERP_ADAPTER=sheets`` (from the sheet URL).
    erp_sheets_spreadsheet_id: str | None = None
    #: Service-account key for the Sheets API; falls back to the Google Calendar one.
    erp_sheets_credentials_file: str | None = None
    #: Seconds a spreadsheet ERP trusts its snapshot before checking it again.
    erp_reload_seconds: int = Field(default=300, ge=0)

    # --- Persistence -------------------------------------------------------
    postgres_dsn: str = "postgresql+asyncpg://agent_kit:agent_kit@postgres:5432/agent_kit"
    redis_url: str = "redis://redis:6379/0"

    # --- Queue batching ----------------------------------------------------
    queue_debounce_seconds: float = 8.0
    queue_batch_size: int = 20

    # --- Observability -----------------------------------------------------
    langsmith_api_key: OptionalSecret = None
    langsmith_tracing: bool = False
    langsmith_project: str = "agent-kit"
    langsmith_endpoint: str = "https://api.smith.langchain.com"

    # --- Business content and follow-ups -----------------------------------
    business_config_dir: str = "config"
    #: Guardrail limits and keyword lists (see ``docs/guardrails.md``).
    guardrails_config_path: str = "config/guardrails.yaml"
    #: Prompt templates (``*.md``), resolved next to ``business_config_dir``.
    prompts_dir: str = "prompts"
    #: IANA zone used by ``NEGOCIO.md`` when the file declares no ``timezone``.
    business_timezone: str = "UTC"
    follow_up_schedule_hours: list[int] = Field(default_factory=lambda: [24, 72, 168])

    # --- External MCP servers ---------------------------------------------
    # JSON list of {name, transport: stdio|http, command?, args?, url?, headers?, env?}.
    # Their tools join the tools registry as "<server>__<tool>" and go through the
    # same PRE/POST hooks and permissions as native tools.
    mcp_servers: list[dict[str, Any]] = Field(default_factory=list)

    # --- Admin API ---------------------------------------------------------
    admin_api_token: OptionalSecret = None

    @field_validator("business_timezone")
    @classmethod
    def _check_business_timezone(cls, value: str) -> str:
        """Reject a zone ``zoneinfo`` cannot resolve, so the schedule never guesses."""
        try:
            ZoneInfo(value)
        except (KeyError, ValueError) as exc:
            raise ValueError(f"business_timezone is not a valid IANA time zone: {value!r}") from exc
        return value

    @model_validator(mode="after")
    def _check_selected_adapters_are_configured(self) -> Settings:
        """Fail fast when an adapter is selected without its credentials."""
        if self.inbox_adapter is InboxAdapter.CHATWOOT or self.chatwoot_enabled:
            self._require(
                "chatwoot",
                chatwoot_base_url=self.chatwoot_base_url,
                chatwoot_account_id=self.chatwoot_account_id,
                chatwoot_api_token=self.chatwoot_api_token,
            )
        if self.crm_adapter is CrmAdapter.CHATWOOT:
            self._require(
                "crm_adapter=chatwoot",
                chatwoot_base_url=self.chatwoot_base_url,
                chatwoot_api_token=self.chatwoot_api_token,
            )
        if self.crm_adapter is CrmAdapter.HUBSPOT:
            self._require("crm_adapter=hubspot", hubspot_api_token=self.hubspot_api_token)
        if self.erp_adapter is ErpAdapter.REST:
            self._require("erp_adapter=rest", erp_base_url=self.erp_base_url)
        if self.erp_adapter is ErpAdapter.EXCEL:
            self._require("erp_adapter=excel", erp_file_path=self.erp_file_path)
            suffix = Path(self.erp_file_path or "").suffix.casefold()
            if suffix not in ERP_FILE_EXTENSIONS:
                raise ValueError(
                    "erp_file_path must be one of "
                    f"{', '.join(sorted(ERP_FILE_EXTENSIONS))}, got {self.erp_file_path!r}"
                )
        if self.erp_adapter is ErpAdapter.SHEETS:
            self._require(
                "erp_adapter=sheets", erp_sheets_spreadsheet_id=self.erp_sheets_spreadsheet_id
            )
            if not self.erp_sheets_credentials:
                raise ValueError(
                    "erp_adapter=sheets requires erp_sheets_credentials_file "
                    "or google_service_account_json_path"
                )
        if self.calendar_adapter is CalendarAdapter.GOOGLE:
            self._require(
                "calendar_adapter=google",
                google_service_account_json_path=self.google_service_account_json_path,
            )
        if self.whatsapp_meta_enabled:
            self._require(
                "whatsapp_meta_enabled=true",
                meta_verify_token=self.meta_verify_token,
                meta_access_token=self.meta_access_token,
                meta_phone_number_id=self.meta_phone_number_id,
                meta_app_secret=self.meta_app_secret,
            )
        if self.sms_twilio_enabled:
            self._require(
                "sms_twilio_enabled=true",
                twilio_account_sid=self.twilio_account_sid,
                twilio_auth_token=self.twilio_auth_token,
                twilio_phone_number=self.twilio_phone_number,
                twilio_webhook_url=self.twilio_webhook_url,
            )
        if self.email_enabled:
            self._require(
                "email_enabled=true",
                imap_host=self.imap_host,
                imap_user=self.imap_user,
                imap_password=self.imap_password,
                smtp_host=self.smtp_host,
                email_from=self.email_from,
            )
        if any(hours <= 0 for hours in self.follow_up_schedule_hours):
            raise ValueError("follow_up_schedule_hours must contain positive hour offsets")
        if self.follow_up_schedule_hours != sorted(self.follow_up_schedule_hours):
            raise ValueError("follow_up_schedule_hours must be sorted in ascending order")
        return self

    def _require(self, context: str, **values: object) -> None:
        missing = [name for name, value in values.items() if value is None or value == ""]
        if missing:
            raise ValueError(f"{context} requires {', '.join(missing)}")

    @property
    def llm_configured(self) -> bool:
        """Whether enough LLM settings are present to build a chat model."""
        return bool(self.llm_api_key or self.llm_base_url)

    @property
    def chatwoot_configured(self) -> bool:
        """Whether the Chatwoot REST API can be called."""
        return bool(self.chatwoot_base_url and self.chatwoot_api_token)

    @property
    def hubspot_configured(self) -> bool:
        """Whether the HubSpot API can be called."""
        return self.hubspot_api_token is not None

    @property
    def google_calendar_configured(self) -> bool:
        """Whether Google Calendar credentials are available."""
        return bool(self.google_service_account_json_path)

    @property
    def erp_rest_configured(self) -> bool:
        """Whether the generic REST ERP can be called."""
        return bool(self.erp_base_url)

    @property
    def erp_configured(self) -> bool:
        """Whether the deployment has an ERP at all (``none`` means it does not)."""
        return self.erp_adapter is not ErpAdapter.NONE

    @property
    def erp_sheets_credentials(self) -> str | None:
        """Service-account key the Sheets API uses, shared with the calendar by default."""
        return self.erp_sheets_credentials_file or self.google_service_account_json_path

    @property
    def email_configured(self) -> bool:
        """Whether IMAP and SMTP accounts are configured."""
        return bool(self.imap_host and self.imap_user and self.smtp_host and self.email_from)

    @property
    def meta_configured(self) -> bool:
        """Whether the Meta Cloud API can send messages."""
        return bool(self.meta_access_token and self.meta_phone_number_id)

    @property
    def twilio_configured(self) -> bool:
        """Whether the Twilio API can send SMS."""
        return bool(self.twilio_account_sid and self.twilio_auth_token and self.twilio_phone_number)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings instance (cached)."""
    return Settings()


__all__ = [
    "ERP_FILE_EXTENSIONS",
    "AppEnv",
    "CalendarAdapter",
    "CrmAdapter",
    "ErpAdapter",
    "InboxAdapter",
    "KnowledgeBaseAdapter",
    "QueueAdapter",
    "Settings",
    "StoreAdapter",
    "get_settings",
]
