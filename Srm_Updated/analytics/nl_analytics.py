"""
Natural-language analytics chat.

1. Rules attempt to match a structured query first.
2. Optional LLM-based query router maps to a structured query.
3. If neither matches, the LLM answers freely using a portfolio context summary.
"""

from __future__ import annotations

import json
import logging
import math
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from analytics import azure_llm, metrics_api

logger = logging.getLogger(__name__)

# Default list size for top supplier-style queries (routing + UX consistency).
DEFAULT_TOP_SUPPLIER_LIMIT = 10


def _norm(s: str) -> str:
    t = (s or "").replace("-", " ")
    t = re.sub(r"\s+", " ", t.lower().strip())
    t = re.sub(r"\brsk\b", "risk", t)
    t = t.replace("spplier", "supplier")
    t = re.sub(r"\bvendors?\b", "supplier", t)
    # Phrase-safe NL synonyms for routing (word-boundary where it matters)
    t = re.sub(r"\bscores?\b", "risk", t)
    t = re.sub(r"\bratings?\b", "risk", t)
    t = re.sub(r"\bhighest\s+rated\b", "highest risk", t)
    t = re.sub(r"\bmost\s+risky\b", "highest risk", t)
    t = re.sub(r"\bleast\s+risky\b", "lowest risk", t)
    t = re.sub(r"\bleast\s+risk\b", "lowest risk", t)
    t = re.sub(r"\b(worst|bad|problematic)\b", "high risk", t)
    t = re.sub(r"\bhigh risk\s+risk\b", "high risk", t)
    t = re.sub(r"\bissues?\b", "risk", t)
    t = re.sub(r"\brisky\b", "high risk", t)
    t = re.sub(r"\bbest\s+suppliers?\b", "lowest risk suppliers", t)
    t = re.sub(r"\bbest\b(?=\s+(country|countries)\b)", "lowest risk", t)
    t = re.sub(r"\btop\s+risk\b", "highest risk", t)
    # Do not map "top supplier(s)" → "highest risk supplier" — breaks ambiguity handling for plain "top suppliers".
    t = re.sub(r"\btop\s+country\b", "highest risk country", t)
    t = re.sub(r"\bhigh risk\s+(country|supplier)\s+for\s+risk\b", r"high risk \1", t)
    return t


def _ambiguous_query_summary(params: dict[str, Any]) -> str:
    topic = str((params or {}).get("topic") or "")
    if topic == "top_suppliers":
        return (
            "That could mean different things. Do you want **highest-risk** suppliers (worst scores first), "
            "or **lowest-risk** suppliers? Say which, and optionally a country or count "
            '(e.g. "top 5 highest-risk in China").'
        )
    return (
        "I need a bit more detail to run the right analysis. Rephrase with a specific metric, scope, or supplier IDs."
    )


def _extract_country_filter(m: str) -> str | None:
    """Map common region phrases to overview country codes (uppercase)."""
    if "usa" in m or "united states" in m or "u.s." in m or re.search(r"\bu\.s\b", m):
        return "USA"
    if "china" in m and "taiwan" not in m:
        return "CHINA"
    if "vietnam" in m:
        return "VIETNAM"
    if "india" in m:
        return "INDIA"
    if "japan" in m:
        return "JAPAN"
    if "korea" in m and "south" not in m:
        return "KOREA"
    if "south korea" in m:
        return "KOREA"
    if "taiwan" in m:
        return "TAIWAN"
    if "indonesia" in m:
        return "INDONESIA"
    if "thailand" in m:
        return "THAILAND"
    if "brazil" in m:
        return "BRAZIL"
    if "sweden" in m:
        return "SWEDEN"
    if "uk" in m or "britain" in m or "united kingdom" in m:
        return "UK"
    return None


def _extract_multi_countries(m: str) -> list[str]:
    """Order-preserving list of overview country codes mentioned in normalized text."""
    out: list[str] = []
    seen: set[str] = set()
    for mo in re.finditer(
        r"\b(usa|united states|u\.s\.|china|india|vietnam|japan|korea|south korea|taiwan|indonesia|thailand|brazil|uk|britain|united kingdom|sweden)\b",
        m,
    ):
        raw = mo.group(1)
        c: str | None = None
        if raw in ("usa", "united states", "u.s."):
            c = "USA"
        elif raw == "china":
            c = "CHINA"
        elif raw == "india":
            c = "INDIA"
        elif raw == "vietnam":
            c = "VIETNAM"
        elif raw == "japan":
            c = "JAPAN"
        elif raw in ("korea", "south korea"):
            c = "KOREA"
        elif raw == "taiwan":
            c = "TAIWAN"
        elif raw == "indonesia":
            c = "INDONESIA"
        elif raw == "thailand":
            c = "THAILAND"
        elif raw == "brazil":
            c = "BRAZIL"
        elif raw in ("uk", "britain", "united kingdom"):
            c = "UK"
        elif raw == "sweden":
            c = "SWEDEN"
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out


_LLM_QUERY_ALIASES: dict[str, str] = {
    "top_suppliers": "top_risk_suppliers",
    "riskiest_suppliers": "top_risk_suppliers",
    "supplier_top_risk": "top_risk_suppliers",
}


def merge_context_params(query: str | None, params: dict[str, Any], message: str) -> dict[str, Any]:
    """Attach country filter when query supports it and message names a region."""
    if query == "ambiguous_query":
        return dict(params or {})
    if not query or not isinstance(params, dict):
        return dict(params or {})
    out = dict(params)
    m = _norm(message)
    if query in ("country_facts", "country_risk_summary") and not str(out.get("region") or "").strip() and "asia" in m:
        out["region"] = "asia"
    if query == "country_risk_summary" and not out.get("focus_countries"):
        multi = _extract_multi_countries(m)
        if len(multi) >= 2 and ("vs" in m or "versus" in m or "compare" in m or " and " in m):
            out["focus_countries"] = multi
    if query == "top_risk_suppliers":
        if not str(out.get("region") or "").strip() and "asia" in m:
            out["region"] = "asia"
        if not str(out.get("country") or "").strip():
            c = _extract_country_filter(m)
            if c:
                out["country"] = c
        if not out.get("countries") and len(_extract_multi_countries(m)) >= 2:
            out["countries"] = _extract_multi_countries(m)
    if query == "critical_supplier_list":
        if not str(out.get("country") or "").strip():
            c2 = _extract_country_filter(m)
            if c2:
                out["country"] = c2
    return out


def extract_trend_anchor_date(text: str, default_year: int = 2026) -> str | None:
    """Return YYYY-MM-DD if the user named a calendar day (e.g. '23 apr', 'apr 23', '24th april', '2026-04-23')."""
    raw = (text or "").strip()
    if not raw:
        return None
    for blob in (raw, _norm(raw)):
        iso = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", blob)
        if iso:
            return f"{iso.group(1)}-{iso.group(2)}-{iso.group(3)}"
        dmy = re.search(r"\b(\d{1,2})[/.](\d{1,2})[/.](20\d{2})\b", blob)
        if dmy:
            dd, mo, yy = int(dmy.group(1)), int(dmy.group(2)), int(dmy.group(3))
            if 1 <= mo <= 12 and 1 <= dd <= 31:
                return f"{yy}-{mo:02d}-{dd:02d}"
        mdy = re.search(r"\b(\d{1,2})[/.](\d{1,2})\b", blob)
        if mdy and re.search(r"\b20\d{2}\b", blob):
            continue
        low = blob.lower()
        months = (
            ("january", 1), ("february", 2), ("march", 3), ("april", 4), ("may", 5), ("june", 6),
            ("july", 7), ("august", 8), ("september", 9), ("october", 10), ("november", 11), ("december", 12),
            ("jan", 1), ("feb", 2), ("mar", 3), ("apr", 4), ("may", 5), ("jun", 6),
            ("jul", 7), ("aug", 8), ("sep", 9), ("oct", 10), ("nov", 11), ("dec", 12),
        )
        for name, num in months:
            if name not in low:
                continue
            dm = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+{re.escape(name)}\b", low)
            if not dm:
                dm = re.search(rf"\b{re.escape(name)}\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", low)
            if dm:
                d = int(dm.group(1))
                if 1 <= d <= 31:
                    return f"{default_year}-{num:02d}-{d:02d}"
        md = re.search(r"\b(\d{1,2})[/\-](\d{1,2})\b", low)
        if md and not re.search(r"\b20\d{2}\b", low):
            mo, dpart = int(md.group(1)), int(md.group(2))
            if 1 <= mo <= 12 and 1 <= dpart <= 31:
                return f"{default_year}-{mo:02d}-{dpart:02d}"
    return None


def extract_trend_date_range(text: str, default_year: int = 2026) -> tuple[str, str] | None:
    """Return (start_iso, end_iso) when the user names a span (two ISO dates, or 'apr 20 to apr 26', 'between X and Y')."""
    raw = (text or "").strip()
    if not raw:
        return None
    isos = sorted(set(re.findall(r"\b(20\d{2}-\d{2}-\d{2})\b", raw)))
    if len(isos) >= 2:
        return isos[0], isos[-1]
    low = _norm(raw)
    between_m = re.search(r"\bbetween\s+(.+?)\s+and\s+(.+)$", low)
    if between_m:
        d1 = extract_trend_anchor_date(between_m.group(1).strip(), default_year=default_year)
        d2 = extract_trend_anchor_date(between_m.group(2).strip(), default_year=default_year)
        if d1 and d2:
            return (min(d1, d2), max(d1, d2))
    for sep in (" to ", " through ", " – ", " — "):
        if sep in low:
            a, b = low.split(sep, 1)
            d1 = extract_trend_anchor_date(a.strip(), default_year=default_year)
            d2 = extract_trend_anchor_date(b.strip(), default_year=default_year)
            if d1 and d2 and d1 != d2:
                return (min(d1, d2), max(d1, d2))
    return None


