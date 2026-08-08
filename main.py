import os
import sqlite3
import shutil
import asyncio
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = os.getenv("GUILD_ID")
MAX_PLAYERS = 5
CATEGORY_NAME = "SUPREMACY GAMES"


def resolve_database_path():
    explicit = os.getenv("DATABASE")
    volume_mount = os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
    if explicit:
        path = explicit
    elif volume_mount:
        path = os.path.join(volume_mount, "supremacy.db")
    else:
        path = "supremacy.db"

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    bundled = os.path.join(os.path.dirname(os.path.abspath(__file__)), "supremacy.db")
    if volume_mount and not os.path.exists(path) and os.path.exists(bundled) and os.path.abspath(path) != os.path.abspath(bundled):
        shutil.copy2(bundled, path)
    return path


DATABASE = resolve_database_path()

intents = discord.Intents.default()
intents.guilds = True
intents.members = True
intents.message_content = True

bot = commands.Bot(command_prefix="!", intents=intents)
tree = bot.tree

db = sqlite3.connect(DATABASE)
db.row_factory = sqlite3.Row


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def init_db():
    db.executescript("""
    CREATE TABLE IF NOT EXISTS players (
        discord_id INTEGER PRIMARY KEY,
        discord_name TEXT NOT NULL,
        supremacy_name TEXT,
        games INTEGER NOT NULL DEFAULT 0,
        wins INTEGER NOT NULL DEFAULT 0,
        points INTEGER NOT NULL DEFAULT 1000,
        kills INTEGER NOT NULL DEFAULT 0,
        deaths INTEGER NOT NULL DEFAULT 0
    );

    CREATE TABLE IF NOT EXISTS games (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        game_id TEXT,
        winner_discord_id INTEGER,
        notes TEXT
    );

    CREATE TABLE IF NOT EXISTS game_players (
        game_id INTEGER NOT NULL,
        discord_id INTEGER NOT NULL,
        placement INTEGER,
        kills INTEGER DEFAULT 0,
        deaths INTEGER DEFAULT 0,
        PRIMARY KEY (game_id, discord_id)
    );

    CREATE TABLE IF NOT EXISTS lobby_members (
        channel_id INTEGER NOT NULL,
        discord_id INTEGER NOT NULL UNIQUE,
        joined_at TEXT NOT NULL,
        PRIMARY KEY (channel_id, discord_id)
    );

    CREATE TABLE IF NOT EXISTS lobbies (
        channel_id INTEGER PRIMARY KEY,
        guild_id INTEGER NOT NULL,
        announcement_channel_id INTEGER,
        announcement_message_id INTEGER,
        locked INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    """)
    db.commit()


def get_player(discord_id):
    return db.execute("SELECT * FROM players WHERE discord_id=?", (discord_id,)).fetchone()


def ensure_player(member):
    p = get_player(member.id)
    if not p:
        db.execute(
            "INSERT INTO players(discord_id, discord_name) VALUES (?, ?)",
            (member.id, member.display_name),
        )
    else:
        db.execute(
            "UPDATE players SET discord_name=? WHERE discord_id=?",
            (member.display_name, member.id),
        )
    db.commit()


def lobby_count(channel_id):
    row = db.execute("SELECT COUNT(*) AS n FROM lobby_members WHERE channel_id=?", (channel_id,)).fetchone()
    return row["n"]


def lobby_member_ids(channel_id):
    rows = db.execute(
        "SELECT discord_id FROM lobby_members WHERE channel_id=? ORDER BY joined_at ASC",
        (channel_id,),
    ).fetchall()
    return [r["discord_id"] for r in rows]


def lobby_host_id(channel_id):
    ids = lobby_member_ids(channel_id)
    return ids[0] if ids else None


def user_lobby_channel_id(discord_id):
    row = db.execute("SELECT channel_id FROM lobby_members WHERE discord_id=?", (discord_id,)).fetchone()
    return row["channel_id"] if row else None


def add_lobby_member(channel_id, discord_id):
    db.execute(
        "INSERT OR REPLACE INTO lobby_members(channel_id, discord_id, joined_at) VALUES (?, ?, ?)",
        (channel_id, discord_id, now_iso()),
    )
    db.commit()


def remove_lobby_member(discord_id):
    db.execute("DELETE FROM lobby_members WHERE discord_id=?", (discord_id,))
    db.commit()


def clear_lobby(channel_id):
    db.execute("DELETE FROM lobby_members WHERE channel_id=?", (channel_id,))
    db.commit()


def get_lobby(channel_id):
    return db.execute("SELECT * FROM lobbies WHERE channel_id=?", (channel_id,)).fetchone()


