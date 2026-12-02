import asyncio
import io
import os
import discord
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN", "")
PREFIX = os.getenv("PREFIX", "!")

intents = discord.Intents.default()
intents.guilds = True
intents.messages = True
intents.message_content = True
intents.voice_states = True
intents.emojis_and_stickers = True

bot = commands.Bot(command_prefix=PREFIX, intents=intents, help_command=None)

locked_voice_channels: dict[int, int] = {}
active_clones: set[int] = set()


async def connect_and_lock_voice(guild: discord.Guild, channel: discord.VoiceChannel) -> None:
    locked_voice_channels[guild.id] = channel.id
    vc = guild.voice_client

    try:
        if vc and vc.is_connected():
            if vc.channel and vc.channel.id != channel.id:
                await vc.move_to(channel)
        else:
            if vc:
                await vc.disconnect(force=True)
            await channel.connect(self_deaf=True, self_mute=False, reconnect=True)
    except Exception:
        await asyncio.sleep(1)
        try:
            current_vc = guild.voice_client
            if current_vc:
                await current_vc.disconnect(force=True)
            await channel.connect(self_deaf=True, self_mute=False, reconnect=True)
        except Exception:
            pass


@bot.event
async def on_voice_state_update(
    member: discord.Member,
    before: discord.VoiceState,
    after: discord.VoiceState,
) -> None:
    if not bot.user or member.id != bot.user.id:
        return

    guild = member.guild
    target_channel_id = locked_voice_channels.get(guild.id)
    if not target_channel_id:
        return

    current_channel_id = after.channel.id if after.channel else None
    if current_channel_id != target_channel_id:
        target_channel = guild.get_channel(target_channel_id)
        if isinstance(target_channel, discord.VoiceChannel):
            await asyncio.sleep(0.4)
            await connect_and_lock_voice(guild, target_channel)


@bot.command(name="voice", aliases=["vc"])
async def voice_cmd(ctx: commands.Context, channel_id: int | None = None) -> None:
    if not ctx.guild or not isinstance(ctx.author, discord.Member):
        return
    if not ctx.author.guild_permissions.administrator:
        await ctx.reply("Only **Administrator** members can use this command.")
        return

    target_channel = None
    if channel_id:
        ch = ctx.guild.get_channel(channel_id)
        if isinstance(ch, discord.VoiceChannel):
            target_channel = ch
    elif ctx.author.voice and isinstance(ctx.author.voice.channel, discord.VoiceChannel):
        target_channel = ctx.author.voice.channel

    if not target_channel:
        await ctx.reply("Join a voice channel first or provide a valid voice channel ID.")
        return

    await connect_and_lock_voice(ctx.guild, target_channel)
    await ctx.reply(
        f"Joined **{target_channel.name}** and locked voice state. The bot will stay and rejoin if moved or disconnected."
    )


@bot.command(name="unvoice")
async def unvoice_cmd(ctx: commands.Context) -> None:
    if not ctx.guild or not isinstance(ctx.author, discord.Member):
        return
    if not ctx.author.guild_permissions.administrator:
        await ctx.reply("Only **Administrator** members can use this command.")
        return

    locked_voice_channels.pop(ctx.guild.id, None)
    if ctx.guild.voice_client:
        await ctx.guild.voice_client.disconnect(force=True)
    await ctx.reply("Unlocked and disconnected from the voice channel.")