def _supplier_risk_trend_route_params(message: str, m: str, supplier_id: str) -> dict[str, Any]:
    sid = str(supplier_id).strip().upper()
    params: dict[str, Any] = {"supplier_id": sid, "limit_points": 30, "mode": "full"}
    dr = extract_trend_date_range(message)
    if dr:
        params["mode"] = "range"
        params["on_date_start"], params["on_date_end"] = dr[0], dr[1]
    elif extract_trend_anchor_date(message):
        params["mode"] = "day"
    return params


def apply_supplier_trend_date_params(query: str, params: dict[str, Any], message: str) -> dict[str, Any]:
    """Normalize supplier_risk_trend date/mode from free text (shared by run_nl_analytics + LangGraph)."""
    if query != "supplier_risk_trend":
        return dict(params)
    out = dict(params)
    dr = extract_trend_date_range(message)
    if dr:
        out["mode"] = "range"
        out["on_date_start"], out["on_date_end"] = dr[0], dr[1]
        out.pop("on_date", None)
        return out
    d = extract_trend_anchor_date(message)
    if d:
        out["on_date"] = d
        out["mode"] = "day"
        return out
    if str(out.get("mode") or "").strip().lower() not in ("range", "day"):
        out["mode"] = "full"
    return out


def route_rules(message: str) -> tuple[str | None, dict[str, Any]]:
    m = _norm(message)
    if len(m.split()) <= 2 and m in ("supplier", "suppliers", "vendor", "vendors", "alert", "alerts", "risk", "show data"):
        return None, {}

    if ("summarize" in m or "summarise" in m) and ("supplier" in m or "suppliers" in m):
        return None, {}

    _country_q = ("country" in m) or ("countr" in m)

    # Metric definitions / methodology (before rankings so "how is X calculated" doesn't fall through).
    if "how many" not in m and any(
        x in m
        for x in (
            "how is",
            "how are",
            "how do",
            "calculate",
            "calculated",
            "formula",
            "what is",
            "what are",
            "explain",
            "methodology",
            "derived",
        )
    ):
        if "financial" in m and "risk" in m:
            return "metric_explanation", {"metric": "financial"}
        if ("operational" in m or "performance" in m) and "risk" in m:
            return "metric_explanation", {"metric": "operational"}
        if "geopolitical" in m and "risk" in m:
            return "metric_explanation", {"metric": "geopolitical"}
        if "dependency" in m and "risk" in m:
            return "metric_explanation", {"metric": "dependency"}

    sid_trend_m = re.search(r"\b([Vv]\d{3,})\b", message)
    if sid_trend_m and "trend" in m:
        return "supplier_risk_trend", _supplier_risk_trend_route_params(message, m, sid_trend_m.group(1))

    if _country_q and "highest" in m and "lowest" in m and ("risk" in m or "overall" in m):
        return "country_facts", {"fact": "avg_overall_extremes"}
    if (
        _country_q
        and "highest" in m
        and "lowest" not in m
        and ("risk" in m or "overall" in m)
        and "supplier" not in m
        and "suppliers" not in m
    ):
        return "country_facts", {"fact": "avg_overall_max"}
    if (
        _country_q
        and ("lowest" in m or "least" in m)
        and "highest" not in m
        and ("risk" in m or "overall" in m)
        and "supplier" not in m
        and "suppliers" not in m
    ):
        return "country_facts", {"fact": "avg_overall_min"}
    # After _norm, phrases like "worst country" become "high risk country" (not "highest").
    if (
        _country_q
        and "high risk" in m
        and "supplier" not in m
        and "suppliers" not in m
        and "highest" not in m
        and "lowest" not in m
        and "least" not in m
    ):
        return "country_facts", {"fact": "avg_overall_max"}

    # Portfolio-wide improving / worsening (before "how many suppliers" → portfolio_summary).
    # Require plural / count / portfolio scope — avoid stealing single-supplier V### trend questions.
    _mov = "improving" in m or "worsening" in m or "getting better" in m or "getting worse" in m
    if _mov and not re.search(r"\b[Vv]\d{3,}\b", message):
        if (
            "suppliers" in m
            or "how many" in m
            or "portfolio" in m
            or re.search(r"\bwhich suppliers\b", m)
            or ("trend" in m and "supplier" in m)
        ):
            direction = "improving" if ("improving" in m or "getting better" in m) else "worsening"
            mover_params: dict[str, Any] = {"direction": direction, "limit": 15, "mode": "full"}
            if any(
                x in m
                for x in (
                    "last two",
                    "last 2",
                    "latest two",
                    "previous snapshot",
                    "recent snapshot",
                    "recent batch",
                    "last batch",
                    "last snapshot",
                )
            ):
                mover_params["mode"] = "recent"
            return "supplier_trend_movers", mover_params

    # AUTO alert counts + critical alternate pool (before generic alert phrases)
    if "how many" in m and "alert" in m and any(
        x in m for x in ("alternate", "alternatives", "alternative", "substitute", "backup supplier")
    ):
        return "combined_auto_alerts_and_critical_alternates", {}

    # Workflow alerts (SQLite) — keep separate from critical-supplier level/list intents.
    if re.search(r"\balerts?\b", m) and not ("disaster" in m and "alert" in m):
        if "how many" in m or re.search(r"\bnumber of\b", m) or re.search(r"\bcount\b", m):
            return "alert_statistics", {"count_only": True}
        if any(x in m for x in ("which", "who", "list", "names", "show me")):
            return "alert_statistics", {"list_suppliers": True}
        return "alert_statistics", {}

    if any(p in m for p in ("store health", "sqlite", "database path", "rag chunk")):
        return "store_health", {}

    # CSV / report download (before portfolio_summary)
    if any(p in m for p in ("download csv", "export csv", "csv export", "export risk", "download risk")) or (
        "download" in m and any(p in m for p in ("report", "csv", "export", "file", "spreadsheet"))
    ):
        if any(p in m for p in ("risk", "supplier", "portfolio", "score", "srm", "export", "csv", "report", "file")):
            return "risk_scores_export", {}

    # Operational / performance pillar breakdown (before dependency and short "average operational" portfolio_summary)
    if re.search(r"\boperat|opert|performance", m) and re.search(
        r"\bbreakdown\b|\bcomponents?\b|\bdrivers?\b|\bsub[\s-]?kpi|\bsub[\s-]?scores?\b",
        m,
    ):
        return "operational_risk_breakdown", {}

    # Dependency pillar detail (before generic "distribution" / portfolio_summary)
    if re.search(r"\bdependency\b", m) and re.search(
        r"\bbreakdown\b|\bcomponents?\b|\bdrivers?\b|\bsub[\s-]?kpi|\bsub[\s-]?scores?\b|\bexplain\b|\bwhat contributes\b",
        m,
    ):
        return "dependency_risk_breakdown", {}

    if ("financial" in m and ("operational" in m or "performance" in m) and (" vs " in m or "compare" in m or "versus" in m)):
        return "pillar_level_distribution", {"compare_financial_operational": True}

    # Pillar level distribution (must be before portfolio_summary to avoid "how many" collision)
    if ("each pillar" in m or "for each" in m or "per pillar" in m or "all pillar" in m) and any(p in m for p in ("low", "medium", "high", "critical", "how many", "distribution")):
        return "pillar_level_distribution", {}

    # "How many LOW/HIGH/... on [pillar]" (e.g. geopolitical LOW count)
    if "how many" in m and not any(
        x in m
        for x in (
            "alternate",
            "alternates",
            "alternatives",
            "substitute",
            "backup supplier",
            "sourcing option",
        )
    ):
        lv_hit = next((lv for lv in ("critical", "high", "medium", "low") if lv in m), None)
        if lv_hit:
            lv_u = lv_hit.upper()
            has_geo = bool(re.search(r"\bgeo\b|\bgeopolitical\b", m))
            if has_geo:
                return "pillar_level_distribution", {"pillar": "geopolitical", "level": lv_u}
            if "financial" in m:
                return "pillar_level_distribution", {"pillar": "financial", "level": lv_u}
            if "operational" in m or "performance" in m:
                return "pillar_level_distribution", {"pillar": "operational", "level": lv_u}
            if "dependency" in m:
                return "pillar_level_distribution", {"pillar": "dependency", "level": lv_u}
            if "overall" in m:
                return "pillar_level_distribution", {"pillar": "overall", "level": lv_u}
            return "pillar_level_distribution", {"pillar": "overall", "level": lv_u}

    # Short ask for operational / performance pillar snapshot averages (typos like "opertional")
    if (
        len(m) < 60
        and "risk" in m
        and "supplier" not in m
        and "list" not in m
        and "trend" not in m
        and "how" not in m
        and "calculat" not in m
        and "formula" not in m
        and re.search(r"operat|opert|performance", m)
    ):
        return "portfolio_summary", {}

    if any(
        p in m
        for p in (
            "portfolio summary",
            "average risk",
            "supplier count",
            "average operational",
            "average financial",
            "average geopolitical",
            "average dependency",
            "risk score today",
            "today's risk",
            "risk today",
            "current portfolio",
            "current risk",
        )
    ) or (
        bool(re.search(r"\bhow many suppliers\b", m))
        and not any(x in m for x in ("improving", "worsening", "getting better", "getting worse", "mover", "delta"))
    ):
        return "portfolio_summary", {}

    # Geopolitical sub-scores (GDACS / weather / USGS / news)
    if ("disaster alert" in m or ("disaster" in m and "alert" in m)) and any(
        p in m for p in ("geopolitical", "geo", "pillar", "supplier", "which", "elevated")
    ):
        return "supplier_subscore_ranking", {
            "component_group": "geo_components",
            "component_key": "disaster_alert_risk",
            "limit": 15,
        }
    if "earthquake" in m and any(p in m for p in ("supplier", "which", "highest", "high risk", "geo", "geopolitical")):
        return "supplier_subscore_ranking", {
            "component_group": "geo_components",
            "component_key": "earthquake_risk",
            "limit": 15,
        }
    if ("weather" in m or "weather severity" in m) and any(
        p in m for p in ("supplier", "which", "highest", "high risk", "geo", "geopolitical")
    ):
        return "supplier_subscore_ranking", {
            "component_group": "geo_components",
            "component_key": "weather_severity_risk",
            "limit": 15,
        }
    if ("news sentiment" in m or re.search(r"\bwar\b", m)) and any(
        p in m for p in ("supplier", "which", "high risk", "geo", "geopolitical")
    ):
        return "supplier_subscore_ranking", {
            "component_group": "geo_components",
            "component_key": "news_sentiment_risk",
            "limit": 15,
        }

    # Operational sub-scores
    if any(p in m for p in ("delivery delay", "delivery risk")) and "supplier" in m:
        return "supplier_subscore_ranking", {
            "component_group": "perf_components",
            "component_key": "delivery_risk",
            "limit": 15,
        }
    if "rejection" in m and "supplier" in m:
        return "supplier_subscore_ranking", {
            "component_group": "perf_components",
            "component_key": "rejection_risk",
            "limit": 15,
        }
    if "fill rate" in m and "supplier" in m:
        return "supplier_subscore_ranking", {
            "component_group": "perf_components",
            "component_key": "fill_rate_risk",
            "limit": 15,
        }

    # Financial sub-scores
    if "debt" in m and "supplier" in m and "risk" in m:
        return "supplier_subscore_ranking", {
            "component_group": "fin_components",
            "component_key": "debt_risk",
            "limit": 15,
        }
    if "liquidity" in m and "supplier" in m:
        return "supplier_subscore_ranking", {
            "component_group": "fin_components",
            "component_key": "liquidity_risk",
            "limit": 15,
        }

    # Dependency sub-scores
    if "lead time" in m and "supplier" in m:
        return "supplier_subscore_ranking", {
            "component_group": "dep_components",
            "component_key": "lead_time_risk",
            "limit": 15,
        }
    if "spend volatility" in m and "supplier" in m:
        return "supplier_subscore_ranking", {
            "component_group": "dep_components",
            "component_key": "spend_volatility_risk",
            "limit": 15,
        }

    # Top risk suppliers (detect pillar-specific "highest X risk" patterns)
    _WORD_NUMS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                  "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                  "fifteen": 15, "twenty": 20}

    def _detect_pillar(txt: str) -> str:
        if "operational" in txt or "performance" in txt:
            return "operational"
        if "financial" in txt:
            return "financial"
        if "geo" in txt:
            return "geopolitical"
        if "dependency" in txt or "concentration" in txt:
            return "dependency"
        return "overall"

    def _parse_limit(txt: str, default: int = DEFAULT_TOP_SUPPLIER_LIMIT) -> int:
        lm = re.search(r"\b(\d{1,4})\b", txt)
        if lm:
            try:
                return max(1, min(int(lm.group(1)), 50))
            except Exception:
                pass
        for word, val in _WORD_NUMS.items():
            if word in txt:
                return max(1, min(val, 50))
        return max(1, min(default, 50))

    # "Summarize … riskiest …" is narrative (general LLM), not a request for the ranked top-risk table.
    if "summarize" not in m and "summarise" not in m:
        country_only = _country_q and "supplier" not in m and "suppliers" not in m
        _top_supplier_phrase = bool(
            re.search(r"\btop\s+(?:\d+|ten|five|fifteen|twenty)?\s*suppliers?\b", m)
            or re.search(r"\btop\s+suppliers?\b", m)
        )
        _has_supplier_risk_intent = (
            "riskiest" in m
            or "high risk" in m
            or bool(re.search(r"\bhighest\s+risk\b", m))
            or bool(re.search(r"\bhighest\s+overall\b", m))
            or "lowest" in m
            or "best" in m
            or bool(re.search(r"\brisk\s+(suppliers?|vendors?)\b", m))
            or bool(re.search(r"\bsuppliers?\s+with\s+risk\b", m))
            or bool(re.search(r"\bsupplier\s+risk\b", m))
            or bool(re.search(r"\bsuppliers?\s+risk\b", m))
        )
        _mc_multi = _extract_multi_countries(m)
        if (
            len(_mc_multi) >= 2
            and ("supplier" in m or "suppliers" in m)
            and not country_only
            and (
                _top_supplier_phrase
                or "riskiest" in m
                or "high risk" in m
                or bool(re.search(r"\bhighest\s+risk\b", m))
                or bool(re.search(r"\bhighest\s+overall\b", m))
            )
        ):
            return "top_risk_suppliers", {"countries": _mc_multi, "limit": _parse_limit(m), "order": "desc"}
        if _top_supplier_phrase and not _has_supplier_risk_intent:
            return "ambiguous_query", {"topic": "top_suppliers", "message": "top suppliers"}
        if not country_only and any(
            p in m for p in ("top risk", "highest risk", "riskiest", "highest overall", "high risk overall", "top ten")
        ):
            params = {"pillar": _detect_pillar(m), "limit": _parse_limit(m), "order": "desc"}
            c = _extract_country_filter(m)
            if c:
                params["country"] = c
            return "top_risk_suppliers", params

        if not country_only and any(
            p in m
            for p in (
                "highest financial",
                "high risk financial",
                "highest dependency",
                "high risk dependency",
                "highest operational",
                "high risk operational",
                "highest geopolitical",
                "high risk geopolitical",
            )
        ):
            return "top_risk_suppliers", {"pillar": _detect_pillar(m), "limit": _parse_limit(m), "order": "desc"}

    ids_cmp = [mo.group(1).upper() for mo in re.finditer(r"\b([Vv]\d{3,})\b", message)]
    if len(ids_cmp) >= 2 and ("compare" in m or " vs " in m or "versus" in m):
        return "supplier_comparison", {"supplier_ids": ids_cmp[:20]}

    if (" vs " in m or "compare" in m or "versus" in m):
        multi = _extract_multi_countries(m)
        if len(multi) >= 2:
            return "country_risk_summary", {"focus_countries": multi, "comparison": True}
        if _country_q:
            return "country_risk_summary", {"comparison": True}

    # Lowest / least / best risk suppliers — MUST run before the generic `risk suppliers` high-rank pattern.
    _wants_low_risk_supplier_ranking = bool(
        re.search(r"\bsuppliers?\b", m)
        and (
            "lowest risk" in m
            or "low risk" in m
            or (any(x in m for x in ("lowest", "least")) and "risk" in m)
            or ("best" in m and "risk" in m)
        )
    )
    if _wants_low_risk_supplier_ranking:
        params_lr: dict[str, Any] = {"pillar": _detect_pillar(m), "limit": _parse_limit(m), "order": "asc"}
        c_lr = _extract_country_filter(m)
        if c_lr:
            params_lr["country"] = c_lr
        return "top_risk_suppliers", params_lr

    # Risk tied to suppliers — avoid "risk management", "risk department", etc. (\brisk\b alone is too broad).
    _supplier_risk_list_intent = (
        "riskiest" in m
        or "high risk" in m
        or bool(re.search(r"\brisk\s+(suppliers?|vendors?)\b", m))
        or bool(re.search(r"\bsuppliers?\s+with\s+risk\b", m))
        or bool(re.search(r"\bsupplier\s+risk\b", m))
        or bool(re.search(r"\bsuppliers?\s+risk\b", m))
    )
    if (
        "supplier" in m
        and _supplier_risk_list_intent
        and "summarize" not in m
        and "summarise" not in m
        and not re.search(r"\b[Vv]\d{3,}\b", message)
        and "trend" not in m
        and "snapshot" not in m
        and "history" not in m
        and "by country" not in m
        and "per country" not in m
        and "average" not in m
        and "avg" not in m
        and "calculate" not in m
    ):
        return "top_risk_suppliers", {"pillar": _detect_pillar(m), "limit": _parse_limit(m), "order": "desc"}

    if "supplier" in m and any(x in m for x in ("no risk", "no issues")):
        return "top_risk_suppliers", {"pillar": _detect_pillar(m), "limit": _parse_limit(m), "order": "asc"}

    if "supplier" in m and any(x in m for x in ("lowest risk", "least", "best")):
        params = {"pillar": _detect_pillar(m), "limit": _parse_limit(m), "order": "asc"}
        c = _extract_country_filter(m)
        if c:
            params["country"] = c
        return "top_risk_suppliers", params

    if "dependency" in m and ("lowest" in m or "least" in m) and "supplier" in m:
        params = {"pillar": "dependency", "order": "asc", "limit": _parse_limit(m)}
        c = _extract_country_filter(m)
        if c:
            params["country"] = c
        return "top_risk_suppliers", params

    if "supplier" in m and (
        "high risk" in m
        or bool(re.search(r"\bhighest\s+risk\b", m))
        or bool(re.search(r"\bhighest\s+overall\b", m))
    ):
        params = {"pillar": _detect_pillar(m), "limit": _parse_limit(m), "order": "desc"}
        c = _extract_country_filter(m)
        if c:
            params["country"] = c
        return "top_risk_suppliers", params

    if _country_q and any(
        x in m
        for x in (
            "most supplier",
            "most suppliers",
            "highest number",
            "largest number",
            "how many supplier",
            "supplier count",
        )
    ):
        return "country_facts", {"fact": "most_suppliers"}

    # Country risk (full table)
    if _country_q and any(
        p in m
        for p in (
            "risk",
            "high",
            "critical",
            "which",
            "summary",
            "list",
            "average",
            "avg",
            "per country",
            "by country",
            "calculate",
        )
    ) and not (_country_q and "highest" in m and "lowest" in m and ("risk" in m or "overall" in m)):
        return "country_risk_summary", {}

    # Spend at risk (before critical_supplier_list to avoid "critical" collision)
    if "spend" in m and any(p in m for p in ("risk", "high", "critical", "share", "at risk")):
        return "spend_at_risk", {}

    # Alternate count (before critical_supplier_list); skip when user also asks alert counts in same message
    if "alternate" in m and any(p in m for p in ("how many", "count", "number", "critical", "surface", "model")):
        if not ("alert" in m and "how many" in m):
            return "alternate_count_for_critical", {}

    # Country + alternates without focal V### — explain model and list suppliers in that country
    if any(
        p in m
        for p in (
            "alternate",
            "alternates",
            "alternative",
            "substitute",
            "ranking",
            "ranked",
            "backup supplier",
        )
    ) and not re.search(r"\bV\d{3,}\b", m, re.I):
        cparam = None
        if "usa" in m or "united states" in m or "u.s." in m:
            cparam = "USA"
        elif "china" in m:
            cparam = "CHINA"
        elif "vietnam" in m:
            cparam = "VIETNAM"
        elif "india" in m:
            cparam = "INDIA"
        elif "japan" in m:
            cparam = "JAPAN"
        elif "korea" in m:
            cparam = "KOREA"
        elif "thailand" in m:
            cparam = "THAILAND"
        elif "taiwan" in m:
            cparam = "TAIWAN"
        elif "indonesia" in m:
            cparam = "INDONESIA"
        elif "brazil" in m:
            cparam = "BRAZIL"
        elif "uk" in m or "britain" in m or "united kingdom" in m:
            cparam = "UK"
        elif "sweden" in m:
            cparam = "SWEDEN"
        if cparam:
            return "alternate_ranking_help", {"country": cparam}

    # Ranked alternates for focal supplier V### (same engine as Alternates UI full_pipeline)
    sid_alt = re.search(r"\b(V\d{3,})\b", m, re.I)
    if sid_alt and any(
        p in m
        for p in (
            "alternate",
            "alternates",
            "backup supplier",
            "substitute",
            "replacement supplier",
            "who else supplies",
            "sourcing option",
        )
    ):
        lim = 20
        n_m = re.search(r"(?:top|first)\s*(\d{1,2})\b", m)
        if n_m:
            lim = min(int(n_m.group(1)), 40)
        return "ranked_alternates_for_supplier", {
            "supplier_id": sid_alt.group(1).upper(),
            "limit": lim,
            "full_pipeline": True,
        }

    # Multi-pillar critical (before single-pillar critical)
    if ("more than one" in m or "multi" in m or "multiple pillar" in m) and "critical" in m:
        return "multi_pillar_critical", {}

    # Portfolio pillar averages over time (snapshots) — geo / financial / etc. without a supplier id
    if ("trend" in m or "changing" in m or "trajectory" in m) and "supplier" not in m and not re.search(
        r"\bV\d{3,}\b", m, re.I
    ):
        if any(
            p in m
            for p in (
                "geopolitical",
                "geo political",
                "geo risk",
                "geopolitical risk",
                "financial risk",
                "dependency risk",
                "operational risk",
                "performance risk",
            )
        ):
            lim = 90
            mo = re.search(r"\b(\d{1,3})\s*(day|point|snapshot)", m)
            if mo:
                lim = min(int(mo.group(1)), 500)
            return "snapshot_portfolio_trend", {"limit_points": lim}

    # List suppliers at LOW/MEDIUM/HIGH/CRITICAL on a pillar (typo-tolerant "financ" for financial)
    if (
        any(
            p in m
            for p in (
                "list of supplier",
                "list supplier",
                "list suppliers",
                "suppliers under",
                "suppliers in",
                "which supplier",
                "which suppliers",
            )
        )
        or ("list" in m and "supplier" in m)
    ):
        lv_s = next((lv for lv in ("low", "medium", "high", "critical") if lv in m), None)
        if lv_s and (
            "financial" in m
            or "financ" in m
            or "operational" in m
            or "performance" in m
            or "geopolitical" in m
            or "geo political" in m
            or "dependency" in m
            or "overall" in m
        ):
            pillar = "overall"
            if "operational" in m or "performance" in m:
                pillar = "operational"
            elif "financial" in m or "financ" in m:
                pillar = "financial"
            elif "geopolitical" in m or "geo political" in m or ("geo" in m and "trend" not in m):
                pillar = "geopolitical"
            elif "dependency" in m:
                pillar = "dependency"
            return "critical_supplier_list", {"pillar": pillar, "level": lv_s.upper()}

    # Critical supplier list
    if any(p in m for p in ("critical supplier", "list critical")) or (re.search(r"how many.*critical", m)) or (re.search(r"which.*critical", m) and "countr" not in m):
        pillar = "overall"
        if "operational" in m or "performance" in m:
            pillar = "operational"
        elif "financial" in m:
            pillar = "financial"
        elif "geo" in m:
            pillar = "geopolitical"
        elif "dependency" in m:
            pillar = "dependency"
        return "critical_supplier_list", {"pillar": pillar}

    # Quality risk
    if ("quality" in m or "quality deviation" in m) and "supplier" in m:
        return "supplier_subscore_ranking", {
            "component_group": "perf_components",
            "component_key": "quality_risk",
            "limit": 15,
        }

    # Financial volatility
    if "volatil" in m and ("financial" in m or "supplier" in m):
        return "supplier_subscore_ranking", {
            "component_group": "fin_components",
            "component_key": "volatility_risk",
            "limit": 15,
        }

    # Profitability risk
    if "profitab" in m and "supplier" in m:
        return "supplier_subscore_ranking", {
            "component_group": "fin_components",
            "component_key": "profitability_risk",
            "limit": 15,
        }

    # Market trend risk
    if "market" in m and ("trend" in m or "risk" in m) and "supplier" in m:
        return "supplier_subscore_ranking", {
            "component_group": "fin_components",
            "component_key": "market_trend_risk",
            "limit": 15,
        }

    # Spend concentration
    if "spend concentration" in m and "supplier" in m:
        return "supplier_subscore_ranking", {
            "component_group": "dep_components",
            "component_key": "spend_concentration_risk",
            "limit": 15,
        }

    # Geographic concentration
    if ("geographic conc" in m or "geo conc" in m) and "supplier" in m:
        return "supplier_subscore_ranking", {
            "component_group": "dep_components",
            "component_key": "geographic_concentration_risk",
            "limit": 15,
        }

    # Single-source / material single source
    if ("single source" in m or "single sourced" in m) and any(p in m for p in ("material", "supplier", "which", "risk")):
        return "supplier_subscore_ranking", {
            "component_group": "dep_components",
            "component_key": "material_single_source_risk",
            "limit": 15,
        }

    # Operational highest-risk suppliers (post-_norm: "worst operational" → "high risk operational")
    if any(p in m for p in ("high risk operational", "high risk performance", "operational performance")) and "supplier" in m:
        return "top_risk_suppliers", {"pillar": "operational", "limit": 5}

    # Per-supplier snapshot / risk trend (must run BEFORE global improving/worsening list, or "V001 … worsening or improving?"
    # matches supplier_trend_movers by mistake).
    sid_m = re.search(r"\bsupplier[_\s-]?id\s*[:=]?\s*([A-Za-z0-9_-]+)", message, re.I)
    if not sid_m:
        sid_m = re.search(r"\b([Vv]\d{3,})\b", message)
    if sid_m and any(k in m for k in ("snapshot", "history", "trend", "series", "over time")):
        if any(
            p in m
            for p in (
                "risk change",
                "trend direction",
                "worsening",
                "improving",
                "delta",
                "risk trend",
            )
        ):
            return "supplier_risk_trend", _supplier_risk_trend_route_params(message, m, sid_m.group(1))
        return "supplier_snapshot_series", {"supplier_id": sid_m.group(1).upper(), "limit": 200}

    if "daily rollup" in m or "daily trend" in m or "snapshot daily" in m:
        lim = 365
        mo = re.search(r"\b(\d{1,4})\s*day", m)
        if mo:
            lim = min(int(mo.group(1)), 2000)
        return "snapshot_daily_trend", {"limit_days": lim}

    _v_in_msg = bool(re.search(r"\b[Vv]\d{3,}\b", message))
    if (
        ("portfolio" in m and ("trend" in m or "snapshot" in m))
        or (("risk trend" in m or "trend over" in m) and not _v_in_msg)
        or (re.search(r"\btrend\b", m) and "snapshot" in m and not _v_in_msg)
    ):
        lim = 90
        mo = re.search(r"\b(\d{1,3})\s*(day|point|snapshot)", m)
        if mo:
            lim = min(int(mo.group(1)), 500)
        return "snapshot_portfolio_trend", {"limit_points": lim}

    return None, {}


