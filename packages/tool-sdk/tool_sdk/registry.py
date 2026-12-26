"""Permissioned tool registry (spec §19, §38).

Every tool declares its JSON schema, its side-effect class, its permission requirements and a
timeout. The executor validates arguments against the schema **outside** the model, checks
permissions outside the model, and writes an audit row. The LLM never gets to decide whether it
is allowed to do something.

The registry ships ~40 *implementations* plus the full catalogue of 215 *declared* tools from the
spec. Declared-but-unimplemented tools are registered as ``stub`` so the platform can show them,
and so an agent cannot silently "succeed" at calling something that does not exist.
"""

from __future__ import annotations

import asyncio
import enum
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field


class SideEffect(str, enum.Enum):
    """How dangerous a tool is. Drives confirmation and allowlisting."""

    READ_ONLY = "read_only"
    WRITE = "write"
    EXTERNAL = "external"  # sends something to a third party (SMS, email, payment link)
    DESTRUCTIVE = "destructive"  # cancels/ends/transfers — hard to undo
    FINANCIAL = "financial"


class ToolCategory(str, enum.Enum):
    CALL_CONTROL = "call_control"
    CONTACT = "contact"
    SALES = "sales"
    CALENDAR = "calendar"
    COMMERCE = "commerce"
    SUPPORT = "support"
    KNOWLEDGE = "knowledge"
    MESSAGING = "messaging"
    BILLING = "billing"
    INTERNAL = "internal"
    ANALYTICS = "analytics"
    COMPLIANCE = "compliance"
    GENERIC = "generic"


class ToolImplementation(str, enum.Enum):
    IMPLEMENTED = "implemented"
    STUB = "stub"  # declared in the catalogue, not yet wired to a backend
    DISABLED = "disabled"


class ToolResult(BaseModel):
    ok: bool
    data: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    #: What the agent should say to the caller. Kept separate from ``data`` so the model is not
    #: tempted to read raw JSON aloud.
    spoken: str | None = None
    duration_ms: float = 0.0
    simulated: bool = False
    #: Machine-readable failure kind (e.g. ``confirmation_required``) so the
    #: executor can react structurally instead of matching error strings.
    error_code: str | None = None


class ToolContext(BaseModel):
    """Everything a tool needs to run, injected by the executor — never by the model."""

    model_config = {"arbitrary_types_allowed": True}

    tenant_id: str
    agent_id: str | None = None
    call_id: str | None = None
    contact_id: str | None = None
    campaign_id: str | None = None
    language: str = "de"
    #: Business timezone of the agent — tools render stored instants for the
    #: caller in this zone (storage itself stays UTC).
    timezone: str = "UTC"
    caller_number: str | None = None
    #: V2.2 A1 (V21-N1/N3): normalized digit strings a telephone destination
    #: may match — the calling line, every ≥5-digit run in the caller's own
    #: transcript this session, and the linked contact record's stored numbers.
    #: Empty when provenance is not enforced (direct registry calls in tests).
    authorized_phones: frozenset[str] = Field(default_factory=frozenset)
    #: True for live conversation sessions: consequential telephone arguments
    #: MUST match `authorized_phones`. A generic confirmation can never
    #: authorize a fabricated number (server-side check, not prompt trust).
    provenance_enforced: bool = False
    #: Granted permissions for the current actor (agent bindings ∩ tenant permissions).
    permissions: frozenset[str] = frozenset()
    confirmed: bool = False
    dry_run: bool = False
    services: dict[str, Any] = Field(default_factory=dict)


ToolHandler = Callable[[dict[str, Any], ToolContext], Awaitable[ToolResult]]


