#!/usr/bin/env python3
"""Semantic parity, footprint, and bitflag decoding verification for Hikari vs msgspec.Struct.

Verifies that all benchmark variants produce semantically equivalent results across
all 7 workflows (plus malformed-JSON HTTP 400 rejection):

  1. stdlib json      + Hikari EntityFactoryImpl (attrs)
  2. orjson           + Hikari EntityFactoryImpl (attrs)  [when installed]
  3. msgspec (dict)   + Hikari EntityFactoryImpl (attrs)
  4. hikari_msgspec   (direct C-native msgspec.Struct(gc=False))

Also prints a per-entity `sys.getsizeof` & GC-tracking comparison table and a
bitflag decoding microbenchmark comparing stdlib `enum.IntFlag`, `hikari.Permissions`
via `dec_hook`, and C-native `int` fields with a lazy `@property`.
"""

from __future__ import annotations

import argparse
import collections
import datetime
import gc
import json
import pathlib
import statistics
import sys
import time
import typing
from unittest import mock

import msgspec
import msgspec.json

if __package__:
    from . import payloads
    from .hikari_msgspec import guilds_full
    from .hikari_msgspec import guilds_stateless
    from .hikari_msgspec import interactions
    from .hikari_msgspec import messages
    from .hikari_msgspec import outbound_commands
    from .hikari_msgspec import outbound_messages
    from .hikari_msgspec import primitives
else:
    _BENCH_DIR = str(pathlib.Path(__file__).resolve().parent)
    if _BENCH_DIR not in sys.path:
        sys.path.insert(0, _BENCH_DIR)
    import payloads
    from hikari_msgspec import guilds_full
    from hikari_msgspec import guilds_stateless
    from hikari_msgspec import interactions
    from hikari_msgspec import messages
    from hikari_msgspec import outbound_commands
    from hikari_msgspec import outbound_messages
    from hikari_msgspec import primitives

import hikari
from hikari.impl import entity_factory

# ---------------------------------------------------------------------------
# Parity helpers
# ---------------------------------------------------------------------------


def _assert_snowflake_eq(label: str, actual: typing.Any, expected: typing.Any) -> None:
    assert isinstance(actual, int) and not isinstance(actual, bool), (
        f"{label}: expected decoded Snowflake int, got {type(actual).__name__} ({actual!r})"
    )
    assert int(actual) == int(expected), f"{label}: mismatch {actual!r} != {expected!r}"


def _assert_datetime_eq(label: str, actual: typing.Any, expected: typing.Any) -> None:
    assert isinstance(actual, datetime.datetime), (
        f"{label}: expected datetime.datetime, got {type(actual).__name__} ({actual!r})"
    )
    assert isinstance(expected, datetime.datetime), (
        f"{label}: expected reference datetime.datetime, got {type(expected).__name__} ({expected!r})"
    )
    assert actual.tzinfo is not None, f"{label}: datetime is naive ({actual!r})"
    assert actual == expected, f"{label}: datetime mismatch {actual!r} != {expected!r}"


def _values(collection: typing.Any) -> list[typing.Any]:
    if isinstance(collection, typing.Mapping):
        return list(collection.values())
    return list(collection)


def _channel_type_int(ch: typing.Any) -> int:
    if hasattr(ch, "type"):
        return int(ch.type)
    cfg = getattr(ch, "__struct_config__", None)
    if cfg is not None and cfg.tag is not None:
        return int(cfg.tag)
    raise AssertionError(f"Cannot determine channel type for {type(ch).__name__}: {ch!r}")


def _member_user_id(member: typing.Any) -> int:
    if hasattr(member, "id") and member.id is not None:
        return int(member.id)
    if hasattr(member, "user") and member.user is not None:
        return int(member.user.id)
    raise AssertionError(f"Cannot determine member user id for {type(member).__name__}: {member!r}")


def _get_interaction_command_name(inter: typing.Any) -> str:
    name = getattr(inter, "command_name", None)
    if name is not None:
        return str(name)
    data = getattr(inter, "data", None)
    if data is not None and getattr(data, "name", None) is not None:
        return str(data.name)
    raise AssertionError(f"Cannot find command_name or data.name on {type(inter).__name__}")


def _get_interaction_options(inter: typing.Any) -> typing.Sequence[typing.Any]:
    if hasattr(inter, "options"):
        opts = inter.options
        return opts if opts is not None else ()
    data = getattr(inter, "data", None)
    if data is not None and hasattr(data, "options"):
        opts = data.options
        return opts if opts is not None else ()
    raise AssertionError(f"Cannot find options or data.options on {type(inter).__name__}")