@bot.command(name="copy")
async def copy_cmd(ctx: commands.Context) -> None:
    if not ctx.guild or not isinstance(ctx.author, discord.Member):
        return
    if not ctx.author.guild_permissions.administrator:
        await ctx.reply("You need **Administrator** permission to run this command.")
        return

    target_guild = ctx.guild
    command_channel_id = ctx.channel.id

    if target_guild.id in active_clones:
        await ctx.reply("A cloning process is already running in this server.")
        return

    await ctx.send("Write the ID of the second server")

    def check(m: discord.Message) -> bool:
        return m.author.id == ctx.author.id and m.channel.id == command_channel_id

    try:
        reply_msg = await bot.wait_for("message", check=check, timeout=60.0)
    except asyncio.TimeoutError:
        await ctx.send("[TIMEOUT] No server ID received within 60 seconds. Cancelled.")
        return

    raw_id = reply_msg.content.strip()
    if not raw_id.isdigit():
        await ctx.send(f"[ERROR] Invalid server ID: `{raw_id}`.")
        return

    source_guild_id = int(raw_id)
    source_guild = bot.get_guild(source_guild_id)

    if not source_guild:
        await ctx.send(
            f"[ERROR] Source server with ID `{source_guild_id}` was not found or the bot is not in it."
        )
        return

    if source_guild.id == target_guild.id:
        await ctx.send("[ERROR] Source server and target server cannot be the same.")
        return

    active_clones.add(target_guild.id)

    logs: list[str] = ["[LOG] Starting server clone process..."]
    log_msg = await ctx.send(f"```\n{logs[0]}\n```")

    async def push_log(line: str) -> None:
        logs.append(line)
        recent = "\n".join(logs[-18:])
        try:
            await log_msg.edit(content=f"```\n{recent}\n```")
        except Exception:
            pass

    try:
        icon_bytes = await source_guild.icon.read() if source_guild.icon else None
        await target_guild.edit(name=source_guild.name, icon=icon_bytes)
        await push_log(f'[SERVER] Updated name to "{source_guild.name}" and synced icon.')
        await asyncio.sleep(0.3)

        deleted_count = 0
        for ch in list(target_guild.channels):
            if ch.id == command_channel_id:
                continue
            try:
                await ch.delete(reason="Cloning server - removing old channels")
                deleted_count += 1
                await asyncio.sleep(0.25)
            except Exception as exc:
                await push_log(f"[WARN] Failed to delete #{ch.name}: {exc}")
        await push_log(f"[CLEANUP] Deleted {deleted_count} channels (kept command channel).")

        role_map: dict[int, discord.Role] = {}
        source_roles = sorted(
            [r for r in source_guild.roles if not r.is_default() and not r.managed],
            key=lambda r: r.position,
        )

        for role in source_roles:
            try:
                created_role = await target_guild.create_role(
                    name=role.name,
                    permissions=role.permissions,
                    color=role.color,
                    hoist=role.hoist,
                    mentionable=role.mentionable,
                    reason=f"Cloned from {source_guild.name}",
                )
                role_map[role.id] = created_role
                await asyncio.sleep(0.3)
            except Exception as exc:
                await push_log(f'[WARN] Failed to clone role "{role.name}": {exc}')

        for src_id, tgt_role in role_map.items():
            src_role = source_guild.get_role(src_id)
            if src_role and tgt_role.position != src_role.position:
                try:
                    await tgt_role.edit(position=src_role.position)
                    await asyncio.sleep(0.15)
                except Exception:
                    pass
        await push_log(f"[ROLES] Cloned {len(role_map)} roles.")

        def map_overwrites(channel: discord.abc.GuildChannel) -> dict[discord.Role, discord.PermissionOverwrite]:
            overwrites: dict[discord.Role, discord.PermissionOverwrite] = {}
            for target, ow in channel.overwrites.items():
                if isinstance(target, discord.Role):
                    if target.is_default():
                        overwrites[target_guild.default_role] = ow
                    elif target.id in role_map:
                        overwrites[role_map[target.id]] = ow
            return overwrites

        category_map: dict[int, discord.CategoryChannel] = {}
        categories = sorted(source_guild.categories, key=lambda c: c.position)

        for cat in categories:
            try:
                created_cat = await target_guild.create_category(
                    name=cat.name,
                    overwrites=map_overwrites(cat),
                    position=cat.position,
                    reason=f"Cloned category from {source_guild.name}",
                )
                category_map[cat.id] = created_cat
                await asyncio.sleep(0.3)
            except Exception as exc:
                await push_log(f'[WARN] Failed to clone category "{cat.name}": {exc}')
        await push_log(f"[CATEGORIES] Cloned {len(category_map)} categories.")

        cloned_channels_count = 0
        non_cat_channels = sorted(
            [c for c in source_guild.channels if not isinstance(c, discord.CategoryChannel)],
            key=lambda c: c.position,
        )

        for ch in non_cat_channels:
            if ch.id == command_channel_id:
                continue

            parent = category_map.get(ch.category.id) if ch.category else None
            overwrites = map_overwrites(ch)

            try:
                if isinstance(ch, discord.TextChannel):
                    await target_guild.create_text_channel(
                        name=ch.name,
                        category=parent,
                        overwrites=overwrites,
                        topic=ch.topic,
                        slowmode_delay=ch.slowmode_delay,
                        nsfw=ch.nsfw,
                        position=ch.position,
                        reason=f"Cloned from {source_guild.name}",
                    )
                    cloned_channels_count += 1
                elif isinstance(ch, discord.VoiceChannel):
                    safe_bitrate = min(ch.bitrate, target_guild.bitrate_limit)
                    await target_guild.create_voice_channel(
                        name=ch.name,
                        category=parent,
                        overwrites=overwrites,
                        bitrate=safe_bitrate,
                        user_limit=ch.user_limit,
                        position=ch.position,
                        reason=f"Cloned from {source_guild.name}",
                    )
                    cloned_channels_count += 1
                elif isinstance(ch, discord.ForumChannel):
                    await target_guild.create_forum(
                        name=ch.name,
                        category=parent,
                        overwrites=overwrites,
                        topic=ch.topic,
                        slowmode_delay=ch.slowmode_delay,
                        nsfw=ch.nsfw,
                        position=ch.position,
                        reason=f"Cloned from {source_guild.name}",
                    )
                    cloned_channels_count += 1

                await asyncio.sleep(0.3)
            except Exception as exc:
                await push_log(f'[WARN] Failed to clone channel "{ch.name}": {exc}')

        await push_log(f"[CHANNELS] Cloned {cloned_channels_count} channels.")

        cloned_emojis = 0
        for emoji in source_guild.emojis:
            try:
                img_bytes = await emoji.read()
                await target_guild.create_custom_emoji(
                    name=emoji.name,
                    image=img_bytes,
                    reason=f"Cloned from {source_guild.name}",
                )
                cloned_emojis += 1
                await asyncio.sleep(0.35)
            except Exception:
                pass
        await push_log(f"[EMOJIS] Cloned {cloned_emojis} emojis.")

        cloned_stickers = 0
        for sticker in source_guild.stickers:
            try:
                sticker_bytes = await sticker.read()
                file_obj = discord.File(fp=io.BytesIO(sticker_bytes), filename=f"{sticker.name}.png")
                await target_guild.create_sticker(
                    name=sticker.name,
                    description=sticker.description or sticker.name,
                    emoji=sticker.emoji or "😀",
                    file=file_obj,
                    reason=f"Cloned from {source_guild.name}",
                )
                cloned_stickers += 1
                await asyncio.sleep(0.35)
            except Exception:
                pass
        await push_log(f"[STICKERS] Cloned {cloned_stickers} stickers.")

        await push_log("[DONE] Server cloning completed.")
    except Exception as exc:
        await push_log(f"[FATAL ERROR] {exc}")
    finally:
        active_clones.discard(target_guild.id)


@bot.event
async def on_ready() -> None:
    if bot.user:
        print(f"[READY] Logged in as {bot.user} ({bot.user.id})")


if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("DISCORD_TOKEN is not set in environment or .env")
    bot.run(TOKEN)
