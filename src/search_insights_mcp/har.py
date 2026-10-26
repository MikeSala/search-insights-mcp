"""Page-weight audits: record HAR files with Playwright and summarise them.

Capture collects request data straight from the Chrome DevTools Protocol, because
HAR files written by Playwright lack initiator stacks and request priorities, which
are needed to tell prefetches apart from regular loads. The HAR file is still
saved next to the summary as a raw archive.

Analysis also accepts HAR files exported from Chrome DevTools, which do carry
initiators (`_initiator`), so captures from both sources can be compared.
"""

from __future__ import annotations

import asyncio
import json
import statistics
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

DEFAULT_OUTPUT_DIR = Path.home() / ".cache" / "search-insights-mcp" / "har"

DESKTOP_VIEWPORT = "1440x900"
DESKTOP_SCALE_FACTOR = 2.0  # MacBook-class screen, matches DevTools captures on a Mac
MOBILE_DEVICE = "Pixel 7"

# Lighthouse "Slow 4G" preset plus 4x CPU slowdown.
SLOW_4G = {
    "offline": False,
    "latency": 150,
    "downloadThroughput": 1.6 * 1024 * 1024 / 8,
    "uploadThroughput": 750 * 1024 / 8,
}
SLOW_4G_CPU_RATE = 4

# Function names in initiator stacks that Next.js uses when prefetching a route.
PREFETCH_STACK_MARKERS = ("prefetch", "loadRoute")

# Requests started this early belong to the initial load (HTML, CSS, entry chunks).
INITIAL_BURST_MS = 1000

VITALS_JS = """
async () => {
  const observe = (type, onEntries) => new Promise((resolve) => {
    try {
      new PerformanceObserver((list) => onEntries(list.getEntries()))
        .observe({ type, buffered: true });
    } catch (e) {}
    setTimeout(resolve, 100);
  });
  let lcp = null;
  let cls = 0;
  await observe('largest-contentful-paint', (entries) => { lcp = entries[entries.length - 1]; });
  await observe('layout-shift', (entries) => {
    for (const e of entries) if (!e.hadRecentInput) cls += e.value;
  });
  const nav = performance.getEntriesByType('navigation')[0];
  const fcp = performance.getEntriesByName('first-contentful-paint')[0];
  const ms = (v) => (v == null ? null : Math.round(v));
  return {
    ttfb_ms: ms(nav && nav.responseStart),
    fcp_ms: ms(fcp && fcp.startTime),
    lcp_ms: ms(lcp && lcp.startTime),
    lcp_element: lcp ? (lcp.url || (lcp.element && lcp.element.tagName.toLowerCase()) || null) : null,
    cls: Math.round(cls * 1000) / 1000,
    dom_content_loaded_ms: ms(nav && nav.domContentLoadedEventEnd),
    load_ms: ms(nav && nav.loadEventEnd),
  };
}
"""


@dataclass
class Request:
    url: str
    kind: str
    transfer: int
    start_ms: float
    end_ms: float | None
    status: int
    priority: str | None = None
    wait_ms: float | None = None
    req_headers: dict[str, str] = field(default_factory=dict)
    resp_headers: dict[str, str] = field(default_factory=dict)
    initiator_type: str | None = None
    initiator_funcs: list[str] = field(default_factory=list)


def _kind(mime: str, resource_type: str) -> str:
    mime, resource_type = (mime or "").lower(), (resource_type or "").lower()
    if resource_type == "document":
        return "document"
    if "javascript" in mime or resource_type == "script":
        return "script"
    if "css" in mime or resource_type == "stylesheet":
        return "stylesheet"
    if mime.startswith("image/") or resource_type == "image":
        return "image"
    if "font" in mime or resource_type == "font":
        return "font"
    if resource_type in ("fetch", "xhr"):
        return "fetch"
    return "other"


def _stack_funcs(initiator: dict[str, Any] | None) -> list[str]:
    funcs: list[str] = []
    stack = (initiator or {}).get("stack")
    while stack:
        funcs += [f.get("functionName", "") for f in stack.get("callFrames", [])]
        stack = stack.get("parent")
    return funcs


