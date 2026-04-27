# Supply Risk Management (SRM) Platform  
## Technical System Documentation

**Document type:** Architecture and product technical overview  
**Audience:** Engineering, architecture review, security, and procurement IT stakeholders  
**Scope:** `Srm_Updated` application — analytics pipeline, API layer, dashboard, and AI-assisted workflows  

---

## 1. Introduction

### 1.1 Purpose of the system

The Supply Risk Management platform provides a **unified, refreshable view of supplier risk** across procurement operations. It merges purchase-order (PO) behavior, master data, and **live external signals** (financial markets, geopolitical feeds) into a **four-pillar risk model** (performance/operational, financial, geopolitical, dependency) and an **overall composite**, with **critical alerting**, **alternate sourcing**, and **AI-assisted narratives** for executive and analyst consumption.

### 1.2 Problem statement

Enterprise procurement teams typically suffer from:

- **Fragmented data** — PO history, supplier attributes, and external risk signals live in different systems and spreadsheets.  
- **Stale risk views** — Static spreadsheets do not reflect market or geopolitical movement between reporting cycles.  
- **Inconsistent methodology** — Ad hoc rules and tribal knowledge make it hard to defend scores or compare suppliers fairly.  
- **Slow insight cycle** — Turning raw metrics into decisions (who to dual-source, which region is heating up) requires manual analysis.

This system addresses these gaps with a **config-driven analytics core**, a **live-enriched overview API**, and a **modern dashboard** backed by **structured queries and LLM orchestration** where configured.

### 1.3 Objectives

| Objective | Description |
|-----------|-------------|
| **Single source of truth** | One merged supplier overview aligned across UI, alerts, and chat (when live data is available). |
| **Transparent scoring** | Pillar and overall scores derived from documented formulas, weights, and bands in configuration. |
| **Operational speed** | Refresh portfolio risk on demand; persist snapshots for trends and audit. |
| **Actionability** | Critical alerts, ranked alternates, forward PO context, and narrative synthesis for decisions. |
| **Governance** | Allow-listed analytics access, safe formula evaluation, and critic-style checks on AI outputs where enabled. |

---

## 2. System Overview

### 2.1 High-level explanation

The platform has three major planes:

1. **Data plane** — Raw Excel/workbooks normalized to CSVs (`Processed_data`), plus optional warehouse mirroring and change auditing (`build_final_data.py`, `change_log.json`, `final_data_report.json`).  
2. **Analytics plane** — A batch pipeline (`analytics/pipeline.py`) computes enriched PO lines, aggregates, pillar scores, overall risk, and rule firings; live modules refresh financial and geopolitical signals at API time.  
3. **Experience plane** — A **React + Vite** dashboard consumes `/api/overview`, metrics, maps, and AI endpoints; a **Flask** application (`app.py`) hosts REST APIs, SQLite-backed alerts/store, and LangGraph-driven chat.

### 2.2 Key capabilities

- **Portfolio overview** — Per-supplier scores, levels, spend share, material classes, and component sub-KPIs.  
- **Four-pillar model** — Performance (PO-derived), financial (market/proxy signals), geopolitical (live multi-source composite), dependency (concentration and PO-derived signals).  
- **Critical alerts** — Rule-based and overall-threshold alignment; expandable rail with live pillar breakdown and trend charts.  
- **Alternate sourcing** — Ranked candidates with overlap and risk-aware scoring; optional LLM explanations.  
- **Natural-language assistant** — LangGraph routes questions to structured analytics, methodology Q&A (config + RAG), or general answers.  
- **Exports and reporting** — Analytics artifacts (CSVs, manifests) and API-driven aggregates for downstream use.

---

## 3. Superior UI/UX Design

### 3.1 Modern, enterprise-grade interface

The dashboard is intentionally **dense but legible**: typography hierarchy, restrained color semantics (risk severity, pillar accents), and **card-based layouts** that separate *status*, *trend*, and *action* without feeling like a generic admin template.

### 3.2 Dashboards, charts, filters, maps, and interactivity

