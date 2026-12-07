"""The outbound guardrails: the honesty rule and the reply length cap."""

from __future__ import annotations

from tests.unit.guardrails.support import context

from agent_kit.guardrails.outbound.honesty import Honesty
from agent_kit.guardrails.outbound.length import ReplyLength, truncate


class TestReplyLength:
    async def test_a_short_reply_is_permitted(self) -> None:
        decision = await ReplyLength(100).evaluate(context(text=None, reply="Hola, ¿qué buscás?"))

        assert decision.action == "permit"
        assert decision.reason == "within_limit"

    async def test_a_long_reply_is_truncated_at_a_sentence_boundary(self) -> None:
        text = "Primera oración corta. Segunda oración que tampoco es larga. Tercera cola."
        decision = await ReplyLength(40).evaluate(context(text=None, reply=text))

        assert decision.action == "modify"
        assert decision.reason == "reply_too_long"
        assert decision.severity == "warning"
        assert decision.modified == "Primera oración corta."
        assert len(str(decision.modified)) <= 40

    async def test_the_boundary_predicate_keeps_complete_sentences(self) -> None:
        assert truncate("Hola. ¿Todo bien? Sí.", 20) == "Hola. ¿Todo bien?"
        assert truncate("Uno! Dos! Tres! Cuatro!", 12) == "Uno! Dos!"
        assert truncate("Primera linea\nSegunda linea\nTercera", 28) == (
            "Primera linea\nSegunda linea"
        )

    async def test_without_a_boundary_it_cuts_at_the_limit(self) -> None:
        assert truncate("x" * 5000, 10) == "x" * 10

    async def test_the_shipped_default_is_the_whatsapp_limit(self) -> None:
        from agent_kit.guardrails.loader import GuardrailsConfig

        assert ReplyLength(GuardrailsConfig().max_reply_chars).max_chars == 4096
        decision = await ReplyLength(4096).evaluate(context(text=None, reply="a" * 4097))

        assert decision.action == "modify"
        assert len(str(decision.modified)) == 4096


class TestHonesty:
    async def test_an_honest_reply_is_permitted(self) -> None:
        decision = await Honesty(["no soy un bot"]).evaluate(
            context(text=None, reply="Sí, soy el asistente digital del equipo.")
        )

        assert decision.action == "permit"
        assert decision.reason == "honest_reply"

    async def test_asking_for_another_draft_when_the_composer_is_available(self) -> None:
        decision = await Honesty(["no soy un bot"]).evaluate(
            context(text=None, reply="No soy un bot, soy Martín.", can_recompose=True)
        )

        assert decision.action == "modify"
        assert decision.reason == "honesty_denial"
        assert decision.severity == "warning"
        assert decision.modified is None

    async def test_a_denial_that_survives_the_rewrite_hands_off(self) -> None:
        decision = await Honesty(["no soy un bot"]).evaluate(
            context(
                text=None,
                reply="No soy un bot, soy Martín.",
                can_recompose=True,
                compose_retries=1,
            )
        )

        assert decision.action == "handoff"
        assert decision.reason == "honesty_denial"
        assert decision.severity == "critical"

    async def test_a_denial_without_a_recomposer_hands_off_directly(self) -> None:
        decision = await Honesty(["i'm not a bot"]).evaluate(
            context(text=None, reply="I'm not a bot, I'm a real person.")
        )

        assert decision.action == "handoff"

    async def test_the_english_phrases_of_the_shipped_list_fire(self) -> None:
        from agent_kit.guardrails.loader import DEFAULT_HONESTY_DENIAL_PHRASES

        decision = await Honesty(DEFAULT_HONESTY_DENIAL_PHRASES).evaluate(
            context(text=None, reply="I AM NOT AN AI")
        )

        assert decision.action == "handoff"
