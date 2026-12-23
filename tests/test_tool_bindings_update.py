"""PUT /tools/agents/{id}/bindings replaces a tool set wholesale.

Regression: overlapping tools previously hit the unique (agent_id, tool_name)
constraint because INSERTs were flushed before DELETEs.
"""

from __future__ import annotations

from typing import Any


async def test_replacing_bindings_with_overlap_succeeds(
    client: Any, admin_session: dict[str, str], agent_id: str
) -> None:
    before = client.get(f"/api/v1/tools/agents/{agent_id}/bindings", headers=admin_session)
    assert before.status_code == 200, before.text
    original = [row["tool_name"] for row in before.json()["bindings"] if row["enabled"]]
    target = list(dict.fromkeys([*original, "create_support_ticket"]))
    if original:
        target = [original[0], *[name for name in target if name != original[0]]]
    response = client.put(
        f"/api/v1/tools/agents/{agent_id}/bindings",
        headers=admin_session,
        json={"tool_names": target, "acknowledge_dangerous": target},
    )
    assert response.status_code == 200, response.text
    after = client.get(f"/api/v1/tools/agents/{agent_id}/bindings", headers=admin_session)
    assert {row["tool_name"] for row in after.json()["bindings"]} == set(target)
    # restore original set for other tests
    restore = client.put(
        f"/api/v1/tools/agents/{agent_id}/bindings",
        headers=admin_session,
        json={"tool_names": original, "acknowledge_dangerous": original},
    )
    assert restore.status_code == 200, restore.text