- **Dashboards** — Overview tables, KPI rails, and supplier drill-downs synchronized to the same overview payload and refresh metadata.  
- **Charts** — **Recharts** line and bar visualizations for pillar trends, snapshot history, and alert-level risk trajectories (e.g. batch vs calendar-day aggregation).  
- **Filters** — Material class, country, risk level, and cohort views; client-side and server-assisted filtering against overview and metrics endpoints.  
- **Maps** — **Leaflet** / **react-leaflet** geographic views for supplier concentration and regional context.  
- **Interactivity** — Expandable alert rows, linked narratives, alternates panel, and chat sidecar patterns that keep context (supplier id, live row) attached to the UI state.

### 3.3 Technologies used (frontend)

| Technology | Role |
|------------|------|
| **React 19** | Component model and state. |
| **TypeScript** | Type-safe props and API contracts. |
| **Vite** | Fast dev/build tooling. |
| **Tailwind CSS** | Utility-first styling for consistent spacing and enterprise polish. |
| **Recharts** | Accessible chart primitives. |
| **Leaflet / react-leaflet** | Interactive maps. |
| **react-router-dom** | Client routing. |
| **axios** | HTTP client to Flask APIs. |

---

## 4. Agentic Architecture

The system uses **explicit orchestration**: specialized stages and LLM “agents” cooperate through **defined contracts** (JSON payloads, allow-listed queries, graph nodes). This is not a single monolithic model; it is a **workflow of responsibilities**.

### 4.1 Workflow pattern

1. **User or scheduler triggers** data refresh or chat.  
2. **Structured paths** prefer deterministic engines (pandas pipeline, `metrics_api`, `RiskEngine`).  
3. **Language paths** use **LangGraph** (`analytics/langgraph_orchestrator.py`) to **classify** intent, then branch to **structured query execution**, **methodology Q&A**, or **general LLM** response.  
4. **Synthesis agents** format results into executive JSON or prose under strict system prompts.

### 4.2 Agent definitions (logical roles)

The following names map **enterprise agent roles** to **concrete modules** in this repository:

| Agent (role) | Responsibility | Primary implementation |
|--------------|----------------|------------------------|
| **Data ingestion agent** | Ingest raw workbooks, normalize to canonical CSVs, audit changes, expose stable file inputs. | `build_final_data.py`, `analytics/data_loader.py`, configured paths in `po_analytics_rules.json` |
| **Preprocessing agent** | Clean incomplete records, join PO to supplier/material/bridge tables, compute line-level metrics. | `analytics/cleaning.py`, `analytics/joins.py`, `analytics/line_metrics.py` |
| **ML / risk scoring agent** | Compute pillar and overall scores from weighted formulas, thresholds, and rules (deterministic “model” layer). | `analytics/scoring.py`, `analytics/dependency_risk.py`, `analytics/financial_risk.py`, `analytics/geopolitical_risk.py`, `analytics/overall_risk.py`, `analytics/risk_api.py` |
| **LLM insights agent** | Classify questions, answer methodology from config+RAG, synthesize portfolio/alternate narratives, optional ReAct-style recommendation flows. | `analytics/langgraph_orchestrator.py`, `analytics/azure_llm.py`, `analytics/rag_store.py`, `analytics/nl_analytics.py` |
| **Alert / recommendation agent** | Evaluate rules, persist alerts, rank alternates, generate recommended actions with optional critic validation. | `analytics/rules.py`, `analytics/srm_store.py`, `analytics/alternate_engine.py`, `azure_llm.recommendation_agent*` / `critic_agent` |

> **Note:** The core risk engines are **transparent, config-driven composites** rather than opaque supervised ML classifiers. This supports auditability and regulatory-friendly explanations.

### 4.3 How agents interact