def _get_interaction_resolved(inter: typing.Any) -> typing.Any:
    if hasattr(inter, "resolved"):
        return inter.resolved
    data = getattr(inter, "data", None)
    if data is not None and hasattr(data, "resolved"):
        return data.resolved
    raise AssertionError(f"Cannot find resolved or data.resolved on {type(inter).__name__}")


def _count_options_recursive(options: typing.Sequence[typing.Any] | None) -> int:
    if not options:
        return 0
    total = 0
    for opt in options:
        total += 1
        nested = getattr(opt, "options", None)
        if nested:
            total += _count_options_recursive(nested)
    return total


def _normalize_timestamp_str(ts: str) -> str:
    """Normalize RFC 3339 UTC timestamps (e.g. 'Z' vs '+00:00') to canonical ISO 8601."""
    dt = datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return dt.astimezone(datetime.UTC).isoformat()


def _normalize_outbound_json(obj: typing.Any, *, parent_key: str | None = None) -> typing.Any:
    if isinstance(obj, dict):
        return {k: _normalize_outbound_json(v, parent_key=k) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_normalize_outbound_json(item, parent_key=None) for item in obj]
    if isinstance(obj, str) and parent_key == "timestamp":
        return _normalize_timestamp_str(obj)
    return obj


def _find_json_diffs(expected: typing.Any, actual: typing.Any, path: str = "$", max_diffs: int = 12) -> list[str]:
    diffs: list[str] = []

    def _walk(exp: typing.Any, act: typing.Any, p: str) -> None:
        if len(diffs) >= max_diffs:
            return
        if type(exp) is not type(act):
            diffs.append(
                f"{p}: type mismatch expected={type(exp).__name__}({exp!r}) actual={type(act).__name__}({act!r})"
            )
            return
        if isinstance(exp, dict):
            exp_keys = set(exp.keys())
            act_keys = set(act.keys())
            missing = sorted(exp_keys - act_keys)
            extra = sorted(act_keys - exp_keys)
            if missing:
                diffs.append(f"{p}: missing keys {missing}")
            if extra:
                diffs.append(f"{p}: unexpected extra keys {extra}")
            for k in sorted(exp_keys & act_keys):
                _walk(exp[k], act[k], f"{p}.{k}")
        elif isinstance(exp, list):
            if len(exp) != len(act):
                diffs.append(f"{p}: list length mismatch expected={len(exp)} actual={len(act)}")
            for idx in range(min(len(exp), len(act))):
                _walk(exp[idx], act[idx], f"{p}[{idx}]")
        elif exp != act:
            diffs.append(f"{p}: value mismatch expected={exp!r} actual={act!r}")

    _walk(expected, actual, path)
    return diffs


def _assert_json_equivalent(label: str, expected_obj: typing.Any, actual_obj: typing.Any) -> None:
    norm_exp = _normalize_outbound_json(expected_obj)
    norm_act = _normalize_outbound_json(actual_obj)
    diffs = _find_json_diffs(norm_exp, norm_act)
    assert not diffs, f"{label}: JSON structure/value mismatch:\n  - " + "\n  - ".join(diffs)


# ---------------------------------------------------------------------------
# Individual parity checks (7 workflows + HTTP 400 rejection)
# ---------------------------------------------------------------------------


