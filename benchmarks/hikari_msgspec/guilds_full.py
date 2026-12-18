"""Full-cache GUILD_CREATE deserialization using C-native msgspec.Struct(..., gc=False).

Replaces Hikari's `EntityFactoryImpl.deserialize_gateway_guild` + all 9 collection
materializers (`guild`, `roles`, `emojis`, `stickers`, `channels`, `threads`,
`members`, `presences`, `voice_states`) in a single C decode pass followed by
dict indexing.
"""

from __future__ import annotations

import datetime

import msgspec

from .primitives import ActivityType
from .primitives import ChannelFlagBits
from .primitives import Color
from .primitives import GuildExplicitContentFilterLevel
from .primitives import GuildMemberFlagsBits
from .primitives import GuildMessageNotificationsLevel
from .primitives import GuildMFALevel
from .primitives import GuildNSFWLevel
from .primitives import GuildPremiumTier
from .primitives import GuildSystemChannelFlagBits
from .primitives import GuildVerificationLevel
from .primitives import Locale
from .primitives import PermissionOverwriteType
from .primitives import PermissionsBits
from .primitives import Snowflake
from .primitives import Status
from .primitives import StickerFormatType
from .primitives import StickerType
from .primitives import UserFlagBits
from .primitives import VideoQualityMode


class User(msgspec.Struct, gc=False):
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


class Member(msgspec.Struct, gc=False):
    user: User
    roles: list[Snowflake]
    joined_at: datetime.datetime | None = None
    nick: str | None = None
    avatar: str | None = None
    banner: str | None = None
    premium_since: datetime.datetime | None = None
    deaf: bool = False
    mute: bool = False
    pending: bool = False
    communication_disabled_until: datetime.datetime | None = None
    flags: GuildMemberFlagsBits = GuildMemberFlagsBits(0)


class RoleTags(msgspec.Struct, gc=False):
    bot_id: Snowflake | None = None
    integration_id: Snowflake | None = None
    subscription_listing_id: Snowflake | None = None
    premium_subscriber: None = None
    available_for_purchase: None = None
    guild_connections: None = None


class Role(msgspec.Struct, gc=False):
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
    tags: RoleTags | None = None
    flags: int = 0


class KnownCustomEmoji(msgspec.Struct, gc=False):
    id: Snowflake
    name: str | None
    roles: list[Snowflake] = msgspec.field(default_factory=list)
    user: User | None = None
    require_colons: bool = True
    managed: bool = False
    animated: bool = False
    available: bool = True


class GuildSticker(msgspec.Struct, gc=False):
    id: Snowflake
    name: str
    tags: str
    type: StickerType
    format_type: StickerFormatType
    description: str | None = None
    available: bool = True
    guild_id: Snowflake | None = None
    user: User | None = None
    sort_value: int | None = None


class PermissionOverwrite(msgspec.Struct, gc=False):
    id: Snowflake
    type: PermissionOverwriteType
    allow: PermissionsBits
    deny: PermissionsBits


class _GuildChannelBase(msgspec.Struct, tag_field="type", gc=False):
    id: Snowflake
    name: str
    position: int
    guild_id: Snowflake | None = None
    permission_overwrites: list[PermissionOverwrite] = msgspec.field(default_factory=list)
    nsfw: bool = False
    parent_id: Snowflake | None = None
    flags: ChannelFlagBits = ChannelFlagBits(0)


class GuildTextChannel(_GuildChannelBase, tag_field="type", tag=0, gc=False):
    topic: str | None = None
    last_message_id: Snowflake | None = None
    last_pin_timestamp: datetime.datetime | None = None
    rate_limit_per_user: int = 0
    default_auto_archive_duration: int = 1440


class GuildVoiceChannel(_GuildChannelBase, tag_field="type", tag=2, gc=False):
    bitrate: int = 64000
    user_limit: int = 0
    rtc_region: str | None = None
    video_quality_mode: VideoQualityMode = VideoQualityMode.AUTO
    last_message_id: Snowflake | None = None
    rate_limit_per_user: int = 0


class GuildCategory(_GuildChannelBase, tag_field="type", tag=4, gc=False):
    pass


class GuildNewsChannel(_GuildChannelBase, tag_field="type", tag=5, gc=False):
    topic: str | None = None
    last_message_id: Snowflake | None = None
    last_pin_timestamp: datetime.datetime | None = None
    default_auto_archive_duration: int = 1440