def _is_prefetch(r: Request) -> bool:
    purpose = r.req_headers.get("purpose", "") + r.req_headers.get("sec-purpose", "")
    if "prefetch" in purpose or "next-router-prefetch" in r.req_headers:
        return True
    return any(m in f for f in r.initiator_funcs for m in PREFETCH_STACK_MARKERS)


def _kib(n: float) -> float:
    return round(n / 1024, 1)


def _short(url: str, host: str) -> str:
    parts = urlsplit(url)
    if parts.hostname == host:
        return parts.path + (f"?{parts.query}" if parts.query else "")
    return url


def summarize(reqs: list[Request], page_url: str) -> dict[str, Any]:
    """Aggregate a list of requests into the page-weight summary."""
    host = urlsplit(page_url).hostname or ""
    by_type: dict[str, list[float]] = defaultdict(lambda: [0, 0])
    third_party: dict[str, list[float]] = defaultdict(lambda: [0, 0])
    prefetch = [r for r in reqs if _is_prefetch(r)]
    for r in reqs:
        by_type[r.kind][0] += 1
        by_type[r.kind][1] += r.transfer
        req_host = urlsplit(r.url).hostname or ""
        if req_host != host:
            third_party[req_host][0] += 1
            third_party[req_host][1] += r.transfer

    doc = next((r for r in reqs if r.kind == "document"), reqs[0] if reqs else None)
    # Only the initial burst: later prefetch chunks are served fast even when the
    # first wave queued on a slow server, which would hide the slowdown.
    static = [
        r
        for r in reqs
        if r.kind in ("script", "stylesheet")
        and urlsplit(r.url).hostname == host
        and r.wait_ms is not None
        and r.start_ms < INITIAL_BURST_MS
    ]
    versioned = Counter(
        r.resp_headers.get("cache-control", "(none)") for r in reqs if "/_next/static/" in r.url
    )
    ends = [r.end_ms for r in reqs if r.end_ms is not None]
    return {
        "requests": len(reqs),
        "transfer_kib": _kib(sum(r.transfer for r in reqs)),
        "window_s": round(max(ends) / 1000, 1) if ends else None,
        "statuses": dict(Counter(r.status for r in reqs)),
        "by_type": {
            k: {"requests": int(n), "kib": _kib(b)}
            for k, (n, b) in sorted(by_type.items(), key=lambda x: -x[1][1])
        },
        "prefetch": {
            "requests": len(prefetch),
            "kib": _kib(sum(r.transfer for r in prefetch)),
            "first_start_ms": round(min(r.start_ms for r in prefetch)) if prefetch else None,
            "urls": [_short(r.url, host) for r in prefetch if r.kind == "fetch" or ".json" in r.url][:20],
        },
        "third_party": [
            {"host": h, "requests": int(n), "kib": _kib(b)}
            for h, (n, b) in sorted(third_party.items(), key=lambda x: -x[1][1])
        ],
        "images": [
            {
                "url": _short(r.url, host),
                "kib": _kib(r.transfer),
                "start_ms": round(r.start_ms),
                "end_ms": round(r.end_ms) if r.end_ms is not None else None,
                "priority": r.priority,
            }
            for r in reqs
            if r.kind == "image" and urlsplit(r.url).hostname == host
        ],
        "cache_control": {
            "document": doc.resp_headers.get("cache-control") if doc else None,
            "next_static": dict(versioned.most_common(3)),
        },
        "server_wait_ms": {
            "document": round(doc.wait_ms) if doc and doc.wait_ms is not None else None,
            "initial_static_median": round(statistics.median(r.wait_ms for r in static))
            if static
            else None,
        },
    }


# --- HAR files -------------------------------------------------------------------


def _parse_time(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _headers(items: list[dict[str, str]]) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in items}