def verify_message_create(
    ef: entity_factory.EntityFactoryImpl, msg_frame_bytes: bytes
) -> tuple[hikari.Message, typing.Any]:
    hk_msgs = {c: ef.deserialize_message(payloads.LOADS_MAP[c](msg_frame_bytes)["d"]) for c in payloads.CODEC_ORDER}
    hk_msg = hk_msgs["msgspec"]
    for c in payloads.CODEC_ORDER:
        if c == "msgspec":
            continue
        assert hk_msgs[c].id == hk_msg.id
        assert hk_msgs[c].timestamp == hk_msg.timestamp
        assert hk_msgs[c].content == hk_msg.content

    ms_msg = messages.run_message_create(msg_frame_bytes)
    assert isinstance(ms_msg, msgspec.Struct), f"Expected msgspec.Struct, got {type(ms_msg)!r}"

    _assert_snowflake_eq("MESSAGE_CREATE.id", ms_msg.id, hk_msg.id)
    _assert_snowflake_eq("MESSAGE_CREATE.channel_id", ms_msg.channel_id, hk_msg.channel_id)
    _assert_snowflake_eq("MESSAGE_CREATE.guild_id", ms_msg.guild_id, hk_msg.guild_id)
    _assert_snowflake_eq("MESSAGE_CREATE.author.id", ms_msg.author.id, hk_msg.author.id)
    assert ms_msg.content == hk_msg.content, f"content mismatch: {ms_msg.content!r} != {hk_msg.content!r}"
    _assert_datetime_eq("MESSAGE_CREATE.timestamp", ms_msg.timestamp, hk_msg.timestamp)

    assert len(ms_msg.embeds) == len(hk_msg.embeds), f"embeds len {len(ms_msg.embeds)} != {len(hk_msg.embeds)}"
    assert len(ms_msg.attachments) == len(hk_msg.attachments), (
        f"attachments len {len(ms_msg.attachments)} != {len(hk_msg.attachments)}"
    )
    assert len(ms_msg.reactions) == len(hk_msg.reactions), (
        f"reactions len {len(ms_msg.reactions)} != {len(hk_msg.reactions)}"
    )
    assert len(ms_msg.components) == len(hk_msg.components), (
        f"components len {len(ms_msg.components)} != {len(hk_msg.components)}"
    )

    if hk_msg.embeds and hk_msg.embeds[0].timestamp is not None and ms_msg.embeds[0].timestamp is not None:
        _assert_datetime_eq(
            "MESSAGE_CREATE.embeds[0].timestamp", ms_msg.embeds[0].timestamp, hk_msg.embeds[0].timestamp
        )

    print(
        f"  [PASS] 1. MESSAGE_CREATE          | id={ms_msg.id} author={ms_msg.author.id} "
        f"ts={ms_msg.timestamp.isoformat()} embeds={len(ms_msg.embeds)} "
        f"att={len(ms_msg.attachments)} react={len(ms_msg.reactions)} comp={len(ms_msg.components)}"
    )
    return hk_msg, ms_msg


def verify_fetch_messages_100(ef: entity_factory.EntityFactoryImpl, history_100_bytes: bytes) -> None:
    hk_lists = {
        c: [ef.deserialize_message(m) for m in payloads.LOADS_MAP[c](history_100_bytes)] for c in payloads.CODEC_ORDER
    }
    hk_msgs = hk_lists["msgspec"]
    for c in payloads.CODEC_ORDER:
        if c == "msgspec":
            continue
        assert len(hk_lists[c]) == 100
        assert hk_lists[c][0].id == hk_msgs[0].id
        assert hk_lists[c][-1].id == hk_msgs[-1].id

    ms_msgs = messages.run_fetch_messages_100(history_100_bytes)
    assert len(hk_msgs) == 100, f"Expected 100 Hikari messages, got {len(hk_msgs)}"
    assert len(ms_msgs) == 100, f"Expected 100 msgspec messages, got {len(ms_msgs)}"

    for idx, (ms_m, hk_m) in enumerate(zip(ms_msgs, hk_msgs, strict=True)):
        _assert_snowflake_eq(f"fetch_100[{idx}].id", ms_m.id, hk_m.id)
        _assert_datetime_eq(f"fetch_100[{idx}].timestamp", ms_m.timestamp, hk_m.timestamp)

    print(
        f"  [PASS] 2. REST fetch_messages(100)| count={len(ms_msgs)} first_id={ms_msgs[0].id} last_id={ms_msgs[-1].id}"
    )


