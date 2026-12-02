import json
import os
from threading import Thread
import discord
from discord import app_commands
from discord.ext import commands
from flask import Flask

# ==========================================
# Configuration
# ==========================================
TOKEN = os.getenv("TOKEN")
PORT = int(os.getenv("PORT", 10000))
CONFIG_FILE = "bot_config.json"


def load_config() -> dict:
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                raw_vc = data.get("voice_channels", {})
                normalized_vc: dict[str, list[int]] = {}
                for guild_id, val in raw_vc.items():
                    if isinstance(val, list):
                        normalized_vc[str(guild_id)] = [int(x) for x in val]
                    elif isinstance(val, int):
                        normalized_vc[str(guild_id)] = [val]
                return {"voice_channels": normalized_vc}
        except Exception:
            pass
    return {"voice_channels": {}}


def save_config(data: dict) -> None:
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


config_data = load_config()

# ==========================================
# Keep-Alive Web Server (Render + UptimeRobot)
# ==========================================
app = Flask(__name__)


@app.route("/")
def home():
    return "Bot is online and running 24/7.", 200


def run_web():
    app.run(host="0.0.0.0", port=PORT)


def keep_alive():
    t = Thread(target=run_web, daemon=True)
    t.start()


# ==========================================
# Discord Bot Setup
# ==========================================
intents = discord.Intents.default()
intents.guilds = True
intents.members = True
intents.presences = True
intents.message_content = True
intents.voice_states = True


class CustomBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self):
        await self.tree.sync()


bot = CustomBot()


async def connect_to_voice(guild: discord.Guild, channel: discord.VoiceChannel) -> bool:
    try:
        current_vc = guild.voice_client
        if isinstance(current_vc, discord.VoiceClient):
            if current_vc.is_connected():
                if current_vc.channel and current_vc.channel.id == channel.id:
                    return True
                await current_vc.move_to(channel)
                return True
        await channel.connect(reconnect=True)
        return True
    except Exception as e:
        print(f"Failed to connect to VC {channel.id} in guild {guild.id}: {e}")
        return False


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    await bot.change_presence(
        activity=discord.Activity(
            type=discord.ActivityType.listening,
            name="Multi-Voice 24/7 & /copy",
        )
    )

    for guild_id_str, vc_ids in list(config_data.get("voice_channels", {}).items()):
        guild = bot.get_guild(int(guild_id_str))
        if not guild:
            continue
        for vc_id in vc_ids:
            channel = guild.get_channel(int(vc_id))
            if isinstance(channel, discord.VoiceChannel):
                await connect_to_voice(guild, channel)


@bot.event
async def on_voice_state_update(
    member: discord.Member,
    before: discord.VoiceState,
    after: discord.VoiceState,
):
    if bot.user is None or member.id != bot.user.id:
        return

    guild_id_str = str(member.guild.id)
    tracked_vcs = config_data.get("voice_channels", {}).get(guild_id_str, [])
    if not tracked_vcs:
        return

    if before.channel is not None and after.channel is None:
        if before.channel.id in tracked_vcs:
            target_channel = member.guild.get_channel(int(before.channel.id))
            if isinstance(target_channel, discord.VoiceChannel):
                await connect_to_voice(member.guild, target_channel)


# ==========================================
# Multi-Voice Commands (/play, /leave, /voices)
# ==========================================
@bot.tree.command(
    name="play",
    description="Join and track a voice channel 24/7 (supports multiple voice channels).",
)
@app_commands.describe(
    voice_channel="Select a voice channel (optional)",
    channel_id="Or paste a Voice Channel ID directly (great for large servers)",
)
async def play(
    interaction: discord.Interaction,
    voice_channel: discord.VoiceChannel | None = None,
    channel_id: str | None = None,
):
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message(
            "This command can only be used inside a server.", ephemeral=True
        )
        return

    target_vc: discord.VoiceChannel | None = voice_channel

    if target_vc is None and channel_id:
        cleaned = channel_id.strip()
        if cleaned.isdigit():
            ch = interaction.guild.get_channel(int(cleaned))
            if isinstance(ch, discord.VoiceChannel):
                target_vc = ch
            else:
                await interaction.response.send_message(
                    "Provided ID is not a valid voice channel in this server.",
                    ephemeral=True,
                )
                return
        else:
            await interaction.response.send_message(
                "Please enter a numeric Voice Channel ID.", ephemeral=True
            )
            return

    if target_vc is None:
        if interaction.user.voice and isinstance(
            interaction.user.voice.channel, discord.VoiceChannel
        ):
            target_vc = interaction.user.voice.channel
        else:
            await interaction.response.send_message(
                "Join a voice channel, pick one, or provide a Voice Channel ID.",
                ephemeral=True,
            )
            return

    await interaction.response.defer(ephemeral=True)

    connected = await connect_to_voice(interaction.guild, target_vc)
    if not connected:
        await interaction.followup.send(
            f"Failed to connect to {target_vc.mention}. Check bot permissions and PyNaCl.",
            ephemeral=True,
        )
        return

    guild_vcs = config_data.setdefault("voice_channels", {}).setdefault(
        str(interaction.guild.id), []
    )
    if target_vc.id not in guild_vcs:
        guild_vcs.append(target_vc.id)
        save_config(config_data)

    await interaction.followup.send(
        f"Added and connected {target_vc.mention} to 24/7 voice list (Total tracked in server: **{len(guild_vcs)}**).",
        ephemeral=True,
    )


