"""msgspec.Struct models for Discord messages, embeds, and inbound components.

Replaces `hikari/messages.py`, `hikari/embeds.py`, and inbound components from
`hikari/components.py` with acyclic `gc=False` C structs decoded natively via
`msgspec.json.Decoder(..., strict=False)`.
"""

from __future__ import annotations

import datetime
import enum

import msgspec

from .primitives import ButtonStyle
from .primitives import ChannelType
from .primitives import Color
from .primitives import GuildMemberFlagsBits
from .primitives import InteractionType
from .primitives import MessageFlagBits
from .primitives import MessageType
from .primitives import PermissionsBits
from .primitives import Snowflake
from .primitives import StickerFormatType
from .primitives import UserFlagBits

__all__ = (
    "ActionRowChildComponent",
    "ActionRowComponent",
    "Attachment",
    "AttachmentFlag",
    "ButtonComponent",
    "ChannelMention",
    "ChannelSelectMenuComponent",
    "Embed",
    "EmbedAuthor",
    "EmbedField",
    "EmbedFlag",
    "EmbedFooter",
    "EmbedImage",
    "EmbedMediaFlag",
    "EmbedProvider",
    "EmbedVideo",
    "GatewayMessageFrame",
    "MentionableSelectMenuComponent",
    "Message",
    "MessageActivity",
    "MessageActivityType",
    "MessageApplication",
    "MessageInteractionMetadata",
    "MessageReference",
    "MessageReferenceType",
    "MessageSnapshot",
    "MessageSnapshotPayload",
    "PartialEmoji",
    "PartialMember",
    "Reaction",
    "ReactionCountDetails",
    "ReactionType",
    "RoleSelectMenuComponent",
    "SelectDefaultValue",
    "SelectMenuOption",
    "SeparatorComponent",
    "StickerItem",
    "TextDisplayComponent",
    "TextInputComponent",
    "TextInputStyle",
    "TextSelectMenuComponent",
    "TopLevelComponent",
    "User",
    "UserSelectMenuComponent",
    "_MSG_FRAME_DECODER",
    "_MSG_LIST_DECODER",
    "run_fetch_messages_100",
    "run_message_create",
)


# ---------------------------------------------------------------------------
# Enums specific to messages, embeds, and components
# ---------------------------------------------------------------------------


class MessageReferenceType(enum.IntEnum):
    DEFAULT = 0
    FORWARD = 1


class MessageActivityType(enum.IntEnum):
    NONE = 0
    JOIN = 1
    SPECTATE = 2
    LISTEN = 3
    JOIN_REQUEST = 5
    STREAM_REQUEST = 6


class AttachmentFlag(enum.IntFlag):
    NONE = 0
    IS_CLIP = 1 << 0
    IS_THUMBNAIL = 1 << 1
    IS_REMIX = 1 << 2
    IS_SPOILER = 1 << 3
    CONTAINS_EXPLICIT_CONTENT = 1 << 4
    IS_ANIMATED = 1 << 5
    CONTAINS_GORE_CONTENT = 1 << 6
    CONTAINS_SELF_HARM_CONTENT = 1 << 7


class ReactionType(enum.IntEnum):
    NORMAL = 0
    BURST = 1


class EmbedFlag(enum.IntFlag):
    NONE = 0
    CONTAINS_EXPLICIT_CONTENT = 1 << 4
    IS_CONTENT_INVENTORY_ENTRY = 1 << 5
    CONTAINS_GORE_CONTENT = 1 << 6
    CONTAINS_SELF_HARM_CONTENT = 1 << 7


class EmbedMediaFlag(enum.IntFlag):
    NONE = 0
    IS_ANIMATED = 1 << 5


class TextInputStyle(enum.IntEnum):
    SHORT = 1
    PARAGRAPH = 2


# ---------------------------------------------------------------------------
# User, Member, and Emoji sub-models
# ---------------------------------------------------------------------------


class PartialMember(msgspec.Struct, gc=False):
    nick: str | None = None
    roles: list[Snowflake] = msgspec.field(default_factory=list)
    joined_at: datetime.datetime | None = None
    premium_since: datetime.datetime | None = None
    avatar: str | None = None
    banner: str | None = None
    deaf: bool = False
    mute: bool = False
    pending: bool = False
    communication_disabled_until: datetime.datetime | None = None
    flags: GuildMemberFlagsBits = GuildMemberFlagsBits(0)
    permissions: PermissionsBits | None = None


class User(msgspec.Struct, gc=False):
    id: Snowflake
    username: str
    discriminator: str = "0"
    global_name: str | None = None
    avatar: str | None = None
    banner: str | None = None
    accent_color: Color | None = None
    bot: bool = False
    system: bool = False
    public_flags: UserFlagBits = UserFlagBits(0)
    flags: UserFlagBits = UserFlagBits(0)
    premium_type: int | None = None
    member: PartialMember | None = None


class PartialEmoji(msgspec.Struct, gc=False):
    id: Snowflake | None = None
    name: str | None = None
    animated: bool = False