def verify_interaction_create(
    ef: entity_factory.EntityFactoryImpl, interaction_bytes: bytes, bad_json_bytes: bytes
) -> tuple[hikari.CommandInteraction, typing.Any]:
    hk_inters = {
        c: ef.deserialize_command_interaction(payloads.LOADS_MAP[c](interaction_bytes)) for c in payloads.CODEC_ORDER
    }
    hk_inter = hk_inters["msgspec"]
    for c in payloads.CODEC_ORDER:
        if c == "msgspec":
            continue
        assert hk_inters[c].id == hk_inter.id
        assert hk_inters[c].command_name == hk_inter.command_name

    ms_inter = interactions.run_interaction_create(interaction_bytes)
    assert isinstance(ms_inter, msgspec.Struct), f"Expected msgspec.Struct, got {type(ms_inter)!r}"

    _assert_snowflake_eq("INTERACTION.id", ms_inter.id, hk_inter.id)
    _assert_snowflake_eq("INTERACTION.application_id", ms_inter.application_id, hk_inter.application_id)
    _assert_snowflake_eq("INTERACTION.guild_id", ms_inter.guild_id, hk_inter.guild_id)
    assert ms_inter.token == hk_inter.token, f"token mismatch: {ms_inter.token!r} != {hk_inter.token!r}"
    assert str(ms_inter.locale) == str(hk_inter.locale), f"locale mismatch: {ms_inter.locale!r} != {hk_inter.locale!r}"

    ms_cmd_name = _get_interaction_command_name(ms_inter)
    assert ms_cmd_name == hk_inter.command_name, f"command_name mismatch: {ms_cmd_name!r} != {hk_inter.command_name!r}"

    hk_opts = _get_interaction_options(hk_inter)
    ms_opts = _get_interaction_options(ms_inter)
    assert len(ms_opts) == len(hk_opts), f"top-level options count mismatch: {len(ms_opts)} != {len(hk_opts)}"
    hk_total_opts = _count_options_recursive(hk_opts)
    ms_total_opts = _count_options_recursive(ms_opts)
    assert ms_total_opts == hk_total_opts, f"nested options count mismatch: {ms_total_opts} != {hk_total_opts}"
    assert len(ms_opts[0].options) == len(hk_opts[0].options), (
        f"subcommand options count mismatch: {len(ms_opts[0].options)} != {len(hk_opts[0].options)}"
    )

    hk_res = _get_interaction_resolved(hk_inter)
    ms_res = _get_interaction_resolved(ms_inter)
    assert hk_res is not None and ms_res is not None, "resolved payload should not be None"
    assert len(ms_res.users) == len(hk_res.users), f"resolved.users len {len(ms_res.users)} != {len(hk_res.users)}"
    assert len(ms_res.roles) == len(hk_res.roles), f"resolved.roles len {len(ms_res.roles)} != {len(hk_res.roles)}"
    assert len(ms_res.channels) == len(hk_res.channels), (
        f"resolved.channels len {len(ms_res.channels)} != {len(hk_res.channels)}"
    )
    assert len(ms_inter.entitlements) == len(hk_inter.entitlements), (
        f"entitlements len {len(ms_inter.entitlements)} != {len(hk_inter.entitlements)}"
    )

    # Malformed JSON HTTP 400 rejection parity across all variants
    for c in payloads.CODEC_ORDER:
        try:
            pl = payloads.LOADS_MAP[c](bad_json_bytes)
            _ = int(pl["type"])
            status = 200
        except Exception:
            status = 400
        assert status == 400, f"Hikari ({c}) failed to reject malformed JSON with 400"

    ms_400_status = interactions.run_interaction_400_reject(bad_json_bytes)
    assert ms_400_status == 400, f"interactions.run_interaction_400_reject returned {ms_400_status!r}, expected 400"

    print(
        f"  [PASS] 3. INTERACTION_CREATE      | id={ms_inter.id} cmd={ms_cmd_name!r} "
        f"opts={len(ms_opts)}/{ms_total_opts} "
        f"resolved=({len(ms_res.users)}u/{len(ms_res.roles)}r/{len(ms_res.channels)}c) "
        f"entitlements={len(ms_inter.entitlements)} reject400={ms_400_status}"
    )
    return hk_inter, ms_inter


def verify_guild_stateless(
    ef: entity_factory.EntityFactoryImpl, guild_create_bytes: bytes
) -> tuple[hikari.GatewayGuild, typing.Any]:
    bot_snowflake = hikari.Snowflake(payloads.BOT_USER_ID)
    hk_guilds = {
        c: ef.deserialize_gateway_guild(payloads.LOADS_MAP[c](guild_create_bytes)["d"], user_id=bot_snowflake).guild()
        for c in payloads.CODEC_ORDER
    }
    hk_guild = hk_guilds["msgspec"]
    for c in payloads.CODEC_ORDER:
        if c == "msgspec":
            continue
        assert hk_guilds[c].id == hk_guild.id
        assert hk_guilds[c].joined_at == hk_guild.joined_at

    ms_guild = guilds_stateless.run_guild_stateless(guild_create_bytes)
    assert isinstance(ms_guild, msgspec.Struct), f"Expected msgspec.Struct, got {type(ms_guild)!r}"

    _assert_snowflake_eq("GUILD_STATELESS.id", ms_guild.id, hk_guild.id)
    assert ms_guild.name == hk_guild.name, f"guild name mismatch: {ms_guild.name!r} != {hk_guild.name!r}"
    _assert_snowflake_eq("GUILD_STATELESS.owner_id", ms_guild.owner_id, hk_guild.owner_id)
    assert ms_guild.member_count == hk_guild.member_count, (
        f"member_count mismatch: {ms_guild.member_count!r} != {hk_guild.member_count!r}"
    )
    _assert_datetime_eq("GUILD_STATELESS.joined_at", ms_guild.joined_at, hk_guild.joined_at)
    assert str(ms_guild.preferred_locale) == str(hk_guild.preferred_locale), (
        f"preferred_locale mismatch: {ms_guild.preferred_locale!r} != {hk_guild.preferred_locale!r}"
    )
    assert int(ms_guild.premium_tier) == int(hk_guild.premium_tier), (
        f"premium_tier mismatch: {ms_guild.premium_tier!r} != {hk_guild.premium_tier!r}"
    )

    print(
        f"  [PASS] 4. GUILD_CREATE (Stateless)| id={ms_guild.id} name={ms_guild.name!r} "
        f"members={ms_guild.member_count} tier={int(ms_guild.premium_tier)} locale={str(ms_guild.preferred_locale)}"
    )
    return hk_guild, ms_guild


