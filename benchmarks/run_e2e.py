#!/usr/bin/env python3
"""End-to-End benchmark runner for Hikari (stdlib, orjson, msgspec+attrs, msgspec+Struct)
and optionally discord.py / discord.py[speed].
"""

from __future__ import annotations

import argparse
import datetime
import gc
import importlib.metadata
import json
import math
import pathlib
import platform
import statistics
import subprocess
import sys
import time
import tracemalloc
import typing
from unittest import mock

BENCH_DIR = pathlib.Path(__file__).resolve().parent
REPO_ROOT = BENCH_DIR.parent
for _p in (str(REPO_ROOT), str(BENCH_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import payloads  # noqa: E402
from hikari_msgspec import guilds_full  # noqa: E402
from hikari_msgspec import guilds_stateless  # noqa: E402
from hikari_msgspec import interactions  # noqa: E402
from hikari_msgspec import messages  # noqa: E402
from hikari_msgspec import outbound_commands  # noqa: E402
from hikari_msgspec import outbound_messages  # noqa: E402

import hikari  # noqa: E402
from hikari.impl import entity_factory  # noqa: E402

TARGET_BATCH_SEC = 0.014


# ---------------------------------------------------------------------------
# Timing, statistics, memory, and environment helpers
# ---------------------------------------------------------------------------


def percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def summarize_samples(samples_us: list[float], payload_bytes: int, k: int) -> dict[str, typing.Any]:
    s = sorted(samples_us)
    p25 = percentile(s, 25)
    p50 = percentile(s, 50)
    p75 = percentile(s, 75)
    p95 = percentile(s, 95)
    p99 = percentile(s, 99)
    mean = statistics.fmean(s)
    stdev = statistics.stdev(s) if len(s) > 1 else 0.0
    ops_per_sec = 1_000_000.0 / p50 if p50 > 0 else 0.0
    mb_per_sec = (payload_bytes / 1_000_000.0) * ops_per_sec
    return {
        "payload_bytes": payload_bytes,
        "k_iters": k,
        "rounds": len(s),
        "min_us": round(s[0], 4),
        "p25_us": round(p25, 4),
        "p50_us": round(p50, 4),
        "p75_us": round(p75, 4),
        "iqr_us": round(p75 - p25, 4),
        "p95_us": round(p95, 4),
        "p99_us": round(p99, 4),
        "mean_us": round(mean, 4),
        "stdev_us": round(stdev, 4),
        "ops_per_sec": round(ops_per_sec, 2),
        "mb_per_sec": round(mb_per_sec, 2),
    }


def calibrate_k(fn: typing.Callable[[], typing.Any], target_sec: float = TARGET_BATCH_SEC) -> int:
    t_end = time.perf_counter() + 0.025
    n = 0
    while time.perf_counter() < t_end or n < 3:
        fn()
        n += 1
    probe_n = max(1, min(n, 200))
    t0 = time.perf_counter_ns()
    for _ in range(probe_n):
        fn()
    elapsed_sec = (time.perf_counter_ns() - t0) / 1e9
    per_op = max(elapsed_sec / probe_n, 1e-8)
    return min(max(1, int(round(target_sec / per_op))), 100_000)


def bench_interleaved(
    fns: dict[str, typing.Callable[[], typing.Any]], payload_bytes: int, rounds: int
) -> dict[str, typing.Any]:
    names = list(fns.keys())
    k_per_name = {name: calibrate_k(fn) for name, fn in fns.items()}
    samples_us: dict[str, list[float]] = {name: [] for name in names}

    for r in range(rounds):
        shift = r % len(names)
        order = names[shift:] + names[:shift]
        for name in order:
            fn = fns[name]
            k = k_per_name[name]
            gc.collect()
            gc.disable()
            t0 = time.perf_counter_ns()
            for _ in range(k):
                fn()
            t1 = time.perf_counter_ns()
            gc.enable()
            samples_us[name].append(((t1 - t0) / 1_000.0) / k)

    return {
        "codecs": {name: summarize_samples(samples_us[name], payload_bytes, k_per_name[name]) for name in names},
        "payload_bytes": payload_bytes,
    }


def measure_tracemalloc_peak_kib(fn: typing.Callable[[], typing.Any], runs: int = 5) -> dict[str, float]:
    _ = fn()
    peaks_kib: list[float] = []
    currents_kib: list[float] = []
    for _ in range(runs):
        gc.collect()
        tracemalloc.start()
        tracemalloc.reset_peak()
        res = fn()
        current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        del res
        peaks_kib.append(peak / 1024.0)
        currents_kib.append(current / 1024.0)
    return {
        "peak_kib": round(statistics.median(peaks_kib), 2),
        "retained_kib": round(statistics.median(currents_kib), 2),
    }


def measure_sustained_stream(
    label: str, event_fn: typing.Callable[[], typing.Any], total_events: int
) -> dict[str, typing.Any]:
    for _ in range(50):
        event_fn()
    gc.enable()
    gc.collect()
    before = gc.get_stats()
    t0 = time.perf_counter_ns()
    for _ in range(total_events):
        event_fn()
    elapsed_sec = (time.perf_counter_ns() - t0) / 1e9
    after = gc.get_stats()
    gen_deltas = [after[g]["collections"] - before[g]["collections"] for g in range(3)]
    return {
        "label": label,
        "total_events": total_events,
        "wall_ms": round(elapsed_sec * 1000.0, 2),
        "events_per_sec": round(total_events / elapsed_sec, 1),
        "gc_gen0": gen_deltas[0],
        "gc_gen1": gen_deltas[1],
        "gc_gen2": gen_deltas[2],
        "gc_total": sum(gen_deltas),
    }


def geomean(values: list[float]) -> float:
    return round(math.exp(sum(math.log(v) for v in values) / len(values)), 3)


def get_cpu_brand() -> str:
    sys_name = platform.system()
    if sys_name == "Darwin":
        try:
            out = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip()
            if out:
                return out
        except Exception:
            pass
    elif sys_name == "Linux":
        try:
            for line in pathlib.Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.lower().startswith("model name") and ":" in line:
                    return line.split(":", 1)[1].strip()
        except Exception:
            pass
    return platform.processor() or platform.machine()


def _pkg_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _resolve_mode(requested: str) -> tuple[str, typing.Any | None]:
    has_orjson = payloads.orjson_loads is not None
    dpy_mod = None
    try:
        import discord
        import dpy_adapter

        dpy_mod = (discord, dpy_adapter)
    except ModuleNotFoundError:
        dpy_mod = None

    if requested == "5way":
        if dpy_mod is None or not has_orjson:
            msg = (
                "5-way mode requires discord.py and orjson "
                "(run with: uv run --with orjson --with ciso8601 --with discord.py ...)"
            )
            raise SystemExit(msg)
        return "5way", dpy_mod
    if requested == "4way":
        if not has_orjson:
            msg = "4-way mode requires orjson (run with: uv run --with orjson --with ciso8601 ...)"
            raise SystemExit(msg)
        return "4way", None
    # auto
    if dpy_mod is not None and has_orjson:
        return "5way", dpy_mod
    if has_orjson:
        return "4way", None
    msg = "Install orjson (and optionally discord.py) to run the comparison suite."
    raise SystemExit(msg)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run end-to-end Hikari (and optional discord.py) benchmarks.")
    parser.add_argument("--mode", choices=("auto", "4way", "5way"), default="auto", help="Benchmark comparison mode.")
    parser.add_argument("--rounds", type=int, default=40, help="Interleaved timing rounds per workflow (default: 40).")
    parser.add_argument("--stream-ops", type=int, default=10_000, help="Operations in sustained GC-enabled stream.")
    parser.add_argument(
        "--output",
        type=pathlib.Path,
        default=BENCH_DIR / "results.json",
        help="Path to write JSON results (default: benchmarks/results.json).",
    )
    args = parser.parse_args()

    mode, dpy_bundle = _resolve_mode(args.mode)
    rounds = args.rounds
    full_guild_rounds = max(5, min(rounds, 25))

    app = mock.Mock()
    ef = entity_factory.EntityFactoryImpl(app)
    bot_user_id = hikari.Snowflake(payloads.BOT_USER_ID)
    fx = payloads.build_fixtures(ef)

    msg_bytes = fx.msg_bytes
    interaction_bytes = fx.interaction_bytes
    history_100_bytes = fx.history_100_bytes
    guild_create_bytes = fx.guild_create_bytes
    bad_json_bytes = fx.bad_json_bytes

    def build_rich_body() -> typing.Any:
        return payloads.build_hikari_rich_message_body(ef, fx.embed_obj)

    def build_bulk_cmds() -> list[dict[str, typing.Any]]:
        return payloads.build_hikari_bulk_commands_list(ef, fx.cmd_builders)

    rich_sample_dict = build_rich_body()
    cmds_sample_list = build_bulk_cmds()
    rich_sample_struct = outbound_messages.build_rich_message_struct()
    cmds_sample_structs = outbound_commands.build_bulk_commands_structs()
    rich_bytes_len = len(fx.outbound_rich_expected_bytes)
    cmds_bytes_len = len(fx.outbound_cmds_expected_bytes)

    if mode == "5way":
        assert dpy_bundle is not None
        discord_mod, dpy_ad = dpy_bundle
        dpy_std = dpy_ad.make_dpy_stdlib_runner()
        dpy_spd = dpy_ad.make_dpy_speed_runner()
        variants = ("dpy_stdlib", "dpy_speed", "hikari_stdlib", "hikari_msgspec", "hikari_struct")
        baseline_key = "dpy_stdlib"
        specs = [
            (
                "message_create",
                "MESSAGE_CREATE -> Message",
                "3.2 KiB · Rich msg, embed, buttons",
                "inbound",
                len(msg_bytes),
                {
                    "dpy_stdlib": lambda: dpy_std.run_message_create(msg_bytes),
                    "dpy_speed": lambda: dpy_spd.run_message_create(msg_bytes),
                    "hikari_stdlib": lambda: ef.deserialize_message(payloads.stdlib_loads(msg_bytes)["d"]),
                    "hikari_msgspec": lambda: ef.deserialize_message(payloads.msgspec_loads(msg_bytes)["d"]),
                    "hikari_struct": lambda: messages.run_message_create(msg_bytes),
                },
                {
                    "dpy_stdlib": lambda: dpy_std.loads(msg_bytes),
                    "dpy_speed": lambda: dpy_spd.loads(msg_bytes),
                    "hikari_stdlib": lambda: payloads.stdlib_loads(msg_bytes),
                    "hikari_msgspec": lambda: payloads.msgspec_loads(msg_bytes),
                    "hikari_struct": None,
                },
                rounds,
            ),
            (
                "interaction_create",
                "Slash Command -> Interaction",
                "2.8 KiB · Options + resolved entities",
                "inbound",
                len(interaction_bytes),
                {
                    "dpy_stdlib": lambda: dpy_std.run_interaction_create(interaction_bytes),
                    "dpy_speed": lambda: dpy_spd.run_interaction_create(interaction_bytes),
                    "hikari_stdlib": lambda: ef.deserialize_command_interaction(
                        payloads.stdlib_loads(interaction_bytes)
                    ),
                    "hikari_msgspec": lambda: ef.deserialize_command_interaction(
                        payloads.msgspec_loads(interaction_bytes)
                    ),
                    "hikari_struct": lambda: interactions.run_interaction_create(interaction_bytes),
                },
                {
                    "dpy_stdlib": lambda: dpy_std.loads(interaction_bytes),
                    "dpy_speed": lambda: dpy_spd.loads(interaction_bytes),
                    "hikari_stdlib": lambda: payloads.stdlib_loads(interaction_bytes),
                    "hikari_msgspec": lambda: payloads.msgspec_loads(interaction_bytes),
                    "hikari_struct": None,
                },
                rounds,
            ),
            (
                "rest_fetch_100",
                "REST fetch_messages(100)",
                "307 KiB · 100 Message entities",
                "inbound",
                len(history_100_bytes),
                {
                    "dpy_stdlib": lambda: dpy_std.run_fetch_messages_100(history_100_bytes),
                    "dpy_speed": lambda: dpy_spd.run_fetch_messages_100(history_100_bytes),
                    "hikari_stdlib": lambda: [
                        ef.deserialize_message(m) for m in payloads.stdlib_loads(history_100_bytes)
                    ],
                    "hikari_msgspec": lambda: [
                        ef.deserialize_message(m) for m in payloads.msgspec_loads(history_100_bytes)
                    ],
                    "hikari_struct": lambda: messages.run_fetch_messages_100(history_100_bytes),
                },
                {
                    "dpy_stdlib": lambda: dpy_std.loads(history_100_bytes),
                    "dpy_speed": lambda: dpy_spd.loads(history_100_bytes),
                    "hikari_stdlib": lambda: payloads.stdlib_loads(history_100_bytes),
                    "hikari_msgspec": lambda: payloads.msgspec_loads(history_100_bytes),
                    "hikari_struct": None,
                },
                rounds,
            ),
            (
                "guild_create_stateless",
                "GUILD_CREATE (Minimal Cache)",
                "683 KiB · 1k-member guild, no mem cache",
                "inbound",
                len(guild_create_bytes),
                {
                    "dpy_stdlib": lambda: dpy_std.run_guild_stateless(guild_create_bytes),
                    "dpy_speed": lambda: dpy_spd.run_guild_stateless(guild_create_bytes),
                    "hikari_stdlib": lambda: ef.deserialize_gateway_guild(
                        payloads.stdlib_loads(guild_create_bytes)["d"], user_id=bot_user_id
                    ).guild(),
                    "hikari_msgspec": lambda: ef.deserialize_gateway_guild(
                        payloads.msgspec_loads(guild_create_bytes)["d"], user_id=bot_user_id
                    ).guild(),
                    "hikari_struct": lambda: guilds_stateless.run_guild_stateless(guild_create_bytes),
                },
                {
                    "dpy_stdlib": lambda: dpy_std.loads(guild_create_bytes),
                    "dpy_speed": lambda: dpy_spd.loads(guild_create_bytes),
                    "hikari_stdlib": lambda: payloads.stdlib_loads(guild_create_bytes),
                    "hikari_msgspec": lambda: payloads.msgspec_loads(guild_create_bytes),
                    "hikari_struct": None,
                },
                rounds,
            ),
            (
                "guild_create_full",
                "GUILD_CREATE (Full Cache)",
                "683 KiB · 1,566 entities indexed",
                "inbound",
                len(guild_create_bytes),
                {
                    "dpy_stdlib": lambda: dpy_std.run_guild_full_cache(guild_create_bytes),
                    "dpy_speed": lambda: dpy_spd.run_guild_full_cache(guild_create_bytes),
                    "hikari_stdlib": lambda: payloads.full_materialize_hikari_guild(
                        ef, payloads.stdlib_loads(guild_create_bytes)["d"], bot_user_id
                    ),
                    "hikari_msgspec": lambda: payloads.full_materialize_hikari_guild(
                        ef, payloads.msgspec_loads(guild_create_bytes)["d"], bot_user_id
                    ),
                    "hikari_struct": lambda: guilds_full.run_guild_full_cache(guild_create_bytes),
                },
                {
                    "dpy_stdlib": lambda: dpy_std.loads(guild_create_bytes),
                    "dpy_speed": lambda: dpy_spd.loads(guild_create_bytes),
                    "hikari_stdlib": lambda: payloads.stdlib_loads(guild_create_bytes),
                    "hikari_msgspec": lambda: payloads.msgspec_loads(guild_create_bytes),
                    "hikari_struct": lambda: guilds_full.decode_guild_full_raw(guild_create_bytes),
                },
                full_guild_rounds,
            ),
            (
                "outbound_rich_message",
                "Outbound Send Rich Message",
                f"{rich_bytes_len / 1024:.1f} KiB · Embed + UI Components",
                "outbound",
                rich_bytes_len,
                {
                    "dpy_stdlib": dpy_std.run_outbound_rich_message,
                    "dpy_speed": dpy_spd.run_outbound_rich_message,
                    "hikari_stdlib": lambda: payloads.stdlib_dumps(build_rich_body()),
                    "hikari_msgspec": lambda: payloads.msgspec_dumps(build_rich_body()),
                    "hikari_struct": outbound_messages.run_outbound_rich_message,
                },
                {
                    "dpy_stdlib": dpy_std.encode_outbound_rich_dict,
                    "dpy_speed": dpy_spd.encode_outbound_rich_dict,
                    "hikari_stdlib": lambda: payloads.stdlib_dumps(rich_sample_dict),
                    "hikari_msgspec": lambda: payloads.msgspec_dumps(rich_sample_dict),
                    "hikari_struct": lambda: outbound_messages.encode_rich_message_struct(rich_sample_struct),
                },
                rounds,
            ),
            (
                "outbound_bulk_commands",
                "Outbound Sync 20x Slash Commands",
                f"{cmds_bytes_len / 1024:.1f} KiB · 20 localized commands",
                "outbound",
                cmds_bytes_len,
                {
                    "dpy_stdlib": dpy_std.run_outbound_bulk_commands,
                    "dpy_speed": dpy_spd.run_outbound_bulk_commands,
                    "hikari_stdlib": lambda: payloads.stdlib_dumps(build_bulk_cmds()),
                    "hikari_msgspec": lambda: payloads.msgspec_dumps(build_bulk_cmds()),
                    "hikari_struct": outbound_commands.run_outbound_bulk_commands,
                },
                {
                    "dpy_stdlib": dpy_std.encode_outbound_cmds_list,
                    "dpy_speed": dpy_spd.encode_outbound_cmds_list,
                    "hikari_stdlib": lambda: payloads.stdlib_dumps(cmds_sample_list),
                    "hikari_msgspec": lambda: payloads.msgspec_dumps(cmds_sample_list),
                    "hikari_struct": lambda: outbound_commands.encode_bulk_commands_structs(cmds_sample_structs),
                },
                rounds,
            ),
        ]
    else:
        discord_mod = None
        dpy_std = None
        dpy_spd = None
        assert payloads.orjson_loads is not None and payloads.orjson_dumps is not None
        variants = ("stdlib", "orjson", "msgspec_attrs", "msgspec_struct")
        baseline_key = "stdlib"
        loads_map = {
            "stdlib": payloads.stdlib_loads,
            "orjson": payloads.orjson_loads,
            "msgspec_attrs": payloads.msgspec_loads,
        }
        dumps_map = {
            "stdlib": payloads.stdlib_dumps,
            "orjson": payloads.orjson_dumps,
            "msgspec_attrs": payloads.msgspec_dumps,
        }
        specs = [
            (
                "message_create",
                "MESSAGE_CREATE -> Message",
                "3.2 KiB · Rich msg, embed, buttons",
                "inbound",
                len(msg_bytes),
                {
                    **{k: (lambda fn=loads_map[k]: ef.deserialize_message(fn(msg_bytes)["d"])) for k in loads_map},
                    "msgspec_struct": lambda: messages.run_message_create(msg_bytes),
                },
                {**{k: (lambda fn=loads_map[k]: fn(msg_bytes)) for k in loads_map}, "msgspec_struct": None},
                rounds,
            ),
            (
                "interaction_create",
                "Slash Command -> Interaction",
                "2.8 KiB · Options + resolved entities",
                "inbound",
                len(interaction_bytes),
                {
                    **{
                        k: (lambda fn=loads_map[k]: ef.deserialize_command_interaction(fn(interaction_bytes)))
                        for k in loads_map
                    },
                    "msgspec_struct": lambda: interactions.run_interaction_create(interaction_bytes),
                },
                {**{k: (lambda fn=loads_map[k]: fn(interaction_bytes)) for k in loads_map}, "msgspec_struct": None},
                rounds,
            ),
            (
                "rest_fetch_100",
                "REST fetch_messages(100)",
                "307 KiB · 100 Message entities",
                "inbound",
                len(history_100_bytes),
                {
                    **{
                        k: (lambda fn=loads_map[k]: [ef.deserialize_message(m) for m in fn(history_100_bytes)])
                        for k in loads_map
                    },
                    "msgspec_struct": lambda: messages.run_fetch_messages_100(history_100_bytes),
                },
                {**{k: (lambda fn=loads_map[k]: fn(history_100_bytes)) for k in loads_map}, "msgspec_struct": None},
                rounds,
            ),
            (
                "guild_create_stateless",
                "GUILD_CREATE (Minimal Cache)",
                "683 KiB · 1k-member guild, no mem cache",
                "inbound",
                len(guild_create_bytes),
                {
                    **{
                        k: (
                            lambda fn=loads_map[k]: ef.deserialize_gateway_guild(
                                fn(guild_create_bytes)["d"], user_id=bot_user_id
                            ).guild()
                        )
                        for k in loads_map
                    },
                    "msgspec_struct": lambda: guilds_stateless.run_guild_stateless(guild_create_bytes),
                },
                {**{k: (lambda fn=loads_map[k]: fn(guild_create_bytes)) for k in loads_map}, "msgspec_struct": None},
                rounds,
            ),
            (
                "guild_create_full",
                "GUILD_CREATE (Full Cache)",
                "683 KiB · 1,566 entities indexed",
                "inbound",
                len(guild_create_bytes),
                {
                    **{
                        k: (
                            lambda fn=loads_map[k]: payloads.full_materialize_hikari_guild(
                                ef, fn(guild_create_bytes)["d"], bot_user_id
                            )
                        )
                        for k in loads_map
                    },
                    "msgspec_struct": lambda: guilds_full.run_guild_full_cache(guild_create_bytes),
                },
                {
                    **{k: (lambda fn=loads_map[k]: fn(guild_create_bytes)) for k in loads_map},
                    "msgspec_struct": lambda: guilds_full.decode_guild_full_raw(guild_create_bytes),
                },
                full_guild_rounds,
            ),
            (
                "outbound_rich_message",
                "Outbound Send Rich Message",
                f"{rich_bytes_len / 1024:.1f} KiB · Embed + UI Components",
                "outbound",
                rich_bytes_len,
                {
                    **{k: (lambda fn=dumps_map[k]: fn(build_rich_body())) for k in dumps_map},
                    "msgspec_struct": outbound_messages.run_outbound_rich_message,
                },
                {
                    **{k: (lambda fn=dumps_map[k]: fn(rich_sample_dict)) for k in dumps_map},
                    "msgspec_struct": lambda: outbound_messages.encode_rich_message_struct(rich_sample_struct),
                },
                rounds,
            ),
            (
                "outbound_bulk_commands",
                "Outbound Sync 20x Slash Commands",
                f"{cmds_bytes_len / 1024:.1f} KiB · 20 localized commands",
                "outbound",
                cmds_bytes_len,
                {
                    **{k: (lambda fn=dumps_map[k]: fn(build_bulk_cmds())) for k in dumps_map},
                    "msgspec_struct": outbound_commands.run_outbound_bulk_commands,
                },
                {
                    **{k: (lambda fn=dumps_map[k]: fn(cmds_sample_list)) for k in dumps_map},
                    "msgspec_struct": lambda: outbound_commands.encode_bulk_commands_structs(cmds_sample_structs),
                },
                rounds,
            ),
        ]

    header_extra = f"discord.py {discord_mod.__version__} vs " if discord_mod is not None else ""
    print(
        f"[1/3] Running {mode} End-to-End benchmarks on Python "
        f"{platform.python_version()} ({header_extra}hikari {hikari.__version__})..."
    )

    workflows: list[dict[str, typing.Any]] = []
    for wid, label, subtitle, direction, nbytes, e2e_fns, codec_fns, wf_rounds in specs:
        e2e_res = bench_interleaved(e2e_fns, payload_bytes=nbytes, rounds=wf_rounds)
        active_codec_fns = {k: fn for k, fn in codec_fns.items() if fn is not None}
        codec_res = bench_interleaved(active_codec_fns, payload_bytes=nbytes, rounds=max(5, min(wf_rounds, 25)))

        base_p50 = e2e_res["codecs"][baseline_key]["p50_us"]
        speedups = {f"{k}_vs_{baseline_key}": round(base_p50 / e2e_res["codecs"][k]["p50_us"], 3) for k in variants}
        if mode == "5way":
            speedups["hikari_msgspec_vs_dpy_speed"] = round(
                e2e_res["codecs"]["dpy_speed"]["p50_us"] / e2e_res["codecs"]["hikari_msgspec"]["p50_us"], 3
            )
            speedups["hikari_struct_vs_dpy_speed"] = round(
                e2e_res["codecs"]["dpy_speed"]["p50_us"] / e2e_res["codecs"]["hikari_struct"]["p50_us"], 3
            )
            speedups["hikari_struct_vs_hikari_msgspec"] = round(
                e2e_res["codecs"]["hikari_msgspec"]["p50_us"] / e2e_res["codecs"]["hikari_struct"]["p50_us"], 3
            )
        else:
            speedups["msgspec_struct_vs_msgspec_attrs"] = round(
                e2e_res["codecs"]["msgspec_attrs"]["p50_us"] / e2e_res["codecs"]["msgspec_struct"]["p50_us"], 3
            )
            speedups["msgspec_struct_vs_orjson"] = round(
                e2e_res["codecs"]["orjson"]["p50_us"] / e2e_res["codecs"]["msgspec_struct"]["p50_us"], 3
            )
        e2e_res["speedups"] = speedups

        breakdown: dict[str, dict[str, float]] = {}
        for k in variants:
            total_us = e2e_res["codecs"][k]["p50_us"]
            json_us = total_us if codec_fns[k] is None else min(codec_res["codecs"][k]["p50_us"], total_us)
            py_us = max(total_us - json_us, 0.0)
            json_pct = round((json_us / total_us) * 100.0, 1) if total_us > 0 else 0.0
            breakdown[k] = {
                "total_p50_us": round(total_us, 3),
                "json_p50_us": round(json_us, 3),
                "hikari_p50_us": round(py_us, 3),
                "json_share_pct": json_pct,
                "hikari_share_pct": round(100.0 - json_pct, 1),
            }

        e2e_res["id"] = wid
        e2e_res["label"] = label
        e2e_res["subtitle"] = subtitle
        e2e_res["direction"] = direction
        e2e_res["breakdown"] = breakdown
        workflows.append(e2e_res)

        cols = " | ".join(f"{k}={e2e_res['codecs'][k]['p50_us']:7.1f} us" for k in variants)
        print(f"  {label:<32} | {cols}")

    print("\n[2/3] Measuring End-to-End Python Heap Memory (tracemalloc)...")
    for idx, (_wid, label, _sub, _dir, _nb, e2e_fns, _cfns, _r) in enumerate(specs):
        mem_codecs = {k: measure_tracemalloc_peak_kib(e2e_fns[k], runs=5) for k in variants}
        workflows[idx]["memory"] = {"codecs": mem_codecs}
        cols = " | ".join(f"{k}={mem_codecs[k]['peak_kib']:7.1f}" for k in variants)
        print(f"  [MEM KiB] {label:<30} | {cols}")

    print(f"\n[3/3] Running Sustained {args.stream_ops:,}-Op Mixed Bot Stream (GC Enabled) & HTTP 400 Reject...")
    stream_res: dict[str, typing.Any] = {}
    for k in variants:
        step_i = [0]
        if k == "dpy_stdlib":
            assert dpy_std is not None

            def run_op(box=step_i, r=dpy_std) -> typing.Any:
                slot = box[0]
                box[0] = (slot + 1) % 20
                if slot < 14:
                    return r.run_message_create(msg_bytes)
                if slot < 18:
                    return r.run_interaction_create(interaction_bytes)
                return r.run_outbound_rich_message()
        elif k == "dpy_speed":
            assert dpy_spd is not None

            def run_op(box=step_i, r=dpy_spd) -> typing.Any:
                slot = box[0]
                box[0] = (slot + 1) % 20
                if slot < 14:
                    return r.run_message_create(msg_bytes)
                if slot < 18:
                    return r.run_interaction_create(interaction_bytes)
                return r.run_outbound_rich_message()
        elif k in ("hikari_struct", "msgspec_struct"):

            def run_op(box=step_i) -> typing.Any:
                slot = box[0]
                box[0] = (slot + 1) % 20
                if slot < 14:
                    return messages.run_message_create(msg_bytes)
                if slot < 18:
                    return interactions.run_interaction_create(interaction_bytes)
                return outbound_messages.run_outbound_rich_message()
        else:
            if k in ("hikari_stdlib", "stdlib"):
                lf, df = payloads.stdlib_loads, payloads.stdlib_dumps
            elif k == "orjson":
                assert payloads.orjson_loads is not None and payloads.orjson_dumps is not None
                lf, df = payloads.orjson_loads, payloads.orjson_dumps
            else:
                lf, df = payloads.msgspec_loads, payloads.msgspec_dumps

            def run_op(box=step_i, load_f=lf, dump_f=df) -> typing.Any:
                slot = box[0]
                box[0] = (slot + 1) % 20
                if slot < 14:
                    return ef.deserialize_message(load_f(msg_bytes)["d"])
                if slot < 18:
                    return ef.deserialize_command_interaction(load_f(interaction_bytes))
                return dump_f(build_rich_body())

        stream_res[k] = measure_sustained_stream(
            f"{args.stream_ops:,} Mixed E2E ({k})", run_op, total_events=args.stream_ops
        )
        s = stream_res[k]
        print(
            f"  [STREAM] {k:<15} | {s['wall_ms']:6.1f} ms | "
            f"{s['events_per_sec']:9.1f} ops/s | GC: {s['gc_gen0']}/{s['gc_gen1']}/{s['gc_gen2']}"
        )

    stream_speedups = {
        f"{k}_vs_{baseline_key}": round(stream_res[k]["events_per_sec"] / stream_res[baseline_key]["events_per_sec"], 3)
        for k in variants
    }

    def make_hikari_400(lf: typing.Callable[[bytes], typing.Any]) -> typing.Callable[[], int]:
        def run() -> int:
            try:
                pl = lf(bad_json_bytes)
                _ = int(pl["type"])
                return 200
            except Exception:
                return 400

        return run

    if mode == "5way":
        assert dpy_std is not None and dpy_spd is not None
        bad_fns = {
            "dpy_stdlib": lambda: dpy_std.run_interaction_400_reject(bad_json_bytes),
            "dpy_speed": lambda: dpy_spd.run_interaction_400_reject(bad_json_bytes),
            "hikari_stdlib": make_hikari_400(payloads.stdlib_loads),
            "hikari_msgspec": make_hikari_400(payloads.msgspec_loads),
            "hikari_struct": lambda: interactions.run_interaction_400_reject(bad_json_bytes),
        }
    else:
        assert payloads.orjson_loads is not None
        bad_fns = {
            "stdlib": make_hikari_400(payloads.stdlib_loads),
            "orjson": make_hikari_400(payloads.orjson_loads),
            "msgspec_attrs": make_hikari_400(payloads.msgspec_loads),
            "msgspec_struct": lambda: interactions.run_interaction_400_reject(bad_json_bytes),
        }

    bad_req_res = bench_interleaved(bad_fns, payload_bytes=len(bad_json_bytes), rounds=rounds)
    b_base = bad_req_res["codecs"][baseline_key]["p50_us"]
    bad_req_res["speedups"] = {
        f"{k}_vs_{baseline_key}": round(b_base / bad_req_res["codecs"][k]["p50_us"], 3) for k in variants
    }

    summary = {
        f"e2e_geomean_{k}_vs_{baseline_key}": geomean([w["speedups"][f"{k}_vs_{baseline_key}"] for w in workflows])
        for k in variants
    }
    if mode == "5way":
        summary["e2e_geomean_hikari_msgspec_vs_dpy_speed"] = geomean(
            [w["speedups"]["hikari_msgspec_vs_dpy_speed"] for w in workflows]
        )
        summary["e2e_geomean_hikari_struct_vs_dpy_speed"] = geomean(
            [w["speedups"]["hikari_struct_vs_dpy_speed"] for w in workflows]
        )
        summary["e2e_geomean_hikari_struct_vs_hikari_msgspec"] = geomean(
            [w["speedups"]["hikari_struct_vs_hikari_msgspec"] for w in workflows]
        )
    else:
        summary["e2e_geomean_msgspec_struct_vs_msgspec_attrs"] = geomean(
            [w["speedups"]["msgspec_struct_vs_msgspec_attrs"] for w in workflows]
        )
        summary["e2e_geomean_msgspec_struct_vs_orjson"] = geomean(
            [w["speedups"]["msgspec_struct_vs_orjson"] for w in workflows]
        )

    packages: dict[str, str] = {
        "hikari": hikari.__version__,
        "msgspec": _pkg_version("msgspec") or "unknown",
        "attrs": _pkg_version("attrs") or "unknown",
    }
    if discord_mod is not None:
        packages["discord_py"] = discord_mod.__version__
    if (v := _pkg_version("orjson")) is not None:
        packages["orjson"] = v
    if (v := _pkg_version("ciso8601")) is not None:
        packages["ciso8601"] = v

    output = {
        "mode": mode,
        "variants": list(variants),
        "baseline_variant": baseline_key,
        "environment": {
            "timestamp_utc": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
            "cpu": get_cpu_brand(),
            "machine": platform.machine(),
            "os": f"{platform.system()} {platform.mac_ver()[0] or platform.release()}",
            "python": platform.python_version(),
            "packages": packages,
            "rounds": rounds,
        },
        "summary": summary,
        "workflows": workflows,
        "sustained_stream_10k": {"codecs": stream_res, "speedups": stream_speedups},
        "interaction_400_reject": bad_req_res,
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2), encoding="utf-8")

    print(f"\n=== {mode.upper()} E2E SUMMARY (Python {platform.python_version()}) ===")
    for k, v in summary.items():
        print(f"  {k}: {v}x")
    print(f"Saved results to {args.output}")


if __name__ == "__main__":
    main()
