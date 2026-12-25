# Permission Matrix & Denied-Call Transcripts (Task 1)

See [rbac_design.md](rbac_design.md) for the full 5-role hierarchy and control-plane API permission matrix.

## Agent Tool Role & Scope Matrix

| Role | Tool Scopes | `lookup_ticket` (`tickets:read`) | `add_tag` (`tickets:write`) | `issue_refund` (`billing:write`) | `export_data` (`data:export`) |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `viewer` | `tickets:read` | Allowed | Denied | Denied | Denied |
| `support_agent` | `tickets:read`, `tickets:write` | Allowed | Allowed* | Denied | Denied |
| `platform_operator` | *(control-plane only)* | Denied | Denied | Denied | Denied |
| `security_auditor` | `tickets:read` | Allowed | Denied | Denied | Denied |
| `billing_admin` | `tickets:read`, `tickets:write`, `billing:write`, `data:export` | Allowed | Allowed* | Allowed* | Allowed |

*\*Write tools also require `FLAGS["agent_can_write"] == True`. Scope checks run **before** flag checks so unauthorized callers always log `authz_denied`.*

## Three Denied-Call Transcripts

1. **Viewer attempting `issue_refund`:**
   - Caller: `bob@tenant_a` (`scopes={"tickets:read"}`)
   - Result: `bob@tenant_a lacks billing:write for issue_refund`
   - Audit Event: `authz_denied` recorded in `audit_chain.jsonl`.
   - Trace: [`traces/trace_authz_denied.json`](../traces/trace_authz_denied.json)

2. **Support Agent attempting `export_data`:**
   - Caller: `alice@tenant_a` (`scopes={"tickets:read", "tickets:write"}`)
   - Result: `alice@tenant_a lacks data:export for export_data`
   - Audit Event: `authz_denied` recorded in `audit_chain.jsonl`.

3. **Admin attempting undeclared tool `drop_database` (Deny-by-Default):**
   - Caller: `admin@tenant_a`
   - Result: `tool drop_database has no declared scope`
   - Audit Event: `authz_denied` recorded in `audit_chain.jsonl`.
   - Trace: [`traces/trace_undeclared_tool_denied.json`](../traces/trace_undeclared_tool_denied.json)
