"""The deterministic content rules: abuse, off topic and the ERP coverage rule."""

from __future__ import annotations

from tests.unit.guardrails.support import context

from agent_kit.config import ErpAdapter, Settings
from agent_kit.guardrails.content.abuse import Abuse
from agent_kit.guardrails.content.keywords import KeywordSet, normalize
from agent_kit.guardrails.content.off_topic import OffTopic
from agent_kit.guardrails.loader import DEFAULT_ERP_REQUEST_KEYWORDS
from agent_kit.guardrails.tool.erp_availability import ErpAvailability


class TestAbuse:
    async def test_an_insult_hands_the_conversation_over(self) -> None:
        decision = await Abuse(["estupido", "idiota"]).evaluate(
            context(text="sos un idiota, contestame")
        )

        assert decision.action == "handoff"
        assert decision.reason == "abuse"
        assert decision.severity == "warning"
        assert decision.guardrail == "abuse"

    async def test_accents_and_case_do_not_hide_an_insult(self) -> None:
        decision = await Abuse(["estupido"]).evaluate(context(text="SOS UN ESTÚPIDO"))

        assert decision.action == "handoff"

    async def test_a_threat_hands_the_conversation_over(self) -> None:
        decision = await Abuse(["te voy a matar"]).evaluate(
            context(text="Te voy a matar si no me contestás")
        )

        assert decision.action == "handoff"

    async def test_a_clean_message_is_permitted(self) -> None:
        decision = await Abuse(["idiota"]).evaluate(context(text="¿tenés camionetas?"))

        assert decision.action == "permit"
        assert decision.reason == "no_abuse"

    async def test_whole_words_only(self) -> None:
        decision = await Abuse(["forro"]).evaluate(context(text="el forro interior del asiento"))

        assert decision.action == "handoff"  # the word is there, even inside a sentence

    async def test_a_word_inside_another_word_does_not_fire(self) -> None:
        decision = await Abuse(["puta"]).evaluate(context(text="la disputa por el precio"))

        assert decision.action == "permit"

    def test_an_entry_may_be_a_regular_expression(self) -> None:
        matcher = KeywordSet([r"insult\w+"])

        assert matcher.match("te mando un insulto") == r"insult\w+"


class TestOffTopic:
    async def test_a_health_question_is_escalated(self) -> None:
        decision = await OffTopic(["salud", "medicina"]).evaluate(
            context(text="¿me recomendás algo para la salud?")
        )

        assert decision.action == "handoff"
        assert decision.reason == "off_topic"

    async def test_a_legal_question_is_escalated(self) -> None:
        decision = await OffTopic(["abogado", "juicio"]).evaluate(
            context(text="necesito un abogado para el juicio")
        )

        assert decision.action == "handoff"

    async def test_a_question_inside_the_business_scope_is_permitted(self) -> None:
        decision = await OffTopic(["salud", "abogado"]).evaluate(
            context(text="quiero reservar un test drive")
        )

        assert decision.action == "permit"
        assert decision.reason == "in_scope"

    def test_normalize_drops_accents_and_case(self) -> None:
        assert normalize("Diagnóstico MÉDICO") == "diagnostico medico"


class TestErpAvailability:
    async def test_without_an_erp_a_price_question_hands_off(self) -> None:
        guard = ErpAvailability(DEFAULT_ERP_REQUEST_KEYWORDS)
        settings = Settings(_env_file=None, erp_adapter=ErpAdapter.NONE)

        decision = await guard.evaluate(
            context(text="¿cuánto sale la camioneta?", settings=settings)
        )

        assert decision.action == "handoff"
        assert decision.reason == "erp_unavailable"
        assert decision.severity == "warning"

    async def test_a_stock_question_without_an_erp_hands_off(self) -> None:
        settings = Settings(_env_file=None, erp_adapter=ErpAdapter.NONE)

        decision = await ErpAvailability(DEFAULT_ERP_REQUEST_KEYWORDS).evaluate(
            context(text="¿tenés stock de la camioneta?", settings=settings)
        )

        assert decision.action == "handoff"

    async def test_with_an_erp_the_same_question_is_answered(self) -> None:
        decision = await ErpAvailability(DEFAULT_ERP_REQUEST_KEYWORDS).evaluate(
            context(text="¿cuánto sale la camioneta?", settings=Settings(_env_file=None))
        )

        assert decision.action == "permit"
        assert decision.reason == "erp_configured"

    async def test_a_greeting_without_an_erp_is_permitted(self) -> None:
        settings = Settings(_env_file=None, erp_adapter=ErpAdapter.NONE)

        decision = await ErpAvailability(DEFAULT_ERP_REQUEST_KEYWORDS).evaluate(
            context(text="hola, quería consultar por un turno", settings=settings)
        )

        assert decision.action == "permit"
        assert decision.reason == "no_erp_request"

    async def test_without_settings_nothing_is_escalated(self) -> None:
        decision = await ErpAvailability(DEFAULT_ERP_REQUEST_KEYWORDS).evaluate(
            context(text="precio", settings=None)
        )

        assert decision.action == "permit"