def requests_from_har(path: str | Path) -> tuple[list[Request], str, dict[str, Any]]:
    """Read a HAR file (Chrome DevTools or Playwright) into requests plus metadata."""
    log = json.loads(Path(path).expanduser().read_text())["log"]
    entries = sorted(
        (e for e in log["entries"] if not e["request"]["url"].startswith("data:")),
        key=lambda e: e["startedDateTime"],
    )
    if not entries:
        raise ValueError(f"No entries in {path}")
    t0 = _parse_time(entries[0]["startedDateTime"])
    reqs = []
    for e in entries:
        resp = e["response"]
        size = e.get("_transferSize", resp.get("_transferSize"))
        if size is None or size < 0:
            size = max(resp.get("headersSize", 0), 0) + max(resp.get("bodySize", 0), 0)
        start = (_parse_time(e["startedDateTime"]) - t0).total_seconds() * 1000
        wait = e.get("timings", {}).get("wait")
        reqs.append(
            Request(
                url=e["request"]["url"],
                kind=_kind(resp.get("content", {}).get("mimeType", ""), e.get("_resourceType", "")),
                transfer=int(size),
                start_ms=start,
                end_ms=start + e["time"] if e.get("time", -1) >= 0 else None,
                status=resp.get("status", 0),
                priority=e.get("_priority"),
                wait_ms=wait if wait is not None and wait >= 0 else None,
                req_headers=_headers(e["request"].get("headers", [])),
                resp_headers=_headers(resp.get("headers", [])),
                initiator_type=(e.get("_initiator") or {}).get("type"),
                initiator_funcs=_stack_funcs(e.get("_initiator")),
            )
        )
    doc_headers = reqs[0].req_headers
    pages = log.get("pages") or [{}]
    meta = {
        "started": entries[0]["startedDateTime"],
        "creator": log.get("creator", {}).get("name"),
        "user_agent": doc_headers.get("user-agent"),
        "mobile_hint": doc_headers.get("sec-ch-ua-mobile"),
        "cache_disabled": "no-cache" in doc_headers.get("cache-control", ""),
        "initiators_available": any(r.initiator_type for r in reqs),
        "page_timings": {
            k: round(v)
            for k, v in (pages[0].get("pageTimings") or {}).items()
            if isinstance(v, (int, float)) and v >= 0
        },
    }
    return reqs, reqs[0].url, meta


def _diff(a: Any, b: Any) -> Any:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return round(a - b, 1)
    return None