def route_llm(message: str) -> tuple[str | None, dict[str, Any]]:
    if not azure_llm.llm_configured():
        return None, {}
    allowed = ", ".join(sorted(metrics_api.ALLOWED_QUERIES))
    sk = metrics_api.SUBSCORE_KEYS
    sk_catalog = (
        "supplier_subscore_ranking component_key MUST be one of: "
        f"fin_components: {sorted(sk['fin_components'])}; "
        f"geo_components: {sorted(sk['geo_components'])}; "
        f"perf_components: {sorted(sk['perf_components'])}; "
        f"dep_components: {sorted(sk['dep_components'])}. "
        "Invalid examples to NEVER emit: financial_risk, finance_risk, geopolitical_risk, geo_political_risk, operational_risk. "
    )
    system = (
        "Map the user message to one analytics query. "
        "CRITICAL: `query` MUST be exactly one name from the allow-list below, or null. "
        "Do not invent query names. If unsure or the user wants a story/summary with no clear metric, return null.\n"
        f"Allowed query names exactly: {allowed}.\n"
        "Respond with JSON only: {\"query\": <name or null>, \"params\": { ... }}. "
        "params for snapshot_portfolio_trend may include limit_points (int) and optional on_date (YYYY-MM-DD) "
        "when the user names a calendar day. "
        "params for supplier_snapshot_series must include supplier_id when relevant. "
        "params for supplier_risk_trend must include supplier_id; optional mode (full|day|range), "
        "on_date (YYYY-MM-DD for day), on_date_start/on_date_end for range, limit_points (int). "
        "combined_auto_alerts_and_critical_alternates takes no params (open AUTO alert counts + critical alternate pool). "
        "alternate_ranking_help: params country (e.g. USA, CHINA) when user asks about alternates by region without a focal V###. "
        "params for supplier_subscore_ranking: component_group (geo_components|perf_components|fin_components|dep_components), "
        "component_key (exact key from catalog below), optional limit (int, default 15, max 100). "
        f"{sk_catalog}"
        "critical_supplier_list may include pillar (overall|operational|financial|geopolitical|dependency) and optional "
        "level (LOW|MEDIUM|HIGH|CRITICAL), default CRITICAL. "
        "Never map summarize/summary/themes/narrative/executive overview/portfolio story questions to top_risk_suppliers "
        "or other ranked lists — those need open-ended chat, not a metrics query. "
        "top_risk_suppliers: optional params pillar, limit (1–50), and **country** (e.g. USA, CHINA, VIETNAM) when the user restricts by geography. "
        "If the message is not answerable with these queries, use {\"query\": null, \"params\": {}}."
    )
    out: dict[str, Any] | None = None
    for attempt in range(2):
        try:
            out = azure_llm.classify_intent_json(system, message.strip()[:2000])
            break
        except Exception:
            logger.exception("nl_analytics route_llm failed (attempt %s)", attempt + 1)
            if attempt == 1:
                return None, {}
    if not isinstance(out, dict):
        return None, {}
    q = out.get("query")
    if q is None or (isinstance(q, str) and not q.strip()):
        return None, {}
    q = str(q).strip()
    q = _LLM_QUERY_ALIASES.get(q, q)
    if q not in metrics_api.ALLOWED_QUERIES:
        logger.warning("route_llm produced non-allow-listed query %r — ignoring", out.get("query"))
        return None, {}
    params = out.get("params")
    if not isinstance(params, dict):
        params = {}
    params = merge_context_params(q, params, message)
    return q, params