class GuildStageChannel(_GuildChannelBase, tag_field="type", tag=13, gc=False):
    bitrate: int = 64000
    user_limit: int = 0
    rtc_region: str | None = None
    video_quality_mode: VideoQualityMode = VideoQualityMode.AUTO
    last_message_id: Snowflake | None = None
    topic: str | None = None


GuildChannel = GuildTextChannel | GuildVoiceChannel | GuildCategory | GuildNewsChannel | GuildStageChannel


class ThreadMetadata(msgspec.Struct, gc=False):
    archived: bool
    auto_archive_duration: int
    archive_timestamp: datetime.datetime
    locked: bool
    invitable: bool = True
    create_timestamp: datetime.datetime | None = None


class ThreadMember(msgspec.Struct, gc=False):
    join_timestamp: datetime.datetime
    flags: int = 0
    id: Snowflake | None = None
    user_id: Snowflake | None = None


class _GuildThreadBase(msgspec.Struct, tag_field="type", gc=False):
    id: Snowflake
    name: str
    parent_id: Snowflake
    owner_id: Snowflake
    thread_metadata: ThreadMetadata
    guild_id: Snowflake | None = None
    last_message_id: Snowflake | None = None
    last_pin_timestamp: datetime.datetime | None = None
    message_count: int = 0
    member_count: int = 0
    rate_limit_per_user: int = 0
    flags: ChannelFlagBits = ChannelFlagBits(0)
    member: ThreadMember | None = None
    applied_tags: list[Snowflake] = msgspec.field(default_factory=list)


class GuildNewsThread(_GuildThreadBase, tag_field="type", tag=10, gc=False):
    pass


class GuildPublicThread(_GuildThreadBase, tag_field="type", tag=11, gc=False):
    pass


class GuildPrivateThread(_GuildThreadBase, tag_field="type", tag=12, gc=False):
    pass


GuildThread = GuildNewsThread | GuildPublicThread | GuildPrivateThread


class PresenceUser(msgspec.Struct, gc=False):
    id: Snowflake


class ClientStatus(msgspec.Struct, gc=False):
    desktop: Status = Status.OFFLINE
    mobile: Status = Status.OFFLINE
    web: Status = Status.OFFLINE
    vr: Status = Status.OFFLINE


class ActivityTimestamps(msgspec.Struct, gc=False):
    start: int | None = None
    end: int | None = None


class ActivityParty(msgspec.Struct, gc=False):
    id: str | None = None
    size: tuple[int, int] | None = None


class ActivityAssets(msgspec.Struct, gc=False):
    large_image: str | None = None
    large_text: str | None = None
    small_image: str | None = None
    small_text: str | None = None


class ActivitySecrets(msgspec.Struct, gc=False):
    join: str | None = None
    spectate: str | None = None
    match: str | None = None


class ActivityEmoji(msgspec.Struct, gc=False):
    name: str
    id: Snowflake | None = None
    animated: bool = False


class Activity(msgspec.Struct, gc=False):
    name: str
    type: ActivityType
    created_at: int
    url: str | None = None
    timestamps: ActivityTimestamps | None = None
    application_id: Snowflake | None = None
    details: str | None = None
    state: str | None = None
    emoji: ActivityEmoji | None = None
    party: ActivityParty | None = None
    assets: ActivityAssets | None = None
    secrets: ActivitySecrets | None = None
    instance: bool | None = None
    flags: int | None = None
    buttons: list[str] = msgspec.field(default_factory=list)


class MemberPresence(msgspec.Struct, gc=False):
    user: PresenceUser
    status: Status
    activities: list[Activity]
    client_status: ClientStatus
    guild_id: Snowflake | None = None


class VoiceState(msgspec.Struct, gc=False):
    user_id: Snowflake
    session_id: str
    deaf: bool
    mute: bool
    self_deaf: bool
    self_mute: bool
    self_video: bool
    suppress: bool
    guild_id: Snowflake | None = None
    channel_id: Snowflake | None = None
    member: Member | None = None
    self_stream: bool = False
    request_to_speak_timestamp: datetime.datetime | None = None


