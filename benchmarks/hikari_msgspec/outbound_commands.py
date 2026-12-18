"""Outbound bulk slash-command models using C-native msgspec.Struct + msgspec.json.Encoder.

Replaces `hikari.impl.special_endpoints.SlashCommandBuilder`,
`hikari.commands.CommandOption`, and `EntityFactoryImpl.serialize_command_option`
with zero `enc_hook` callbacks.
"""

from __future__ import annotations

import msgspec

from .primitives import ApplicationContextType
from .primitives import ApplicationIntegrationType
from .primitives import ChannelType
from .primitives import CommandType
from .primitives import Locale
from .primitives import OptionType
from .primitives import Permissions
from .primitives import Snowflake

__all__ = (
    "CommandChoicePayload",
    "CommandOptionPayload",
    "SlashCommandPayload",
    "build_bulk_commands_structs",
    "encode_bulk_commands_structs",
    "run_outbound_bulk_commands",
)


class CommandChoicePayload(msgspec.Struct, omit_defaults=True, gc=False):
    """Outbound application command choice payload."""

    name: str
    value: str | int | float
    name_localizations: dict[Locale, str] | msgspec.UnsetType = msgspec.UNSET


class CommandOptionPayload(msgspec.Struct, omit_defaults=True, gc=False):
    """Outbound application command option payload."""

    type: OptionType
    name: str
    description: str
    required: bool | msgspec.UnsetType = msgspec.UNSET
    name_localizations: dict[Locale, str] | msgspec.UnsetType = msgspec.UNSET
    description_localizations: dict[Locale, str] | msgspec.UnsetType = msgspec.UNSET
    channel_types: list[ChannelType] | msgspec.UnsetType = msgspec.UNSET
    choices: list[CommandChoicePayload] | msgspec.UnsetType = msgspec.UNSET
    options: list[CommandOptionPayload] | msgspec.UnsetType = msgspec.UNSET
    autocomplete: bool | msgspec.UnsetType = msgspec.UNSET
    min_value: int | float | msgspec.UnsetType = msgspec.UNSET
    max_value: int | float | msgspec.UnsetType = msgspec.UNSET
    min_length: int | msgspec.UnsetType = msgspec.UNSET
    max_length: int | msgspec.UnsetType = msgspec.UNSET


class SlashCommandPayload(msgspec.Struct, omit_defaults=True, gc=False):
    """Outbound slash command payload for bulk command overwrite endpoints."""

    name: str
    type: CommandType
    name_localizations: dict[Locale, str] | msgspec.UnsetType = msgspec.UNSET
    default_member_permissions: Permissions | msgspec.UnsetType = msgspec.UNSET
    description: str | msgspec.UnsetType = msgspec.UNSET
    options: list[CommandOptionPayload] | msgspec.UnsetType = msgspec.UNSET
    description_localizations: dict[Locale, str] | msgspec.UnsetType = msgspec.UNSET
    id: Snowflake | msgspec.UnsetType = msgspec.UNSET
    nsfw: bool | msgspec.UnsetType = msgspec.UNSET
    integration_types: list[ApplicationIntegrationType] | msgspec.UnsetType = msgspec.UNSET
    contexts: list[ApplicationContextType] | msgspec.UnsetType = msgspec.UNSET


_ENCODER = msgspec.json.Encoder()

_LOCALES: tuple[Locale, ...] = (Locale.DE, Locale.FR, Locale.ES_ES, Locale.JA, Locale.PT_BR, Locale.PL)

_DEFAULT_PERMISSIONS = Permissions.SEND_MESSAGES | Permissions.MANAGE_MESSAGES | Permissions.EMBED_LINKS

_BASE_COMMAND_ID = 1243123123123123000

_OPT_TARGET_NAME_LOC = {Locale.DE: "ziel", Locale.FR: "cible"}
_OPT_TARGET_DESC_LOC = {Locale.DE: "Zielbenutzer", Locale.FR: "Utilisateur cible"}
_OPT_LIMIT_NAME_LOC = {Locale.DE: "anzahl", Locale.FR: "limite"}
_EMPTY_LOC: dict[Locale, str] = {}
_CHANNEL_TYPES = [ChannelType.GUILD_TEXT, ChannelType.GUILD_NEWS]

# Pre-defined static command metadata (apples-to-apples with hikari's pre-built SlashCommandBuilders)
_COMMAND_SPECS: tuple[tuple[str, str, dict[Locale, str], dict[Locale, str], Snowflake], ...] = tuple(
    (
        f"command_{i:02d}",
        f"Execute benchmark command #{i:02d} with localization",
        {loc: f"cmd_{i:02d}_{loc.lower()}" for loc in _LOCALES},
        {loc: f"Localized description #{i:02d} ({loc})" for loc in _LOCALES},
        Snowflake(_BASE_COMMAND_ID + i),
    )
    for i in range(20)
)


def build_bulk_commands_structs() -> list[SlashCommandPayload]:
    """Build 20 fresh localized SlashCommandPayload structs from command specs."""
    return [
        SlashCommandPayload(
            name=name,
            type=CommandType.SLASH,
            name_localizations=name_loc,
            default_member_permissions=_DEFAULT_PERMISSIONS,
            description=desc,
            options=[
                CommandOptionPayload(
                    type=OptionType.USER,
                    name="target",
                    description="Target member",
                    required=True,
                    name_localizations=_OPT_TARGET_NAME_LOC,
                    description_localizations=_OPT_TARGET_DESC_LOC,
                ),
                CommandOptionPayload(
                    type=OptionType.INTEGER,
                    name="limit",
                    description="Maximum entries",
                    required=False,
                    name_localizations=_OPT_LIMIT_NAME_LOC,
                    description_localizations=_EMPTY_LOC,
                    min_value=1,
                    max_value=100,
                ),
                CommandOptionPayload(
                    type=OptionType.CHANNEL,
                    name="channel",
                    description="Target channel",
                    required=False,
                    name_localizations=_EMPTY_LOC,
                    description_localizations=_EMPTY_LOC,
                    channel_types=_CHANNEL_TYPES,
                ),
            ],
            description_localizations=desc_loc,
            id=cmd_id,
        )
        for name, desc, name_loc, desc_loc, cmd_id in _COMMAND_SPECS
    ]


def encode_bulk_commands_structs(cmds: list[SlashCommandPayload]) -> bytes:
    """Encode a list of SlashCommandPayload structs directly to UTF-8 JSON bytes."""
    return _ENCODER.encode(cmds)


def run_outbound_bulk_commands() -> bytes:
    """Build and encode the 20 localized bulk slash commands."""
    return _ENCODER.encode(build_bulk_commands_structs())
