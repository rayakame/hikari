"""C-native msgspec.Struct models replacing hikari/interactions/command_interactions.py."""

from __future__ import annotations

__all__ = (
    "CommandInteraction",
    "CommandInteractionData",
    "CommandInteractionOption",
    "Entitlement",
    "InteractionChannel",
    "InteractionEnvelope",
    "InteractionMember",
    "PermissionOverwrite",
    "ResolvedOptionData",
    "Role",
    "User",
    "run_interaction_400_reject",
    "run_interaction_create",
)

import datetime
import typing

import msgspec

from .primitives import ApplicationContextType
from .primitives import ApplicationIntegrationType
from .primitives import ChannelFlagBits
from .primitives import ChannelType
from .primitives import Color
from .primitives import CommandType
from .primitives import EntitlementType
from .primitives import GuildMemberFlagsBits
from .primitives import InteractionType
from .primitives import Locale
from .primitives import OptionType
from .primitives import PermissionOverwriteType
from .primitives import PermissionsBits
from .primitives import Snowflake
from .primitives import UserFlagBits


class User(msgspec.Struct, gc=False):
    """Discord user object embedded in interactions and resolved data."""

    id: Snowflake
    username: str
    discriminator: str
    global_name: str | None = None
    avatar: str | None = None
    banner: str | None = None
    accent_color: Color | None = None
    bot: bool = False
    system: bool = False
    public_flags: UserFlagBits = UserFlagBits(0)


class InteractionMember(msgspec.Struct, gc=False):
    """Guild member payload on interactions and resolved member mappings."""

    nick: str | None = None
    roles: list[Snowflake] = msgspec.field(default_factory=list)
    joined_at: datetime.datetime | None = None
    premium_since: datetime.datetime | None = None
    avatar: str | None = None
    deaf: bool = False
    mute: bool = False
    pending: bool = False
    communication_disabled_until: datetime.datetime | None = None
    flags: GuildMemberFlagsBits = GuildMemberFlagsBits(0)
    permissions: PermissionsBits = PermissionsBits(0)
    user: User | None = None


class Role(msgspec.Struct, gc=False):
    """Guild role object in resolved interaction data."""

    id: Snowflake
    name: str
    color: Color
    hoist: bool
    position: int
    permissions: PermissionsBits
    managed: bool
    mentionable: bool
    icon: str | None = None
    unicode_emoji: str | None = None
    flags: int = 0


class PermissionOverwrite(msgspec.Struct, gc=False):
    """Channel permission overwrite entry."""

    id: Snowflake
    type: PermissionOverwriteType
    allow: PermissionsBits
    deny: PermissionsBits


class InteractionChannel(msgspec.Struct, gc=False):
    """Channel object attached to an interaction or its resolved data."""

    id: Snowflake
    type: ChannelType
    name: str | None = None
    guild_id: Snowflake | None = None
    position: int | None = None
    permission_overwrites: list[PermissionOverwrite] | None = None
    rate_limit_per_user: int | None = None
    nsfw: bool | None = None
    topic: str | None = None
    last_message_id: Snowflake | None = None
    parent_id: Snowflake | None = None
    flags: ChannelFlagBits = ChannelFlagBits(0)
    permissions: PermissionsBits | None = None
    app_permissions: PermissionsBits | None = None


class ResolvedOptionData(msgspec.Struct, gc=False):
    """Resolved Discord entities referenced by command options."""

    users: dict[Snowflake, User] = msgspec.field(default_factory=dict)
    members: dict[Snowflake, InteractionMember] = msgspec.field(default_factory=dict)
    roles: dict[Snowflake, Role] = msgspec.field(default_factory=dict)
    channels: dict[Snowflake, InteractionChannel] = msgspec.field(default_factory=dict)
    messages: dict[Snowflake, typing.Any] | None = None
    attachments: dict[Snowflake, typing.Any] | None = None


class CommandInteractionOption(msgspec.Struct, gc=False):
    """Recursive option node passed to a command interaction."""

    name: str
    type: OptionType
    value: str | int | float | bool | None = None
    options: list[CommandInteractionOption] | None = None
    focused: bool = False


class CommandInteractionData(msgspec.Struct, gc=False):
    """Application command invocation payload (`interaction.data`)."""

    id: Snowflake
    name: str
    type: CommandType
    options: list[CommandInteractionOption] | None = None
    guild_id: Snowflake | None = None
    resolved: ResolvedOptionData | None = None
    target_id: Snowflake | None = None


class Entitlement(msgspec.Struct, gc=False):
    """Monetization entitlement attached to an interaction."""

    id: Snowflake
    sku_id: Snowflake
    application_id: Snowflake
    type: EntitlementType
    deleted: bool = False
    starts_at: datetime.datetime | None = None
    ends_at: datetime.datetime | None = None
    user_id: Snowflake | None = None
    guild_id: Snowflake | None = None
    subscription_id: Snowflake | None = None
    consumed: bool | None = None


class CommandInteraction(msgspec.Struct, gc=False):
    """Application command interaction payload."""

    id: Snowflake
    application_id: Snowflake
    type: InteractionType
    token: str
    version: int
    data: CommandInteractionData
    channel: InteractionChannel
    locale: Locale
    guild_id: Snowflake | None = None
    guild_locale: Locale | None = None
    member: InteractionMember | None = None
    user: User | None = None
    app_permissions: PermissionsBits | None = None
    entitlements: list[Entitlement] = msgspec.field(default_factory=list)
    authorizing_integration_owners: dict[ApplicationIntegrationType, Snowflake] = msgspec.field(default_factory=dict)
    context: ApplicationContextType | None = None
    attachment_size_limit: int | None = None

    @property
    def command_id(self) -> Snowflake:
        return self.data.id

    @property
    def command_name(self) -> str:
        return self.data.name

    @property
    def command_type(self) -> CommandType:
        return self.data.type

    @property
    def registered_guild_id(self) -> Snowflake | None:
        return self.data.guild_id

    @property
    def options(self) -> list[CommandInteractionOption] | None:
        return self.data.options

    @property
    def resolved(self) -> ResolvedOptionData | None:
        return self.data.resolved

    @property
    def target_id(self) -> Snowflake | None:
        return self.data.target_id

    @property
    def channel_id(self) -> Snowflake:
        return self.channel.id


class InteractionEnvelope(msgspec.Struct, gc=False):
    """Lightweight envelope for fast interaction type dispatch and 400 rejection."""

    type: InteractionType


_COMMAND_INTERACTION_DECODER = msgspec.json.Decoder(CommandInteraction, strict=False)
_ENVELOPE_DECODER = msgspec.json.Decoder(InteractionEnvelope, strict=False)


def run_interaction_create(raw: bytes) -> CommandInteraction:
    """Decode a raw APPLICATION_COMMAND interaction JSON payload."""
    return _COMMAND_INTERACTION_DECODER.decode(raw)


def run_interaction_400_reject(raw: bytes) -> int:
    """Validate an interaction envelope, returning 400 on malformed or invalid payloads."""
    try:
        _ENVELOPE_DECODER.decode(raw)
    except (msgspec.DecodeError, msgspec.ValidationError):
        return 400
    return 200
