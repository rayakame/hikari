#!/usr/bin/env python3
"""Generate publication-grade benchmark figures from Hikari E2E benchmark JSON.

Supports both 5-way comparisons (discord.py stdlib/speed vs. hikari stdlib/msgspec/Struct)
and 4-way hikari-only comparisons (stdlib, orjson, msgspec_attrs, msgspec_struct),
auto-detected from the input JSON.

Backends:
  - matplotlib (default when installed): headless Agg renderer writing 200-DPI PNGs
    on Linux, macOS, and Windows.
  - svg (zero-dependency fallback): standalone crisp SVG figures (with optional
    macOS AppKit rasterization when ``--format png`` is requested without matplotlib).
"""

from __future__ import annotations

import argparse
import dataclasses
import html
import json
import math
import pathlib
import shutil
import subprocess
import sys
import tempfile
import typing

# Classic Seaborn Deep scientific palette (paper white background, sharp edges)
BG = "#FFFFFF"
SPINE = "#222222"
GRID = "#E5E7EB"
TEXT = "#111111"
SUBTEXT = "#555555"
EDGE = "#262626"

SVG_FONT = "Helvetica Neue, Helvetica, Arial, sans-serif"


@dataclasses.dataclass(frozen=True)
class CodecSpec:
    """Display metadata and palette colors for a single benchmark variant."""

    key: str
    label: str
    solid: str
    light: str
    short: tuple[str, str]
    legend_width: float


@dataclasses.dataclass(frozen=True)
class PlotConfig:
    """Resolved variant ordering and baseline settings for a benchmark JSON file."""

    mode: str
    codecs: tuple[CodecSpec, ...]
    codec_by_key: dict[str, CodecSpec]
    baseline_key: str
    baseline_title: str
    baseline_axis_tag: str
    highlight_key: str

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(c.key for c in self.codecs)


KNOWN_CODECS: dict[str, CodecSpec] = {
    # 5-way comparison variants
    "dpy_stdlib": CodecSpec(
        key="dpy_stdlib",
        label="discord.py (stdlib)",
        solid="#7F7F7F",
        light="#D4D4D4",
        short=("discord.py", "(stdlib)"),
        legend_width=136.0,
    ),
    "dpy_speed": CodecSpec(
        key="dpy_speed",
        label="discord.py[speed] (orjson)",
        solid="#8172B3",
        light="#D3CCE6",
        short=("discord.py", "[speed]"),
        legend_width=176.0,
    ),
    "hikari_stdlib": CodecSpec(
        key="hikari_stdlib",
        label="hikari (stdlib + attrs)",
        solid="#4C72B0",
        light="#BDD0E7",
        short=("hikari", "(stdlib)"),
        legend_width=154.0,
    ),
    "hikari_msgspec": CodecSpec(
        key="hikari_msgspec",
        label="hikari (msgspec + attrs)",
        solid="#55A868",
        light="#C1E1C9",
        short=("hikari", "(msgspec)"),
        legend_width=166.0,
    ),
    "hikari_struct": CodecSpec(
        key="hikari_struct",
        label="hikari (msgspec + Struct)",
        solid="#DD8452",
        light="#F2D1B8",
        short=("hikari", "(Struct)"),
        legend_width=170.0,
    ),
    # 4-way hikari-only variants
    "stdlib": CodecSpec(
        key="stdlib",
        label="hikari (stdlib + attrs)",
        solid="#4C72B0",
        light="#BDD0E7",
        short=("hikari", "(stdlib)"),
        legend_width=154.0,
    ),
    "orjson": CodecSpec(
        key="orjson",
        label="hikari (orjson + attrs)",
        solid="#8172B3",
        light="#D3CCE6",
        short=("hikari", "(orjson)"),
        legend_width=154.0,
    ),
    "msgspec_attrs": CodecSpec(
        key="msgspec_attrs",
        label="hikari (msgspec + attrs)",
        solid="#55A868",
        light="#C1E1C9",
        short=("hikari", "(msgspec)"),
        legend_width=166.0,
    ),
    "msgspec_struct": CodecSpec(
        key="msgspec_struct",
        label="hikari (msgspec + Struct)",
        solid="#DD8452",
        light="#F2D1B8",
        short=("hikari", "(Struct)"),
        legend_width=170.0,
    ),
}

FALLBACK_PALETTE: tuple[tuple[str, str], ...] = (
    ("#4C72B0", "#BDD0E7"),
    ("#8172B3", "#D3CCE6"),
    ("#55A868", "#C1E1C9"),
    ("#DD8452", "#F2D1B8"),
    ("#C44E52", "#E8BFC1"),
    ("#937860", "#D9CEC5"),
)

CANONICAL_5WAY_ORDER = ("dpy_stdlib", "dpy_speed", "hikari_stdlib", "hikari_msgspec", "hikari_struct")

CANONICAL_4WAY_ORDER = ("stdlib", "orjson", "msgspec_attrs", "msgspec_struct")

FIG1_WORKFLOW_ORDER: tuple[tuple[str, str], ...] = (
    ("outbound_bulk_commands", "Outbound sync 20x slash commands"),
    ("guild_create_stateless", "GUILD_CREATE (stateless)"),
    ("outbound_rich_message", "Outbound rich message (Embed + UI)"),
    ("message_create", "MESSAGE_CREATE -> Message"),
    ("rest_fetch_100", "REST fetch_messages(100)"),
    ("interaction_create", "INTERACTION_CREATE (slash cmd)"),
    ("guild_create_full", "GUILD_CREATE (full cache, 1.5k objs)"),
)

FIG2_LEFT_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("outbound_rich_message", "Outbound", "Rich Message"),
    ("interaction_create", "Slash", "Interaction"),
    ("message_create", "MESSAGE_CREATE", "(guild msg)"),
    ("outbound_bulk_commands", "Outbound", "20x Commands"),
)

FIG2_RIGHT_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("guild_create_stateless", "GUILD_CREATE", "(stateless)"),
    ("rest_fetch_100", "REST fetch", "(100 msgs)"),
    ("guild_create_full", "GUILD_CREATE", "(full cache)"),
)

FIG3_LEFT_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("outbound_rich_message", "Outbound", "Rich Message"),
    ("interaction_create", "Slash", "Interaction"),
    ("message_create", "MESSAGE_CREATE", "(guild msg)"),
    ("outbound_bulk_commands", "Outbound", "20x Commands"),
)

FIG3_RIGHT_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("rest_fetch_100", "REST fetch", "(100 msgs)"),
    ("guild_create_stateless", "GUILD_CREATE", "(stateless)"),
    ("guild_create_full", "GUILD_CREATE", "(full cache)"),
)


def resolve_plot_config(data: dict[str, typing.Any]) -> PlotConfig:
    """Auto-detect 5-way vs. 4-way variant list and baseline from benchmark JSON."""
    raw_variants = data.get("variants")
    if isinstance(raw_variants, list) and raw_variants:
        present_keys = [str(k) for k in raw_variants]
    else:
        workflows = data.get("workflows", [])
        if not workflows:
            raise ValueError("Input JSON contains no 'workflows' entries.")
        present_keys = list(workflows[0].get("codecs", {}).keys())

    if not present_keys:
        raise ValueError("Input JSON contains no codec variants.")

    raw_mode = str(data.get("mode", "")).strip().lower().replace("-", "")
    if raw_mode in ("5way", "fiveway"):
        mode = "5way"
    elif raw_mode in ("4way", "fourway"):
        mode = "4way"
    elif "dpy_stdlib" in present_keys or "dpy_speed" in present_keys:
        mode = "5way"
    else:
        mode = "4way"

    # Preserve canonical ordering when variants were inferred from dict keys
    if not (isinstance(raw_variants, list) and raw_variants):
        canonical = CANONICAL_5WAY_ORDER if mode == "5way" else CANONICAL_4WAY_ORDER
        ordered = [k for k in canonical if k in present_keys]
        ordered.extend(k for k in present_keys if k not in ordered)
        present_keys = ordered

    codecs: list[CodecSpec] = []
    for idx, key in enumerate(present_keys):
        if key in KNOWN_CODECS:
            codecs.append(KNOWN_CODECS[key])
        else:
            solid, light = FALLBACK_PALETTE[idx % len(FALLBACK_PALETTE)]
            parts = key.split("_", 1)
            short = (parts[0], f"({parts[1]})") if len(parts) == 2 else (key, "")
            codecs.append(
                CodecSpec(
                    key=key,
                    label=key.replace("_", " "),
                    solid=solid,
                    light=light,
                    short=short,
                    legend_width=max(120.0, len(key) * 8.5 + 36.0),
                )
            )

    codec_by_key = {c.key: c for c in codecs}

    explicit_base = data.get("baseline_variant") or data.get("baseline")
    if isinstance(explicit_base, str) and explicit_base in codec_by_key:
        baseline_key = explicit_base
    elif "dpy_stdlib" in codec_by_key:
        baseline_key = "dpy_stdlib"
    elif "stdlib" in codec_by_key:
        baseline_key = "stdlib"
    elif "hikari_stdlib" in codec_by_key:
        baseline_key = "hikari_stdlib"
    else:
        baseline_key = codecs[0].key

    if baseline_key == "dpy_stdlib":
        baseline_title = "discord.py (stdlib json)"
        baseline_axis_tag = "discord.py stdlib"
    elif baseline_key in ("stdlib", "hikari_stdlib"):
        baseline_title = "hikari (stdlib json + attrs)"
        baseline_axis_tag = "hikari stdlib + attrs"
    else:
        baseline_title = codec_by_key[baseline_key].label
        baseline_axis_tag = codec_by_key[baseline_key].label

    if "hikari_struct" in codec_by_key:
        highlight_key = "hikari_struct"
    elif "msgspec_struct" in codec_by_key:
        highlight_key = "msgspec_struct"
    else:
        highlight_key = codecs[-1].key

    return PlotConfig(
        mode=mode,
        codecs=tuple(codecs),
        codec_by_key=codec_by_key,
        baseline_key=baseline_key,
        baseline_title=baseline_title,
        baseline_axis_tag=baseline_axis_tag,
        highlight_key=highlight_key,
    )


# =============================================================================
# SHARED NUMERICAL & FORMATTING HELPERS
# =============================================================================


def esc(s: str) -> str:
    return html.escape(s, quote=True)


def nice_axis(
    max_val: float,
    *,
    headroom: float = 1.16,
    min_intervals: int = 4,
    max_intervals: int = 7,
    multipliers: tuple[float, ...] = (1.0, 2.0, 2.5, 5.0),
) -> tuple[float, list[float], float]:
    """Compute a clean matplotlib-style (axis_max, ticks, step) for positive data."""
    raw_max = max(max_val * headroom, 1e-6)
    exp = math.floor(math.log10(raw_max))

    best: tuple[float, int, float, float] | None = None
    for e in (exp - 2, exp - 1, exp, exp + 1):
        mag = 10.0**e
        for mult in multipliers:
            step = mult * mag
            n_int = math.ceil(raw_max / step - 1e-9)
            if min_intervals <= n_int <= max_intervals:
                axis_max = n_int * step
                waste = axis_max / raw_max
                pref = 0 if mult in (1.0, 2.0, 5.0) else 1
                cand = (waste, pref, axis_max, step)
                if best is None or cand[:2] < best[:2]:
                    best = cand

    if best is None:
        rough = raw_max / max(min_intervals, 4)
        mag = 10.0 ** math.floor(math.log10(rough))
        step = mag
        for mult in (*multipliers, 10.0):
            if mult * mag >= rough - 1e-12:
                step = mult * mag
                break
        n_int = math.ceil(raw_max / step - 1e-9)
        axis_max = n_int * step
    else:
        _, _, axis_max, step = best
        n_int = int(round(axis_max / step))

    ticks = [round(i * step, 10) for i in range(n_int + 1)]
    return axis_max, ticks, step


def fmt_tick(val: float, step: float, *, force_float: bool = False) -> str:
    if abs(val) < 1e-9:
        return "0.0" if force_float else "0"
    if not force_float and abs(step - round(step)) < 1e-6 and abs(val - round(val)) < 1e-6:
        return f"{int(round(val))}"
    if step < 0.1:
        return f"{val:.2f}"
    return f"{val:.1f}"