- **Pipeline → Store → API:** Batch outputs and live merges feed SQLite and in-memory overview builders consumed by Flask.  
- **Chat graph:** `classify` → (`structured` | `methodology` | `general` | `clarify`) → END; structured branch invokes **`metrics_api`** style queries with parameters, not free-form SQL.  
- **Narrative layer:** Alternate and pillar narrators receive **curated JSON facts**; the LLM must respect **shape and grounding rules** in system prompts, with heuristic fallbacks when the model is unavailable.

---

## 5. Multiple Data Sources

| Category | Examples | Usage |
|----------|----------|--------|
| **Internal master & transactional** | `supplier_master`, `material_master`, `supplier_material`, `po_data` | Joins, dependency signals, performance KPIs |
| **Normalized processing outputs** | `Processed_data/*.csv`, `change_log.json` | Audited inputs to analytics |
| **Live financial signals** | Market/proxy APIs (per `financial_risk` configuration) | Financial pillar refresh |
| **Live geopolitical signals** | Weather, seismic, GDACS-style alerts, news RSS (per `geopolitical_risk` module) | Geopolitical pillar refresh |
| **Structured methodology & weights** | `analytics/config/po_analytics_rules.json`, `financial_proxy_map.json`, `alternate_rank_weights.json` | Shared truth for engines and LLM methodology answers |

---

## 6. MCP (Model Context Protocol)

### 6.1 Current implementation vs MCP

This codebase does **not** ship a standalone MCP server binary. Instead, it implements the **same architectural idea**: the LLM is connected to **tools** through **narrow, typed interfaces**.

### 6.2 How the LLM connects with tools and data

- **REST + JSON** — The Flask app exposes endpoints for overview, metrics, alerts, alternates, and AI synthesis.  
- **Allow-listed analytics** — `analytics/metrics_api.py` implements **named queries** (e.g. portfolio summaries, snapshot series) so assistants cannot execute arbitrary database operations.  
- **RAG** — `rag_store` supplies retrieval context for methodology-style answers where configured.

### 6.3 Tool calling and structured interaction

- Chat orchestration returns objects containing **`query`**, **`params`**, and **`result`** when the structured branch runs — analogous to **tool invocation records** in MCP-style clients.  
- Recommendation flows can use **ReAct-style** tool use (`recommendation_agent_react` in `azure_llm.py`) constrained to **documented tool names and JSON output shapes**.

### 6.4 Translating natural language into actions

1. **Classification** — Intent is routed (structured vs methodology vs general).  
2. **Parameter extraction** — NL helpers merge user text with context (e.g. supplier, dates).  
3. **Execution** — A deterministic handler runs the allow-listed query or loads methodology context.  
4. **Synthesis** — Optional LLM summarizes **only** over returned facts.

**MCP as an extension:** The existing metrics and overview endpoints map cleanly to **MCP tool definitions** (name, input schema, output schema) for external hosts (e.g. IDE-integrated models) without changing core business logic.

---

## 7. Guardrails

| Guardrail | Mechanism |
|-----------|-----------|
| **No arbitrary code execution in scoring** | `analytics/safe_eval.py` — restricted AST, whitelisted ops/functions for config formulas. |
| **No arbitrary analytics** | `metrics_api.py` — explicit query registry; no ad hoc SQL from the assistant path. |
| **Grounded narratives** | System prompts require JSON shapes and **forbid inventing** supplier IDs, scores, or countries where specified. |
| **Output review** | `critic_agent` can validate recommendation drafts against curated context (when enabled). |
| **Clarification path** | LangGraph `clarify` node for ambiguous user input instead of speculative execution. |
| **Secrets & config** | Environment-driven API keys (e.g. `.env`); configuration separated from code in `analytics/config/`. |

---

## 8. Re-usability

- **Modular analytics package** — Pipeline steps are importable (`cleaning`, `joins`, `aggregates`, pillar calculators).  
- **Shared configuration** — Single rules JSON drives batch run, live overview, and methodology explanations.  
- **Risk engine abstraction** — `RiskEngine` supports on-demand recomputation for filtered client contexts.  
- **RAG and store layers** — `rag_store` and `srm_store` isolate persistence and retrieval from UI routes.  
- **Front-end type contracts** — TypeScript types for overview rows reduce drift between API and components.