def ensure_lobby_record(channel_id, guild_id, announcement_channel_id=None, announcement_message_id=None):
    existing = get_lobby(channel_id)
    if existing:
        if announcement_channel_id is not None or announcement_message_id is not None:
            db.execute(
                "UPDATE lobbies SET announcement_channel_id=COALESCE(?, announcement_channel_id), announcement_message_id=COALESCE(?, announcement_message_id) WHERE channel_id=?",
                (announcement_channel_id, announcement_message_id, channel_id),
            )
    else:
        db.execute(
            "INSERT INTO lobbies(channel_id, guild_id, announcement_channel_id, announcement_message_id, locked, created_at) VALUES (?, ?, ?, ?, 0, ?)",
            (channel_id, guild_id, announcement_channel_id, announcement_message_id, now_iso()),
        )
    db.commit()


def set_lobby_announcement(channel_id, announcement_channel_id, announcement_message_id):
    db.execute(
        "UPDATE lobbies SET announcement_channel_id=?, announcement_message_id=? WHERE channel_id=?",
        (announcement_channel_id, announcement_message_id, channel_id),
    )
    db.commit()


def set_lobby_locked(channel_id, locked):
    db.execute("UPDATE lobbies SET locked=? WHERE channel_id=?", (1 if locked else 0, channel_id))
    db.commit()


def lobby_is_locked(channel_id):
    row = get_lobby(channel_id)
    return bool(row and row["locked"])


def delete_lobby_record(channel_id):
    db.execute("DELETE FROM lobbies WHERE channel_id=?", (channel_id,))
    db.commit()


def is_mod(member):
    return bool(member.guild_permissions.manage_guild or member.guild_permissions.administrator)


def is_host_or_mod(member, channel_id):
    return is_mod(member) or lobby_host_id(channel_id) == member.id


async def get_or_create_category(guild):
    category = discord.utils.get(guild.categories, name=CATEGORY_NAME)
    if category is None:
        category = await guild.create_category(CATEGORY_NAME)
    return category


async def rename_lobby(channel):
    count = lobby_count(channel.id)
    desired = f"supremacy-game-{count}-{MAX_PLAYERS}"
    if channel.name != desired:
        try:
            await channel.edit(name=desired)
        except discord.HTTPException:
            pass


async def delete_lobby(channel, reason="Supremacy lobby closed"):
    row = get_lobby(channel.id)
    if row and row["announcement_channel_id"] and row["announcement_message_id"]:
        ann_channel = channel.guild.get_channel(row["announcement_channel_id"])
        if ann_channel:
            try:
                msg = await ann_channel.fetch_message(row["announcement_message_id"])
                embed = build_lobby_embed(channel.id, closed=True)
                await msg.edit(embed=embed, view=None)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
    clear_lobby(channel.id)
    delete_lobby_record(channel.id)
    try:
        await channel.delete(reason=reason)
    except discord.HTTPException:
        pass


async def resolve_lobby_members(guild, channel_id):
    members = []
    stale = []
    for member_id in lobby_member_ids(channel_id):
        member = guild.get_member(member_id)
        if member is None:
            try:
                member = await guild.fetch_member(member_id)
            except (discord.NotFound, discord.HTTPException):
                stale.append(member_id)
                continue
        members.append(member)
    for member_id in stale:
        remove_lobby_member(member_id)
    return members


def lobby_channel_from_interaction(interaction):
    channel = interaction.channel
    if isinstance(channel, discord.TextChannel) and channel.category and channel.category.name == CATEGORY_NAME:
        return channel
    return None


def format_dt(value):
    try:
        dt = datetime.fromisoformat(value)
        return f"<t:{int(dt.timestamp())}:R>"
    except Exception:
        return value


def build_lobby_embed(channel_id, closed=False):
    ids = lobby_member_ids(channel_id)
    count = len(ids)
    host = lobby_host_id(channel_id)
    locked = lobby_is_locked(channel_id)
    if closed:
        status = "🔴 Closed"
    elif count >= MAX_PLAYERS:
        status = "🔥 FULL — GAME READY"
    elif locked:
        status = "🔒 Locked"
    else:
        status = "🟢 Waiting for players"
    embed = discord.Embed(title="⚔️ SUPREMACY WW3 LOBBY", color=discord.Color.blurple())
    embed.add_field(name="👑 Host", value=f"<@{host}>" if host else "None", inline=True)
    embed.add_field(name="👥 Players", value=f"**{count}/{MAX_PLAYERS}**", inline=True)
    embed.add_field(name="Status", value=status, inline=False)
    if ids:
        embed.add_field(name="Lobby members", value=" ".join(f"<@{mid}>" for mid in ids), inline=False)
    embed.set_footer(text=f"Lobby ID: {channel_id}")
    return embed


async def update_lobby_announcement(channel_id):
    row = get_lobby(channel_id)
    if not row or not row["announcement_channel_id"] or not row["announcement_message_id"]:
        return
    guild = bot.get_guild(row["guild_id"])
    if not guild:
        return
    ann_channel = guild.get_channel(row["announcement_channel_id"])
    room = guild.get_channel(channel_id)
    if not ann_channel or not room:
        return
    try:
        msg = await ann_channel.fetch_message(row["announcement_message_id"])
        await msg.edit(embed=build_lobby_embed(channel_id), view=LobbyView(channel_id, guild.id))
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        pass


