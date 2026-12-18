"""Deterministic in-memory Discord payloads and Hikari codec helpers for benchmarks."""

from __future__ import annotations

__all__: typing.Sequence[str] = (
    "BOT_USER_ID",
    "CODEC_ORDER",
    "DUMPS_MAP",
    "HAS_ORJSON",
    "LOADS_MAP",
    "BenchmarkFixtures",
    "build_fixtures",
    "build_hikari_bulk_commands_list",
    "build_hikari_rich_message_body",
    "full_materialize_hikari_guild",
    "make_hikari_slash_command_builders",
    "make_interaction_payload",
    "make_large_guild_create",
    "make_member",
    "make_outbound_embed",
    "make_rich_message",
    "make_user",
    "msgspec_dumps",
    "msgspec_loads",
    "orjson_dumps",
    "orjson_loads",
    "stdlib_dumps",
    "stdlib_loads",
)

import dataclasses
import datetime
import json
import typing

import hikari
from hikari.impl import entity_factory
from hikari.impl import special_endpoints
from hikari.internal import data_binding

try:
    import orjson
except ModuleNotFoundError:
    orjson = None  # type: ignore[assignment]

BOT_USER_ID: int = 115590097100865541

_JSON_SEPARATORS: typing.Final[tuple[str, str]] = (",", ":")


def stdlib_dumps(obj: typing.Any) -> bytes:
    """Serialize a JSON-compatible object to compact UTF-8 bytes with stdlib json."""
    return json.dumps(obj, separators=_JSON_SEPARATORS).encode("utf-8")


stdlib_loads: typing.Callable[[bytes | str], typing.Any] = json.loads

HAS_ORJSON: bool = orjson is not None

orjson_loads: typing.Callable[[bytes | str], typing.Any] | None
orjson_dumps: typing.Callable[[typing.Any], bytes] | None

if orjson is not None:
    orjson_loads = orjson.loads

    def orjson_dumps(obj: typing.Any) -> bytes:
        """Serialize a JSON-compatible object to UTF-8 bytes with orjson."""
        return orjson.dumps(obj, option=orjson.OPT_NON_STR_KEYS)
else:
    orjson_loads = None
    orjson_dumps = None

msgspec_loads: data_binding.JSONDecoder = data_binding.default_json_loads
msgspec_dumps: data_binding.JSONEncoder = data_binding.default_json_dumps

CODEC_ORDER: tuple[str, ...] = ("stdlib", "orjson", "msgspec") if HAS_ORJSON else ("stdlib", "msgspec")

LOADS_MAP: dict[str, typing.Callable[[bytes | str], typing.Any]] = {
    "stdlib": stdlib_loads,
    **({"orjson": orjson_loads} if orjson_loads is not None else {}),
    "msgspec": msgspec_loads,
}

DUMPS_MAP: dict[str, typing.Callable[[typing.Any], bytes]] = {
    "stdlib": stdlib_dumps,
    **({"orjson": orjson_dumps} if orjson_dumps is not None else {}),
    "msgspec": msgspec_dumps,
}


def make_user(idx: int) -> dict[str, typing.Any]:
    """Build a deterministic Discord user JSON object."""
    return {
        "id": str(BOT_USER_ID + idx),
        "username": f"discord_user_{idx:04d}",
        "global_name": f"User {idx}",
        "avatar": f"b3b24c6d7cbcdec129d5d5370670{idx:04x}",
        "banner": None if idx % 3 else f"a_221313e1e2ed1234567890ab{idx:04x}",
        "accent_color": 0x5865F2 if idx % 2 == 0 else None,
        "discriminator": "0",
        "bot": (idx % 17 == 0),
        "system": False,
        "public_flags": 4194432 if idx % 5 == 0 else 64,
    }