def run_nl_analytics(
    message: str,
    *,
    srm_root: Path,
    get_overview: Callable[[], dict[str, Any]],
    use_llm_fallback: bool = True,
) -> dict[str, Any]:
    text = message.strip()
    if not text:
        return {"error": "message is required"}

    # Rules first for deterministic intents; LLM acts as fallback.
    q: str | None = None
    params: dict[str, Any] = {}
    source = "none"
    q, params = route_rules(text)
    if q == "ambiguous_query":
        return {
            "query": q,
            "params": params,
            "summary_text": _ambiguous_query_summary(params),
            "source": "rules",
        }
    if q:
        source = "rules"
    if q is None and use_llm_fallback and azure_llm.llm_configured():
        q, params = route_llm(text)
        if q:
            source = "llm"

    if q is None:
        return _answer_with_llm_general(text, get_overview)

    params = merge_context_params(q, params, text)

    try:
        if q == "supplier_risk_trend":
            params = apply_supplier_trend_date_params(q, params, text)
        elif q in ("snapshot_portfolio_trend", "supplier_snapshot_series", "supplier_trend_movers"):
            d = extract_trend_anchor_date(text)
            if d:
                params = dict(params)
                params["on_date"] = d
        result = metrics_api.run_query(q, params, srm_root=srm_root, get_overview=get_overview)
        if isinstance(result, dict) and result.get("note") == "no data" and not result.get("error"):
            return {
                "query": q,
                "params": params,
                "result": result,
                "summary_text": "No data available for this query.",
                "source": source,
            }
        if isinstance(result, dict) and result.get("error"):
            logger.info(
                "nl_analytics: metrics returned soft error %s for query=%s — general LLM fallback",
                result.get("error"),
                q,
            )
            if use_llm_fallback and azure_llm.llm_configured():
                gen = _answer_with_llm_general(text, get_overview)
                gen["routed_query"] = q
                gen["metrics_fallback_reason"] = result.get("error")
                return gen
            return {
                "error": result.get("message") or str(result.get("error")),
                "query": q,
                "params": params,
                "source": source,
                "result": result,
            }
    except ValueError as e:
        return {"error": str(e), "query": q, "params": params, "source": source}
    except Exception as e:
        logger.exception("nl analytics run_query failed")
        return {"error": str(e), "query": q, "params": params, "source": source}

    summary = _format_summary(q, result, text)
    return {
        "query": q,
        "params": params,
        "result": result,
        "summary_text": summary,
        "source": source,
    }