def verify_guild_full_cache(
    ef: entity_factory.EntityFactoryImpl, guild_create_bytes: bytes
) -> tuple[tuple[typing.Any, ...], tuple[typing.Any, ...]]:
    hk_full_map = {
        c: payloads.full_materialize_hikari_guild(
            ef, payloads.LOADS_MAP[c](guild_create_bytes)["d"], payloads.BOT_USER_ID
        )
        for c in payloads.CODEC_ORDER
    }
    hk_full = hk_full_map["msgspec"]
    for c in payloads.CODEC_ORDER:
        if c == "msgspec":
            continue
        assert [len(x) for x in hk_full_map[c][1:]] == [len(x) for x in hk_full[1:]]

    ms_full = guilds_full.run_guild_full_cache(guild_create_bytes)
    assert isinstance(ms_full, tuple) and len(ms_full) == 9, (
        f"Expected 9-tuple from run_guild_full_cache, got {type(ms_full).__name__}"
    )

    (hk_guild, hk_roles, hk_emojis, hk_stickers, hk_channels, hk_threads, hk_members, hk_presences, hk_voices) = hk_full
    (ms_guild, ms_roles, ms_emojis, ms_stickers, ms_channels, ms_threads, ms_members, ms_presences, ms_voices) = ms_full

    _assert_snowflake_eq("GUILD_FULL.guild.id", ms_guild.id, hk_guild.id)
    _assert_datetime_eq("GUILD_FULL.guild.joined_at", ms_guild.joined_at, hk_guild.joined_at)

    expected_counts = (
        ("roles", 40, hk_roles, ms_roles),
        ("emojis", 100, hk_emojis, ms_emojis),
        ("stickers", 10, hk_stickers, ms_stickers),
        ("channels", 50, hk_channels, ms_channels),
        ("threads", 15, hk_threads, ms_threads),
        ("members", 1000, hk_members, ms_members),
        ("presences", 250, hk_presences, ms_presences),
        ("voice_states", 100, hk_voices, ms_voices),
    )
    for field_name, expected_n, hk_col, ms_col in expected_counts:
        assert len(hk_col) == expected_n, f"Hikari {field_name}: expected {expected_n}, got {len(hk_col)}"
        assert len(ms_col) == expected_n, f"msgspec {field_name}: expected {expected_n}, got {len(ms_col)}"

    # Verify polymorphic channel decoding & exact type distribution
    hk_ch_by_id = {int(c.id): c for c in _values(hk_channels)}
    ms_ch_by_id = {int(c.id): c for c in _values(ms_channels)}
    assert set(ms_ch_by_id.keys()) == set(hk_ch_by_id.keys()), "Channel ID sets differ!"

    hk_ch_dist = collections.Counter(_channel_type_int(c) for c in hk_ch_by_id.values())
    ms_ch_dist = collections.Counter(_channel_type_int(c) for c in ms_ch_by_id.values())
    assert ms_ch_dist == hk_ch_dist, f"Channel type distribution mismatch: {ms_ch_dist} != {hk_ch_dist}"

    ms_ch_classes = {type(c) for c in ms_ch_by_id.values()}
    assert len(ms_ch_classes) >= len(hk_ch_dist), (
        f"Expected polymorphic channel structs (>= {len(hk_ch_dist)} distinct classes), "
        f"got {len(ms_ch_classes)}: {[cls.__name__ for cls in ms_ch_classes]}"
    )

    for ch_id, hk_ch in hk_ch_by_id.items():
        ms_ch = ms_ch_by_id[ch_id]
        assert _channel_type_int(ms_ch) == _channel_type_int(hk_ch), (
            f"Channel {ch_id} type mismatch: {_channel_type_int(ms_ch)} != {_channel_type_int(hk_ch)}"
        )
        assert ms_ch.name == hk_ch.name, f"Channel {ch_id} name mismatch: {ms_ch.name!r} != {hk_ch.name!r}"

    # Verify member IDs & joined_at datetime parity
    hk_mem_by_id = {_member_user_id(m): m for m in _values(hk_members)}
    ms_mem_by_id = {_member_user_id(m): m for m in _values(ms_members)}
    assert set(ms_mem_by_id.keys()) == set(hk_mem_by_id.keys()), "Member user ID sets differ!"

    for uid, hk_mem in hk_mem_by_id.items():
        ms_mem = ms_mem_by_id[uid]
        _assert_datetime_eq(f"GUILD_FULL.member[{uid}].joined_at", ms_mem.joined_at, hk_mem.joined_at)

    ch_summary = ", ".join(f"type {k}:{v}" for k, v in sorted(ms_ch_dist.items()))
    print(
        f"  [PASS] 5. GUILD_CREATE (FullCache)| roles=40 emojis=100 stickers=10 channels=50 ({ch_summary}; "
        f"{len(ms_ch_classes)} classes) threads=15 members=1000 presences=250 voice=100"
    )
    return hk_full, ms_full