def make_member(idx: int, *, include_user: bool = True) -> dict[str, typing.Any]:
    """Build a deterministic Discord guild member JSON object."""
    payload: dict[str, typing.Any] = {
        "nick": f"Nick_{idx}" if idx % 2 == 0 else None,
        "roles": [str(41771983423143936 + (idx % 12)), str(41771983423143950 + (idx % 8))],
        "joined_at": "2023-05-17T06:26:56.936000+00:00",
        "premium_since": "2024-01-12T18:10:04.120000+00:00" if idx % 4 == 0 else None,
        "avatar": None,
        "deaf": False,
        "mute": False,
        "pending": False,
        "communication_disabled_until": None,
        "flags": 1,
    }
    if include_user:
        payload["user"] = make_user(idx)
    return payload


def make_rich_message(idx: int = 0) -> dict[str, typing.Any]:
    """Build a deterministic rich Discord message payload with embed, attachment, reaction, and components."""
    msg_id = str(1290456789012345678 + idx)
    author = make_user(idx % 50)
    member = make_member(idx % 50, include_user=False)
    return {
        "id": msg_id,
        "channel_id": "947643783913308301",
        "channel_type": 0,
        "guild_id": "265828729970753537",
        "author": author,
        "member": member,
        "content": (
            f"Deploy #{idx} finished cleanly on shard-02: checked 148 guilds, "
            "latency 34ms, cache hit ratio 99.4%. See summary below."
        ),
        "timestamp": "2026-11-18T14:22:16.510000+00:00",
        "edited_timestamp": "2026-11-18T14:23:01.125000+00:00" if idx % 3 == 0 else None,
        "tts": False,
        "mention_everyone": False,
        "mentions": [
            {
                "id": str(BOT_USER_ID + ((idx + 1) % 50)),
                "username": f"reviewer_{idx % 10}",
                "avatar": "129387dskjafhasf0011223344556677",
                "discriminator": "0",
            }
        ],
        "mention_roles": ["41771983423143936"],
        "mention_channels": [
            {"id": "947643783913308301", "guild_id": "265828729970753537", "type": 0, "name": "deployments"}
        ],
        "attachments": [
            {
                "id": str(690922406474154014 + idx),
                "filename": f"metrics_{idx}.png",
                "title": "Metrics Snapshot",
                "description": "Throughput chart",
                "content_type": "image/png",
                "size": 184320,
                "url": f"https://cdn.discordapp.com/attachments/947643783913308301/690922406474154014/metrics_{idx}.png",
                "proxy_url": f"https://media.discordapp.net/attachments/947643783913308301/690922406474154014/metrics_{idx}.png",
                "width": 1280,
                "height": 720,
                "ephemeral": False,
            }
        ],
        "embeds": [
            {
                "title": f"Release Status — Build #{1400 + idx}",
                "type": "rich",
                "description": "All shard workers healthy. Zero dropped frames in the last 15 minutes.",
                "url": "https://github.com/hikari-py/hikari",
                "timestamp": "2026-11-18T14:22:16.000000+00:00",
                "color": 0x5865F2,
                "footer": {
                    "text": "hikari-gateway · cluster eu-central-1",
                    "icon_url": "https://cdn.discordapp.com/icons/265828729970753537/1a2b3c4d.png",
                },
                "thumbnail": {
                    "url": "https://cdn.discordapp.com/icons/265828729970753537/1a2b3c4d.png",
                    "width": 128,
                    "height": 128,
                },
                "author": {
                    "name": "Deployment Monitor",
                    "url": "https://github.com/hikari-py/hikari",
                    "icon_url": "https://cdn.discordapp.com/avatars/115590097100865541/b3b24c6d7cbcdec129d5d53706700000.png",
                },
                "fields": [
                    {"name": "Shard Latency", "value": "34.2 ms", "inline": True},
                    {"name": "Events / min", "value": "18,420", "inline": True},
                    {"name": "Memory RSS", "value": "142.8 MiB", "inline": True},
                    {"name": "Queue Depth", "value": "0 pending", "inline": True},
                ],
            }
        ],
        "reactions": [
            {
                "emoji": {"id": "691225175349395456", "name": "hikari_check", "animated": False},
                "count": 14,
                "count_details": {"burst": 2, "normal": 12},
                "me": True,
                "me_burst": False,
                "burst_colors": ["#5865F2", "#1E9AE0"],
            }
        ],
        "pinned": False,
        "type": 0,
        "flags": 0,
        "components": [
            {
                "type": 1,
                "id": 1,
                "components": [
                    {
                        "type": 2,
                        "id": 2,
                        "style": 1,
                        "label": "Inspect Logs",
                        "custom_id": f"inspect_{idx}",
                        "disabled": False,
                    },
                    {
                        "type": 2,
                        "id": 3,
                        "style": 2,
                        "label": "Acknowledge",
                        "custom_id": f"ack_{idx}",
                        "disabled": False,
                    },
                    {
                        "type": 2,
                        "id": 4,
                        "style": 5,
                        "label": "Dashboard",
                        "url": "https://github.com/hikari-py/hikari",
                        "disabled": False,
                    },
                ],
            }
        ],
    }