class GuildIncidents(msgspec.Struct, gc=False):
    invites_disabled_until: datetime.datetime | None = None
    dms_disabled_until: datetime.datetime | None = None
    dm_spam_detected_at: datetime.datetime | None = None
    raid_detected_at: datetime.datetime | None = None


class FullGatewayGuild(msgspec.Struct, gc=False):
    id: Snowflake
    name: str
    owner_id: Snowflake
    afk_timeout: int
    verification_level: GuildVerificationLevel
    default_message_notifications: GuildMessageNotificationsLevel
    explicit_content_filter: GuildExplicitContentFilterLevel
    mfa_level: GuildMFALevel
    roles: list[Role] = msgspec.field(default_factory=list)
    emojis: list[KnownCustomEmoji] = msgspec.field(default_factory=list)
    stickers: list[GuildSticker] = msgspec.field(default_factory=list)
    features: list[str] = msgspec.field(default_factory=list)
    channels: list[GuildChannel] = msgspec.field(default_factory=list)
    threads: list[GuildThread] = msgspec.field(default_factory=list)
    members: list[Member] = msgspec.field(default_factory=list)
    presences: list[MemberPresence] = msgspec.field(default_factory=list)
    voice_states: list[VoiceState] = msgspec.field(default_factory=list)
    icon: str | None = None
    splash: str | None = None
    discovery_splash: str | None = None
    afk_channel_id: Snowflake | None = None
    widget_enabled: bool = False
    widget_channel_id: Snowflake | None = None
    application_id: Snowflake | None = None
    system_channel_id: Snowflake | None = None
    system_channel_flags: GuildSystemChannelFlagBits = GuildSystemChannelFlagBits(0)
    rules_channel_id: Snowflake | None = None
    joined_at: datetime.datetime | None = None
    large: bool = False
    unavailable: bool = False
    member_count: int = 0
    max_presences: int | None = None
    max_members: int | None = None
    vanity_url_code: str | None = None
    description: str | None = None
    banner: str | None = None
    premium_tier: GuildPremiumTier = GuildPremiumTier.NONE
    premium_subscription_count: int = 0
    preferred_locale: Locale = Locale.EN_US
    public_updates_channel_id: Snowflake | None = None
    max_video_channel_users: int | None = None
    nsfw_level: GuildNSFWLevel = GuildNSFWLevel.DEFAULT
    incidents_data: GuildIncidents | None = None


class FullGuildFrame(msgspec.Struct, gc=False):
    op: int
    d: FullGatewayGuild
    s: int | None = None
    t: str | None = None


_FULL_GUILD_DECODER = msgspec.json.Decoder(FullGuildFrame, strict=False)


def decode_guild_full_raw(raw: bytes) -> FullGuildFrame:
    """Pure C single-pass decode of a full GUILD_CREATE gateway frame."""
    return _FULL_GUILD_DECODER.decode(raw)


def index_guild_full(
    frame: FullGuildFrame,
) -> tuple[
    FullGatewayGuild,
    dict[Snowflake, Role],
    dict[Snowflake, KnownCustomEmoji],
    dict[Snowflake, GuildSticker],
    dict[Snowflake, GuildChannel],
    dict[Snowflake, GuildThread],
    dict[Snowflake, Member],
    dict[Snowflake, MemberPresence],
    dict[Snowflake, VoiceState],
]:
    """Build the 9-tuple matching Hikari's full_materialize_guild."""
    guild = frame.d
    return (
        guild,
        {r.id: r for r in guild.roles},
        {e.id: e for e in guild.emojis},
        {s.id: s for s in guild.stickers},
        {c.id: c for c in guild.channels},
        {t.id: t for t in guild.threads},
        {m.user.id: m for m in guild.members},
        {p.user.id: p for p in guild.presences},
        {v.user_id: v for v in guild.voice_states},
    )


def run_guild_full_cache(
    raw: bytes,
) -> tuple[
    FullGatewayGuild,
    dict[Snowflake, Role],
    dict[Snowflake, KnownCustomEmoji],
    dict[Snowflake, GuildSticker],
    dict[Snowflake, GuildChannel],
    dict[Snowflake, GuildThread],
    dict[Snowflake, Member],
    dict[Snowflake, MemberPresence],
    dict[Snowflake, VoiceState],
]:
    """Decode and index a full GUILD_CREATE payload into Hikari's 9-tuple cache shape."""
    return index_guild_full(decode_guild_full_raw(raw))
