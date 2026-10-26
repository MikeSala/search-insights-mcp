"""FastMCP server exposing Google Search Console, GA4 (Data API), PageSpeed Insights, CrUX
and HAR page-weight audits.

Auth: OAuth2 user-flow (default, supports domain properties) or Service Account
(fallback via SEARCH_INSIGHTS_AUTH=sa). See auth.py. HAR tools need no auth, only
the optional "browser" extra (Playwright). See har.py.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from googleapiclient.errors import HttpError
from mcp.server.fastmcp import FastMCP

from search_insights_mcp import har as _har
from search_insights_mcp.auth import (
    get_crux_service as _get_crux_service,
    get_ga4_admin_service as _get_ga4_admin_service,
    get_ga4_data_service as _get_ga4_data_service,
    get_psi_service as _get_psi_service,
    get_service as _get_service,
)

mcp = FastMCP("search-insights")

# Session sources of generative AI assistants (GA4 sessionSource, regex, case-insensitive).
AI_SOURCES_REGEX = (
    r"chatgpt|openai|perplexity|gemini|bard|copilot|claude|anthropic|"
    r"deepseek|meta\.ai|you\.com|phind|mistral|grok"
)


def _resolve_date_range(
    start_date: str | None, end_date: str | None, days: int | None
) -> tuple[str, str]:
    if start_date and end_date:
        return start_date, end_date
    today = date.today()
    end = today - timedelta(days=2)  # GSC has ~2 day lag
    span = days or 28
    return (end - timedelta(days=span - 1)).isoformat(), end.isoformat()


def _format_http_error(e: HttpError) -> str:
    try:
        return f"Google API error {e.status_code}: {e.reason} — {e.error_details}"
    except Exception:
        return f"Google API error: {e}"


@mcp.tool()
def gsc_list_sites() -> dict[str, Any]:
    """List all GSC properties this Service Account has access to.

    Returns a list of {siteUrl, permissionLevel}. Use the siteUrl values
    (e.g. "sc-domain:ircsklep.pl" for domain properties or
    "https://example.com/" for URL-prefix properties) as input to other tools.
    """
    try:
        svc = _get_service()
        resp = svc.sites().list().execute()
        return {"sites": resp.get("siteEntry", [])}
    except HttpError as e:
        return {"error": _format_http_error(e)}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def gsc_search_analytics(
    site_url: str,
    dimensions: list[str] | None = None,
    days: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    filters: list[dict[str, str]] | None = None,
    row_limit: int = 1000,
    search_type: str = "web",
) -> dict[str, Any]:
    """Query GSC Search Analytics API.

    Args:
        site_url: GSC property identifier (e.g. "sc-domain:ircsklep.pl").
        dimensions: Any of "query", "page", "country", "device", "date", "searchAppearance".
            Defaults to ["query", "page"].
        days: Trailing window ending 2 days ago (GSC lag). Defaults to 28.
            Ignored if start_date+end_date provided.
        start_date / end_date: ISO YYYY-MM-DD. Override `days` if both given.
        filters: List of {dimension, operator, expression}. operator one of
            "contains", "equals", "notContains", "notEquals", "includingRegex", "excludingRegex".
        row_limit: Max rows (default 1000, hard max 25000).
        search_type: "web" (default), "image", "video", "news", "discover", "googleNews".

    Returns:
        {"rows": [...], "summary": {clicks, impressions, ctr, position}, "period": {...}}
    """
    try:
        svc = _get_service()
        sd, ed = _resolve_date_range(start_date, end_date, days)
        body: dict[str, Any] = {
            "startDate": sd,
            "endDate": ed,
            "dimensions": dimensions or ["query", "page"],
            "rowLimit": min(row_limit, 25000),
            "type": search_type,
        }
        if filters:
            body["dimensionFilterGroups"] = [{"filters": filters}]
        resp = (
            svc.searchanalytics()
            .query(siteUrl=site_url, body=body)
            .execute()
        )
        rows = resp.get("rows", [])
        totals = {"clicks": 0, "impressions": 0}
        for r in rows:
            totals["clicks"] += r.get("clicks", 0)
            totals["impressions"] += r.get("impressions", 0)
        summary = {
            "clicks": totals["clicks"],
            "impressions": totals["impressions"],
            "ctr": (totals["clicks"] / totals["impressions"]) if totals["impressions"] else 0,
            "rows_returned": len(rows),
        }
        return {
            "period": {"startDate": sd, "endDate": ed},
            "summary": summary,
            "rows": rows,
        }
    except HttpError as e:
        return {"error": _format_http_error(e)}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def gsc_inspect_url(
    site_url: str, inspection_url: str, language_code: str = "pl-PL"
) -> dict[str, Any]:
    """Run URL Inspection API for a single URL.

    Args:
        site_url: GSC property the URL belongs to (e.g. "sc-domain:ircsklep.pl").
        inspection_url: Full URL to inspect (must be on the property).
        language_code: BCP-47 (default "pl-PL").

    Returns full inspection result including index status, last crawl,
    rich result enhancements (BlogPosting, FAQ, etc.), mobile usability,
    and AMP if applicable.
    """
    try:
        svc = _get_service()
        body = {
            "inspectionUrl": inspection_url,
            "siteUrl": site_url,
            "languageCode": language_code,
        }
        resp = svc.urlInspection().index().inspect(body=body).execute()
        return resp.get("inspectionResult", resp)
    except HttpError as e:
        return {"error": _format_http_error(e)}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def gsc_list_sitemaps(site_url: str) -> dict[str, Any]:
    """List sitemaps submitted for a GSC property.

    Returns errors, warnings, contents (per type: web/image/video/news), and
    last download/submitted timestamps for each sitemap.
    """
    try:
        svc = _get_service()
        resp = svc.sitemaps().list(siteUrl=site_url).execute()
        return {"sitemaps": resp.get("sitemap", [])}
    except HttpError as e:
        return {"error": _format_http_error(e)}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def gsc_compare_periods(
    site_url: str,
    days_a: int = 7,
    days_b: int = 7,
    gap_days: int = 0,
    dimensions: list[str] | None = None,
    filters: list[dict[str, str]] | None = None,
    row_limit: int = 100,
) -> dict[str, Any]:
    """Compare two trailing periods (B is more recent, A is older).

    Default: last 7 days (B) vs the 7 days before that (A), no gap.

    Args:
        days_a / days_b: Length of each window.
        gap_days: Days between A end and B start (e.g. 0 = adjacent).
        dimensions / filters / row_limit: Same as gsc_search_analytics.

    Returns:
        {"period_a": {...}, "period_b": {...}, "delta": {...}, "rows": [{key, a, b, delta}]}
    """
    try:
        svc = _get_service()
        today = date.today()
        b_end = today - timedelta(days=2)
        b_start = b_end - timedelta(days=days_b - 1)
        a_end = b_start - timedelta(days=1 + gap_days)
        a_start = a_end - timedelta(days=days_a - 1)
        dims = dimensions or ["query"]

        def _query(sd: date, ed: date) -> list[dict[str, Any]]:
            body: dict[str, Any] = {
                "startDate": sd.isoformat(),
                "endDate": ed.isoformat(),
                "dimensions": dims,
                "rowLimit": min(row_limit, 25000),
                "type": "web",
            }
            if filters:
                body["dimensionFilterGroups"] = [{"filters": filters}]
            r = svc.searchanalytics().query(siteUrl=site_url, body=body).execute()
            return r.get("rows", [])

        rows_a = _query(a_start, a_end)
        rows_b = _query(b_start, b_end)

        def _key(r: dict[str, Any]) -> str:
            return "|".join(r.get("keys", []))

        index_a = {_key(r): r for r in rows_a}
        index_b = {_key(r): r for r in rows_b}
        all_keys = set(index_a) | set(index_b)

        diffs = []
        for k in all_keys:
            a = index_a.get(k, {})
            b = index_b.get(k, {})
            diffs.append(
                {
                    "key": k,
                    "a_clicks": a.get("clicks", 0),
                    "b_clicks": b.get("clicks", 0),
                    "delta_clicks": b.get("clicks", 0) - a.get("clicks", 0),
                    "a_impressions": a.get("impressions", 0),
                    "b_impressions": b.get("impressions", 0),
                    "delta_impressions": b.get("impressions", 0) - a.get("impressions", 0),
                    "a_position": a.get("position"),
                    "b_position": b.get("position"),
                }
            )
        diffs.sort(key=lambda x: abs(x["delta_clicks"]), reverse=True)

        def _totals(rows: list[dict[str, Any]]) -> dict[str, float]:
            return {
                "clicks": sum(r.get("clicks", 0) for r in rows),
                "impressions": sum(r.get("impressions", 0) for r in rows),
            }

        return {
            "period_a": {
                "startDate": a_start.isoformat(),
                "endDate": a_end.isoformat(),
                **_totals(rows_a),
            },
            "period_b": {
                "startDate": b_start.isoformat(),
                "endDate": b_end.isoformat(),
                **_totals(rows_b),
            },
            "rows": diffs[:row_limit],
        }
    except HttpError as e:
        return {"error": _format_http_error(e)}
    except Exception as e:
        return {"error": str(e)}


def _resolve_ga4_date_range(
    start_date: str | None, end_date: str | None, days: int | None
) -> tuple[str, str]:
    if start_date and end_date:
        return start_date, end_date
    end = date.today() - timedelta(days=1)  # today is still incomplete in GA4
    span = days or 28
    return (end - timedelta(days=span - 1)).isoformat(), end.isoformat()


def _ga4_property(property_id: str) -> str:
    return property_id if property_id.startswith("properties/") else f"properties/{property_id}"


def _ga4_rows(resp: dict[str, Any]) -> list[dict[str, Any]]:
    dims = [h["name"] for h in resp.get("dimensionHeaders", [])]
    mets = [h["name"] for h in resp.get("metricHeaders", [])]
    rows = []
    for r in resp.get("rows", []):
        row: dict[str, Any] = {
            d: v.get("value") for d, v in zip(dims, r.get("dimensionValues", []))
        }
        for m, v in zip(mets, r.get("metricValues", [])):
            value = v.get("value")
            try:
                row[m] = float(value) if "." in value else int(value)
            except (TypeError, ValueError):
                row[m] = value
        rows.append(row)
    return rows


def _ga4_filter(filters: list[dict[str, str]]) -> dict[str, Any]:
    expressions = [
        {
            "filter": {
                "fieldName": f["dimension"],
                "stringFilter": {
                    "matchType": f.get("match_type", "CONTAINS"),
                    "value": f["value"],
                    "caseSensitive": False,
                },
            }
        }
        for f in filters
    ]
    if len(expressions) == 1:
        return expressions[0]
    return {"andGroup": {"expressions": expressions}}


@mcp.tool()
def ga4_list_properties() -> dict[str, Any]:
    """List GA4 properties this account has access to.

    Returns a list of {account, property_id, display_name}. Use property_id
    (e.g. "123456789") as input to the other ga4_* tools.
    """
    try:
        svc = _get_ga4_admin_service()
        properties = []
        page_token = None
        while True:
            resp = svc.accountSummaries().list(pageToken=page_token, pageSize=200).execute()
            for acc in resp.get("accountSummaries", []):
                for p in acc.get("propertySummaries", []):
                    properties.append(
                        {
                            "account": acc.get("displayName"),
                            "property_id": p["property"].split("/")[-1],
                            "display_name": p.get("displayName"),
                        }
                    )
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return {"properties": properties}
    except HttpError as e:
        return {"error": _format_http_error(e)}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def ga4_run_report(
    property_id: str,
    metrics: list[str] | None = None,
    dimensions: list[str] | None = None,
    days: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    filters: list[dict[str, str]] | None = None,
    order_by_metric: str | None = None,
    limit: int = 1000,
) -> dict[str, Any]:
    """Run a GA4 Data API report.

    Args:
        property_id: GA4 property ID (e.g. "123456789"), see ga4_list_properties.
        metrics: GA4 metric names, e.g. "sessions", "activeUsers", "engagedSessions",
            "keyEvents", "screenPageViews", "averageSessionDuration". Defaults to ["sessions"].
        dimensions: GA4 dimension names, e.g. "sessionSource", "sessionSourceMedium",
            "landingPage", "pagePath", "date", "sessionDefaultChannelGroup", "deviceCategory".
        days: Trailing window ending yesterday. Defaults to 28.
            Ignored if start_date+end_date provided.
        start_date / end_date: ISO YYYY-MM-DD. Override `days` if both given.
        filters: List of {dimension, match_type, value}, combined with AND.
            match_type one of "EXACT", "BEGINS_WITH", "ENDS_WITH", "CONTAINS",
            "FULL_REGEXP", "PARTIAL_REGEXP" (default "CONTAINS"). Case-insensitive.
        order_by_metric: Metric to sort by, descending. Defaults to the first metric.
        limit: Max rows (default 1000, hard max 100000).

    Returns:
        {"period": {...}, "totals": {...}, "row_count": int, "rows": [{dimension: value, metric: number}]}
    """
    try:
        svc = _get_ga4_data_service()
        sd, ed = _resolve_ga4_date_range(start_date, end_date, days)
        mets = metrics or ["sessions"]
        body: dict[str, Any] = {
            "dateRanges": [{"startDate": sd, "endDate": ed}],
            "metrics": [{"name": m} for m in mets],
            "dimensions": [{"name": d} for d in dimensions or []],
            "orderBys": [{"metric": {"metricName": order_by_metric or mets[0]}, "desc": True}],
            "limit": min(limit, 100000),
            "metricAggregations": ["TOTAL"],
        }
        if filters:
            body["dimensionFilter"] = _ga4_filter(filters)
        resp = (
            svc.properties()
            .runReport(property=_ga4_property(property_id), body=body)
            .execute()
        )
        totals_resp = resp.get("totals", [{}])[0].get("metricValues", [])
        totals = {
            m: v.get("value") for m, v in zip(mets, totals_resp)
        }
        rows = _ga4_rows(resp)
        if not totals and not dimensions and rows:
            totals = {m: rows[0].get(m) for m in mets}
        return {
            "period": {"startDate": sd, "endDate": ed},
            "totals": totals,
            "row_count": resp.get("rowCount", 0),
            "rows": rows,
        }
    except HttpError as e:
        return {"error": _format_http_error(e)}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def ga4_ai_traffic(
    property_id: str,
    days: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    by: str = "source",
    limit: int = 500,
) -> dict[str, Any]:
    """Sessions referred by generative AI assistants (ChatGPT, Perplexity, Gemini, Copilot, Claude…).

    Matches GA4 sessionSource against AI_SOURCES_REGEX and compares it with
    all sessions in the same period.

    Args:
        property_id: GA4 property ID.
        days / start_date / end_date: Same as ga4_run_report (default last 28 days).
        by: "source" (per assistant), "landing_page" (per assistant and landing page)
            or "date" (daily trend).
        limit: Max rows.

    Returns:
        {"period", "ai_totals", "all_sessions", "ai_share_of_sessions", "rows"}
    """
    dims = {
        "source": ["sessionSource"],
        "landing_page": ["sessionSource", "landingPage"],
        "date": ["date"],
    }.get(by)
    if dims is None:
        return {"error": f"Unknown by={by!r} (expected 'source', 'landing_page' or 'date')"}
    ai = ga4_run_report(
        property_id,
        metrics=["sessions", "activeUsers", "engagedSessions", "keyEvents"],
        dimensions=dims,
        days=days,
        start_date=start_date,
        end_date=end_date,
        filters=[
            {"dimension": "sessionSource", "match_type": "PARTIAL_REGEXP", "value": AI_SOURCES_REGEX}
        ],
        limit=limit,
    )
    if "error" in ai:
        return ai
    everything = ga4_run_report(
        property_id, metrics=["sessions"], days=days, start_date=start_date, end_date=end_date
    )
    if "error" in everything:
        return everything
    if by == "date":
        ai["rows"].sort(key=lambda r: r["date"])
    ai_sessions = int(ai["totals"].get("sessions") or 0)
    all_sessions = int(everything["totals"].get("sessions") or 0)
    return {
        "period": ai["period"],
        "ai_totals": ai["totals"],
        "all_sessions": all_sessions,
        "ai_share_of_sessions": (ai_sessions / all_sessions) if all_sessions else 0,
        "rows": ai["rows"],
    }


PSI_LAB_AUDITS = {
    "first-contentful-paint": "FCP",
    "largest-contentful-paint": "LCP",
    "cumulative-layout-shift": "CLS",
    "total-blocking-time": "TBT",
    "speed-index": "SI",
    "interactive": "TTI",
}


def _psi_field(experience: dict[str, Any] | None) -> dict[str, Any] | None:
    if not experience or not experience.get("metrics"):
        return None
    return {
        "overall": experience.get("overall_category"),
        "origin_fallback": experience.get("origin_fallback", False),
        "metrics": {
            name: {"p75": m.get("percentile"), "category": m.get("category")}
            for name, m in experience["metrics"].items()
        },
    }


@mcp.tool()
def psi_run(
    url: str,
    strategy: str = "mobile",
    categories: list[str] | None = None,
    max_opportunities: int = 10,
) -> dict[str, Any]:
    """Run PageSpeed Insights (Lighthouse lab data + CrUX field data) for a URL.

    Args:
        url: Full URL to test.
        strategy: "mobile" (default) or "desktop".
        categories: Any of "performance", "accessibility", "best-practices", "seo".
            Defaults to ["performance"].
        max_opportunities: How many failing audits to return, sorted by estimated savings.

    Returns:
        {"scores", "lab": {FCP, LCP, CLS, TBT, SI, TTI}, "field_page", "field_origin",
         "opportunities": [{id, title, score, savings_ms, display_value}], "lighthouse_version"}
    """
    try:
        svc = _get_psi_service()
        resp = (
            svc.pagespeedapi()
            .runpagespeed(
                url=url,
                strategy=strategy.upper(),
                category=[c.upper().replace("-", "_") for c in categories or ["performance"]],
            )
            .execute()
        )
        lh = resp.get("lighthouseResult", {})
        audits = lh.get("audits", {})
        lab = {
            label: {
                "value": audits.get(audit_id, {}).get("numericValue"),
                "display": audits.get(audit_id, {}).get("displayValue"),
            }
            for audit_id, label in PSI_LAB_AUDITS.items()
        }
        opportunities = []
        for audit_id, a in audits.items():
            score = a.get("score")
            if score is None or score >= 0.9 or audit_id in PSI_LAB_AUDITS:
                continue
            opportunities.append(
                {
                    "id": audit_id,
                    "title": a.get("title"),
                    "score": score,
                    "savings_ms": (a.get("details") or {}).get("overallSavingsMs"),
                    "display_value": a.get("displayValue"),
                }
            )
        opportunities.sort(key=lambda o: (o["savings_ms"] or 0, -o["score"]), reverse=True)
        return {
            "url": lh.get("finalUrl", url),
            "strategy": strategy,
            "fetch_time": lh.get("fetchTime"),
            "lighthouse_version": lh.get("lighthouseVersion"),
            "scores": {
                k: round(v["score"] * 100) if v.get("score") is not None else None
                for k, v in lh.get("categories", {}).items()
            },
            "lab": lab,
            "field_page": _psi_field(resp.get("loadingExperience")),
            "field_origin": _psi_field(resp.get("originLoadingExperience")),
            "opportunities": opportunities[:max_opportunities],
        }
    except HttpError as e:
        return {"error": _format_http_error(e)}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def crux_query(
    url: str | None = None,
    origin: str | None = None,
    form_factor: str | None = "PHONE",
    history: bool = False,
) -> dict[str, Any]:
    """Query Chrome UX Report (real-user Core Web Vitals, 28-day rolling p75).

    Requires an API key (see auth.py). Pass exactly one of url / origin.

    Args:
        url: Page URL (needs enough Chrome traffic, otherwise 404 – try origin).
        origin: e.g. "https://inspektomat.pl".
        form_factor: "PHONE" (default), "DESKTOP", "TABLET" or None for all devices.
        history: False = latest 28-day window; True = weekly history (~25 periods)
            from the CrUX History API.

    Returns:
        latest: {"collection_period", "metrics": {name: {p75, good, needs_improvement, poor}}}
        history: {"periods": [...], "metrics": {name: [p75 per period]}}
    """
    if bool(url) == bool(origin):
        return {"error": "Pass exactly one of url or origin"}
    try:
        svc = _get_crux_service()
        body: dict[str, Any] = {"url": url} if url else {"origin": origin}
        if form_factor:
            body["formFactor"] = form_factor.upper()
        records = svc.records()
        if history:
            rec = records.queryHistoryRecord(body=body).execute().get("record", {})
            periods = [
                "{}-{:02d}-{:02d}".format(*(p["lastDate"][k] for k in ("year", "month", "day")))
                for p in rec.get("collectionPeriods", [])
            ]
            return {
                "key": rec.get("key"),
                "periods_end": periods,
                "metrics": {
                    name: m.get("percentilesTimeseries", {}).get("p75s")
                    for name, m in rec.get("metrics", {}).items()
                },
            }
        rec = records.queryRecord(body=body).execute().get("record", {})
        period = rec.get("collectionPeriod", {})
        metrics = {}
        for name, m in rec.get("metrics", {}).items():
            densities = [h.get("density") for h in m.get("histogram", [])]
            metrics[name] = {
                "p75": m.get("percentiles", {}).get("p75"),
                "good": densities[0] if len(densities) > 0 else None,
                "needs_improvement": densities[1] if len(densities) > 1 else None,
                "poor": densities[2] if len(densities) > 2 else None,
            }
        return {
            "key": rec.get("key"),
            "collection_period": {
                k: "{}-{:02d}-{:02d}".format(*(period[k][x] for x in ("year", "month", "day")))
                for k in ("firstDate", "lastDate")
                if k in period
            },
            "metrics": metrics,
        }
    except HttpError as e:
        return {"error": _format_http_error(e)}
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
async def har_capture(
    url: str,
    device: str = "desktop",
    runs: int = 3,
    wait_s: float = 7.0,
    viewport: str | None = None,
    device_scale_factor: float | None = None,
    throttling: str = "none",
    output_dir: str | None = None,
    browser_channel: str = "chrome",
) -> dict[str, Any]:
    """Load a page in headless Chrome under fixed conditions and summarise its network cost.

    Each run uses a fresh browser context with the HTTP cache disabled, does not scroll,
    and records everything requested within `wait_s` seconds from navigation start
    (prefetches and lazy loads included). Raw HAR files are saved per run.

    Args:
        url: Full URL to load.
        device: "desktop" (1440x900 @2x, Mac Chrome UA), "mobile" (Pixel 7) or any
            Playwright device name, e.g. "iPhone 15".
        runs: Number of independent loads; medians are returned alongside each run.
        wait_s: Capture window from navigation start. Keep it equal between captures
            you compare, because prefetch and lazy loading depend on time.
        viewport: Override, e.g. "1920x1080". Decides which links and lazy images
            land in or near the first view.
        device_scale_factor: Override DPR; decides which srcset variant is fetched.
        throttling: "none" (default) or "slow4g" (Lighthouse Slow 4G + 4x CPU).
        output_dir: Where HAR files go. Defaults to ~/.cache/search-insights-mcp/har.
        browser_channel: "chrome" (installed Google Chrome, default), "msedge" or
            "chromium" (needs `playwright install chromium`).

    Returns:
        {"conditions", "median": {requests, transfer_kib, prefetch_*, lcp_ms, fcp_ms,
         dom_content_loaded_ms, initial_static_server_wait_ms}, "runs": [{har, vitals, requests,
         transfer_kib, by_type, prefetch, third_party, images, cache_control,
         server_wait_ms, ...}]}
        Prefetch detection is tuned for Next.js (purpose / sec-purpose headers and
        prefetch / loadRoute in initiator stacks). Compare timings only when
        server_wait_ms is similar: a slow server inflates every timing in a run.
    """
    try:
        return await _har.capture(
            url,
            device=device,
            runs=runs,
            wait_s=wait_s,
            viewport=viewport,
            device_scale_factor=device_scale_factor,
            throttling=throttling,
            output_dir=output_dir,
            browser_channel=browser_channel,
        )
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def har_analyze(path: str, baseline_path: str | None = None) -> dict[str, Any]:
    """Summarise a HAR file and optionally compare it with a baseline HAR.

    Works with HAR exports from Chrome DevTools (which include initiator stacks, so
    prefetch detection is complete) and with files from har_capture.

    Args:
        path: HAR file to analyse (e.g. the capture after changes).
        baseline_path: Optional HAR to compare against (e.g. the capture before changes).

    Returns:
        Without baseline: {"meta", "requests", "transfer_kib", "by_type", "prefetch",
         "third_party", "images", "cache_control", "server_wait_ms", ...}.
        With baseline: {"current", "baseline", "diff"}, where diff = current − baseline
         for requests, transfer (KiB and %), prefetch, KiB per type and per third-party host.
        meta.initiators_available is false for Playwright-recorded HARs, so prefetch
        counts there rely on request headers only.
    """
    try:
        return _har.analyze(path, baseline_path)
    except Exception as e:
        return {"error": str(e)}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