def make_interaction_payload() -> dict[str, typing.Any]:
    """Build a deterministic slash command interaction payload with nested options and resolved entities."""
    user0 = make_user(0)
    user1 = make_user(1)
    member0 = make_member(0, include_user=True)
    member0["permissions"] = "2147483647"
    member1 = make_member(1, include_user=False)
    member1["permissions"] = "1071698660929"
    return {
        "id": "1349019023901209344",
        "type": 2,
        "guild_id": "265828729970753537",
        "data": {
            "id": "1243123123123123123",
            "name": "moderation",
            "type": 1,
            "options": [
                {
                    "name": "timeout",
                    "type": 1,
                    "options": [
                        {"name": "target", "type": 6, "value": user1["id"]},
                        {"name": "duration_minutes", "type": 4, "value": 30},
                        {"name": "reason", "type": 3, "value": "Repeated spam in #general"},
                        {"name": "silent", "type": 5, "value": False},
                    ],
                }
            ],
            "guild_id": "265828729970753537",
            "resolved": {
                "users": {user1["id"]: user1},
                "members": {user1["id"]: member1},
                "roles": {
                    "41771983423143936": {
                        "id": "41771983423143936",
                        "name": "Moderators",
                        "color": 3447003,
                        "hoist": True,
                        "position": 5,
                        "permissions": "66321471",
                        "managed": False,
                        "mentionable": False,
                    }
                },
                "channels": {
                    "947643783913308301": {
                        "id": "947643783913308301",
                        "name": "general",
                        "type": 0,
                        "permissions": "2147483647",
                    }
                },
            },
        },
        "channel": {
            "id": "947643783913308301",
            "guild_id": "265828729970753537",
            "name": "general",
            "type": 0,
            "position": 1,
            "permission_overwrites": [],
            "rate_limit_per_user": 0,
            "nsfw": False,
            "topic": "General discussion",
            "last_message_id": "1290456789012345678",
            "parent_id": "947643783913308300",
            "flags": 0,
        },
        "member": member0,
        "token": "aW50ZXJhY3Rpb25fdG9rZW5fYmVuY2htYXJrX3BheWxvYWRfZXhhbXBsZV8xMjM0NTY3ODkw",
        "locale": "de",
        "guild_locale": "en-US",
        "version": 1,
        "application_id": str(BOT_USER_ID),
        "app_permissions": "1099511627775",
        "entitlements": [
            {
                "id": "1269696969696969696",
                "sku_id": "1242042042042042042",
                "application_id": str(BOT_USER_ID),
                "type": 8,
                "deleted": False,
                "starts_at": "2026-09-14T17:00:18.704163+00:00",
                "ends_at": "2026-10-14T17:00:18.704163+00:00",
                "user_id": user0["id"],
                "guild_id": "265828729970753537",
                "subscription_id": "1201965383592640921",
            }
        ],
        "authorizing_integration_owners": {"0": "265828729970753537"},
        "context": 0,
        "attachment_size_limit": 26214400,
    }