def fmt_k_tick(val: float) -> str:
    if abs(val) < 1e-9:
        return "0"
    if val >= 1000.0:
        k_val = val / 1000.0
        return f"{int(round(k_val))}k" if abs(k_val - round(k_val)) < 1e-6 else f"{k_val:.1f}k"
    return f"{int(round(val))}"


def fmt_compact_val(val: float, *, is_ms: bool = False) -> str:
    """Format bar annotation compactly so adjacent bars never collide."""
    if 0.0 < val < 0.005:
        return "<0.01"
    if val >= 10000.0:
        return f"{val / 1000.0:.1f}k"
    if is_ms:
        if val >= 100.0:
            return f"{val:.0f}"
        if val >= 10.0:
            return f"{val:.1f}"
        return f"{val:.2f}"
    if val >= 100.0:
        return f"{val:.0f}"
    if val < 1.0:
        return f"{val:.2f}"
    return f"{val:.1f}"


def fmt_speedup(val: float) -> str:
    if val >= 100.0:
        return f"{val:.0f}x"
    if val >= 10.0:
        return f"{val:.1f}x"
    return f"{val:.2f}x"


def build_env_subtitle(data: dict[str, typing.Any], cfg: PlotConfig) -> str:
    env = data.get("environment", {})
    pkgs = env.get("packages", {})
    parts: list[str] = []

    py_ver = env.get("python")
    if py_ver:
        parts.append(f"Python {py_ver}")

    cpu = env.get("cpu")
    machine = env.get("machine")
    if cpu and machine:
        parts.append(f"{cpu} ({machine})")
    elif cpu:
        parts.append(str(cpu))

    dpy_ver = pkgs.get("discord_py")
    hik_ver = pkgs.get("hikari")
    msgspec_ver = pkgs.get("msgspec")
    if cfg.mode == "5way" and dpy_ver and hik_ver:
        parts.append(f"discord.py {dpy_ver} vs. hikari {hik_ver}")
    elif hik_ver and msgspec_ver:
        parts.append(f"hikari {hik_ver} · msgspec {msgspec_ver}")
    elif hik_ver:
        parts.append(f"hikari {hik_ver}")

    rounds = env.get("rounds")
    if rounds is not None:
        parts.append(f"Median of {rounds} interleaved batches (error bars: IQR)")
    else:
        parts.append("Median of interleaved batches (error bars: IQR)")

    return " · ".join(parts)


def prepare_fig1_series(
    data: dict[str, typing.Any], cfg: PlotConfig
) -> tuple[
    list[tuple[str, str, dict[str, tuple[float, float, float]]]],
    dict[str, tuple[float, float, float]],
    bool,
    float,
    float,
    list[float],
    float,
]:
    """Compute per-workflow relative throughput, geometric mean, and dynamic x-axis."""
    wf_by_id = {x["id"]: x for x in data["workflows"]}
    summary = data.get("summary", {})
    base_key = cfg.baseline_key

    order = [(wid, lbl) for wid, lbl in FIG1_WORKFLOW_ORDER if wid in wf_by_id]
    seen = {wid for wid, _ in order}
    for wf in data["workflows"]:
        if wf["id"] not in seen:
            order.append((wf["id"], wf.get("label", wf["id"])))

    row_data: list[tuple[str, str, dict[str, tuple[float, float, float]]]] = []
    for wid, lbl in order:
        wf = wf_by_id[wid]
        base_p50 = float(wf["codecs"][base_key]["p50_us"])
        speedups = wf.get("speedups", {})
        vals: dict[str, tuple[float, float, float]] = {}
        for ck in cfg.keys:
            c = wf["codecs"][ck]
            skey = f"{ck}_vs_{base_key}"
            med = float(speedups[skey]) if skey in speedups else (base_p50 / float(c["p50_us"]))
            lo = base_p50 / float(c["p75_us"])
            hi = base_p50 / float(c["p25_us"])
            vals[ck] = (med, lo, hi)
        row_data.append((wid, lbl, vals))

    geo_vals: dict[str, tuple[float, float, float]] = {base_key: (1.0, 1.0, 1.0)}
    for ck in cfg.keys:
        if ck == base_key:
            continue
        skey = f"e2e_geomean_{ck}_vs_{base_key}"
        if skey in summary:
            g = float(summary[skey])
        else:
            prod = 1.0
            for _, _, vals in row_data:
                prod *= max(vals[ck][0], 1e-12)
            g = prod ** (1.0 / len(row_data))
        geo_vals[ck] = (g, g, g)

    # Detect extreme single-workflow outlier (> 2.0x second-highest workflow max)
    wf_maxes = sorted((max(vals[ck][0] for ck in cfg.keys) for _, _, vals in row_data), reverse=True)
    has_outlier = len(wf_maxes) >= 2 and wf_maxes[0] > 2.0 * wf_maxes[1]
    outlier_thresh = 2.0 * wf_maxes[1] if has_outlier else float("inf")

    if has_outlier:
        non_outlier_max = 1.0
        for _, _, vals in row_data:
            for ck in cfg.keys:
                med, _, hi = vals[ck]
                if med <= outlier_thresh:
                    non_outlier_max = max(non_outlier_max, med, hi)
        for ck in cfg.keys:
            med, _, hi = geo_vals[ck]
            if med <= outlier_thresh:
                non_outlier_max = max(non_outlier_max, med, hi)

        raw_max = max(non_outlier_max * 1.18, 1.5)
        if raw_max <= 7.0:
            x_step = 1.0
            x_max = float(max(2, math.ceil(raw_max)))
        elif raw_max <= 14.0:
            x_step = 2.0
            x_max = float(math.ceil(raw_max / 2.0) * 2)
        else:
            x_max, _, x_step = nice_axis(non_outlier_max, headroom=1.18, multipliers=(1.0, 2.0, 5.0))
    else:
        all_max = 1.0
        for _, _, vals in row_data:
            for ck in cfg.keys:
                med, _, hi = vals[ck]
                all_max = max(all_max, med, hi)
        for ck in cfg.keys:
            med, _, hi = geo_vals[ck]
            all_max = max(all_max, med, hi)

        raw_max = max(all_max * 1.18, 1.5)
        if raw_max <= 3.5:
            x_step = 0.5
            x_max = math.ceil(raw_max / 0.5) * 0.5
        elif raw_max <= 7.0:
            x_step = 1.0
            x_max = float(math.ceil(raw_max))
        elif raw_max <= 14.0:
            x_step = 2.0
            x_max = float(math.ceil(raw_max / 2.0) * 2)
        else:
            x_max, _, x_step = nice_axis(all_max, headroom=1.18, multipliers=(1.0, 2.0, 5.0))

    x_ticks = [round(i * x_step, 10) for i in range(int(round(x_max / x_step)) + 1)]
    return row_data, geo_vals, has_outlier, outlier_thresh, x_max, x_ticks, x_step


def _filter_items(
    items: tuple[tuple[str, str, str], ...], wf_by_id: dict[str, typing.Any]
) -> list[tuple[str, str, str]]:
    return [it for it in items if it[0] in wf_by_id]


# =============================================================================
# BACKEND 1: MATPLOTLIB (HEADLESS AGG -> 200-DPI PNG, LINUX / MACOS / WINDOWS)
# =============================================================================


def _mpl_rc_params() -> dict[str, typing.Any]:
    return {
        "figure.facecolor": BG,
        "axes.facecolor": BG,
        "savefig.facecolor": BG,
        "savefig.edgecolor": BG,
        "font.family": "sans-serif",
        "font.sans-serif": ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"],
        "axes.edgecolor": SPINE,
        "axes.linewidth": 1.1,
        "text.color": TEXT,
        "axes.labelcolor": TEXT,
        "xtick.color": SPINE,
        "ytick.color": SPINE,
        "xtick.labelcolor": TEXT,
        "ytick.labelcolor": TEXT,
        "xtick.direction": "out",
        "ytick.direction": "out",
        "xtick.major.size": 4.5,
        "ytick.major.size": 4.5,
        "xtick.major.width": 1.1,
        "ytick.major.width": 1.1,
    }


def _mpl_style_axes(ax: typing.Any, *, grid_axis: str = "y") -> None:
    ax.set_facecolor(BG)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color(SPINE)
    ax.spines["bottom"].set_color(SPINE)
    ax.spines["left"].set_linewidth(1.1)
    ax.spines["bottom"].set_linewidth(1.1)
    ax.tick_params(axis="both", which="both", top=False, right=False, direction="out", length=4.5, width=1.1)
    ax.set_axisbelow(True)
    ax.grid(True, axis=grid_axis, color=GRID, linewidth=0.85, linestyle="-")


def _mpl_draw_broken_hbar(ax: typing.Any, x_max: float, y_center: float, bar_h: float, fill: str, label: str) -> None:
    """Draw a horizontal off-scale bar with a crisp diagonal // break near x_max."""
    import matplotlib.patches as mpatches

    ax.barh(y_center, x_max, height=bar_h, color=fill, edgecolor=EDGE, linewidth=0.65, zorder=3)

    # Convert point offsets to data x-units so the diagonal // break stays visually
    # crisp regardless of x_max or axis aspect ratio.
    fig = ax.figure
    half_h = bar_h * 0.62
    x0, x1 = ax.get_xlim()
    pos = ax.get_position()
    ax_width_pt = fig.get_figwidth() * 72.0 * pos.width
    data_per_pt = (x1 - x0) / max(ax_width_pt, 1.0)

    cx = x_max - 18.0 * data_per_pt
    gap = 4.2 * data_per_pt
    slant = 3.2 * data_per_pt
    y_top = y_center - half_h
    y_bot = y_center + half_h

    p1 = (cx - gap / 2 - slant / 2, y_bot)
    p2 = (cx - gap / 2 + slant / 2, y_top)
    p3 = (cx + gap / 2 + slant / 2, y_top)
    p4 = (cx + gap / 2 - slant / 2, y_bot)

    poly = mpatches.Polygon([p1, p2, p3, p4], closed=True, facecolor=BG, edgecolor="none", zorder=5)
    ax.add_patch(poly)
    ax.plot([p1[0], p2[0]], [p1[1], p2[1]], color=EDGE, linewidth=1.15, solid_capstyle="round", zorder=6)
    ax.plot([p4[0], p3[0]], [p4[1], p3[1]], color=EDGE, linewidth=1.15, solid_capstyle="round", zorder=6)

    ax.annotate(
        label,
        xy=(x_max, y_center),
        xytext=(6.0, 0.0),
        textcoords="offset points",
        va="center",
        ha="left",
        fontsize=8.2,
        fontweight="bold",
        color=TEXT,
        clip_on=False,
        zorder=6,
    )


