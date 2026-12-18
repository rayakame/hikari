"""Outbound rich message models using C-native msgspec.Struct encoding.

Replaces `hikari.Embed` + `EntityFactoryImpl.serialize_embed` +
`MessageActionRowBuilder` + `JSONObjectBuilder` with acyclic
`msgspec.Struct(..., omit_defaults=True, gc=False)` models that serialize
directly to compact Discord JSON bytes in C with zero intermediate dicts
and zero `enc_hook` callbacks.
"""

from __future__ import annotations

import datetime
import typing

import msgspec

from .primitives import ButtonStyle
from .primitives import Color
from .primitives import MessageFlag
from .primitives import Snowflake

__all__: typing.Sequence[str] = (
    "CreateMessagePayload",
    "OutboundActionRow",
    "OutboundAllowedMentions",
    "OutboundButton",
    "OutboundEmbed",
    "OutboundEmbedAuthor",
    "OutboundEmbedField",
    "OutboundEmbedFooter",
    "OutboundEmbedMedia",
    "OutboundMessageReference",
    "OutboundPartialEmoji",
    "OutboundSelectOption",
    "OutboundTextSelectMenu",
    "build_rich_message_struct",
    "encode_rich_message_struct",
    "run_outbound_rich_message",
)


class OutboundPartialEmoji(msgspec.Struct, omit_defaults=True, gc=False):
    id: Snowflake | msgspec.UnsetType = msgspec.UNSET
    name: str | msgspec.UnsetType = msgspec.UNSET
    animated: bool | msgspec.UnsetType = msgspec.UNSET


class OutboundEmbedAuthor(msgspec.Struct, omit_defaults=True, gc=False):
    name: str
    url: str | msgspec.UnsetType = msgspec.UNSET
    icon_url: str | msgspec.UnsetType = msgspec.UNSET


class OutboundEmbedFooter(msgspec.Struct, omit_defaults=True, gc=False):
    text: str
    icon_url: str | msgspec.UnsetType = msgspec.UNSET


class OutboundEmbedMedia(msgspec.Struct, omit_defaults=True, gc=False):
    url: str


class OutboundEmbedField(msgspec.Struct, omit_defaults=True, gc=False):
    name: str
    value: str
    inline: bool | msgspec.UnsetType = msgspec.UNSET


class OutboundEmbed(msgspec.Struct, omit_defaults=True, gc=False):
    title: str | msgspec.UnsetType = msgspec.UNSET
    description: str | msgspec.UnsetType = msgspec.UNSET
    url: str | msgspec.UnsetType = msgspec.UNSET
    timestamp: datetime.datetime | msgspec.UnsetType = msgspec.UNSET
    color: Color | msgspec.UnsetType = msgspec.UNSET
    footer: OutboundEmbedFooter | msgspec.UnsetType = msgspec.UNSET
    image: OutboundEmbedMedia | msgspec.UnsetType = msgspec.UNSET
    thumbnail: OutboundEmbedMedia | msgspec.UnsetType = msgspec.UNSET
    author: OutboundEmbedAuthor | msgspec.UnsetType = msgspec.UNSET
    fields: list[OutboundEmbedField] | msgspec.UnsetType = msgspec.UNSET


class OutboundButton(msgspec.Struct, tag_field="type", tag=2, omit_defaults=True, gc=False):
    style: ButtonStyle
    disabled: bool | msgspec.UnsetType = msgspec.UNSET
    id: int | msgspec.UnsetType = msgspec.UNSET
    label: str | msgspec.UnsetType = msgspec.UNSET
    emoji: OutboundPartialEmoji | msgspec.UnsetType = msgspec.UNSET
    custom_id: str | msgspec.UnsetType = msgspec.UNSET
    url: str | msgspec.UnsetType = msgspec.UNSET
    sku_id: Snowflake | msgspec.UnsetType = msgspec.UNSET


class OutboundSelectOption(msgspec.Struct, omit_defaults=True, gc=False):
    label: str
    value: str
    default: bool | msgspec.UnsetType = msgspec.UNSET
    description: str | msgspec.UnsetType = msgspec.UNSET
    emoji: OutboundPartialEmoji | msgspec.UnsetType = msgspec.UNSET


class OutboundTextSelectMenu(msgspec.Struct, tag_field="type", tag=3, omit_defaults=True, gc=False):
    custom_id: str
    id: int | msgspec.UnsetType = msgspec.UNSET
    placeholder: str | msgspec.UnsetType = msgspec.UNSET
    min_values: int | msgspec.UnsetType = msgspec.UNSET
    max_values: int | msgspec.UnsetType = msgspec.UNSET
    disabled: bool | msgspec.UnsetType = msgspec.UNSET
    required: bool | msgspec.UnsetType = msgspec.UNSET
    options: list[OutboundSelectOption] | msgspec.UnsetType = msgspec.UNSET