def make_large_guild_create(bot_user_id: int = BOT_USER_ID) -> dict[str, typing.Any]:
    """Build a deterministic 1,000-member GUILD_CREATE gateway dispatch frame."""
    guild_id = "265828729970753537"
    perm_overwrite = {"id": "41771983423143936", "type": 0, "allow": "1024", "deny": "2048"}

    channels: list[dict[str, typing.Any]] = []
    for i in range(50):
        ch_id = str(947643783913308000 + i)
        if i % 10 == 0:
            channels.append(
                {
                    "id": ch_id,
                    "guild_id": guild_id,
                    "name": f"Category-{i // 10}",
                    "type": 4,
                    "position": i,
                    "permission_overwrites": [perm_overwrite],
                    "nsfw": False,
                    "flags": 0,
                }
            )
        elif i % 5 == 1:
            channels.append(
                {
                    "id": ch_id,
                    "guild_id": guild_id,
                    "name": f"voice-room-{i}",
                    "type": 2,
                    "nsfw": False,
                    "position": i,
                    "permission_overwrites": [perm_overwrite],
                    "bitrate": 64000,
                    "user_limit": 20,
                    "rtc_region": "rotterdam",
                    "parent_id": str(947643783913308000 + (i // 10) * 10),
                    "video_quality_mode": 1,
                    "flags": 0,
                }
            )
        elif i % 7 == 2:
            channels.append(
                {
                    "id": ch_id,
                    "guild_id": guild_id,
                    "name": f"announcements-{i}",
                    "type": 5,
                    "position": i,
                    "permission_overwrites": [perm_overwrite],
                    "nsfw": False,
                    "topic": f"News channel {i}",
                    "last_message_id": str(1290456789012345000 + i),
                    "parent_id": str(947643783913308000 + (i // 10) * 10),
                    "last_pin_timestamp": "2026-05-27T15:58:51.545252+00:00",
                    "default_auto_archive_duration": 4320,
                    "flags": 0,
                }
            )
        else:
            channels.append(
                {
                    "id": ch_id,
                    "guild_id": guild_id,
                    "name": f"channel-{i}",
                    "type": 0,
                    "position": i,
                    "permission_overwrites": [perm_overwrite],
                    "rate_limit_per_user": 0,
                    "nsfw": False,
                    "topic": f"Discussion channel #{i}",
                    "last_message_id": str(1290456789012345000 + i),
                    "last_pin_timestamp": "2026-05-27T15:58:51.545252+00:00",
                    "parent_id": str(947643783913308000 + (i // 10) * 10),
                    "default_auto_archive_duration": 10080,
                    "flags": 0,
                }
            )

    threads: list[dict[str, typing.Any]] = []
    for i in range(15):
        threads.append(
            {
                "id": str(948643783913308000 + i),
                "guild_id": guild_id,
                "parent_id": "947643783913308003",
                "owner_id": str(bot_user_id),
                "type": 11,
                "name": f"support-thread-{i}",
                "last_message_id": str(1290456789012349000 + i),
                "thread_metadata": {
                    "archived": False,
                    "archive_timestamp": "2026-02-28T03:05:10.529000+00:00",
                    "auto_archive_duration": 1440,
                    "locked": False,
                    "create_timestamp": "2026-02-28T03:05:09.529000+00:00",
                },
                "message_count": 24 + i,
                "member_count": 8,
                "rate_limit_per_user": 0,
                "flags": 0,
            }
        )

    roles: list[dict[str, typing.Any]] = []
    for i in range(40):
        roles.append(
            {
                "id": str(41771983423143936 + i),
                "name": "@everyone" if i == 0 else f"Role-{i:02d}",
                "color": (0x5865F2 + i * 1024) & 0xFFFFFF,
                "hoist": (i % 4 == 0),
                "position": i,
                "permissions": "66321471",
                "managed": False,
                "mentionable": (i % 3 == 0),
            }
        )

    emojis: list[dict[str, typing.Any]] = []
    for i in range(100):
        emojis.append(
            {
                "id": str(691225175349395400 + i),
                "name": f"custom_emoji_{i:03d}",
                "animated": (i % 5 == 0),
                "available": True,
                "roles": [],
                "require_colons": True,
                "managed": False,
            }
        )

    stickers: list[dict[str, typing.Any]] = []
    for i in range(10):
        stickers.append(
            {
                "id": str(791225175349395400 + i),
                "name": f"sticker_{i}",
                "description": f"Guild sticker {i}",
                "tags": "wave",
                "type": 2,
                "format_type": 1,
                "available": True,
                "guild_id": guild_id,
            }
        )

    members: list[dict[str, typing.Any]] = []
    bot_member = make_member(0, include_user=True)
    bot_member["user"]["id"] = str(bot_user_id)
    bot_member["user"]["username"] = "hikari_bench_bot"
    bot_member["user"]["bot"] = True
    members.append(bot_member)
    for i in range(1, 1000):
        members.append(make_member(i, include_user=True))

    voice_states: list[dict[str, typing.Any]] = []
    for i in range(100):
        uid = members[i]["user"]["id"]
        voice_states.append(
            {
                "guild_id": guild_id,
                "channel_id": "947643783913308001",
                "user_id": uid,
                "member": members[i],
                "session_id": f"90326bd25d71d39b9ef95b299e38{i:04x}",
                "deaf": False,
                "mute": (i % 3 == 0),
                "self_deaf": False,
                "self_mute": (i % 2 == 0),
                "self_stream": (i % 10 == 0),
                "self_video": False,
                "suppress": False,
                "request_to_speak_timestamp": None,
            }
        )

    presences: list[dict[str, typing.Any]] = []
    statuses = ("online", "idle", "dnd")
    for i in range(250):
        uid = members[i]["user"]["id"]
        presences.append(
            {
                "user": {"id": uid},
                "guild_id": guild_id,
                "status": statuses[i % 3],
                "activities": [
                    {
                        "name": "Visual Studio Code" if i % 2 == 0 else "Discord",
                        "type": 0,
                        "created_at": 1763470000000 + i * 1000,
                        "details": f"Editing module_{i % 20}.py",
                        "state": "Workspace: hikari",
                    }
                ],
                "client_status": {"desktop": statuses[i % 3]},
            }
        )

    return {
        "op": 0,
        "s": 12,
        "t": "GUILD_CREATE",
        "d": {
            "id": guild_id,
            "name": "Hikari Community Benchmark Guild",
            "icon": "1a2b3c4d5e6f7a8b9c0d",
            "splash": None,
            "discovery_splash": None,
            "owner_id": members[1]["user"]["id"],
            "afk_channel_id": None,
            "afk_timeout": 300,
            "widget_enabled": True,
            "widget_channel_id": "947643783913308003",
            "verification_level": 2,
            "default_message_notifications": 1,
            "explicit_content_filter": 2,
            "roles": roles,
            "emojis": emojis,
            "stickers": stickers,
            "features": ["COMMUNITY", "NEWS", "ANIMATED_ICON", "BANNER"],
            "mfa_level": 1,
            "application_id": None,
            "system_channel_id": "947643783913308003",
            "system_channel_flags": 0,
            "rules_channel_id": "947643783913308004",
            "joined_at": "2022-05-17T06:26:56.936000+00:00",
            "large": True,
            "unavailable": False,
            "member_count": 1000,
            "voice_states": voice_states,
            "members": members,
            "channels": channels,
            "threads": threads,
            "presences": presences,
            "max_presences": 25000,
            "max_members": 500000,
            "vanity_url_code": "hikari",
            "description": "Large community guild used for gateway deserialization benchmarking.",
            "banner": "1a2b3c",
            "premium_tier": 3,
            "premium_subscription_count": 28,
            "preferred_locale": "en-US",
            "public_updates_channel_id": "947643783913308004",
            "max_video_channel_users": 25,
            "nsfw_level": 0,
            "incidents_data": None,
        },
    }


def make_outbound_embed() -> hikari.Embed:
    """Build the deterministic Hikari Embed used in outbound rich message benchmarks."""
    return (
        hikari.Embed(
            title="Moderation Action Required",
            description="Select an action below or open the full audit trail.",
            color=hikari.Color(0x5865F2),
            timestamp=datetime.datetime(2026, 11, 18, 14, 22, 16, tzinfo=datetime.UTC),
        )
        .set_author(name="Audit Guard", url="https://github.com/hikari-py/hikari")
        .set_footer(text="Case #88412")
        .add_field(name="Target", value="<@115590097100865542>", inline=True)
        .add_field(name="Channel", value="<#947643783913308301>", inline=True)
        .add_field(name="Rule", value="Anti-Spam Threshold", inline=False)
    )


def build_hikari_rich_message_body(
    ef: entity_factory.EntityFactoryImpl, embed_obj: hikari.Embed | None = None
) -> data_binding.JSONObjectBuilder:
    """Build the Hikari REST create-message JSON body with embed and two action rows."""
    embed = embed_obj if embed_obj is not None else make_outbound_embed()
    e_dict, _ = ef.serialize_embed(embed)

    row1 = special_endpoints.MessageActionRowBuilder()
    row1.add_interactive_button(hikari.ButtonStyle.PRIMARY, "approve_88412", label="Approve")
    row1.add_interactive_button(hikari.ButtonStyle.DANGER, "ban_88412", label="Ban User")
    row1.add_interactive_button(hikari.ButtonStyle.SECONDARY, "dismiss_88412", label="Dismiss")
    row1_dict, _ = row1.build()

    row2 = special_endpoints.MessageActionRowBuilder()
    select = row2.add_text_menu("action_select_88412", placeholder="Choose timeout duration")
    select.add_option("5 minutes", "300", description="Short cooldown")
    select.add_option("1 hour", "3600", description="Standard timeout")
    select.add_option("24 hours", "86400", description="Extended timeout")
    row2_dict, _ = row2.build()

    body = data_binding.JSONObjectBuilder()
    body.put("content", "Review pending case.")
    body.put("flags", hikari.MessageFlag.EPHEMERAL | hikari.MessageFlag.SUPPRESS_NOTIFICATIONS)
    body.put("embeds", [e_dict])
    body.put("components", [row1_dict, row2_dict])
    body.put(
        "message_reference",
        {
            "channel_id": hikari.Snowflake(947643783913308301),
            "guild_id": hikari.Snowflake(265828729970753537),
            "message_id": hikari.Snowflake(1290456789012345678),
        },
    )
    return body


def make_hikari_slash_command_builders() -> list[special_endpoints.SlashCommandBuilder]:
    """Build 20 localized Hikari SlashCommandBuilder instances."""
    locales_pool = (
        hikari.Locale.DE,
        hikari.Locale.FR,
        hikari.Locale.ES_ES,
        hikari.Locale.JA,
        hikari.Locale.PT_BR,
        hikari.Locale.PL,
    )
    builders: list[special_endpoints.SlashCommandBuilder] = []
    for i in range(20):
        cmd = (
            special_endpoints.SlashCommandBuilder(
                name=f"command_{i:02d}", description=f"Execute benchmark command #{i:02d} with localization"
            )
            .set_name_localizations({loc: f"cmd_{i:02d}_{loc.value.lower()}" for loc in locales_pool})
            .set_description_localizations(
                {loc: f"Localized description #{i:02d} ({loc.value})" for loc in locales_pool}
            )
            .set_default_member_permissions(
                hikari.Permissions.SEND_MESSAGES | hikari.Permissions.EMBED_LINKS | hikari.Permissions.MANAGE_MESSAGES
            )
            .add_option(
                hikari.CommandOption(
                    type=hikari.OptionType.USER,
                    name="target",
                    description="Target member",
                    is_required=True,
                    name_localizations={hikari.Locale.DE: "ziel", hikari.Locale.FR: "cible"},
                    description_localizations={hikari.Locale.DE: "Zielbenutzer", hikari.Locale.FR: "Utilisateur cible"},
                )
            )
            .add_option(
                hikari.CommandOption(
                    type=hikari.OptionType.INTEGER,
                    name="limit",
                    description="Maximum entries",
                    is_required=False,
                    min_value=1,
                    max_value=100,
                    name_localizations={hikari.Locale.DE: "anzahl", hikari.Locale.FR: "limite"},
                )
            )
            .add_option(
                hikari.CommandOption(
                    type=hikari.OptionType.CHANNEL,
                    name="channel",
                    description="Target channel",
                    channel_types=[hikari.ChannelType.GUILD_TEXT, hikari.ChannelType.GUILD_NEWS],
                    is_required=False,
                )
            )
        )
        builders.append(cmd)
    return builders


def build_hikari_bulk_commands_list(
    ef: entity_factory.EntityFactoryImpl,
    cmd_builders: typing.Sequence[special_endpoints.SlashCommandBuilder] | None = None,
) -> list[dict[str, typing.Any]]:
    """Serialize 20 SlashCommandBuilder objects into the REST bulk-overwrite payload list."""
    builders = cmd_builders if cmd_builders is not None else make_hikari_slash_command_builders()
    out: list[dict[str, typing.Any]] = []
    for idx, builder in enumerate(builders):
        built = builder.build(ef)
        built["id"] = hikari.Snowflake(1243123123123123000 + idx)
        out.append(built)
    return out


def full_materialize_hikari_guild(
    ef: entity_factory.EntityFactoryImpl,
    payload: typing.Mapping[str, typing.Any],
    bot_user_id: int | hikari.Snowflake = BOT_USER_ID,
) -> tuple[typing.Any, ...]:
    """Materialize a GatewayGuild and all 8 associated cache collections through Hikari's EntityFactoryImpl."""
    guild_info = ef.deserialize_gateway_guild(payload, user_id=hikari.Snowflake(bot_user_id))
    return (
        guild_info.guild(),
        guild_info.roles(),
        guild_info.emojis(),
        guild_info.stickers(),
        guild_info.channels(),
        guild_info.threads(),
        guild_info.members(),
        guild_info.presences(),
        guild_info.voice_states(),
    )


@dataclasses.dataclass(frozen=True, slots=True)
class BenchmarkFixtures:
    """In-memory encoded payloads and Hikari builders shared across benchmark and parity scripts."""

    msg_bytes: bytes
    interaction_bytes: bytes
    history_100_bytes: bytes
    guild_create_bytes: bytes
    bad_json_bytes: bytes
    outbound_rich_expected_bytes: bytes
    outbound_cmds_expected_bytes: bytes
    embed_obj: hikari.Embed
    cmd_builders: list[special_endpoints.SlashCommandBuilder]


def build_fixtures(ef: entity_factory.EntityFactoryImpl) -> BenchmarkFixtures:
    """Generate all deterministic benchmark payloads and expected outbound fixtures in memory."""
    msg_frame_dict = {"op": 0, "s": 48220, "t": "MESSAGE_CREATE", "d": make_rich_message(0)}
    interaction_dict = make_interaction_payload()
    history_100_list = [make_rich_message(i) for i in range(100)]
    guild_create_dict = make_large_guild_create(BOT_USER_ID)

    msg_bytes = msgspec_dumps(msg_frame_dict)
    interaction_bytes = msgspec_dumps(interaction_dict)
    history_100_bytes = msgspec_dumps(history_100_list)
    guild_create_bytes = msgspec_dumps(guild_create_dict)
    bad_json_bytes = interaction_bytes[:1800] + b', "broken": [1, 2, invalid_token]}'

    embed_obj = make_outbound_embed()
    cmd_builders = make_hikari_slash_command_builders()

    outbound_rich_expected_bytes = msgspec_dumps(build_hikari_rich_message_body(ef, embed_obj))
    outbound_cmds_expected_bytes = msgspec_dumps(build_hikari_bulk_commands_list(ef, cmd_builders))

    return BenchmarkFixtures(
        msg_bytes=msg_bytes,
        interaction_bytes=interaction_bytes,
        history_100_bytes=history_100_bytes,
        guild_create_bytes=guild_create_bytes,
        bad_json_bytes=bad_json_bytes,
        outbound_rich_expected_bytes=outbound_rich_expected_bytes,
        outbound_cmds_expected_bytes=outbound_cmds_expected_bytes,
        embed_obj=embed_obj,
        cmd_builders=cmd_builders,
    )