def _format_summary(query: str, result: dict[str, Any], user_message: str | None = None) -> str:
    try:
        if query == "alert_statistics":
            n = int(result.get("overall_critical_supplier_count") or 0)
            um = (user_message or "").lower()
            if result.get("count_only") and not result.get("list_suppliers"):
                return (
                    f"**Critical supplier count:** **{n}** (overall CRITICAL in the latest overview — same basis as the dashboard critical-alerts rail)."
                )
            want_names = bool(result.get("list_suppliers")) or any(
                w in um for w in ("which", "who", "name", "list", "show me")
            )
            lines = [
                f"**Critical suppliers:** {n} (overall CRITICAL band — same basis as the dashboard critical-alerts rail).",
            ]
            if want_names or n <= 40:
                sups = result.get("critical_suppliers") or []
                if sups:
                    lines.append("")
                    lines.append("**Suppliers (name · id · country):**")
                    for s in sups[:40]:
                        sid = s.get("supplier_id", "")
                        sn = (s.get("supplier_name") or "").strip()
                        co = (s.get("country") or "").strip()
                        sc = s.get("overall_risk_score")
                        try:
                            sc_s = f" — overall {float(sc):.1f}" if sc is not None else ""
                        except (TypeError, ValueError):
                            sc_s = ""
                        lines.append(f"  • **{sn or sid}** (`{sid}`){(' · ' + co) if co else ''}{sc_s}")
                    if len(sups) > 40:
                        lines.append(f"  … and {len(sups) - 40} more")
                else:
                    lines.append("No supplier rows in the latest overview match overall CRITICAL.")
            else:
                lines.append("Ask **which suppliers have critical alerts** to list names.")
            return "\n".join(lines)

        if query == "combined_auto_alerts_and_critical_alternates":
            pool = result.get("critical_alternate_pool") or {}
            cnt = int(pool.get("critical_supplier_count") or 0)
            ids = ", ".join(str(x) for x in (pool.get("supplier_ids") or [])[:20])
            return f"**Critical suppliers:** {cnt}. IDs: {ids or '—'}"

        if query == "alternate_ranking_help":
            cc = result.get("country_filter") or "—"
            n = int(result.get("supplier_count") or 0)
            note = result.get("note") or ""
            sups = result.get("suppliers") or []
            lines = [
                f"**Alternate ranking** is **per focal supplier** (e.g. V001), not for a country alone. "
                f"Portfolio suppliers in **{cc}** right now: **{n}**.",
                "",
                note,
                "",
                "**Examples in this country (pick one as focal):**",
            ]
            for s in sups[:15]:
                sid = s.get("supplier_id", "")
                sn = (s.get("supplier_name") or "")[:44]
                co = s.get("country") or ""
                lines.append(f"  • {sid} — {sn} ({co})")
            if n > 15:
                lines.append(f"  … and {n - 15} more")
            return "\n".join(lines)[:4500]

        if query == "portfolio_summary":
            n = result.get("supplier_count", 0)
            avgs = result.get("averages") or {}
            levels = result.get("level_counts_overall") or {}
            meta = result.get("meta") or {}
            gen = meta.get("overview_generated_at")
            lines = [f"**Portfolio Summary** — {n} suppliers monitored"]
            if gen:
                lines.append(f"Snapshot time (latest overview): {gen}")
            sm0 = result.get("summary") or {}
            lf = sm0.get("suppliers_loaded_from_master_file")
            rm = sm0.get("suppliers_removed_for_data_quality")
            if lf is not None and rm is not None:
                lines.append(
                    f"Master file → monitored: **{int(lf)}** loaded → **{n}** in overview; **{int(rm)}** removed for data quality "
                    f"(UNKNOWN country / bad vendor_mco)."
                )
            lines.append(f"Average overall risk: {avgs.get('overall_risk_score', '—')} (simple mean across suppliers, not spend-weighted)")
            lines.append(f"Operational avg: {avgs.get('performance_risk_score', '—')}, Financial avg: {avgs.get('financial_risk_score', '—')}")
            lines.append(f"Geopolitical avg: {avgs.get('geopolitical_risk_score', '—')}, Dependency avg: {avgs.get('dependency_risk_score', '—')}")
            if levels:
                lines.append(f"Risk distribution: {levels.get('CRITICAL', 0)} CRITICAL, {levels.get('HIGH', 0)} HIGH, {levels.get('MEDIUM', 0)} MEDIUM, {levels.get('LOW', 0)} LOW")
            lines.append("Export all scores: ask for **download CSV** or use Assistant → CSV button.")
            return "\n".join(lines)

        if query == "store_health":
            return f"SQLite: {result.get('sqlite_path')}. RAG chunks: {result.get('rag_chunks')}."

        if query == "metric_explanation":
            if result.get("error"):
                allowed = result.get("allowed") or []
                return f"Unknown metric. Supported: **{', '.join(str(x) for x in allowed)}**."
            return str(result.get("explanation") or "")

        if query == "snapshot_portfolio_trend":
            pts = result.get("points") or []
            note = result.get("note")
            on_d = result.get("on_date")
            if not pts:
                return note or "No snapshot data available for that filter."
            if on_d and len(pts) == 1:
                p0 = pts[0]
                def _r4(x: Any) -> str:
                    if x is None:
                        return "—"
                    try:
                        return f"{float(x):.4f}"
                    except (TypeError, ValueError):
                        return str(x)
                n = p0.get("supplier_count")
                lines = [
                    f"**Portfolio trend for {on_d}** (aligned with Analysis tab daily-average logic).",
                    str(note) if note else "",
                    "",
                    "**Day-level averages** (mean of all snapshot batches that ran this UTC calendar day):",
                    f"- **Overall:** {_r4(p0.get('avg_overall'))}/100",
                    f"- **Operational:** {_r4(p0.get('avg_performance'))}/100",
                    f"- **Financial:** {_r4(p0.get('avg_financial'))}/100",
                    f"- **Geopolitical:** {_r4(p0.get('avg_geo'))}/100",
                    f"- **Dependency:** {_r4(p0.get('avg_dependency'))}/100",
                    f"- **Suppliers in each batch:** {n if n is not None else '—'}",
                    "",
                    "Ask for the full time series without a date to see every batch timestamp.",
                ]
                return "\n".join(x for x in lines if x != "")

            # Full series: points are newest-first (see snapshot_portfolio_trend SQL). Compact chat output only.
            latest = pts[0]
            prev = pts[1] if len(pts) > 1 else None

            def _fov(p: dict[str, Any]) -> float | None:
                v = p.get("avg_overall")
                if v is None:
                    return None
                try:
                    return float(v)
                except (TypeError, ValueError):
                    return None

            latest_val = _fov(latest)
            prev_val = _fov(prev) if prev else None
            delta = (latest_val - prev_val) if latest_val is not None and prev_val is not None else None
            if delta is None:
                direction = "→ stable"
            elif delta > 0:
                direction = "↑ worsening"
            elif delta < 0:
                direction = "↓ improving"
            else:
                direction = "→ stable"

            ts_latest = latest.get("batch_ts") or latest.get("captured_at") or "—"
            ts_prev = (prev.get("batch_ts") or prev.get("captured_at") or "—") if prev else "—"

            lines2 = ["**Portfolio trend** (portfolio mean overall risk per snapshot batch)"]
            if note:
                lines2.append(str(note))
            if latest_val is not None:
                lines2.append(f"**Latest overall:** **{round(latest_val, 2)}**/100 (`{ts_latest}`)")
            else:
                lines2.append(f"**Latest batch:** `{ts_latest}` (overall average not available)")
            if prev is not None and delta is not None:
                lines2.append(f"**Change vs previous batch** (`{ts_prev}`): **{round(delta, 2):+.2f}** {direction}")
            elif len(pts) == 1:
                lines2.append("_Only one batch in scope — no prior batch to compare._")
            lines2.append(f"_({len(pts)} batch row(s) on file; full series omitted for readability.)_")
            return "\n".join(lines2)

        if query == "snapshot_daily_trend":
            pts = result.get("points") or []
            if not pts:
                return "No daily rollup data yet. Daily rollups are written when snapshots are stored; run a refresh or wait for the scheduler."
            lines = [f"**Daily Risk Trend** — {len(pts)} day(s) on record"]
            for p in pts[:15]:
                day = p.get("rollup_date") or p.get("day") or "—"
                src = p.get("source") or ""
                avg_ov = p.get("avg_overall")
                n = p.get("supplier_count")
                extra = f", suppliers={n}" if n is not None else ""
                src_s = f" [{src}]" if src else ""
                lines.append(f"  {day}{src_s}: avg overall={avg_ov}{extra}")
            return "\n".join(lines)

        if query == "risk_scores_export":
            path = result.get("export_path") or "/api/export/risk-scores.csv"
            return (
                "**Supplier risk scores (CSV)**\n\n"
                f"Download all current supplier risk scores from: `{path}`\n"
                "(Use the Assistant toolbar **CSV** button while the app is open, or paste the path after your site URL. "
                "Vite dev server proxies `/api` to the backend.)\n\n"
                "The file is generated from the latest merged overview (same scores as the dashboard)."
            )

        if query == "supplier_snapshot_series":
            pts = result.get("points") or []
            sid = result.get("supplier_id")
            if not pts:
                return f"No snapshot history for {sid}."
            lines = [f"**Snapshot History for {sid}** — {len(pts)} points"]
            for p in pts[:8]:
                ts = p.get("captured_at") or "—"
                ov = p.get("overall_score")
                lines.append(f"  {ts}: overall={ov}, perf={p.get('performance_score')}, fin={p.get('financial_score')}, geo={p.get('geo_score')}, dep={p.get('dependency_score')}")
            return "\n".join(lines)

        if query == "supplier_risk_trend":
            if result.get("error"):
                return str(result.get("message") or result.get("error"))

            def _r1(x: Any) -> str:
                if x is None:
                    return "—"
                try:
                    return f"{round(float(x), 1)}"
                except (TypeError, ValueError):
                    return str(x)

            sid = result.get("supplier_id") or "—"
            mode = str(result.get("mode") or "full").strip().lower()
            direction = str(result.get("trend") or result.get("trend_direction") or "stable")
            direction_l = direction.lower()
            change = result.get("change")
            if change is None:
                change = result.get("risk_change")
            newest_ts = result.get("last_captured_at") or result.get("newest_captured_at") or ""
            prev_ts = result.get("first_captured_at") or result.get("previous_captured_at") or ""
            on_new = result.get("overall_last")
            if on_new is None:
                on_new = result.get("overall_newest")
            on_prev = result.get("overall_first")
            if on_prev is None:
                on_prev = result.get("overall_previous")
            pd = result.get("pillar_delta") or {}
            avg = result.get("avg_overall")
            npt = int(result.get("points_available") or 0)

            scope_lbl = {
                "full": "all saved portfolio refreshes we have for this supplier (oldest to newest)",
                "day": "the calendar day you asked about",
                "range": "the date range you asked about",
            }.get(mode, "the selected window")

            if direction_l in ("insufficient_data",):
                note = result.get("note") or "Not enough history to describe a trend yet."
                return f"**{sid} — risk over time**\n\n{note}"

            trend_sentence = {
                "worsening": "Overall risk **increased** from the first to the latest snapshot in this view.",
                "improving": "Overall risk **decreased** from the first to the latest snapshot in this view.",
                "stable": "Overall risk stayed **roughly flat** between the first and latest snapshot in this view.",
                "flat": "Overall risk stayed **roughly flat** between the first and latest snapshot in this view.",
            }.get(direction_l, f"Overall risk trend: **{direction}**.")

            lines = [
                f"**{sid} — how risk changed**",
                "",
                f"We used **{npt}** stored refresh(es) for this supplier ({scope_lbl}).",
                trend_sentence,
            ]

            if change is not None and direction_l not in ("insufficient_data",):
                try:
                    ch = round(float(change), 1)
                    lines.append(
                        f"That is a change of **{ch:+.1f}** points on the overall score (0–100 scale) from earliest to latest in this window."
                    )
                except (TypeError, ValueError):
                    pass

            if on_prev is not None and on_new is not None:
                lines.append(
                    f"Overall score: **{_r1(on_prev)}**/100 earlier → **{_r1(on_new)}**/100 now "
                    f"(first timestamp: {prev_ts[:19] if len(prev_ts) > 19 else prev_ts or '—'}; "
                    f"latest: {newest_ts[:19] if len(newest_ts) > 19 else newest_ts or '—'})."
                )

            if avg is not None:
                lines.append(
                    f"Average overall score across those refreshes: **{_r1(avg)}**/100."
                )

            if isinstance(pd, dict):
                _plab = {
                    "performance_score": "Operational",
                    "financial_score": "Financial",
                    "geo_score": "Geopolitical",
                    "dependency_score": "Dependency",
                }
                signed = {k: v for k, v in pd.items() if v is not None and k in _plab}
                if signed:
                    try:
                        max_k = max(signed, key=lambda kk: abs(float(signed[kk])))
                        mv = round(float(signed[max_k]), 1)
                        pillar_name = _plab.get(max_k, max_k)
                        lines.append(
                            f"The **largest pillar move** in the same window was **{pillar_name}** "
                            f"({mv:+.1f} points from first to last snapshot)."
                        )
                    except (TypeError, ValueError):
                        pass
                    bits = []
                    for k, lab in _plab.items():
                        v = pd.get(k)
                        if v is None:
                            continue
                        try:
                            bits.append(f"{lab.lower()} {round(float(v), 1):+.1f}")
                        except (TypeError, ValueError):
                            bits.append(f"{lab.lower()} {v}")
                    if bits:
                        lines.append("Pillar changes (latest minus earliest): " + ", ".join(bits) + ".")

            snaps = list(result.get("day_snapshots") or result.get("snapshots") or [])
            if mode == "day" and snaps:
                lines.append("")
                lines.append("**That day** (sample of refreshes):")
                for p in snaps[:3]:
                    ts = str(p.get("captured_at") or p.get("timestamp") or "—")
                    ov = p.get("overall_score")
                    if ov is None:
                        ov = p.get("overall")
                    lines.append(f"  • {ts[:19] if len(ts) > 19 else ts} — overall {_r1(ov)}/100")
                if len(snaps) > 3:
                    lines.append(f"  … and {len(snaps) - 3} more")

            if result.get("note"):
                lines.append("")
                lines.append(str(result.get("note")))

            lines.append("")
            lines.append("_Tip: use the dashboard trend chart for this supplier for a visual._")
            return "\n".join(lines)

        if query == "supplier_comparison":
            sups = result.get("suppliers") or []
            missing = result.get("missing_supplier_ids") or []
            if not sups:
                miss = (", ".join(str(x) for x in missing)) if missing else "requested IDs"
                return f"No matching suppliers in the current overview for that comparison. Not found: **{miss}**."
            lines = ["**Supplier comparison** (current overview scores)"]
            for s in sups:
                sid = s.get("supplier_id")
                sn = (s.get("supplier_name") or "").strip()
                co = s.get("country") or ""
                ov = s.get("overall_risk_score")
                pl = str(s.get("overall_risk_level") or "").upper()
                name = f" ({sn})" if sn else ""
                lines.append(
                    f"  • **{sid}**{name} — {co} — overall **{ov}** [{pl}]"
                )
            if missing:
                lines.append(f"_Not found in overview:_ {', '.join(str(x) for x in missing)}")
            return "\n".join(lines)

        if query == "supplier_subscore_ranking":
            sups = result.get("suppliers") or []
            k = result.get("component_key", "")
            label = k.replace("_", " ").title()
            lines = [f"**{label} Ranking** — Top {len(sups)} suppliers (highest risk first)"]
            for i, s in enumerate(sups[:20], 1):
                sid = s.get("supplier_id")
                sn = (s.get("supplier_name") or "").strip()
                sub = s.get("subscore")
                pv = s.get("pillar_score")
                name_part = f" ({sn})" if sn else ""
                lines.append(f"  {i}. {sid}{name_part} — {label}: {sub}, Pillar score: {pv}")
            return "\n".join(lines)

        if query == "top_risk_suppliers":
            sups = result.get("suppliers") or []
            pillar = result.get("pillar", "overall")
            ord_s = str(result.get("order") or "desc").strip().lower()
            asc = ord_s == "asc"
            um = (user_message or "").lower()
            ask_one = bool(
                re.search(r"\bwhich supplier\b", um)
                or re.search(r"\bwhat supplier\b", um)
                or (
                    "which " in um
                    and "supplier" in um
                    and ("highest" in um or "lowest" in um or "best" in um or "least" in um)
                    and not any(x in um for x in ("top 10", "top ten", "list all", "show all", "all supplier"))
                )
            )
            if ask_one and sups:
                s = sups[0]
                sid = s.get("supplier_id")
                sn = (s.get("supplier_name") or "").strip()
                country = s.get("country") or ""
                score = s.get("score")
                level = s.get("level") or ""
                name_part = f" ({sn})" if sn else ""
                if asc:
                    return (
                        f"**Lowest-risk supplier** ({pillar.title()}): **{sid}**{name_part} — **{country}** — "
                        f"score **{score}** [{level}]."
                    )
                return (
                    f"**Highest-risk supplier** ({pillar.title()}): **{sid}**{name_part} — **{country}** — "
                    f"score **{score}** [{level}]."
                )
            cf = result.get("country_filter")
            cfs = result.get("countries_filter")
            lim_show = len(sups)
            if asc:
                head = (
                    f"**Top {lim_show} lowest-risk suppliers** ({pillar.title()} risk — **lowest scores first**; "
                    f"not the riskiest list)"
                )
            else:
                head = (
                    f"**Top {lim_show} highest-risk suppliers** ({pillar.title()} risk — **highest scores first**)"
                )
            if cf:
                head += f" — **{cf}** only"
            elif cfs:
                head += f" — **{' & '.join(cfs)}** only"
            lines = [head]
            for i, s in enumerate(sups, 1):
                sid = s.get("supplier_id")
                sn = s.get("supplier_name") or ""
                country = s.get("country") or ""
                score = s.get("score")
                level = s.get("level") or ""
                lines.append(f"  {i}. {sid} ({sn}) — {country} — Score: {score} [{level}]")
            return "\n".join(lines)

        if query == "country_facts":
            fact = result.get("fact")
            meta = result.get("meta") or {}
            gen = meta.get("overview_generated_at")
            head = "**Country facts** (from current overview rows)"
            if gen:
                head += f" — data as of `{gen}`."
            lines = [head, ""]
            if fact == "most_suppliers":
                L = result.get("leader")
                if not L:
                    return lines[0] + "\n\nNo country data."
                lines.append(
                    f"**Most suppliers in one country:** **{L.get('country')}** — **{L.get('supplier_count')}** suppliers "
                    f"(avg overall risk **{L.get('avg_overall_risk')}**/100, HIGH+CRITICAL count **{L.get('high_critical_count')}**)."
                )
                return "\n".join(lines)
            if fact == "avg_overall_extremes":
                hi = result.get("highest")
                lo = result.get("lowest")
                if not hi or not lo:
                    return lines[0] + "\n\nInsufficient country averages."
                lines.append(
                    f"**Highest average overall risk:** **{hi.get('country')}** ({hi.get('avg_overall_risk')}/100, n={hi.get('supplier_count')})."
                )
                lines.append(
                    f"**Lowest average overall risk:** **{lo.get('country')}** ({lo.get('avg_overall_risk')}/100, n={lo.get('supplier_count')})."
                )
                return "\n".join(lines)
            if fact == "avg_overall_max":
                hi = result.get("highest")
                if not hi:
                    return lines[0] + "\n\nInsufficient country averages."
                lines.append(
                    f"**Highest average overall risk (country):** **{hi.get('country')}** — **{hi.get('avg_overall_risk')}**/100 "
                    f"({hi.get('supplier_count')} suppliers)."
                )
                return "\n".join(lines)
            if fact == "avg_overall_min":
                lo = result.get("lowest")
                if not lo:
                    return lines[0] + "\n\nInsufficient country averages."
                lines.append(
                    f"**Lowest average overall risk (country):** **{lo.get('country')}** — **{lo.get('avg_overall_risk')}**/100 "
                    f"({lo.get('supplier_count')} suppliers)."
                )
                return "\n".join(lines)
            return lines[0]

        if query == "country_risk_summary":
            countries = result.get("countries") or []
            if not countries:
                return "No country-level data for this query (empty overview or filters returned no rows)."
            if result.get("comparison") and len(countries) <= 3:
                lines = ["**Country comparison** — ranked by HIGH+CRITICAL supplier count"]
            else:
                lines = ["**Country Risk Summary** — Ranked by HIGH+CRITICAL supplier count"]
            for c in countries[:15]:
                name = c.get("country")
                cnt = c.get("supplier_count")
                avg = c.get("avg_overall_risk")
                hc = c.get("high_critical_count")
                levels = c.get("levels", {})
                lines.append(f"  {name}: {cnt} suppliers, avg risk={avg}, HIGH/CRITICAL={hc} (C:{levels.get('CRITICAL',0)} H:{levels.get('HIGH',0)} M:{levels.get('MEDIUM',0)} L:{levels.get('LOW',0)})")
            return "\n".join(lines)

        if query == "operational_risk_breakdown":
            total = result.get("total_suppliers", 0)
            avgp = result.get("avg_performance_risk_score")
            levels = result.get("level_distribution") or {}
            subs = result.get("sub_kpi_averages") or {}
            lines = [
                f"**Operational (performance) risk breakdown** ({total} suppliers in current overview)",
                f"**Average operational score:** {avgp if avgp is not None else '—'}/100",
                "**Level distribution:** "
                f"CRITICAL={levels.get('CRITICAL', 0)}, HIGH={levels.get('HIGH', 0)}, "
                f"MEDIUM={levels.get('MEDIUM', 0)}, LOW={levels.get('LOW', 0)}",
                "**Sub-KPI averages** (from stored performance components):",
            ]
            labels = {
                "delivery_risk": "Delivery risk",
                "quality_risk": "Quality risk",
                "fill_rate_risk": "Fill rate risk",
                "rejection_risk": "Rejection risk",
            }
            for k, lab in labels.items():
                v = subs.get(k)
                lines.append(f"  • {lab}: {v if v is not None else '—'}")
            return "\n".join(lines)

        if query == "dependency_risk_breakdown":
            total = result.get("total_suppliers", 0)
            avgd = result.get("avg_dependency_risk_score")
            levels = result.get("level_distribution") or {}
            subs = result.get("sub_kpi_averages") or {}
            lines = [
                f"**Dependency risk breakdown** ({total} suppliers in current overview)",
                f"**Average dependency score:** {avgd if avgd is not None else '—'}/100",
                "**Level distribution:** "
                f"CRITICAL={levels.get('CRITICAL', 0)}, HIGH={levels.get('HIGH', 0)}, "
                f"MEDIUM={levels.get('MEDIUM', 0)}, LOW={levels.get('LOW', 0)}",
                "**Sub-KPI averages** (from stored dependency components):",
            ]
            labels = {
                "spend_concentration_risk": "Spend concentration",
                "material_single_source_risk": "Single-source materials",
                "geographic_concentration_risk": "Geographic concentration",
                "spend_volatility_risk": "Spend volatility",
                "lead_time_risk": "Lead time",
            }
            for k, lab in labels.items():
                v = subs.get(k)
                lines.append(f"  • {lab}: {v if v is not None else '—'}")
            return "\n".join(lines)

        if query == "pillar_level_distribution":
            if result.get("comparison_financial_operational"):
                total = result.get("total_suppliers", 0)
                op = result.get("operational") or {}
                fn = result.get("financial") or {}
                return (
                    f"**Operational vs financial risk bands** ({total} suppliers)\n"
                    f"  • **Operational:** C={op.get('CRITICAL', 0)} H={op.get('HIGH', 0)} "
                    f"M={op.get('MEDIUM', 0)} L={op.get('LOW', 0)}\n"
                    f"  • **Financial:** C={fn.get('CRITICAL', 0)} H={fn.get('HIGH', 0)} "
                    f"M={fn.get('MEDIUM', 0)} L={fn.get('LOW', 0)}"
                )
            filt = result.get("filtered")
            if isinstance(filt, dict) and filt.get("pillar") and filt.get("level") is not None:
                total = result.get("total_suppliers", 0)
                pl = str(filt.get("pillar", "")).title()
                lv = str(filt.get("level", "")).upper()
                cnt = int(filt.get("count", 0))
                return (
                    f"**{lv}** suppliers on the **{pl}** pillar: **{cnt}** "
                    f"(of **{total}** monitored in the latest overview)."
                )
            total = result.get("total_suppliers", 0)
            dist = result.get("distributions") or {}
            lines = [f"**Risk Level Distribution** across {total} suppliers"]
            for pillar, levels in dist.items():
                lines.append(f"  {pillar.title()}: CRITICAL={levels.get('CRITICAL',0)}, HIGH={levels.get('HIGH',0)}, MEDIUM={levels.get('MEDIUM',0)}, LOW={levels.get('LOW',0)}")
            return "\n".join(lines)

        if query == "critical_supplier_list":
            pillar = result.get("pillar", "overall")
            lv = str(result.get("level") or "CRITICAL").upper()
            sups = result.get("suppliers") or []
            count = result.get("count", 0)
            cff = result.get("country_filter")
            head = f"**{lv}** suppliers ({pillar.title()} pillar) — {count} total (showing up to 50)"
            if cff:
                head += f" — **{cff}** only"
            lines = [head]
            for s in sups[:50]:
                sid = s.get("supplier_id")
                sn = s.get("supplier_name") or ""
                country = s.get("country") or ""
                score = s.get("score")
                sk = s.get("sub_kpis")
                line = f"  {sid} ({sn}) — {country} — Score: {score}"
                if isinstance(sk, dict) and sk:
                    parts = [f"{k.replace('_risk','').replace('_',' ')}={v}" for k, v in sk.items() if v is not None]
                    if parts:
                        line += " — " + ", ".join(parts[:12])
                lines.append(line)
            return "\n".join(lines)

        if query == "multi_pillar_critical":
            sups = result.get("suppliers") or []
            count = result.get("count", 0)
            if count == 0:
                return "No suppliers are CRITICAL on more than one pillar."
            lines = [f"**{count} Suppliers CRITICAL on Multiple Pillars**"]
            for s in sups:
                sid = s.get("supplier_id")
                sn = s.get("supplier_name") or ""
                pillars = ", ".join(s.get("critical_pillars", []))
                score = s.get("overall_score")
                lines.append(f"  {sid} ({sn}) — CRITICAL on: {pillars} — Overall: {score}")
            return "\n".join(lines)

        if query == "alternate_count_for_critical":
            count = result.get("critical_supplier_count", 0)
            ids = result.get("supplier_ids") or []
            id_line = ", ".join(str(x) for x in ids[:20]) if ids else "—"
            return f"**{count}** overall-CRITICAL suppliers (alternate sourcing pool).\n**Supplier IDs:** {id_line}"

        if query == "ranked_alternates_for_supplier":
            focal = result.get("focal_supplier_id", "—")
            mode = result.get("ranking_mode", "")
            alts = result.get("alternates") or []
            lines = [
                f"**Ranked alternates** for focal **{focal}** (mode: {mode or 'full_pipeline'})",
                f"Returned **{len(alts)}** row(s).",
            ]
            for a in alts[:25]:
                sid = a.get("supplier_id", "")
                sn = (a.get("supplier_name") or "")[:48]
                ri = a.get("rank_index")
                sm = a.get("shared_material_count")
                pfs = a.get("pipeline_final_score")
                rs = a.get("rank_score")
                conf = a.get("confidence_0_100")
                conf_s = str(conf) if conf is not None else "—"
                lines.append(
                    f"  #{ri or '?'} {sid} — {sn} | shared mats={sm} | "
                    f"pipeline={pfs if pfs is not None else '—'} rank={rs if rs is not None else '—'} | "
                    f"confidence={conf_s}/100"
                )
            lines.append(
                "**Pipeline score** (`pipeline_final_score`): blend of batch rank (material overlap + risk terms) "
                "and, for the live-enriched head of the list, live overall risk — higher means a stronger ranked alternate."
            )
            lines.append(
                "**Confidence (0–100):** heuristic fit vs focal (shared materials, pipeline strength, risk delta); "
                "same scale as the Alternates UI — not a statistical confidence interval."
            )
            return "\n".join(lines)[:4500]

        if query == "spend_at_risk":
            total = result.get("total_spend", 0)
            at_risk = result.get("spend_at_risk", 0)
            pct = result.get("pct_at_risk")
            if pct is not None:
                return f"**Spend at Risk**: {pct}% of total spend is with HIGH or CRITICAL suppliers ({at_risk:,.0f} of {total:,.0f})"
            return "Spend data not available in the current dataset."

        if query == "supplier_trend_movers":
            direction = result.get("direction", "worsening")
            mode = result.get("mode") or "full"
            on_d = result.get("on_date")
            movers = result.get("suppliers") or []
            note = result.get("note")
            if note:
                return note
            scope = []
            if on_d:
                scope.append(f"calendar day **{on_d}** only")
            if mode == "recent":
                scope.append("comparing **latest vs previous** snapshot batch")
            else:
                scope.append("comparing **first vs latest** snapshot in history for each supplier")
            scope_s = " (" + "; ".join(scope) + ")" if scope else ""
            if not movers:
                return f"No suppliers show a clear {direction} overall risk trend{scope_s}."
            label = "Improving" if direction == "improving" else "Worsening"
            lines = [f"**{label} risk trend** — {len(movers)} suppliers{scope_s}"]
            for s in movers:
                delta_str = f"{s['delta']:+.2f}"
                lines.append(f"  {s['supplier_id']} ({s.get('supplier_name','')}) — {s['previous_score']:.1f} → {s['current_score']:.1f} ({delta_str}) [{s.get('current_level','')}]")
            return "\n".join(lines)

        return json.dumps(result, default=str)[:4000]
    except Exception:
        return str(result)[:2000]