def verify_outbound_rich_message(ef: entity_factory.EntityFactoryImpl, fixtures: payloads.BenchmarkFixtures) -> None:
    expected_rich_obj = json.loads(fixtures.outbound_rich_expected_bytes)

    for c in payloads.CODEC_ORDER:
        hk_rich_bytes = payloads.DUMPS_MAP[c](payloads.build_hikari_rich_message_body(ef, fixtures.embed_obj))
        _assert_json_equivalent(f"Hikari ({c}) outbound_rich_message", expected_rich_obj, json.loads(hk_rich_bytes))

    ms_rich_bytes = outbound_messages.run_outbound_rich_message()
    assert isinstance(ms_rich_bytes, (bytes, bytearray)), (
        f"run_outbound_rich_message must return bytes, got {type(ms_rich_bytes).__name__}"
    )
    _assert_json_equivalent("hikari_msgspec outbound_rich_message", expected_rich_obj, json.loads(ms_rich_bytes))

    print(
        f"  [PASS] 6. Outbound Rich Message   | expected={len(fixtures.outbound_rich_expected_bytes)}B "
        f"msgspec={len(ms_rich_bytes)}B (exact JSON parity)"
    )


def verify_outbound_bulk_commands(ef: entity_factory.EntityFactoryImpl, fixtures: payloads.BenchmarkFixtures) -> None:
    expected_cmds_obj = json.loads(fixtures.outbound_cmds_expected_bytes)

    for c in payloads.CODEC_ORDER:
        hk_cmds_bytes = payloads.DUMPS_MAP[c](payloads.build_hikari_bulk_commands_list(ef, fixtures.cmd_builders))
        _assert_json_equivalent(f"Hikari ({c}) outbound_bulk_commands", expected_cmds_obj, json.loads(hk_cmds_bytes))

    ms_cmds_bytes = outbound_commands.run_outbound_bulk_commands()
    assert isinstance(ms_cmds_bytes, (bytes, bytearray)), (
        f"run_outbound_bulk_commands must return bytes, got {type(ms_cmds_bytes).__name__}"
    )
    ms_cmds_obj = json.loads(ms_cmds_bytes)
    assert isinstance(ms_cmds_obj, list) and len(ms_cmds_obj) == 20, (
        f"Expected 20 outbound commands, got {type(ms_cmds_obj).__name__}"
    )
    _assert_json_equivalent("hikari_msgspec outbound_bulk_commands", expected_cmds_obj, ms_cmds_obj)

    print(
        f"  [PASS] 7. Outbound 20x Commands   | expected={len(fixtures.outbound_cmds_expected_bytes)}B "
        f"msgspec={len(ms_cmds_bytes)}B (exact JSON parity, 20 commands)"
    )


# ---------------------------------------------------------------------------
# Per-entity shallow memory & GC tracking comparison
# ---------------------------------------------------------------------------