def _mpl_fig1(data: dict[str, typing.Any], cfg: PlotConfig, out_path: pathlib.Path) -> None:
    import matplotlib.patches as mpatches
    import matplotlib.pyplot as plt

    row_data, geo_vals, has_outlier, outlier_thresh, x_max, x_ticks, x_step = prepare_fig1_series(data, cfg)
    n_codecs = len(cfg.codecs)
    n_wf = len(row_data)

    fig, ax = plt.subplots(figsize=(10.4, 7.6), dpi=200)
    right_margin = 0.845 if has_outlier else 0.955
    fig.subplots_adjust(left=0.275, right=right_margin, top=0.84, bottom=0.095)

    # Row centers (y inverted so index 0 is top, Geometric Mean is bottom with extra gap)
    wf_ys = [float(i) for i in range(n_wf)]
    sep_y = n_wf - 0.36
    geo_y = n_wf + 0.28

    group_span = 0.78
    bar_h = group_span / n_codecs * 0.86
    bar_step = group_span / n_codecs

    all_rows: list[tuple[float, str, dict[str, tuple[float, float, float]], bool]] = [
        (y, lbl, vals, False) for y, (_, lbl, vals) in zip(wf_ys, row_data)
    ]
    all_rows.append((geo_y, f"Geometric Mean ({n_wf} workflows)", geo_vals, True))

    _mpl_style_axes(ax, grid_axis="x")
    ax.set_xlim(0.0, x_max)
    ax.set_ylim(geo_y + 0.56, -0.56)

    # 1.0x reference line
    if 1.0 <= x_max:
        ax.axvline(1.0, color="#555555", linestyle="--", linewidth=1.1, zorder=2)

    # Separator before Geometric Mean
    ax.axhline(sep_y, color="#999999", linestyle=(0, (3, 3)), linewidth=1.0, zorder=2)

    for ry, _lbl, vals, is_geo in all_rows:
        y0 = ry - (n_codecs - 1) * bar_step / 2.0
        for bi, spec in enumerate(cfg.codecs):
            val, lo, hi = vals[spec.key]
            by = y0 + bi * bar_step
            is_off = has_outlier and val > outlier_thresh
            if is_off:
                _mpl_draw_broken_hbar(ax, x_max, by, bar_h, spec.solid, f"{fmt_speedup(val)} (off-scale)")
                continue

            clipped_val = min(val, x_max)
            ax.barh(by, clipped_val, height=bar_h, color=spec.solid, edgecolor=EDGE, linewidth=0.65, zorder=3)

            anchor_x = clipped_val
            if hi - lo > 0.004:
                err_lo = max(0.0, val - lo)
                err_hi = max(0.0, min(hi, x_max) - val)
                ax.errorbar(
                    clipped_val,
                    by,
                    xerr=[[err_lo], [err_hi]],
                    fmt="none",
                    ecolor=TEXT,
                    elinewidth=1.0,
                    capsize=3,
                    capthick=1.0,
                    zorder=4,
                )
                anchor_x = min(hi, x_max)

            if spec.key != cfg.baseline_key:
                is_bold = spec.key == cfg.highlight_key and is_geo
                ax.annotate(
                    fmt_speedup(val),
                    xy=(anchor_x, by),
                    xytext=(4.5, 0.0),
                    textcoords="offset points",
                    va="center",
                    ha="left",
                    fontsize=8.1,
                    fontweight="bold" if is_bold else "normal",
                    color=TEXT,
                    clip_on=False,
                    zorder=5,
                )

    force_float_x = x_max < 10.0
    ax.set_xticks(x_ticks)
    ax.set_xticklabels([f"{fmt_tick(t, x_step, force_float=force_float_x)}x" for t in x_ticks], fontsize=9.5)

    yticks = [ry for ry, *_ in all_rows]
    ylabels = [lbl for _, lbl, *_ in all_rows]
    ax.set_yticks(yticks)
    ax.set_yticklabels(ylabels, fontsize=9.6)
    ax.get_yticklabels()[-1].set_fontweight("bold")

    ax.set_xlabel(
        f"Relative End-to-End Throughput ({cfg.baseline_axis_tag} = 1.0x, higher is better)",
        fontsize=10.5,
        fontweight="bold",
        labelpad=9,
    )

    fig.text(
        0.035,
        0.955,
        f"End-to-End Throughput Relative to {cfg.baseline_title}",
        fontsize=13.5,
        fontweight="bold",
        color=TEXT,
        ha="left",
        va="top",
    )
    fig.text(0.035, 0.922, build_env_subtitle(data, cfg), fontsize=9.3, color=SUBTEXT, ha="left", va="top")

    handles = [
        mpatches.Patch(facecolor=spec.solid, edgecolor=EDGE, linewidth=0.65, label=spec.label) for spec in cfg.codecs
    ]
    fig.legend(
        handles=handles,
        loc="upper center",
        bbox_to_anchor=(0.52, 0.892),
        ncol=len(handles),
        frameon=True,
        facecolor=BG,
        edgecolor="#CCCCCC",
        framealpha=0.96,
        fontsize=8.6,
        handlelength=1.1,
        handleheight=0.85,
        columnspacing=1.15,
        borderpad=0.45,
    )

    fig.savefig(out_path, dpi=200, facecolor=BG)
    plt.close(fig)


def _mpl_fig2(data: dict[str, typing.Any], cfg: PlotConfig, out_path: pathlib.Path) -> None:
    import matplotlib.patches as mpatches
    import matplotlib.pyplot as plt

    env = data.get("environment", {})
    rounds = env.get("rounds", 40)
    wf_by_id = {x["id"]: x for x in data["workflows"]}

    left_items = _filter_items(FIG2_LEFT_ITEMS, wf_by_id)
    right_items = _filter_items(FIG2_RIGHT_ITEMS, wf_by_id)
    n_codecs = len(cfg.codecs)

    fig, (ax_l, ax_r) = plt.subplots(
        1,
        2,
        figsize=(12.0, 5.9),
        dpi=200,
        gridspec_kw={"width_ratios": [max(len(left_items), 1) * 1.05, max(len(right_items), 1) * 1.05]},
    )
    fig.subplots_adjust(left=0.068, right=0.978, top=0.76, bottom=0.13, wspace=0.17)

    def draw_panel(
        ax: typing.Any, title: str, y_label: str, scale_div: float, items: list[tuple[str, str, str]]
    ) -> None:
        is_ms = scale_div > 1.0
        _mpl_style_axes(ax, grid_axis="y")
        if not items:
            ax.set_title(title, fontsize=10.8, fontweight="bold", pad=10)
            return

        max_v = 0.0
        for wid, _, _ in items:
            wf = wf_by_id[wid]
            for ck in cfg.keys:
                bd = wf.get("breakdown", {}).get(ck, {})
                tot = float(bd.get("total_p50_us", wf["codecs"][ck]["p50_us"])) / scale_div
                p75 = float(wf["codecs"][ck]["p75_us"]) / scale_div
                max_v = max(max_v, tot, p75)

        y_max, y_ticks, y_step = nice_axis(max_v, headroom=1.18, min_intervals=4, max_intervals=6)
        ax.set_ylim(0.0, y_max)
        ax.set_yticks(y_ticks)
        ax.set_yticklabels([fmt_tick(tv, y_step, force_float=is_ms) for tv in y_ticks], fontsize=9.2)

        group_span = 0.80
        bar_step = group_span / n_codecs
        bar_w = bar_step * 0.88

        for gi, (wid, l1, l2) in enumerate(items):
            wf = wf_by_id[wid]
            x0 = gi - (n_codecs - 1) * bar_step / 2.0
            for bi, spec in enumerate(cfg.codecs):
                bd = wf.get("breakdown", {}).get(spec.key, {})
                c = wf["codecs"][spec.key]
                tot = max(0.0, float(bd.get("total_p50_us", c["p50_us"])) / scale_div)
                jpart = min(tot, max(0.0, float(bd.get("json_p50_us", tot)) / scale_div))
                mpart = max(0.0, tot - jpart)
                p25 = max(0.0, float(c["p25_us"]) / scale_div)
                p75 = max(0.0, float(c["p75_us"]) / scale_div)

                bx = x0 + bi * bar_step
                if jpart > 0:
                    ax.bar(bx, jpart, width=bar_w, color=spec.solid, edgecolor=EDGE, linewidth=0.65, zorder=3)
                if mpart > 0:
                    ax.bar(
                        bx, mpart, bottom=jpart, width=bar_w, color=spec.light, edgecolor=EDGE, linewidth=0.65, zorder=3
                    )

                if p75 - p25 > y_max * 0.003:
                    ax.errorbar(
                        bx,
                        tot,
                        yerr=[[max(0.0, tot - p25)], [max(0.0, p75 - tot)]],
                        fmt="none",
                        ecolor=TEXT,
                        elinewidth=0.95,
                        capsize=3,
                        capthick=0.95,
                        zorder=4,
                    )

                top_y = max(tot, p75)
                ax.annotate(
                    fmt_compact_val(tot, is_ms=is_ms),
                    xy=(bx, top_y),
                    xytext=(0.0, 3.5),
                    textcoords="offset points",
                    ha="center",
                    va="bottom",
                    fontsize=6.9,
                    color=TEXT,
                    zorder=5,
                )

        ax.set_xlim(-0.55, len(items) - 0.45)
        ax.set_xticks(range(len(items)))
        ax.set_xticklabels([f"{l1}\n{l2}" if l2 else l1 for _, l1, l2 in items], fontsize=9.3)
        ax.set_title(title, fontsize=10.8, fontweight="bold", pad=10)
        ax.set_ylabel(y_label, fontsize=9.8, fontweight="bold", labelpad=7)

    draw_panel(
        ax_l, "(a) Single-Event & Outbound Workloads (us)", "Median Latency (us, lower is better)", 1.0, left_items
    )
    draw_panel(
        ax_r, "(b) Bulk REST & Guild Deserialization (ms)", "Median Latency (ms, lower is better)", 1000.0, right_items
    )

    fig.text(
        0.032,
        0.958,
        "End-to-End Latency Decomposition: JSON / C Decode vs. Python / Model Build",
        fontsize=13.5,
        fontweight="bold",
        color=TEXT,
        ha="left",
        va="top",
    )
    fig.text(
        0.032,
        0.914,
        f"Median latency (p50) split into JSON / C decode (solid lower) and Python / model build (light upper) · Error bars: IQR ({rounds} batches)",
        fontsize=9.3,
        color=SUBTEXT,
        ha="left",
        va="top",
    )

    handles = [
        mpatches.Patch(facecolor=spec.solid, edgecolor=EDGE, linewidth=0.65, label=spec.label) for spec in cfg.codecs
    ] + [mpatches.Patch(facecolor="#E6E6E6", edgecolor=EDGE, linewidth=0.65, label="Python / model build (upper)")]
    fig.legend(
        handles=handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.875),
        ncol=len(handles),
        frameon=True,
        facecolor=BG,
        edgecolor="#CCCCCC",
        framealpha=0.96,
        fontsize=8.3,
        handlelength=1.05,
        handleheight=0.85,
        columnspacing=1.0,
        borderpad=0.45,
    )

    fig.savefig(out_path, dpi=200, facecolor=BG)
    plt.close(fig)


