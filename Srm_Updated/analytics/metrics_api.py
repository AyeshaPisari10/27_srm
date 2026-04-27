"""
Allow-listed analytics queries for dashboards and chat tools (no arbitrary SQL).

Callers pass get_overview() to avoid circular imports with app.py.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

from analytics import rag_store, srm_store

_risk_engine_by_root: dict[str, Any] = {}


def _snapshot_row_components(payload_json: str | None) -> dict[str, dict[str, float]] | None:
    """Extract sub-KPI dicts from stored overview row JSON (risk_snapshots.payload_json)."""
    if not payload_json or not str(payload_json).strip():
        return None
    try:
        p = json.loads(payload_json)
    except Exception:
        return None
    if not isinstance(p, dict):
        return None
    out: dict[str, dict[str, float]] = {}
    mapping = (
        ("performance", "perf_components"),
        ("financial", "fin_components"),
        ("geopolitical", "geo_components"),
        ("dependency", "dep_components"),
    )
    for pillar_key, raw_key in mapping:
        raw = p.get(raw_key)
        if not isinstance(raw, dict):
            continue
        clean: dict[str, float] = {}
        for a, b in raw.items():
            if b is None:
                continue
            try:
                fv = float(b)
            except (TypeError, ValueError):
                continue
            if math.isnan(fv):
                continue
            clean[str(a)] = round(fv, 4)
        if clean:
            out[pillar_key] = clean
    return out or None


def _get_risk_engine(srm_root: Path) -> Any:
    """Lazy singleton RiskEngine per srm_root (heavy CSV load)."""
    from analytics.risk_api import RiskEngine

    key = str(srm_root.resolve())
    if key not in _risk_engine_by_root:
        _risk_engine_by_root[key] = RiskEngine(srm_root)
    return _risk_engine_by_root[key]


def _period_yyyymm(s: str | None) -> Any | None:
    """Parse YYYY-MM to pandas Period(M), or None."""
    if not s or not str(s).strip():
        return None
    import pandas as pd

    raw = str(s).strip()[:7]
    try:
        return pd.Period(raw, freq="M")
    except (ValueError, TypeError):
        return None


def _optional_int(v: Any) -> int | None:
    if v is None or v == "":
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _country_matches_filter(row_country: str | None, filter_country: str) -> bool:
    """Case-insensitive country filter with a few common synonyms (UK/US)."""
    want = str(filter_country or "").strip().upper()
    if not want:
        return True
    rc = str(row_country or "").strip().upper()
    if rc == want:
        return True
    uk = frozenset({"UK", "UNITED KINGDOM", "GREAT BRITAIN", "GB"})
    us = frozenset({"USA", "US", "U.S.", "UNITED STATES"})
    if want in uk and rc in uk:
        return True
    if want in us and rc in us:
        return True
    return False


def _po_operational_monthly_trend(
    srm_root: Path,
    *,
    limit_months: int = 24,
    window_months: int = 1,
    period_start: str | None = None,
    period_end: str | None = None,
    year: int | None = None,
    month: int | None = None,
    supplier_id: str | None = None,
    supplier_ids: str | None = None,
    material: str | None = None,
    active_status: str | None = None,
) -> dict[str, Any]:
    """
    PO line rollups by arrival month from Processed_data/po_data.csv.
    window_months=1: one point per calendar month.
    window_months=3|6: rolling window of that many calendar months, label = ending month.
    Optional filters: period_start/end (YYYY-MM), year/month, supplier_id, supplier_ids (comma),
    material (exact code), active_status.
    """
    import pandas as pd

    po_path = srm_root / "Processed_data" / "po_data.csv"
    if not po_path.exists():
        return {"points": [], "note": "no data", "filter_meta": {}}

    po = pd.read_csv(po_path)
    if po.empty:
        return {"points": [], "note": "no data", "filter_meta": {}}

    po["arrival_date"] = pd.to_datetime(po["arrival_date"], errors="coerce")
    po["po_due_date"] = pd.to_datetime(po["po_due_date"], errors="coerce")
    po = po[po["arrival_date"].notna()].copy()
    if po.empty:
        return {"points": [], "note": "no data", "filter_meta": {}}

    po["month"] = po["arrival_date"].dt.to_period("M")
    years_list = sorted(po["arrival_date"].dt.year.dropna().unique().astype(int).tolist())
    suppliers_list = sorted(po["supplier_id"].dropna().astype(str).unique().tolist())[:500]
    materials_list = sorted(po["material"].dropna().astype(str).unique().tolist())[:400]
    statuses_list: list[str] = []
    if "active_status" in po.columns:
        statuses_list = sorted(po["active_status"].dropna().astype(str).unique().tolist())
    filter_meta: dict[str, Any] = {
        "years": years_list,
        "suppliers": suppliers_list,
        "materials": materials_list,
        "active_statuses": statuses_list,
        "period_bounds": {
            "min": f"{po['month'].min().year}-{po['month'].min().month:02d}" if len(po) else None,
            "max": f"{po['month'].max().year}-{po['month'].max().month:02d}" if len(po) else None,
        },
    }

    ids_csv = (supplier_ids or "").strip()
    if ids_csv:
        want = {x.strip() for x in ids_csv.split(",") if x.strip()}
        po = po[po["supplier_id"].astype(str).str.strip().isin(want)]
    elif supplier_id and str(supplier_id).strip():
        sid = str(supplier_id).strip()
        po = po[po["supplier_id"].astype(str).str.strip() == sid]

    if material and str(material).strip():
        m = str(material).strip()
        po = po[po["material"].astype(str).str.strip() == m]

    if active_status and str(active_status).strip() and "active_status" in po.columns:
        po = po[po["active_status"].astype(str).str.strip() == str(active_status).strip()]

    ps = _period_yyyymm(period_start)
    pe = _period_yyyymm(period_end)
    period_bounded = ps is not None or pe is not None
    if ps is not None:
        po = po[po["month"] >= ps]
    if pe is not None:
        po = po[po["month"] <= pe]
    if ps is None and pe is None and year is not None:
        po = po[po["arrival_date"].dt.year == int(year)]
        if month is not None and 1 <= int(month) <= 12:
            po = po[po["arrival_date"].dt.month == int(month)]

    if po.empty:
        return {"points": [], "note": "no rows for filters", "filter_meta": filter_meta}

    po["delivery_delay_days"] = (po["arrival_date"] - po["po_due_date"]).dt.days
    pq = pd.to_numeric(po["po_quantity"], errors="coerce")
    sq = pd.to_numeric(po["shipped_quantity"], errors="coerce")
    rj = pd.to_numeric(po["rm_rejected"], errors="coerce")
    po["fill_rate_pct"] = (sq / pq.replace(0, pd.NA)) * 100.0
    po["rejection_rate_pct"] = (rj / sq.replace(0, pd.NA)) * 100.0
    po["quality_score"] = pd.to_numeric(po.get("quality_score"), errors="coerce")
    po["po_value_num"] = pd.to_numeric(po.get("po_value"), errors="coerce")

    wm = max(1, min(int(window_months), 12))
    if wm not in (1, 3, 6):
        wm = 1

    def _row_from_subset(sub: pd.DataFrame) -> dict[str, Any] | None:
        if sub is None or sub.empty:
            return None
        add = sub["delivery_delay_days"]
        aq = sub["quality_score"]
        af = sub["fill_rate_pct"]
        ar = sub["rejection_rate_pct"]
        pv = sub["po_value_num"]
        po_nunique = sub["po_number"].nunique() if "po_number" in sub.columns else None
        line_ct = int(len(sub))
        ord_ct = int(po_nunique) if po_nunique is not None and pd.notna(po_nunique) else line_ct
        tval = pv.sum()
        return {
            "avg_delivery_delay_days": round(float(add.mean()), 3) if add.notna().any() else None,
            "avg_quality_score": round(float(aq.mean()), 3) if aq.notna().any() else None,
            "avg_fill_rate_pct": round(float(af.mean()), 3) if af.notna().any() else None,
            "avg_rejection_rate_pct": round(float(ar.mean()), 3) if ar.notna().any() else None,
            "po_line_count": line_ct,
            "po_order_count": ord_ct,
            "total_po_value": round(float(tval), 2) if pd.notna(tval) else None,
        }

    cap = max(1, min(int(limit_months), 120))
    points: list[dict[str, Any]] = []

    if wm == 1:
        agg_spec: dict[str, tuple[str, Any]] = {
            "avg_delivery_delay_days": ("delivery_delay_days", "mean"),
            "avg_quality_score": ("quality_score", "mean"),
            "avg_fill_rate_pct": ("fill_rate_pct", "mean"),
            "avg_rejection_rate_pct": ("rejection_rate_pct", "mean"),
            "po_line_count": ("supplier_id", "count"),
            "total_po_value": ("po_value_num", "sum"),
        }
        if "po_number" in po.columns:
            agg_spec["po_order_count"] = ("po_number", "nunique")
        g = po.groupby("month", as_index=False).agg(**agg_spec).sort_values("month")
        if "po_order_count" not in g.columns:
            g["po_order_count"] = g["po_line_count"]
        if len(g) > cap and not period_bounded:
            g = g.tail(cap)
        for _, row in g.iterrows():
            m = row["month"]
            period = f"{m.year}-{m.month:02d}" if hasattr(m, "year") else str(m)
            points.append(
                {
                    "period": period,
                    "avg_delivery_delay_days": round(float(row["avg_delivery_delay_days"]), 3)
                    if pd.notna(row["avg_delivery_delay_days"])
                    else None,
                    "avg_quality_score": round(float(row["avg_quality_score"]), 3)
                    if pd.notna(row["avg_quality_score"])
                    else None,
                    "avg_fill_rate_pct": round(float(row["avg_fill_rate_pct"]), 3)
                    if pd.notna(row["avg_fill_rate_pct"])
                    else None,
                    "avg_rejection_rate_pct": round(float(row["avg_rejection_rate_pct"]), 3)
                    if pd.notna(row["avg_rejection_rate_pct"])
                    else None,
                    "po_line_count": int(row["po_line_count"]),
                    "po_order_count": int(row["po_order_count"]),
                    "total_po_value": round(float(row["total_po_value"]), 2)
                    if pd.notna(row.get("total_po_value"))
                    else None,
                }
            )
        bucket = "calendar_month_of_arrival_date"
    else:
        months_sorted = sorted(po["month"].dropna().unique().tolist())
        raw_points: list[dict[str, Any]] = []
        for end_idx in range(len(months_sorted)):
            start_idx = max(0, end_idx - (wm - 1))
            chunk = months_sorted[start_idx : end_idx + 1]
            sub = po[po["month"].isin(chunk)]
            built = _row_from_subset(sub)
            if not built:
                continue
            end_m = months_sorted[end_idx]
            period = f"{end_m.year}-{end_m.month:02d}"
            raw_points.append({"period": period, **built})
        if len(raw_points) > cap and not period_bounded:
            raw_points = raw_points[-cap:]
        points = raw_points
        bucket = f"rolling_{wm}_month_window"

    return {
        "points": points,
        "window_months": wm,
        "bucket": bucket,
        "filter_meta": filter_meta,
    }


ALLOWED_QUERIES = frozenset({
    "metric_explanation",
    "store_health",
    "dependency_risk_breakdown",
    "operational_risk_breakdown",
    "country_facts",
    "portfolio_summary",
    "alert_statistics",
    "snapshot_portfolio_trend",
    "po_operational_monthly_trend",
    "snapshot_daily_trend",
    "supplier_snapshot_series",
    "supplier_risk_trend",
    "supplier_comparison",
    "supplier_subscore_ranking",
    "top_risk_suppliers",
    "country_risk_summary",
    "pillar_level_distribution",
    "critical_supplier_list",
    "multi_pillar_critical",
    "alternate_count_for_critical",
    "combined_auto_alerts_and_critical_alternates",
    "alternate_ranking_help",
    "ranked_alternates_for_supplier",
    "spend_at_risk",
    "supplier_trend_movers",
    "risk_scores_export",
})

# Allowed (component_group, component_key) pairs — no arbitrary keys from user input.
SUBSCORE_KEYS: dict[str, frozenset[str]] = {
    "geo_components": frozenset({
        "weather_severity_risk",
        "earthquake_risk",
        "disaster_alert_risk",
        "news_sentiment_risk",
    }),
    "perf_components": frozenset({
        "delivery_risk",
        "quality_risk",
        "fill_rate_risk",
        "rejection_risk",
    }),
    "fin_components": frozenset({
        "debt_risk",
        "liquidity_risk",
        "profitability_risk",
        "volatility_risk",
        "market_trend_risk",
        "news_sentiment_risk",
    }),
    "dep_components": frozenset({
        "spend_concentration_risk",
        "material_single_source_risk",
        "geographic_concentration_risk",
        "spend_volatility_risk",
        "lead_time_risk",
    }),
}

_PILLAR_FOR_GROUP: dict[str, str] = {
    "geo_components": "geopolitical_risk_score",
    "perf_components": "performance_risk_score",
    "fin_components": "financial_risk_score",
    "dep_components": "dependency_risk_score",
}

# Country codes as stored in supplier_master / overview (uppercase)
ASIA_COUNTRY_CODES: frozenset[str] = frozenset({
    "CHINA", "INDIA", "VIETNAM", "INDONESIA", "JAPAN", "KOREA", "SOUTH_KOREA",
    "TAIWAN", "THAILAND", "SINGAPORE", "MALAYSIA", "PHILIPPINES", "PAKISTAN",
    "BANGLADESH", "MYANMAR", "CAMBODIA", "LAOS", "NEPAL", "SRI_LANKA", "HONG_KONG",
})

DEFAULT_TOP_SUPPLIER_LIMIT = 10


def _supplier_row_in_asia(row: dict[str, Any]) -> bool:
    raw_u = str(row.get("country") or "").strip().upper()
    raw_us = raw_u.replace(" ", "_")
    return raw_us in ASIA_COUNTRY_CODES or raw_u in ASIA_COUNTRY_CODES


def _apply_region_filter(rows: list[dict[str, Any]], region: str | None) -> list[dict[str, Any]]:
    r = str(region or "").strip().lower()
    if r != "asia":
        return rows
    return [row for row in rows if _supplier_row_in_asia(row)]


def _clamp_int(v: Any, default: int, *, lo: int, hi: int) -> int:
    try:
        x = int(v)
    except (TypeError, ValueError):
        x = default
    return max(lo, min(hi, x))


def run_query(
    name: str,
    params: dict[str, Any],
    *,
    srm_root: Path,
    get_overview: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    name = (name or "").strip()
    if name not in ALLOWED_QUERIES:
        return {
            "error": "unsupported_query",
            "query": name,
            "allowed": sorted(ALLOWED_QUERIES),
        }

    if name == "store_health":
        p = srm_store.db_path(srm_root)
        return {
            "sqlite_path": str(p),
            "exists": p.exists(),
            "rag_chunks": rag_store.rag_chunk_count(srm_root),
        }

    if name == "metric_explanation":
        metric = str(params.get("metric") or "").strip().lower()
        explanations: dict[str, str] = {
            "financial": (
                "**Financial risk** blends proxy-listed fundamentals and optional news when live pulls run:\n"
                "• **Debt** — leverage / solvency stress\n"
                "• **Liquidity** — short-term coverage\n"
                "• **Profitability** — margin / earnings quality\n"
                "• **Volatility** — price / earnings variability\n"
                "• **Market trend** — directional market pressure on the name\n"
                "• **News sentiment** — headline risk when available\n\n"
                "These roll into a **0–100** pillar score (higher = more financial risk), then into overall with the configured pillar weights."
            ),
            "operational": (
                "**Operational risk** is driven from your **PO history** and execution signals:\n"
                "• **Delivery** — lateness / schedule risk\n"
                "• **Quality** — defect / deviation pressure\n"
                "• **Fill rate** — order fulfillment gaps\n"
                "• **Rejection** — returns / reject intensity\n\n"
                "Sub-KPIs aggregate into the operational pillar score (**0–100**, higher = worse operational performance)."
            ),
            "geopolitical": (
                "**Geopolitical risk** summarizes **country-level** disruption signals where the supplier operates:\n"
                "• **Weather severity** — severe weather exposure\n"
                "• **Earthquake** — seismic risk\n"
                "• **Disaster alerts** — major incident / alert feeds\n"
                "• **News / conflict sentiment** — geopolitical headline risk\n\n"
                "Combined into a **0–100** score (higher = more external disruption risk)."
            ),
            "dependency": (
                "**Dependency risk** measures **portfolio reliance** on the supplier:\n"
                "• **Spend concentration** — share of spend\n"
                "• **Single-source materials** — lack of alternates\n"
                "• **Geographic concentration** — exposure clustering\n"
                "• **Spend volatility** — swinginess of spend\n"
                "• **Lead time** — time / schedule concentration\n\n"
                "Aggregated to **0–100** (higher = harder to substitute or more concentrated)."
            ),
        }
        text = explanations.get(metric)
        if not text:
            return {"error": "unknown_metric", "metric": metric, "allowed": sorted(explanations.keys())}
        return {"metric": metric, "explanation": text}

    if name == "operational_risk_breakdown":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        perf_keys = (
            "delivery_risk",
            "quality_risk",
            "fill_rate_risk",
            "rejection_risk",
        )
        sums: dict[str, float] = {k: 0.0 for k in perf_keys}
        counts: dict[str, int] = {k: 0 for k in perf_keys}
        level_ct = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}
        perf_scores: list[float] = []
        for r in rows:
            lv = str(r.get("performance_risk_level") or "").strip().upper()
            if lv in level_ct:
                level_ct[lv] += 1
            pv = r.get("performance_risk_score")
            if pv is not None:
                try:
                    fv = float(pv)
                    if not math.isnan(fv):
                        perf_scores.append(fv)
                except (TypeError, ValueError):
                    pass
            comp = r.get("perf_components")
            if not isinstance(comp, dict):
                continue
            for k in perf_keys:
                v = comp.get(k)
                if v is None:
                    continue
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    continue
                if math.isnan(fv):
                    continue
                sums[k] += fv
                counts[k] += 1
        avg_perf = round(sum(perf_scores) / len(perf_scores), 2) if perf_scores else None
        avgs = {
            k: (round(sums[k] / counts[k], 2) if counts[k] else None)
            for k in perf_keys
        }
        return {
            "total_suppliers": len(rows),
            "avg_performance_risk_score": avg_perf,
            "level_distribution": level_ct,
            "sub_kpi_averages": avgs,
        }

    if name == "dependency_risk_breakdown":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        dep_keys = (
            "spend_concentration_risk",
            "material_single_source_risk",
            "geographic_concentration_risk",
            "spend_volatility_risk",
            "lead_time_risk",
        )
        sums: dict[str, float] = {k: 0.0 for k in dep_keys}
        counts: dict[str, int] = {k: 0 for k in dep_keys}
        level_ct = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}
        dep_scores: list[float] = []
        for r in rows:
            lv = str(r.get("dependency_risk_level") or "").strip().upper()
            if lv in level_ct:
                level_ct[lv] += 1
            dv = r.get("dependency_risk_score")
            if dv is not None:
                try:
                    fv = float(dv)
                    if not math.isnan(fv):
                        dep_scores.append(fv)
                except (TypeError, ValueError):
                    pass
            comp = r.get("dep_components")
            if not isinstance(comp, dict):
                continue
            for k in dep_keys:
                v = comp.get(k)
                if v is None:
                    continue
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    continue
                if math.isnan(fv):
                    continue
                sums[k] += fv
                counts[k] += 1
        avg_dep = round(sum(dep_scores) / len(dep_scores), 2) if dep_scores else None
        avgs = {
            k: (round(sums[k] / counts[k], 2) if counts[k] else None)
            for k in dep_keys
        }
        return {
            "total_suppliers": len(rows),
            "avg_dependency_risk_score": avg_dep,
            "level_distribution": level_ct,
            "sub_kpi_averages": avgs,
        }

    if name == "portfolio_summary":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        if not rows:
            return {"supplier_count": 0, "summary": ov.get("summary"), "meta": ov.get("meta")}

        def avg(key: str) -> float | None:
            vals = []
            for r in rows:
                v = r.get(key)
                if v is None:
                    continue
                try:
                    x = float(v)
                except (TypeError, ValueError):
                    continue
                if not math.isnan(x):
                    vals.append(x)
            if not vals:
                return None
            return round(sum(vals) / len(vals), 4)

        def level_counts(level_key: str) -> dict[str, int]:
            m: dict[str, int] = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0, "OTHER": 0}
            for r in rows:
                lv = str(r.get(level_key) or "").strip().upper()
                if lv in m:
                    m[lv] += 1
                elif lv:
                    m["OTHER"] += 1
            return m

        return {
            "supplier_count": len(rows),
            "summary": ov.get("summary"),
            "meta": ov.get("meta"),
            "averages": {
                "overall_risk_score": avg("overall_risk_score"),
                "performance_risk_score": avg("performance_risk_score"),
                "financial_risk_score": avg("financial_risk_score"),
                "geopolitical_risk_score": avg("geopolitical_risk_score"),
                "dependency_risk_score": avg("dependency_risk_score"),
            },
            "level_counts_overall": level_counts("overall_risk_level"),
        }

    if name == "alert_statistics":
        stats = srm_store.alert_statistics(srm_root)
        try:
            ov = get_overview()
        except Exception:
            ov = {}
        rows = ov.get("suppliers") or []
        crit_n = sum(1 for r in rows if str(r.get("overall_risk_level") or "").upper() == "CRITICAL")
        count_only = bool(params.get("count_only"))
        list_suppliers = bool(params.get("list_suppliers"))
        stats["overall_critical_supplier_count"] = int(crit_n)
        stats["count_only"] = count_only
        stats["list_suppliers"] = list_suppliers
        crit_rows = [
            r for r in rows
            if str(r.get("overall_risk_level") or "").upper() == "CRITICAL"
        ]
        if count_only and not list_suppliers:
            stats["critical_suppliers"] = []
        else:
            stats["critical_suppliers"] = [
                {
                    "supplier_id": r.get("supplier_id"),
                    "supplier_name": r.get("supplier_name"),
                    "country": r.get("country"),
                    "overall_risk_score": r.get("overall_risk_score"),
                }
                for r in crit_rows
            ]
        return stats

    if name == "combined_auto_alerts_and_critical_alternates":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        critical_ids = [
            r.get("supplier_id") for r in rows
            if str(r.get("overall_risk_level") or "").upper() == "CRITICAL"
        ]
        pool = {
            "critical_supplier_count": len(critical_ids),
            "supplier_ids": critical_ids[:20],
        }
        alerts = srm_store.alert_statistics(srm_root)
        alerts["overall_critical_supplier_count"] = len(critical_ids)
        return {"alerts": alerts, "critical_alternate_pool": pool}

    if name == "snapshot_portfolio_trend":
        lim = int(params.get("limit_points") or 90)
        on_date = str(params.get("on_date") or "").strip()
        note: str | None = None
        if on_date:
            day_pts = srm_store.snapshot_portfolio_trend_for_calendar_day(srm_root, on_date)
            if not day_pts:
                return {
                    "points": [],
                    "on_date": on_date,
                    "note": f"No portfolio snapshot batches on {on_date}. Try another date or run Refresh data.",
                }
            if len(day_pts) == 1:
                pts = day_pts
                note = f"One snapshot batch on {on_date}."
            else:
                merged: dict[str, Any] = dict(day_pts[0])
                n_batches = len(day_pts)
                for key in ("avg_overall", "avg_performance", "avg_financial", "avg_geo", "avg_dependency"):
                    vals = []
                    for p in day_pts:
                        v = p.get(key)
                        if v is not None:
                            try:
                                vals.append(float(v))
                            except (TypeError, ValueError):
                                pass
                    merged[key] = round(sum(vals) / len(vals), 4) if vals else None
                scnts = [p.get("supplier_count") for p in day_pts if p.get("supplier_count") is not None]
                if scnts:
                    merged["supplier_count"] = int(round(sum(int(x) for x in scnts) / len(scnts)))
                merged["captured_at"] = f"{on_date} (avg of {n_batches} batches)"
                merged["source"] = "day_mean"
                pts = [merged]
                note = (
                    f"Averaged **{n_batches}** snapshot batches on **{on_date}** "
                    "(mean of batch-level portfolio averages — multiple refreshes the same day are combined)."
                )
        else:
            raw = srm_store.snapshot_portfolio_trend(srm_root, limit_points=max(lim, 400))
            pts = raw[: max(1, min(lim, 500))]
        return {"points": pts, "on_date": on_date or None, "note": note}

    if name == "po_operational_monthly_trend":
        lim = int(params.get("limit_months") or 24)
        wm = int(params.get("window_months") or 1)
        p = params or {}

        def _str_or_none(v: Any) -> str | None:
            if v is None:
                return None
            s = str(v).strip()
            return s if s else None

        return _po_operational_monthly_trend(
            srm_root,
            limit_months=lim,
            window_months=wm,
            period_start=_str_or_none(p.get("period_start")),
            period_end=_str_or_none(p.get("period_end")),
            year=_optional_int(p.get("year")),
            month=_optional_int(p.get("month")),
            supplier_id=_str_or_none(p.get("supplier_id")),
            supplier_ids=_str_or_none(p.get("supplier_ids")),
            material=_str_or_none(p.get("material")),
            active_status=_str_or_none(p.get("active_status")),
        )

    if name == "snapshot_daily_trend":
        lim = int(params.get("limit_days") or 365)
        return {"points": srm_store.list_daily_rollups(srm_root, limit=lim)}

    if name == "supplier_snapshot_series":
        sid = str(params.get("supplier_id") or "").strip()
        if not sid:
            return {"error": "invalid_params", "message": "supplier_id is required for supplier_snapshot_series"}
        lim = _clamp_int(params.get("limit"), 200, lo=1, hi=500)
        on_day = str(params.get("on_date") or "").strip()
        fetch_lim = max(lim, 500) if on_day else lim
        rows = srm_store.list_snapshots(srm_root, supplier_id=sid, limit=fetch_lim)
        if on_day:
            rows = [r for r in rows if str(r.get("captured_at") or "").startswith(on_day)]
            rows = rows[:lim]
        want_components = str(params.get("expand_components") or "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        series = []
        for r in reversed(rows):
            pt: dict[str, Any] = {
                "captured_at": r.get("captured_at"),
                "source": r.get("source"),
                "overall_score": r.get("overall_score"),
                "overall_level": r.get("overall_level"),
                "performance_score": r.get("performance_score"),
                "financial_score": r.get("financial_score"),
                "geo_score": r.get("geo_score"),
                "dependency_score": r.get("dependency_score"),
            }
            if want_components:
                pj = r.get("payload_json")
                if pj is not None:
                    pj = str(pj)
                comp = _snapshot_row_components(pj)
                if comp:
                    pt["components"] = comp
            series.append(pt)
        out: dict[str, Any] = {"supplier_id": sid, "points": series}
        if on_day:
            out["on_date"] = on_day
        return out

    if name == "supplier_risk_trend":
        sid = str(params.get("supplier_id") or "").strip()
        if not sid:
            return {"error": "invalid_params", "message": "supplier_id is required for supplier_risk_trend"}
        mode = str(params.get("mode") or "full").strip().lower()
        if mode not in ("full", "day", "range"):
            mode = "full"
        on_day = str(params.get("on_date") or "").strip()
        ds = str(params.get("on_date_start") or "").strip()
        de = str(params.get("on_date_end") or "").strip()
        # limit_points accepted for API compatibility; history window uses store cap.
        rows = srm_store.list_snapshots(srm_root, supplier_id=sid, limit=8000)
        if not rows:
            return {
                "supplier_id": sid,
                "mode": mode,
                "trend_direction": "insufficient_data",
                "trend": "insufficient_data",
                "trend_arrow": "",
                "note": "No snapshot history for this supplier.",
            }

        def _ts(r: dict[str, Any]) -> str:
            return str(r.get("captured_at") or "")

        def _day_key(r: dict[str, Any]) -> str:
            t = _ts(r)
            return t[:10] if len(t) >= 10 else ""

        def _fo(r: dict[str, Any]) -> float | None:
            v = r.get("overall_score")
            if v is None:
                return None
            try:
                fv = float(v)
            except (TypeError, ValueError):
                return None
            if math.isnan(fv):
                return None
            return fv

        def _fk(r: dict[str, Any], k: str) -> float | None:
            v = r.get(k)
            if v is None:
                return None
            try:
                fv = float(v)
            except (TypeError, ValueError):
                return None
            if math.isnan(fv):
                return None
            return fv

        filt = list(rows)
        if mode == "range" and ds and de:
            filt = [r for r in rows if ds <= _day_key(r) <= de]
        elif mode == "day" and on_day:
            filt = [r for r in rows if _ts(r).startswith(on_day)]

        scores = [_fo(r) for r in filt]
        scores_valid = [x for x in scores if x is not None]
        avg_overall = round(sum(scores_valid) / len(scores_valid), 4) if scores_valid else None

        chron = sorted(filt, key=_ts)
        if len(chron) < 2:
            out0: dict[str, Any] = {
                "supplier_id": sid,
                "mode": mode,
                "on_date": on_day or None,
                "on_date_start": ds or None,
                "on_date_end": de or None,
                "avg_overall": avg_overall,
                "points_available": len(filt),
                "trend_direction": "insufficient_data",
                "trend": "insufficient_data",
                "trend_arrow": "",
                "risk_change": None,
                "change": None,
                "note": "Need at least two snapshot rows for this filter to compute first-vs-last trend.",
            }
            if mode == "day" and on_day and chron:
                r0 = chron[0]
                out0["day_snapshots"] = [{
                    "captured_at": r0.get("captured_at"),
                    "overall_score": r0.get("overall_score"),
                    "performance_score": r0.get("performance_score"),
                    "financial_score": r0.get("financial_score"),
                    "geo_score": r0.get("geo_score"),
                    "dependency_score": r0.get("dependency_score"),
                }]
            return out0

        first_r, last_r = chron[0], chron[-1]
        o_first, o_last = _fo(first_r), _fo(last_r)
        risk_change = None
        trend_direction = "flat"
        if o_first is not None and o_last is not None:
            risk_change = round(o_last - o_first, 4)
            if risk_change > 0.5:
                trend_direction = "worsening"
            elif risk_change < -0.5:
                trend_direction = "improving"
            else:
                trend_direction = "stable"
        trend_arrow = ""
        if trend_direction == "worsening":
            trend_arrow = "↑"
        elif trend_direction == "improving":
            trend_arrow = "↓"
        elif trend_direction == "stable":
            trend_arrow = "→"

        pillar_delta: dict[str, float | None] = {}
        for p in ("performance_score", "financial_score", "geo_score", "dependency_score"):
            a, b = _fk(last_r, p), _fk(first_r, p)
            pillar_delta[p] = round(a - b, 4) if a is not None and b is not None else None

        out: dict[str, Any] = {
            "supplier_id": sid,
            "mode": mode,
            "on_date": on_day or None,
            "on_date_start": ds or None,
            "on_date_end": de or None,
            "avg_overall": avg_overall,
            "points_available": len(filt),
            "first_captured_at": first_r.get("captured_at"),
            "last_captured_at": last_r.get("captured_at"),
            "overall_first": o_first,
            "overall_last": o_last,
            "newest_captured_at": last_r.get("captured_at"),
            "previous_captured_at": first_r.get("captured_at"),
            "overall_newest": o_last,
            "overall_previous": o_first,
            "risk_change": risk_change,
            "trend_direction": trend_direction,
            "trend_arrow": trend_arrow,
            "trend": trend_direction,
            "pillar_delta": pillar_delta,
        }
        try:
            out["change"] = round(float(risk_change), 2) if risk_change is not None else None
        except (TypeError, ValueError):
            out["change"] = None
        if out.get("change") is not None and float(out["change"]) == 0.0:
            out["trend"] = "stable"
            out["trend_direction"] = "stable"
            out["trend_arrow"] = "→"

        if mode == "day" and on_day:
            day_snaps = []
            for r in chron[:40]:
                day_snaps.append({
                    "captured_at": r.get("captured_at"),
                    "overall_score": r.get("overall_score"),
                    "performance_score": r.get("performance_score"),
                    "financial_score": r.get("financial_score"),
                    "geo_score": r.get("geo_score"),
                    "dependency_score": r.get("dependency_score"),
                })
            out["day_snapshots"] = day_snaps

        return out

    if name == "supplier_comparison":
        raw_ids = params.get("supplier_ids") or []
        if not isinstance(raw_ids, list) or len(raw_ids) < 2:
            return {
                "error": "invalid_params",
                "message": "supplier_comparison requires supplier_ids with at least 2 entries",
            }
        ids_norm = [str(x).strip().upper() for x in raw_ids if str(x).strip()][:50]
        want = frozenset(ids_norm)
        ov = get_overview()
        rows = list(ov.get("suppliers") or [])
        picked = [r for r in rows if str(r.get("supplier_id") or "").strip().upper() in want]
        found_ids = {str(r.get("supplier_id") or "").strip().upper() for r in picked}
        missing = [i for i in ids_norm if i not in found_ids]
        if not picked:
            return {
                "note": "no data",
                "supplier_ids": ids_norm,
                "suppliers": [],
                "missing_supplier_ids": missing,
            }
        return {"supplier_ids": ids_norm, "suppliers": picked, "missing_supplier_ids": missing}

    if name == "supplier_subscore_ranking":
        group = str(params.get("component_group") or "").strip()
        key = str(params.get("component_key") or "").strip()
        if group not in SUBSCORE_KEYS:
            return {
                "error": "invalid_params",
                "message": f"component_group must be one of: {', '.join(sorted(SUBSCORE_KEYS))}",
            }
        allowed = SUBSCORE_KEYS[group]
        # Common LLM mis-keys from natural language ("financial risk", "geopolitical risk")
        _subkey_alias: dict[tuple[str, str], str] = {
            ("fin_components", "financial_risk"): "profitability_risk",
            ("fin_components", "financial"): "market_trend_risk",
            ("fin_components", "finance_risk"): "liquidity_risk",
            ("geo_components", "geo_political_risk"): "news_sentiment_risk",
            ("geo_components", "geopolitical_risk"): "news_sentiment_risk",
            ("geo_components", "political_risk"): "news_sentiment_risk",
            ("perf_components", "operational_risk"): "delivery_risk",
            ("perf_components", "performance_risk"): "delivery_risk",
            ("dep_components", "dependency_risk"): "spend_concentration_risk",
        }
        alias_target = _subkey_alias.get((group, key))
        if key not in allowed and alias_target and alias_target in allowed:
            key = alias_target
        if key not in allowed:
            return {
                "error": "invalid_params",
                "message": f"component_key '{key}' not allowed for {group}; allowed: {sorted(allowed)}",
            }
        lim = _clamp_int(params.get("limit"), 15, lo=1, hi=100)
        pillar_key = _PILLAR_FOR_GROUP[group]
        ov = get_overview()
        rows = ov.get("suppliers") or []
        scored: list[dict[str, Any]] = []
        for r in rows:
            comp = r.get(group)
            if not isinstance(comp, dict):
                continue
            v = comp.get(key)
            if v is None:
                continue
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if math.isnan(fv):
                continue
            scored.append(
                {
                    "supplier_id": r.get("supplier_id"),
                    "supplier_name": r.get("supplier_name"),
                    "subscore": round(fv, 4),
                    "pillar_score": r.get(pillar_key),
                }
            )
        scored.sort(key=lambda x: (-float(x["subscore"]), str(x.get("supplier_id") or "")))
        scored = scored[:lim]
        return {
            "component_group": group,
            "component_key": key,
            "pillar_field": pillar_key,
            "suppliers": scored,
        }

    if name == "top_risk_suppliers":
        ov = get_overview()
        rows = _apply_region_filter(list(ov.get("suppliers") or []), str(params.get("region") or "") or None)
        pillar = str(params.get("pillar") or "overall").strip().lower()
        country_f = str(params.get("country") or "").strip().upper()
        score_key_map = {
            "overall": "overall_risk_score",
            "operational": "performance_risk_score",
            "performance": "performance_risk_score",
            "financial": "financial_risk_score",
            "geopolitical": "geopolitical_risk_score",
            "dependency": "dependency_risk_score",
        }
        score_key = score_key_map.get(pillar, "overall_risk_score")
        level_key = score_key.replace("_score", "_level")
        lim = _clamp_int(params.get("limit"), DEFAULT_TOP_SUPPLIER_LIMIT, lo=1, hi=50)
        countries_set: frozenset[str] | None = None
        raw_cs = params.get("countries")
        if isinstance(raw_cs, list) and raw_cs:
            countries_set = frozenset(str(x).strip().upper() for x in raw_cs if str(x).strip())
        order = str(params.get("order") or "desc").strip().lower()
        reverse = str(order) != "asc"
        scored = []
        for r in rows:
            if country_f:
                if not _country_matches_filter(str(r.get("country") or ""), country_f):
                    continue
            if countries_set is not None:
                rc = str(r.get("country") or "").strip().upper()
                if rc not in countries_set:
                    continue
            v = r.get(score_key)
            if v is None:
                continue
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if math.isnan(fv):
                continue
            scored.append({
                "supplier_id": r.get("supplier_id"),
                "supplier_name": r.get("supplier_name"),
                "country": r.get("country"),
                "score": round(fv, 2),
                "level": str(r.get(level_key) or "").upper(),
            })
        scored.sort(key=lambda x: x["score"], reverse=reverse)
        out: dict[str, Any] = {
            "pillar": pillar,
            "score_field": score_key,
            "suppliers": scored[:lim],
            "order": "asc" if not reverse else "desc",
        }
        if country_f:
            out["country_filter"] = country_f
        if countries_set is not None:
            out["countries_filter"] = sorted(countries_set)
        return out

    if name == "country_risk_summary":
        ov = get_overview()
        region = str(params.get("region") or "").strip().lower()
        rows = _apply_region_filter(list(ov.get("suppliers") or []), region or None)
        by_country: dict[str, dict[str, Any]] = {}
        for r in rows:
            c = str(r.get("country") or "Unknown").strip() or "Unknown"
            if c not in by_country:
                by_country[c] = {"country": c, "count": 0, "scores": [], "levels": {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}}
            by_country[c]["count"] += 1
            lv = str(r.get("overall_risk_level") or "").upper()
            if lv in by_country[c]["levels"]:
                by_country[c]["levels"][lv] += 1
            v = r.get("overall_risk_score")
            if v is not None:
                try:
                    fv = float(v)
                    if not math.isnan(fv):
                        by_country[c]["scores"].append(fv)
                except (TypeError, ValueError):
                    pass
        result_list = []
        for c, info in by_country.items():
            avg = round(sum(info["scores"]) / len(info["scores"]), 2) if info["scores"] else None
            result_list.append({
                "country": c,
                "supplier_count": info["count"],
                "avg_overall_risk": avg,
                "high_critical_count": info["levels"]["HIGH"] + info["levels"]["CRITICAL"],
                "levels": info["levels"],
            })
        result_list.sort(key=lambda x: -(x["high_critical_count"]))
        fc = params.get("focus_countries")
        if isinstance(fc, list) and fc:
            want = {str(x).strip().upper() for x in fc if str(x).strip()}
            result_list = [x for x in result_list if str(x.get("country") or "").upper() in want]
        if not result_list:
            return {
                "note": "no data",
                "countries": [],
                "focus_countries": fc if isinstance(fc, list) else None,
            }
        out_cr: dict[str, Any] = {"countries": result_list, "focus_countries": fc if isinstance(fc, list) else None}
        if params.get("comparison"):
            out_cr["comparison"] = True
        return out_cr

    if name == "country_facts":
        ov = get_overview()
        region = str(params.get("region") or "").strip().lower()
        rows = _apply_region_filter(list(ov.get("suppliers") or []), region or None)
        fact = str(params.get("fact") or "").strip().lower()
        by_country: dict[str, dict[str, Any]] = {}
        for r in rows:
            c = str(r.get("country") or "Unknown").strip() or "Unknown"
            if c not in by_country:
                by_country[c] = {"country": c, "count": 0, "scores": [], "levels": {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}}
            by_country[c]["count"] += 1
            lv = str(r.get("overall_risk_level") or "").upper()
            if lv in by_country[c]["levels"]:
                by_country[c]["levels"][lv] += 1
            v = r.get("overall_risk_score")
            if v is not None:
                try:
                    fv = float(v)
                    if not math.isnan(fv):
                        by_country[c]["scores"].append(fv)
                except (TypeError, ValueError):
                    pass
        result_list: list[dict[str, Any]] = []
        for c, info in by_country.items():
            avg = round(sum(info["scores"]) / len(info["scores"]), 2) if info["scores"] else None
            result_list.append({
                "country": c,
                "supplier_count": info["count"],
                "avg_overall_risk": avg,
                "high_critical_count": info["levels"]["HIGH"] + info["levels"]["CRITICAL"],
                "levels": info["levels"],
            })
        if fact == "most_suppliers":
            if not result_list:
                return {"fact": fact, "leader": None}
            leader = max(result_list, key=lambda x: int(x["supplier_count"]))
            return {"fact": fact, "leader": leader, "meta": {"overview_generated_at": (ov.get("meta") or {}).get("overview_generated_at")}}
        if fact == "avg_overall_extremes":
            with_avg = [x for x in result_list if x.get("avg_overall_risk") is not None]
            if not with_avg:
                return {"fact": fact, "highest": None, "lowest": None}
            hi = max(with_avg, key=lambda x: float(x["avg_overall_risk"]))
            lo = min(with_avg, key=lambda x: float(x["avg_overall_risk"]))
            return {
                "fact": fact,
                "highest": hi,
                "lowest": lo,
                "meta": {"overview_generated_at": (ov.get("meta") or {}).get("overview_generated_at")},
            }
        if fact == "avg_overall_max":
            with_avg = [x for x in result_list if x.get("avg_overall_risk") is not None]
            if not with_avg:
                return {"fact": fact, "highest": None, "meta": {"overview_generated_at": (ov.get("meta") or {}).get("overview_generated_at")}}
            hi = max(with_avg, key=lambda x: float(x["avg_overall_risk"]))
            return {
                "fact": fact,
                "highest": hi,
                "region": region or None,
                "meta": {"overview_generated_at": (ov.get("meta") or {}).get("overview_generated_at")},
            }
        if fact == "avg_overall_min":
            with_avg = [x for x in result_list if x.get("avg_overall_risk") is not None]
            if not with_avg:
                return {"fact": fact, "lowest": None, "region": region or None, "meta": {"overview_generated_at": (ov.get("meta") or {}).get("overview_generated_at")}}
            lo = min(with_avg, key=lambda x: float(x["avg_overall_risk"]))
            return {
                "fact": fact,
                "lowest": lo,
                "region": region or None,
                "meta": {"overview_generated_at": (ov.get("meta") or {}).get("overview_generated_at")},
            }
        return {"error": "invalid_params", "message": f"country_facts: unknown fact '{fact}'"}

    if name == "pillar_level_distribution":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        pillars = {
            "overall": "overall_risk_level",
            "operational": "performance_risk_level",
            "financial": "financial_risk_level",
            "geopolitical": "geopolitical_risk_level",
            "dependency": "dependency_risk_level",
        }
        dist: dict[str, dict[str, int]] = {}
        for label, key in pillars.items():
            d = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}
            for r in rows:
                lv = str(r.get(key) or "").upper()
                if lv in d:
                    d[lv] += 1
            dist[label] = d
        if bool(params.get("compare_financial_operational")):
            return {
                "total_suppliers": len(rows),
                "comparison_financial_operational": True,
                "operational": dist.get("operational", {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}),
                "financial": dist.get("financial", {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}),
            }
        out: dict[str, Any] = {"total_suppliers": len(rows), "distributions": dist}
        pf = str(params.get("pillar") or "").strip().lower()
        lf = str(params.get("level") or "").strip().upper()
        if pf in dist and lf in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
            out["filtered"] = {"pillar": pf, "level": lf, "count": int(dist[pf].get(lf, 0))}
        return out

    if name == "critical_supplier_list":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        pillar = str(params.get("pillar") or "overall").strip().lower()
        want_lv = str(params.get("level") or "CRITICAL").strip().upper()
        if want_lv not in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
            want_lv = "CRITICAL"
        level_key_map = {
            "overall": "overall_risk_level",
            "operational": "performance_risk_level",
            "financial": "financial_risk_level",
            "geopolitical": "geopolitical_risk_level",
            "dependency": "dependency_risk_level",
        }
        score_key_map2 = {
            "overall": "overall_risk_score",
            "operational": "performance_risk_score",
            "financial": "financial_risk_score",
            "geopolitical": "geopolitical_risk_score",
            "dependency": "dependency_risk_score",
        }
        level_key2 = level_key_map.get(pillar, "overall_risk_level")
        score_key2 = score_key_map2.get(pillar, "overall_risk_score")
        country_f = str(params.get("country") or "").strip().upper()
        _sub_keys: dict[str, tuple[str, tuple[str, ...]]] = {
            "operational": ("perf_components", ("delivery_risk", "quality_risk", "fill_rate_risk", "rejection_risk")),
            "financial": ("fin_components", (
                "debt_risk", "liquidity_risk", "profitability_risk", "volatility_risk",
                "market_trend_risk", "news_sentiment_risk",
            )),
            "geopolitical": ("geo_components", (
                "weather_severity_risk", "earthquake_risk", "disaster_alert_risk", "news_sentiment_risk",
            )),
            "dependency": ("dep_components", (
                "spend_concentration_risk", "material_single_source_risk", "geographic_concentration_risk",
                "spend_volatility_risk", "lead_time_risk",
            )),
            "overall": ("", ()),
        }
        comp_grp, sk_list = _sub_keys.get(pillar, ("", ()))
        out_rows: list[dict[str, Any]] = []
        for r in rows:
            if country_f:
                if not _country_matches_filter(str(r.get("country") or ""), country_f):
                    continue
            lv = str(r.get(level_key2) or "").upper()
            if lv == want_lv:
                row_out: dict[str, Any] = {
                    "supplier_id": r.get("supplier_id"),
                    "supplier_name": r.get("supplier_name"),
                    "country": r.get("country"),
                    "score": r.get(score_key2),
                }
                if comp_grp and sk_list:
                    comp = r.get(comp_grp)
                    if isinstance(comp, dict):
                        row_out["sub_kpis"] = {k: comp.get(k) for k in sk_list}
                out_rows.append(row_out)
        high_first = want_lv in ("CRITICAL", "HIGH")

        def _row_sort_key(x: dict[str, Any]) -> tuple[float, str]:
            sc = float(x["score"] or 0)
            sid = str(x.get("supplier_id") or "")
            return (-sc, sid) if high_first else (sc, sid)

        out_rows.sort(key=_row_sort_key)
        out_cs: dict[str, Any] = {"pillar": pillar, "level": want_lv, "count": len(out_rows), "suppliers": out_rows}
        if country_f:
            out_cs["country_filter"] = country_f
        return out_cs

    if name == "multi_pillar_critical":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        multi = []
        pillar_levels = {
            "operational": "performance_risk_level",
            "financial": "financial_risk_level",
            "geopolitical": "geopolitical_risk_level",
            "dependency": "dependency_risk_level",
        }
        for r in rows:
            crit_pillars = []
            for label, key in pillar_levels.items():
                if str(r.get(key) or "").upper() == "CRITICAL":
                    crit_pillars.append(label)
            if len(crit_pillars) > 1:
                multi.append({
                    "supplier_id": r.get("supplier_id"),
                    "supplier_name": r.get("supplier_name"),
                    "critical_pillars": crit_pillars,
                    "overall_score": r.get("overall_risk_score"),
                })
        return {"count": len(multi), "suppliers": multi}

    if name == "alternate_count_for_critical":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        critical_ids = [
            r.get("supplier_id") for r in rows
            if str(r.get("overall_risk_level") or "").upper() == "CRITICAL"
        ]
        return {"critical_supplier_count": len(critical_ids), "supplier_ids": critical_ids[:20]}

    if name == "alternate_ranking_help":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        hint = str(params.get("country") or "").strip().upper() or "UNKNOWN"

        def _country_match(row_country: str) -> bool:
            c = str(row_country or "").strip().upper()
            if not c:
                return False
            if hint == "USA":
                return c in ("USA", "US") or "UNITED STATES" in c
            if hint == "UK":
                return c in ("UK", "UNITED KINGDOM", "GREAT BRITAIN")
            return hint == c or hint in c

        matches = [r for r in rows if _country_match(str(r.get("country") or ""))][:30]
        slim = [
            {
                "supplier_id": r.get("supplier_id"),
                "supplier_name": r.get("supplier_name"),
                "country": r.get("country"),
            }
            for r in matches
        ]
        return {
            "country_filter": hint,
            "supplier_count": len(slim),
            "suppliers": slim,
            "note": (
                "Ranked alternates are computed for a **focal supplier ID** (format V###), using shared materials "
                "and the alternate pipeline — not for a country alone. Pick a supplier from the list and ask, "
                "for example: **alternate supplier for V001**."
            ),
        }

    if name == "ranked_alternates_for_supplier":
        from analytics import alternate_engine, alternate_ranking

        sid = str(params.get("supplier_id") or "").strip()
        if not sid:
            return {"error": "invalid_params", "message": "supplier_id is required for ranked_alternates_for_supplier"}
        lim = _clamp_int(params.get("limit"), 20, lo=1, hi=50)
        mc = params.get("material_code")
        mc = str(mc).strip() if mc else None
        fp = params.get("full_pipeline", True)
        if isinstance(fp, str):
            fp = fp.strip().lower() in ("1", "true", "yes")
        engine = _get_risk_engine(srm_root)
        ov = get_overview()
        by_id = {str(r.get("supplier_id")): r for r in (ov.get("suppliers") or [])}
        if fp:
            out = alternate_engine.evaluate_alternates_full_pipeline(
                engine,
                srm_root,
                sid,
                material_code=mc,
                limit=lim,
                overview_by_id=by_id,
            )
        else:
            raw = engine.get_alternate_suppliers_with_fallback(sid, material_code=mc, limit=min(lim, 200))
            alts = raw.get("alternates") or []
            focal_row = by_id.get(sid)
            pref = srm_store.preferred_alternate_ids_for_focal(
                srm_root, sid, limit=80, material_code=mc
            )
            ranked = alternate_ranking.rank_alternates(
                srm_root,
                sid,
                focal_row,
                list(alts),
                by_id,
                user_preferred_alternate_ids=pref,
            )
            out = {
                "focal_supplier_id": sid,
                "alternates": ranked[:lim],
                "ranking": {"enabled": True, "mode": "legacy_ranked"},
            }
        alts = out.get("alternates") or []
        focal_row = by_id.get(sid) or {}
        focal_ov = focal_row.get("overall_risk_score")
        slim: list[dict[str, Any]] = []
        for a in alts[:lim]:
            aid = str(a.get("supplier_id") or "")
            lr = a.get("live_risk") if isinstance(a.get("live_risk"), dict) else {}
            slim.append({
                "supplier_id": aid,
                "supplier_name": a.get("supplier_name") or (by_id.get(aid) or {}).get("supplier_name"),
                "shared_material_count": a.get("shared_material_count"),
                "rank_index": a.get("pipeline_rank_index") or a.get("rank_index"),
                "rank_score": a.get("rank_score"),
                "pipeline_final_score": a.get("pipeline_final_score"),
                "batch_overall_risk_score": a.get("batch_overall_risk_score"),
                "live_overall_risk_score": lr.get("overall_risk_score") if lr else None,
                "confidence_0_100": alternate_engine.heuristic_alternate_confidence_0_100(focal_ov, a),
            })
        mode = (out.get("ranking") or {}).get("mode", "full_pipeline")
        return {
            "focal_supplier_id": sid,
            "ranking_mode": mode,
            "alternate_count": len(slim),
            "alternates": slim,
        }

    if name == "spend_at_risk":
        ov = get_overview()
        rows = ov.get("suppliers") or []
        total_spend = 0.0
        risk_spend = 0.0
        for r in rows:
            spend = r.get("total_spend")
            if spend is None:
                continue
            try:
                sv = float(spend)
            except (TypeError, ValueError):
                continue
            if math.isnan(sv):
                continue
            total_spend += sv
            lv = str(r.get("overall_risk_level") or "").upper()
            if lv in ("HIGH", "CRITICAL"):
                risk_spend += sv
        pct = round(100 * risk_spend / total_spend, 2) if total_spend > 0 else None
        return {
            "total_spend": round(total_spend, 2),
            "spend_at_risk": round(risk_spend, 2),
            "pct_at_risk": pct,
        }

    if name == "supplier_trend_movers":
        direction = str(params.get("direction") or "worsening").strip().lower()
        lim = _clamp_int(params.get("limit"), 15, lo=1, hi=50)
        mode = str(params.get("mode") or "full").strip().lower()
        on_date = str(params.get("on_date") or "").strip()
        if direction not in ("improving", "worsening"):
            return {"direction": direction, "count": 0, "suppliers": [], "note": "direction must be 'improving' or 'worsening'"}

        def _rows_for_day(rows: list[dict[str, Any]], day: str) -> list[dict[str, Any]]:
            if not day:
                return rows
            return [r for r in rows if str(r.get("captured_at") or "").startswith(day)]

        deltas: list[dict[str, Any]] = []

        if mode == "recent":
            trend_pts = srm_store.snapshot_portfolio_trend(srm_root, limit_points=40)
            if on_date:
                trend_pts = [p for p in trend_pts if str(p.get("captured_at") or "").startswith(on_date)]
            if len(trend_pts) < 2:
                return {
                    "direction": direction,
                    "mode": mode,
                    "on_date": on_date or None,
                    "count": 0,
                    "suppliers": [],
                    "note": (
                        f"Need at least two snapshot batches{(' on ' + on_date) if on_date else ''} for recent comparison."
                    ),
                }
            latest_ts = trend_pts[0].get("captured_at", "")
            prev_ts = trend_pts[1].get("captured_at", "")
            latest_rows = srm_store.list_snapshots(srm_root, captured_after=prev_ts, limit=2000)
            latest_rows = _rows_for_day(latest_rows, on_date)
            latest_by_id: dict[str, dict] = {}
            prev_by_id: dict[str, dict] = {}
            for r in latest_rows:
                sid = r.get("supplier_id")
                ts = r.get("captured_at", "")
                if not sid:
                    continue
                if ts >= latest_ts:
                    latest_by_id.setdefault(sid, r)
                elif ts >= prev_ts and ts < latest_ts:
                    prev_by_id.setdefault(sid, r)
            if not latest_by_id or not prev_by_id:
                all_rows = srm_store.list_snapshots(srm_root, limit=5000)
                all_rows = _rows_for_day(all_rows, on_date)
                ts_set: set[str] = set()
                for r in all_rows:
                    ts_set.add(str(r.get("captured_at") or ""))
                sorted_ts = sorted(ts_set, reverse=True)
                if len(sorted_ts) < 2:
                    return {
                        "direction": direction,
                        "mode": mode,
                        "on_date": on_date or None,
                        "count": 0,
                        "suppliers": [],
                        "note": "Only one snapshot batch in scope — cannot compare recent vs previous.",
                    }
                t_latest = sorted_ts[0]
                t_prev = sorted_ts[1]
                latest_by_id = {}
                prev_by_id = {}
                for r in all_rows:
                    sid = r.get("supplier_id")
                    ts = r.get("captured_at", "")
                    if sid and ts == t_latest:
                        latest_by_id.setdefault(sid, r)
                    elif sid and ts == t_prev:
                        prev_by_id.setdefault(sid, r)
            for sid, curr_r in latest_by_id.items():
                prev_r = prev_by_id.get(sid)
                if not prev_r:
                    continue
                try:
                    curr = float(curr_r.get("overall_score", 0))
                    prev = float(prev_r.get("overall_score", 0))
                except (TypeError, ValueError):
                    continue
                delta = curr - prev
                if abs(delta) < 0.01:
                    continue
                deltas.append({
                    "supplier_id": sid,
                    "supplier_name": curr_r.get("supplier_name", sid),
                    "current_score": round(curr, 2),
                    "previous_score": round(prev, 2),
                    "delta": round(delta, 2),
                    "current_level": curr_r.get("overall_level", ""),
                })
        else:
            # full history: earliest vs latest overall score per supplier (optional calendar-day filter).
            all_rows = srm_store.list_snapshots(srm_root, limit=12000)
            all_rows = _rows_for_day(all_rows, on_date)
            by_sid: dict[str, list[tuple[str, float, dict[str, Any]]]] = {}
            for r in all_rows:
                sid = r.get("supplier_id")
                if not sid:
                    continue
                ts = str(r.get("captured_at") or "")
                try:
                    sc = float(r.get("overall_score"))
                except (TypeError, ValueError):
                    continue
                if math.isnan(sc):
                    continue
                by_sid.setdefault(str(sid), []).append((ts, sc, r))
            for sid, series in by_sid.items():
                series.sort(key=lambda x: x[0])
                if len(series) < 2:
                    continue
                first_sc = series[0][1]
                last_sc = series[-1][1]
                last_r = series[-1][2]
                delta = last_sc - first_sc
                if abs(delta) < 0.01:
                    continue
                deltas.append({
                    "supplier_id": sid,
                    "supplier_name": last_r.get("supplier_name", sid),
                    "current_score": round(last_sc, 2),
                    "previous_score": round(first_sc, 2),
                    "delta": round(delta, 2),
                    "current_level": last_r.get("overall_level", ""),
                })

        if direction == "improving":
            deltas = [d for d in deltas if d["delta"] < 0]
            deltas.sort(key=lambda x: x["delta"])
            return {"direction": direction, "mode": mode, "on_date": on_date or None, "count": len(deltas), "suppliers": deltas[:lim]}
        if direction == "worsening":
            deltas = [d for d in deltas if d["delta"] > 0]
            deltas.sort(key=lambda x: -x["delta"])
            return {"direction": direction, "mode": mode, "on_date": on_date or None, "count": len(deltas), "suppliers": deltas[:lim]}
        return {"direction": direction, "mode": mode, "on_date": on_date or None, "count": 0, "suppliers": []}

    if name == "risk_scores_export":
        return {"export_path": "/api/export/risk-scores.csv"}

    raise RuntimeError("unhandled query")