# ── LLM general-answer fallback (no allow-list restriction) ──────────

def _build_context_summary(get_overview: Callable[[], dict[str, Any]]) -> str:
    """Build a compact text summary of the portfolio for the LLM context window."""
    try:
        ov = get_overview()
    except Exception:
        return "(overview not available)"
    rows = ov.get("suppliers") or []
    if not rows:
        return "(no supplier data loaded)"

    n = len(rows)
    levels: dict[str, int] = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}
    score_sum = 0.0
    score_n = 0
    countries: dict[str, int] = {}
    top_by_risk: list[tuple[float, str, str]] = []

    for r in rows:
        lv = str(r.get("overall_risk_level") or "").upper()
        if lv in levels:
            levels[lv] += 1
        s = r.get("overall_risk_score")
        if s is not None:
            try:
                fv = float(s)
                if not math.isnan(fv):
                    score_sum += fv
                    score_n += 1
                    sid = str(r.get("supplier_id") or "")
                    sn = str(r.get("supplier_name") or "")
                    top_by_risk.append((fv, sid, sn))
            except (TypeError, ValueError):
                pass
        c = str(r.get("country") or "").strip()
        if c:
            countries[c] = countries.get(c, 0) + 1

    avg = round(score_sum / score_n, 2) if score_n else None
    top_by_risk.sort(key=lambda x: -x[0])

    lines = [
        f"Portfolio: {n} suppliers. Average overall risk: {avg}.",
        f"Levels: {levels}.",
        f"Countries: {dict(sorted(countries.items(), key=lambda x: -x[1])[:12])}.",
        "Sample suppliers by overall score (highest-first order, not a “lowest risk” list):",
    ]
    for score, sid, name in top_by_risk[:10]:
        lines.append(f"  {sid} ({name}): {score}")

    pillar_avgs: dict[str, list[float]] = {
        "operational": [], "financial": [], "geopolitical": [], "dependency": [],
    }
    pkey = {
        "operational": "performance_risk_score",
        "financial": "financial_risk_score",
        "geopolitical": "geopolitical_risk_score",
        "dependency": "dependency_risk_score",
    }
    for r in rows:
        for label, k in pkey.items():
            v = r.get(k)
            if v is not None:
                try:
                    fv = float(v)
                    if not math.isnan(fv):
                        pillar_avgs[label].append(fv)
                except (TypeError, ValueError):
                    pass
    pa_lines = []
    for label, vals in pillar_avgs.items():
        if vals:
            pa_lines.append(f"  {label}: avg={round(sum(vals)/len(vals), 2)}")
    if pa_lines:
        lines.append("Pillar averages:")
        lines.extend(pa_lines)

    critical_sups = [r for r in rows if str(r.get("overall_risk_level") or "").upper() == "CRITICAL"]
    if critical_sups:
        lines.append(f"CRITICAL suppliers ({len(critical_sups)}):")
        for r in critical_sups[:8]:
            sid = r.get("supplier_id")
            sn = r.get("supplier_name")
            sc = r.get("overall_risk_score")
            lines.append(f"  {sid} ({sn}): {sc}")

    return "\n".join(lines)