@dataclass(slots=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler | None = None
    category: ToolCategory = ToolCategory.GENERIC
    side_effect: SideEffect = SideEffect.READ_ONLY
    implementation: ToolImplementation = ToolImplementation.STUB
    permission: str | None = None
    #: Side-effecting tools default to requiring confirmation unless the agent opts out.
    requires_confirmation: bool = False
    timeout_s: float = 10.0
    max_retries: int = 0
    #: Localised descriptions shown in the UI and injected into the prompt.
    descriptions: dict[str, str] = field(default_factory=dict)
    #: Human-readable note for the tool catalogue screen.
    notes: str = ""

    @property
    def callable(self) -> bool:
        return self.handler is not None and self.implementation is ToolImplementation.IMPLEMENTED


class ToolNotFound(KeyError):
    pass


class ToolDenied(PermissionError):
    pass


class ToolArgumentError(ValueError):
    pass


class ToolRegistry:
    """Holds tool definitions and executes them safely."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    # -- registration -------------------------------------------------------------------

    def register(self, definition: ToolDefinition) -> None:
        self._tools[definition.name] = definition

    def declare(
        self,
        name: str,
        description: str,
        category: ToolCategory,
        *,
        side_effect: SideEffect = SideEffect.READ_ONLY,
        parameters: dict[str, Any] | None = None,
        permission: str | None = None,
        notes: str = "",
    ) -> ToolDefinition:
        """Register a catalogue entry with no implementation (a documented placeholder)."""
        definition = ToolDefinition(
            name=name,
            description=description,
            parameters=parameters or {"type": "object", "properties": {}},
            category=category,
            side_effect=side_effect,
            implementation=ToolImplementation.STUB,
            permission=permission,
            notes=notes,
        )
        self.register(definition)
        return definition

    def tool(
        self,
        name: str,
        description: str,
        category: ToolCategory,
        *,
        parameters: dict[str, Any] | None = None,
        side_effect: SideEffect = SideEffect.READ_ONLY,
        permission: str | None = None,
        requires_confirmation: bool = False,
        timeout_s: float = 10.0,
        max_retries: int = 0,
    ):
        """Decorator registering an implemented tool."""

        def wrapper(fn: ToolHandler) -> ToolHandler:
            self.register(
                ToolDefinition(
                    name=name,
                    description=description,
                    parameters=parameters or {"type": "object", "properties": {}},
                    handler=fn,
                    category=category,
                    side_effect=side_effect,
                    implementation=ToolImplementation.IMPLEMENTED,
                    permission=permission,
                    requires_confirmation=requires_confirmation,
                    timeout_s=timeout_s,
                    max_retries=max_retries,
                )
            )
            return fn

        return wrapper

    # -- lookup -------------------------------------------------------------------------

    def get(self, name: str) -> ToolDefinition:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise ToolNotFound(name) from exc

    def validate_arguments(self, name: str, arguments: dict[str, Any]) -> str | None:
        """Validate arguments against the declared schema without executing anything.

        Returns an error message when invalid, ``None`` when the arguments are acceptable.
        Used by the conversation layer to validate a proposed action BEFORE asking the
        caller to confirm it, so an invalid proposal never becomes a pending action.
        """
        try:
            definition = self.get(name)
        except ToolNotFound:
            return f"unknown tool '{name}'"
        try:
            _validate_arguments(definition.parameters, arguments)
        except ToolArgumentError as exc:
            return str(exc)
        return None

    def all(self) -> list[ToolDefinition]:
        return sorted(self._tools.values(), key=lambda t: t.name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def by_category(self, category: ToolCategory) -> list[ToolDefinition]:
        return [t for t in self.all() if t.category is category]

    def stats(self) -> dict[str, int]:
        implemented = sum(
            1 for t in self._tools.values() if t.implementation is ToolImplementation.IMPLEMENTED
        )
        return {
            "total": len(self._tools),
            "implemented": implemented,
            "declared": len(self._tools) - implemented,
        }

    # -- execution ----------------------------------------------------------------------

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> ToolResult:
        started = time.perf_counter()
        try:
            definition = self.get(name)
        except ToolNotFound:
            return ToolResult(ok=False, error=f"unknown tool '{name}'", duration_ms=_ms(started))

        # 1. Permission check — outside the model, always. A "*" grant is a wildcard, so it must be
        # checked separately from an exact permission match.
        if (
            definition.permission
            and "*" not in context.permissions
            and definition.permission not in context.permissions
        ):
            return ToolResult(
                ok=False,
                error=f"permission '{definition.permission}' not granted for this agent",
                duration_ms=_ms(started),
            )

        # 2. Argument validation against the declared JSON Schema. Runs BEFORE the
        #    confirmation gate so a pending action is only ever created from a
        #    validated argument set (an invalid proposal must fail as invalid, not
        #    silently become "awaiting confirmation").
        try:
            _validate_arguments(definition.parameters, arguments)
        except ToolArgumentError as exc:
            return ToolResult(ok=False, error=str(exc), duration_ms=_ms(started))

        # 3. Confirmation gate for side-effecting tools.
        if definition.requires_confirmation and not context.confirmed:
            return ToolResult(
                ok=False,
                error="caller confirmation required before this action can run",
                error_code="confirmation_required",
                spoken="Soll ich das für Sie erledigen? / Shall I go ahead with that?",
                duration_ms=_ms(started),
            )

        # 4. Declared-but-unimplemented tools must fail honestly rather than pretend.
        if not definition.callable:
            return ToolResult(
                ok=False,
                error=(
                    f"tool '{name}' is declared in the catalogue but has no implementation in "
                    "this build"
                ),
                duration_ms=_ms(started),
            )

        if context.dry_run:
            return ToolResult(
                ok=True,
                data={"dry_run": True, "arguments": arguments},
                simulated=True,
                duration_ms=_ms(started),
            )

        # 5. Execute with timeout + retries.
        #
        # The `callable` check above already guarantees a handler is present, but that guarantee
        # lives in a property and a type checker cannot narrow through it. Naming it here costs
        # nothing at runtime and makes the next line's `definition.handler(...)` provably safe.
        handler = definition.handler
        if handler is None:  # pragma: no cover - unreachable while `callable` is checked above
            return ToolResult(
                ok=False,
                error=f"tool '{name}' has no handler despite being marked implemented",
                duration_ms=_ms(started),
            )

        last_error: str | None = None
        for attempt in range(definition.max_retries + 1):
            try:
                result = await asyncio.wait_for(
                    handler(arguments, context), timeout=definition.timeout_s
                )
            except TimeoutError:
                last_error = f"tool '{name}' timed out after {definition.timeout_s}s"
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            else:
                result.duration_ms = _ms(started)
                return result
            if attempt < definition.max_retries:
                await asyncio.sleep(0.2 * (attempt + 1))

        return ToolResult(ok=False, error=last_error or "tool failed", duration_ms=_ms(started))


def _validate_arguments(schema: dict[str, Any], arguments: dict[str, Any]) -> None:
    """Minimal, dependency-free JSON-Schema subset validation.

    We validate ``type``, ``required``, ``enum``, ``minimum``/``maximum`` and ``maxLength`` —
    enough to stop the model from sending a string where an id belongs. Full JSON Schema is not
    needed here because the tools themselves also validate their inputs.
    """
    if not isinstance(arguments, dict):
        raise ToolArgumentError("arguments must be a JSON object")

    required = schema.get("required", [])
    missing = [r for r in required if r not in arguments]
    if missing:
        raise ToolArgumentError(f"missing required argument(s): {', '.join(missing)}")

    properties: dict[str, Any] = schema.get("properties", {})
    # `dict[str, type | tuple[type, ...]]` rather than an inferred literal dict: the value is
    # passed straight to `isinstance`, which needs a class or a tuple of classes.
    type_map: dict[str, type | tuple[type, ...]] = {
        "string": str,
        "integer": int,
        "number": (int, float),
        "boolean": bool,
        "array": list,
        "object": dict,
    }
    for key, value in arguments.items():
        spec = properties.get(key)
        if not spec:
            continue
        expected = spec.get("type")
        if expected in type_map:
            python_type = type_map[expected]
            # bool is a subclass of int — reject it where an int is expected.
            if expected in ("integer", "number") and isinstance(value, bool):
                raise ToolArgumentError(f"argument '{key}' must be {expected}, got boolean")
            if not isinstance(value, python_type):
                raise ToolArgumentError(
                    f"argument '{key}' must be {expected}, got {type(value).__name__}"
                )
        if "enum" in spec and value not in spec["enum"]:
            raise ToolArgumentError(
                f"argument '{key}' must be one of {spec['enum']}, got {value!r}"
            )
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if "minimum" in spec and value < spec["minimum"]:
                raise ToolArgumentError(f"argument '{key}' must be >= {spec['minimum']}")
            if "maximum" in spec and value > spec["maximum"]:
                raise ToolArgumentError(f"argument '{key}' must be <= {spec['maximum']}")
        if isinstance(value, str) and "maxLength" in spec and len(value) > spec["maxLength"]:
            raise ToolArgumentError(f"argument '{key}' exceeds maxLength {spec['maxLength']}")


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 3)
