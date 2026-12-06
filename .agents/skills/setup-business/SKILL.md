---
name: setup-business
description: "Trigger: set up, configure, inicializar, configurar, empezar, onboarding, first run, \"no sé de tecnología\", non-technical user opens this project. Guide a non-technical business owner through configuring agent-kit step by step, collecting the company's data in plain language and writing it into config/NEGOCIO.md, .env and the adapter settings."
metadata:
  author: gentleman-programming
  version: "1.0"
---

# Setup interview for agent-kit

Use this skill when someone opens this repository with a coding agent and wants to
get the agent working for their business, especially when they are not a developer.

## Hard rules

- Speak the user's language, in plain words. No jargon; explain each term in one line the first time.
- Ask **one question at a time** and wait for the answer. Offer a sensible default for every question so the user can say "no sé" and keep going.
- Never invent business data, prices, schedules or policies. If the user does not know, leave the example value and say so.
- Secrets (API keys, passwords, tokens) go only into `.env`, which is git-ignored. Ask the user to paste them when the editor is open; never echo them back or write them anywhere else.
- Follow the question order in `references/questionnaire.md`; it maps every question to the exact file and key to write.
- After each section, write the file, show the user what was written in one short block, and confirm before moving on.
- Finish with the checks in "Verify" — do not claim it works until they pass.

## Execution steps

1. **Welcome.** Say in five lines what the project does: an AI agent that answers the business's WhatsApp, email and SMS, qualifies leads, books appointments, updates the CRM, consults the ERP, and hands conversations to a person through an inbox such as Chatwoot, logging every step.
2. **Prepare the files.** Run `make install` and `make env` (creates `.env` from `config/env.example`). Confirm both succeeded.
3. **Business profile** (`config/NEGOCIO.md`): ask the Section A questions of the questionnaire and rewrite the front matter and the body with the user's answers. Keep the file in the user's language.
4. **Channels** (`.env`): which channels the business uses today (WhatsApp, email, SMS) and, for WhatsApp, whether they have Chatwoot (recommended for teams) or a Meta business account. Fill Section B; enable only the channels with real credentials. Leave the rest disabled.
5. **Business systems** (`.env`): CRM, ERP, calendar and knowledge base. Explain that `memory` means "nothing to connect yet, it works with demo data" and that real integrations need their credentials. Fill Section C.
6. **AI model and external tools** (`.env`): LLM provider and key (Section D). Ask whether they want to plug external MCP tool servers; default is none.
7. **Human handoff and approvals** (`config/permissions.yaml`): explain in plain words what the agent does alone versus what waits for a person, and set the money threshold with the owner (Section E).
8. **Run and verify.**
   - `make test` must pass.
   - Start the agent with `make run-worker` and the gateway with `make run-api`; open `http://localhost:8000/health` and show the user the JSON (adapter names and channels).
   - With Docker available, `make compose-up` and check the same URL.
9. **Close.** Tell the user what is configured, what is left as demo data, and the three most common next steps (connect Chatwoot, connect the real CRM/ERP, send a test message).

## Decision gates

| Situation | Action |
| --- | --- |
| User has no Chatwoot and no Meta account | Keep `CHATWOOT_ENABLED=false`, `WHATSAPP_META_ENABLED=false`; explain WhatsApp needs one of the two. |
| User wants Chatwoot and Meta WhatsApp at once | Explain only one WhatsApp gateway per deployment is allowed; help them choose. |
| User does not know what a CRM/ERP is | Say "the system where you keep your clients / your stock and invoices"; keep `memory` and move on. |
| A secret is missing | Leave the variable commented, mark the feature as "pendiente" in the closing summary. |
| A question maps to a variable that does not exist in `config/env.example` | Stop and report it: the skill is out of date with this version (see the sync test). |

## Output contract

At the end, print a checklist: each section with `done` or `pending (what is missing)`, the path of every file written, and the result of each verification command.

## References

- `references/questionnaire.md` — the questions in order, each mapped to the file and key to write. It is kept in sync with `config/env.example` by `tests/unit/test_setup_skill_sync.py`.
- `docs/deployment.md`, `docs/channels.md`, `docs/integrations.md` — details when the user asks for more.