def _answer_with_llm_general(
    message: str,
    get_overview: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    """Answer any question using the LLM with portfolio context — no allow-list."""
    if not azure_llm.llm_configured():
        return {
            "error": "no_matching_query",
            "hint": (
                "Azure OpenAI is not configured. Without LLM, the assistant can only answer "
                "structured queries (alerts, portfolio summary, trends, sub-score rankings). "
                "Configure AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_API_KEY in .env to enable free-form answers."
            ),
            "allowed_queries": sorted(metrics_api.ALLOWED_QUERIES),
        }

    context = _build_context_summary(get_overview)
    system = (
        "You are a supply-chain risk analytics assistant. Answer the user's question using ONLY the portfolio "
        "data below. Be specific, cite supplier IDs and scores.\n"
        "If the answer is not clearly supported by the data, reply exactly: "
        "\"I cannot determine this from the available data.\" "
        "Do not guess, extrapolate, or infer patterns not explicitly present.\n\n"
        f"--- PORTFOLIO DATA ---\n{context}\n--- END ---"
    )
    try:
        answer = azure_llm.chat_completion(system, message.strip()[:3000])
        return {
            "query": "llm_general",
            "params": {},
            "summary_text": answer,
            "source": "llm_general",
        }
    except Exception as e:
        logger.exception("LLM general answer failed")
        return {"error": f"LLM error: {e}", "source": "llm_general"}
