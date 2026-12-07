"""The tool registry: every capability the agent can call, native or MCP.

Each tool is a :class:`ToolSpec`: a name, a pydantic argument schema, the keys its
result must contain, and a coroutine bound to the ports. External MCP tools are
registered under ``<server>__<tool>`` so the hooks and the permission policy apply
to them by name exactly like they do for native tools (S9).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from agent_kit.config import ErpAdapter, Settings
from agent_kit.domain import (
    Contact,
    ConversationRef,
    Money,
    Order,
    OrderStatus,
    ProductPrice,
    Quote,
    QuoteDraft,
    Slot,
    Snippet,
    StockLevel,
)
from agent_kit.ports import Inbox, Ports


class ToolError(Exception):
    """A tool could not run: invalid arguments, unknown input, or an integration error."""


@dataclass(frozen=True, slots=True)
class ToolContext:
    """Per-invocation context tools may need (the conversation, a fixed clock)."""

    conversation: ConversationRef | None = None
    now: datetime | None = None


def dump(value: Any) -> Any:
    """Convert domain values into checkpoint- and JSON-friendly primitives."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: dump(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): dump(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [dump(item) for item in value]
    return value


Runner = Callable[[ToolContext, Any], Awaitable[dict[str, Any]]]


def _format_validation(exc: ValidationError) -> str:
    problems = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"]) or "arguments"
        problems.append(f"{location}: {error['msg']}")
    return "; ".join(problems)


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """One callable tool with its argument schema and expected result keys."""

    name: str
    description: str
    args_schema: type[BaseModel] | None
    runner: Runner = field(repr=False)
    result_keys: tuple[str, ...] = ()
    source: str = "native"

    def parse(self, args: Mapping[str, Any]) -> Any:
        """Validate ``args`` against the schema.

        Raises:
            ToolError: when the arguments do not satisfy the schema.
        """
        if self.args_schema is None:
            return dict(args)
        try:
            return self.args_schema.model_validate(dict(args))
        except ValidationError as exc:
            raise ToolError(_format_validation(exc)) from None

    def validate(self, args: Mapping[str, Any]) -> str | None:
        """Return an error message when ``args`` are invalid, otherwise ``None``."""
        try:
            self.parse(args)
        except ToolError as exc:
            return str(exc)
        return None

    def validate_result(self, result: Any) -> str | None:
        """Return an error message when ``result`` is unusable, otherwise ``None``."""
        if result is None:
            return f"{self.name} returned no result"
        if not isinstance(result, Mapping):
            return f"{self.name} result is not an object"
        for key in self.result_keys:
            if key not in result:
                return f"{self.name} result is missing {key}"
        if result.get("error"):
            return f"{self.name} failed: {result['error']}"
        return None

    async def run(self, **kwargs: Any) -> dict[str, Any]:
        """Run the tool with default context (unit tests, prompts, one-off calls)."""
        return await self.run_with(ToolContext(), **kwargs)

    async def run_with(self, context: ToolContext, **kwargs: Any) -> dict[str, Any]:
        """Run the tool with ``context`` and keyword arguments validated by the schema."""
        args = self.parse(kwargs)
        return await self.runner(context, args)