def _mpl_fig3(data: dict[str, typing.Any], cfg: PlotConfig, out_path: pathlib.Path) -> None:
    import matplotlib.patches as mpatches
    import matplotlib.pyplot as plt

    wf_by_id = {x["id"]: x for x in data["workflows"]}
    left_items = _filter_items(FIG3_LEFT_ITEMS, wf_by_id)
    right_items = _filter_items(FIG3_RIGHT_ITEMS, wf_by_id)
    n_codecs = len(cfg.codecs)

    fig, (ax_l, ax_r) = plt.subplots(
        1,
        2,
        figsize=(12.0, 5.9),
        dpi=200,
        gridspec_kw={"width_ratios": [max(len(left_items), 1) * 1.05, max(len(right_items), 1) * 1.05]},
    )
    fig.subplots_adjust(left=0.068, right=0.978, top=0.76, bottom=0.13, wspace=0.17)

    def draw_panel(
        ax: typing.Any, title: str, y_label: str, scale_div: float, items: list[tuple[str, str, str]]
    ) -> None:
        is_mib = scale_div > 1.0
        _mpl_style_axes(ax, grid_axis="y")
        if not items:
            ax.set_title(title, fontsize=10.8, fontweight="bold", pad=10)
            return

        max_v = 0.0
        for wid, _, _ in items:
            mem = wf_by_id[wid]["memory"]["codecs"]
            for ck in cfg.keys:
                max_v = max(max_v, float(mem[ck]["peak_kib"]) / scale_div)

        y_max, y_ticks, y_step = nice_axis(max_v, headroom=1.16, min_intervals=4, max_intervals=6)
        ax.set_ylim(0.0, y_max)
        ax.set_yticks(y_ticks)
        ax.set_yticklabels([fmt_tick(tv, y_step) for tv in y_ticks], fontsize=9.2)

        group_span = 0.80
        bar_step = group_span / n_codecs
        bar_w = bar_step * 0.88

        for gi, (wid, l1, l2) in enumerate(items):
            mem = wf_by_id[wid]["memory"]["codecs"]
            x0 = gi - (n_codecs - 1) * bar_step / 2.0
            for bi, spec in enumerate(cfg.codecs):
                peak = max(0.0, float(mem[spec.key]["peak_kib"]) / scale_div)
                ret = min(peak, max(0.0, float(mem[spec.key]["retained_kib"]) / scale_div))
                trans = max(0.0, peak - ret)

                bx = x0 + bi * bar_step
                if ret > 0:
                    ax.bar(bx, ret, width=bar_w, color=spec.solid, edgecolor=EDGE, linewidth=0.65, zorder=3)
                if trans > 0:
                    ax.bar(
                        bx, trans, bottom=ret, width=bar_w, color=spec.light, edgecolor=EDGE, linewidth=0.65, zorder=3
                    )

                ax.annotate(
                    fmt_compact_val(peak, is_ms=is_mib),
                    xy=(bx, peak),
                    xytext=(0.0, 3.5),
                    textcoords="offset points",
                    ha="center",
                    va="bottom",
                    fontsize=6.9,
                    color=TEXT,
                    zorder=5,
                )

        ax.set_xlim(-0.55, len(items) - 0.45)
        ax.set_xticks(range(len(items)))
        ax.set_xticklabels([f"{l1}\n{l2}" if l2 else l1 for _, l1, l2 in items], fontsize=9.3)
        ax.set_title(title, fontsize=10.8, fontweight="bold", pad=10)
        ax.set_ylabel(y_label, fontsize=9.8, fontweight="bold", labelpad=7)

    draw_panel(
        ax_l,
        "(a) Single-Event & Outbound Workloads (KiB)",
        "Peak Allocated Heap (KiB, lower is better)",
        1.0,
        left_items,
    )
    draw_panel(
        ax_r,
        "(b) Bulk REST & Guild Deserialization (MiB)",
        "Peak Allocated Heap (MiB, lower is better)",
        1024.0,
        right_items,
    )

    fig.text(
        0.032,
        0.958,
        "End-to-End Python Heap Memory Allocation (tracemalloc)",
        fontsize=13.5,
        fontweight="bold",
        color=TEXT,
        ha="left",
        va="top",
    )
    fig.text(
        0.032,
        0.914,
        "Total bar height = peak traced heap during E2E call (solid lower = retained live object, light upper = transient parser spike · median of 5 runs)",
        fontsize=9.3,
        color=SUBTEXT,
        ha="left",
        va="top",
    )

    handles = [
        mpatches.Patch(facecolor=spec.solid, edgecolor=EDGE, linewidth=0.65, label=spec.label) for spec in cfg.codecs
    ] + [mpatches.Patch(facecolor="#E6E6E6", edgecolor=EDGE, linewidth=0.65, label="Transient parser spike (upper)")]
    fig.legend(
        handles=handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.875),
        ncol=len(handles),
        frameon=True,
        facecolor=BG,
        edgecolor="#CCCCCC",
        framealpha=0.96,
        fontsize=8.3,
        handlelength=1.05,
        handleheight=0.85,
        columnspacing=1.0,
        borderpad=0.45,
    )

    fig.savefig(out_path, dpi=200, facecolor=BG)
    plt.close(fig)


def _mpl_fig4(data: dict[str, typing.Any], cfg: PlotConfig, out_path: pathlib.Path) -> None:
    import matplotlib.patches as mpatches
    import matplotlib.pyplot as plt

    wf_by_id = {x["id"]: x for x in data["workflows"]}
    stream = data["sustained_stream_10k"]["codecs"]
    bad_req = data["interaction_400_reject"]["codecs"]

    msg_c = wf_by_id["message_create"]["codecs"]
    int_c = wf_by_id["interaction_create"]["codecs"]
    groups = [
        ("MSG_CREATE", "(p50)", {k: float(msg_c[k]["p50_us"]) for k in cfg.keys}),
        ("MSG_CREATE", "(p99)", {k: float(msg_c[k]["p99_us"]) for k in cfg.keys}),
        ("Interaction", "(p50)", {k: float(int_c[k]["p50_us"]) for k in cfg.keys}),
        ("Interaction", "(p99)", {k: float(int_c[k]["p99_us"]) for k in cfg.keys}),
        ("HTTP 400", "Reject (p50)", {k: float(bad_req[k]["p50_us"]) for k in cfg.keys}),
    ]
    n_codecs = len(cfg.codecs)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.2, 5.8), dpi=200, gridspec_kw={"width_ratios": [3.5, 5.7]})
    fig.subplots_adjust(left=0.068, right=0.982, top=0.755, bottom=0.155, wspace=0.16)

    # --- Subplot (a): Sustained 10k Mixed Stream ---
    _mpl_style_axes(ax1, grid_axis="y")
    max_ops = max(float(stream[ck]["events_per_sec"]) for ck in cfg.keys)
    y1_max, y1_ticks, _ = nice_axis(
        max_ops, headroom=1.16, min_intervals=4, max_intervals=7, multipliers=(1.0, 2.0, 2.5, 5.0)
    )
    ax1.set_ylim(0.0, y1_max)
    ax1.set_yticks(y1_ticks)
    ax1.set_yticklabels([fmt_k_tick(tv) for tv in y1_ticks], fontsize=9.2)

    x_labels_1: list[str] = []
    for i, spec in enumerate(cfg.codecs):
        ops = float(stream[spec.key]["events_per_sec"])
        wall_ms = float(stream[spec.key]["wall_ms"])
        ax1.bar(i, ops, width=0.58, color=spec.solid, edgecolor=EDGE, linewidth=0.65, zorder=3)
        ax1.annotate(
            f"{int(round(ops)):,}",
            xy=(i, ops),
            xytext=(0.0, 3.5),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=8.3,
            fontweight="bold",
            color=TEXT,
            zorder=5,
        )
        w_str = f"({wall_ms:.1f} ms)" if wall_ms < 50.0 else f"({wall_ms:.0f} ms)"
        s1, s2 = spec.short
        x_labels_1.append(f"{s1}\n{s2}\n{w_str}" if s2 else f"{s1}\n{w_str}")

    total_events = int(stream[cfg.baseline_key].get("total_events", 10_000))
    events_k = f"{total_events // 1000}k" if total_events >= 1000 and total_events % 1000 == 0 else f"{total_events:,}"

    ax1.set_xlim(-0.55, n_codecs - 0.45)
    ax1.set_xticks(range(n_codecs))
    ax1.set_xticklabels(x_labels_1, fontsize=8.4)
    ax1.set_title(f"(a) Sustained Mixed E2E Stream ({events_k} ops, GC On)", fontsize=10.6, fontweight="bold", pad=10)
    ax1.set_ylabel("Throughput (ops / sec, higher is better)", fontsize=9.6, fontweight="bold", labelpad=7)

    # --- Subplot (b): Tail Latency (p50 vs p99) & HTTP 400 Reject ---
    _mpl_style_axes(ax2, grid_axis="y")
    max_lat = max(v for _, _, vals in groups for v in vals.values())
    y2_max, y2_ticks, y2_step = nice_axis(max_lat, headroom=1.18, min_intervals=4, max_intervals=6)
    ax2.set_ylim(0.0, y2_max)
    ax2.set_yticks(y2_ticks)
    ax2.set_yticklabels([fmt_tick(tv, y2_step) for tv in y2_ticks], fontsize=9.2)

    group_span = 0.80
    bar_step = group_span / n_codecs
    bar_w = bar_step * 0.88

    for gi, (_l1, _l2, vals) in enumerate(groups):
        x0 = gi - (n_codecs - 1) * bar_step / 2.0
        for bi, spec in enumerate(cfg.codecs):
            v = max(0.0, vals[spec.key])
            bx = x0 + bi * bar_step
            ax2.bar(bx, v, width=bar_w, color=spec.solid, edgecolor=EDGE, linewidth=0.65, zorder=3)
            ax2.annotate(
                fmt_compact_val(v, is_ms=False),
                xy=(bx, v),
                xytext=(0.0, 3.0),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=6.8,
                color=TEXT,
                zorder=5,
            )

    ax2.set_xlim(-0.55, len(groups) - 0.45)
    ax2.set_xticks(range(len(groups)))
    ax2.set_xticklabels([f"{l1}\n{l2}" if l2 else l1 for l1, l2, _ in groups], fontsize=9.0)
    ax2.set_title("(b) Tail Latency (p50 vs. p99) & Malformed JSON Reject", fontsize=10.6, fontweight="bold", pad=10)
    ax2.set_ylabel("Latency (us, lower is better)", fontsize=9.6, fontweight="bold", labelpad=7)

    fig.text(
        0.032,
        0.958,
        "Sustained Mixed-Workload Throughput (GC Enabled) & Tail Latency",
        fontsize=13.5,
        fontweight="bold",
        color=TEXT,
        ha="left",
        va="top",
    )
    fig.text(
        0.032,
        0.914,
        f"Left: {total_events:,} continuous E2E bot ops (70% MESSAGE_CREATE, 20% Slash Interaction, 10% Rich Reply) · Right: p50 vs. p99 latency & HTTP 400 reject",
        fontsize=9.2,
        color=SUBTEXT,
        ha="left",
        va="top",
    )

    handles = [
        mpatches.Patch(facecolor=spec.solid, edgecolor=EDGE, linewidth=0.65, label=spec.label) for spec in cfg.codecs
    ]
    fig.legend(
        handles=handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.873),
        ncol=len(handles),
        frameon=True,
        facecolor=BG,
        edgecolor="#CCCCCC",
        framealpha=0.96,
        fontsize=8.5,
        handlelength=1.1,
        handleheight=0.85,
        columnspacing=1.15,
        borderpad=0.45,
    )

    fig.savefig(out_path, dpi=200, facecolor=BG)
    plt.close(fig)


