"""End-to-End benchmark adapter for discord.py.

Provides `DiscordPyRunner` along with `make_dpy_stdlib_runner()` (stdlib json)
and `make_dpy_speed_runner()` (orjson, matching `discord.py[speed]`).
"""

from __future__ import annotations

import datetime
import json
import typing
from typing import Any
from typing import Callable

import discord
from discord import app_commands
from discord import ui
from discord.state import ConnectionState

try:
    import orjson
except ModuleNotFoundError:
    orjson = None  # type: ignore[assignment]

__all__ = (
    "BOT_USER_ID",
    "CHANNEL_ID",
    "GUILD_ID",
    "DiscordPyRunner",
    "make_dpy_speed_runner",
    "make_dpy_stdlib_runner",
)

BOT_USER_ID = 115590097100865541
GUILD_ID = 265828729970753537
CHANNEL_ID = 947643783913308301
MESSAGE_ID = 1290456789012345678
BASE_COMMAND_ID = 1243123123123123000

_EMBED_TIMESTAMP = datetime.datetime(2026, 11, 18, 14, 22, 16, tzinfo=datetime.UTC)

_LOCALES: tuple[discord.Locale, ...] = (
    discord.Locale.german,
    discord.Locale.french,
    discord.Locale.spain_spanish,
    discord.Locale.japanese,
    discord.Locale.brazil_portuguese,
    discord.Locale.polish,
)

_TARGET_NAME_LOCALIZATIONS: dict[discord.Locale, str] = {discord.Locale.german: "ziel", discord.Locale.french: "cible"}
_TARGET_DESC_LOCALIZATIONS: dict[discord.Locale, str] = {
    discord.Locale.german: "Zielbenutzer",
    discord.Locale.french: "Utilisateur cible",
}
_LIMIT_NAME_LOCALIZATIONS: dict[discord.Locale, str] = {
    discord.Locale.german: "anzahl",
    discord.Locale.french: "limite",
}


class _MockHTTP:
    """Minimal HTTPClient stand-in required by ConnectionState and Interaction."""

    __slots__ = ("_HTTPClient__session", "token")

    def __init__(self) -> None:
        self._HTTPClient__session = None
        self.token = None


class _MockClient:
    """Minimal Client stand-in required by CommandTree and Interaction."""

    __slots__ = ("_connection", "http")

    def __init__(self, state: ConnectionState[Any]) -> None:
        self._connection = state
        self.http = state.http

    @property
    def user(self) -> discord.ClientUser | None:
        return self._connection.user


def _noop_dispatch(*args: Any, **kwargs: Any) -> None:
    return None


def _make_connection_state(
    *,
    intents: discord.Intents,
    member_cache_flags: discord.MemberCacheFlags | None = None,
    chunk_guilds_at_startup: bool = False,
) -> tuple[ConnectionState[Any], _MockClient]:
    mock_http = _MockHTTP()
    kwargs: dict[str, Any] = {
        "dispatch": _noop_dispatch,
        "handlers": {},
        "hooks": {},
        "http": mock_http,
        "max_messages": None,
        "intents": intents,
        "chunk_guilds_at_startup": chunk_guilds_at_startup,
    }
    if member_cache_flags is not None:
        kwargs["member_cache_flags"] = member_cache_flags

    state: ConnectionState[Any] = ConnectionState(**kwargs)
    client = _MockClient(state)
    state._get_client = lambda: client  # type: ignore[method-assign]
    state.user = discord.ClientUser(
        state=state,
        data={
            "id": str(BOT_USER_ID),
            "username": "hikari_bench_bot",
            "discriminator": "0",
            "avatar": None,
            "bot": True,
        },
    )
    return state, client


def _build_command_definitions(
    tree: app_commands.CommandTree[Any],
) -> list[
    tuple[
        app_commands.Command[Any, Any, Any],
        dict[discord.Locale, str],
        dict[discord.Locale, str],
        tuple[
            tuple[dict[discord.Locale, str], dict[discord.Locale, str]],
            tuple[dict[discord.Locale, str], dict[discord.Locale, str]],
            tuple[dict[discord.Locale, str], dict[discord.Locale, str]],
        ],
        int,
    ]
]:
    """Pre-define 20 localized discord.app_commands.Command objects."""
    default_perms = discord.Permissions(send_messages=True, embed_links=True, manage_messages=True)
    opt_localizations: tuple[
        tuple[dict[discord.Locale, str], dict[discord.Locale, str]],
        tuple[dict[discord.Locale, str], dict[discord.Locale, str]],
        tuple[dict[discord.Locale, str], dict[discord.Locale, str]],
    ] = ((_TARGET_NAME_LOCALIZATIONS, _TARGET_DESC_LOCALIZATIONS), (_LIMIT_NAME_LOCALIZATIONS, {}), ({}, {}))

    defs = []
    for i in range(20):

        async def _callback(
            interaction: discord.Interaction,
            target: discord.Member,
            limit: typing.Optional[app_commands.Range[int, 1, 100]] = None,
            channel: typing.Optional[discord.TextChannel] = None,
        ) -> None:
            return None

        cmd: app_commands.Command[Any, Any, Any] = app_commands.Command(
            name=f"command_{i:02d}",
            description=f"Execute benchmark command #{i:02d} with localization",
            callback=_callback,
        )
        app_commands.describe(target="Target member", limit="Maximum entries", channel="Target channel")(cmd)
        cmd.default_permissions = default_perms
        tree.add_command(cmd)

        name_locs = {loc: f"cmd_{i:02d}_{loc.value.lower()}" for loc in _LOCALES}
        desc_locs = {loc: f"Localized description #{i:02d} ({loc.value})" for loc in _LOCALES}
        defs.append((cmd, name_locs, desc_locs, opt_localizations, BASE_COMMAND_ID + i))

    return defs


