# AI Incident Intelligence System  
## Comprehensive Project Summary

**Product positioning:** AI-assisted **supply-chain risk and incident intelligence** — detecting and explaining **critical supplier risk conditions** (incidents), correlating **multi-source signals**, and supporting **response** through dashboards, alerts, alternates, and conversational analytics.  
**Repository root for this deliverable:** `Srm_Updated/`  
**Document length:** Presentation-oriented (~4–6 pages when printed or exported to PDF).

---

## 1. Project Overview

### 1.1 Problem summary

Procurement and supply-chain organizations struggle to maintain a **timely, defensible picture of supplier risk**. Data sits in silos (PO systems, master data, spreadsheets), external risk (markets, geopolitics) moves faster than monthly reports, and **critical conditions** are easy to miss until they become outages. When teams do react, they lack **consistent scoring**, **audit-ready methodology**, and **fast narrative context** for executives.

### 1.2 Solution summary

This system delivers a **unified supplier risk overview** with:

- **Refreshable portfolio state** — merge batch analytics with **live** financial and geopolitical enrichment where configured.  
- **Incident-style signaling** — **critical alerts** tied to overall risk and rule firings, with structured context and history.  
- **Agentic AI layer** — **LangGraph**-orchestrated chat, methodology Q&A with RAG, and **synthesized** alternate-sourcing and risk narratives grounded in curated facts.  
- **Action support** — ranked **alternate suppliers**, forward PO exposure, and recommendation flows with optional **critic** validation.

The result is an **incident intelligence loop**: ingest → score → detect → explain → recommend → review in UI.

---

## 2. Features Implemented

| Feature area | What the system does |
|--------------|----------------------|
| **Data refresh** | Users refresh **portfolio overview** via the API; live modules update financial/geopolitical pillars; **snapshots** persist history for trends. Scheduler hooks (`srm_scheduler`) support automated jobs where deployed. |
| **Agent-based workflow** | **LangGraph** graph: classify → branch to **structured analytics**, **methodology Q&A**, or **general** LLM; clarification path for ambiguous queries. Separate **LLM agents** for portfolio summary, recommendations (including ReAct-style tool use), critic, alternates explanation, alert synthesis. |
| **Chat assistant (LLM)** | `AssistantChatCore` / chat tab; backend `POST /api/chat/analytics`, `POST /api/chat/mail`; routes through orchestrator and **allow-listed** metrics — not arbitrary SQL. |
| **Prediction / scoring system** | **Config-driven composite risk models** (not opaque ML classifiers): performance, financial, geopolitical, dependency pillars → **overall** score and **LOW/MEDIUM/HIGH/CRITICAL** bands; **rule engine** for auto-alerts. On-demand **`RiskEngine`** for filtered recomputation. |
| **Dashboard visualization** | React dashboard: overview tables, **Recharts** trends, **Leaflet** risk map, pillar strips, heatmaps, KPI panels, methodology panel, alternates panel. |
| **Alerts & recommendations** | SQLite-backed **alerts** API (list, create, patch, decisions, audit); **auto-scan**; rail UI with live pillar breakdown and **trend charts**; AI **alert narrative** synthesis; **recommendation** + **critic** pipeline for structured actions. |
| **Multi-source data integration** | **Internal:** PO lines, supplier/material/bridge masters (CSV). **External:** market/financial APIs, weather/seismic/disaster/news feeds for geopolitical pillar (per module config). **Config JSON** as a first-class source of methodology truth. |
| **Exports & audit** | Risk CSV export, `analytics_output` artifacts, `change_log.json` / `final_data_report.json` from normalization pipeline. |
| **RAG & methodology** | `rag_store`, ingest endpoints; methodology Q&A grounded in rules JSON + retrieved chunks. |

---

## 3. End-to-End Architecture Overview (Simple Terms)

