"""A standalone HTML report: a daily stacked-bar chart per agent (inline SVG) and tables.

No scripts, fonts or images are loaded from anywhere; the file can be emailed
or opened offline.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from html import escape

from .ledger import Row
from .pricing import PRICES_AS_OF, PriceTable
from .report import aggregate, human, metric_tokens, money
from .timeutil import day_of, iso

MAX_SERIES = 8  # seven agents plus "Other"
OTHER = "Other"

# Categorical slots, light and dark steps (fixed order, never cycled).
LIGHT = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
DARK = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]


def _nice_max(v: float) -> tuple[float, float]:
    """A rounded axis maximum and step for four gridlines."""
    if v <= 0:
        return 1.0, 0.25
    raw = v / 4
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            step = m * mag
            break
    return step * math.ceil(v / step), step


def _series_order(rows: Sequence[Row], value) -> list[str]:
    totals: dict[str, float] = defaultdict(float)
    for r in rows:
        totals[r.agent] += value(r)
    ranked = sorted(totals, key=lambda a: (-totals[a], a))
    if len(ranked) > MAX_SERIES:
        ranked = [*ranked[: MAX_SERIES - 1], OTHER]
    return ranked


def render_html(
    rows: Sequence[Row],
    prices: PriceTable,
    since: datetime,
    until: datetime,
    metric: str = "cost",
    title: str = "Agent usage",
) -> str:
    """Render the report. ``metric`` is ``cost`` (estimated $) or a token metric name."""
    if metric == "cost":

        def value(r: Row) -> float:
            return prices.estimate(r) or 0.0

        fmt_value = money
        axis_label = "Estimated list-price cost per day (USD)"
    else:

        def value(r: Row) -> float:
            return float(metric_tokens(r, metric))

        fmt_value = human
        axis_label = f"Tokens per day ({metric})"

    series = _series_order(rows, value)
    slot = {name: i for i, name in enumerate(series)}

    first, last = day_of(since), day_of(until - timedelta(seconds=1))
    days: list[date] = []
    d = first
    while d <= last:
        days.append(d)
        d += timedelta(days=1)

    grid: dict[date, list[float]] = {day: [0.0] * len(series) for day in days}
    for r in rows:
        day = day_of(r.at)
        if day not in grid:
            continue
        name = r.agent if r.agent in slot else OTHER
        grid[day][slot[name]] += value(r)

    # Geometry (viewBox units; the SVG scales to its container).
    W, H = 760, 300
    left, right, top, bottom = 64, 12, 12, 40
    pw, ph = W - left - right, H - top - bottom
    ymax, ystep = _nice_max(max((sum(v) for v in grid.values()), default=0.0))
    n = max(len(days), 1)
    band = pw / n
    bar_w = max(2.0, min(28.0, band * 0.7))

    def y(v: float) -> float:
        return top + ph - (v / ymax) * ph

    parts: list[str] = []
    # Gridlines and y ticks.
    t = 0.0
    while t <= ymax + 1e-9:
        yy = y(t)
        cls = "base" if t == 0 else "grid"
        parts.append(
            f'<line class="{cls}" x1="{left}" x2="{W - right}" y1="{yy:.1f}" y2="{yy:.1f}"/>'
        )
        parts.append(
            f'<text class="tick" x="{left - 8}" y="{yy + 4:.1f}" text-anchor="end">'
            f"{escape(fmt_value(t))}</text>"
        )
        t += ystep
    # X labels: at most ~12, always the first and last day.
    every = max(1, math.ceil(n / 12))
    for i, day in enumerate(days):
        if i % every and i != n - 1:
            continue
        cx = left + band * i + band / 2
        parts.append(
            f'<text class="tick" x="{cx:.1f}" y="{H - bottom + 18}" text-anchor="middle">'
            f"{day.strftime('%d %b')}</text>"
        )
    # Bars: stacked segments with a 2px surface gap, rounded only at the top.
    for i, day in enumerate(days):
        x = left + band * i + (band - bar_w) / 2
        acc = 0.0
        vals = grid[day]
        top_idx = max((k for k, v in enumerate(vals) if v > 0), default=-1)
        for k, v in enumerate(vals):
            if v <= 0:
                continue
            y0, y1 = y(acc), y(acc + v)
            acc += v
            h = max(y0 - y1, 0.5)
            label = f"{series[k]} · {day.isoformat()} · {fmt_value(v)}"
            rx = ' rx="3"' if k == top_idx and h > 4 else ""
            parts.append(
                f'<rect class="s{k + 1}" x="{x:.1f}" y="{y1:.1f}" width="{bar_w:.1f}" '
                f'height="{h:.1f}"{rx}><title>{escape(label)}</title></rect>'
            )

    svg = (
        f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{escape(axis_label)}">'
        + "".join(parts)
        + "</svg>"
    )

    legend = "".join(
        f'<li><span class="sw s{i + 1}"></span>{escape(name)}</li>' for i, name in enumerate(series)
    )

    agent_lines, total = aggregate(rows, ["agent"], prices)
    model_lines, _ = aggregate(rows, ["model"], prices)

    def table(lines, key_name: str) -> str:
        head = (
            f"<tr><th>{key_name}</th><th>sessions</th><th>input</th><th>output</th>"
            "<th>cache write</th><th>cache read</th><th>est. $</th></tr>"
        )
        body = []
        for ln in [*lines, total]:
            name = "Total" if ln is total else ln.key[0]
            cls = ' class="total"' if ln is total else ""
            body.append(
                f"<tr{cls}><td>{escape(name)}</td><td>{len(ln.sessions)}</td>"
                f"<td>{human(ln.input_tokens)}</td><td>{human(ln.output_tokens)}</td>"
                f"<td>{human(ln.cache_write_tokens)}</td><td>{human(ln.cache_read_tokens)}</td>"
                f"<td>{money(ln.est_cost_usd)}</td></tr>"
            )
        return f"<table>{head}{''.join(body)}</table>"

    day_rows = []
    for day in days:
        cells = "".join(f"<td>{escape(fmt_value(v))}</td>" for v in grid[day])
        day_rows.append(f"<tr><td>{day.isoformat()}</td>{cells}</tr>")
    day_table = (
        "<table><tr><th>day</th>"
        + "".join(f"<th>{escape(s)}</th>" for s in series)
        + "</tr>"
        + "".join(day_rows)
        + "</table>"
    )

    css_slots_light = "".join(f".s{i + 1}{{fill:{c};background:{c}}}" for i, c in enumerate(LIGHT))
    css_slots_dark = "".join(f".s{i + 1}{{fill:{c};background:{c}}}" for i, c in enumerate(DARK))

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<style>
:root{{--bg:#f9f9f9;--surface:#fff;--ink:#191919;--ink2:#666;--grid:#e7e7e7;--base:#c2c2c2;--ring:rgba(11,11,11,.1)}}
{css_slots_light}
@media (prefers-color-scheme: dark){{
:root{{--bg:#0b0b0b;--surface:#191919;--ink:#efefef;--ink2:#9c9c9c;--grid:#303030;--base:#474747;--ring:rgba(255,255,255,.1)}}
{css_slots_dark}
}}
body{{margin:0;background:var(--bg);color:var(--ink);
  font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}}
main{{max-width:880px;margin:0 auto;padding:24px 16px}}
h1{{font-size:20px;margin:0 0 4px}} h2{{font-size:15px;margin:28px 0 8px}}
.sub{{color:var(--ink2);margin:0 0 16px}}
.card{{background:var(--surface);border:1px solid var(--ring);border-radius:10px;padding:16px}}
.note{{color:var(--ink2);font-size:12px;margin-top:8px}}
svg{{width:100%;height:auto;display:block}}
svg rect{{stroke:var(--surface);stroke-width:2}} svg rect:hover{{opacity:.8}}
.grid{{stroke:var(--grid);stroke-width:1}} .base{{stroke:var(--base);stroke-width:1}}
.tick{{fill:var(--ink2);font-size:11px;font-variant-numeric:tabular-nums}}
ul.legend{{list-style:none;padding:0;margin:0 0 10px;display:flex;flex-wrap:wrap;
  gap:6px 16px;color:var(--ink2)}}
.sw{{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;vertical-align:-1px}}
.scroll{{overflow-x:auto}}
table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}
th,td{{text-align:right;padding:4px 8px;border-bottom:1px solid var(--grid);white-space:nowrap}}
th:first-child,td:first-child{{text-align:left}} th{{color:var(--ink2);font-weight:600}}
tr.total td{{font-weight:600;border-top:1px solid var(--base)}}
</style></head>
<body><main>
<h1>{escape(title)}</h1>
<p class="sub">{escape(iso(since))} to {escape(iso(until))} · {len(rows)} rows ·
estimated list-price total {money(total.est_cost_usd)}</p>
<div class="card">
<ul class="legend">{legend}</ul>
{svg}
<p class="note">{escape(axis_label)}. Hover a segment for its value.
Estimated cost uses API list prices (table as of {PRICES_AS_OF}, overridable in config);
usage on a subscription is not billed per token, so treat it as a common unit for comparison,
not a bill.</p>
</div>
<h2>By agent</h2><div class="card scroll">{table(agent_lines, "agent")}</div>
<h2>By model</h2><div class="card scroll">{table(model_lines, "model")}</div>
<h2>Daily values</h2><div class="card scroll">{day_table}</div>
<p class="note">Generated by agent-ledger. Only usage counts are read from sources;
no message content.</p>
</main></body></html>
"""