class OutboundActionRow(msgspec.Struct, tag_field="type", tag=1, omit_defaults=True, gc=False):
    components: list[OutboundButton | OutboundTextSelectMenu]
    id: int | msgspec.UnsetType = msgspec.UNSET


class OutboundMessageReference(msgspec.Struct, omit_defaults=True, gc=False):
    channel_id: Snowflake | msgspec.UnsetType = msgspec.UNSET
    guild_id: Snowflake | msgspec.UnsetType = msgspec.UNSET
    message_id: Snowflake | msgspec.UnsetType = msgspec.UNSET
    fail_if_not_exists: bool | msgspec.UnsetType = msgspec.UNSET
    type: int | msgspec.UnsetType = msgspec.UNSET


class OutboundAllowedMentions(msgspec.Struct, omit_defaults=True, gc=False):
    parse: list[str] | msgspec.UnsetType = msgspec.UNSET
    roles: list[Snowflake] | msgspec.UnsetType = msgspec.UNSET
    users: list[Snowflake] | msgspec.UnsetType = msgspec.UNSET
    replied_user: bool | msgspec.UnsetType = msgspec.UNSET


class CreateMessagePayload(msgspec.Struct, omit_defaults=True, gc=False):
    content: str | msgspec.UnsetType = msgspec.UNSET
    nonce: str | int | msgspec.UnsetType = msgspec.UNSET
    tts: bool | msgspec.UnsetType = msgspec.UNSET
    flags: MessageFlag | msgspec.UnsetType = msgspec.UNSET
    embeds: list[OutboundEmbed] | msgspec.UnsetType = msgspec.UNSET
    allowed_mentions: OutboundAllowedMentions | msgspec.UnsetType = msgspec.UNSET
    components: list[OutboundActionRow] | msgspec.UnsetType = msgspec.UNSET
    sticker_ids: list[Snowflake] | msgspec.UnsetType = msgspec.UNSET
    message_reference: OutboundMessageReference | msgspec.UnsetType = msgspec.UNSET
    enforce_nonce: bool | msgspec.UnsetType = msgspec.UNSET


_ENCODER = msgspec.json.Encoder()


def build_rich_message_struct() -> CreateMessagePayload:
    """Construct the rich outbound message struct tree fresh on every call."""
    return CreateMessagePayload(
        content="Review pending case.",
        flags=MessageFlag.EPHEMERAL | MessageFlag.SUPPRESS_NOTIFICATIONS,
        embeds=[
            OutboundEmbed(
                title="Moderation Action Required",
                description="Select an action below or open the full audit trail.",
                timestamp=datetime.datetime(2026, 11, 18, 14, 22, 16, tzinfo=datetime.UTC),
                color=Color(0x5865F2),
                footer=OutboundEmbedFooter(text="Case #88412"),
                author=OutboundEmbedAuthor(name="Audit Guard", url="https://github.com/hikari-py/hikari"),
                fields=[
                    OutboundEmbedField(name="Target", value="<@115590097100865542>", inline=True),
                    OutboundEmbedField(name="Channel", value="<#947643783913308301>", inline=True),
                    OutboundEmbedField(name="Rule", value="Anti-Spam Threshold", inline=False),
                ],
            )
        ],
        components=[
            OutboundActionRow(
                components=[
                    OutboundButton(
                        style=ButtonStyle.PRIMARY, disabled=False, label="Approve", custom_id="approve_88412"
                    ),
                    OutboundButton(style=ButtonStyle.DANGER, disabled=False, label="Ban User", custom_id="ban_88412"),
                    OutboundButton(
                        style=ButtonStyle.SECONDARY, disabled=False, label="Dismiss", custom_id="dismiss_88412"
                    ),
                ]
            ),
            OutboundActionRow(
                components=[
                    OutboundTextSelectMenu(
                        custom_id="action_select_88412",
                        placeholder="Choose timeout duration",
                        min_values=0,
                        max_values=1,
                        disabled=False,
                        options=[
                            OutboundSelectOption(
                                label="5 minutes", value="300", default=False, description="Short cooldown"
                            ),
                            OutboundSelectOption(
                                label="1 hour", value="3600", default=False, description="Standard timeout"
                            ),
                            OutboundSelectOption(
                                label="24 hours", value="86400", default=False, description="Extended timeout"
                            ),
                        ],
                    )
                ]
            ),
        ],
        message_reference=OutboundMessageReference(
            channel_id=Snowflake(947643783913308301),
            guild_id=Snowflake(265828729970753537),
            message_id=Snowflake(1290456789012345678),
        ),
    )


def encode_rich_message_struct(payload: CreateMessagePayload) -> bytes:
    """Encode a CreateMessagePayload struct directly to JSON bytes in C."""
    return _ENCODER.encode(payload)


def run_outbound_rich_message() -> bytes:
    """Build and encode the rich outbound message in one end-to-end call."""
    return _ENCODER.encode(build_rich_message_struct())