async def add_member_to_lobby(room, member):
    if member.bot:
        return False, "Bots cannot join lobbies."
    if lobby_is_locked(room.id):
        return False, "This lobby is locked."
    existing = user_lobby_channel_id(member.id)
    if existing and existing != room.id:
        return False, "You are already in another Supremacy lobby."
    if member.id in lobby_member_ids(room.id):
        return False, "You are already in this lobby."
    if lobby_count(room.id) >= MAX_PLAYERS:
        return False, "This lobby is full."
    ensure_player(member)
    await room.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True)
    add_lobby_member(room.id, member.id)
    await rename_lobby(room)
    count = lobby_count(room.id)
    await room.send(f"➕ {member.mention} joined the lobby. **{count}/{MAX_PLAYERS}**")
    if count >= MAX_PLAYERS:
        mentions = " ".join(f"<@{mid}>" for mid in lobby_member_ids(room.id))
        await room.send(f"🔥 **LOBBY FULL — GAME READY!**\n{mentions}\n👑 Host: <@{lobby_host_id(room.id)}>")
    await update_lobby_announcement(room.id)
    return True, f"You joined {room.mention} — **{count}/{MAX_PLAYERS}** players."


async def remove_member_from_lobby(room, member):
    if member.id not in lobby_member_ids(room.id):
        return False, "You are not in this lobby."
    was_host = lobby_host_id(room.id) == member.id
    remove_lobby_member(member.id)
    try:
        await room.set_permissions(member, overwrite=None)
    except discord.HTTPException:
        pass
    count = lobby_count(room.id)
    if count == 0:
        await delete_lobby(room, reason="Last player left Supremacy lobby")
        return True, "You left the lobby. The empty room was removed."
    await rename_lobby(room)
    text = f"➖ {member.mention} left the lobby. **{count}/{MAX_PLAYERS}**"
    if was_host:
        text += f"\n👑 New Host: <@{lobby_host_id(room.id)}>"
    await room.send(text)
    await update_lobby_announcement(room.id)
    return True, "You left the lobby."


class LobbyView(discord.ui.View):
    def __init__(self, channel_id, guild_id):
        super().__init__(timeout=None)
        self.channel_id = int(channel_id)
        self.guild_id = int(guild_id)
        open_url = f"https://discord.com/channels/{self.guild_id}/{self.channel_id}"
        self.add_item(discord.ui.Button(label="OPEN ROOM", emoji="➡️", style=discord.ButtonStyle.link, url=open_url))

    @discord.ui.button(label="JOIN LOBBY", emoji="⚔️", style=discord.ButtonStyle.success, custom_id="supremacy_join_lobby")
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        room = interaction.guild.get_channel(self.channel_id) if interaction.guild else None
        if not isinstance(room, discord.TextChannel):
            await interaction.followup.send("❌ This lobby no longer exists.", ephemeral=True)
            return
        ok, message = await add_member_to_lobby(room, interaction.user)
        await interaction.followup.send(("✅ " if ok else "❌ ") + message, ephemeral=True)

    @discord.ui.button(label="LEAVE LOBBY", emoji="🚪", style=discord.ButtonStyle.danger, custom_id="supremacy_leave_lobby")
    async def leave_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        room = interaction.guild.get_channel(self.channel_id) if interaction.guild else None
        if not isinstance(room, discord.TextChannel):
            await interaction.followup.send("❌ This lobby no longer exists.", ephemeral=True)
            return
        ok, message = await remove_member_from_lobby(room, interaction.user)
        await interaction.followup.send(("✅ " if ok else "❌ ") + message, ephemeral=True)


async def create_lobby(guild, creator, announcement_channel):
    category = await get_or_create_category(guild)
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_channels=True, manage_permissions=True),
        creator: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
    }
    room = await guild.create_text_channel(
        f"supremacy-game-1-{MAX_PLAYERS}",
        category=category,
        overwrites=overwrites,
        topic=f"Private Supremacy: WW3 lobby — max {MAX_PLAYERS} players",
    )
    ensure_lobby_record(room.id, guild.id)
    add_lobby_member(room.id, creator.id)
    await room.send(f"👑 {creator.mention} created this lobby and is the **Host**.\n🎮 Waiting for players: **1/{MAX_PLAYERS}**")
    view = LobbyView(room.id, guild.id)
    announcement = await announcement_channel.send(embed=build_lobby_embed(room.id), view=view)
    set_lobby_announcement(room.id, announcement_channel.id, announcement.id)
    return room


_views_registered = False


@bot.event
async def on_ready():
    global _views_registered
    init_db()
    if not _views_registered:
        rows = db.execute("SELECT channel_id, guild_id, announcement_message_id FROM lobbies WHERE announcement_message_id IS NOT NULL").fetchall()
        for row in rows:
            try:
                bot.add_view(LobbyView(row["channel_id"], row["guild_id"]), message_id=row["announcement_message_id"])
            except Exception:
                pass
        _views_registered = True
    if GUILD_ID:
        guild = discord.Object(id=int(GUILD_ID))
        tree.copy_global_to(guild=guild)
        await tree.sync(guild=guild)
    else:
        await tree.sync()
    print(f"Logged in as {bot.user}")


