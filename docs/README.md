# Documentation Index — Enterprise Agentic AI Platform

Welcome to the engineering documentation for the **Enterprise Agentic AI Platform (Topic 12)**. Every control described here is enforced deterministically in Python/SQLite/Nginx/CI — prompts are strictly advisory, never security boundaries.

| Document | Contents |
| :--- | :--- |
| [architecture.md](architecture.md) | High-level system design, governance pipeline, data-residency routing, sequence diagrams, and deployment topology. |
| [implementation.md](implementation.md) | Module-by-module backend and frontend walkthrough, execution flow, configuration variables, and local development guide. |
| [database_design.md](database_design.md) | SQLite ER diagram, schemas, allowlisted tenant isolation, refund policy rules, file-based stores, atomicity, and PostgreSQL/RLS migration path. |
| [rbac_design.md](rbac_design.md) | Centralized RBAC architecture, 5-role hierarchy, tool & control-plane permission matrix, JWT claim handling, and audit events. |
| [api_reference.md](api_reference.md) | Complete REST API specification, auth/permission matrix, schemas, HTTP status codes, and example calls. |
| [cicd_and_deployment.md](cicd_and_deployment.md) | GitHub Actions CI/CD workflow stages, Docker multi-stage builds, Compose dev vs. prod, security hardening, and operational runbooks. |
| [permission_matrix.md](permission_matrix.md) | Assessment Task 1 permission matrix and denied-call transcripts. |
| [threat_model.md](threat_model.md) | Assessment Task 4 one-page threat model mapping threats to controls, automated negative tests, and evidence artifacts. |
