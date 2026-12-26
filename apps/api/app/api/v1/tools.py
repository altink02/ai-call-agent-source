"""Tool catalogue browsing, agent bindings and direct tool invocation (spec §19, §20, §21).

Two audiences share this router:

* The **agent builder** browses the 215-tool catalogue, sees which are implemented and which are
  declarations, and binds the ones an agent may use.
* The **operator** runs a tool directly to verify a credential or a webhook target without having
  to hold a conversation first.

Side-effect classification is not decoration. A tool marked DESTRUCTIVE or FINANCIAL requires an
explicit confirmation flag before the executor will run it, and the flag is enforced in Python —
never left to the model to decide (spec §38).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from app.api.deps import DbSession, TenantPrincipal
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.logging import get_logger
from app.models.agent import Agent, AgentToolBinding
from app.models.audit import AuditAction
from app.services import audit

router = APIRouter(prefix="/tools", tags=["tools"])
logger = get_logger(__name__)

#: Side effects that require an explicit human confirmation before execution.
CONFIRMATION_REQUIRED = {"DESTRUCTIVE", "FINANCIAL", "EXTERNAL"}


def _registry():
    from app.services.tool_catalogue import get_tool_registry

    return get_tool_registry()


def _state(registry, name: str) -> str:
    """Implementation state for a tool name, tolerating a name that is not registered."""
    try:
        return registry.get(name).implementation.value
    except Exception:
        return "absent"


@router.get("")
async def list_tools(
    principal: TenantPrincipal,
    category: Annotated[str | None, Query(max_length=40)] = None,
    side_effect: Annotated[str | None, Query(max_length=20)] = None,
    implemented_only: bool = Query(default=False),
    search: Annotated[str | None, Query(max_length=120)] = None,
) -> dict[str, Any]:
    """Browse the catalogue. Reports declared-vs-implemented honestly."""
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")

    registry = _registry()
    rows: list[dict[str, Any]] = []

    for definition in registry.all():
        if category and definition.category.value != category:
            continue
        if side_effect and definition.side_effect.value != side_effect:
            continue
        if search:
            needle = search.lower()
            # `name` was referenced here but never defined — the catalogue search raised NameError
            # for every request that supplied ?search=. It has to be definition.name.
            if (
                needle not in definition.name.lower()
                and needle not in definition.description.lower()
            ):
                continue
        implementation = definition.implementation.value
        if implemented_only and implementation != "implemented":
            continue

        rows.append(
            {
                "name": definition.name,
                "description": definition.description,
                "category": definition.category.value,
                "side_effect": definition.side_effect.value,
                "implementation": implementation,
                "callable": definition.callable,
                "requires_confirmation": definition.requires_confirmation
                or definition.side_effect.value in CONFIRMATION_REQUIRED,
                "required_permission": definition.permission or f"tool:{definition.name}",
                "arguments_schema": definition.parameters,
                "timeout_s": definition.timeout_s,
                "implemented": implementation == "implemented",
            }
        )

    rows.sort(key=lambda r: (r["category"], r["name"]))
    stats = registry.stats()
    return {
        "tools": rows,
        "count": len(rows),
        "stats": stats,
        "note": (
            f"{stats['implemented']} of {stats['total']} tools have a real implementation. The "
            "remainder are declared in the catalogue and return an explicit 'not implemented' "
            "result rather than pretending to work."
        ),
    }


@router.get("/categories")
async def list_categories(principal: TenantPrincipal) -> list[dict[str, Any]]:
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")

    registry = _registry()
    counts: dict[str, dict[str, int]] = {}
    for definition in registry.all():
        key = definition.category.value
        bucket = counts.setdefault(key, {"total": 0, "implemented": 0})
        bucket["total"] += 1
        if definition.implementation.value == "implemented":
            bucket["implemented"] += 1

    return [{"category": key, **value} for key, value in sorted(counts.items())]


@router.get("/dangerous")
async def list_dangerous_tools(principal: TenantPrincipal) -> dict[str, Any]:
    """The tools an admin should think hardest about before enabling."""
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")

    from tool_sdk.catalogue import DANGEROUS_TOOLS

    registry = _registry()
    rows = []
    for name in sorted(DANGEROUS_TOOLS):
        try:
            definition = registry.get(name)
        except Exception:
            rows.append({"name": name, "known": False, "implementation": "absent"})
            continue
        rows.append(
            {
                "name": name,
                "known": True,
                "description": definition.description,
                "category": definition.category.value,
                "side_effect": definition.side_effect.value,
                "implementation": definition.implementation.value,
            }
        )
    return {
        "tools": rows,
        "count": len(rows),
        "policy": (
            "Dangerous tools are never bound to an agent by default. Binding one requires the "
            "agent:write permission and is recorded in the audit log."
        ),
    }


@router.get("/agents/{agent_id}/bindings")
async def list_bindings(
    agent_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> dict[str, Any]:
    if not principal.can("agent:read"):
        raise Forbidden("missing permission agent:read")

    agent = (
        await db.execute(
            select(Agent).where(
                Agent.id == agent_id,
                Agent.tenant_id == principal.tenant_id,
                Agent.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if agent is None:
        raise NotFound("agent not found")

    bindings = (
        (await db.execute(select(AgentToolBinding).where(AgentToolBinding.agent_id == agent_id)))
        .scalars()
        .all()
    )

    registry = _registry()
    return {
        "agent_id": str(agent_id),
        "bindings": [
            {
                "tool_name": row.tool_name,
                "enabled": row.enabled,
                "requires_confirmation": row.requires_confirmation,
                "config": row.config,
                "implementation": _state(registry, row.tool_name),
            }
            for row in bindings
        ],
        "count": len(bindings),
    }


@router.put("/agents/{agent_id}/bindings", response_model=dict)
async def set_bindings(
    agent_id: uuid.UUID,
    payload: dict[str, list[str]],
    principal: TenantPrincipal,
    db: DbSession,
    request: Request,
) -> dict[str, Any]:
    """Replace an agent's tool set wholesale. Simpler to reason about than incremental patching."""
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")

    agent = (
        await db.execute(
            select(Agent).where(
                Agent.id == agent_id,
                Agent.tenant_id == principal.tenant_id,
                Agent.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if agent is None:
        raise NotFound("agent not found")

    wanted = payload.get("tool_names", [])
    registry = _registry()
    known = set(registry.names())
    unknown = [name for name in wanted if name not in known]
    if unknown:
        raise Conflict(f"unknown tool names: {unknown}")

    from tool_sdk.catalogue import DANGEROUS_TOOLS

    dangerous = [name for name in wanted if name in DANGEROUS_TOOLS]
    if dangerous and not payload.get("acknowledge_dangerous"):
        raise Conflict(
            f"these tools have dangerous side effects: {dangerous}. "
            "Re-send with acknowledge_dangerous=true to confirm."
        )

    existing = (
        (await db.execute(select(AgentToolBinding).where(AgentToolBinding.agent_id == agent_id)))
        .scalars()
        .all()
    )
    for row in existing:
        await db.delete(row)
    # Flush the deletes before inserting the replacement set; SQLAlchemy's unit
    # of work otherwise emits INSERTs before DELETEs and the unique
    # (agent_id, tool_name) constraint rejects any overlapping tool.
    await db.flush()

    for name in wanted:
        try:
            definition = registry.get(name)
            needs_confirmation = definition.side_effect.value in CONFIRMATION_REQUIRED
        except Exception:
            needs_confirmation = True
        db.add(
            AgentToolBinding(
                agent_id=agent_id,
                tenant_id=principal.tenant_id,
                tool_name=name,
                enabled=True,
                requires_confirmation=needs_confirmation,
            )
        )

    await audit.record(
        db,
        action=AuditAction.UPDATE,
        resource_type="agent",
        resource_id=agent_id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"set {len(wanted)} tool binding(s) on agent '{agent.name}'",
        changes={"tools": wanted, "dangerous": dangerous},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {"agent_id": str(agent_id), "bound": len(wanted), "dangerous": dangerous}


@router.post("/invoke")
async def invoke_tool(
    payload: dict[str, Any],
    principal: TenantPrincipal,
    db: DbSession,
    request: Request,
    confirm: bool = Query(default=False),
) -> dict[str, Any]:
    """Run a tool directly, outside a conversation.

    Useful for verifying that a webhook target, CRM credential or messaging provider actually
    works. Side-effecting tools require ``confirm=true``.
    """
    if not principal.can("agent:write"):
        raise Forbidden("missing permission agent:write")

    tool_name = payload.get("tool_name")
    arguments = payload.get("arguments") or {}
    if not isinstance(tool_name, str) or not tool_name:
        raise Conflict("tool_name is required")
    if not isinstance(arguments, dict):
        raise Conflict("arguments must be an object")

    registry = _registry()
    if tool_name not in set(registry.names()):
        raise NotFound(f"tool '{tool_name}' is not in the catalogue")
    definition = registry.get(tool_name)

    side_effect = definition.side_effect.value
    if side_effect in CONFIRMATION_REQUIRED and not confirm:
        raise Conflict(
            f"tool '{tool_name}' has side effect '{side_effect}'; re-send with confirm=true"
        )

    from tool_sdk.registry import ToolContext

    context = ToolContext(
        tenant_id=str(principal.tenant_id),
        agent_id=None,
        call_id=None,
        permissions=frozenset(principal.permissions),
        services={},
        confirmed=confirm,
        dry_run=False,
    )

    result = await registry.execute(tool_name, arguments, context)

    await audit.record(
        db,
        action=AuditAction.UPDATE,
        resource_type="tool",
        resource_id=None,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"invoked tool '{tool_name}' directly",
        changes={"arguments": arguments, "ok": result.ok},
        success=result.ok,
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()

    return {
        "tool_name": tool_name,
        "ok": result.ok,
        "result": result.data,
        "spoken": result.spoken,
        "error": result.error,
        "duration_ms": result.duration_ms,
        "simulated": result.simulated,
        "side_effect": side_effect,
        "implementation": definition.implementation.value,
    }