def compare(current: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    """Differences current − baseline for the headline numbers."""
    kinds = set(current["by_type"]) | set(baseline["by_type"])
    empty = {"requests": 0, "kib": 0}
    hosts = {h["host"] for h in current["third_party"] + baseline["third_party"]}

    def host_kib(summary: dict[str, Any], host: str) -> float:
        return next((h["kib"] for h in summary["third_party"] if h["host"] == host), 0)

    return {
        "requests": _diff(current["requests"], baseline["requests"]),
        "transfer_kib": _diff(current["transfer_kib"], baseline["transfer_kib"]),
        "transfer_pct": round((current["transfer_kib"] / baseline["transfer_kib"] - 1) * 100, 1)
        if baseline["transfer_kib"]
        else None,
        "prefetch_requests": _diff(current["prefetch"]["requests"], baseline["prefetch"]["requests"]),
        "prefetch_kib": _diff(current["prefetch"]["kib"], baseline["prefetch"]["kib"]),
        "by_type_kib": {
            k: _diff(current["by_type"].get(k, empty)["kib"], baseline["by_type"].get(k, empty)["kib"])
            for k in sorted(kinds)
        },
        "third_party_kib": {
            h: _diff(host_kib(current, h), host_kib(baseline, h)) for h in sorted(hosts)
        },
    }


def analyze(path: str, baseline_path: str | None = None) -> dict[str, Any]:
    reqs, page_url, meta = requests_from_har(path)
    result: dict[str, Any] = {"path": path, "page_url": page_url, "meta": meta, **summarize(reqs, page_url)}
    if baseline_path:
        b_reqs, b_url, b_meta = requests_from_har(baseline_path)
        baseline = {"path": baseline_path, "page_url": b_url, "meta": b_meta, **summarize(b_reqs, b_url)}
        result = {"current": result, "baseline": baseline, "diff": compare(result, baseline)}
    return result


# --- Capture ---------------------------------------------------------------------


class _CdpRecorder:
    """Collects Network.* events for one page load."""

    def __init__(self) -> None:
        self.live: dict[str, dict[str, Any]] = {}
        self.done: list[dict[str, Any]] = []
        self.extra_headers: dict[str, dict[str, str]] = {}
        self.t0: float | None = None

    def on_request(self, p: dict[str, Any]) -> None:
        rid = p["requestId"]
        if p["request"]["url"].startswith("data:"):
            return
        if p.get("redirectResponse") and rid in self.live:
            prev = self.live.pop(rid)
            prev["status"] = p["redirectResponse"].get("status", 0)
            prev["end"] = p["timestamp"]
            self.done.append(prev)
        if self.t0 is None and p.get("type") == "Document":
            self.t0 = p["timestamp"]
        self.live[rid] = {
            "id": rid,
            "url": p["request"]["url"],
            "type": p.get("type", ""),
            "start": p["timestamp"],
            "priority": p["request"].get("initialPriority"),
            "req_headers": {k.lower(): v for k, v in p["request"].get("headers", {}).items()},
            "initiator": p.get("initiator"),
            "status": 0,
            "transfer": 0,
        }

    def on_request_extra(self, p: dict[str, Any]) -> None:
        self.extra_headers[p["requestId"]] = {k.lower(): v for k, v in p.get("headers", {}).items()}

    def on_response(self, p: dict[str, Any]) -> None:
        r = self.live.get(p["requestId"])
        if not r:
            return
        resp = p["response"]
        timing = resp.get("timing") or {}
        r["status"] = resp.get("status", 0)
        r["mime"] = resp.get("mimeType", "")
        r["type"] = p.get("type", r["type"])
        r["resp_headers"] = {k.lower(): v for k, v in resp.get("headers", {}).items()}
        if "receiveHeadersEnd" in timing and "sendEnd" in timing:
            r["wait"] = timing["receiveHeadersEnd"] - timing["sendEnd"]

    def on_finished(self, p: dict[str, Any]) -> None:
        r = self.live.pop(p["requestId"], None)
        if r:
            r["end"] = p["timestamp"]
            r["transfer"] = int(p.get("encodedDataLength", 0))
            self.done.append(r)

    def on_failed(self, p: dict[str, Any]) -> None:
        r = self.live.pop(p["requestId"], None)
        if r:
            r["end"] = p["timestamp"]
            r["error"] = p.get("errorText")
            self.done.append(r)

    def requests(self) -> tuple[list[Request], int]:
        t0 = self.t0 or min((r["start"] for r in self.done), default=0)
        out = []
        for r in sorted(self.done, key=lambda r: r["start"]):
            headers = {**r["req_headers"], **self.extra_headers.get(r["id"], {})}
            out.append(
                Request(
                    url=r["url"],
                    kind=_kind(r.get("mime", ""), r["type"]),
                    transfer=r["transfer"],
                    start_ms=(r["start"] - t0) * 1000,
                    end_ms=(r["end"] - t0) * 1000 if r.get("end") else None,
                    status=r["status"],
                    priority=r["priority"],
                    wait_ms=r.get("wait"),
                    req_headers=headers,
                    resp_headers=r.get("resp_headers", {}),
                    initiator_type=(r["initiator"] or {}).get("type"),
                    initiator_funcs=_stack_funcs(r["initiator"]),
                )
            )
        return out, len(self.live)


def _context_options(playwright: Any, device: str, viewport: str | None, scale: float | None, chrome_major: str) -> dict[str, Any]:
    if device == "desktop":
        opts: dict[str, Any] = {
            "user_agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                f"(KHTML, like Gecko) Chrome/{chrome_major}.0.0.0 Safari/537.36"
            ),
            "device_scale_factor": DESKTOP_SCALE_FACTOR,
        }
        viewport = viewport or DESKTOP_VIEWPORT
    else:
        name = MOBILE_DEVICE if device == "mobile" else device
        if name not in playwright.devices:
            raise ValueError(f'Unknown device "{device}". Use "desktop", "mobile" or a Playwright device name.')
        opts = dict(playwright.devices[name])
        opts.pop("default_browser_type", None)
    if viewport:
        w, h = (int(x) for x in viewport.lower().split("x"))
        opts["viewport"] = {"width": w, "height": h}
    if scale:
        opts["device_scale_factor"] = scale
    return opts


