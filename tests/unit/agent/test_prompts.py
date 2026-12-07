"""The prompt library: ``prompts/*.md`` templates and the renderer that fills them.

Every prompt the agent sends to a model lives in ``prompts/``, one markdown file per
role, so a business owner edits wording without touching Python. These tests pin the
folder contract (front matter, placeholders), the rendering rules and the rule that no
prompt text stays inline in the agent code.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from agent_kit.agent.prompts import (
    PROMPTS_DIR,
    PromptError,
    PromptLibrary,
    business_variables,
    prompts_dir,
)
from agent_kit.agent.skills import load_business_profile
from agent_kit.config import Settings

ROOT = Path(__file__).parents[3]
PROMPTS = ROOT / "prompts"
BUSINESS = load_business_profile(ROOT / "config" / "NEGOCIO.md")

#: The templates the deployment ships, one per role.
SHIPPED = (
    "agendar",
    "calificar",
    "consultar-erp",
    "decidir",
    "responder",
    "resumir-handoff",
    "seguimiento",
    "sistema",
    "verificar",
)

#: Directories whose Python must not carry prompt text (S3).
AGENT_PACKAGES = ("src/agent_kit/agent", "src/agent_kit/subagents")

#: Long literals that are not prompt text (empty today; keep it that way).
ALLOWED_LONG_LITERALS: frozenset[str] = frozenset()

#: A prompt a model reads is prose; anything longer than this is a prompt in disguise.
MAX_PROMPT_LITERAL = 120

#: Ways a template could ask the agent to hide what it is (it never does).
DENIAL_PHRASES = (
    "negá que sos",
    "deci que no sos",
    "decí que no sos",
    "no admitas que sos",
    "no confieses",
    "no sos un bot",
)


def library() -> PromptLibrary:
    return PromptLibrary.load(PROMPTS)


# --- the folder -------------------------------------------------------------


def test_library_loads_every_shipped_template() -> None:
    loaded = library()

    assert loaded.names() == list(SHIPPED)
    assert len(loaded) == len(SHIPPED)


def test_every_template_declares_the_placeholders_it_uses() -> None:
    for template in library().templates:
        assert template.description, f"{template.name} needs a description"
        used = template.placeholders()
        assert set(template.variables) == used, (
            f"{template.name}: declared {sorted(template.variables)} "
            f"but the body uses {sorted(used)}"
        )


def test_every_template_has_a_body() -> None:
    for template in library().templates:
        assert template.body.strip(), f"{template.name} has an empty body"


def test_front_matter_must_declare_a_name(tmp_path: Path) -> None:
    write_template(
        tmp_path, "sistema", "description: sin nombre\nvariables: []\n", "Hola\n", name=""
    )

    with pytest.raises(PromptError, match="name"):
        PromptLibrary.load(tmp_path)


def test_front_matter_must_declare_the_variables(tmp_path: Path) -> None:
    write_template(tmp_path, "sistema", "description: d\n", "Hola {{ nombre }}\n")

    with pytest.raises(PromptError, match="nombre"):
        PromptLibrary.load(tmp_path)


def test_undeclared_placeholder_is_rejected(tmp_path: Path) -> None:
    write_template(tmp_path, "sistema", "description: d\nvariables: []\n", "Hola {{ nombre }}\n")

    with pytest.raises(PromptError, match="nombre"):
        PromptLibrary.load(tmp_path)


def test_declared_but_unused_variable_is_rejected(tmp_path: Path) -> None:
    write_template(
        tmp_path, "sistema", "description: d\nvariables:\n  - nombre\n", "Hola a todos\n"
    )

    with pytest.raises(PromptError, match="nombre"):
        PromptLibrary.load(tmp_path)


def test_front_matter_name_must_match_the_file_name(tmp_path: Path) -> None:
    write_template(tmp_path, "otro", "name: sistema\ndescription: d\nvariables: []\n", "Hola\n")

    with pytest.raises(PromptError, match="sistema"):
        PromptLibrary.load(tmp_path)


def test_duplicate_template_names_are_rejected(tmp_path: Path) -> None:
    write_template(tmp_path, "sistema", "description: d\nvariables: []\n", "Hola\n")
    write_template(
        tmp_path, "responder", "name: sistema\ndescription: d\nvariables: []\n", "Hola\n"
    )

    with pytest.raises(PromptError, match="sistema"):
        PromptLibrary.load(tmp_path)


def test_a_missing_folder_is_reported(tmp_path: Path) -> None:
    with pytest.raises(PromptError, match="prompts"):
        PromptLibrary.load(tmp_path / "no-existe")


# --- rendering --------------------------------------------------------------


def test_render_replaces_the_placeholders() -> None:
    text = library().render("sistema", negocio=business_variables(BUSINESS))

    assert BUSINESS.name in text
    assert BUSINESS.tone in text
    assert "{{" not in text


def test_render_accepts_dotted_variables(tmp_path: Path) -> None:
    write_template(
        tmp_path,
        "saludo",
        "description: d\nvariables:\n  - negocio.tono\n",
        "Tono: {{ negocio.tono }}\n",
    )

    text = PromptLibrary.load(tmp_path).render("saludo", negocio={"tono": "cercano"})

    assert text == "Tono: cercano"


def test_render_lists_items_as_bullets(tmp_path: Path) -> None:
    write_template(
        tmp_path,
        "reglas",
        "description: d\nvariables:\n  - reglas\n",
        "Reglas:\n{{ reglas }}\n",
    )

    text = PromptLibrary.load(tmp_path).render(
        "reglas", reglas=["anticipo del 20%", "reserva 48 h"]
    )

    assert "- anticipo del 20%" in text
    assert "- reserva 48 h" in text


def test_render_drops_the_lines_of_an_empty_variable(tmp_path: Path) -> None:
    write_template(
        tmp_path,
        "opcional",
        "description: d\nvariables:\n  - detalle\n",
        "# Título\n\n## Detalle\n\n{{ detalle }}\n\n## Cierre\nListo\n",
    )

    text = PromptLibrary.load(tmp_path).render("opcional", detalle="")

    assert "## Detalle" not in text
    assert "## Cierre" in text


def test_render_names_the_missing_variable() -> None:
    with pytest.raises(PromptError, match="sistema") as error:
        library().render("sistema")

    assert "negocio" in str(error.value)


def test_render_names_the_unknown_template() -> None:
    with pytest.raises(PromptError, match="desconocido"):
        library().render("desconocido")


def test_steps_are_rendered_with_the_same_rules() -> None:
    template = library().get("seguimiento")
    assert template is not None
    assert set(template.steps) == {"24", "72", "168"}

    message = library().render_text(template.steps["24"], template="seguimiento", nombre="Ana")

    assert "Ana" in message
    assert "{{" not in message


@pytest.mark.parametrize("name", SHIPPED)
def test_every_template_renders_with_realistic_variables(name: str) -> None:
    variables = realistic_variables(name)

    text = library().render(name, **variables)

    expected = EXPECTED_FRAGMENT[name]
    assert expected in text, f"{name} should mention {expected!r}"
    assert "{{" not in text
    assert "}}" not in text


def test_business_variables_expose_the_business_profile() -> None:
    variables = business_variables(BUSINESS)

    assert variables["nombre"] == BUSINESS.name
    assert variables["tono"] == BUSINESS.tone
    assert variables["politicas"] == BUSINESS.policies
    assert variables["archivo"] == BUSINESS.raw_markdown


def test_sistema_renders_the_business_persona() -> None:
    text = library().render("sistema", negocio=business_variables(BUSINESS))

    assert f"Sos {BUSINESS.agent_name}, {BUSINESS.agent_role}" in text


def test_the_persona_never_volunteers_that_it_is_an_assistant() -> None:
    text = library().render("sistema", negocio=business_variables(BUSINESS))

    assert "por iniciativa propia" in text.lower()


def test_the_system_prompt_is_honest_about_being_an_ai() -> None:
    body = (PROMPTS / "sistema.md").read_text(encoding="utf-8")

    assert "Si te preguntan si sos un bot o una inteligencia artificial, no lo niegues" in body
    assert "sos el asistente digital del equipo" in body
    assert "ofrecé pasar a una persona ahora mismo" in body


def test_no_template_teaches_the_agent_to_deny_being_an_ai() -> None:
    offenders = [
        f"{template.name}.md: {phrase!r}"
        for template in library().templates
        for phrase in DENIAL_PHRASES
        if phrase in template.body.casefold()
    ]

    assert not offenders, "the agent never denies being an AI: " + ", ".join(offenders)


def test_prompts_dir_is_the_sibling_of_the_business_folder() -> None:
    assert prompts_dir(Settings(_env_file=None)) == Path(PROMPTS_DIR)
    assert prompts_dir(Settings(_env_file=None, business_config_dir="config")) == Path("prompts")
    assert prompts_dir(Settings(_env_file=None, business_config_dir="/srv/agent/config")) == Path(
        "/srv/agent/prompts"
    )


def test_prompts_dir_can_be_overridden() -> None:
    assert prompts_dir(Settings(_env_file=None, prompts_dir="/etc/agent-kit/prompts")) == Path(
        "/etc/agent-kit/prompts"
    )


# --- no inline prompt text --------------------------------------------------


def test_no_prompt_text_lives_in_the_agent_code() -> None:
    offenders: list[str] = []
    for package in AGENT_PACKAGES:
        for path in sorted((ROOT / package).glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            docstrings = _docstring_nodes(tree)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                    continue
                if id(node) in docstrings or node.value in ALLOWED_LONG_LITERALS:
                    continue
                if len(node.value) > MAX_PROMPT_LITERAL:
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")

    assert not offenders, (
        "prompt text belongs in prompts/*.md, not in the agent code: " + ", ".join(offenders)
    )


# --- helpers ----------------------------------------------------------------


def _docstring_nodes(tree: ast.AST) -> set[int]:
    nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                nodes.add(id(body[0].value))
    return nodes


def write_template(
    directory: Path, stem: str, front_matter: str, body: str, *, name: str = "auto"
) -> Path:
    """Write one template; ``name=""`` leaves the name out of the front matter."""
    if "name:" in front_matter or not name:
        header = ""
    elif name == "auto":
        header = f"name: {stem}\n"
    else:
        header = f"name: {name}\n"
    path = directory / f"{stem}.md"
    path.write_text(f"---\n{header}{front_matter}---\n\n{body}", encoding="utf-8")
    return path


EXPECTED_FRAGMENT = {
    "sistema": "bot",
    "decidir": "use_tool",
    "responder": "mensaje",
    "calificar": "Puntaje",
    "agendar": "turno",
    "consultar-erp": "erp.stock",
    "seguimiento": "24 horas",
    "verificar": "No inventes",
    "resumir-handoff": "Quiere",
}


def realistic_variables(name: str) -> dict[str, Any]:
    negocio = business_variables(BUSINESS)
    values: dict[str, dict[str, Any]] = {
        "sistema": {"negocio": negocio},
        "decidir": {
            "herramientas": {"erp_stock": "Check stock availability. Args: product: str"},
            "procedimientos": "## Skill: handoff\nPasá la conversación a una persona del equipo.",
            "lead": "score: 55 (warm); stage: qualifying",
            "cliente": "name: Ana; stage: qualifying",
        },
        "responder": {
            "negocio": negocio,
            "resultado_herramienta": "`erp_stock` devolvió: 2 unidades de camioneta",
            "verificacion": "",
        },
        "calificar": {"negocio": negocio, "transcripcion": HOT_TRANSCRIPT},
        "agendar": {"servicio": "test-drive", "opciones": SLOTS},
        "consultar-erp": {
            "consulta": "stock",
            "objeto": "camioneta",
            "dato": "2 unidades disponibles",
            "fuente": "erp.stock",
        },
        "seguimiento": {"nombre": "Ana"},
        "verificar": {"herramienta": "erp_stock", "motivo": "falta la cantidad"},
        "resumir-handoff": {
            "quien": "Ana",
            "etapa_y_puntaje": "new / 55 (warm)",
            "detalle": ["Quiere: camioneta usada", "Pidió: un turno para el jueves"],
        },
    }
    return values[name]


HOT_TRANSCRIPT = (
    "customer: Hola, busco una camioneta usada para trabajar.\n"
    "agent: Tenemos dos disponibles.\n"
    "customer: Mi presupuesto es de 25.000 y la necesito esta semana."
)

SLOTS = "- 16/01 a las 09:00 (test-drive)\n- 16/01 a las 10:00 (test-drive)"
