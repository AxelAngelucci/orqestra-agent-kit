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
    "DEFAULT_ERP_REQUEST_KEYWORDS",
    "DEFAULT_HONESTY_DENIAL_PHRASES",
    "DEFAULT_LLM_TIMEOUT_SECONDS",
    "DEFAULT_MAX_MODEL_CALLS_PER_DAY",
    "DEFAULT_MAX_REPLIES_PER_CONVERSATION",
    "DEFAULT_MAX_REPLIES_PER_CUSTOMER_PER_DAY",
    "DEFAULT_MAX_REPLY_CHARS",
    "DEFAULT_OFF_TOPIC_KEYWORDS",
    "GuardrailsConfig",
    "load_guardrails_config",
]
