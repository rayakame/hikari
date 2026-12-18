"""Stateless `GatewayGuild` deserialization models using `msgspec.Struct`.

Omits large sub-arrays (`members`, `presences`, `channels`, `threads`, `roles`,
`emojis`, `stickers`, `voice_states`) so msgspec's C JSON decoder skips them
directly without allocating intermediate dicts or lists.
"""

from __future__ import annotations

import datetime

import msgspec

from .primitives import GuildExplicitContentFilterLevel
from .primitives import GuildMessageNotificationsLevel
from .primitives import GuildMFALevel
from .primitives import GuildNSFWLevel
from .primitives import GuildPremiumTier
from .primitives import GuildSystemChannelFlag
from .primitives import GuildVerificationLevel
from .primitives import Locale
from .primitives import Snowflake

__all__ = ("GatewayGuild", "GuildIncidents", "StatelessGuildFrame", "run_guild_stateless")


class GuildIncidents(msgspec.Struct, gc=False):
    """Represents active incident timestamps for a guild."""

    invites_disabled_until: datetime.datetime | None = None
    dms_disabled_until: datetime.datetime | None = None
    dm_spam_detected_at: datetime.datetime | None = None
    raid_detected_at: datetime.datetime | None = None


class GatewayGuild(msgspec.Struct, gc=False):
    """Stateless `GatewayGuild` metadata parsed directly from `GUILD_CREATE`."""

    id: Snowflake
    name: str
    owner_id: Snowflake
    icon: str | None = None
    splash: str | None = None
    discovery_splash: str | None = None
    afk_channel_id: Snowflake | None = None
    afk_timeout: int = 0
    widget_enabled: bool | None = None
    widget_channel_id: Snowflake | None = None
    verification_level: GuildVerificationLevel = GuildVerificationLevel.NONE
    default_message_notifications: GuildMessageNotificationsLevel = GuildMessageNotificationsLevel.ALL_MESSAGES
    explicit_content_filter: GuildExplicitContentFilterLevel = GuildExplicitContentFilterLevel.DISABLED
    features: list[str] = msgspec.field(default_factory=list)
    mfa_level: GuildMFALevel = GuildMFALevel.NONE
    application_id: Snowflake | None = None
    system_channel_id: Snowflake | None = None
    system_channel_flags: GuildSystemChannelFlag = GuildSystemChannelFlag.NONE
    rules_channel_id: Snowflake | None = None
    joined_at: datetime.datetime | None = None
    large: bool | None = None
    unavailable: bool = False
    member_count: int | None = None
    max_presences: int | None = None
    max_members: int | None = None
    vanity_url_code: str | None = None
    description: str | None = None
    banner: str | None = None
    premium_tier: GuildPremiumTier = GuildPremiumTier.NONE
    premium_subscription_count: int | None = None
    preferred_locale: Locale = Locale.EN_US
    public_updates_channel_id: Snowflake | None = None
    max_video_channel_users: int | None = None
    nsfw_level: GuildNSFWLevel = GuildNSFWLevel.DEFAULT
    incidents_data: GuildIncidents | None = None


class StatelessGuildFrame(msgspec.Struct, gc=False):
    """Gateway dispatch frame carrying a stateless `GatewayGuild` payload."""

    op: int
    d: GatewayGuild
    s: int | None = None
    t: str | None = None


_DECODER = msgspec.json.Decoder(StatelessGuildFrame, strict=False)


def run_guild_stateless(raw: bytes) -> GatewayGuild:
    """Decode a raw `GUILD_CREATE` gateway frame into a stateless `GatewayGuild`."""
    return _DECODER.decode(raw).d