class DiscordPyRunner:
    """End-to-End benchmark runner exercising discord.py models and codecs."""

    def __init__(self, loads_fn: Callable[[bytes], Any], to_json_fn: Callable[[Any], str]) -> None:
        self.loads = loads_fn
        self.to_json = to_json_fn

        self.state_msg, self._client_msg = _make_connection_state(
            intents=discord.Intents.default(), chunk_guilds_at_startup=False
        )
        self._guild_msg = discord.Guild(
            data={"id": str(GUILD_ID), "name": "Hikari Community Benchmark Guild", "roles": []}, state=self.state_msg
        )
        self._channel_msg = discord.TextChannel(
            state=self.state_msg,
            guild=self._guild_msg,
            data={"id": str(CHANNEL_ID), "name": "general", "type": 0, "position": 1},
        )
        self._guild_msg._add_channel(self._channel_msg)
        self.state_msg._guilds[self._guild_msg.id] = self._guild_msg

        self._interaction_tree = app_commands.CommandTree(self._client_msg)
        mod_group = app_commands.Group(name="moderation", description="Moderation commands")

        @mod_group.command(name="timeout", description="Timeout a member")
        async def _timeout_cmd(
            interaction: discord.Interaction,
            target: discord.Member,
            duration_minutes: int,
            reason: str,
            silent: bool = False,
        ) -> None:
            return None

        self._interaction_tree.add_command(mod_group)

        self.state_min, self._client_min = _make_connection_state(
            intents=discord.Intents(guilds=True),
            member_cache_flags=discord.MemberCacheFlags.none(),
            chunk_guilds_at_startup=False,
        )

        self.state_full, self._client_full = _make_connection_state(
            intents=discord.Intents.all(),
            member_cache_flags=discord.MemberCacheFlags.all(),
            chunk_guilds_at_startup=False,
        )

        self._bulk_state, self._bulk_client = _make_connection_state(
            intents=discord.Intents.default(), chunk_guilds_at_startup=False
        )
        self._bulk_tree = app_commands.CommandTree(self._bulk_client)
        self._bulk_commands = _build_command_definitions(self._bulk_tree)

        self._prebuilt_rich_dict = self.build_rich_message_dict()
        self._prebuilt_cmds_list = self.build_bulk_commands_list()

    def run_message_create(self, raw: bytes) -> discord.Message:
        """Decode MESSAGE_CREATE gateway frame and construct a discord.Message."""
        pl = self.loads(raw)
        data = pl["d"]
        channel, _ = self.state_msg._get_guild_channel(data)
        return discord.Message(state=self.state_msg, channel=channel, data=data)  # type: ignore[arg-type]

    def run_interaction_create(self, raw: bytes) -> discord.Interaction:
        """Decode slash command Interaction and materialize resolved namespace."""
        pl = self.loads(raw)
        inter = discord.Interaction(data=pl, state=self.state_msg)
        _ = inter.namespace
        return inter

    def run_fetch_messages_100(self, raw: bytes) -> list[discord.Message]:
        """Decode REST GET /messages?limit=100 response into 100 discord.Message objects."""
        payloads = self.loads(raw)
        state = self.state_msg
        channel = self._channel_msg
        return [discord.Message(state=state, channel=channel, data=m) for m in payloads]

    def run_guild_stateless(self, raw: bytes) -> discord.Guild:
        """Decode GUILD_CREATE frame with minimal cache flags."""
        pl = self.loads(raw)
        g = discord.Guild(data=pl["d"], state=self.state_min)
        self.state_min._emojis.clear()
        self.state_min._stickers.clear()
        self.state_min._guilds.clear()
        return g

    def run_guild_full_cache(self, raw: bytes) -> discord.Guild:
        """Decode GUILD_CREATE frame with full intents & member/presence cache."""
        pl = self.loads(raw)
        g = discord.Guild(data=pl["d"], state=self.state_full)
        self.state_full._emojis.clear()
        self.state_full._stickers.clear()
        self.state_full._guilds.clear()
        self.state_full._users.clear()
        return g

    def build_rich_message_dict(self) -> dict[str, Any]:
        """Construct fresh discord.Embed + discord.ui.View and convert to REST payload dict."""
        embed = (
            discord.Embed(
                title="Moderation Action Required",
                description="Select an action below or open the full audit trail.",
                color=discord.Color(0x5865F2),
                timestamp=_EMBED_TIMESTAMP,
            )
            .set_author(name="Audit Guard", url="https://github.com/hikari-py/hikari")
            .set_footer(text="Case #88412")
            .add_field(name="Target", value="<@115590097100865542>", inline=True)
            .add_field(name="Channel", value="<#947643783913308301>", inline=True)
            .add_field(name="Rule", value="Anti-Spam Threshold", inline=False)
        )

        view = ui.View(timeout=None)
        view.add_item(ui.Button(style=discord.ButtonStyle.primary, custom_id="approve_88412", label="Approve", row=0))
        view.add_item(ui.Button(style=discord.ButtonStyle.danger, custom_id="ban_88412", label="Ban User", row=0))
        view.add_item(ui.Button(style=discord.ButtonStyle.secondary, custom_id="dismiss_88412", label="Dismiss", row=0))
        view.add_item(
            ui.Select(
                custom_id="action_select_88412",
                placeholder="Choose timeout duration",
                options=[
                    discord.SelectOption(label="5 minutes", value="300", description="Short cooldown"),
                    discord.SelectOption(label="1 hour", value="3600", description="Standard timeout"),
                    discord.SelectOption(label="24 hours", value="86400", description="Extended timeout"),
                ],
                row=1,
            )
        )

        flags = discord.MessageFlags(ephemeral=True, suppress_notifications=True)
        reference = discord.MessageReference(message_id=MESSAGE_ID, channel_id=CHANNEL_ID, guild_id=GUILD_ID)

        return {
            "content": "Review pending case.",
            "flags": flags.value,
            "embeds": [embed.to_dict()],
            "components": view.to_components(),
            "message_reference": reference.to_dict(),
        }

    def run_outbound_rich_message(self) -> bytes:
        """Build rich message payload and serialize to UTF-8 wire JSON bytes."""
        return self.to_json(self.build_rich_message_dict()).encode("utf-8")

    def encode_outbound_rich_dict(self, payload: dict[str, Any] | None = None) -> bytes:
        """Pure JSON wire encoding of a prebuilt rich message dict (for codec breakdown)."""
        return self.to_json(self._prebuilt_rich_dict if payload is None else payload).encode("utf-8")

    def build_bulk_commands_list(self) -> list[dict[str, Any]]:
        """Serialize 20 pre-defined discord.app_commands.Command objects with 6 locales."""
        tree = self._bulk_tree
        out: list[dict[str, Any]] = []
        for cmd, name_locs, desc_locs, opt_locs, cmd_id in self._bulk_commands:
            d = cmd.to_dict(tree)
            d["name_localizations"] = {loc.value: text for loc, text in name_locs.items()}
            d["description_localizations"] = {loc.value: text for loc, text in desc_locs.items()}
            for opt, (onl, odl) in zip(d["options"], opt_locs):
                if onl:
                    opt["name_localizations"] = {loc.value: text for loc, text in onl.items()}
                if odl:
                    opt["description_localizations"] = {loc.value: text for loc, text in odl.items()}
            d["id"] = cmd_id
            out.append(d)
        return out

    def run_outbound_bulk_commands(self) -> bytes:
        """Build 20 localized slash command dicts and serialize to UTF-8 wire JSON bytes."""
        return self.to_json(self.build_bulk_commands_list()).encode("utf-8")

    def encode_outbound_cmds_list(self, payload: list[dict[str, Any]] | None = None) -> bytes:
        """Pure JSON wire encoding of a prebuilt 20-command list (for codec breakdown)."""
        return self.to_json(self._prebuilt_cmds_list if payload is None else payload).encode("utf-8")

    def run_interaction_400_reject(self, bad_raw: bytes) -> int:
        """Decode and validate interaction envelope type, returning 400 on failure."""
        try:
            pl = self.loads(bad_raw)
            _ = int(pl["type"])
            return 200
        except Exception:
            return 400


def _stdlib_to_json(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True)


def _orjson_to_json(obj: Any) -> str:
    if orjson is None:
        msg = "orjson is required for discord.py[speed] benchmarks"
        raise ModuleNotFoundError(msg)
    return orjson.dumps(obj).decode("utf-8")


def make_dpy_stdlib_runner() -> DiscordPyRunner:
    """Create a discord.py runner using stdlib json (base install)."""
    return DiscordPyRunner(loads_fn=json.loads, to_json_fn=_stdlib_to_json)


def make_dpy_speed_runner() -> DiscordPyRunner:
    """Create a discord.py runner using orjson (discord.py[speed])."""
    if orjson is None:
        msg = "orjson is required for discord.py[speed] benchmarks"
        raise ModuleNotFoundError(msg)
    return DiscordPyRunner(loads_fn=orjson.loads, to_json_fn=_orjson_to_json)
