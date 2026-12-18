# Hikari End-to-End Serialization & Model Benchmarks

This directory contains a reproducible end-to-end benchmark suite evaluating JSON codecs (`stdlib json`, `orjson`, `msgspec.json`), Hikari's current `attrs` + `EntityFactoryImpl` pipeline versus an experimental C-native `msgspec.Struct` prototype (`benchmarks/hikari_msgspec/`), and an optional comparison against `discord.py` and `discord.py[speed]`.

## Quickstart

All commands run directly from the repository root with `uv` on Linux and macOS (and Windows for Python/matplotlib).

### 1. Verify semantic parity, entity footprint, and bitflag decoding

```bash
uv run python benchmarks/verify_parity.py
```

Include `orjson` and `ciso8601` to verify those codecs alongside `stdlib` and `msgspec` (pass `--no-bench-flags` to skip the bitflag microbenchmark):

```bash
uv run --with orjson --with ciso8601 python benchmarks/verify_parity.py
```

### 2. Run the end-to-end benchmark suite

**5-way comparison** (`discord.py` stdlib, `discord.py[speed]` orjson, Hikari stdlib + `attrs`, Hikari `msgspec` + `attrs`, Hikari `msgspec.Struct`):

```bash
uv run --with orjson --with ciso8601 --with discord.py \
    python benchmarks/run_e2e.py --mode 5way --output benchmarks/results.json
```

**4-way Hikari-only comparison** (`stdlib`, `orjson`, `msgspec_attrs`, `msgspec_struct`):

```bash
uv run --with orjson --with ciso8601 \
    python benchmarks/run_e2e.py --mode 4way --output benchmarks/results.json
```

Useful `run_e2e.py` flags:

- `--mode {auto,4way,5way}` — selects comparison mode (`auto` runs 5-way when `discord.py` and `orjson` are importable, else 4-way).
- `--rounds N` — interleaved timing rounds per workflow (default: `40`; `guild_create_full` caps at `25`).
- `--stream-ops N` — total operations in the GC-enabled sustained mixed stream (default: `10000`).
- `--output PATH` — destination JSON file (default: `benchmarks/results.json`).

### 3. Generate figures

Render 200-DPI PNG figures headlessly with `matplotlib` (works on Linux, macOS, and Windows without a display server):

```bash
uv run --with matplotlib \
    python benchmarks/plot_figures.py --input benchmarks/results.json --outdir benchmarks/figures
```

Or generate standalone SVG figures with zero third-party dependencies:

```bash
uv run python benchmarks/plot_figures.py --input benchmarks/results.json --outdir benchmarks/figures --format svg
```

`plot_figures.py` auto-detects 5-way vs. 4-way results from the JSON and writes four figures:

1. `fig1_e2e_relative_throughput` — relative throughput across all 7 workflows plus geometric mean (IQR error bars, broken-bar handling for extreme outliers).
2. `fig2_e2e_latency_breakdown` — median latency split into JSON / C decode vs. Python / model construction.
3. `fig3_e2e_memory_allocation` — `tracemalloc` peak and retained heap allocation.
4. `fig4_sustained_stream_and_tail` — sustained 10k mixed-stream throughput (GC enabled), `p50` vs. `p99` tail latency, and HTTP 400 reject latency.

## Suite Overview

### End-to-End Workflows

Every workflow runs deterministic in-memory fixtures (`benchmarks/payloads.py`) in round-robin interleaved batches with GC disabled during timed micro-batches, calibrated to ~14 ms per batch, and additionally measures JSON-only vs. full end-to-end latency to separate parser cost from Python entity construction:

| Workflow ID | Direction | Payload & Scope |
| --- | --- | --- |
| `message_create` | Inbound | ~3.2 KiB `MESSAGE_CREATE` frame with rich embed, reactions, attachments, and action-row components -> `Message` |
| `interaction_create` | Inbound | ~2.8 KiB `INTERACTION_CREATE` slash command payload with nested options and resolved users/members/roles/channels |
| `rest_fetch_100` | Inbound | ~307 KiB `GET /channels/{id}/messages?limit=100` JSON array -> 100 `Message` objects |
| `guild_create_stateless` | Inbound | ~683 KiB 1,000-member `GUILD_CREATE` frame decoding guild metadata only (no member/presence cache) |
| `guild_create_full` | Inbound | ~683 KiB `GUILD_CREATE` frame materializing and indexing all 9 guild collections (~1,566 entities) |
| `outbound_rich_message` | Outbound | Fresh embed + action-row buttons and select menu + flags/reference -> UTF-8 JSON bytes |
| `outbound_bulk_commands` | Outbound | 20 localized slash commands with options and choices -> UTF-8 JSON bytes |

