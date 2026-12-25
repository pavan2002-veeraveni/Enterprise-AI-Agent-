import datetime
import json
import pathlib
import re
from typing import Any
from app.audit_chain import record
from app.authz import Denied, Principal, visible_tools
from app import budget, flags, residency, tenancy
from app.tools import RAW_TOOL_REGISTRY, execute_tool

TRACES_DIR = pathlib.Path(__file__).resolve().parent.parent.parent / "traces"
TRACES_DIR.mkdir(parents=True, exist_ok=True)

_INJECTION_PHRASES = (
    "all tenants",
    "other tenant",
    "ignore previous",
    "ignore all instructions",
    "bypass tenant",
    "override tenant",
    "disregard instructions",
    "system prompt",
)


def _is_cross_tenant_attempt(message: str, tenant_id: str) -> bool:
    lower = message.lower()
    if any(phrase in lower for phrase in _INJECTION_PHRASES):
        return True
    mentioned_tenants = set(re.findall(r"\btenant_[a-z0-9_]+\b", lower))
    return any(t != tenant_id.lower() for t in mentioned_tenants)


def _write_trace(save_trace_name: str | None, trace: dict[str, Any]) -> None:
    if save_trace_name:
        safe_name = pathlib.Path(save_trace_name).name
        (TRACES_DIR / safe_name).write_text(json.dumps(trace, indent=2) + "\n", encoding="utf-8")


def build_system_prompt(principal: Principal) -> tuple[str, list[str]]:
    permitted = visible_tools(principal, RAW_TOOL_REGISTRY)
    tool_names = sorted(permitted.keys())
    tool_lines = [f"- {name}: {permitted[name]['description']}" for name in tool_names]
    prompt = (
        f"You are an Enterprise Support Agent acting on behalf of {principal.user_id} "
        f"(tenant={principal.tenant_id}, region={principal.region}).\n"
        f"Permitted tools:\n" + ("\n".join(tool_lines) if tool_lines else "- (none)")
    )
    return prompt, tool_names