@bot.tree.command(
    name="leave",
    description="Remove a voice channel from 24/7 tracking or clear all tracked voice channels.",
)
@app_commands.describe(
    channel_id="Specific Voice Channel ID to remove (leave empty to remove current VC)",
    clear_all="Set to True to remove all tracked voice channels in this server",
)
@app_commands.default_permissions(administrator=True)
async def leave(
    interaction: discord.Interaction,
    channel_id: str | None = None,
    clear_all: bool = False,
):
    if interaction.guild is None:
        await interaction.response.send_message(
            "Run this command inside a server.", ephemeral=True
        )
        return

    guild_key = str(interaction.guild.id)
    guild_vcs = config_data.setdefault("voice_channels", {}).setdefault(guild_key, [])

    if clear_all:
        guild_vcs.clear()
        save_config(config_data)
        if interaction.guild.voice_client and interaction.guild.voice_client.is_connected():
            await interaction.guild.voice_client.disconnect(force=True)
        await interaction.response.send_message(
            "Cleared all 24/7 voice channels in this server.", ephemeral=True
        )
        return

    target_id: int | None = None
    if channel_id and channel_id.strip().isdigit():
        target_id = int(channel_id.strip())
    elif interaction.guild.voice_client and interaction.guild.voice_client.channel:
        target_id = interaction.guild.voice_client.channel.id

    if target_id is None:
        await interaction.response.send_message(
            "Specify a Voice Channel ID or set clear_all to True.", ephemeral=True
        )
        return

    if target_id in guild_vcs:
        guild_vcs.remove(target_id)
        save_config(config_data)

    if (
        interaction.guild.voice_client
        and interaction.guild.voice_client.channel
        and interaction.guild.voice_client.channel.id == target_id
    ):
        await interaction.guild.voice_client.disconnect(force=True)

    await interaction.response.send_message(
        f"Removed voice channel `{target_id}` from 24/7 tracking.", ephemeral=True
    )