@tree.command(name="register", description="Register your Supremacy: WW3 username.")
@app_commands.describe(username="Your Supremacy: WW3 username")
async def register(interaction: discord.Interaction, username: str):
    ensure_player(interaction.user)
    db.execute("UPDATE players SET supremacy_name=? WHERE discord_id=?", (username.strip(), interaction.user.id))
    db.commit()
    await interaction.response.send_message(f"✅ Registered **{username.strip()}** for {interaction.user.mention}.", ephemeral=True)


@tree.command(name="rename", description="Change your registered Supremacy username.")
@app_commands.describe(username="Your new Supremacy username")
async def rename(interaction: discord.Interaction, username: str):
    ensure_player(interaction.user)
    db.execute("UPDATE players SET supremacy_name=? WHERE discord_id=?", (username.strip(), interaction.user.id))
    db.commit()
    await interaction.response.send_message(f"✅ Your Supremacy username is now **{username.strip()}**.", ephemeral=True)


@tree.command(name="create", description="Create a new 5-player Supremacy text lobby with JOIN buttons.")
async def create(interaction: discord.Interaction):
    guild = interaction.guild
    if not guild or not isinstance(interaction.channel, discord.TextChannel):
        await interaction.response.send_message("❌ Use this command in a server text channel.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    ensure_player(interaction.user)
    existing_id = user_lobby_channel_id(interaction.user.id)
    if existing_id:
        existing = guild.get_channel(existing_id)
        if existing:
            await interaction.followup.send(f"ℹ️ You are already in {existing.mention}.", ephemeral=True)
            return
        remove_lobby_member(interaction.user.id)
    room = await create_lobby(guild, interaction.user, interaction.channel)
    await interaction.followup.send(f"✅ Lobby created: {room.mention}. A public JOIN card was posted above.", ephemeral=True)


@tree.command(name="join", description="Join the next open 5-player Supremacy lobby.")
async def join(interaction: discord.Interaction):
    guild = interaction.guild
    if not guild or not isinstance(interaction.channel, discord.TextChannel):
        await interaction.response.send_message("❌ Use this command in a server text channel.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    ensure_player(interaction.user)
    existing_id = user_lobby_channel_id(interaction.user.id)
    if existing_id:
        existing = guild.get_channel(existing_id)
        if existing:
            await interaction.followup.send(f"ℹ️ You are already in {existing.mention}.", ephemeral=True)
            return
        remove_lobby_member(interaction.user.id)

    category = await get_or_create_category(guild)
    room = None
    for channel in list(category.text_channels):
        count = lobby_count(channel.id)
        if 0 < count < MAX_PLAYERS and not lobby_is_locked(channel.id):
            room = channel
            ensure_lobby_record(room.id, guild.id)
            break
        if count == 0:
            await delete_lobby(channel, reason="Empty Supremacy text lobby")

    if room is None:
        room = await create_lobby(guild, interaction.user, interaction.channel)
        await interaction.followup.send(f"✅ No open lobby existed, so I created {room.mention}. A JOIN card was posted in this channel.", ephemeral=True)
        return

    ok, message = await add_member_to_lobby(room, interaction.user)
    await interaction.followup.send(("✅ " if ok else "❌ ") + message, ephemeral=True)


@tree.command(name="leave", description="Leave your current Supremacy text lobby.")
async def leave(interaction: discord.Interaction):
    guild = interaction.guild
    if not guild:
        return
    channel_id = user_lobby_channel_id(interaction.user.id)
    if not channel_id:
        await interaction.response.send_message("You are not in a Supremacy lobby.", ephemeral=True)
        return
    channel = guild.get_channel(channel_id)
    if not isinstance(channel, discord.TextChannel):
        remove_lobby_member(interaction.user.id)
        await interaction.response.send_message("👋 You left the lobby.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    ok, message = await remove_member_from_lobby(channel, interaction.user)
    await interaction.followup.send(("✅ " if ok else "❌ ") + message, ephemeral=True)


@tree.command(name="players", description="Show players in your current lobby.")
async def players(interaction: discord.Interaction):
    channel = lobby_channel_from_interaction(interaction)
    if not channel:
        await interaction.response.send_message("❌ Use this inside a Supremacy lobby.", ephemeral=True)
        return
    ids = lobby_member_ids(channel.id)
    host = lobby_host_id(channel.id)
    lines = [f"{'👑' if mid == host else '•'} <@{mid}>" for mid in ids]
    await interaction.response.send_message(f"🎮 **Lobby players — {len(ids)}/{MAX_PLAYERS}**\n" + "\n".join(lines))


@tree.command(name="lobby", description="Show information about the current lobby.")
async def lobby(interaction: discord.Interaction):
    channel = lobby_channel_from_interaction(interaction)
    if not channel:
        await interaction.response.send_message("❌ Use this inside a Supremacy lobby.", ephemeral=True)
        return
    count = lobby_count(channel.id)
    host = lobby_host_id(channel.id)
    embed = discord.Embed(title="⚔️ Supremacy Lobby", color=discord.Color.blurple())
    embed.add_field(name="Players", value=f"{count}/{MAX_PLAYERS}")
    embed.add_field(name="Host", value=f"<@{host}>" if host else "None")
    embed.add_field(name="Status", value="✅ Ready" if count >= MAX_PLAYERS else f"⏳ Need {MAX_PLAYERS-count} more")
    embed.add_field(name="Channel", value=channel.mention, inline=False)
    await interaction.response.send_message(embed=embed)


@tree.command(name="invite", description="Host: invite a player directly into your lobby.")
@app_commands.describe(member="Player to invite")
async def invite(interaction: discord.Interaction, member: discord.Member):
    channel = lobby_channel_from_interaction(interaction)
    if not channel:
        await interaction.response.send_message("❌ Use this inside a Supremacy lobby.", ephemeral=True)
        return
    if not is_host_or_mod(interaction.user, channel.id):
        await interaction.response.send_message("❌ Only the lobby Host or a moderator can invite players.", ephemeral=True)
        return
    if member.bot:
        await interaction.response.send_message("❌ You cannot invite a bot.", ephemeral=True)
        return
    if lobby_count(channel.id) >= MAX_PLAYERS:
        await interaction.response.send_message("❌ This lobby is already full.", ephemeral=True)
        return
    other = user_lobby_channel_id(member.id)
    if other:
        await interaction.response.send_message("❌ That player is already in a Supremacy lobby.", ephemeral=True)
        return
    ensure_player(member)
    await channel.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True)
    add_lobby_member(channel.id, member.id)
    await rename_lobby(channel)
    count = lobby_count(channel.id)
    await channel.send(f"📨 {member.mention} was invited by {interaction.user.mention}. **{count}/{MAX_PLAYERS}**")
    if count >= MAX_PLAYERS:
        mentions = " ".join(f"<@{mid}>" for mid in lobby_member_ids(channel.id))
        await channel.send(f"✅ **LOBBY READY — {MAX_PLAYERS}/{MAX_PLAYERS}!**\n{mentions}")
    await update_lobby_announcement(channel.id)
    await interaction.response.send_message(f"✅ Added {member.mention} to the lobby.", ephemeral=True)


@tree.command(name="kick", description="Host: remove a player from your lobby.")
@app_commands.describe(member="Player to remove")
async def kick(interaction: discord.Interaction, member: discord.Member):
    channel = lobby_channel_from_interaction(interaction)
    if not channel:
        await interaction.response.send_message("❌ Use this inside a Supremacy lobby.", ephemeral=True)
        return
    if not is_host_or_mod(interaction.user, channel.id):
        await interaction.response.send_message("❌ Only the lobby Host or a moderator can kick players.", ephemeral=True)
        return
    if member.id not in lobby_member_ids(channel.id):
        await interaction.response.send_message("❌ That player is not in this lobby.", ephemeral=True)
        return
    if member.id == interaction.user.id and not is_mod(interaction.user):
        await interaction.response.send_message("❌ Use `/leave` if you want to leave your own lobby.", ephemeral=True)
        return
    remove_lobby_member(member.id)
    try:
        await channel.set_permissions(member, overwrite=None)
    except discord.HTTPException:
        pass
    if lobby_count(channel.id) == 0:
        await interaction.response.send_message("✅ Player removed. Lobby is empty and will be closed.", ephemeral=True)
        await delete_lobby(channel, reason="Lobby became empty")
        return
    await rename_lobby(channel)
    await channel.send(f"🚪 {member.mention} was removed from the lobby by {interaction.user.mention}.")
    await update_lobby_announcement(channel.id)
    await interaction.response.send_message(f"✅ Removed {member.mention}.", ephemeral=True)


@tree.command(name="stats", description="Show a player's Supremacy stats.")
@app_commands.describe(member="Discord member to inspect")
async def stats(interaction: discord.Interaction, member: discord.Member = None):
    member = member or interaction.user
    ensure_player(member)
    p = get_player(member.id)
    win_rate = (p["wins"] / p["games"] * 100) if p["games"] else 0
    kd = (p["kills"] / p["deaths"]) if p["deaths"] else float(p["kills"])
    rank_row = db.execute(
        "SELECT COUNT(*)+1 AS rank FROM players WHERE points > ?",
        (p["points"],),
    ).fetchone()
    embed = discord.Embed(title=f"📊 {member.display_name}", color=discord.Color.blurple())
    embed.add_field(name="Supremacy Name", value=p["supremacy_name"] or "Not registered", inline=False)
    embed.add_field(name="Rank", value=f"#{rank_row['rank']}")
    embed.add_field(name="Points", value=str(p["points"]))
    embed.add_field(name="Games", value=str(p["games"]))
    embed.add_field(name="Wins", value=str(p["wins"]))
    embed.add_field(name="Win Rate", value=f"{win_rate:.1f}%")
    embed.add_field(name="K/D", value=f"{kd:.2f}")
    await interaction.response.send_message(embed=embed)


@tree.command(name="profile", description="Show your full Supremacy profile.")
@app_commands.describe(member="Optional Discord member")
async def profile(interaction: discord.Interaction, member: discord.Member = None):
    await stats.callback(interaction, member)


@tree.command(name="rank", description="Show your position in the points ranking.")
@app_commands.describe(member="Optional Discord member")
async def rank(interaction: discord.Interaction, member: discord.Member = None):
    member = member or interaction.user
    ensure_player(member)
    p = get_player(member.id)
    row = db.execute("SELECT COUNT(*)+1 AS rank FROM players WHERE points > ?", (p["points"],)).fetchone()
    total = db.execute("SELECT COUNT(*) AS n FROM players").fetchone()["n"]
    await interaction.response.send_message(f"🏅 **{p['supremacy_name'] or member.display_name}** is **#{row['rank']} / {total}** with **{p['points']} points**.")


async def send_leaderboard(interaction, order_sql, title, value_builder):
    rows = db.execute(f"SELECT * FROM players {order_sql} LIMIT 10").fetchall()
    embed = discord.Embed(title=title, color=discord.Color.gold())
    if not rows:
        embed.description = "No players registered yet."
    else:
        medals = ["🥇", "🥈", "🥉"]
        lines = []
        for i, p in enumerate(rows, 1):
            prefix = medals[i-1] if i <= 3 else f"**{i}.**"
            name = p["supremacy_name"] or p["discord_name"]
            lines.append(f"{prefix} **{name}** — {value_builder(p)}")
        embed.description = "\n".join(lines)
    await interaction.response.send_message(embed=embed)


@tree.command(name="leaderboard", description="Show the top 10 players by points.")
async def leaderboard(interaction: discord.Interaction):
    await send_leaderboard(interaction, "ORDER BY points DESC, wins DESC, games DESC", "🏆 Points Leaderboard", lambda p: f"{p['points']} pts | {p['wins']}/{p['games']} wins")


@tree.command(name="top", description="Alias for the points leaderboard.")
async def top(interaction: discord.Interaction):
    await leaderboard.callback(interaction)


@tree.command(name="wins", description="Show the top 10 players by wins.")
async def wins(interaction: discord.Interaction):
    await send_leaderboard(interaction, "ORDER BY wins DESC, games ASC, points DESC", "🏆 Most Wins", lambda p: f"{p['wins']} wins | {p['games']} games")


@tree.command(name="winrate", description="Show the top 10 win rates (minimum 3 games).")
async def winrate(interaction: discord.Interaction):
    rows = db.execute("SELECT * FROM players WHERE games >= 3 ORDER BY (wins * 1.0 / games) DESC, wins DESC LIMIT 10").fetchall()
    embed = discord.Embed(title="📈 Best Win Rate (min. 3 games)", color=discord.Color.gold())
    if not rows:
        embed.description = "No players have at least 3 recorded games yet."
    else:
        embed.description = "\n".join(
            f"**{i}. {p['supremacy_name'] or p['discord_name']}** — {(p['wins']/p['games']*100):.1f}% ({p['wins']}/{p['games']})"
            for i, p in enumerate(rows, 1)
        )
    await interaction.response.send_message(embed=embed)


@tree.command(name="history", description="Show recent recorded community games.")
@app_commands.describe(limit="Number of games to show, 1-10")
async def history(interaction: discord.Interaction, limit: app_commands.Range[int, 1, 10] = 5):
    rows = db.execute(
        "SELECT g.*, p.discord_name, p.supremacy_name FROM games g LEFT JOIN players p ON p.discord_id=g.winner_discord_id ORDER BY g.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    if not rows:
        await interaction.response.send_message("No games recorded yet.")
        return
    lines = []
    for g in rows:
        winner = g["supremacy_name"] or g["discord_name"] or f"<@{g['winner_discord_id']}>"
        external = f" | GameID: `{g['game_id']}`" if g["game_id"] else ""
        lines.append(f"**#{g['id']}** — 🏆 {winner}{external} — {format_dt(g['created_at'])}")
    await interaction.response.send_message("📜 **Recent games**\n" + "\n".join(lines))


@tree.command(name="game", description="Show details for a recorded community game.")
@app_commands.describe(game_number="Internal recorded game number")
async def game(interaction: discord.Interaction, game_number: int):
    g = db.execute("SELECT * FROM games WHERE id=?", (game_number,)).fetchone()
    if not g:
        await interaction.response.send_message("❌ Game not found.", ephemeral=True)
        return
    players_rows = db.execute(
        "SELECT gp.*, p.discord_name, p.supremacy_name FROM game_players gp LEFT JOIN players p ON p.discord_id=gp.discord_id WHERE gp.game_id=? ORDER BY gp.placement IS NULL, gp.placement",
        (game_number,),
    ).fetchall()
    embed = discord.Embed(title=f"🎮 Recorded Game #{game_number}", color=discord.Color.blurple())
    embed.add_field(name="Supremacy GameID", value=g["game_id"] or "Not provided", inline=False)
    embed.add_field(name="Recorded", value=format_dt(g["created_at"]), inline=False)
    embed.add_field(name="Notes", value=g["notes"] or "None", inline=False)
    lines = []
    for p in players_rows:
        name = p["supremacy_name"] or p["discord_name"] or str(p["discord_id"])
        marker = "🏆" if p["discord_id"] == g["winner_discord_id"] else "•"
        lines.append(f"{marker} {name}")
    embed.add_field(name="Players", value="\n".join(lines) or "None", inline=False)
    await interaction.response.send_message(embed=embed)


@tree.command(name="record", description="Record the result of the current community game.")
@app_commands.describe(winner="Winner of the game", game_id="Optional Supremacy GameID", notes="Optional notes")
async def record(interaction: discord.Interaction, winner: discord.Member, game_id: str = None, notes: str = None):
    if not is_mod(interaction.user):
        await interaction.response.send_message("❌ You need Manage Server permission.", ephemeral=True)
        return
    channel = lobby_channel_from_interaction(interaction)
    if not channel:
        await interaction.response.send_message("❌ Use `/record` inside the Supremacy lobby.", ephemeral=True)
        return
    members = await resolve_lobby_members(interaction.guild, channel.id)
    if not members:
        await interaction.response.send_message("❌ This lobby has no registered players.", ephemeral=True)
        return
    if winner.id not in {m.id for m in members}:
        await interaction.response.send_message("❌ The winner must be a member of this lobby.", ephemeral=True)
        return

    cur = db.cursor()
    cur.execute("INSERT INTO games(created_at, game_id, winner_discord_id, notes) VALUES (?, ?, ?, ?)", (now_iso(), game_id, winner.id, notes))
    community_game_id = cur.lastrowid
    for m in members:
        ensure_player(m)
        won = 1 if m.id == winner.id else 0
        delta = 25 if won else -5
        cur.execute("UPDATE players SET games=games+1, wins=wins+?, points=MAX(0, points+?) WHERE discord_id=?", (won, delta, m.id))
        cur.execute("INSERT INTO game_players(game_id, discord_id, placement) VALUES (?, ?, ?)", (community_game_id, m.id, 1 if won else None))
    db.commit()
    await interaction.response.send_message(f"🏆 Game **#{community_game_id}** recorded! Winner: **{winner.display_name}**\nPlayers: **{len(members)}**\nPoints: winner **+25**, others **-5**.")


@tree.command(name="rooms", description="Show active Supremacy text lobbies.")
async def rooms(interaction: discord.Interaction):
    category = discord.utils.get(interaction.guild.categories, name=CATEGORY_NAME)
    if not category or not category.text_channels:
        await interaction.response.send_message("No active Supremacy lobbies.", ephemeral=True)
        return
    lines = []
    for channel in category.text_channels:
        count = lobby_count(channel.id)
        if count:
            lines.append(f"{channel.mention} — **{count}/{MAX_PLAYERS}** — Host: <@{lobby_host_id(channel.id)}>")
    await interaction.response.send_message("🎮 **Active Supremacy Lobbies**\n" + ("\n".join(lines) if lines else "None"), ephemeral=True)


@tree.command(name="close", description="Host/moderator: close the current Supremacy lobby.")
async def close(interaction: discord.Interaction):
    channel = lobby_channel_from_interaction(interaction)
    if not channel:
        await interaction.response.send_message("❌ Use this inside a Supremacy lobby.", ephemeral=True)
        return
    if not is_host_or_mod(interaction.user, channel.id):
        await interaction.response.send_message("❌ Only the Host or a moderator can close this lobby.", ephemeral=True)
        return
    await interaction.response.send_message("🗑️ Closing this lobby...", ephemeral=True)
    await delete_lobby(channel, reason=f"Closed by {interaction.user}")


@tree.command(name="lock", description="Host/moderator: lock the lobby so nobody else can join.")
async def lock(interaction: discord.Interaction):
    channel = lobby_channel_from_interaction(interaction)
    if not channel:
        await interaction.response.send_message("❌ Use this inside a Supremacy lobby.", ephemeral=True)
        return
    if not is_host_or_mod(interaction.user, channel.id):
        await interaction.response.send_message("❌ Only the Host or a moderator can lock this lobby.", ephemeral=True)
        return
    set_lobby_locked(channel.id, True)
    await update_lobby_announcement(channel.id)
    await interaction.response.send_message("🔒 Lobby locked. New players cannot join.")


@tree.command(name="unlock", description="Host/moderator: unlock the lobby for new players.")
async def unlock(interaction: discord.Interaction):
    channel = lobby_channel_from_interaction(interaction)
    if not channel:
        await interaction.response.send_message("❌ Use this inside a Supremacy lobby.", ephemeral=True)
        return
    if not is_host_or_mod(interaction.user, channel.id):
        await interaction.response.send_message("❌ Only the Host or a moderator can unlock this lobby.", ephemeral=True)
        return
    set_lobby_locked(channel.id, False)
    await update_lobby_announcement(channel.id)
    await interaction.response.send_message("🔓 Lobby unlocked. Players can join again.")


@tree.command(name="finish", description="Host/moderator: finish the game and close the lobby after 10 seconds.")
async def finish(interaction: discord.Interaction):
    channel = lobby_channel_from_interaction(interaction)
    if not channel:
        await interaction.response.send_message("❌ Use this inside a Supremacy lobby.", ephemeral=True)
        return
    if not is_host_or_mod(interaction.user, channel.id):
        await interaction.response.send_message("❌ Only the Host or a moderator can finish this lobby.", ephemeral=True)
        return
    await interaction.response.send_message("🏁 Game finished. This room will close in **10 seconds**.")
    await asyncio.sleep(10)
    await delete_lobby(channel, reason=f"Finished by {interaction.user}")


@tree.command(name="serverstats", description="Show community statistics for this bot.")
async def serverstats(interaction: discord.Interaction):
    players_n = db.execute("SELECT COUNT(*) AS n FROM players").fetchone()["n"]
    games_n = db.execute("SELECT COUNT(*) AS n FROM games").fetchone()["n"]
    active_n = db.execute("SELECT COUNT(DISTINCT channel_id) AS n FROM lobby_members").fetchone()["n"]
    members_n = db.execute("SELECT COUNT(*) AS n FROM lobby_members").fetchone()["n"]
    embed = discord.Embed(title="📊 Supremacy Community Stats", color=discord.Color.blurple())
    embed.add_field(name="Registered players", value=str(players_n))
    embed.add_field(name="Recorded games", value=str(games_n))
    embed.add_field(name="Active lobbies", value=str(active_n))
    embed.add_field(name="Players in lobbies", value=str(members_n))
    await interaction.response.send_message(embed=embed)


@tree.command(name="ping", description="Check whether the bot is online.")
async def ping(interaction: discord.Interaction):
    await interaction.response.send_message(f"🏓 Pong! **{round(bot.latency * 1000)} ms**", ephemeral=True)


@tree.command(name="setpoints", description="Admin: set a player's points.")
@app_commands.describe(member="Player", points="New points value")
async def setpoints(interaction: discord.Interaction, member: discord.Member, points: app_commands.Range[int, 0, 1000000]):
    if not is_mod(interaction.user):
        await interaction.response.send_message("❌ You need Manage Server permission.", ephemeral=True)
        return
    ensure_player(member)
    db.execute("UPDATE players SET points=? WHERE discord_id=?", (points, member.id))
    db.commit()
    await interaction.response.send_message(f"✅ Set {member.mention} to **{points} points**.", ephemeral=True)


@tree.command(name="resetstats", description="Admin: reset a player's recorded stats.")
@app_commands.describe(member="Player whose stats will be reset")
async def resetstats(interaction: discord.Interaction, member: discord.Member):
    if not is_mod(interaction.user):
        await interaction.response.send_message("❌ You need Manage Server permission.", ephemeral=True)
        return
    ensure_player(member)
    db.execute("UPDATE players SET games=0, wins=0, points=1000, kills=0, deaths=0 WHERE discord_id=?", (member.id,))
    db.commit()
    await interaction.response.send_message(f"✅ Reset stats for {member.mention}. Points are back to **1000**.", ephemeral=True)


@tree.command(name="announce", description="Admin: send an announcement through the bot.")
@app_commands.describe(message="Announcement text")
async def announce(interaction: discord.Interaction, message: str):
    if not is_mod(interaction.user):
        await interaction.response.send_message("❌ You need Manage Server permission.", ephemeral=True)
        return
    embed = discord.Embed(title="📢 Announcement", description=message, color=discord.Color.gold())
    embed.set_footer(text=f"Posted by {interaction.user.display_name}")
    await interaction.channel.send(embed=embed)
    await interaction.response.send_message("✅ Announcement sent.", ephemeral=True)


@tree.command(name="help", description="Show all Supremacy bot commands.")
async def help_command(interaction: discord.Interaction):
    embed = discord.Embed(title="⚔️ Supremacy: WW3 Bot — Commands", color=discord.Color.blurple())
    embed.add_field(name="👤 Player", value="`/register` `/rename` `/stats` `/profile` `/rank` `/history` `/game` `/ping`", inline=False)
    embed.add_field(name="🎮 Lobby", value="`/create` `/join` `/leave` `/players` `/lobby` `/rooms` `/invite` `/kick` `/lock` `/unlock` `/finish` `/close`", inline=False)
    embed.add_field(name="🏆 Rankings", value="`/leaderboard` `/top` `/wins` `/winrate` `/serverstats`", inline=False)
    embed.add_field(name="🛡️ Moderator", value="`/record` `/setpoints` `/resetstats` `/announce`", inline=False)
    embed.set_footer(text="The first player in a lobby is the Host 👑")
    await interaction.response.send_message(embed=embed, ephemeral=True)


if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("Set DISCORD_TOKEN in your environment.")
    init_db()
    bot.run(TOKEN)