1. **Normalize inputs** — Raw Excel files become clean CSVs in `Processed_data/` with change auditing.  
2. **Run analytics** — The batch pipeline enriches PO lines, builds KPI tables, computes pillar scores and overall risk, evaluates rules, writes `analytics_output/`.  
3. **Serve live overview** — The Flask backend merges batch results with **live** pillar refreshes, builds the **overview** JSON, stores **snapshots** for trends.  
4. **Detect incidents** — Critical overall risk and rules drive **alerts** in the store; the dashboard **Alerts** rail surfaces them.  
5. **Assist users** — Chat classifies questions, runs **named metrics queries** or answers methodology from config + RAG; synthesis endpoints produce **executive-grade text** from structured payloads only.  
6. **Render** — The SPA calls REST APIs and renders tables, charts, and maps with consistent typing (`overview.ts`).

---

## 4. High-Level Architecture

### 4.1 Narrative description

- **UI (Presentation):** Single-page application (Vite + React + TypeScript). It does not embed business rules; it consumes **REST APIs** and renders interactive visuals.  
- **Backend (Orchestration):** Flask application exposing overview, supplier drill-downs, metrics, alerts, warehouse status, and AI routes. It coordinates **analytics modules**, **SQLite store**, and optional **Azure OpenAI** clients.  
- **Agents (Cognitive layer):** LangGraph **chat graph** plus specialized **LLM agents** (methodology, portfolio summary, recommendation, critic, alternates, synthesizers). Structured branches call **metrics_api** as deterministic “tools.”  
- **ML models:** The production “model” is primarily **transparent scoring** — weighted formulas, thresholds, and rules evaluated in Python (`safe_eval` for expressions). This is **auditable** and behaves like a **deterministic risk prediction** layer per supplier.  
- **Data sources:** `Processed_data/*`, `Raw_data/*`, live HTTP APIs for financial and geopolitical signals, JSON configuration under `analytics/config/`.

### 4.2 High-level diagram

```mermaid
flowchart LR
  subgraph Sources[Data sources]
    RAW[Raw_data Excel]
    CSV[Processed_data CSV]
    LIVE[External APIs]
    CFG[analytics/config JSON]
  end

  subgraph Backend[Backend Flask]
    API[REST APIs]
    PIPE[Batch + live merge]
    STORE[(SQLite store)]
  end

  subgraph Agents[Agents and LLM]
    LG[LangGraph chat]
    LLM[Azure LLM agents]
    MET[metrics_api tools]
  end

  subgraph Models[Scoring / rules]
    RISK[Risk engines + rules]
  end

  subgraph UI[Dashboard React]
    DASH[Charts tables maps chat]
  end

  RAW --> CSV
  CSV --> PIPE
  CFG --> PIPE
  LIVE --> PIPE
  PIPE --> RISK
  RISK --> API
  API --> STORE
  API --> UI
  LG --> MET
  MET --> API
  LG --> LLM
  LLM --> API
  API --> DASH
```

---

## 5. Low-Level Architecture

### 5.1 Services and responsibilities

| Service / module | Role |
|------------------|------|
| `app.py` | HTTP routing, overview builder, CORS, static/template serving, wires LangGraph + metrics + store. |
| `analytics/pipeline.py` | End-to-end batch: clean → enrich → aggregates → scores → overall → artifacts. |
| `analytics/metrics_api.py` | **Allow-listed** named queries for dashboard + chat tools. |
| `analytics/langgraph_orchestrator.py` | Chat **StateGraph**: classify, structured, methodology, general, clarify. |
| `analytics/azure_llm.py` | LLM clients: methodology Q&A, recommendation, critic, portfolio summary, ReAct recommendation, alternates reasoning. |
| `analytics/risk_api.py` | `RiskEngine` for on-demand risk under filters. |
| `analytics/srm_store.py` | Persistence: snapshots, alerts, related records. |
| `analytics/rag_store.py` | Retrieval corpus for methodology / assistant. |
| `build_final_data.py` | Raw → processed CSV + audit JSON. |
| `dashboard/` | Frontend SPA build and runtime assets. |

### 5.2 Representative APIs (grouped)