class ToolRegistry:
    """Name-indexed set of tool specs shared by the graph, hooks and prompts."""

    def __init__(self, specs: Iterable[ToolSpec] = ()) -> None:
        self._specs: dict[str, ToolSpec] = {}
        for spec in specs:
            self.register(spec)

    def register(self, spec: ToolSpec) -> None:
        """Add ``spec``.

        Raises:
            ValueError: when a tool with the same name is already registered.
        """
        if spec.name in self._specs:
            raise ValueError(f"duplicate tool name: {spec.name}")
        self._specs[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        """Return the spec for ``name``, or ``None`` when it is unknown."""
        return self._specs.get(name)

    def names(self) -> list[str]:
        """Registered tool names, sorted."""
        return sorted(self._specs)

    def __contains__(self, name: object) -> bool:
        return name in self._specs

    def __len__(self) -> int:
        return len(self._specs)

    def describe(self) -> dict[str, str]:
        """Human-readable tool catalogue used in the decision prompt."""
        catalogue: dict[str, str] = {}
        for name in self.names():
            spec = self._specs[name]
            arguments = ""
            if spec.args_schema is not None:
                fields = spec.args_schema.model_fields
                arguments = ", ".join(
                    f"{field_name}: {_field_type(info.annotation)}"
                    for field_name, info in fields.items()
                )
            catalogue[name] = f"{spec.description} Args: {arguments}".strip()
        return catalogue

    async def run(
        self,
        name: str,
        args: Mapping[str, Any] | None = None,
        *,
        context: ToolContext | None = None,
    ) -> dict[str, Any]:
        """Execute ``name``.

        Raises:
            LookupError: when the tool is unknown.
            ToolError: when the arguments are invalid or the integration raises
                ``LookupError`` for an unknown product, order or customer.
        """
        spec = self._specs.get(name)
        if spec is None:
            raise LookupError(f"unknown tool: {name}")
        try:
            return await spec.run_with(context or ToolContext(), **(args or {}))
        except LookupError as exc:
            raise ToolError(str(exc)) from exc

    def register_langchain_tools(self, server: str, tools: Iterable[Any]) -> list[str]:
        """Register LangChain/MCP tools as ``<server>__<tool>`` and return their names."""
        registered: list[str] = []
        for tool in tools:
            name = f"{server}__{tool.name}"
            self.register(
                ToolSpec(
                    name=name,
                    description=tool.description or "",
                    args_schema=None,
                    runner=_langchain_runner(tool),
                    result_keys=(),
                    source="mcp",
                )
            )
            registered.append(name)
        return registered


def _field_type(annotation: Any) -> str:
    name = getattr(annotation, "__name__", None)
    return name if isinstance(name, str) else str(annotation)


def _langchain_runner(tool: Any) -> Runner:
    async def runner(context: ToolContext, args: Any) -> dict[str, Any]:
        del context
        raw = await tool.ainvoke(dict(args) if isinstance(args, Mapping) else args)
        if isinstance(raw, tuple):
            raw = raw[0]
        if isinstance(raw, Mapping):
            return dict(raw)
        if isinstance(raw, str):
            return {"text": raw}
        return {"content": dump(raw)}

    return runner


# --- argument schemas -------------------------------------------------------


class FindContactArgs(BaseModel):
    """Arguments for ``crm_find_contact``."""

    phone_or_email: str = Field(description="Phone number or email of the customer")


class UpsertContactArgs(BaseModel):
    """Arguments for ``crm_upsert_contact``."""

    name: str = Field(description="Customer name")
    phone: str | None = Field(default=None, description="Phone number")
    email: str | None = Field(default=None, description="Email address")
    stage: str = Field(default="new", description="Initial pipeline stage")


class SetStageArgs(BaseModel):
    """Arguments for ``crm_set_stage``."""

    contact_id: str = Field(description="CRM contact id")
    stage: str = Field(description="Pipeline stage to move the contact to")


class AddNoteArgs(BaseModel):
    """Arguments for ``crm_add_note``."""

    contact_id: str = Field(description="CRM contact id")
    text: str = Field(description="Internal note text")


class SetNextStepArgs(BaseModel):
    """Arguments for ``crm_set_next_step``."""

    contact_id: str = Field(description="CRM contact id")
    step: str = Field(description="Next action agreed with the customer")
    due: datetime | None = Field(default=None, description="When the next step is due")


class ProductArgs(BaseModel):
    """Arguments for the ERP tools that take a single product."""

    product: str = Field(description="Product name as used by the ERP")


class OrderArgs(BaseModel):
    """Arguments for ``erp_order_status``."""

    order_id: str = Field(description="ERP order id")


class BalanceArgs(BaseModel):
    """Arguments for ``erp_balance``."""

    customer_id: str = Field(description="ERP customer id")


class DraftArgs(BaseModel):
    """Arguments shared by ``erp_create_quote`` and ``erp_create_order``."""

    product: str = Field(description="Product name as used by the ERP")
    quantity: int = Field(gt=0, description="Units requested")
    customer_id: str = Field(description="ERP customer id")
    total: Decimal | None = Field(
        default=None,
        description="Estimated total; the approval threshold for this tool is checked against it",
    )
    notes: str = Field(default="", description="Free-form notes for the ERP document")

    def draft(self, product: str, quantity: int, customer_id: str, notes: str) -> QuoteDraft:
        """Build the domain draft sent to the ERP port."""
        return QuoteDraft(product=product, quantity=quantity, customer_id=customer_id, notes=notes)


class FreeSlotsArgs(BaseModel):
    """Arguments for ``calendar_free_slots``."""

    service: str = Field(description="Service or appointment type")
    start: datetime = Field(description="Window start (inclusive), ISO 8601")
    end: datetime = Field(description="Window end (exclusive), ISO 8601")


class ReserveArgs(FreeSlotsArgs):
    """Arguments for ``calendar_reserve``."""

    contact_name: str = Field(default="Customer", description="Customer name")
    contact_phone: str | None = Field(default=None, description="Customer phone number")
    contact_email: str | None = Field(default=None, description="Customer email")
    contact_id: str | None = Field(default=None, description="CRM contact id, when known")


class RescheduleArgs(FreeSlotsArgs):
    """Arguments for ``calendar_reschedule``."""

    booking_id: str = Field(description="Booking id to move")


class CancelArgs(BaseModel):
    """Arguments for ``calendar_cancel``."""

    booking_id: str = Field(description="Booking id to cancel")


class SearchArgs(BaseModel):
    """Arguments for ``kb_search``."""

    query: str = Field(description="What to look up in the business knowledge base")
    k: int = Field(default=4, ge=1, le=10, description="Maximum number of snippets")


class PrivateNoteArgs(BaseModel):
    """Arguments for ``inbox_add_private_note``."""

    text: str = Field(description="Note only the human team can read")


class LabelsArgs(BaseModel):
    """Arguments for ``inbox_add_labels``."""

    labels: list[str] = Field(min_length=1, description="Labels to attach to the conversation")


# --- runners ----------------------------------------------------------------


def _contact_from(args: ReserveArgs) -> Contact:
    if not args.contact_phone and not args.contact_email:
        raise ToolError("calendar_reserve requires contact_phone or contact_email")
    return Contact(
        name=args.contact_name,
        id=args.contact_id,
        phone=args.contact_phone,
        email=args.contact_email,
    )


def _slot(args: FreeSlotsArgs) -> Slot:
    return Slot(start=args.start, end=args.end, service=args.service)


def _inbox_target(ports: Ports, context: ToolContext) -> tuple[Inbox, ConversationRef]:
    if context.conversation is None:
        raise ToolError("this tool needs the conversation context")
    if ports.inbox is None:
        raise ToolError("this deployment has no inbox configured")
    return ports.inbox, context.conversation


def native_tools(ports: Ports, *, erp_available: bool = True) -> list[ToolSpec]:
    """Build every native tool spec bound to ``ports``.

    Args:
        ports: wired adapters the runners call.
        erp_available: whether the deployment has an ERP. When it does not, the six
            ``erp_*`` tools are left out of the list, so the model is never offered a
            tool that could only invent stock, prices, orders or balances.
    """

    async def find_contact(_: ToolContext, args: FindContactArgs) -> dict[str, Any]:
        contact = await ports.crm.find_contact(args.phone_or_email)
        return {"found": contact is not None, "contact": dump(contact)}

    async def upsert_contact(_: ToolContext, args: UpsertContactArgs) -> dict[str, Any]:
        contact = await ports.crm.upsert_contact(
            Contact(name=args.name, phone=args.phone, email=args.email, stage=args.stage)
        )
        return {"contact": dump(contact)}

    async def set_stage(_: ToolContext, args: SetStageArgs) -> dict[str, Any]:
        await ports.crm.set_stage(args.contact_id, args.stage)
        return {"contact_id": args.contact_id, "stage": args.stage}

    async def add_note(_: ToolContext, args: AddNoteArgs) -> dict[str, Any]:
        await ports.crm.add_note(args.contact_id, args.text)
        return {"contact_id": args.contact_id, "noted": True}

    async def set_next_step(_: ToolContext, args: SetNextStepArgs) -> dict[str, Any]:
        await ports.crm.set_next_step(args.contact_id, args.step, args.due)
        return {"contact_id": args.contact_id, "step": args.step, "due": dump(args.due)}

    async def erp_stock(_: ToolContext, args: ProductArgs) -> dict[str, Any]:
        level: StockLevel = await ports.erp.stock(args.product)
        payload: dict[str, Any] = dump(level)
        return payload

    async def erp_price(_: ToolContext, args: ProductArgs) -> dict[str, Any]:
        price: ProductPrice = await ports.erp.price(args.product)
        payload: dict[str, Any] = dump(price)
        return payload

    async def erp_order_status(_: ToolContext, args: OrderArgs) -> dict[str, Any]:
        status: OrderStatus = await ports.erp.order_status(args.order_id)
        payload: dict[str, Any] = dump(status)
        return payload

    async def erp_balance(_: ToolContext, args: BalanceArgs) -> dict[str, Any]:
        balance: Money = await ports.erp.balance(args.customer_id)
        return {"customer_id": args.customer_id, **dump(balance)}

    async def erp_create_quote(_: ToolContext, args: DraftArgs) -> dict[str, Any]:
        quote: Quote = await ports.erp.create_quote(
            args.draft(args.product, args.quantity, args.customer_id, args.notes)
        )
        return {"quote_id": quote.id, "status": quote.status, "draft": dump(quote.draft)}

    async def erp_create_order(_: ToolContext, args: DraftArgs) -> dict[str, Any]:
        order: Order = await ports.erp.create_order(
            args.draft(args.product, args.quantity, args.customer_id, args.notes)
        )
        payload: dict[str, Any] = dump(order)
        return payload

    async def calendar_free_slots(_: ToolContext, args: FreeSlotsArgs) -> dict[str, Any]:
        slots = await ports.calendar.free_slots(args.service, args.start, args.end)
        return {"service": args.service, "slots": dump(slots)}

    async def calendar_reserve(_: ToolContext, args: ReserveArgs) -> dict[str, Any]:
        booking = await ports.calendar.reserve(_slot(args), _contact_from(args))
        return {
            "booking_id": booking.id,
            "slot": dump(booking.slot),
            "contact_id": booking.contact_id,
            "status": dump(booking.status),
        }

    async def calendar_reschedule(_: ToolContext, args: RescheduleArgs) -> dict[str, Any]:
        await ports.calendar.reschedule(args.booking_id, _slot(args))
        return {
            "booking_id": args.booking_id,
            "service": args.service,
            "start": dump(args.start),
            "end": dump(args.end),
        }

    async def calendar_cancel(_: ToolContext, args: CancelArgs) -> dict[str, Any]:
        await ports.calendar.cancel(args.booking_id)
        return {"booking_id": args.booking_id, "cancelled": True}

    async def kb_search(_: ToolContext, args: SearchArgs) -> dict[str, Any]:
        snippets: list[Snippet] = await ports.knowledge.search(args.query, args.k)
        return {"query": args.query, "snippets": dump(snippets)}

    async def inbox_add_private_note(context: ToolContext, args: PrivateNoteArgs) -> dict[str, Any]:
        inbox, conversation = _inbox_target(ports, context)
        await inbox.add_private_note(conversation, args.text)
        return {"noted": True}

    async def inbox_add_labels(context: ToolContext, args: LabelsArgs) -> dict[str, Any]:
        inbox, conversation = _inbox_target(ports, context)
        await inbox.add_labels(conversation, args.labels)
        return {"labels": list(args.labels)}

    specs = [
        ToolSpec(
            "crm_find_contact",
            "Look a contact up in the CRM by phone or email.",
            FindContactArgs,
            find_contact,
            ("found",),
        ),
        ToolSpec(
            "crm_upsert_contact",
            "Create or update a CRM contact.",
            UpsertContactArgs,
            upsert_contact,
            ("contact",),
        ),
        ToolSpec(
            "crm_set_stage",
            "Move a CRM contact to a pipeline stage.",
            SetStageArgs,
            set_stage,
            ("contact_id", "stage"),
        ),
        ToolSpec(
            "crm_add_note",
            "Append an internal note to a CRM contact.",
            AddNoteArgs,
            add_note,
            ("noted",),
        ),
        ToolSpec(
            "crm_set_next_step",
            "Record the next action agreed with the customer.",
            SetNextStepArgs,
            set_next_step,
            ("step",),
        ),
        ToolSpec(
            "erp_stock",
            "Check stock availability of a product.",
            ProductArgs,
            erp_stock,
            ("product", "quantity"),
        ),
        ToolSpec(
            "erp_price",
            "Check the list price of a product.",
            ProductArgs,
            erp_price,
            ("product", "amount"),
        ),
        ToolSpec(
            "erp_order_status",
            "Check the status of an order.",
            OrderArgs,
            erp_order_status,
            ("order_id", "status"),
        ),
        ToolSpec(
            "erp_balance",
            "Check the outstanding balance of a customer.",
            BalanceArgs,
            erp_balance,
            ("amount",),
        ),
        ToolSpec(
            "erp_create_quote",
            "Create a quote for a product.",
            DraftArgs,
            erp_create_quote,
            ("quote_id",),
        ),
        ToolSpec(
            "erp_create_order",
            "Create an order for a product.",
            DraftArgs,
            erp_create_order,
            ("id",),
        ),
        ToolSpec(
            "calendar_free_slots",
            "List free appointment slots for a service.",
            FreeSlotsArgs,
            calendar_free_slots,
            ("service", "slots"),
        ),
        ToolSpec(
            "calendar_reserve",
            "Reserve an appointment slot for the customer.",
            ReserveArgs,
            calendar_reserve,
            ("booking_id", "slot"),
        ),
        ToolSpec(
            "calendar_reschedule",
            "Move an existing appointment to another slot.",
            RescheduleArgs,
            calendar_reschedule,
            ("booking_id",),
        ),
        ToolSpec(
            "calendar_cancel",
            "Cancel an existing appointment.",
            CancelArgs,
            calendar_cancel,
            ("cancelled",),
        ),
        ToolSpec(
            "kb_search",
            "Search the business knowledge base.",
            SearchArgs,
            kb_search,
            ("snippets",),
        ),
        ToolSpec(
            "inbox_add_private_note",
            "Add a private note to the conversation in the human inbox.",
            PrivateNoteArgs,
            inbox_add_private_note,
            ("noted",),
        ),
        ToolSpec(
            "inbox_add_labels",
            "Attach labels to the conversation in the human inbox.",
            LabelsArgs,
            inbox_add_labels,
            ("labels",),
        ),
    ]
    if erp_available:
        return specs
    return [spec for spec in specs if spec.name not in ERP_TOOL_NAMES]


#: The tools that need an ERP behind them; a deployment with ``ERP_ADAPTER=none``
#: registers none of them.
ERP_TOOL_NAMES: tuple[str, ...] = (
    "erp_stock",
    "erp_price",
    "erp_order_status",
    "erp_balance",
    "erp_create_quote",
    "erp_create_order",
)

#: Every native tool name, in the order the catalogue is documented. Kept as a
#: literal so callers (permission tooling, docs, tests) can import it without wiring
#: the ports; ``test_tools`` pins it against ``native_tools``.
NATIVE_TOOL_NAMES: tuple[str, ...] = (
    "crm_find_contact",
    "crm_upsert_contact",
    "crm_set_stage",
    "crm_add_note",
    "crm_set_next_step",
    *ERP_TOOL_NAMES,
    "calendar_free_slots",
    "calendar_reserve",
    "calendar_reschedule",
    "calendar_cancel",
    "kb_search",
    "inbox_add_private_note",
    "inbox_add_labels",
)


def build_tool_registry(ports: Ports, *, settings: Settings | None = None) -> ToolRegistry:
    """Build the registry with every native tool bound to ``ports``.

    ``settings`` decides whether the ERP tools are registered: a deployment that selected
    ``ERP_ADAPTER=none`` gets a registry without them. Without settings the full
    catalogue is registered, which is what hand-wired components and tests expect.
    """
    erp_available = settings is None or settings.erp_adapter is not ErpAdapter.NONE
    return ToolRegistry(native_tools(ports, erp_available=erp_available))


__all__ = [
    "ERP_TOOL_NAMES",
    "NATIVE_TOOL_NAMES",
    "ToolContext",
    "ToolError",
    "ToolRegistry",
    "ToolSpec",
    "build_tool_registry",
    "dump",
    "native_tools",
]