# ---------------------------------------------------------------------------
# Embed models (replacing hikari/embeds.py)
# ---------------------------------------------------------------------------


class EmbedFooter(msgspec.Struct, gc=False):
    text: str
    icon_url: str | None = None
    proxy_icon_url: str | None = None


class EmbedImage(msgspec.Struct, gc=False):
    url: str
    proxy_url: str | None = None
    height: int | None = None
    width: int | None = None
    placeholder: str | None = None
    placeholder_version: int | None = None
    flags: EmbedMediaFlag = EmbedMediaFlag.NONE


class EmbedVideo(msgspec.Struct, gc=False):
    url: str | None = None
    proxy_url: str | None = None
    height: int | None = None
    width: int | None = None
    placeholder: str | None = None
    placeholder_version: int | None = None
    flags: EmbedMediaFlag = EmbedMediaFlag.NONE


class EmbedProvider(msgspec.Struct, gc=False):
    name: str | None = None
    url: str | None = None


class EmbedAuthor(msgspec.Struct, gc=False):
    name: str
    url: str | None = None
    icon_url: str | None = None
    proxy_icon_url: str | None = None


class EmbedField(msgspec.Struct, gc=False):
    name: str
    value: str
    inline: bool = False


class Embed(msgspec.Struct, gc=False):
    title: str | None = None
    type: str | None = None
    description: str | None = None
    url: str | None = None
    timestamp: datetime.datetime | None = None
    color: Color | None = None
    footer: EmbedFooter | None = None
    image: EmbedImage | None = None
    thumbnail: EmbedImage | None = None
    video: EmbedVideo | None = None
    provider: EmbedProvider | None = None
    author: EmbedAuthor | None = None
    fields: list[EmbedField] = msgspec.field(default_factory=list)
    flags: EmbedFlag = EmbedFlag.NONE


# ---------------------------------------------------------------------------
# Inbound Component models (C tagged unions via tag_field="type")
# ---------------------------------------------------------------------------


class SelectMenuOption(msgspec.Struct, gc=False):
    label: str
    value: str
    description: str | None = None
    emoji: PartialEmoji | None = None
    default: bool = False


class SelectDefaultValue(msgspec.Struct, gc=False):
    id: Snowflake
    type: str


class ButtonComponent(msgspec.Struct, tag_field="type", tag=2, gc=False):
    style: ButtonStyle
    id: int | None = None
    label: str | None = None
    emoji: PartialEmoji | None = None
    custom_id: str | None = None
    sku_id: Snowflake | None = None
    url: str | None = None
    disabled: bool = False


class TextSelectMenuComponent(msgspec.Struct, tag_field="type", tag=3, gc=False):
    custom_id: str
    options: list[SelectMenuOption] = msgspec.field(default_factory=list)
    id: int | None = None
    placeholder: str | None = None
    min_values: int = 1
    max_values: int = 1
    disabled: bool = False


class TextInputComponent(msgspec.Struct, tag_field="type", tag=4, gc=False):
    custom_id: str
    id: int | None = None
    style: TextInputStyle | None = None
    label: str | None = None
    min_length: int | None = None
    max_length: int | None = None
    required: bool = True
    value: str | None = None
    placeholder: str | None = None


class UserSelectMenuComponent(msgspec.Struct, tag_field="type", tag=5, gc=False):
    custom_id: str
    id: int | None = None
    placeholder: str | None = None
    default_values: list[SelectDefaultValue] | None = None
    min_values: int = 1
    max_values: int = 1
    disabled: bool = False


class RoleSelectMenuComponent(msgspec.Struct, tag_field="type", tag=6, gc=False):
    custom_id: str
    id: int | None = None
    placeholder: str | None = None
    default_values: list[SelectDefaultValue] | None = None
    min_values: int = 1
    max_values: int = 1
    disabled: bool = False


class MentionableSelectMenuComponent(msgspec.Struct, tag_field="type", tag=7, gc=False):
    custom_id: str
    id: int | None = None
    placeholder: str | None = None
    default_values: list[SelectDefaultValue] | None = None
    min_values: int = 1
    max_values: int = 1
    disabled: bool = False


class ChannelSelectMenuComponent(msgspec.Struct, tag_field="type", tag=8, gc=False):
    custom_id: str
    id: int | None = None
    channel_types: list[ChannelType] | None = None
    placeholder: str | None = None
    default_values: list[SelectDefaultValue] | None = None
    min_values: int = 1
    max_values: int = 1
    disabled: bool = False


ActionRowChildComponent = (
    ButtonComponent
    | TextSelectMenuComponent
    | TextInputComponent
    | UserSelectMenuComponent
    | RoleSelectMenuComponent
    | MentionableSelectMenuComponent
    | ChannelSelectMenuComponent
)


class ActionRowComponent(msgspec.Struct, tag_field="type", tag=1, gc=False):
    components: list[ActionRowChildComponent] = msgspec.field(default_factory=list)
    id: int | None = None


class TextDisplayComponent(msgspec.Struct, tag_field="type", tag=10, gc=False):
    content: str
    id: int | None = None


