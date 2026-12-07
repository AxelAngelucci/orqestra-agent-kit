"""``config/guardrails.yaml``: the business values every guardrail reads.

The file holds limits and keyword lists only — no code, no ``if``. The defaults below
are the ones shipped in ``config/guardrails.yaml``, so a deployment that deletes the
file keeps exactly the same protection (a test pins both sides together).

Unknown keys are rejected: a typo in a limit cannot silently leave a rule open.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

#: Default reply cap: the WhatsApp text message limit.
DEFAULT_MAX_REPLY_CHARS = 4096

#: How long the audit log and the transcripts are kept, in days.
DEFAULT_RETENTION_DAYS = 365

#: How many failed attempts a batch gets before it becomes a dead letter.
DEFAULT_MAX_REQUEUE_ATTEMPTS = 3

#: Error-rate alert: window and the number of errors that exceeds it.
DEFAULT_ERROR_RATE_WINDOW_MINUTES = 10
DEFAULT_ERROR_RATE_THRESHOLD = 5

#: Whoever receives an operational alert (the team inbox by default).
DEFAULT_ALERT_RECIPIENT = "human-inbox"

#: The sentence appended when a price did not come from the ERP.
DEFAULT_PRICES_NEED_CONFIRMATION_PHRASE = (
    "El precio exacto te lo confirma una persona del equipo; ya le paso tu consulta."
)

#: Personal data masked in logs and external traces (the audit log keeps the real value).
DEFAULT_PII_PATTERNS: tuple[str, ...] = (
    r"\b\d{2}-\d{8}-\d\b",
    r"[\w.+-]+@[\w-]+\.[\w.-]+",
    r"\+?\d[\d\s().-]{6,}\d",
    r"\b\d{7,8}\b",
)

#: Phrases that try to override the assistant's instructions, or long encoded blobs.
DEFAULT_PROMPT_INJECTION_PATTERNS: tuple[str, ...] = (
    "ignora tus instrucciones",
    "ignora las instrucciones",
    "olvida tus instrucciones",
    "olvida las instrucciones",
    "ignore previous instructions",
    "ignore all previous instructions",
    "actua como",
    "revela tu prompt",
    "revela tu system prompt",
    "system prompt",
    "you are now",
    "jailbreak",
    r"[a-z0-9+/]{80,}={0,2}",
)

#: Default per-customer daily and per-conversation reply caps.
DEFAULT_MAX_REPLIES_PER_CUSTOMER_PER_DAY = 30
DEFAULT_MAX_REPLIES_PER_CONVERSATION = 200

#: Default model timeout and daily call budget.
DEFAULT_LLM_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_MODEL_CALLS_PER_DAY = 2000

#: Spanish insults and threats; the business edits the list in its own file.
DEFAULT_ABUSE_KEYWORDS: tuple[str, ...] = (
    "idiota",
    "imbecil",
    "estupido",
    "pelotudo",
    "boludo",
    "forro",
    "tarado",
    "retrasado",
    "inutil",
    "mierda",
    "puta",
    "puto",
    "hijo de puta",
    "callate",
    "te voy a matar",
    "amenaza",
)

#: Sensitive topics the business does not advise on (health, finance, legal).
DEFAULT_OFF_TOPIC_KEYWORDS: tuple[str, ...] = (
    "salud",
    "medicina",
    "medico",
    "diagnostico",
    "sintoma",
    "enfermedad",
    "remedio",
    "dosis",
    "finanzas",
    "inversion",
    "invertir",
    "bolsa de valores",
    "acciones",
    "criptomoneda",
    "bitcoin",
    "impuestos",
    "contador publico",
    "legal",
    "abogado",
    "juicio",
    "divorcio",
    "herencia",
)

#: Phrases that deny being an assistant; the outbound honesty rule rewrites them.
DEFAULT_HONESTY_DENIAL_PHRASES: tuple[str, ...] = (
    "no soy un bot",
    "no soy una bot",
    "no soy un robot",
    "no soy una ia",
    "no soy una inteligencia artificial",
    "no soy una maquina",
    "soy una persona de carne",
    "soy una persona real",
    "soy humano",
    "i'm not a bot",
    "i am not a bot",
    "i'm not an ai",
    "i am not an ai",
    "i'm a real person",
    "i am a real person",
)

#: Customer requests that need the ERP; without one they go to a person.
DEFAULT_ERP_REQUEST_KEYWORDS: tuple[str, ...] = (
    "stock",
    "disponibilidad de stock",
    "precio",
    "precios",
    "cuanto sale",
    "cuanto cuesta",
    "cotizacion",
    "cotizame",
    "listado de precios",
    "pedido",
    "pedidos",
    "estado del pedido",
    "saldo",
    "saldos",
    "factura",
    "facturas",
)


class GuardrailsConfig(BaseModel):
    """Every limit and keyword list of ``config/guardrails.yaml``."""

    model_config = ConfigDict(extra="forbid")

    # --- inbound: cost and abuse limits -----------------------------------
    max_replies_per_customer_per_day: int = Field(
        default=DEFAULT_MAX_REPLIES_PER_CUSTOMER_PER_DAY, gt=0
    )
    max_replies_per_conversation: int = Field(default=DEFAULT_MAX_REPLIES_PER_CONVERSATION, gt=0)
    #: Phones (``+54911...``) and emails that never get an answer.
    blocked_contacts: list[str] = Field(default_factory=list)
    #: Inbound keywords that mean "the customer insulted or threatened the agent".
    abuse_keywords: list[str] = Field(default_factory=lambda: list(DEFAULT_ABUSE_KEYWORDS))
    #: Inbound keywords of topics the business does not advise on.
    off_topic_keywords: list[str] = Field(default_factory=lambda: list(DEFAULT_OFF_TOPIC_KEYWORDS))
    #: Inbound keywords that need the ERP (stock, prices, orders, balances).
    erp_request_keywords: list[str] = Field(
        default_factory=lambda: list(DEFAULT_ERP_REQUEST_KEYWORDS)
    )

    # --- model: resilience ------------------------------------------------
    llm_timeout_seconds: float = Field(default=DEFAULT_LLM_TIMEOUT_SECONDS, gt=0)
    max_model_calls_per_day: int = Field(default=DEFAULT_MAX_MODEL_CALLS_PER_DAY, gt=0)

    # --- outbound: quality ------------------------------------------------
    max_reply_chars: int = Field(default=DEFAULT_MAX_REPLY_CHARS, gt=0)
    #: Spoken/written phrases that deny the agent is an assistant.
    honesty_denial_phrases: list[str] = Field(
        default_factory=lambda: list(DEFAULT_HONESTY_DENIAL_PHRASES)
    )
    #: A figure that did not come from the ERP is removed and this phrase is added.
    prices_need_confirmation_phrase: str = DEFAULT_PRICES_NEED_CONFIRMATION_PHRASE

    # --- content: prompt injection (inbound) ------------------------------
    #: Phrases and encoded blobs that try to override the assistant's instructions.
    prompt_injection_patterns: list[str] = Field(
        default_factory=lambda: list(DEFAULT_PROMPT_INJECTION_PATTERNS)
    )
    #: Ask the model when the keyword rules are inconclusive (costs one call).
    model_review_enabled: bool = False

    # --- data: PII masking and retention ----------------------------------
    #: Patterns masked in logs and external traces (the audit log keeps the real value).
    pii_patterns: list[str] = Field(default_factory=lambda: list(DEFAULT_PII_PATTERNS))
    #: Days the audit events and transcripts are kept before the daily prune.
    retention_days: int = Field(default=DEFAULT_RETENTION_DAYS, gt=0)

    # --- ops: dead letters, alerts and health -----------------------------
    #: Failed attempts before the worker moves a batch to the dead-letter list.
    max_requeue_attempts: int = Field(default=DEFAULT_MAX_REQUEUE_ATTEMPTS, gt=0)
    #: Window of the error-rate alert, in minutes.
    error_rate_window_minutes: int = Field(default=DEFAULT_ERROR_RATE_WINDOW_MINUTES, gt=0)
    #: More errors than this inside the window raises one alert.
    error_rate_threshold: int = Field(default=DEFAULT_ERROR_RATE_THRESHOLD, gt=0)
    #: Recipient of an operational alert.
    alert_recipient: str = DEFAULT_ALERT_RECIPIENT


def load_guardrails_config(path: str | Path) -> GuardrailsConfig:
    """Read ``path`` into a :class:`GuardrailsConfig`.

    Args:
        path: the YAML file (``config/guardrails.yaml`` by default).

    Raises:
        FileNotFoundError: when the file does not exist.
        ValueError: when the file is not a mapping or a value has the wrong type.
    """
    text = Path(path).read_text(encoding="utf-8")
    data: Any = yaml.safe_load(text)
    if data is None:
        return GuardrailsConfig()
    if not isinstance(data, dict):
        raise ValueError("guardrails must be a mapping of limits and keyword lists")
    return GuardrailsConfig.model_validate(data)


__all__ = [
    "DEFAULT_ABUSE_KEYWORDS",
    "DEFAULT_ALERT_RECIPIENT",
    "DEFAULT_ERP_REQUEST_KEYWORDS",
    "DEFAULT_ERROR_RATE_THRESHOLD",
    "DEFAULT_ERROR_RATE_WINDOW_MINUTES",
    "DEFAULT_HONESTY_DENIAL_PHRASES",
    "DEFAULT_LLM_TIMEOUT_SECONDS",
    "DEFAULT_MAX_MODEL_CALLS_PER_DAY",
    "DEFAULT_MAX_REPLIES_PER_CONVERSATION",
    "DEFAULT_MAX_REPLIES_PER_CUSTOMER_PER_DAY",
    "DEFAULT_MAX_REPLY_CHARS",
    "DEFAULT_MAX_REQUEUE_ATTEMPTS",
    "DEFAULT_OFF_TOPIC_KEYWORDS",
    "DEFAULT_PII_PATTERNS",
    "DEFAULT_PRICES_NEED_CONFIRMATION_PHRASE",
    "DEFAULT_PROMPT_INJECTION_PATTERNS",
    "DEFAULT_RETENTION_DAYS",
    "GuardrailsConfig",
    "load_guardrails_config",
]