def render_with_matplotlib(data: dict[str, typing.Any], outdir: pathlib.Path) -> list[pathlib.Path]:
    """Render all 4 publication-grade 200-DPI PNG figures using headless matplotlib."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    cfg = resolve_plot_config(data)
    outdir.mkdir(parents=True, exist_ok=True)

    written: list[pathlib.Path] = []
    with plt.rc_context(_mpl_rc_params()):
        tasks: list[tuple[str, typing.Callable[[dict[str, typing.Any], PlotConfig, pathlib.Path], None]]] = [
            ("fig1_e2e_relative_throughput.png", _mpl_fig1),
            ("fig2_e2e_latency_breakdown.png", _mpl_fig2),
            ("fig3_e2e_memory_allocation.png", _mpl_fig3),
        ]
        if "sustained_stream_10k" in data and "interaction_400_reject" in data:
            tasks.append(("fig4_sustained_stream_and_tail.png", _mpl_fig4))

        for filename, builder in tasks:
            out_path = outdir / filename
            builder(data, cfg, out_path)
            written.append(out_path)

    return written


# =============================================================================
# BACKEND 2: ZERO-DEPENDENCY STANDALONE SVG (+ OPTIONAL MACOS APPKIT PNG)
# =============================================================================


def _svg_legend_box(
    add: typing.Callable[[str], None],
    x: float,
    y: float,
    items: list[tuple[str, str]],
    *,
    width: float = 192.0,
    row_h: float = 19.0,
    horizontal: bool = False,
    widths: list[float] | None = None,
    font_size: float = 10.8,
) -> None:
    if horizontal:
        pad_x = 12.0
        col_widths = widths if widths is not None else [width] * len(items)
        total_w = pad_x * 2 + sum(col_widths)
        h = 27.0
        add(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{total_w:.1f}" height="{h:.1f}" rx="2" '
            f'fill="{BG}" fill-opacity="0.96" stroke="#CCCCCC" stroke-width="0.9" />'
        )
        cx = x + pad_x
        for (color, label), iw in zip(items, col_widths):
            add(
                f'<rect x="{cx:.1f}" y="{y + 8.8:.1f}" width="12" height="9.5" fill="{color}" stroke="{EDGE}" stroke-width="0.65" />'
            )
            add(
                f'<text x="{cx + 16.5:.1f}" y="{y + 17.5:.1f}" fill="{TEXT}" '
                f'font-family="{SVG_FONT}" font-size="{font_size:.1f}">{esc(label)}</text>'
            )
            cx += iw
    else:
        h = 12.0 + len(items) * row_h
        add(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{h:.1f}" rx="2" '
            f'fill="{BG}" fill-opacity="0.96" stroke="#CCCCCC" stroke-width="0.9" />'
        )
        for i, (color, label) in enumerate(items):
            iy = y + 9.5 + i * row_h
            add(
                f'<rect x="{x + 10:.1f}" y="{iy:.1f}" width="13" height="9.5" fill="{color}" stroke="{EDGE}" stroke-width="0.65" />'
            )
            add(
                f'<text x="{x + 28:.1f}" y="{iy + 8.5:.1f}" fill="{TEXT}" '
                f'font-family="{SVG_FONT}" font-size="{font_size:.1f}">{esc(label)}</text>'
            )


def _boxes_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _min_box_dist(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    dx = max(b[0] - a[2], a[0] - b[2], 0.0)
    dy = max(b[1] - a[3], a[1] - b[3], 0.0)
    return math.hypot(dx, dy)


def _find_open_legend_pos(
    ax_l: float,
    ax_r: float,
    ax_t: float,
    ax_b: float,
    leg_w: float,
    leg_h: float,
    obstacles: list[tuple[float, float, float, float]],
    *,
    sep_y: float | None = None,
    ref_x: float | None = None,
    pad: float = 8.0,
) -> tuple[float, float] | None:
    """Find an open interior whitespace pocket for a legend box with zero collisions."""
    padded_obs = [(x0 - pad, y0 - pad, x1 + pad, y1 + pad) for x0, y0, x1, y1 in obstacles]
    if sep_y is not None:
        padded_obs.append((ax_l, sep_y - 6.0, ax_r, sep_y + 6.0))

    x_right = ax_r - leg_w - 8.0
    x_min = ax_l + 10.0
    if x_right < x_min:
        return None

    x_cands = [x_right]
    cx = x_right - 20.0
    while cx >= x_min:
        x_cands.append(cx)
        cx -= 20.0

    y_start = ax_t + 8.0
    y_end = ax_b - leg_h - 8.0
    if y_end < y_start:
        return None

    best_score: tuple[int, float, float] | None = None
    best_pos: tuple[float, float] | None = None

    for lx in x_cands:
        ly = y_start
        while ly <= y_end + 1e-6:
            cand = (lx, ly, lx + leg_w, ly + leg_h)
            if not any(_boxes_overlap(cand, ob) for ob in padded_obs):
                crosses_ref = 1 if (ref_x is not None and lx - 4.0 <= ref_x <= lx + leg_w + 4.0) else 0
                right_shift = x_right - lx
                min_clear = min((_min_box_dist(cand, ob) for ob in obstacles), default=100.0)
                score = (crosses_ref, round(right_shift / 20.0), -min(min_clear, 40.0))
                if best_score is None or score < best_score:
                    best_score = score
                    best_pos = (lx, ly)
            ly += 4.0

    return best_pos


def _svg_broken_hbar(
    add: typing.Callable[[str], None], x0: float, x1: float, by: float, bar_h: float, fill: str, label: str
) -> None:
    """Draw a horizontal SVG bar with a diagonal // axis break near its right end."""
    bw = max(1.0, x1 - x0)
    add(
        f'<rect x="{x0:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bar_h:.1f}" fill="{fill}" stroke="{EDGE}" stroke-width="0.65" />'
    )

    bx_brk = x1 - 22.0
    gap = 4.6
    slant = 3.8
    y_top = by - 1.2
    y_bot = by + bar_h + 1.2

    p1 = (bx_brk - gap / 2 - slant / 2, y_bot)
    p2 = (bx_brk - gap / 2 + slant / 2, y_top)
    p3 = (bx_brk + gap / 2 + slant / 2, y_top)
    p4 = (bx_brk + gap / 2 - slant / 2, y_bot)
    pts = " ".join(f"{px:.1f},{py:.1f}" for px, py in (p1, p2, p3, p4))
    add(f'<polygon points="{pts}" fill="{BG}" stroke="none" />')
    add(
        f'<line x1="{p1[0]:.1f}" y1="{p1[1]:.1f}" x2="{p2[0]:.1f}" y2="{p2[1]:.1f}" stroke="{EDGE}" stroke-width="1.2" stroke-linecap="round" />'
    )
    add(
        f'<line x1="{p4[0]:.1f}" y1="{p4[1]:.1f}" x2="{p3[0]:.1f}" y2="{p3[1]:.1f}" stroke="{EDGE}" stroke-width="1.2" stroke-linecap="round" />'
    )

    add(
        f'<text x="{x1 + 7.0:.1f}" y="{by + bar_h - 1.4:.1f}" fill="{TEXT}" '
        f'font-family="{SVG_FONT}" font-size="9.6" font-weight="bold">{esc(label)}</text>'
    )