def _median_of(runs: list[dict[str, Any]], *keys: str) -> float | None:
    values = []
    for run in runs:
        v: Any = run
        for k in keys:
            v = v.get(k) if isinstance(v, dict) else None
        if isinstance(v, (int, float)):
            values.append(v)
    return round(statistics.median(values), 1) if values else None


async def capture(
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
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return {"error": "Playwright is not installed. Run: uv pip install -e '.[browser]'"}
    if throttling not in ("none", "slow4g"):
        return {"error": 'throttling must be "none" or "slow4g"'}

    out = Path(output_dir).expanduser() if output_dir else DEFAULT_OUTPUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    host = urlsplit(url).hostname or "page"
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    slug = device.lower().replace(" ", "-")
    results = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            channel=None if browser_channel == "chromium" else browser_channel, headless=True
        )
        try:
            chrome_major = browser.version.split(".")[0]
            for i in range(max(1, runs)):
                har_path = out / f"{host}-{stamp}-{slug}-{i + 1}.har"
                ctx = await browser.new_context(
                    **_context_options(p, device, viewport, device_scale_factor, chrome_major),
                    record_har_path=str(har_path),
                )
                page = await ctx.new_page()
                cdp = await ctx.new_cdp_session(page)
                rec = _CdpRecorder()
                cdp.on("Network.requestWillBeSent", rec.on_request)
                cdp.on("Network.requestWillBeSentExtraInfo", rec.on_request_extra)
                cdp.on("Network.responseReceived", rec.on_response)
                cdp.on("Network.loadingFinished", rec.on_finished)
                cdp.on("Network.loadingFailed", rec.on_failed)
                await cdp.send("Network.enable")
                await cdp.send("Network.setCacheDisabled", {"cacheDisabled": True})
                if throttling == "slow4g":
                    await cdp.send("Network.emulateNetworkConditions", SLOW_4G)
                    await cdp.send("Emulation.setCPUThrottlingRate", {"rate": SLOW_4G_CPU_RATE})

                started = time.monotonic()
                await page.goto(url, wait_until="load", timeout=60_000)
                remaining = wait_s - (time.monotonic() - started)
                if remaining > 0:
                    await asyncio.sleep(remaining)
                vitals = await page.evaluate(VITALS_JS)
                reqs, unfinished = rec.requests()
                await ctx.close()  # flushes the HAR file
                results.append(
                    {
                        "run": i + 1,
                        "har": str(har_path),
                        "vitals": vitals,
                        "unfinished_requests": unfinished,
                        **summarize(reqs, url),
                    }
                )
        finally:
            await browser.close()

    return {
        "url": url,
        "captured_at": stamp,
        "conditions": {
            "device": device,
            "viewport": viewport or (DESKTOP_VIEWPORT if device == "desktop" else "device default"),
            "device_scale_factor": device_scale_factor
            or (DESKTOP_SCALE_FACTOR if device == "desktop" else "device default"),
            "throttling": throttling,
            "wait_s": wait_s,
            "cache": "disabled, fresh context per run",
            "browser": f"{browser_channel} {chrome_major}",
        },
        "median": {
            "requests": _median_of(results, "requests"),
            "transfer_kib": _median_of(results, "transfer_kib"),
            "prefetch_requests": _median_of(results, "prefetch", "requests"),
            "prefetch_kib": _median_of(results, "prefetch", "kib"),
            "lcp_ms": _median_of(results, "vitals", "lcp_ms"),
            "fcp_ms": _median_of(results, "vitals", "fcp_ms"),
            "dom_content_loaded_ms": _median_of(results, "vitals", "dom_content_loaded_ms"),
            "initial_static_server_wait_ms": _median_of(results, "server_wait_ms", "initial_static_median"),
        },
        "runs": results,
    }