| Group | Examples |
|-------|----------|
| **Portfolio** | `GET /api/overview`, `GET /api/export/risk-scores.csv`, `POST /api/risk`, `POST /api/filters/cascade` |
| **Supplier** | `GET /api/supplier/<id>/kpis`, `…/alternates`, `…/po_forward_looking`, `…/risk-diff` |
| **Store / trends** | `GET|POST /api/store/snapshots`, `GET …/trend`, `GET …/trend/daily`, `POST …/cohort-trend` |
| **Alerts** | `GET|POST /api/alerts`, `PATCH …/status`, `POST …/decision`, `POST /api/alerts/auto-scan` |
| **Metrics / chat** | `POST /api/metrics/query`, `POST /api/chat/analytics`, `POST /api/chat/mail` |
| **AI** | `POST /api/ai/methodology_qa`, `…/synthesize/alternates`, `…/synthesize/alert`, `…/synthesize/risk`, `POST /api/ai/analyze`, RAG `…/rag/ingest` |

### 5.3 Data pipelines

- **Ingestion:** `Raw_data/*.xlsx` → `build_final_data.py` → `Processed_data/*.csv` + `change_log.json` + `final_data_report.json`.  
- **Batch analytics:** `run_analytics` / `pipeline.run_pipeline` → `analytics_output/*` (enriched lines, KPI tables, risk CSVs, `rules_firing.json`, manifest).  
- **Online merge:** Overview endpoint loads batch + applies live financial/geo + backfills + cohort geo levels (when configured) → JSON to UI.  

### 5.4 Model interaction

- **Config → AST-safe eval:** Expressions in JSON evaluated via `safe_eval.py` (no general `eval`).  
- **LLM ← structured payloads:** Synthesizers receive **JSON facts** (scores, alternates rows, pillar stats); prompts enforce **shape and anti-hallucination** rules.  
- **Recommendation loop:** Generate recommendation JSON → optional **critic** pass against same curated context.

### 5.5 Low-level diagram

```mermaid
flowchart TB
  subgraph Ingest[Ingestion]
    BFD[build_final_data.py]
    DL[data_loader.py]
  end

  subgraph Batch[Batch pipeline]
    CL[cleaning.py]
    JN[joins.py]
    LM[line_metrics.py]
    AG[aggregates.py]
    SC[scoring.py]
    DR[dependency_risk.py]
    FR[financial_risk.py]
    GR[geopolitical_risk.py]
    OR[overall_risk.py]
    RL[rules.py]
  end

  subgraph Online[Online layer]
    APP[app.py]
    ME[metrics_api.py]
    RK[risk_api.py RiskEngine]
    ST[srm_store.py]
  end

  subgraph AI[AI layer]
    NL[nl_analytics.py]
    LG[langgraph_orchestrator.py]
    AZ[azure_llm.py]
    RG[rag_store.py]
  end

  BFD --> DL
  DL --> CL --> JN --> LM --> AG --> SC
  SC --> DR & FR & GR --> OR --> RL
  RL --> APP
  DL --> APP
  APP --> ME & RK & ST
  APP --> LG --> AZ
  LG --> ME
  AZ --> RG
```

---

## 6. Project Structure (Folder- and File-Wise)

**Convention:** Paths relative to `Srm_Updated/`. Only **key** files are listed per folder to keep the table presentable; supporting files follow the same patterns.

