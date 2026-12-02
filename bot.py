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

# Optional default allowed channel IDs (integers).
# Leave empty [] to allow all channels unless configured via /setchannel.
DEFAULT_ALLOWED_CHANNELS: list[int] = []


def load_config() -> dict:
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return {
                    "allowed_channels": data.get(
                        "allowed_channels", DEFAULT_ALLOWED_CHANNELS
                    ),
                    "voice_channels": data.get("voice_channels", {}),
                }
        except Exception:
            pass
    return {
        "allowed_channels": list(DEFAULT_ALLOWED_CHANNELS),
        "voice_channels": {},
    }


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


def is_channel_allowed(channel_id: int) -> bool:
    allowed = config_data.get("allowed_channels", [])
    if not allowed:
        return True
    return channel_id in allowed


async def ensure_allowed(interaction: discord.Interaction) -> bool:
    if interaction.channel_id is None:
        return True
    if not is_channel_allowed(interaction.channel_id):
        await interaction.response.send_message(
            "This command is restricted to designated channels.",
            ephemeral=True,
        )
        return False
    return True


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    await bot.change_presence(
        activity=discord.Activity(
            type=discord.ActivityType.listening,
            name="24/7 Voice & /copy",
        )
    )

    # Auto-rejoin saved 24/7 voice channels after restart
    for guild_id_str, vc_id in list(config_data.get("voice_channels", {}).items()):
        guild = bot.get_guild(int(guild_id_str))
        if guild:
            channel = guild.get_channel(int(vc_id))
            if isinstance(channel, discord.VoiceChannel):
                try:
                    if not guild.voice_client:
                        await channel.connect(reconnect=True)
                except Exception as e:
                    print(f"Failed to auto-join VC {vc_id}: {e}")


@bot.event
async def on_voice_state_update(
    member: discord.Member,
    before: discord.VoiceState,
    after: discord.VoiceState,
):
    if bot.user is None or member.id != bot.user.id:
        return

    guild_id_str = str(member.guild.id)
    target_vc_id = config_data.get("voice_channels", {}).get(guild_id_str)
    if not target_vc_id:
        return

    # Reconnect automatically if disconnected from the assigned 24/7 voice channel
    if before.channel is not None and after.channel is None:
        target_channel = member.guild.get_channel(int(target_vc_id))
        if isinstance(target_channel, discord.VoiceChannel):
            try:
                await target_channel.connect(reconnect=True)
            except Exception as e:
                print(f"Failed to reconnect to VC {target_vc_id}: {e}")


# ==========================================
# Channel Assignment Commands (/setchannel)
# ==========================================
@bot.tree.command(
    name="setchannel",
    description="Assign, remove, or list channels where this bot is allowed to operate.",
)
@app_commands.describe(
    action="Choose add, remove, clear, or list",
    channel="Target text channel (required for add/remove)",
)
@app_commands.choices(
    action=[
        app_commands.Choice(name="add", value="add"),
        app_commands.Choice(name="remove", value="remove"),
        app_commands.Choice(name="clear", value="clear"),
        app_commands.Choice(name="list", value="list"),
    ]
)
@app_commands.default_permissions(administrator=True)
async def setchannel(
    interaction: discord.Interaction,
    action: app_commands.Choice[str],
    channel: discord.TextChannel | None = None,
):
    allowed = config_data.setdefault("allowed_channels", [])
    choice = action.value

    if choice == "add":
        if channel is None:
            await interaction.response.send_message(
                "Please select a channel to add.", ephemeral=True
            )
            return
        if channel.id not in allowed:
            allowed.append(channel.id)
            save_config(config_data)
        await interaction.response.send_message(
            f"Added {channel.mention} to allowed bot channels.", ephemeral=True
        )

    elif choice == "remove":
        if channel is None:
            await interaction.response.send_message(
                "Please select a channel to remove.", ephemeral=True
            )
            return
        if channel.id in allowed:
            allowed.remove(channel.id)
            save_config(config_data)
        await interaction.response.send_message(
            f"Removed {channel.mention} from allowed bot channels.", ephemeral=True
        )

    elif choice == "clear":
        config_data["allowed_channels"] = []
        save_config(config_data)
        await interaction.response.send_message(
            "Cleared channel restrictions. Bot can now respond in all channels.",
            ephemeral=True,
        )

    elif choice == "list":
        if not allowed:
            await interaction.response.send_message(
                "No specific channels set (all channels allowed).", ephemeral=True
            )
        else:
            mentions = ", ".join(f"<#{cid}>" for cid in allowed)
            await interaction.response.send_message(
                f"Assigned bot channels: {mentions}", ephemeral=True
            )


# ==========================================
# 24/7 Voice Command (/play)
# ==========================================
@bot.tree.command(
    name="play",
    description="Keep the bot connected 24/7 in your current or specified voice channel.",
)
@app_commands.describe(
    voice_channel="Optional target voice channel (defaults to your current voice channel)"
)
async def play(
    interaction: discord.Interaction,
    voice_channel: discord.VoiceChannel | None = None,
):
    if not await ensure_allowed(interaction):
        return

    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message(
            "This command can only be used inside a server.", ephemeral=True
        )
        return

    target_vc = voice_channel
    if target_vc is None:
        if interaction.user.voice and isinstance(
            interaction.user.voice.channel, discord.VoiceChannel
        ):
            target_vc = interaction.user.voice.channel
        else:
            await interaction.response.send_message(
                "Join a voice channel first or specify a voice channel.",
                ephemeral=True,
            )
            return

    await interaction.response.defer(ephemeral=True)

    try:
        vc_client = interaction.guild.voice_client
        if vc_client and vc_client.is_connected():
            await vc_client.move_to(target_vc)
        else:
            await target_vc.connect(reconnect=True)

        config_data.setdefault("voice_channels", {})[str(interaction.guild.id)] = (
            target_vc.id
        )
        save_config(config_data)

        await interaction.followup.send(
            f"Connected and locked 24/7 in {target_vc.mention}.", ephemeral=True
        )
    except Exception as e:
        await interaction.followup.send(
            f"Failed to join voice channel: {e}", ephemeral=True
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
    if not await ensure_allowed(interaction):
        return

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

    # 1. Copy Roles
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

    # Helper to map permission overwrites to target guild roles/members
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

    # 2. Copy Categories & Channels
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

        # Copy channels in order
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