---

## 9. Configurable System

| Configuration | Purpose |
|---------------|---------|
| `analytics/config/po_analytics_rules.json` | Paths, joins, aggregates, performance/dependency/overall definitions, rule definitions, geopolitical settings (e.g. level assignment mode). |
| `analytics/config/financial_proxy_map.json` | Financial sub-score mapping and proxy semantics. |
| `analytics/config/alternate_rank_weights.json` | Alternate ranking blend weights. |
| Environment variables | Discovery pool sizes, API keys, feature toggles (see module docstrings and `app.py` usage). |

Operational teams can tune **weights, bands, and rules** without rewriting application code, subject to release discipline and validation.

---

## 10. Testing & Validation

Automated tests under `Srm_Updated/tests/` include, among others:

- `test_api_smoke.py` — Basic API health behaviors.  
- `test_assistant_sample_routing.py` — Assistant routing samples.  
- `test_alternates.py`, `test_alternate_regional.py` — Alternate sourcing logic.  
- `test_store_metrics_alerts.py` — Store/metrics/alert integration surfaces.  
- `test_rag_store.py`, `test_chat_warehouse.py` — Retrieval/chat data paths.  
- `test_azure_llm_mock.py` — LLM integration with mocking.  
- `test_ai_input_metrics.py`, `test_workflow_logging.py` — AI input and logging workflows.

**Recommended validation practices:** run pytest in CI, smoke-test `/api/overview` after config changes, and verify a sample supplier end-to-end (scores, alert rail, alternates, one chat structured query).

---

## 11. Architecture

### 11.1 Logical architecture

```mermaid
flowchart TB
  subgraph DataPlane [Data plane]
    Raw[Raw Excel / workbooks]
    BFD[build_final_data.py]
    CSV[Processed_data CSVs]
    Raw --> BFD --> CSV
  end

  subgraph AnalyticsPlane [Analytics plane]
    Pipe[analytics pipeline]
    LiveFin[financial_risk live]
    LiveGeo[geopolitical_risk live]
    Rules[rules evaluate_rules]
    CSV --> Pipe
    Pipe --> Artifacts[analytics_output artifacts]
    LiveFin --> API
    LiveGeo --> API
  end

  subgraph AppPlane [Application plane]
    API[Flask app.py]
    Store[(SQLite srm_store / alerts)]
    Metrics[metrics_api allow-listed queries]
    LG[LangGraph orchestrator]
    LLM[Azure LLM agents]
    API --> Store
    API --> Metrics
    API --> LG --> LLM
    Metrics --> Store
  end

  subgraph UX [Experience plane]
    UI[React Vite dashboard]
    UI --> API
  end

  Pipe --> API
  CSV --> API
```

### 11.2 Request paths (simplified)

- **Overview refresh:** Load batch merge → apply live pillar refresh where configured → build overview JSON → dashboard.  
- **Chat:** POST chat message → LangGraph classify → structured/methodology/general → JSON response to UI.  
- **Alternates:** Supplier id + limits → `alternate_engine` → optional `synthesize_alternate_narrative`.

### 11.3 Deployment notes

Typical deployment is **Flask backend + static or Vite-served frontend**, with outbound HTTPS to market data, news, and LLM endpoints as required. Exact hosting (containers, reverse proxy, auth) is environment-specific and should follow organizational standards.

---

## 12. Conclusion

The Supply Risk Management platform delivers an **enterprise-grade, audit-friendly** supplier risk program by combining **normalized procurement data**, **live external risk feeds**, and **config-driven composite scoring**, exposed through a **modern interactive dashboard** and **agentic AI workflows** built on **LangGraph** and **strictly bounded tool access**. The design emphasizes **transparency, reuse, and guardrails**—from safe formula evaluation to allow-listed analytics—while remaining **extensible** toward standards such as **MCP** for external LLM tool integration. Continued investment in **testing, configuration governance, and snapshot history** will further strengthen trust and operational adoption.

---

*End of document.*