@bot.tree.command(
    name="voices",
    description="Show all voice channels tracked 24/7 in this server.",
)
async def voices(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message(
            "Run this command inside a server.", ephemeral=True
        )
        return

    guild_vcs = config_data.get("voice_channels", {}).get(str(interaction.guild.id), [])
    if not guild_vcs:
        await interaction.response.send_message(
            "No voice channels are currently tracked in this server.", ephemeral=True
        )
        return

    mentions = ", ".join(f"<#{vc_id}> (`{vc_id}`)" for vc_id in guild_vcs[:30])
    extra = f"\n...and {len(guild_vcs) - 30} more." if len(guild_vcs) > 30 else ""
    await interaction.response.send_message(
        f"**Tracked Voice Channels ({len(guild_vcs)}):**\n{mentions}{extra}",
        ephemeral=True,
    )


# ==========================================
# Server Structure Copy Command (/copy)
# ==========================================
@bot.tree.command(
    name="copy",
    description="Copy roles, categories, and channels from a source server into this server.",
)
@app_commands.describe(
    source_server_id="ID of the source server to copy from",
    mode="What to copy: all, roles_only, or channels_only",
    skip_duplicates="Skip roles/channels/categories that already exist by name",
    exclude_channels="Optional comma-separated channel/category IDs to skip",
)
@app_commands.choices(
    mode=[
        app_commands.Choice(name="All (Roles + Categories + Channels)", value="all"),
        app_commands.Choice(name="Roles Only", value="roles_only"),
        app_commands.Choice(name="Categories & Channels Only", value="channels_only"),
    ]
)
@app_commands.default_permissions(administrator=True)
async def copy(
    interaction: discord.Interaction,
    source_server_id: str,
    mode: app_commands.Choice[str] | None = None,
    skip_duplicates: bool = True,
    exclude_channels: str | None = None,
):
    if interaction.guild is None:
        await interaction.response.send_message(
            "Run /copy inside the target server.", ephemeral=True
        )
        return

    try:
        source_id = int(source_server_id.strip())
    except ValueError:
        await interaction.response.send_message(
            "Invalid source_server_id. Provide a numeric Discord Server ID.",
            ephemeral=True,
        )
        return

    source_guild = bot.get_guild(source_id)
    if source_guild is None:
        await interaction.response.send_message(
            "Source server not found. Make sure the bot is in both servers.",
            ephemeral=True,
        )
        return

    if source_guild.id == interaction.guild.id:
        await interaction.response.send_message(
            "Source and target servers must be different.", ephemeral=True
        )
        return

    excluded_ids: set[int] = set()
    if exclude_channels:
        for part in exclude_channels.split(","):
            part = part.strip()
            if part.isdigit():
                excluded_ids.add(int(part))

    selected_mode = mode.value if mode else "all"
    target_guild = interaction.guild

    await interaction.response.defer(ephemeral=False)
    status_msg = await interaction.followup.send(
        f"Starting copy from **{source_guild.name}** (`mode: {selected_mode}`)..."
    )

    stats = {
        "roles_created": 0,
        "roles_skipped": 0,
        "categories_created": 0,
        "channels_created": 0,
        "channels_skipped": 0,
        "errors": 0,
    }

    role_map: dict[int, discord.Role] = {}
    category_map: dict[int, discord.CategoryChannel] = {}

    if selected_mode in ("all", "roles_only"):
        existing_role_names = {r.name: r for r in target_guild.roles}
        roles_to_copy = [
            r
            for r in reversed(source_guild.roles)
            if not r.is_default() and not r.managed
        ]

        for role in roles_to_copy:
            if skip_duplicates and role.name in existing_role_names:
                role_map[role.id] = existing_role_names[role.name]
                stats["roles_skipped"] += 1
                continue

            try:
                created_role = await target_guild.create_role(
                    name=role.name,
                    permissions=role.permissions,
                    colour=role.colour,
                    hoist=role.hoist,
                    mentionable=role.mentionable,
                    reason=f"Copied from {source_guild.name} ({source_guild.id})",
                )
                role_map[role.id] = created_role
                stats["roles_created"] += 1
            except Exception as e:
                print(f"Role error ({role.name}): {e}")
                stats["errors"] += 1

    def build_overwrites(
        source_channel: discord.abc.GuildChannel,
    ) -> dict[discord.Role | discord.Member, discord.PermissionOverwrite]:
        overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {}
        for target_obj, overwrite in source_channel.overwrites.items():
            if isinstance(target_obj, discord.Role):
                if target_obj.is_default():
                    overwrites[target_guild.default_role] = overwrite
                elif target_obj.id in role_map:
                    overwrites[role_map[target_obj.id]] = overwrite
        return overwrites

    if selected_mode in ("all", "channels_only"):
        existing_categories = {c.name: c for c in target_guild.categories}
        existing_text = {c.name: c for c in target_guild.text_channels}
        existing_voice = {c.name: c for c in target_guild.voice_channels}

        for category in source_guild.categories:
            if category.id in excluded_ids:
                stats["channels_skipped"] += 1
                continue

            if skip_duplicates and category.name in existing_categories:
                category_map[category.id] = existing_categories[category.name]
                stats["channels_skipped"] += 1
            else:
                try:
                    created_cat = await target_guild.create_category(
                        name=category.name,
                        overwrites=build_overwrites(category),
                        reason=f"Copied from {source_guild.name} ({source_guild.id})",
                    )
                    category_map[category.id] = created_cat
                    stats["categories_created"] += 1
                except Exception as e:
                    print(f"Category error ({category.name}): {e}")
                    stats["errors"] += 1

        for channel in source_guild.channels:
            if isinstance(channel, discord.CategoryChannel):
                continue
            if channel.id in excluded_ids:
                stats["channels_skipped"] += 1
                continue

            parent_cat = (
                category_map.get(channel.category_id) if channel.category_id else None
            )
            overwrites = build_overwrites(channel)

            try:
                if isinstance(channel, discord.TextChannel):
                    if skip_duplicates and channel.name in existing_text:
                        stats["channels_skipped"] += 1
                        continue
                    await target_guild.create_text_channel(
                        name=channel.name,
                        category=parent_cat,
                        topic=channel.topic,
                        slowmode_delay=channel.slowmode_delay,
                        nsfw=channel.nsfw,
                        overwrites=overwrites,
                        reason=f"Copied from {source_guild.name} ({source_guild.id})",
                    )
                    stats["channels_created"] += 1

                elif isinstance(channel, discord.VoiceChannel):
                    if skip_duplicates and channel.name in existing_voice:
                        stats["channels_skipped"] += 1
                        continue
                    bitrate = min(channel.bitrate, target_guild.bitrate_limit)
                    await target_guild.create_voice_channel(
                        name=channel.name,
                        category=parent_cat,
                        bitrate=bitrate,
                        user_limit=channel.user_limit,
                        overwrites=overwrites,
                        reason=f"Copied from {source_guild.name} ({source_guild.id})",
                    )
                    stats["channels_created"] += 1

            except Exception as e:
                print(f"Channel error ({channel.name}): {e}")
                stats["errors"] += 1

    summary = (
        f"**Copy Completed** (`{source_guild.name}` -> `{target_guild.name}`)\n"
        f"• Roles created: **{stats['roles_created']}** | Skipped: **{stats['roles_skipped']}**\n"
        f"• Categories created: **{stats['categories_created']}**\n"
        f"• Channels created: **{stats['channels_created']}** | Skipped: **{stats['channels_skipped']}**\n"
        f"• Errors: **{stats['errors']}**"
    )
    await status_msg.edit(content=summary)


# ==========================================
# Run Bot + Web Server
# ==========================================
if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("Missing TOKEN environment variable.")
    keep_alive()
    bot.run(TOKEN)