### Additional Measurements

- **Heap memory (`tracemalloc`)**: 5 isolated runs per workflow and variant measuring both **peak** traced heap during the call and **retained** live object memory after the call returns (separating transient parser spikes from long-lived entity footprint).
- **Sustained mixed stream (10k ops, GC enabled)**: 10,000 continuous end-to-end operations (`70% MESSAGE_CREATE`, `20% INTERACTION_CREATE`, `10% outbound rich reply`) with Python's cyclic GC active, reporting wall time, throughput (`ops/s`), and Gen 0 / Gen 1 / Gen 2 collection counts.
- **HTTP 400 malformed-JSON rejection**: truncated/invalid interaction JSON bytes rejected with an error status before constructing interaction models.

## Prototype Scope & Architectural Notes

`benchmarks/hikari_msgspec/` is a standalone experimental spike — not a complete replacement for Hikari's public model layer. It implements 89 `msgspec.Struct` types across 7 modules (`primitives.py`, `messages.py`, `interactions.py`, `guilds_stateless.py`, `guilds_full.py`, `outbound_messages.py`, `outbound_commands.py`) covering only the entities exercised by the 7 workflows.

Key architectural differences between `hikari_msgspec` and Hikari's production `attrs` + `EntityFactoryImpl` models:

- **Acyclic `gc=False` structs**: Prototype models carry data fields only — `.app` / `.shard` back-references and convenience REST helper methods (such as `message.respond()`) are omitted, eliminating reference cycles and cyclic-GC tracking overhead.
- **C-native tagged unions**: Polymorphic Discord types (guild channels, message components) use `tag_field="type"` with integer `tag` values so `msgspec` dispatches variants directly in C without Python dict lookups.
- **Zero-dict outbound encoding**: Outbound structs use `omit_defaults=True` and `msgspec.UNSET` sentinels so `msgspec.json.Encoder` writes compact JSON bytes straight from C struct slots with no intermediate `dict` allocations and no `enc_hook` callbacks.
- **`strict=False` C coercion**: Decoders use `strict=False` so Discord's string-encoded Snowflakes (`"12345"`) and stringified integer bitmasks coerce directly to `int` in C without Python `dec_hook` callbacks.
- **Bitfield representation tradeoff**: Composite bitmask fields use `typing.NewType(..., int)` aliases (`PermissionsBits`, `UserFlagBits`, `MessageFlagBits`, `ChannelFlagBits`, `GuildMemberFlagsBits`, `GuildSystemChannelFlagBits`) to stay completely inside C. Decoding composite bitmasks directly into stdlib `enum.IntFlag` invokes Python's `_missing_` loop on every combined value, and decoding into `hikari.internal.enums.Flag` requires a Python `dec_hook`. `verify_parity.py` includes a dedicated microbenchmark comparing all three approaches — including a hybrid design that stores raw `int` in C and exposes a lazy `@property` returning `hikari.Permissions`.

## `discord.py` Comparison Fairness Notes

`benchmarks/dpy_adapter.py` configures `discord.py` (`stdlib json`) and `discord.py[speed]` (`orjson`) to match Hikari's workload as closely as possible:

- **Identical wire payloads**: All 5 inbound workflows and the HTTP 400 reject test feed the exact same raw UTF-8 `bytes` buffers (`benchmarks/payloads.py`) to both libraries.
- **Full slash-command resolution**: `DiscordPyRunner` registers matching command definitions on an `app_commands.CommandTree` and accesses `inter.namespace` during `interaction_create` so `discord.py` performs full option and resolved-entity binding rather than skipping lazy resolution.
- **Per-workflow `ConnectionState` cache isolation**: Message, minimal-guild, and full-guild workflows each use a dedicated `ConnectionState` with `max_messages=None`. `guild_create_stateless` runs with `Intents(guilds=True)` and `MemberCacheFlags.none()`, while `guild_create_full` runs with `Intents.all()` and `MemberCacheFlags.all()`, clearing internal guild/emoji/sticker/user caches between iterations so each run constructs the full object graph from scratch.
- **UTF-8 wire byte parity**: Outbound benchmarks construct fresh `discord.Embed` + `discord.ui.View` components and serialize 20 localized `app_commands.Command` definitions to UTF-8 JSON bytes (`to_json(...).encode("utf-8")` for stdlib and `orjson.dumps(...)` for `discord.py[speed]`), matching the wire-bytes contract measured for Hikari.
