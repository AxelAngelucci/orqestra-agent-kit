"""Unit tests for the pydantic-settings ``Settings`` object."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agent_kit.config import (
    CalendarAdapter,
    CrmAdapter,
    ErpAdapter,
    InboxAdapter,
    KnowledgeBaseAdapter,
    QueueAdapter,
    Settings,
    StoreAdapter,
    get_settings,
)


class TestDefaults:
    def test_defaults_run_with_in_memory_adapters_only(self) -> None:
        settings = Settings(_env_file=None)

        assert settings.llm_provider == "openai"
        assert settings.llm_model
        assert settings.llm_api_key is None
        assert settings.llm_base_url is None
        assert settings.crm_adapter is CrmAdapter.MEMORY
        assert settings.erp_adapter is ErpAdapter.MEMORY
        assert settings.calendar_adapter is CalendarAdapter.MEMORY
        assert settings.kb_adapter is KnowledgeBaseAdapter.MEMORY
        assert settings.store_adapter is StoreAdapter.MEMORY
        assert settings.queue_adapter is QueueAdapter.MEMORY
        assert settings.inbox_adapter is InboxAdapter.NONE

    def test_all_channels_are_disabled_by_default(self) -> None:
        settings = Settings(_env_file=None)

        assert settings.chatwoot_enabled is False
        assert settings.whatsapp_meta_enabled is False
        assert settings.email_enabled is False
        assert settings.sms_twilio_enabled is False

    def test_defaults_match_the_docker_compose_topology(self) -> None:
        settings = Settings(_env_file=None)

        assert settings.postgres_dsn.startswith("postgresql+asyncpg://")
        assert "@postgres:5432/" in settings.postgres_dsn
        assert settings.redis_url == "redis://redis:6379/0"

    def test_queue_and_follow_up_defaults(self) -> None:
        settings = Settings(_env_file=None)

        assert settings.queue_debounce_seconds == 8.0
        assert settings.queue_batch_size == 20
        assert settings.follow_up_schedule_hours == [24, 72, 168]

    def test_business_and_tracing_defaults(self) -> None:
        settings = Settings(_env_file=None)

        assert settings.business_config_dir == "config"
        assert settings.guardrails_config_path == "config/guardrails.yaml"
        assert settings.langsmith_tracing is False
        assert settings.langsmith_api_key is None

    def test_secret_fields_default_to_none(self) -> None:
        settings = Settings(_env_file=None)

        assert settings.chatwoot_api_token is None
        assert settings.chatwoot_webhook_secret is None
        assert settings.chatwoot_hmac_token is None
        assert settings.meta_access_token is None
        assert settings.twilio_auth_token is None
        assert settings.imap_password is None
        assert settings.smtp_password is None
        assert settings.hubspot_api_token is None
        assert settings.google_service_account_json_path is None


class TestEnvironmentLoading:
    def test_env_vars_override_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LLM_MODEL", "gpt-4.1-mini")
        monkeypatch.setenv("CRM_ADAPTER", "hubspot")
        monkeypatch.setenv("HUBSPOT_API_TOKEN", "hubspot-token")
        monkeypatch.setenv("QUEUE_BATCH_SIZE", "5")

        settings = Settings(_env_file=None)

        assert settings.llm_model == "gpt-4.1-mini"
        assert settings.crm_adapter is CrmAdapter.HUBSPOT
        assert settings.hubspot_api_token is not None
        assert settings.hubspot_api_token.get_secret_value() == "hubspot-token"
        assert settings.queue_batch_size == 5

    def test_the_guardrails_path_can_be_overridden(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GUARDRAILS_CONFIG_PATH", "/srv/guardrails.yaml")

        assert Settings(_env_file=None).guardrails_config_path == "/srv/guardrails.yaml"

    def test_follow_up_schedule_is_parsed_from_json(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FOLLOW_UP_SCHEDULE_HOURS", "[1, 2, 3]")

        assert Settings(_env_file=None).follow_up_schedule_hours == [1, 2, 3]

    def test_urls_and_tokens_are_read_from_the_environment(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("INBOX_ADAPTER", "chatwoot")
        monkeypatch.setenv("CHATWOOT_ENABLED", "true")
        monkeypatch.setenv("CHATWOOT_BASE_URL", "https://chatwoot.example.com")
        monkeypatch.setenv("CHATWOOT_API_TOKEN", "api-token")
        monkeypatch.setenv("CHATWOOT_ACCOUNT_ID", "1")
        monkeypatch.setenv("CHATWOOT_WEBHOOK_SECRET", "webhook-secret")
        monkeypatch.setenv("CHATWOOT_HMAC_TOKEN", "hmac-token")

        settings = Settings(_env_file=None)

        assert settings.inbox_adapter is InboxAdapter.CHATWOOT
        assert settings.chatwoot_enabled is True
        assert settings.chatwoot_base_url == "https://chatwoot.example.com"
        assert settings.chatwoot_account_id == 1
        assert settings.chatwoot_configured is True
        assert settings.chatwoot_hmac_token is not None
        assert settings.chatwoot_hmac_token.get_secret_value() == "hmac-token"

    def test_unknown_environment_variables_are_ignored(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SOME_UNRELATED_VARIABLE", "value")

        assert Settings(_env_file=None).llm_provider == "openai"

    def test_invalid_adapter_name_is_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CRM_ADAPTER", "salesforce")

        with pytest.raises(ValidationError, match="crm_adapter"):
            Settings(_env_file=None)

    def test_invalid_number_is_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("QUEUE_BATCH_SIZE", "many")

        with pytest.raises(ValidationError, match="queue_batch_size"):
            Settings(_env_file=None)


class TestFailFastValidation:
    def test_chatwoot_inbox_requires_credentials(self) -> None:
        with pytest.raises(ValidationError, match="chatwoot_base_url"):
            Settings(_env_file=None, inbox_adapter=InboxAdapter.CHATWOOT)

    def test_hubspot_crm_requires_a_token(self) -> None:
        with pytest.raises(ValidationError, match="hubspot_api_token"):
            Settings(_env_file=None, crm_adapter=CrmAdapter.HUBSPOT)

    def test_chatwoot_crm_requires_credentials(self) -> None:
        with pytest.raises(ValidationError, match="chatwoot"):
            Settings(_env_file=None, crm_adapter=CrmAdapter.CHATWOOT)

    def test_google_calendar_requires_a_service_account(self) -> None:
        with pytest.raises(ValidationError, match="google_service_account_json_path"):
            Settings(_env_file=None, calendar_adapter=CalendarAdapter.GOOGLE)

    def test_rest_erp_requires_a_base_url(self) -> None:
        with pytest.raises(ValidationError, match="erp_base_url"):
            Settings(_env_file=None, erp_adapter=ErpAdapter.REST)

    def test_complete_configuration_is_accepted(self) -> None:
        settings = Settings(
            _env_file=None,
            inbox_adapter=InboxAdapter.CHATWOOT,
            chatwoot_enabled=True,
            chatwoot_base_url="https://chatwoot.example.com",
            chatwoot_api_token="api-token",
            chatwoot_account_id=1,
            crm_adapter=CrmAdapter.HUBSPOT,
            hubspot_api_token="hubspot-token",
        )

        assert settings.hubspot_configured is True


class TestSecrecy:
    def test_secrets_are_masked_in_the_model_repr(self) -> None:
        settings = Settings(
            _env_file=None,
            llm_api_key="llm-secret",
            chatwoot_api_token="chatwoot-secret",
            hubspot_api_token="hubspot-secret",
        )

        rendered = repr(settings)
        assert "llm-secret" not in rendered
        assert "chatwoot-secret" not in rendered
        assert "hubspot-secret" not in rendered
        assert settings.llm_api_key is not None
        assert settings.llm_api_key.get_secret_value() == "llm-secret"

    def test_validation_errors_do_not_echo_secrets(self) -> None:
        with pytest.raises(ValidationError) as excinfo:
            Settings(_env_file=None, llm_api_key="llm-secret", queue_batch_size="many")  # type: ignore[arg-type]

        assert "llm-secret" not in str(excinfo.value)

    def test_missing_llm_key_is_not_an_error(self) -> None:
        assert Settings(_env_file=None).llm_configured is False

    def test_blank_secret_is_treated_as_unset(self) -> None:
        settings = Settings(_env_file=None, llm_api_key="", hubspot_api_token="  ")

        assert settings.llm_api_key is None
        assert settings.hubspot_api_token is None
        assert settings.llm_configured is False


class TestSettingsCache:
    def test_get_settings_returns_a_cached_instance(self) -> None:
        assert get_settings() is get_settings()

    def test_cache_can_be_cleared(self) -> None:
        first = get_settings()
        get_settings.cache_clear()

        assert get_settings() is not first


class TestBusinessTimezone:
    def test_defaults_to_utc(self) -> None:
        assert Settings(_env_file=None).business_timezone == "UTC"

    def test_an_iana_name_is_accepted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("BUSINESS_TIMEZONE", "America/Argentina/Buenos_Aires")

        assert Settings(_env_file=None).business_timezone == "America/Argentina/Buenos_Aires"

    def test_an_unknown_zone_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="business_timezone"):
            Settings(_env_file=None, business_timezone="Marte/Olympus")


class TestErpOptions:
    def test_the_available_erp_adapters(self) -> None:
        assert {adapter.value for adapter in ErpAdapter} == {
            "memory",
            "none",
            "excel",
            "sheets",
            "rest",
        }

    def test_none_needs_no_credentials(self) -> None:
        settings = Settings(_env_file=None, erp_adapter=ErpAdapter.NONE)

        assert settings.erp_file_path is None
        assert settings.erp_sheets_spreadsheet_id is None
        assert settings.erp_configured is False

    def test_any_other_erp_adapter_counts_as_configured(self) -> None:
        assert Settings(_env_file=None).erp_configured is True

    def test_excel_requires_a_file_path(self) -> None:
        with pytest.raises(ValidationError, match="erp_file_path"):
            Settings(_env_file=None, erp_adapter=ErpAdapter.EXCEL)

    def test_excel_requires_a_spreadsheet_extension(self) -> None:
        with pytest.raises(ValidationError, match="erp_file_path"):
            Settings(_env_file=None, erp_adapter=ErpAdapter.EXCEL, erp_file_path="stock.json")

    def test_excel_accepts_a_csv(self) -> None:
        settings = Settings(
            _env_file=None,
            erp_adapter=ErpAdapter.EXCEL,
            erp_file_path="config/erp/productos.example.csv",
        )

        assert settings.erp_file_path == "config/erp/productos.example.csv"

    def test_sheets_requires_a_spreadsheet_id(self) -> None:
        with pytest.raises(ValidationError, match="erp_sheets_spreadsheet_id"):
            Settings(_env_file=None, erp_adapter=ErpAdapter.SHEETS)

    def test_sheets_requires_credentials(self) -> None:
        with pytest.raises(ValidationError, match="erp_sheets_credentials_file"):
            Settings(
                _env_file=None,
                erp_adapter=ErpAdapter.SHEETS,
                erp_sheets_spreadsheet_id="sheet-123",
            )

    def test_sheets_credentials_fall_back_to_the_google_service_account(self) -> None:
        settings = Settings(
            _env_file=None,
            erp_adapter=ErpAdapter.SHEETS,
            erp_sheets_spreadsheet_id="sheet-123",
            google_service_account_json_path="/srv/google.json",
        )

        assert settings.erp_sheets_credentials == "/srv/google.json"

    def test_sheets_prefers_its_own_credentials_file(self) -> None:
        settings = Settings(
            _env_file=None,
            erp_adapter=ErpAdapter.SHEETS,
            erp_sheets_spreadsheet_id="sheet-123",
            erp_sheets_credentials_file="/srv/sheets.json",
            google_service_account_json_path="/srv/google.json",
        )

        assert settings.erp_sheets_credentials == "/srv/sheets.json"

    def test_reload_seconds_default_to_five_minutes(self) -> None:
        assert Settings(_env_file=None).erp_reload_seconds == 300

    def test_reload_seconds_cannot_be_negative(self) -> None:
        with pytest.raises(ValidationError, match="erp_reload_seconds"):
            Settings(_env_file=None, erp_reload_seconds=-1)