class SeparatorComponent(msgspec.Struct, tag_field="type", tag=14, gc=False):
    id: int | None = None
    divider: bool = True
    spacing: int = 1


TopLevelComponent = ActionRowComponent | TextDisplayComponent | SeparatorComponent


# ---------------------------------------------------------------------------
# Message models (replacing hikari/messages.py)
# ---------------------------------------------------------------------------


class ChannelMention(msgspec.Struct, gc=False):
    id: Snowflake
    guild_id: Snowflake
    type: ChannelType
    name: str


class Attachment(msgspec.Struct, gc=False):
    id: Snowflake
    filename: str
    size: int
    url: str
    proxy_url: str
    title: str | None = None
    description: str | None = None
    content_type: str | None = None
    height: int | None = None
    width: int | None = None
    ephemeral: bool = False
    duration_secs: float | None = None
    waveform: str | None = None
    placeholder: str | None = None
    placeholder_version: int | None = None
    flags: AttachmentFlag = AttachmentFlag.NONE


class ReactionCountDetails(msgspec.Struct, gc=False):
    burst: int
    normal: int


class Reaction(msgspec.Struct, gc=False):
    count: int
    count_details: ReactionCountDetails
    me: bool
    me_burst: bool
    emoji: PartialEmoji
    burst_colors: list[str] = msgspec.field(default_factory=list)


class MessageActivity(msgspec.Struct, gc=False):
    type: MessageActivityType
    party_id: str | None = None


class MessageReference(msgspec.Struct, gc=False):
    type: MessageReferenceType = MessageReferenceType.DEFAULT
    message_id: Snowflake | None = None
    channel_id: Snowflake | None = None
    guild_id: Snowflake | None = None
    fail_if_not_exists: bool | None = None


class MessageApplication(msgspec.Struct, gc=False):
    id: Snowflake
    name: str
    description: str = ""
    icon: str | None = None
    cover_image: str | None = None


class MessageInteractionMetadata(msgspec.Struct, gc=False):
    id: Snowflake
    type: InteractionType
    user: User
    original_response_message_id: Snowflake | None = None
    interacted_message_id: Snowflake | None = None


class StickerItem(msgspec.Struct, gc=False):
    id: Snowflake
    name: str
    format_type: StickerFormatType


class MessageSnapshotPayload(msgspec.Struct, gc=False):
    type: MessageType = MessageType.DEFAULT
    content: str = ""
    embeds: list[Embed] = msgspec.field(default_factory=list)
    attachments: list[Attachment] = msgspec.field(default_factory=list)
    timestamp: datetime.datetime | None = None
    edited_timestamp: datetime.datetime | None = None
    flags: MessageFlagBits = MessageFlagBits(0)
    mentions: list[User] = msgspec.field(default_factory=list)
    mention_roles: list[Snowflake] = msgspec.field(default_factory=list)
    sticker_items: list[StickerItem] | None = None
    components: list[TopLevelComponent] = msgspec.field(default_factory=list)


class MessageSnapshot(msgspec.Struct, gc=False):
    message: MessageSnapshotPayload


class Message(msgspec.Struct, gc=False):
    id: Snowflake
    channel_id: Snowflake
    author: User
    content: str
    timestamp: datetime.datetime
    edited_timestamp: datetime.datetime | None = None
    tts: bool = False
    mention_everyone: bool = False
    mentions: list[User] = msgspec.field(default_factory=list)
    mention_roles: list[Snowflake] = msgspec.field(default_factory=list)
    mention_channels: list[ChannelMention] = msgspec.field(default_factory=list)
    attachments: list[Attachment] = msgspec.field(default_factory=list)
    embeds: list[Embed] = msgspec.field(default_factory=list)
    reactions: list[Reaction] = msgspec.field(default_factory=list)
    nonce: str | int | None = None
    pinned: bool = False
    webhook_id: Snowflake | None = None
    type: MessageType = MessageType.DEFAULT
    activity: MessageActivity | None = None
    application: MessageApplication | None = None
    application_id: Snowflake | None = None
    message_reference: MessageReference | None = None
    flags: MessageFlagBits = MessageFlagBits(0)
    referenced_message: Message | None = None
    interaction_metadata: MessageInteractionMetadata | None = None
    components: list[TopLevelComponent] = msgspec.field(default_factory=list)
    sticker_items: list[StickerItem] | None = None
    position: int | None = None
    message_snapshots: list[MessageSnapshot] | None = None
    guild_id: Snowflake | None = None
    member: PartialMember | None = None
    channel_type: ChannelType | None = None


class GatewayMessageFrame(msgspec.Struct, gc=False):
    op: int
    d: Message
    s: int | None = None
    t: str | None = None


_MSG_FRAME_DECODER = msgspec.json.Decoder(GatewayMessageFrame, strict=False)
_MSG_LIST_DECODER = msgspec.json.Decoder(list[Message], strict=False)


def run_message_create(raw: bytes) -> Message:
    return _MSG_FRAME_DECODER.decode(raw).d


def run_fetch_messages_100(raw: bytes) -> list[Message]:
    return _MSG_LIST_DECODER.decode(raw)