def _svg_fig1(data: dict[str, typing.Any], cfg: PlotConfig) -> tuple[str, int, int]:
    w, h = 990, 740
    row_data, geo_vals, has_outlier, outlier_thresh, x_max, x_ticks, x_step = prepare_fig1_series(data, cfg)
    n_codecs = len(cfg.codecs)
    n_wf = len(row_data)

    ax_l = 262.0
    ax_r = 856.0 if has_outlier else 940.0
    ax_w = ax_r - ax_l

    def sx(val: float) -> float:
        return ax_l + (val / x_max) * ax_w

    row_h = 70.0
    bar_gap = 1.8 if n_codecs >= 5 else 2.2
    bar_h = min(12.0, (57.2 - (n_codecs - 1) * bar_gap) / n_codecs)
    group_h = n_codecs * bar_h + (n_codecs - 1) * bar_gap

    def compute_layout(
        top_y: float,
    ) -> tuple[float, float, list[float], float, list[tuple[float, float, float, float]]]:
        row_centers = [top_y + 35.0 + idx * row_h for idx in range(n_wf)]
        sep_y_val = row_centers[-1] + group_h / 2 + 12.0
        geo_y_val = sep_y_val + 12.0 + group_h / 2
        bot_y = geo_y_val + group_h / 2 + 13.8

        obs: list[tuple[float, float, float, float]] = []
        all_rows = [(ry, vals) for ry, (_, _, vals) in zip(row_centers, row_data)] + [(geo_y_val, geo_vals)]
        for ry, vals in all_rows:
            y_start = ry - group_h / 2
            for bi, spec in enumerate(cfg.codecs):
                val, lo, hi = vals[spec.key]
                by = y_start + bi * (bar_h + bar_gap)
                is_off = has_outlier and val > outlier_thresh
                if is_off:
                    obs.append((ax_l, by, ax_r, by + bar_h))
                else:
                    bx_end = min(ax_r, sx(val))
                    x_hi_pos = min(ax_r, sx(hi)) if (hi - lo > 0.004) else bx_end
                    lbl_end = x_hi_pos + (44.0 if spec.key != cfg.baseline_key else 4.0)
                    obs.append((ax_l, by, min(ax_r, lbl_end), by + bar_h))
        return sep_y_val, geo_y_val, row_centers, bot_y, obs

    leg_items = [(spec.solid, spec.label) for spec in cfg.codecs]
    leg_w = 194.0
    leg_h = 12.0 + n_codecs * 19.0

    ax_t = 86.0
    sep_y, geo_y, row_centers, ax_b, obstacles = compute_layout(ax_t)
    legend_pos = _find_open_legend_pos(
        ax_l, ax_r, ax_t, ax_b, leg_w, leg_h, obstacles, sep_y=sep_y, ref_x=sx(1.0) if 1.0 <= x_max else None, pad=8.0
    )

    use_top_legend = legend_pos is None
    if use_top_legend:
        ax_t = 102.0
        sep_y, geo_y, row_centers, ax_b, obstacles = compute_layout(ax_t)

    p: list[str] = []
    add = p.append
    add(f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">')
    add(f'<rect x="0" y="0" width="{w}" height="{h}" fill="{BG}" />')

    add(
        f'<text x="40" y="33" fill="{TEXT}" font-family="{SVG_FONT}" font-size="16.5" font-weight="bold">'
        f"End-to-End Throughput Relative to {esc(cfg.baseline_title)}</text>"
    )
    add(
        f'<text x="40" y="51" fill="{SUBTEXT}" font-family="{SVG_FONT}" font-size="11.3">{esc(build_env_subtitle(data, cfg))}</text>'
    )

    if use_top_legend:
        leg_widths = [spec.legend_width for spec in cfg.codecs]
        tot_lw = sum(leg_widths) + 24.0
        _svg_legend_box(add, (w - tot_lw) / 2.0, 63.0, leg_items, horizontal=True, widths=leg_widths, font_size=10.6)

    force_float_x = x_max < 10.0
    for tv in x_ticks:
        gx = sx(tv)
        if tv > 0 and abs(tv - 1.0) > 1e-6:
            add(
                f'<line x1="{gx:.1f}" y1="{ax_t:.1f}" x2="{gx:.1f}" y2="{ax_b:.1f}" stroke="{GRID}" stroke-width="1" />'
            )
        add(
            f'<line x1="{gx:.1f}" y1="{ax_b:.1f}" x2="{gx:.1f}" y2="{ax_b + 5:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
        )
        t_lbl = f"{fmt_tick(tv, x_step, force_float=force_float_x)}x"
        add(
            f'<text x="{gx:.1f}" y="{ax_b + 20:.1f}" text-anchor="middle" fill="{TEXT}" font-family="{SVG_FONT}" font-size="11.5">{t_lbl}</text>'
        )

    if 1.0 <= x_max:
        gx1 = sx(1.0)
        add(
            f'<line x1="{gx1:.1f}" y1="{ax_t:.1f}" x2="{gx1:.1f}" y2="{ax_b:.1f}" stroke="#555555" stroke-width="1.1" stroke-dasharray="4 3" />'
        )

    add(
        f'<text x="{(ax_l + ax_r) / 2:.1f}" y="{h - 17}" text-anchor="middle" fill="{TEXT}" font-family="{SVG_FONT}" font-size="12.5" font-weight="bold">'
        f"Relative End-to-End Throughput ({esc(cfg.baseline_axis_tag)} = 1.0x, higher is better)</text>"
    )

    def draw_row(
        ry_center: float, label: str, vals: dict[str, tuple[float, float, float]], bold_lbl: bool = False
    ) -> None:
        add(
            f'<line x1="{ax_l - 5:.1f}" y1="{ry_center:.1f}" x2="{ax_l:.1f}" y2="{ry_center:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
        )
        add(
            f'<text x="{ax_l - 11:.1f}" y="{ry_center + 4:.1f}" text-anchor="end" fill="{TEXT}" '
            f'font-family="{SVG_FONT}" font-size="11.8" font-weight="{"bold" if bold_lbl else "normal"}">{esc(label)}</text>'
        )
        y_start = ry_center - group_h / 2
        for bi, spec in enumerate(cfg.codecs):
            val, lo, hi = vals[spec.key]
            by = y_start + bi * (bar_h + bar_gap)
            is_off = has_outlier and val > outlier_thresh
            if is_off:
                _svg_broken_hbar(add, ax_l, ax_r, by, bar_h, spec.solid, f"{fmt_speedup(val)} (off-scale)")
                continue

            bw = max(1.0, min(ax_r, sx(val)) - ax_l)
            add(
                f'<rect x="{ax_l:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bar_h:.1f}" fill="{spec.solid}" stroke="{EDGE}" stroke-width="0.65" />'
            )

            if hi - lo > 0.004:
                x_lo = max(ax_l, min(ax_r, sx(lo)))
                x_hi = max(ax_l, min(ax_r, sx(hi)))
                ym = by + bar_h / 2
                add(
                    f'<line x1="{x_lo:.1f}" y1="{ym:.1f}" x2="{x_hi:.1f}" y2="{ym:.1f}" stroke="{TEXT}" stroke-width="1.1" />'
                )
                add(
                    f'<line x1="{x_lo:.1f}" y1="{ym - 2.4:.1f}" x2="{x_lo:.1f}" y2="{ym + 2.4:.1f}" stroke="{TEXT}" stroke-width="1.1" />'
                )
                add(
                    f'<line x1="{x_hi:.1f}" y1="{ym - 2.4:.1f}" x2="{x_hi:.1f}" y2="{ym + 2.4:.1f}" stroke="{TEXT}" stroke-width="1.1" />'
                )
                lbl_x = x_hi + 5.5
            else:
                lbl_x = ax_l + bw + 5.5

            if spec.key != cfg.baseline_key:
                is_bold = spec.key == cfg.highlight_key and bold_lbl
                add(
                    f'<text x="{lbl_x:.1f}" y="{by + bar_h - 1.5:.1f}" fill="{TEXT}" font-family="{SVG_FONT}" font-size="9.5" '
                    f'font-weight="{"bold" if is_bold else "normal"}">{esc(fmt_speedup(val))}</text>'
                )

    for ry, (_wid, lbl, vals) in zip(row_centers, row_data):
        draw_row(ry, lbl, vals)

    add(
        f'<line x1="{ax_l:.1f}" y1="{sep_y:.1f}" x2="{ax_r:.1f}" y2="{sep_y:.1f}" stroke="#999999" stroke-width="1" stroke-dasharray="3 3" />'
    )
    draw_row(geo_y, f"Geometric Mean ({n_wf} workflows)", geo_vals, bold_lbl=True)

    add(f'<line x1="{ax_l:.1f}" y1="{ax_t:.1f}" x2="{ax_l:.1f}" y2="{ax_b:.1f}" stroke="{SPINE}" stroke-width="1.2" />')
    add(f'<line x1="{ax_l:.1f}" y1="{ax_b:.1f}" x2="{ax_r:.1f}" y2="{ax_b:.1f}" stroke="{SPINE}" stroke-width="1.2" />')

    if not use_top_legend and legend_pos is not None:
        _svg_legend_box(add, legend_pos[0], legend_pos[1], leg_items, width=leg_w, row_h=19.0, font_size=10.6)

    add("</svg>")
    return "\n".join(p), w, h


def _svg_fig2(data: dict[str, typing.Any], cfg: PlotConfig) -> tuple[str, int, int]:
    w, h = 1180, 580
    env = data.get("environment", {})
    rounds = env.get("rounds", 40)
    wf_by_id = {x["id"]: x for x in data["workflows"]}
    n_codecs = len(cfg.codecs)

    p: list[str] = []
    add = p.append
    add(f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">')
    add(f'<rect x="0" y="0" width="{w}" height="{h}" fill="{BG}" />')

    add(
        f'<text x="38" y="34" fill="{TEXT}" font-family="{SVG_FONT}" font-size="16.5" font-weight="bold">'
        f"End-to-End Latency Decomposition: JSON / C Decode vs. Python / Model Build</text>"
    )
    add(
        f'<text x="38" y="53" fill="{SUBTEXT}" font-family="{SVG_FONT}" font-size="11.5">'
        f"Median latency (p50) split into JSON / C decode (solid lower) and Python / model build (light upper) · Error bars: IQR ({rounds} batches)</text>"
    )

    leg_items = [(spec.solid, spec.label) for spec in cfg.codecs] + [("#E6E6E6", "Python / model build (upper)")]
    leg_widths = [spec.legend_width for spec in cfg.codecs] + [174.0]
    tot_lw = sum(leg_widths) + 24.0
    _svg_legend_box(add, (w - tot_lw) / 2.0, 66.0, leg_items, horizontal=True, widths=leg_widths, font_size=10.6)

    def draw_stacked_subplot(
        ax_l: float,
        ax_r: float,
        ax_t: float,
        ax_b: float,
        panel_title: str,
        y_label: str,
        scale_div: float,
        items: list[tuple[str, str, str]],
    ) -> None:
        if not items:
            return
        ax_h = ax_b - ax_t
        ax_w = ax_r - ax_l
        is_ms = scale_div > 1.0

        max_v = 0.0
        for wid, _, _ in items:
            wf = wf_by_id[wid]
            for ck in cfg.keys:
                bd = wf.get("breakdown", {}).get(ck, {})
                tot = float(bd.get("total_p50_us", wf["codecs"][ck]["p50_us"])) / scale_div
                p75 = float(wf["codecs"][ck]["p75_us"]) / scale_div
                max_v = max(max_v, tot, p75)

        y_max, y_ticks, y_step = nice_axis(max_v, headroom=1.18, min_intervals=4, max_intervals=6)

        def sy(v: float) -> float:
            return ax_b - (v / y_max) * ax_h

        add(
            f'<text x="{(ax_l + ax_r) / 2:.1f}" y="{ax_t - 12:.1f}" text-anchor="middle" fill="{TEXT}" '
            f'font-family="{SVG_FONT}" font-size="13" font-weight="bold">{esc(panel_title)}</text>'
        )

        for tv in y_ticks:
            gy = sy(tv)
            if tv > 0:
                add(
                    f'<line x1="{ax_l:.1f}" y1="{gy:.1f}" x2="{ax_r:.1f}" y2="{gy:.1f}" stroke="{GRID}" stroke-width="1" />'
                )
            add(
                f'<line x1="{ax_l - 5:.1f}" y1="{gy:.1f}" x2="{ax_l:.1f}" y2="{gy:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
            )
            t_txt = fmt_tick(tv, y_step, force_float=is_ms)
            add(
                f'<text x="{ax_l - 10:.1f}" y="{gy + 4:.1f}" text-anchor="end" fill="{TEXT}" font-family="{SVG_FONT}" font-size="11">{t_txt}</text>'
            )

        yc = (ax_t + ax_b) / 2
        yl_x = ax_l - 46
        add(
            f'<text x="{yl_x:.1f}" y="{yc:.1f}" text-anchor="middle" transform="rotate(-90, {yl_x:.1f}, {yc:.1f})" '
            f'fill="{TEXT}" font-family="{SVG_FONT}" font-size="12" font-weight="bold">{esc(y_label)}</text>'
        )

        n = len(items)
        slot_w = ax_w / n
        bar_gap = 2.0
        bar_w = min(24.0, (slot_w - 24.0 - (n_codecs - 1) * bar_gap) / n_codecs)
        group_w = n_codecs * bar_w + (n_codecs - 1) * bar_gap

        for i, (wid, l1, l2) in enumerate(items):
            wf = wf_by_id[wid]
            gx_c = ax_l + (i + 0.5) * slot_w
            x_start = gx_c - group_w / 2

            add(
                f'<line x1="{gx_c:.1f}" y1="{ax_b:.1f}" x2="{gx_c:.1f}" y2="{ax_b + 5:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
            )
            add(
                f'<text x="{gx_c:.1f}" y="{ax_b + 20:.1f}" text-anchor="middle" fill="{TEXT}" font-family="{SVG_FONT}" font-size="11.5">{esc(l1)}</text>'
            )
            if l2:
                add(
                    f'<text x="{gx_c:.1f}" y="{ax_b + 35:.1f}" text-anchor="middle" fill="{SUBTEXT}" font-family="{SVG_FONT}" font-size="11">{esc(l2)}</text>'
                )

            for bi, spec in enumerate(cfg.codecs):
                bd = wf.get("breakdown", {}).get(spec.key, {})
                c = wf["codecs"][spec.key]
                tot = max(0.0, float(bd.get("total_p50_us", c["p50_us"])) / scale_div)
                jpart = min(tot, max(0.0, float(bd.get("json_p50_us", tot)) / scale_div))
                p25 = max(0.0, float(c["p25_us"]) / scale_div)
                p75 = max(0.0, float(c["p75_us"]) / scale_div)

                bx = x_start + bi * (bar_w + bar_gap)
                y_tot = sy(tot)
                y_json = sy(jpart)

                h_json = ax_b - y_json
                if h_json > 0.5:
                    add(
                        f'<rect x="{bx:.1f}" y="{y_json:.1f}" width="{bar_w:.1f}" height="{h_json:.1f}" fill="{spec.solid}" stroke="{EDGE}" stroke-width="0.65" />'
                    )
                elif tot > 0 and ax_b - y_tot <= 0.5:
                    add(
                        f'<rect x="{bx:.1f}" y="{ax_b - 1.0:.1f}" width="{bar_w:.1f}" height="1.0" fill="{spec.solid}" stroke="{EDGE}" stroke-width="0.65" />'
                    )

                h_model = y_json - y_tot
                if h_model > 0.6:
                    add(
                        f'<rect x="{bx:.1f}" y="{y_tot:.1f}" width="{bar_w:.1f}" height="{h_model:.1f}" fill="{spec.light}" stroke="{EDGE}" stroke-width="0.65" />'
                    )

                y_lo = sy(p25)
                y_hi = sy(p75)
                xm = bx + bar_w / 2
                if y_lo - y_hi > 1.0:
                    add(
                        f'<line x1="{xm:.1f}" y1="{y_hi:.1f}" x2="{xm:.1f}" y2="{y_lo:.1f}" stroke="{TEXT}" stroke-width="1.1" />'
                    )
                    add(
                        f'<line x1="{xm - 2.6:.1f}" y1="{y_hi:.1f}" x2="{xm + 2.6:.1f}" y2="{y_hi:.1f}" stroke="{TEXT}" stroke-width="1.1" />'
                    )
                    add(
                        f'<line x1="{xm - 2.6:.1f}" y1="{y_lo:.1f}" x2="{xm + 2.6:.1f}" y2="{y_lo:.1f}" stroke="{TEXT}" stroke-width="1.1" />'
                    )

                lbl_y = min(y_tot, y_hi, ax_b - 1.0) - 5.0
                v_str = fmt_compact_val(tot, is_ms=is_ms)
                add(
                    f'<text x="{xm:.1f}" y="{lbl_y:.1f}" text-anchor="middle" fill="{TEXT}" font-family="{SVG_FONT}" font-size="8.0">{esc(v_str)}</text>'
                )

        add(
            f'<line x1="{ax_l:.1f}" y1="{ax_t:.1f}" x2="{ax_l:.1f}" y2="{ax_b:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
        )
        add(
            f'<line x1="{ax_l:.1f}" y1="{ax_b:.1f}" x2="{ax_r:.1f}" y2="{ax_b:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
        )

    draw_stacked_subplot(
        ax_l=74.0,
        ax_r=638.0,
        ax_t=132.0,
        ax_b=510.0,
        panel_title="(a) Single-Event & Outbound Workloads (us)",
        y_label="Median Latency (us, lower is better)",
        scale_div=1.0,
        items=_filter_items(FIG2_LEFT_ITEMS, wf_by_id),
    )

    draw_stacked_subplot(
        ax_l=714.0,
        ax_r=1138.0,
        ax_t=132.0,
        ax_b=510.0,
        panel_title="(b) Bulk REST & Guild Deserialization (ms)",
        y_label="Median Latency (ms, lower is better)",
        scale_div=1000.0,
        items=_filter_items(FIG2_RIGHT_ITEMS, wf_by_id),
    )

    add("</svg>")
    return "\n".join(p), w, h


def _svg_fig3(data: dict[str, typing.Any], cfg: PlotConfig) -> tuple[str, int, int]:
    w, h = 1180, 580
    wf_by_id = {x["id"]: x for x in data["workflows"]}
    n_codecs = len(cfg.codecs)

    p: list[str] = []
    add = p.append
    add(f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">')
    add(f'<rect x="0" y="0" width="{w}" height="{h}" fill="{BG}" />')

    add(
        f'<text x="38" y="34" fill="{TEXT}" font-family="{SVG_FONT}" font-size="16.5" font-weight="bold">'
        f"End-to-End Python Heap Memory Allocation (tracemalloc)</text>"
    )
    add(
        f'<text x="38" y="53" fill="{SUBTEXT}" font-family="{SVG_FONT}" font-size="11.5">'
        f"Total bar height = peak traced heap during E2E call (solid lower = retained live object, light upper = transient parser spike · median of 5 runs)</text>"
    )

    leg_items = [(spec.solid, spec.label) for spec in cfg.codecs] + [("#E6E6E6", "Transient parser spike (upper)")]
    leg_widths = [spec.legend_width for spec in cfg.codecs] + [180.0]
    tot_lw = sum(leg_widths) + 24.0
    _svg_legend_box(add, (w - tot_lw) / 2.0, 66.0, leg_items, horizontal=True, widths=leg_widths, font_size=10.6)

    def draw_mem_subplot(
        ax_l: float,
        ax_r: float,
        ax_t: float,
        ax_b: float,
        panel_title: str,
        y_label: str,
        scale_div: float,
        items: list[tuple[str, str, str]],
    ) -> None:
        if not items:
            return
        ax_h = ax_b - ax_t
        ax_w = ax_r - ax_l
        is_mib = scale_div > 1.0

        max_v = 0.0
        for wid, _, _ in items:
            mem = wf_by_id[wid]["memory"]["codecs"]
            for ck in cfg.keys:
                max_v = max(max_v, float(mem[ck]["peak_kib"]) / scale_div)

        y_max, y_ticks, y_step = nice_axis(max_v, headroom=1.16, min_intervals=4, max_intervals=6)

        def sy(v: float) -> float:
            return ax_b - (v / y_max) * ax_h

        add(
            f'<text x="{(ax_l + ax_r) / 2:.1f}" y="{ax_t - 12:.1f}" text-anchor="middle" fill="{TEXT}" '
            f'font-family="{SVG_FONT}" font-size="13" font-weight="bold">{esc(panel_title)}</text>'
        )

        for tv in y_ticks:
            gy = sy(tv)
            if tv > 0:
                add(
                    f'<line x1="{ax_l:.1f}" y1="{gy:.1f}" x2="{ax_r:.1f}" y2="{gy:.1f}" stroke="{GRID}" stroke-width="1" />'
                )
            add(
                f'<line x1="{ax_l - 5:.1f}" y1="{gy:.1f}" x2="{ax_l:.1f}" y2="{gy:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
            )
            add(
                f'<text x="{ax_l - 10:.1f}" y="{gy + 4:.1f}" text-anchor="end" fill="{TEXT}" font-family="{SVG_FONT}" font-size="11">{fmt_tick(tv, y_step)}</text>'
            )

        yc = (ax_t + ax_b) / 2
        yl_x = ax_l - 46
        add(
            f'<text x="{yl_x:.1f}" y="{yc:.1f}" text-anchor="middle" transform="rotate(-90, {yl_x:.1f}, {yc:.1f})" '
            f'fill="{TEXT}" font-family="{SVG_FONT}" font-size="12" font-weight="bold">{esc(y_label)}</text>'
        )

        n = len(items)
        slot_w = ax_w / n
        bar_gap = 2.0
        bar_w = min(24.0, (slot_w - 24.0 - (n_codecs - 1) * bar_gap) / n_codecs)
        group_w = n_codecs * bar_w + (n_codecs - 1) * bar_gap

        for i, (wid, l1, l2) in enumerate(items):
            mem = wf_by_id[wid]["memory"]["codecs"]
            gx_c = ax_l + (i + 0.5) * slot_w
            x_start = gx_c - group_w / 2

            add(
                f'<line x1="{gx_c:.1f}" y1="{ax_b:.1f}" x2="{gx_c:.1f}" y2="{ax_b + 5:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
            )
            add(
                f'<text x="{gx_c:.1f}" y="{ax_b + 20:.1f}" text-anchor="middle" fill="{TEXT}" font-family="{SVG_FONT}" font-size="11.5">{esc(l1)}</text>'
            )
            if l2:
                add(
                    f'<text x="{gx_c:.1f}" y="{ax_b + 35:.1f}" text-anchor="middle" fill="{SUBTEXT}" font-family="{SVG_FONT}" font-size="11">{esc(l2)}</text>'
                )

            for bi, spec in enumerate(cfg.codecs):
                peak = max(0.0, float(mem[spec.key]["peak_kib"]) / scale_div)
                ret = min(peak, max(0.0, float(mem[spec.key]["retained_kib"]) / scale_div))
                bx = x_start + bi * (bar_w + bar_gap)
                y_peak = sy(peak)
                y_ret = sy(ret)

                h_ret = ax_b - y_ret
                if h_ret > 0.5:
                    add(
                        f'<rect x="{bx:.1f}" y="{y_ret:.1f}" width="{bar_w:.1f}" height="{h_ret:.1f}" fill="{spec.solid}" stroke="{EDGE}" stroke-width="0.65" />'
                    )
                h_trans = y_ret - y_peak
                if h_trans > 0.5:
                    add(
                        f'<rect x="{bx:.1f}" y="{y_peak:.1f}" width="{bar_w:.1f}" height="{h_trans:.1f}" fill="{spec.light}" stroke="{EDGE}" stroke-width="0.65" />'
                    )
                if peak > 0 and ax_b - y_peak <= 0.5:
                    add(
                        f'<rect x="{bx:.1f}" y="{ax_b - 1.0:.1f}" width="{bar_w:.1f}" height="1.0" fill="{spec.solid}" stroke="{EDGE}" stroke-width="0.65" />'
                    )

                xm = bx + bar_w / 2
                v_str = fmt_compact_val(peak, is_ms=is_mib)
                add(
                    f'<text x="{xm:.1f}" y="{min(y_peak, ax_b - 1.0) - 5.0:.1f}" text-anchor="middle" fill="{TEXT}" font-family="{SVG_FONT}" font-size="8.0">{esc(v_str)}</text>'
                )

        add(
            f'<line x1="{ax_l:.1f}" y1="{ax_t:.1f}" x2="{ax_l:.1f}" y2="{ax_b:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
        )
        add(
            f'<line x1="{ax_l:.1f}" y1="{ax_b:.1f}" x2="{ax_r:.1f}" y2="{ax_b:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
        )

    draw_mem_subplot(
        ax_l=74.0,
        ax_r=638.0,
        ax_t=132.0,
        ax_b=510.0,
        panel_title="(a) Single-Event & Outbound Workloads (KiB)",
        y_label="Peak Allocated Heap (KiB, lower is better)",
        scale_div=1.0,
        items=_filter_items(FIG3_LEFT_ITEMS, wf_by_id),
    )

    draw_mem_subplot(
        ax_l=714.0,
        ax_r=1138.0,
        ax_t=132.0,
        ax_b=510.0,
        panel_title="(b) Bulk REST & Guild Deserialization (MiB)",
        y_label="Peak Allocated Heap (MiB, lower is better)",
        scale_div=1024.0,
        items=_filter_items(FIG3_RIGHT_ITEMS, wf_by_id),
    )

    add("</svg>")
    return "\n".join(p), w, h


def _svg_fig4(data: dict[str, typing.Any], cfg: PlotConfig) -> tuple[str, int, int]:
    w, h = 1200, 560
    wf_by_id = {x["id"]: x for x in data["workflows"]}
    stream = data["sustained_stream_10k"]["codecs"]
    bad_req = data["interaction_400_reject"]["codecs"]
    n_codecs = len(cfg.codecs)

    msg_c = wf_by_id["message_create"]["codecs"]
    int_c = wf_by_id["interaction_create"]["codecs"]
    groups = [
        ("MSG_CREATE", "(p50)", {k: float(msg_c[k]["p50_us"]) for k in cfg.keys}),
        ("MSG_CREATE", "(p99)", {k: float(msg_c[k]["p99_us"]) for k in cfg.keys}),
        ("Interaction", "(p50)", {k: float(int_c[k]["p50_us"]) for k in cfg.keys}),
        ("Interaction", "(p99)", {k: float(int_c[k]["p99_us"]) for k in cfg.keys}),
        ("HTTP 400", "Reject (p50)", {k: float(bad_req[k]["p50_us"]) for k in cfg.keys}),
    ]

    max_ops = max(float(stream[ck]["events_per_sec"]) for ck in cfg.keys)
    y1_max, y1_ticks, _ = nice_axis(
        max_ops, headroom=1.15, min_intervals=4, max_intervals=7, multipliers=(1.0, 2.0, 2.5, 5.0)
    )

    max_lat = max(v for _, _, vals in groups for v in vals.values())
    y2_max, y2_ticks, y2_step = nice_axis(max_lat, headroom=1.18, min_intervals=4, max_intervals=6)

    ax1_l, ax1_r = 78.0, 456.0
    ax2_l, ax2_r = 532.0, 1174.0
    slot2_w = (ax2_r - ax2_l) / len(groups)
    bgap2 = 2.0
    bw2 = min(22.0, (slot2_w - 20.0 - (n_codecs - 1) * bgap2) / n_codecs)
    gw2 = n_codecs * bw2 + (n_codecs - 1) * bgap2

    leg_items = [(spec.solid, spec.label) for spec in cfg.codecs]
    leg_w = 192.0
    leg_h = 12.0 + n_codecs * 19.0

    test_t, test_b = 104.0, 496.0
    test_h = test_b - test_t
    leg_x = ax2_r - leg_w - 6.0
    leg_y = test_t + 6.0
    leg_box = (leg_x - 6.0, leg_y - 4.0, leg_x + leg_w + 6.0, leg_y + leg_h + 10.0)

    interior_clear = True
    for i, (_l1, _l2, vals) in enumerate(groups):
        xc = ax2_l + (i + 0.5) * slot2_w
        xs = xc - gw2 / 2
        for bi, spec in enumerate(cfg.codecs):
            bx = xs + bi * (bw2 + bgap2)
            by = test_b - (vals[spec.key] / y2_max) * test_h
            bar_lbl_box = (bx - 2.0, by - 16.0, bx + bw2 + 2.0, test_b)
            if _boxes_overlap(leg_box, bar_lbl_box):
                interior_clear = False
                break
        if not interior_clear:
            break

    ax_t, ax_b = (104.0, 496.0) if interior_clear else (128.0, 498.0)
    ax_h = ax_b - ax_t

    def sy1(v: float) -> float:
        return ax_b - (v / y1_max) * ax_h

    def sy2(v: float) -> float:
        return ax_b - (v / y2_max) * ax_h

    p: list[str] = []
    add = p.append
    add(f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">')
    add(f'<rect x="0" y="0" width="{w}" height="{h}" fill="{BG}" />')

    total_events = int(stream[cfg.baseline_key].get("total_events", 10_000))
    events_k = f"{total_events // 1000}k" if total_events >= 1000 and total_events % 1000 == 0 else f"{total_events:,}"

    add(
        f'<text x="38" y="34" fill="{TEXT}" font-family="{SVG_FONT}" font-size="16.5" font-weight="bold">'
        f"Sustained Mixed-Workload Throughput (GC Enabled) &amp; Tail Latency</text>"
    )
    add(
        f'<text x="38" y="53" fill="{SUBTEXT}" font-family="{SVG_FONT}" font-size="11.5">'
        f"Left: {total_events:,} continuous E2E bot ops (70% MESSAGE_CREATE, 20% Slash Interaction, 10% Rich Reply) · Right: p50 vs. p99 latency &amp; HTTP 400 reject</text>"
    )

    if not interior_clear:
        leg_widths = [spec.legend_width for spec in cfg.codecs]
        tot_lw = sum(leg_widths) + 24.0
        _svg_legend_box(add, (w - tot_lw) / 2.0, 65.0, leg_items, horizontal=True, widths=leg_widths, font_size=10.6)

    # Subplot (a)
    add(
        f'<text x="{(ax1_l + ax1_r) / 2:.1f}" y="{ax_t - 14:.1f}" text-anchor="middle" fill="{TEXT}" '
        f'font-family="{SVG_FONT}" font-size="13" font-weight="bold">(a) Sustained Mixed E2E Stream ({events_k} ops, GC On)</text>'
    )
    for tv in y1_ticks:
        gy = sy1(tv)
        if tv > 0:
            add(
                f'<line x1="{ax1_l:.1f}" y1="{gy:.1f}" x2="{ax1_r:.1f}" y2="{gy:.1f}" stroke="{GRID}" stroke-width="1" />'
            )
        add(
            f'<line x1="{ax1_l - 5:.1f}" y1="{gy:.1f}" x2="{ax1_l:.1f}" y2="{gy:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
        )
        add(
            f'<text x="{ax1_l - 10:.1f}" y="{gy + 4:.1f}" text-anchor="end" fill="{TEXT}" font-family="{SVG_FONT}" font-size="11">{fmt_k_tick(tv)}</text>'
        )

    y1_mid = (ax_t + ax_b) / 2
    add(
        f'<text x="28" y="{y1_mid:.1f}" text-anchor="middle" transform="rotate(-90, 28, {y1_mid:.1f})" '
        f'fill="{TEXT}" font-family="{SVG_FONT}" font-size="12" font-weight="bold">Throughput (ops / sec, higher is better)</text>'
    )

    slot1_w = (ax1_r - ax1_l) / n_codecs
    bw1 = min(46.0, slot1_w * 0.58)
    for i, spec in enumerate(cfg.codecs):
        ops = float(stream[spec.key]["events_per_sec"])
        wall_ms = float(stream[spec.key]["wall_ms"])
        xc = ax1_l + (i + 0.5) * slot1_w
        bx = xc - bw1 / 2
        by = sy1(ops)
        add(
            f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw1:.1f}" height="{max(1.0, ax_b - by):.1f}" fill="{spec.solid}" stroke="{EDGE}" stroke-width="0.65" />'
        )
        add(
            f'<line x1="{xc:.1f}" y1="{ax_b:.1f}" x2="{xc:.1f}" y2="{ax_b + 5:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
        )
        s1, s2 = spec.short
        add(
            f'<text x="{xc:.1f}" y="{ax_b + 19:.1f}" text-anchor="middle" fill="{TEXT}" font-family="{SVG_FONT}" font-size="10.8">{esc(s1)}</text>'
        )
        if s2:
            add(
                f'<text x="{xc:.1f}" y="{ax_b + 33:.1f}" text-anchor="middle" fill="{TEXT}" font-family="{SVG_FONT}" font-size="10.3">{esc(s2)}</text>'
            )
        w_str = f"({wall_ms:.1f} ms)" if wall_ms < 50.0 else f"({wall_ms:.0f} ms)"
        add(
            f'<text x="{xc:.1f}" y="{ax_b + 47:.1f}" text-anchor="middle" fill="{SUBTEXT}" font-family="{SVG_FONT}" font-size="9.8">{esc(w_str)}</text>'
        )
        add(
            f'<text x="{xc:.1f}" y="{by - 6:.1f}" text-anchor="middle" fill="{TEXT}" font-family="{SVG_FONT}" font-size="10.2" font-weight="bold">{int(round(ops)):,}</text>'
        )

    add(
        f'<line x1="{ax1_l:.1f}" y1="{ax_t:.1f}" x2="{ax1_l:.1f}" y2="{ax_b:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
    )
    add(
        f'<line x1="{ax1_l:.1f}" y1="{ax_b:.1f}" x2="{ax1_r:.1f}" y2="{ax_b:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
    )

    # Subplot (b)
    add(
        f'<text x="{(ax2_l + ax2_r) / 2:.1f}" y="{ax_t - 14:.1f}" text-anchor="middle" fill="{TEXT}" '
        f'font-family="{SVG_FONT}" font-size="13" font-weight="bold">(b) Tail Latency (p50 vs. p99) &amp; Malformed JSON Reject</text>'
    )
    for tv in y2_ticks:
        gy = sy2(tv)
        if tv > 0:
            add(
                f'<line x1="{ax2_l:.1f}" y1="{gy:.1f}" x2="{ax2_r:.1f}" y2="{gy:.1f}" stroke="{GRID}" stroke-width="1" />'
            )
        add(
            f'<line x1="{ax2_l - 5:.1f}" y1="{gy:.1f}" x2="{ax2_l:.1f}" y2="{gy:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
        )
        add(
            f'<text x="{ax2_l - 10:.1f}" y="{gy + 4:.1f}" text-anchor="end" fill="{TEXT}" font-family="{SVG_FONT}" font-size="11">{fmt_tick(tv, y2_step)}</text>'
        )

    y2_mid = (ax_t + ax_b) / 2
    add(
        f'<text x="{ax2_l - 44:.1f}" y="{y2_mid:.1f}" text-anchor="middle" transform="rotate(-90, {ax2_l - 44:.1f}, {y2_mid:.1f})" '
        f'fill="{TEXT}" font-family="{SVG_FONT}" font-size="12" font-weight="bold">Latency (us, lower is better)</text>'
    )

    for i, (l1, l2, vals) in enumerate(groups):
        xc = ax2_l + (i + 0.5) * slot2_w
        xs = xc - gw2 / 2
        add(
            f'<line x1="{xc:.1f}" y1="{ax_b:.1f}" x2="{xc:.1f}" y2="{ax_b + 5:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
        )
        add(
            f'<text x="{xc:.1f}" y="{ax_b + 20:.1f}" text-anchor="middle" fill="{TEXT}" font-family="{SVG_FONT}" font-size="11">{esc(l1)}</text>'
        )
        add(
            f'<text x="{xc:.1f}" y="{ax_b + 34:.1f}" text-anchor="middle" fill="{SUBTEXT}" font-family="{SVG_FONT}" font-size="10.5">{esc(l2)}</text>'
        )

        for bi, spec in enumerate(cfg.codecs):
            v = max(0.0, vals[spec.key])
            bx = xs + bi * (bw2 + bgap2)
            by = sy2(v)
            bh = max(1.0, ax_b - by) if v > 0 else 0.0
            if bh > 0:
                add(
                    f'<rect x="{bx:.1f}" y="{ax_b - bh:.1f}" width="{bw2:.1f}" height="{bh:.1f}" fill="{spec.solid}" stroke="{EDGE}" stroke-width="0.65" />'
                )
            v_str = fmt_compact_val(v, is_ms=False)
            add(
                f'<text x="{bx + bw2 / 2:.1f}" y="{min(by, ax_b - 1.0) - 4.5:.1f}" text-anchor="middle" fill="{TEXT}" font-family="{SVG_FONT}" font-size="8.0">{esc(v_str)}</text>'
            )

    add(
        f'<line x1="{ax2_l:.1f}" y1="{ax_t:.1f}" x2="{ax2_l:.1f}" y2="{ax_b:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
    )
    add(
        f'<line x1="{ax2_l:.1f}" y1="{ax_b:.1f}" x2="{ax2_r:.1f}" y2="{ax_b:.1f}" stroke="{SPINE}" stroke-width="1.2" />'
    )

    if interior_clear:
        _svg_legend_box(add, ax2_r - leg_w - 6.0, ax_t + 6.0, leg_items, width=leg_w, row_h=19.0, font_size=10.6)

    add("</svg>")
    return "\n".join(p), w, h


def _build_svg_figures(data: dict[str, typing.Any]) -> list[tuple[str, str, int, int]]:
    cfg = resolve_plot_config(data)
    builders: list[tuple[str, typing.Callable[[dict[str, typing.Any], PlotConfig], tuple[str, int, int]]]] = [
        ("fig1_e2e_relative_throughput", _svg_fig1),
        ("fig2_e2e_latency_breakdown", _svg_fig2),
        ("fig3_e2e_memory_allocation", _svg_fig3),
    ]
    if "sustained_stream_10k" in data and "interaction_400_reject" in data:
        builders.append(("fig4_sustained_stream_and_tail", _svg_fig4))

    results: list[tuple[str, str, int, int]] = []
    for name, fn in builders:
        svg_text, w, h = fn(data, cfg)
        results.append((name, svg_text, w, h))
    return results


def render_with_svg(data: dict[str, typing.Any], outdir: pathlib.Path) -> list[pathlib.Path]:
    """Write standalone crisp SVG figures with zero third-party dependencies."""
    outdir.mkdir(parents=True, exist_ok=True)
    written: list[pathlib.Path] = []
    for name, svg_text, _w, _h in _build_svg_figures(data):
        out_path = outdir / f"{name}.svg"
        out_path.write_text(svg_text, encoding="utf-8")
        written.append(out_path)
    return written


def _rasterize_svgs_macos(data: dict[str, typing.Any], outdir: pathlib.Path, *, scale: int = 2) -> list[pathlib.Path]:
    """Fallback macOS-only PNG rasterizer via Swift/AppKit when matplotlib is absent."""
    if sys.platform != "darwin" or shutil.which("swift") is None:
        raise RuntimeError(
            "matplotlib is not installed. Install it (e.g. `uv run --with matplotlib python benchmarks/plot_figures.py`) "
            "or pass `--format svg` to generate standalone SVG figures."
        )

    outdir.mkdir(parents=True, exist_ok=True)
    figures = _build_svg_figures(data)
    written: list[pathlib.Path] = []

    with tempfile.TemporaryDirectory(prefix="hikari_bench_svg_") as tmp:
        tmp_dir = pathlib.Path(tmp)
        lines = ["import AppKit"]
        for name, svg_text, w, h in figures:
            svg_p = tmp_dir / f"{name}.svg"
            png_p = outdir / f"{name}.png"
            svg_p.write_text(svg_text, encoding="utf-8")
            written.append(png_p)
            pw, ph = w * scale, h * scale
            svg_lit = json.dumps(str(svg_p))
            png_lit = json.dumps(str(png_p))
            lines.append(
                f"""
do {{
    let svgData = try Data(contentsOf: URL(fileURLWithPath: {svg_lit}))
    guard let img = NSImage(data: svgData) else {{
        fputs("Failed to parse SVG\\n", stderr)
        exit(1)
    }}
    let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil,
        pixelsWide: {pw},
        pixelsHigh: {ph},
        bitsPerSample: 8,
        samplesPerPixel: 4,
        hasAlpha: true,
        isPlanar: false,
        colorSpaceName: .deviceRGB,
        bytesPerRow: 0,
        bitsPerPixel: 0
    )!
    rep.size = NSSize(width: {w}, height: {h})
    NSGraphicsContext.saveGraphicsState()
    let ctx = NSGraphicsContext(bitmapImageRep: rep)!
    ctx.imageInterpolation = .high
    NSGraphicsContext.current = ctx
    img.draw(in: NSRect(x: 0, y: 0, width: {w}, height: {h}))
    NSGraphicsContext.restoreGraphicsState()
    let pngData = rep.representation(using: .png, properties: [:])!
    try pngData.write(to: URL(fileURLWithPath: {png_lit}))
}} catch {{
    fputs("Error: \\(error)\\n", stderr)
    exit(1)
}}
"""
            )

        cache_dir = tmp_dir / "swiftcache"
        res = subprocess.run(
            ["swift", "-module-cache-path", str(cache_dir), "-e", "\n".join(lines)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"macOS AppKit PNG render failed:\n{res.stderr}\n{res.stdout}")

    return written


def _matplotlib_available() -> bool:
    try:
        import matplotlib  # noqa: F401
    except ImportError:
        return False
    return True


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render 4 publication-grade figures from Hikari E2E benchmark JSON results."
    )
    parser.add_argument(
        "--input",
        type=pathlib.Path,
        default=pathlib.Path("benchmarks/results.json"),
        help="Path to benchmark JSON output (default: benchmarks/results.json).",
    )
    parser.add_argument(
        "--outdir",
        type=pathlib.Path,
        default=pathlib.Path("benchmarks/figures"),
        help="Output directory for generated figures (default: benchmarks/figures).",
    )
    parser.add_argument(
        "--format",
        choices=("auto", "png", "svg"),
        default="auto",
        help="Output format: 'auto' uses matplotlib PNG if installed else SVG (default: auto).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not args.input.is_file():
        print(f"error: input JSON not found: {args.input}", file=sys.stderr)
        return 1

    data = json.loads(args.input.read_text(encoding="utf-8"))
    fmt = args.format

    if fmt == "svg":
        written = render_with_svg(data, args.outdir)
        backend = "svg"
    elif fmt == "png":
        if _matplotlib_available():
            written = render_with_matplotlib(data, args.outdir)
            backend = "matplotlib (200 DPI PNG)"
        else:
            written = _rasterize_svgs_macos(data, args.outdir)
            backend = "macOS AppKit (2x PNG)"
    else:  # auto
        if _matplotlib_available():
            written = render_with_matplotlib(data, args.outdir)
            backend = "matplotlib (200 DPI PNG)"
        else:
            written = render_with_svg(data, args.outdir)
            backend = "svg (matplotlib not installed)"

    print(f"Generated {len(written)} figures in {args.outdir} via {backend}:")
    for path in written:
        print(f"  - {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