def print_sizeof_comparison(
    hk_msg: hikari.Message,
    ms_msg: typing.Any,
    hk_inter: hikari.CommandInteraction,
    ms_inter: typing.Any,
    hk_full: tuple[typing.Any, ...],
    ms_full: tuple[typing.Any, ...],
) -> None:
    (hk_guild, hk_roles, hk_emojis, hk_stickers, hk_channels, hk_threads, hk_members, hk_presences, hk_voices) = hk_full
    (ms_guild, ms_roles, ms_emojis, ms_stickers, ms_channels, ms_threads, ms_members, ms_presences, ms_voices) = ms_full

    hk_ch_by_type = {_channel_type_int(c): c for c in _values(hk_channels)}
    ms_ch_by_type = {_channel_type_int(c): c for c in _values(ms_channels)}

    pairs: list[tuple[str, typing.Any, typing.Any]] = [
        ("Message", hk_msg, ms_msg),
        ("User (author)", hk_msg.author, ms_msg.author),
        ("Embed", hk_msg.embeds[0], ms_msg.embeds[0]),
        ("Attachment", hk_msg.attachments[0], ms_msg.attachments[0]),
        ("Reaction", hk_msg.reactions[0], ms_msg.reactions[0]),
        ("CommandInteraction", hk_inter, ms_inter),
        ("GatewayGuild", hk_guild, ms_guild),
        ("Role", _values(hk_roles)[0], _values(ms_roles)[0]),
        ("Emoji", _values(hk_emojis)[0], _values(ms_emojis)[0]),
        ("Sticker", _values(hk_stickers)[0], _values(ms_stickers)[0]),
        ("GuildTextChannel", hk_ch_by_type[0], ms_ch_by_type[0]),
        ("GuildVoiceChannel", hk_ch_by_type[2], ms_ch_by_type[2]),
        ("GuildCategory", hk_ch_by_type[4], ms_ch_by_type[4]),
        ("GuildNewsChannel", hk_ch_by_type[5], ms_ch_by_type[5]),
        ("ThreadChannel", _values(hk_threads)[0], _values(ms_threads)[0]),
        ("Member", _values(hk_members)[0], _values(ms_members)[0]),
        ("MemberPresence", _values(hk_presences)[0], _values(ms_presences)[0]),
        ("VoiceState", _values(hk_voices)[0], _values(ms_voices)[0]),
    ]

    print("\n=== Per-Entity Shallow Memory Footprint (`sys.getsizeof`) & GC Tracking ===")
    header = (
        f"{'Entity':<20} | {'Hikari (attrs)':<22} {'B':>4} {'GC':>4} | "
        f"{'msgspec.Struct':<22} {'B':>4} {'GC':>4} | {'Delta':>6} {'Save':>7}"
    )
    sep = "-" * len(header)
    print(header)
    print(sep)

    total_hk = 0
    total_ms = 0
    for label, hk_obj, ms_obj in pairs:
        hk_sz = sys.getsizeof(hk_obj)
        ms_sz = sys.getsizeof(ms_obj)
        hk_gc = "yes" if gc.is_tracked(hk_obj) else "no"
        ms_gc = "yes" if gc.is_tracked(ms_obj) else "no"
        delta = ms_sz - hk_sz
        save_pct = ((hk_sz - ms_sz) / hk_sz) * 100.0 if hk_sz else 0.0
        total_hk += hk_sz
        total_ms += ms_sz
        print(
            f"{label:<20} | {type(hk_obj).__name__:<22} {hk_sz:>4} {hk_gc:>4} | "
            f"{type(ms_obj).__name__:<22} {ms_sz:>4} {ms_gc:>4} | {delta:>+6} {save_pct:>+6.1f}%"
        )

    print(sep)
    total_delta = total_ms - total_hk
    total_save = ((total_hk - total_ms) / total_hk) * 100.0 if total_hk else 0.0
    print(
        f"{'TOTAL (18 samples)':<20} | {'':<22} {total_hk:>4} {'':>4} | "
        f"{'':<22} {total_ms:>4} {'':>4} | {total_delta:>+6} {total_save:>+6.1f}%"
    )


# ---------------------------------------------------------------------------
# Bitflag decoding microbenchmark
# ---------------------------------------------------------------------------


class _RoleStdlibIntFlag(msgspec.Struct, gc=False):
    id: int
    permissions: primitives.Permissions


class _RoleHikariFlag(msgspec.Struct, gc=False):
    id: int
    permissions: hikari.Permissions


class _RoleLazyIntFlag(msgspec.Struct, gc=False):
    id: int
    permissions_bits: int = msgspec.field(name="permissions")

    @property
    def permissions(self) -> hikari.Permissions:
        return hikari.Permissions(self.permissions_bits)


def _hikari_flag_dec_hook(tp: type[typing.Any], obj: typing.Any) -> typing.Any:
    if tp is hikari.Permissions:
        return hikari.Permissions(int(obj))
    raise TypeError(f"Unsupported type: {tp}")