| Path | Purpose / notable files |
|------|-------------------------|
| **`app.py`** | Main Flask app: all major REST routes, overview assembly, AI wiring. |
| **`build_final_data.py`** | Raw Excel → `Processed_data` CSV + audit reports. |
| **`requirements.txt`** | Python dependencies (Flask, pandas, yfinance, requests, feedparser, openai, sqlalchemy, pytest, etc.). |
| **`.env.example`** | Environment variable template (API keys, SSL toggles). |
| **`Raw_data/`** | Source workbooks (`po_data.xlsx`, `supplier_master.xlsx`, …). |
| **`Processed_data/`** | Normalized CSVs, `change_log.json`, `final_data_report.json`. |
| **`analytics/`** | Core analytics package. |
| `analytics/__init__.py` | Package entry; exports `run_pipeline`. |
| `analytics/pipeline.py` | Batch orchestration. |
| `analytics/run_analytics.py` | CLI entry for batch run. |
| `analytics/data_loader.py` | Config + CSV load. |
| `analytics/cleaning.py` | Data quality + row filtering. |
| `analytics/joins.py` | Enriched PO merge logic. |
| `analytics/line_metrics.py` | PO line KPIs (delay, fill rate, etc.). |
| `analytics/aggregates.py` | Aggregate profile tables. |
| `analytics/scoring.py` | Performance pillar scoring. |
| `analytics/dependency_risk.py` | Dependency pillar. |
| `analytics/financial_risk.py` | Financial pillar + live fetches. |
| `analytics/geopolitical_risk.py` | Geopolitical pillar + live feeds. |
| `analytics/overall_risk.py` | Composite overall. |
| `analytics/rules.py` | Rule evaluation. |
| `analytics/safe_eval.py` | Sandboxed formula evaluation. |
| `analytics/metrics_api.py` | Named analytics queries for UI/chat. |
| `analytics/risk_api.py` | `RiskEngine` for filtered risk. |
| `analytics/langgraph_orchestrator.py` | LangGraph chat + synthesizers. |
| `analytics/azure_llm.py` | All LLM agent entrypoints. |
| `analytics/nl_analytics.py` | NL routing, summaries, trend params. |
| `analytics/ai_input.py` | AI-facing row enrichment. |
| `analytics/ai_intent.py` | Intent helpers. |
| `analytics/rag_store.py` / `rag_ingest.py` | RAG storage and ingest. |
| `analytics/srm_store.py` | SQLite persistence layer. |
| `analytics/srm_scheduler.py` | Scheduled jobs support. |
| `analytics/auto_alerts.py` | Auto alert generation helpers. |
| `analytics/alternate_engine.py` | Alternate ranking + explanations. |
| `analytics/alternate_ranking.py` / `alternate_regional.py` / `alternate_fallback.py` | Alternate logic variants. |
| `analytics/supplier_risk_diff.py` | Diff utilities for supplier risk. |
| `analytics/warehouse_mirror.py` | Warehouse integration. |
| `analytics/config/po_analytics_rules.json` | **Primary** rules + paths + joins + scores + rules. |
| `analytics/config/financial_proxy_map.json` | Financial sub-score mapping. |
| `analytics/config/alternate_rank_weights.json` | Alternate blend weights. |
| `analytics/config/auto_alert_rules.json` | Auto alert rule config. |
| **`analytics_output/`** | Batch outputs: CSVs, `rules_firing.json`, manifest, enriched lines. |
| **`dashboard/`** | Frontend SPA. |
| `dashboard/package.json` | React 19, Vite, Tailwind, Recharts, Leaflet, axios, react-router. |
| `dashboard/src/App.tsx` | Root layout / routes. |
| `dashboard/src/main.tsx` | Entry. |
| `dashboard/src/tabs/` | `AnalysisTab.tsx`, `LandingTab.tsx`, `ChatTab.tsx`. |
| `dashboard/src/components/` | Shared UI: maps, charts, assistant dock, methodology, KPI panels. |
| `dashboard/src/components/overview/` | Overview-specific: `AlertsRail.tsx`, alternates, pillar columns, trend charts, heatmap, notifications. |
| `dashboard/src/types/overview.ts` | Supplier row TypeScript types. |
| **`tests/`** | `test_api_smoke.py`, `test_assistant_sample_routing.py`, alternates tests, store/metrics tests, RAG/chat tests, LLM mock tests, etc. |
| **`docs/`** | `TECHNICAL_SYSTEM_DOCUMENTATION.md`, this summary. |
| **`templates/index.html`** | Optional server template. |
| **`demo/`** | Sample JSON / demo notes. |

---

## 7. Data Flow / Execution Flow

### 7.1 Step-by-step

| Step | Stage | What happens |
|------|--------|--------------|
| 1 | **Data ingestion** | Analysts place workbooks in `Raw_data/`; run `build_final_data.py` → validated `Processed_data/*.csv` and audit trail. |
| 2 | **Processing** | `run_pipeline` cleans, joins, aggregates, scores pillars, computes overall, fires rules → `analytics_output/`. |
| 3 | **Prediction** | Each supplier receives pillar scores 0–100 and levels; overall composite and rule outcomes act as **risk predictions** for the current refresh. |
| 4 | **Insight generation** | Live APIs refresh volatile pillars; **snapshots** stored; **LLM** synthesizes narratives when invoked; **metrics_api** returns structured facts to chat. |
| 5 | **UI rendering** | Dashboard fetches `/api/overview`, alerts, metrics, maps data; React renders charts and expandable alert detail with **live** breakdown alignment. |

