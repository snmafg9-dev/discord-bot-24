import discord
from discord import app_commands
from discord.ext import commands, tasks
import asyncio
import os
from flask import Flask
from threading import Thread

app = Flask('')

@app.route('/')
def home():
    return "Bot is alive 24/7!"

def run_web():
    app.run(host='0.0.0.0', port=8080)

def keep_alive():
    t = Thread(target=run_web)
    t.start()

intents = discord.Intents.all()
bot = commands.Bot(command_prefix="!", intents=intents)

afk_channels = {}

@bot.event
async def on_ready():
    print(f"✅ تم تسجيل الدخول باسم: {bot.user}")
    try:
        synced = await bot.tree.sync()
        print(f"✅ تم تفعيل {len(synced)} أوامر سلاش بنجاح.")
    except Exception as e:
        print(f"❌ خطأ في مزامنة الأوامر: {e}")
    
    if not check_voice.is_running():
        check_voice.start()

@tasks.loop(seconds=30)
async def check_voice():
    for guild_id, channel_id in list(afk_channels.items()):
        guild = bot.get_guild(guild_id)
        if guild:
            channel = guild.get_channel(channel_id)
            if channel and not guild.voice_client:
                try:
                    await channel.connect(self_deaf=True)
                except:
                    pass

@bot.tree.command(name="play", description="تثبيت البوت في الروم الصوتي 24/7")
async def play(interaction: discord.Interaction):
    if not interaction.user.voice or not interaction.user.voice.channel:
        return await interaction.response.send_message("❌ لازم تكون داخل روم صوتي أول!", ephemeral=True)

    channel = interaction.user.voice.channel
    afk_channels[interaction.guild.id] = channel.id

    if interaction.guild.voice_client:
        await interaction.guild.voice_client.move_to(channel)
    else:
        await channel.connect(self_deaf=True)

    await interaction.response.send_message(f"🎧 تم تثبيت البوت في روم **{channel.name}** 24/7 وما راح يطلع!")

@bot.tree.command(name="copy", description="نسخ الرتب والكاتيقوري والرومات من سيرفر إلى سيرفرك")
@app_commands.describe(
    source_id="آيدي السيرفر اللي تبي تنسخ منه",
    target_id="آيدي سيرفرك اللي تبي تنقل له"
)
async def copy(interaction: discord.Interaction, source_id: str, target_id: str):
    await interaction.response.defer(ephemeral=True)

    try:
        source_guild = bot.get_guild(int(source_id))
        target_guild = bot.get_guild(int(target_id))
    except ValueError:
        return await interaction.followup.send("❌ تأكد إن الآيديات أرقام صحيحة.")

    if not source_guild or not target_guild:
        return await interaction.followup.send("❌ البوت لازم يكون موجود في السيرفرين وعنده صلاحية Administrator.")

    await interaction.followup.send(f"⏳ جاري بدء نسخ **{source_guild.name}** إلى **{target_guild.name}**...")

    for channel in target_guild.channels:
        try:
            await channel.delete()
        except:
            pass

    for role in target_guild.roles:
        if role.name != "@everyone" and not role.managed:
            try:
                await role.delete()
            except:
                pass

    role_map = {}
    roles = [r for r in source_guild.roles if r.name != "@everyone" and not r.managed]
    for role in reversed(roles):
        try:
            new_role = await target_guild.create_role(
                name=role.name,
                permissions=role.permissions,
                colour=role.colour,
                hoist=role.hoist,
                mentionable=role.mentionable
            )
            role_map[role.id] = new_role
            await asyncio.sleep(0.5)
        except:
            pass

    for category in source_guild.categories:
        overwrites = {}
        for target, overwrite in category.overwrites.items():
            if isinstance(target, discord.Role) and target.id in role_map:
                overwrites[role_map[target.id]] = overwrite
            elif target == source_guild.default_role:
                overwrites[target_guild.default_role] = overwrite

        new_cat = await target_guild.create_category(name=category.name, overwrites=overwrites)
        await asyncio.sleep(0.5)

        for channel in category.channels:
            ch_overwrites = {}
            for target, overwrite in channel.overwrites.items():
                if isinstance(target, discord.Role) and target.id in role_map:
                    ch_overwrites[role_map[target.id]] = overwrite
                elif target == source_guild.default_role:
                    ch_overwrites[target_guild.default_role] = overwrite

            if isinstance(channel, discord.TextChannel):
                await target_guild.create_text_channel(
                    name=channel.name,
                    category=new_cat,
                    topic=channel.topic,
                    slowmode_delay=channel.slowmode_delay,
                    nsfw=channel.nsfw,
                    overwrites=ch_overwrites
                )
            elif isinstance(channel, discord.VoiceChannel):
                await target_guild.create_voice_channel(
                    name=channel.name,
                    category=new_cat,
                    user_limit=channel.user_limit,
                    overwrites=ch_overwrites
                )
            await asyncio.sleep(0.5)

    for channel in source_guild.channels:
        if channel.category is None:
            if isinstance(channel, discord.TextChannel):
                await target_guild.create_text_channel(name=channel.name)
            elif isinstance(channel, discord.VoiceChannel):
                await target_guild.create_voice_channel(name=channel.name)
            await asyncio.sleep(0.5)

    try:
        await interaction.user.send(f"✅ تم نسخ سيرفر **{source_guild.name}** إلى **{target_guild.name}** بنجاح!")
    except:
        pass

keep_alive()
bot.run(os.getenv("TOKEN"))