def run_flag_decoding_microbenchmark(count: int = 500, rounds: int = 25) -> None:
    """Compare bitflag decoding strategies for Discord stringified permission bitmasks."""
    sample_masks = ("66321471", "1071698660929", "2147483647", "1099511627775", "1024")
    raw = msgspec.json.encode(
        [{"id": str(41771983423143936 + i), "permissions": sample_masks[i % len(sample_masks)]} for i in range(count)]
    )

    dec_stdlib = msgspec.json.Decoder(list[_RoleStdlibIntFlag], strict=False).decode
    dec_hikari = msgspec.json.Decoder(list[_RoleHikariFlag], strict=False, dec_hook=_hikari_flag_dec_hook).decode
    dec_lazy = msgspec.json.Decoder(list[_RoleLazyIntFlag], strict=False).decode

    # Parity check across all three strategies
    r_stdlib = dec_stdlib(raw)
    r_hikari = dec_hikari(raw)
    r_lazy = dec_lazy(raw)
    for a, b, c in zip(r_stdlib, r_hikari, r_lazy, strict=True):
        assert int(a.permissions) == int(b.permissions) == int(c.permissions)
        assert isinstance(b.permissions, hikari.Permissions)
        assert isinstance(c.permissions, hikari.Permissions)

    def _bench(fn: typing.Callable[[], typing.Any], loops: int = 10) -> float:
        for _ in range(3):
            fn()
        samples_us: list[float] = []
        gc_was_enabled = gc.isenabled()
        gc.disable()
        try:
            for _ in range(rounds):
                t0 = time.perf_counter_ns()
                for _ in range(loops):
                    fn()
                elapsed_ns = time.perf_counter_ns() - t0
                samples_us.append((elapsed_ns / loops) / 1000.0)
        finally:
            if gc_was_enabled:
                gc.enable()
        return statistics.median(samples_us)

    def _decode_lazy_and_materialize() -> list[hikari.Permissions]:
        return [item.permissions for item in dec_lazy(raw)]

    t_stdlib = _bench(lambda: dec_stdlib(raw))
    t_hikari = _bench(lambda: dec_hikari(raw))
    t_lazy_decode = _bench(lambda: dec_lazy(raw))
    t_lazy_access = _bench(_decode_lazy_and_materialize)

    print(f"\n=== Bitflag Decoding Microbenchmark ({count} permission bitmasks, median of {rounds} rounds) ===")
    rows = (
        ("1. stdlib enum.IntFlag (strict=False)", t_stdlib),
        ("2. hikari.Permissions (via dec_hook)", t_hikari),
        ("3. C-native int + lazy @property (decode)", t_lazy_decode),
        ("3b. C-native int + lazy @property (decode+access)", t_lazy_access),
    )
    header = f"{'Strategy':<50} | {'Batch (us)':>10} | {'Per item (ns)':>13} | {'vs IntFlag':>10}"
    sep = "-" * len(header)
    print(header)
    print(sep)
    for label, us in rows:
        ns_per_item = (us * 1000.0) / count
        speedup = t_stdlib / us if us > 0 else 0.0
        print(f"{label:<50} | {us:>10.2f} | {ns_per_item:>13.1f} | {speedup:>9.2f}x")


def _parse_args(argv: typing.Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify semantic parity and entity footprint between Hikari (attrs) and msgspec.Struct."
    )
    parser.add_argument(
        "--bench-flags",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Run the bitflag decoding microbenchmark after parity checks (default: enabled).",
    )
    return parser.parse_args(argv)


def main(argv: typing.Sequence[str] | None = None) -> None:
    args = _parse_args(argv)

    app = mock.Mock()
    ef = entity_factory.EntityFactoryImpl(app)

    print("Generating deterministic in-memory fixtures...")
    fixtures = payloads.build_fixtures(ef)
    codecs_str = ", ".join(payloads.CODEC_ORDER)
    print(f"Active Hikari codecs: {codecs_str} (+ hikari_msgspec Struct)")

    print("\n=== Running Semantic Parity & Fairness Verification (7 Workflows + HTTP 400) ===")
    hk_msg, ms_msg = verify_message_create(ef, fixtures.msg_bytes)
    verify_fetch_messages_100(ef, fixtures.history_100_bytes)
    hk_inter, ms_inter = verify_interaction_create(ef, fixtures.interaction_bytes, fixtures.bad_json_bytes)
    verify_guild_stateless(ef, fixtures.guild_create_bytes)
    hk_full, ms_full = verify_guild_full_cache(ef, fixtures.guild_create_bytes)
    verify_outbound_rich_message(ef, fixtures)
    verify_outbound_bulk_commands(ef, fixtures)

    print_sizeof_comparison(hk_msg, ms_msg, hk_inter, ms_inter, hk_full, ms_full)

    if args.bench_flags:
        run_flag_decoding_microbenchmark()

    print("\nALL PARITY & FAIRNESS CHECKS PASSED!")


if __name__ == "__main__":
    main()