### 7.2 Flow diagram

```mermaid
sequenceDiagram
  participant User
  participant UI as Dashboard React
  participant API as Flask app.py
  participant Pipe as Batch pipeline
  participant Live as Live risk modules
  participant Store as srm_store SQLite
  participant AI as LangGraph + LLM

  User->>UI: Open dashboard / refresh
  UI->>API: GET /api/overview
  API->>Pipe: Load batch artifacts
  API->>Live: Refresh financial/geo as configured
  API->>Store: Read/write snapshots
  API-->>UI: Overview JSON

  User->>UI: Open chat / ask question
  UI->>API: POST /api/chat/analytics
  API->>AI: run_chat
  AI->>API: metrics query or methodology
  API-->>UI: Answer + optional query result

  User->>UI: Expand critical alert
  UI->>API: GET alerts + metrics trends
  API-->>UI: Alert row + snapshot series
```

---

## 8. Runtime Requirements

### 8.1 System requirements (typical)

| Layer | Requirement |
|-------|----------------|
| **OS** | macOS, Linux, or Windows (WSL recommended for parity). |
| **Python** | 3.10+ recommended (match pandas/flask stack). |
| **Node.js** | Current LTS for Vite dashboard (e.g. 20+). |
| **Memory** | 4 GB+ RAM for medium portfolios; 8 GB+ for large CSVs and concurrent live fetches. |
| **Disk** | Space for `Processed_data`, `analytics_output`, SQLite DB, logs. |
| **Network** | Outbound HTTPS for financial data, news/RSS, weather/seismic feeds, and **Azure OpenAI** (or configured LLM endpoint). |

### 8.2 Software / packages

- Install Python deps: `pip install -r requirements.txt` (and **langgraph** where chat graph is used — ensure it is installed in the deployment environment if not pinned in file).  
- Install frontend: `cd dashboard && npm install`.  
- Configure `.env` for API keys and corporate proxy/SSL settings per `.env.example`.

---

## 9. Future Enhancements

| Direction | Benefit |
|-----------|---------|
| **Formal MCP server** | Expose `metrics_api` queries as Model Context Protocol tools for external copilots. |
| **Supervised ML layer** | Optional models on top of engineered features (with explainability) for default risk or anomaly detection. |
| **Workflow / case management** | Deeper incident lifecycle: assignments, SLAs, playbooks, ERP ticketing integration. |
| **Real-time streaming** | Event-driven refresh on PO or master-data changes instead of batch-only cadence. |
| **Multi-tenant auth** | SSO, row-level security, audit logs for regulated industries. |
| **Enhanced observability** | OpenTelemetry traces from API → pipeline → LLM calls; cost dashboards per tenant. |

---

## 10. Final Summary

### 10.1 Business impact

- **Faster detection** of supplier **critical risk** with a single overview and alert rail.  
- **Better decisions** via ranked alternates, forward PO context, and AI narratives **grounded in the same numbers** as the UI.  
- **Defensible methodology** — scores and bands trace to **configuration**, not hidden spreadsheets.

### 10.2 Technical strength

- **Separation of concerns:** batch analytics, live enrichment, allow-listed metrics, and LLM synthesis are **decoupled**.  
- **Guardrails:** `safe_eval`, named queries, structured JSON prompts, optional critic.  
- **Test coverage** — API smoke, routing, alternates, store, RAG, mocks under `tests/`.

### 10.3 Scalability

- **Horizontal:** Stateless API instances behind a load balancer; centralize SQLite or migrate store to managed DB for high concurrency.  
- **Vertical:** Larger machines for bigger pandas workloads; cache `RiskEngine` and overview snapshots aggressively.  
- **Extensibility:** New pillars, rules, or metrics queries can be added **config-first**, with code changes isolated to specific modules.

---

*This summary describes the implementation under `Srm_Updated` and is suitable for stakeholder decks, architecture reviews, and onboarding.*