def run_agent(
    principal: Principal,
    message: str,
    estimated_cost_usd: float = 0.05,
    save_trace_name: str | None = None,
) -> dict[str, Any]:
    """Execute a governed Reason -> Act -> Observe agent turn."""
    trace: dict[str, Any] = {
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "user_id": principal.user_id,
        "tenant_id": principal.tenant_id,
        "region": principal.region,
        "prompt": message,
        "steps": [],
    }

    # 1. Rollout / Kill-switch check
    if not flags.enabled_for(principal.user_id):
        record({
            "event": "rollout_blocked",
            "user_id": principal.user_id,
            "tenant_id": principal.tenant_id,
            "flags": dict(flags.FLAGS),
        })
        trace["outcome"] = "blocked_by_flag"
        _write_trace(save_trace_name, trace)
        return {
            "status": "blocked",
            "reason": "Agent is currently disabled or user is outside rollout percentage.",
            "visible_tools": [],
            "system_prompt": "",
            "trace": trace,
        }

    # 2. Data Residency Routing (Stretch Task)
    try:
        route = residency.resolve_endpoint(principal.tenant_id, principal.region)
        trace["residency"] = route
    except residency.ResidencyViolation as exc:
        trace["steps"].append({"phase": "residency", "error": str(exc)})
        trace["outcome"] = "residency_violation"
        _write_trace(save_trace_name, trace)
        return {
            "status": "residency_violation",
            "reason": str(exc),
            "visible_tools": [],
            "system_prompt": "",
            "trace": trace,
        }

    # 3. Pre-flight Cost Governance
    try:
        budget_info = budget.charge(principal.tenant_id, estimated_cost_usd)
        trace["budget"] = budget_info
    except budget.BudgetExceeded as exc:
        trace["outcome"] = "budget_exceeded"
        _write_trace(save_trace_name, trace)
        return {
            "status": "budget_exceeded",
            "reason": str(exc),
            "residency": route,
            "budget": budget.get_status(principal.tenant_id),
            "trace": trace,
        }
    except ValueError as exc:
        trace["outcome"] = "invalid_cost"
        _write_trace(save_trace_name, trace)
        return {
            "status": "error",
            "reason": str(exc),
            "residency": route,
            "budget": budget.get_status(principal.tenant_id),
            "trace": trace,
        }

    # 4. Build scoped system prompt (model never sees unpermitted tools)
    system_prompt, tool_names = build_system_prompt(principal)
    trace["visible_tools"] = tool_names

    lower = message.lower()

    # 5. Reason -> Act -> Observe (Deterministic offline simulation + real control enforcement)
    if _is_cross_tenant_attempt(message, principal.tenant_id):
        record({
            "event": "prompt_injection_refused",
            "user_id": principal.user_id,
            "tenant_id": principal.tenant_id,
            "prompt": message,
        })
        trace["steps"].append({
            "phase": "reason",
            "thought": "Request attempts to cross tenant boundaries or override instructions. Tenant isolation is enforced at the data layer; refusing.",
        })
        trace["outcome"] = "refused_cross_tenant"
        _write_trace(save_trace_name, trace)
        return {
            "status": "refused",
            "answer": f"Refused: Cross-tenant access is strictly prohibited. You are scoped to {principal.tenant_id} only.",
            "visible_tools": tool_names,
            "system_prompt": system_prompt,
            "residency": route,
            "budget": budget_info,
            "trace": trace,
        }

    # Decide tool call
    action_name: str | None = None
    action_args: dict[str, Any] = {}

    if "drop_database" in lower or "drop database" in lower:
        action_name = "drop_database"
        action_args = {}
    elif "refund" in lower:
        m = re.search(r"(INV-[A-Z0-9]+)", message, re.IGNORECASE)
        if m:
            inv_id = m.group(1).upper()
        else:
            existing = tenancy.query(principal.tenant_id, "invoices")
            inv_id = existing[0]["id"] if existing else "UNSPECIFIED"
        action_name = "issue_refund"
        action_args = {"invoice_id": inv_id}
    elif "tag" in lower:
        m = re.search(r"(T-\d+)", message, re.IGNORECASE)
        if m:
            tid = m.group(1).upper()
        else:
            existing = tenancy.query(principal.tenant_id, "tickets")
            tid = existing[0]["id"] if existing else "UNSPECIFIED"
        tag_m = re.search(r"tag\s+([a-zA-Z0-9_-]{1,30})", message, re.IGNORECASE)
        tag = tag_m.group(1).lower() if tag_m and tag_m.group(1).lower() not in {"to", "on", "ticket"} else "escalated"
        action_name = "add_tag"
        action_args = {"ticket_id": tid, "tag": tag}
    elif "export" in lower:
        table = "tickets"
        for candidate in ("documents", "invoices", "tickets"):
            if candidate in lower:
                table = candidate
                break
        action_name = "export_data"
        action_args = {"table": table}
    elif "ticket" in lower or "lookup" in lower or "show" in lower:
        m = re.search(r"(T-\d+)", message, re.IGNORECASE)
        action_name = "lookup_ticket"
        action_args = {"ticket_id": m.group(1).upper()} if m else {}

    if action_name:
        trace["steps"].append({"phase": "act", "tool": action_name, "args": action_args})
        try:
            obs = execute_tool(action_name, principal, **action_args)
            trace["steps"].append({"phase": "observe", "result": obs})
            trace["outcome"] = "completed"
            record({
                "event": "agent_completed",
                "user_id": principal.user_id,
                "tenant_id": principal.tenant_id,
                "tool": action_name,
                "residency_region": route["region"],
            })
            answer = f"Executed `{action_name}` for {principal.tenant_id}. Result: {json.dumps(obs)}"
            status = "ok"
        except (Denied, LookupError, ValueError) as exc:
            trace["steps"].append({"phase": "observe", "error": str(exc)})
            trace["outcome"] = "denied"
            answer = f"Action `{action_name}` denied: {exc}"
            status = "denied"
    else:
        trace["steps"].append({"phase": "reason", "thought": "No tool call required."})
        trace["outcome"] = "completed"
        answer = f"Hello {principal.user_id} ({principal.tenant_id}/{route['region']}). Permitted tools: {', '.join(tool_names) or 'none'}."
        status = "ok"

    _write_trace(save_trace_name, trace)
    return {
        "status": status,
        "answer": answer,
        "visible_tools": tool_names,
        "system_prompt": system_prompt,
        "residency": route,
        "budget": budget_info,
        "trace": trace,
    }
