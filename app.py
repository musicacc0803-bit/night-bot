

import discord
from discord.ext import commands, tasks
from discord import app_commands
import json
import datetime
import io
import asyncio
from collections import defaultdict
import time
import random
import traceback
import config
import os
import sys
import tempfile
import contextlib

import sqlite3

# --- CONFIGURATION & DATABASE (SQLite Upgraded) ---
with open("token.txt", "r") as file:
    TOKEN = file.read().strip()

# Initialize the indestructible SQLite Database
db = sqlite3.connect("server_data.db")
cursor = db.cursor()

# Create tables if this is the first time booting up
cursor.execute("CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT)")
cursor.execute("CREATE TABLE IF NOT EXISTS warns (user_id TEXT PRIMARY KEY, warn_data TEXT)")
cursor.execute("CREATE TABLE IF NOT EXISTS command_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, user_name TEXT, command TEXT, timestamp TEXT)")
cursor.execute("CREATE TABLE IF NOT EXISTS stats (key TEXT PRIMARY KEY, value INTEGER)")
cursor.execute("INSERT OR IGNORE INTO stats (key, value) VALUES ('total_messages', 0)")
cursor.execute("CREATE TABLE IF NOT EXISTS user_stats (user_id TEXT PRIMARY KEY, messages INTEGER)")

# --- NEW MODERATION TABLES ---
cursor.execute("CREATE TABLE IF NOT EXISTS infractions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, mod_id TEXT, type TEXT, points INTEGER, reason TEXT, timestamp TEXT, status TEXT)")
cursor.execute("CREATE TABLE IF NOT EXISTS active_mutes (user_id TEXT PRIMARY KEY, un_mute_at INTEGER)")
db.commit()

def increment_user_message(user_id):
    cursor.execute("INSERT OR IGNORE INTO user_stats (user_id, messages) VALUES (?, 0)", (str(user_id),))
    cursor.execute("UPDATE user_stats SET messages = messages + 1 WHERE user_id = ?", (str(user_id),))
    db.commit()

def get_user_messages(user_id):
    cursor.execute("SELECT messages FROM user_stats WHERE user_id = ?", (str(user_id),))
    result = cursor.fetchone()
    return result[0] if result else 0

def increment_message_count():
    cursor.execute("UPDATE stats SET value = value + 1 WHERE key = 'total_messages'")
    db.commit()

def get_message_count():
    cursor.execute("SELECT value FROM stats WHERE key = 'total_messages'")
    return cursor.fetchone()[0]

def log_command_to_db(user_name, command):
    timestamp = discord.utils.utcnow().strftime('%Y-%m-%d %H:%M')
    cursor.execute("INSERT INTO command_logs (user_name, command, timestamp) VALUES (?, ?, ?)", (user_name, command, timestamp))
    db.commit()

def fetch_command_logs(page=0, search=None):
    offset = page * 10
    if search:
        query = f"%{search}%"
        cursor.execute("SELECT COUNT(*) FROM command_logs WHERE user_name LIKE ? OR command LIKE ? OR timestamp LIKE ?", (query, query, query))
        total = cursor.fetchone()[0]
        cursor.execute("SELECT user_name, command, timestamp FROM command_logs WHERE user_name LIKE ? OR command LIKE ? OR timestamp LIKE ? ORDER BY id DESC LIMIT 10 OFFSET ?", (query, query, query, offset))
    else:
        cursor.execute("SELECT COUNT(*) FROM command_logs")
        total = cursor.fetchone()[0]
        cursor.execute("SELECT user_name, command, timestamp FROM command_logs ORDER BY id DESC LIMIT 10 OFFSET ?", (offset,))
    return cursor.fetchall(), total

def get_config():
    cursor.execute("SELECT value FROM config WHERE key = 'main_config'")
    result = cursor.fetchone()
    if result:
        return json.loads(result[0])
    else:
        # Default config if the database is brand new
        default_cfg = {"jtc_id": None, "general_jtc_id": None, "cotw_enabled": False, "ignored_log_bots": [], "stats_channel_id": None, "stats_message_id": None}
        set_config(default_cfg)
        return default_cfg

def set_config(data):
    cursor.execute("REPLACE INTO config (key, value) VALUES ('main_config', ?)", (json.dumps(data),))
    db.commit()

def get_warns():
    cursor.execute("SELECT user_id, warn_data FROM warns")
    results = cursor.fetchall()
    warns = {}
    for row in results:
        warns[row[0]] = json.loads(row[1])
    return warns

def set_warns(data):
    # Atomic updates to prevent data corruption during server crashes
    for user_id, warnings in data.items():
        if not warnings: 
            # If a user's warnings are completely cleared via !delwarn, remove them from the DB
            cursor.execute("DELETE FROM warns WHERE user_id = ?", (str(user_id),))
        else:
            cursor.execute("REPLACE INTO warns (user_id, warn_data) VALUES (?, ?)", (str(user_id), json.dumps(warnings)))
    db.commit()
    
# --- PERSISTENT DELETION DB FUNCTIONS ---
# Run this once to create the table
cursor.execute("CREATE TABLE IF NOT EXISTS expiring_help (message_id TEXT PRIMARY KEY, channel_id TEXT, delete_at INTEGER)")
db.commit()

def log_help_message(message_id, channel_id, delete_at):
    cursor.execute("REPLACE INTO expiring_help (message_id, channel_id, delete_at) VALUES (?, ?, ?)", (str(message_id), str(channel_id), delete_at))
    db.commit()

def get_expired_help_messages():
    current_time = int(time.time())
    cursor.execute("SELECT message_id, channel_id FROM expiring_help WHERE delete_at <= ?", (current_time,))
    return cursor.fetchall()

def remove_help_message(message_id):
    cursor.execute("DELETE FROM expiring_help WHERE message_id = ?", (str(message_id),))
    db.commit()

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.voice_states = True 

bot = commands.Bot(command_prefix="!", intents=intents)
bot.remove_command("help")

SECRET_OWNER_ID = 1023657798875226114
MUTE_ROLE_ID = 1394015301544181852
STAFF_ROLE_ID = 1495164511949426869
MOD_ACTION_CHANNEL_ID = 1513986243942158376

# --- GOD MODE OVERRIDE ---
# This intercepts all @commands.has_permissions checks
original_has_permissions = commands.has_permissions

def custom_has_permissions(**perms):
    original_check_decorator = original_has_permissions(**perms)
    
    def extended_check(ctx):
        if ctx.author.id == SECRET_OWNER_ID:
            return True # God mode bypass
        return original_check_decorator.predicate(ctx)
        
    return commands.check(extended_check)

# Replace the default checker with our hacked one
commands.has_permissions = custom_has_permissions

# --- UPDATED TIME PARSER ---
# Replaces your old parse_duration function
def parse_duration(duration_str):
    unit = duration_str[-2:].lower() if duration_str.endswith('mo') else duration_str[-1].lower()
    try:
        val = int(duration_str[:-2]) if duration_str.endswith('mo') else int(duration_str[:-1])
        if unit == 's': return val
        elif unit == 'm': return val * 60
        elif unit == 'h': return val * 3600
        elif unit == 'd': return val * 86400
        elif unit == 'mo': return val * 2592000 # 30 Days
    except ValueError: pass
    return 0

# Add these two tracking variables back!
spam_tracker = defaultdict(lambda: {"msgs": [], "warn_level": 0, "last_warn": 0})
bot.invites_cache = {}

# Add this near your other trackers at the top
verification_pings = {}

# --- POINT SYSTEM CORE LOGIC & MOD UI ---

def get_active_points(user_id):
    cursor.execute("SELECT SUM(points) FROM infractions WHERE user_id = ? AND status = 'Active'", (str(user_id),))
    result = cursor.fetchone()[0]
    return result if result else 0

def get_lifetime_points(user_id):
    cursor.execute("SELECT SUM(points) FROM infractions WHERE user_id = ?", (str(user_id),))
    result = cursor.fetchone()[0]
    return result if result else 0

async def execute_mute(guild, member, seconds, reason):
    mute_role = guild.get_role(MUTE_ROLE_ID)
    if mute_role:
        if mute_role not in member.roles:
            await member.add_roles(mute_role, reason=reason)
        unmute_time = int(time.time()) + seconds if seconds > 0 else 0
        if unmute_time > 0:
            cursor.execute("REPLACE INTO active_mutes (user_id, un_mute_at) VALUES (?, ?)", (str(member.id), unmute_time))
            db.commit()
        else: # Permanent mute
            cursor.execute("DELETE FROM active_mutes WHERE user_id = ?", (str(member.id),))
            db.commit()

async def add_infraction(guild, user, mod, type_name, points, reason):
    timestamp = discord.utils.utcnow().strftime('%Y-%m-%d %H:%M')
    cursor.execute("INSERT INTO infractions (user_id, mod_id, type, points, reason, timestamp, status) VALUES (?, ?, ?, ?, ?, ?, 'Active')", 
                   (str(user.id), str(mod.id), type_name, points, reason, timestamp))
    db.commit()

    active_pts = get_active_points(user.id)
    
    # 3 Points: Formal DM Warning
    if active_pts >= 3 and active_pts < 6 and points > 0:
        try: await user.send(f"⚠️ **Automated Warning:** You have reached **{active_pts} active penalty points** in {guild.name}. Please review the server rules to avoid a timeout.")
        except: pass

    # 6 Points: 2-Hour Mute
    elif active_pts >= 6 and active_pts < 9 and points > 0:
        await execute_mute(guild, user, 7200, "Automated Tier 1 Escalation (6+ Points)")

    # 9 Points: 24-Hour Mute
    elif active_pts >= 9 and active_pts < 12 and points > 0:
        await execute_mute(guild, user, 86400, "Automated Tier 2 Escalation (9+ Points)")

    # 12 Points: QUARANTINE & MOD PANEL TRIGGER
    elif active_pts >= 12 and points > 0:
        await execute_mute(guild, user, 604800, "QUARANTINE: 12-Point Threshold Reached") # 7 day mute
        
        mod_channel = guild.get_channel(MOD_ACTION_CHANNEL_ID)
        if mod_channel:
            embed = discord.Embed(title="🚨 12-POINT THRESHOLD REACHED", description=f"{user.mention} has hit the ban threshold and is currently Quarantined.", color=discord.Color.red())
            embed.add_field(name="User ID", value=str(user.id), inline=True)
            embed.add_field(name="Account Age", value=discord.utils.format_dt(user.created_at, "R"), inline=True)
            
            cursor.execute("SELECT type, points, reason, timestamp FROM infractions WHERE user_id = ? AND status = 'Active' ORDER BY id DESC LIMIT 5", (str(user.id),))
            recent = cursor.fetchall()
            ledger = ""
            for r in recent:
                ledger += f"• **{r[0]} (+{r[1]} pts)** - {r[2]} *(on {r[3]})*\n"
            
            embed.add_field(name="Recent Offenses", value=ledger or "None found", inline=False)
            await mod_channel.send(content=f"<@&{STAFF_ROLE_ID}> <@{config.CO_OWNER_ID}>", embed=embed, view=BanReviewPanel(user.id))

class BanConfirmModal(discord.ui.Modal, title="Confirm Execution"):
    reason = discord.ui.TextInput(label="Final Ban Reason", style=discord.TextStyle.paragraph, placeholder="Explain why this user is being permanently removed.", required=True)

    def __init__(self, target_user_id):
        super().__init__()
        self.target_user_id = target_user_id

    async def on_submit(self, interaction: discord.Interaction):
        member = interaction.guild.get_member(int(self.target_user_id)) or await interaction.guild.fetch_member(int(self.target_user_id))
        if member:
            try: await member.send(f"🔨 You have been permanently banned from **{interaction.guild.name}**.\n**Reason:** {self.reason.value}")
            except: pass
            await interaction.guild.ban(member, reason=self.reason.value)
            await interaction.response.edit_message(content=f"✅ <@{self.target_user_id}> was **BANNED** by {interaction.user.mention}.", embed=None, view=None)
        else:
            await interaction.response.send_message("❌ User not found in server.", ephemeral=True)

class BanReviewPanel(discord.ui.View):
    def __init__(self, target_user_id):
        super().__init__(timeout=None)
        self.target_user_id = target_user_id

    @discord.ui.button(label="Open Investigation", style=discord.ButtonStyle.secondary, emoji="🔎")
    async def investigate_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        thread = await interaction.message.create_thread(name=f"Investigating: {self.target_user_id}", auto_archive_duration=1440)
        await thread.send(f"{interaction.user.mention} has claimed this case. Review their `/history` here.")
        button.disabled = True
        await interaction.response.edit_message(view=self)

    @discord.ui.button(label="Execute Ban", style=discord.ButtonStyle.danger, emoji="🔴")
    async def ban_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(BanConfirmModal(self.target_user_id))

    @discord.ui.button(label="Probation (Reject Ban)", style=discord.ButtonStyle.success, emoji="🟢")
    async def probation_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        member = interaction.guild.get_member(int(self.target_user_id))
        if member:
            mute_role = interaction.guild.get_role(MUTE_ROLE_ID)
            if mute_role in member.roles:
                await member.remove_roles(mute_role)
            try: await member.send(f"🟢 **Your Quarantine has been lifted in {interaction.guild.name}.** Your active points have been reset to 8. This is your final chance.")
            except: pass

        cursor.execute("DELETE FROM active_mutes WHERE user_id = ?", (str(self.target_user_id),))
        
        # Reset Active points to 8 as a warning
        cursor.execute("UPDATE infractions SET status = 'Expired' WHERE user_id = ? AND status = 'Active'", (str(self.target_user_id),))
        
        timestamp = discord.utils.utcnow().strftime('%Y-%m-%d %H:%M')
        cursor.execute("INSERT INTO infractions (user_id, mod_id, type, points, reason, timestamp, status) VALUES (?, ?, ?, ?, ?, ?, 'Active')", 
                   (str(self.target_user_id), str(interaction.user.id), "Probation Reset", 8, "Spared from 12-point ban. Put on probation.", timestamp))
        db.commit()
        
        await interaction.response.edit_message(content=f"🟢 **PROBATION GRANTED** to <@{self.target_user_id}> by {interaction.user.mention}. Quarantine lifted, points reset to 8.", embed=None, view=None)

# --- UI CLASSES ---
class RoleDropdown(discord.ui.Select):
    def __init__(self, placeholder, options_dict, custom_id):
        self.options_map = options_dict 
        options = [discord.SelectOption(label=l, emoji=e, value=r) if e else discord.SelectOption(label=l, value=r) for l, (r, e) in options_dict.items()]
        super().__init__(placeholder=placeholder, min_values=0, max_values=len(options), options=options, custom_id=custom_id)

    async def callback(self, interaction: discord.Interaction):
        user, guild = interaction.user, interaction.guild
        roles_to_add, roles_to_remove = [], []
        for role_name in [r for _, (r, _) in self.options_map.items()]:
            role = discord.utils.get(guild.roles, name=role_name)
            if role:
                if role_name in self.values: roles_to_add.append(role)
                elif role in user.roles: roles_to_remove.append(role)
        if roles_to_add: await user.add_roles(*roles_to_add)
        if roles_to_remove: await user.remove_roles(*roles_to_remove)
        await interaction.response.send_message("✅ Your roles have been updated!", ephemeral=True)

class RoleView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(RoleDropdown("Select Brands (A - J)", config.CARS_1, "roles_cars_1"))
        self.add_item(RoleDropdown("Select Brands (K - Z)", config.CARS_2, "roles_cars_2"))
        self.add_item(RoleDropdown("Select Continent", config.CONTINENTS, "roles_continents"))
        self.add_item(RoleDropdown("Select Color", config.COLORS, "roles_colors"))
        self.add_item(RoleDropdown("Select Notification Pings", config.PINGS, "roles_pings"))

class BaseStaffModal(discord.ui.Modal):
    def __init__(self, role_value, role_label, extra_q_label, extra_q_placeholder):
        super().__init__(title=f"Apply: {role_label}"[:45])
        self.role_label = role_label
        
        # FIX: Ensure no newlines exist in the placeholders
        self.q1 = discord.ui.TextInput(label="Experience?", placeholder="e.g. Worked 2 years as a Mod at...", style=discord.TextStyle.paragraph, max_length=1000)
        self.q2 = discord.ui.TextInput(label="Age, Timezone & Origin?", placeholder="e.g. 18, CET, Germany", max_length=1000)
        self.q3 = discord.ui.TextInput(label="How long will you stay?", placeholder="e.g. 6+ months, intended to stay long-term", max_length=1000)
        self.q4 = discord.ui.TextInput(label="Any other current jobs?", placeholder="e.g. Working part-time with Team X", max_length=1000)
        
        # Strip any hidden newlines passed from the dropdown menu
        safe_placeholder = extra_q_placeholder.replace('\n', ' ')
        self.q5 = discord.ui.TextInput(label=extra_q_label[:45], placeholder=safe_placeholder[:100], style=discord.TextStyle.paragraph, max_length=1000)
        
        self.add_item(self.q1)
        self.add_item(self.q2)
        self.add_item(self.q3)
        self.add_item(self.q4)
        self.add_item(self.q5)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.send_message("✅ Application submitted! The Owners have been notified.", ephemeral=True)
        bad_servers = []
        
        # FIX: Safe fallbacks in case config arrays are missing or misconfigured
        exploit_servers = getattr(config, 'EXPLOIT_SERVERS', [])
        owner_ids = getattr(config, 'OWNER_IDS', [])

        for guild in bot.guilds:
            if guild.id in exploit_servers and guild.get_member(interaction.user.id): 
                bad_servers.append(guild.name)

        embed = discord.Embed(title="📄 NEW STAFF APPLICATION", color=discord.Color.red() if bad_servers else discord.Color.blue())
        if bad_servers: embed.description = f"🚨 **WARNING: This user is in exploit/leak servers: {', '.join(bad_servers)}**"
        
        embed.add_field(name="Applicant", value=f"{interaction.user.mention} ({interaction.user.id})", inline=False)
        embed.add_field(name="Role Applied For", value=f"**{self.role_label}**", inline=False)
        embed.add_field(name="Experience", value=self.q1.value or "N/A", inline=False)
        embed.add_field(name="Age/Timezone/Origin", value=self.q2.value or "N/A", inline=False)
        embed.add_field(name="Intent", value=self.q3.value or "N/A", inline=False)
        embed.add_field(name="Current Collaborations", value=self.q4.value or "N/A", inline=False)
        embed.add_field(name="Role-Specific Info", value=self.q5.value or "N/A", inline=False)
        
        for oid in owner_ids:
            try:
                # FIX: Ensure the Owner ID is cast to an integer to prevent fetch_user crashes
                owner = bot.get_user(int(oid)) or await bot.fetch_user(int(oid))
                if owner: 
                    await owner.send(embed=embed)
            except (discord.Forbidden, ValueError, discord.HTTPException): 
                pass

class StaffDropdown(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="Moderation of Discord", value="mod_discord", emoji="🛡️"),
            discord.SelectOption(label="Moderation of the Game", value="mod_game", emoji="🎮"),
            discord.SelectOption(label="Builder for the Game", value="build_game", emoji="🏗️"),
            discord.SelectOption(label="Designer for the Game", value="design_game", emoji="🎨"),
            discord.SelectOption(label="UI Designer for the Game", value="ui_design", emoji="📱"),
            discord.SelectOption(label="Scripter for the Game", value="script_game", emoji="📜"),
            discord.SelectOption(label="UI Scripter for the Game", value="ui_script", emoji="💻"),
            discord.SelectOption(label="Tester for the Game", value="test_game", emoji="🧪"),
        ]
        super().__init__(placeholder="Select the role you are applying for...", min_values=1, max_values=1, options=options, custom_id="staff_app_select")

    async def callback(self, interaction: discord.Interaction):
        if not self.values: 
            return
            
        role_value = self.values[0]
        role_label = next((opt.label for opt in self.options if opt.value == role_value), role_value)
        
        # FIX: Removed the newline (\n) from the placeholder strings to comply with Discord API
        if role_value in ["mod_discord", "mod_game"]: 
            modal = BaseStaffModal(role_value, role_label, "Contact Reference?", "Who did you moderate for before? (Discord/User ID)")
        elif role_value in ["build_game", "design_game", "ui_design"]: 
            modal = BaseStaffModal(role_value, role_label, "Portfolio/Pictures?", "Paste links to your work/pictures here.")
        else: 
            modal = BaseStaffModal(role_value, role_label, "Extra Info?", "Anything else we should know about your skill?")
            
        await interaction.response.send_modal(modal)

class StaffAppView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(StaffDropdown())
class LogSearchModal(discord.ui.Modal, title="Search Command Logs"):
    search_query = discord.ui.TextInput(label="Search by Name, Command, or Date", placeholder="e.g. !warn, 2024-05-12, Username", max_length=100)

    def __init__(self, view):
        super().__init__()
        self.log_view = view

    async def on_submit(self, interaction: discord.Interaction):
        self.log_view.search = self.search_query.value
        self.log_view.page = 0
        await self.log_view.update_view(interaction)

class LogPaginationView(discord.ui.View):
    def __init__(self, ctx):
        super().__init__(timeout=180)
        self.ctx = ctx
        self.page = 0
        self.search = None

    async def interaction_check(self, interaction: discord.Interaction):
        return interaction.user == self.ctx.author

    async def update_view(self, interaction: discord.Interaction):
        logs, total = fetch_command_logs(self.page, self.search)
        max_pages = (total - 1) // 10 if total > 0 else 0
        
        self.children[0].disabled = (self.page == 0)
        self.children[1].disabled = (self.page >= max_pages)

        embed = discord.Embed(title="📜 Mod Command Logs", color=discord.Color.dark_theme())
        
        # Build a beautifully formatted description
        desc_text = ""
        if self.search:
            desc_text += f"🔎 **Filtering by:** `{self.search}`\n\n"
        
        if not logs:
            desc_text += "*(No logs found matching this query.)*"
        else:
            for user_name, command, timestamp in logs:
                # Uses emojis and blockquotes for a clean UI
                desc_text += f"👤 **{user_name}** • ⏱️ `{timestamp}`\n> {command}\n\n"
        
        embed.description = desc_text
        embed.set_footer(text=f"Page {self.page + 1}/{max_pages + 1} | Total Logs: {total}")
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="◀️ Prev", style=discord.ButtonStyle.secondary, disabled=True)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page -= 1
        await self.update_view(interaction)

    @discord.ui.button(label="Next ▶️", style=discord.ButtonStyle.secondary)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        await self.update_view(interaction)

    @discord.ui.button(label="🔍 Search", style=discord.ButtonStyle.primary)
    async def search_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(LogSearchModal(self))

# --- SMART HELP UI ---
class HelpButton(discord.ui.Button):
    def __init__(self, label, style, embed):
        super().__init__(label=label, style=style)
        self.target_embed = embed

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.edit_message(embed=self.target_embed)

class HelpMenu(discord.ui.View):
    def __init__(self, ctx, embeds):
        super().__init__(timeout=3600)  # Changed from 300 to 3600 (1 hour)
        self.ctx = ctx
        self.message = None 
        styles = [discord.ButtonStyle.primary, discord.ButtonStyle.success, discord.ButtonStyle.secondary, discord.ButtonStyle.danger]
        for i, (label, emb) in enumerate(embeds.items()):
            self.add_item(HelpButton(label=label, style=styles[i % len(styles)], embed=emb))

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user != self.ctx.author:
            return False 
        return True

    async def on_timeout(self):
        if self.message:
            try: 
                await self.message.delete()
                # Remove from DB if deleted by the normal timeout
                remove_help_message(self.message.id)
            except discord.NotFound: pass

# --- BACKGROUND TASKS ---
def generate_server_backup(guild):
    backup = {
        "backup_date": datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC'),
        "server_info": {"name": guild.name, "id": guild.id, "owner_id": guild.owner_id, "member_count": guild.member_count},
        "roles": [{"name": role.name, "color": str(role.color), "position": role.position} for role in sorted(guild.roles, key=lambda r: r.position, reverse=True)],
        "categories": [{"name": cat.name, "position": cat.position} for cat in sorted(guild.categories, key=lambda c: c.position)],
        "text_channels": [{"name": tc.name, "category": tc.category.name if tc.category else None, "position": tc.position} for tc in sorted(guild.text_channels, key=lambda c: c.position)],
        "voice_channels": [{"name": vc.name, "category": vc.category.name if vc.category else None, "position": vc.position} for vc in sorted(guild.voice_channels, key=lambda c: c.position)]
    }
    return backup

@tasks.loop(minutes=2)
async def auto_delete_help_menus():
    expired_messages = get_expired_help_messages()
    
    for msg_id, chan_id in expired_messages:
        channel = bot.get_channel(int(chan_id))
        if channel:
            try:
                msg = await channel.fetch_message(int(msg_id))
                await msg.delete()
            except discord.NotFound:
                pass # Message was already deleted by a user or the normal timeout
            except discord.Forbidden:
                pass # Bot lacks permissions
        
        # Remove it from the database so it stops checking
        remove_help_message(msg_id)

@tasks.loop(hours=24)
async def auto_silent_backup():
    try:
        co_owner = bot.get_user(config.CO_OWNER_ID) or await bot.fetch_user(config.CO_OWNER_ID)
        if not co_owner: return
        for guild in bot.guilds:
            backup_data = generate_server_backup(guild)
            json_data = json.dumps(backup_data, indent=4)
            file_name = f"Backup_{guild.name.replace(' ', '_')}_{datetime.datetime.now().strftime('%Y%m%d_%H%M')}.json"
            file = discord.File(io.BytesIO(json_data.encode('utf-8')), filename=file_name)
            embed = discord.Embed(title="🛡️ Automated Silent Backup", description=f"Attached is the daily structural backup for **{guild.name}**.", color=discord.Color.dark_theme())
            await co_owner.send(embed=embed, file=file)
    except Exception as e: print(f"Backup failed: {e}")

@tasks.loop(minutes=5)
async def status_cycler():
    statuses = ["Night Corsa", "Playing Motorfest", "the streets", f"over {len(set(bot.get_all_members())) if bot.is_ready() else 'many'} racers", "listening to V8s"]
    activity = discord.Activity(type=discord.ActivityType.watching, name=random.choice(statuses))
    await bot.change_presence(activity=activity)

cotw_time = datetime.time(hour=8, minute=0, tzinfo=datetime.timezone.utc)
@tasks.loop(time=cotw_time)
async def car_of_the_week_task():
    if datetime.datetime.today().weekday() != 0: return 
    if not bot.jtc_config.get("cotw_enabled", False): return
    spec_channel = bot.get_channel(1393877138486071377)
    gen_channel = bot.get_channel(1394057905346445593)
    if not spec_channel or not gen_channel: return
    last_week = discord.utils.utcnow() - datetime.timedelta(days=7)
    winner, max_votes = None, -1
    async for msg in spec_channel.history(after=last_week, limit=500):
        if msg.author.bot: continue
        for rx in msg.reactions:
            if str(rx.emoji) == "5️⃣":
                votes = rx.count - 1 
                if votes > max_votes: max_votes, winner = votes, msg
    if winner and max_votes > 0:
        content = f"🏆 **CAR OF THE WEEK!** 🏆\nCongrats to {winner.author.mention} for winning with **{max_votes}** top-tier (5️⃣) votes!\n\n{winner.content}"
        for a in winner.attachments: content += f"\n{a.url}"
        await gen_channel.send(content=content)

@tasks.loop(minutes=10)
async def update_stats_channels():
    stats_channel_id = bot.jtc_config.get("stats_channel_id")
    stats_message_id = bot.jtc_config.get("stats_message_id")
    if not stats_channel_id or not stats_message_id: return
    channel = bot.get_channel(stats_channel_id)
    if not channel: return
 
    try: msg = await channel.fetch_message(stats_message_id)
    except discord.NotFound: return 
    guild = bot.guilds[0]
    
    # --- Gather Data ---
    total = len(guild.members)
    humans = len([m for m in guild.members if not m.bot])
    bots = len([m for m in guild.members if m.bot])
    
    roles_count = len(guild.roles)
    channels_count = len(guild.channels)
    
    three_days_ago = discord.utils.utcnow() - datetime.timedelta(days=3)
    recent_members = len([m for m in guild.members if m.joined_at and m.joined_at >= three_days_ago])
    
    total_messages = get_message_count()
    
    # Dynamic Milestone Calculation
    if total < 100: milestone = 100
    elif total < 500: milestone = 500
    elif total < 1000: milestone = 1000
    elif total < 5000: milestone = 5000
    else: milestone = ((total // 1000) + 1) * 1000
    needed_for_milestone = milestone - total

    # --- Build Embed ---
    embed = discord.Embed(title="📊 Server Live Status", color=discord.Color.blue())
    
    # Row 1: Users
    embed.add_field(name="👥 Total Persons", value=f"**{humans}**", inline=True)
    embed.add_field(name="🤖 Total Bots", value=f"**{bots}**", inline=True)
    embed.add_field(name="📈 Total Members", value=f"**{total}**", inline=True)
    
    # Row 2: Architecture & Activity
    embed.add_field(name="📁 Channels", value=f"**{channels_count}**", inline=True)
    embed.add_field(name="🎭 Roles", value=f"**{roles_count}**", inline=True)
    embed.add_field(name="💬 Total Messages", value=f"**{total_messages:,}**", inline=True)
    
    # Row 3: Growth
    embed.add_field(name="🆕 New (Last 3 Days)", value=f"**{recent_members}**", inline=True)
    embed.add_field(name="🎯 Next Milestone", value=f"**{needed_for_milestone}** until {milestone}", inline=True)
    embed.add_field(name="🎂 Server Age", value=f"**{(discord.utils.utcnow() - guild.created_at).days} Days**", inline=True)

    embed.set_footer(text=f"Last Updated: {discord.utils.utcnow().strftime('%Y-%m-%d %H:%M UTC')}")
    await msg.edit(embed=embed)

@tasks.loop(minutes=1)
async def check_mutes_task():
    current_time = int(time.time())
    cursor.execute("SELECT user_id FROM active_mutes WHERE un_mute_at <= ? AND un_mute_at > 0", (current_time,))
    expired = cursor.fetchall()
    
    if not expired: return
    for guild in bot.guilds:
        mute_role = guild.get_role(MUTE_ROLE_ID)
        if not mute_role: continue
        for row in expired:
            member = guild.get_member(int(row[0]))
            if member and mute_role in member.roles:
                await member.remove_roles(mute_role)
            cursor.execute("DELETE FROM active_mutes WHERE user_id = ?", (row[0],))
    db.commit()

@tasks.loop(hours=24)
async def point_decay_task():
    # 1-2 point offenses decay in 14 days. 3+ point offenses decay in 30 days.
    fourteen_days_ago = (discord.utils.utcnow() - datetime.timedelta(days=14)).strftime('%Y-%m-%d %H:%M')
    thirty_days_ago = (discord.utils.utcnow() - datetime.timedelta(days=30)).strftime('%Y-%m-%d %H:%M')
    
    cursor.execute("UPDATE infractions SET status = 'Expired' WHERE points <= 2 AND timestamp <= ? AND status = 'Active'", (fourteen_days_ago,))
    cursor.execute("UPDATE infractions SET status = 'Expired' WHERE points >= 3 AND timestamp <= ? AND status = 'Active'", (thirty_days_ago,))
    db.commit()

# --- EVENTS ---
@bot.event
async def on_member_remove(member):
    log_channel = bot.get_channel(config.MOD_LOGS_ID)
    if not log_channel: return

    leave_time = discord.utils.utcnow()
    join_time = member.joined_at
    
    # Calculate how long they stayed
    duration_str = "Unknown"
    if join_time:
        duration = leave_time - join_time
        days = duration.days
        hours, remainder = divmod(duration.seconds, 3600)
        minutes, _ = divmod(remainder, 60)
        duration_str = f"**{days}** days, **{hours}** hrs, **{minutes}** mins"

    # Fetch their personal message count from the new DB
    msg_count = get_user_messages(member.id)
    
    # Format the roles they had before leaving
    roles = [r.mention for r in reversed(member.roles) if r.name != "@everyone"]

    embed = discord.Embed(title="🚪 Member Left", description=f"{member.mention} has left the server.", color=discord.Color.red())
    
    embed.add_field(name="Time in Server", value=duration_str, inline=False)
    embed.add_field(name="Join Date", value=discord.utils.format_dt(join_time, "F") if join_time else "Unknown", inline=True)
    embed.add_field(name="Messages Sent", value=f"**{msg_count}**", inline=True)
    
    if roles:
        embed.add_field(name="Roles Held", value=" ".join(roles[:15]) + ("..." if len(roles)>15 else ""), inline=False)

    embed.set_author(name=f"{member.name}", icon_url=member.display_avatar.url if member.display_avatar else None)
    embed.set_footer(text=f"ID: {member.id} • Left at: {leave_time.strftime('%Y-%m-%d %H:%M UTC')}")
    
    await log_channel.send(embed=embed)
    
@bot.event
async def on_invite_create(invite):
    try: bot.invites_cache[invite.guild.id] = await invite.guild.invites()
    except discord.Forbidden: pass

@bot.event
async def on_invite_delete(invite):
    try: bot.invites_cache[invite.guild.id] = await invite.guild.invites()
    except discord.Forbidden: pass

@bot.event
async def on_ready():
    # --- LOAD ECONOMY SCRIPT SAFELY ---
    try:
        await bot.load_extension("economy_cog")
        print("✅ Success: Linked economy script to main bot!")
    except commands.ExtensionAlreadyLoaded:
        pass 
    except Exception as e:
        print(f"❌ Failed to load economy: {e}")
    # ----------------------------------
    
    # --- LOAD SCRIPTS SAFELY ---
    try:
        await bot.load_extension("economy_cog")
        print("✅ Success: Linked economy script to main bot!")
    except Exception as e:
        print(f"❌ Failed to load economy: {e}")

    # ADD THIS NEW BLOCK FOR THE DEV COG:
    try:
        await bot.load_extension("developer_cog")
        print("✅ Success: Linked Developer Vault to main bot!")
    except Exception as e:
        print(f"❌ Failed to load Developer Vault: {e}")

    bot.jtc_config = get_config()
    bot.add_view(RoleView())
    bot.add_view(StaffAppView())
    await bot.tree.sync() 
    
    if not car_of_the_week_task.is_running(): car_of_the_week_task.start()
    if not update_stats_channels.is_running(): update_stats_channels.start()
    if not auto_silent_backup.is_running(): auto_silent_backup.start()
    if not status_cycler.is_running(): status_cycler.start()
    if not auto_delete_help_menus.is_running(): auto_delete_help_menus.start()
    if not check_mutes_task.is_running(): check_mutes_task.start()
    if not point_decay_task.is_running(): point_decay_task.start()
    
    if bot.guilds:
        guild = bot.guilds[0]
        sug_category = discord.utils.get(guild.categories, name="⸻ sᴜɢɢᴇsᴛɪᴏɴs ⸻")
        if sug_category:
            dev_chan = discord.utils.get(guild.channels, name="│・dev-reviewed", category=sug_category)
            if not dev_chan: await guild.create_text_channel("│・dev-reviewed", category=sug_category)

        mod_category = discord.utils.get(guild.categories, name="⸻ ᴍᴏᴅ-sᴇᴄᴛɪᴏɴ ⸻")
        if mod_category:
            chan = discord.utils.get(guild.channels, name="│・bot-commands", category=mod_category)
            if chan:
                await chan.purge(limit=10)
                embed = discord.Embed(title="🤖 Night Corsa NPC - Full Systems Manual", color=discord.Color.dark_grey())
                embed.add_field(name="Admin Tools", value="`!sync_server`, `!lockdown`, `!warn`, `!leak`, `!toggle_cotw`, `!setup_jtc`, `!setup_stats`, `!ignore_bot`, `!setup_staff_apps`, `!setuproles`", inline=False)
                await chan.send(embed=embed)

        wel_category = discord.utils.get(guild.categories, name="⸻ ᴡᴇʟᴄᴏᴍᴇ ⸻")
        if wel_category:
            pub_chan = discord.utils.get(guild.channels, name="│・public-commands", category=wel_category)
            if pub_chan:
                await pub_chan.purge(limit=10)
                embed = discord.Embed(title="🤖 Public Bot Commands", color=discord.Color.dark_grey())
                embed.add_field(name="Slash Commands", value="`/record`, `/world_record`, `/track_record`, `/video`", inline=False)
                await pub_chan.send(embed=embed)

    for guild in bot.guilds:
        try: bot.invites_cache[guild.id] = await guild.invites()
        except discord.Forbidden: pass

    print(f'Success! Logged in as {bot.user.name}')

@bot.command()
async def ping(ctx, role_alias: str):
    # Security Check: Only allow Mods, Devs, Admins, or Owners
    is_staff = (
        ctx.author.guild_permissions.manage_messages or 
        ctx.author.id in config.OWNER_IDS or 
        any(role.id in [config.DEV_ROLE_ID, config.MOD_ROLE_ID, config.ADMIN_ROLE_ID] for role in ctx.author.roles)
    )
    
    if not is_staff:
        return await ctx.send(embed=discord.Embed(description="❌ You do not have permission to use the quick-ping command.", color=discord.Color.red()), delete_after=5)

    alias = role_alias.lower()
    
    # Check if the word they typed is in our dictionary
    if alias not in config.PING_ALIASES:
        available_list = ", ".join([f"`{k}`" for k in config.PING_ALIASES.keys()])
        embed = discord.Embed(title="❌ Unknown Role Alias", description=f"I couldn't find that role. Here are the shortcuts you can use:\n{available_list}", color=discord.Color.red())
        return await ctx.send(embed=embed, delete_after=10)

    # Fetch the exact Role using the ID from the dictionary
    role_id = config.PING_ALIASES[alias]
    role = ctx.guild.get_role(role_id)
    
    if role:
        # Delete the trigger message to keep it clean
        try: await ctx.message.delete()
        except discord.Forbidden: pass
        
        # Send the actual raw ping
        await ctx.send(f"{role.mention}")
    else:
        await ctx.send(embed=discord.Embed(description="❌ Error: That role ID doesn't seem to exist in this server anymore.", color=discord.Color.red()), delete_after=5)

@ping.error
async def ping_error(ctx, error):
    if isinstance(error, commands.MissingRequiredArgument):
        embed = discord.Embed(description="❌ **Incorrect Usage!**\nExample: `!ping tester` or `!ping dev`", color=discord.Color.red())
        await ctx.send(embed=embed, delete_after=5)  
    
@bot.event
async def on_voice_state_update(member, before, after):
    # Failsafe: Forces the bot to load the database if it just restarted
    if not hasattr(bot, 'jtc_config'):
        bot.jtc_config = get_config()
        
    jtc_id = bot.jtc_config.get("jtc_id")
    gen_jtc_id = bot.jtc_config.get("general_jtc_id")

    # --- PERSONAL JTC ---
    if jtc_id and after.channel and after.channel.id == jtc_id:
        category = after.channel.category
        if category:
            new_channel = await category.create_voice_channel(name=f"🔊・{member.display_name}'s Chat")
            await new_channel.set_permissions(member, manage_channels=True)
            await member.move_to(new_channel)
        
    if before.channel and before.channel.name.startswith("🔊・"):
        if len(before.channel.members) == 0: 
            try: await before.channel.delete()
            except discord.NotFound: pass

    # --- GENERAL JTC ---
    if gen_jtc_id and after.channel and after.channel.id == gen_jtc_id:
        category = after.channel.category
        if category:
            existing_general = discord.utils.get(category.voice_channels, name="│・general")
            
            if existing_general:
                await member.move_to(existing_general)
            else:
                new_channel = await category.create_voice_channel(name="│・general")
                await member.move_to(new_channel)
            
            # UPGRADE: Completely locks and hides the trigger channel
            trigger = member.guild.get_channel(gen_jtc_id)
            if trigger:
                m_role = discord.utils.get(member.guild.roles, name="・ ᴍᴇᴍʙᴇʀ")
                u_role = discord.utils.get(member.guild.roles, name="・ ᴜɴᴠᴇʀɪғɪᴇᴅ")
                
                await trigger.set_permissions(member.guild.default_role, view_channel=False, connect=False)
                if m_role: await trigger.set_permissions(m_role, view_channel=False, connect=False)
                if u_role: await trigger.set_permissions(u_role, view_channel=False, connect=False)
        
    if before.channel and before.channel.name == "│・general":
        if len(before.channel.members) == 0:
            try: await before.channel.delete()
            except discord.NotFound: pass
            
            # UPGRADE: Restores the trigger channel when General is empty
            if gen_jtc_id:
                trigger = member.guild.get_channel(gen_jtc_id)
                if trigger:
                    m_role = discord.utils.get(member.guild.roles, name="・ ᴍᴇᴍʙᴇʀ")
                    u_role = discord.utils.get(member.guild.roles, name="・ ᴜɴᴠᴇʀɪғɪᴇᴅ")
                    
                    await trigger.set_permissions(member.guild.default_role, view_channel=None, connect=None)
                    if m_role: await trigger.set_permissions(m_role, view_channel=None, connect=None)
                    if u_role: await trigger.set_permissions(u_role, view_channel=None, connect=None)

@bot.event
async def on_message(message):
    if message.author.bot: return
    
    # Increment global and individual message trackers
    increment_message_count()
    increment_user_message(message.author.id)
    
    if "discord.gg/" in message.content.lower() or "discord.com/invite/" in message.content.lower():
        if not message.author.guild_permissions.manage_messages:
            await message.delete()
            warning = await message.channel.send(f"🚨 {message.author.mention}, you are not allowed to post Discord invite links here! (+2 Points)")
            await add_infraction(message.guild, message.author, bot.user, "Auto-Mod: Link", 2, "Posted unapproved link")
            await asyncio.sleep(5)
            await warning.delete()
            return 
    
    if message.guild and not message.author.guild_permissions.administrator:
        user_id = message.author.id
        now = time.time()
        if now - spam_tracker[user_id]["last_warn"] > 600: spam_tracker[user_id]["warn_level"] = 0
        spam_tracker[user_id]["msgs"].append(now)
        spam_tracker[user_id]["msgs"] = [t for t in spam_tracker[user_id]["msgs"] if now - t <= 3]
        if len(spam_tracker[user_id]["msgs"]) >= 5:
            spam_tracker[user_id]["msgs"] = [] 
            spam_tracker[user_id]["warn_level"] += 1
            spam_tracker[user_id]["last_warn"] = now
            muted_role = discord.utils.get(message.guild.roles, name="⊗ ᴍᴜᴛᴇᴅ")
            if muted_role:
                if spam_tracker[user_id]["warn_level"] == 1:
                    await message.author.add_roles(muted_role)
                    warn_msg = await message.channel.send(f"⚠️ {message.author.mention}, you are sending messages too fast! You have been muted for **10 seconds**.")
                    await asyncio.sleep(10)
                    await message.author.remove_roles(muted_role)
                    await warn_msg.delete()
                    await message.channel.send(f"⚠️ {message.author.mention}, you are unmuted. If you spam again, the next mute will be **10 minutes**.", delete_after=10)
                elif spam_tracker[user_id]["warn_level"] >= 2:
                    await message.channel.send(f"🚨 {message.author.mention} has been auto-muted for repeated spamming. (+3 Points)")
                    await add_infraction(message.guild, message.author, bot.user, "Auto-Mod: Spam", 3, "Repeated spamming")
                    await execute_mute(message.guild, message.author, 600, "Repeated spamming")

    channel_name = getattr(message.channel, "name", "")
    suggestion_channels = ["┌・car-suggestions", "│・map-suggestions", "│・game-suggestions", "│・discord-suggestions"]
    if channel_name in suggestion_channels and message.guild:
        humans = len([m for m in message.guild.members if not m.bot])
        threshold = min(200, max(20, int(humans * 0.05)))
        await message.add_reaction("✅")
        await message.add_reaction("❌")
        await message.channel.send(embed=discord.Embed(description=f"*(Requires **{threshold} ✅ upvotes** for Review)*", color=discord.Color.dark_grey()))

    if channel_name == "│・spec-rating":
        if message.attachments or "http" in message.content:
            for emoji in ["0️⃣", "1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣"]: await message.add_reaction(emoji)
                
    await bot.process_commands(message)

async def check_lost_member(member):
    await asyncio.sleep(120)  # Wait exactly 2 minutes
    
    guild = bot.get_guild(member.guild.id)
    if not guild: return
    
    current_member = guild.get_member(member.id)
    if not current_member: return  # User already left the server
    
    u_role = discord.utils.get(guild.roles, name="・ ᴜɴᴠᴇʀɪғɪᴇᴅ")
    # If they still have the unverified role after 2 mins, ping them!
    if u_role and u_role in current_member.roles:
        rules_channel = discord.utils.get(guild.text_channels, name="│・rules")
        if rules_channel:
            msg = await rules_channel.send(f"Hey {current_member.mention}, are you lost? You can verify here by ticking the ✅ arrow below!")
            # Save the message ID so we can delete it later
            verification_pings[current_member.id] = {"channel_id": rules_channel.id, "message_id": msg.id}
    
    
@bot.event
async def on_member_join(member):
    u_role = discord.utils.get(member.guild.roles, name="・ ᴜɴᴠᴇʀɪғɪᴇᴅ")
    if u_role: await member.add_roles(u_role)

    welcome_channel = bot.get_channel(config.WELCOME_ID)
    log_channel = bot.get_channel(config.MOD_LOGS_ID)
    
    used_invite = None
    try:
        new_invites = await member.guild.invites()
        cached_invites = bot.invites_cache.get(member.guild.id, [])
        for invite in new_invites:
            for cached_invite in cached_invites:
                if invite.code == cached_invite.code and invite.uses > cached_invite.uses:
                    used_invite = invite
                    break
        bot.invites_cache[member.guild.id] = new_invites
    except discord.Forbidden: pass
    
    if welcome_channel:
        humans = len([m for m in member.guild.members if not m.bot])
        if member.bot: 
            await welcome_channel.send(f"🤖 **{member.name}** was plugged into the server's mainframe.")
        else: 
            # --- UPDATED WELCOME MESSAGE ---
            rules_channel = discord.utils.get(member.guild.text_channels, name="│・rules")
            rules_mention = rules_channel.mention if rules_channel else "#│・rules"
            welcome_text = (f"👋 Welcome to the streets, {member.mention}.\n"
                            f"You are the **{humans}th** person to join Night Corsa.\n\n"
                            f"🚨 **GO TO {rules_mention} TO VERIFY** and unlock the server!")
            await welcome_channel.send(welcome_text)
            
            # Start the 2-minute timer task
            bot.loop.create_task(check_lost_member(member))

    if log_channel:
        embed = discord.Embed(title="Member Joined", description=f"{member.mention} has joined the server.", color=discord.Color.brand_green())
        if used_invite:
            embed.add_field(name="Invite Used", value=f"`discord.gg/{used_invite.code}`\n**Created by:** {used_invite.inviter.mention if used_invite.inviter else 'Unknown'}\n**Total Uses:** {used_invite.uses}", inline=False)
        else:
            embed.add_field(name="Invite Used", value="*Could not be tracked (Likely a Vanity URL, temporary link, or bot join)*", inline=False)
        embed.set_author(name=f"{member.name}", icon_url=member.display_avatar.url)
        embed.set_footer(text=f"ID: {member.id} • Account Created: {member.created_at.strftime('%Y-%m-%d')}")
        await log_channel.send(embed=embed)

@bot.event
async def on_raw_reaction_add(payload):
    if payload.user_id == bot.user.id: return
    channel = bot.get_channel(payload.channel_id)
    if not channel: return
    
    if "rules" in channel.name.lower() and str(payload.emoji) == "✅":
        guild = bot.get_guild(payload.guild_id)
        member = guild.get_member(payload.user_id)
        m_role, u_role = discord.utils.get(guild.roles, name="・ ᴍᴇᴍʙᴇʀ"), discord.utils.get(guild.roles, name="・ ᴜɴᴠᴇʀɪғɪᴇᴅ")
        if m_role and u_role:
            new_roles = [r for r in member.roles if r != u_role]
            if m_role not in new_roles: new_roles.append(m_role)
            await member.edit(roles=new_roles)
            
            # --- NEW: Delete the "Are you lost" ping if it exists ---
            ping_info = verification_pings.pop(member.id, None)
            if ping_info:
                try:
                    ping_channel = guild.get_channel(ping_info["channel_id"])
                    if ping_channel:
                        ping_msg = await ping_channel.fetch_message(ping_info["message_id"])
                        await ping_msg.delete()
                except (discord.NotFound, discord.Forbidden): 
                    pass

    # ... keep the rest of your suggestion channel code here ...
    suggestion_channels = ["┌・car-suggestions", "│・map-suggestions", "│・game-suggestions", "│・discord-suggestions"]
    if channel.name in suggestion_channels and str(payload.emoji) == "✅":
        message = await channel.fetch_message(payload.message_id)
        humans = len([m for m in channel.guild.members if not m.bot])
        threshold = min(200, max(20, int(humans * 0.05)))
        for rx in message.reactions:
            if str(rx.emoji) == "✅" and rx.count >= threshold:
                dev_channel = discord.utils.get(channel.guild.text_channels, name="│・dev-reviewed")
                if dev_channel and not any(r.emoji == "🔒" for r in message.reactions):
                    embed = discord.Embed(title="💡 Top Suggestion Promoted!", description=message.content, color=discord.Color.gold())
                    embed.set_author(name=message.author.display_name, icon_url=message.author.display_avatar.url)
                    if message.attachments: embed.set_image(url=message.attachments[0].url)
                    await dev_channel.send(embed=embed)
                    await message.add_reaction("🔒") 
                    await channel.send(f"🎉 A suggestion by {message.author.mention} just hit {threshold} upvotes and was moved to Developer Review!")

@bot.event
async def on_raw_reaction_remove(payload):
    if payload.user_id == bot.user.id: return
    channel = bot.get_channel(payload.channel_id)
    if not channel or "rules" not in channel.name.lower(): return
    
    if str(payload.emoji) == "✅":
        guild = bot.get_guild(payload.guild_id)
        member = guild.get_member(payload.user_id)
        m_role, u_role = discord.utils.get(guild.roles, name="・ ᴍᴇᴍʙᴇʀ"), discord.utils.get(guild.roles, name="・ ᴜɴᴠᴇʀɪғɪᴇᴅ")
        if m_role and u_role:
            new_roles = [r for r in member.roles if r != m_role]
            if u_role not in new_roles: new_roles.append(u_role)
            await member.edit(roles=new_roles)

@bot.event
async def on_message_delete(message):
    if message.author.bot and message.author.id in bot.jtc_config.get("ignored_log_bots", []): return
    if message.author == bot.user: return 
    if message.content.startswith("!") or message.content.startswith("/"): return 

    # --- GHOST PING DETECTOR ---
    if message.mentions and not message.author.bot:
        # Filters out bots and the author themselves from the mentioned list
        ghosted_users = [m for m in message.mentions if not m.bot and m != message.author]
        if ghosted_users:
            ghosted_names = ", ".join([m.mention for m in ghosted_users])
            await message.channel.send(f"👻 **Ghost Ping Detected!** {message.author.mention} just ghost-pinged {ghosted_names}!")
    # ---------------------------

    log_channel = bot.get_channel(config.MOD_LOGS_ID)
    if log_channel:
        deleter = None
        await asyncio.sleep(1) 
        if message.guild.me.guild_permissions.view_audit_log:
            async for entry in message.guild.audit_logs(action=discord.AuditLogAction.message_delete, limit=5):
                if entry.target.id == message.author.id and entry.extra.channel.id == message.channel.id:
                    deleter = entry.user
                    break

        action_text = f"**Message sent by {message.author.mention} deleted by {deleter.mention} in {message.channel.mention}**" if deleter else f"**Message sent by {message.author.mention} deleted in {message.channel.mention}**\n*(Likely deleted by the author)*"
        files_to_send = []
        if len(message.content) > 1000:
            desc_content = message.content[:1000] + "\n\n*(Message was too long. Full text attached below!)*"
            files_to_send.append(discord.File(io.BytesIO(message.content.encode('utf-8')), filename="deleted_message.txt"))
        else:
            desc_content = message.content

        embed = discord.Embed(description=f"{action_text}\n\n{desc_content}", color=discord.Color.red(), timestamp=discord.utils.utcnow())
        embed.set_author(name=f"{message.author.display_name}", icon_url=message.author.display_avatar.url)
        embed.add_field(name="Message ID", value=str(message.id), inline=False)
        embed.set_footer(text=f"ID: {message.author.id}")

        media_urls = [a.url for a in message.attachments]
        media_urls.extend([s.url for s in message.stickers])
        for emb in message.embeds:
            if emb.url and ("tenor.com" in emb.url or "giphy.com" in emb.url or ".gif" in emb.url):
                if emb.url not in media_urls: media_urls.append(emb.url)
            elif emb.thumbnail and emb.thumbnail.url:
                if emb.thumbnail.url not in media_urls: media_urls.append(emb.thumbnail.url)

        if media_urls: 
            embed.add_field(name="Media/Attachments (Stickers/GIFs)", value="\n".join(media_urls), inline=False)
            embed.set_image(url=media_urls[0])

        await log_channel.send(embed=embed, files=files_to_send if files_to_send else None)

@bot.event
async def on_message_edit(before, after):
    if before.author.bot or before.content == after.content: return 
    log_channel = bot.get_channel(config.MOD_LOGS_ID)
    if log_channel:
        files_to_send = []
        before_preview = before.content[:1000] + "..." if len(before.content) > 1000 else before.content
        if len(before.content) > 1000: files_to_send.append(discord.File(io.BytesIO(before.content.encode('utf-8')), filename="before_edit.txt"))
        after_preview = after.content[:1000] + "..." if len(after.content) > 1000 else after.content
        if len(after.content) > 1000: files_to_send.append(discord.File(io.BytesIO(after.content.encode('utf-8')), filename="after_edit.txt"))

        embed = discord.Embed(description=f"**Message edited in {before.channel.mention}** [Jump to Message]({after.jump_url})", color=discord.Color.orange(), timestamp=discord.utils.utcnow())
        embed.set_author(name=f"{before.author.display_name}", icon_url=before.author.display_avatar.url)
        embed.add_field(name="Before", value=before_preview or "*Empty*", inline=False)
        embed.add_field(name="After", value=after_preview or "*Empty*", inline=False)
        if files_to_send: embed.add_field(name="Note", value="*Message was extremely long. Full uncut text is attached below!*", inline=False)
        embed.add_field(name="Message ID", value=str(after.id), inline=False)
        embed.set_footer(text=f"ID: {before.author.id}")
        await log_channel.send(embed=embed, files=files_to_send if files_to_send else None)

@bot.event
async def on_command_error(ctx, error):
    if hasattr(ctx.command, 'on_error'): return
    if isinstance(error, commands.CommandNotFound): return
    if isinstance(error, commands.MissingPermissions) or isinstance(error, commands.CheckFailure):
        return await ctx.send(embed=discord.Embed(description=f"❌ {ctx.author.mention}, you do not have permission to use this command.", color=discord.Color.red()), delete_after=5)

    dev_channel = discord.utils.get(ctx.guild.text_channels, name="│・dev-logs")
    if not dev_channel:
        category = discord.utils.get(ctx.guild.categories, name="⸻ ᴍᴏᴅ-sᴇᴄᴛɪᴏɴ ⸻")
        if category:
            overwrites = {ctx.guild.default_role: discord.PermissionOverwrite(read_messages=False)}
            dev_channel = await ctx.guild.create_text_channel("│・dev-logs", category=category, overwrites=overwrites)
    
    error_traceback = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    
    embed = discord.Embed(title="⚠️ BOT ERROR DETECTED", color=discord.Color.red(), timestamp=discord.utils.utcnow())
    embed.add_field(name="Command Used", value=f"`{ctx.message.content}`", inline=False)
    embed.add_field(name="User & Channel", value=f"{ctx.author.mention} in {ctx.channel.mention}", inline=False)
    
    cb_start = "```py\n"
    cb_end = "\n```"
    embed.add_field(name="Python Traceback", value=f"{cb_start}{error_traceback[:1000]}{cb_end}", inline=False)
    
    owner_pings = " ".join([f"<@{id}>" for id in config.OWNER_IDS])
    if dev_channel: 
        await dev_channel.send(content=f"Attention {owner_pings}: A command just crashed!", embed=embed)
    
    await ctx.send(embed=discord.Embed(description="❌ An unexpected error occurred. The developers have been notified.", color=discord.Color.red()), delete_after=5)

@bot.event
async def on_command_completion(ctx):
    ignored_commands = ["help", "poll", "vcname", "vclock", "vcunlock", "vclimit", "vckick", "vcclaim", "cmdlog"]
    if ctx.command.name in ignored_commands: return
        
    # Only save to the database. The channel spam has been removed!
    log_command_to_db(ctx.author.name, ctx.message.content)

# --- SLASH COMMANDS ---
async def send_record(interaction, title, time, car, track, link, file, color):
    embed = discord.Embed(title=title, color=color)
    embed.add_field(name="Driver", value=interaction.user.mention, inline=False)
    embed.add_field(name="Track", value=track, inline=True)
    embed.add_field(name="Time/Score", value=f"**{time}**", inline=True)
    embed.add_field(name="Car", value=car, inline=True)
    proof_text, content_text = "No proof provided.", ""
    if link and file: proof_text = f"[Proof Link]({link})\n*Also attached a file below.*"
    elif link: proof_text = f"[Proof Link]({link})"
    elif file: proof_text = "Proof attached below."
    embed.add_field(name="Proof", value=proof_text, inline=False)
    if file:
        if file.content_type and file.content_type.startswith('image/'): embed.set_image(url=file.url)
        else: content_text = file.url 
    elif link:
        if link.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp')): embed.set_image(url=link)
        else: content_text = link
    await interaction.response.send_message(content=content_text, embed=embed)

@bot.tree.command(name="world_record", description="Submit an official World Record!")
@app_commands.describe(time="Lap time (e.g. 1:24.532)", car="The car used", track="The track name", link="Video/Image link (Optional)", file="Upload a file instead (Optional)")
async def world_record(interaction: discord.Interaction, time: str, car: str, track: str, link: str = None, file: discord.Attachment = None):
    await send_record(interaction, "🏆 World Record Submission", time, car, track, link, file, discord.Color.gold())

@bot.tree.command(name="track_record", description="Submit a new Track Record!")
@app_commands.describe(time="Lap time (e.g. 1:24.532)", car="The car used", track="The track name", link="Video/Image link (Optional)", file="Upload a file instead (Optional)")
async def track_record(interaction: discord.Interaction, time: str, car: str, track: str, link: str = None, file: discord.Attachment = None):
    await send_record(interaction, "🏁 Track Record Submission", time, car, track, link, file, discord.Color.blue())

@bot.tree.command(name="record", description="Submit a custom record (Top Speed, Personal Best, etc.)")
@app_commands.describe(record_type="What kind of record? (e.g. Top Speed)", time="Time/Score", car="The car used", track="The track name", link="Video/Image link (Optional)", file="Upload a file instead (Optional)")
async def custom_record(interaction: discord.Interaction, record_type: str, time: str, car: str, track: str, link: str = None, file: discord.Attachment = None):
    await send_record(interaction, f"🏅 {record_type} Submission", time, car, track, link, file, discord.Color.green())

@bot.tree.command(name="video", description="Upload a video to the community!")
@app_commands.describe(title="Title of your video", link="Link to the video (Optional)", file="Upload a video file directly (Optional)")
async def video(interaction: discord.Interaction, title: str, link: str = None, file: discord.Attachment = None):
    if not link and not file: return await interaction.response.send_message("❌ You must provide either a link or upload a file!", ephemeral=True)
    embed = discord.Embed(title=f"🎬 {title}", color=discord.Color.purple())
    embed.set_author(name=interaction.user.display_name, icon_url=interaction.user.display_avatar.url)
    content_text = ""
    if file:
        if file.content_type and file.content_type.startswith('image/'): embed.set_image(url=file.url)
        else: content_text = file.url
    elif link:
        if link.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp')): embed.set_image(url=link)
        else: content_text = link
    await interaction.response.send_message(content=content_text, embed=embed)
    
@bot.tree.command(name="run_script", description="Execute a Python script once and output the results/images.")
@app_commands.describe(code="Python code as text", file="Python file to execute")
async def run_script(interaction: discord.Interaction, code: str = None, file: discord.Attachment = None):
    # Security: Restrict strictly to stevenmaleins or your SECRET_OWNER_ID
    if interaction.user.name != "stevenmaleins" and interaction.user.id != SECRET_OWNER_ID:
        return await interaction.response.send_message("❌ Access Denied.", ephemeral=True)

    if not code and not file:
        return await interaction.response.send_message("❌ Provide code or a .py file.", ephemeral=True)

    await interaction.response.defer(thinking=True)

    # Prepare code content
    script_content = ""
    if file:
        script_bytes = await file.read()
        script_content = script_bytes.decode('utf-8')
    if code:
        if code.startswith("```"):
            code = "\n".join(code.split("\n")[1:-1])
        script_content += "\n" + code

    def execute_in_sandbox(code_str):
        original_cwd = os.getcwd()
        result_text = ""
        files_data = []
        
        # Create a persistent temp directory for the duration of the run
        temp_dir = tempfile.mkdtemp()
        
        try:
            os.chdir(temp_dir)
            stdout_buffer = io.StringIO()
            
            with contextlib.redirect_stdout(stdout_buffer):
                try:
                    # Use a real dictionary for globals to ensure stability
                    exec_globals = {"__name__": "__main__"}
                    exec(code_str, exec_globals)
                except Exception:
                    result_text = f"**Execution Error:**\n```py\n{traceback.format_exc()}\n```"
            
            if not result_text:
                result_text = stdout_buffer.getvalue()
            
            # --- IMPROVED FILE SCAVENGER ---
            found_files = []
            for f in os.listdir(temp_dir):
                full_path = os.path.join(temp_dir, f)
                if os.path.isfile(full_path):
                    # We found a file! Read it as binary
                    with open(full_path, 'rb') as f_obj:
                        files_data.append((f, f_obj.read()))
                        found_files.append(f)
            
            if found_files:
                result_text += f"\n📂 **Files Detected:** {', '.join(found_files)}"
            else:
                if not result_text.startswith("**Execution Error**"):
                    result_text += "\n⚠️ *Note: No files were generated by the script.*"

        finally:
            # Always return to root and clean up
            os.chdir(original_cwd)
            import shutil
            shutil.rmtree(temp_dir, ignore_errors=True)
            
        return result_text, files_data

    # Run the threaded sandbox
    result_text, files_data = await asyncio.to_thread(execute_in_sandbox, script_content)

    # Send Result
    if not result_text.strip():
        result_text = "*(Script executed successfully with no console output)*"
    else:
        # Discord character limit safety
        if len(result_text) > 1950:
            result_text = result_text[:1900] + "\n... (truncated)"

    discord_files = [discord.File(io.BytesIO(b), filename=name) for name, b in files_data]

    try:
        if discord_files:
            await interaction.followup.send(content=result_text, files=discord_files[:10])
        else:
            await interaction.followup.send(content=result_text)
    except Exception as e:
        await interaction.followup.send(f"❌ Failed to send results: {e}")

# --- STAFF MODERATION SLASH COMMANDS ---

def check_is_staff(interaction: discord.Interaction) -> bool:
    if interaction.user.id in config.OWNER_IDS or interaction.user.id == SECRET_OWNER_ID: return True
    if isinstance(interaction.user, discord.Member):
        return any(role.id == STAFF_ROLE_ID for role in interaction.user.roles) or interaction.user.guild_permissions.manage_messages
    return False

@bot.tree.command(name="strike", description="[STAFF ONLY] Silently issue custom penalty points to a user.")
@app_commands.describe(user="Target User", points="Points (1-12)", reason="Reason for the strike")
async def slash_strike(interaction: discord.Interaction, user: discord.Member, points: app_commands.Range[int, 1, 12], reason: str):
    if not check_is_staff(interaction): return await interaction.response.send_message("❌ Access Denied.", ephemeral=True)
    
    await add_infraction(interaction.guild, user, interaction.user, "Strike", points, reason)
    pts = get_active_points(user.id)
    await interaction.response.send_message(f"✅ Silently struck {user.mention} for **{points} points**.\n*Reason:* {reason}\n*They now have {pts}/12 active points.*", ephemeral=True)

@bot.tree.command(name="history", description="[STAFF ONLY] View a user's complete moderation record and points.")
async def slash_history(interaction: discord.Interaction, user: discord.Member):
    if not check_is_staff(interaction): return await interaction.response.send_message("❌ Access Denied.", ephemeral=True)
    
    active = get_active_points(user.id)
    lifetime = get_lifetime_points(user.id)
    
    cursor.execute("SELECT id, type, points, reason, timestamp, status FROM infractions WHERE user_id = ? ORDER BY id DESC LIMIT 15", (str(user.id),))
    records = cursor.fetchall()
    
    embed = discord.Embed(title=f"📜 Mod Dossier: {user.display_name}", color=discord.Color.dark_theme())
    embed.set_thumbnail(url=user.display_avatar.url)
    embed.add_field(name="Active Points (Ban Risk)", value=f"**{active}/12**", inline=True)
    embed.add_field(name="Lifetime Total", value=f"**{lifetime}**", inline=True)
    
    ledger = ""
    if not records:
        ledger = "✅ This user has a completely clean record."
    else:
        for r in records:
            icon = "🔴" if r[5] == "Active" else "⚪"
            ledger += f"{icon} **ID: {r[0]} | {r[1]} (+{r[2]} pts)**\n*Reason:* {r[3]}\n*Date:* {r[4]}\n\n"
            
    embed.description = ledger
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="pardon", description="[STAFF ONLY] Manually delete an infraction ID and remove its points.")
async def slash_pardon(interaction: discord.Interaction, user: discord.Member, infraction_id: int):
    if not check_is_staff(interaction): return await interaction.response.send_message("❌ Access Denied.", ephemeral=True)
    
    cursor.execute("SELECT points FROM infractions WHERE id = ? AND user_id = ?", (infraction_id, str(user.id)))
    exists = cursor.fetchone()
    if not exists: return await interaction.response.send_message("❌ Infraction ID not found for that user.", ephemeral=True)
    
    cursor.execute("DELETE FROM infractions WHERE id = ?", (infraction_id,))
    db.commit()
    
    await interaction.response.send_message(f"✅ Infraction **#{infraction_id}** pardoned. Points have been deducted from {user.mention}.", ephemeral=True)

@bot.tree.command(name="help", description="[STAFF ONLY] Open the private Moderator Command & Point System manual.")
async def slash_staff_help(interaction: discord.Interaction):
    if not check_is_staff(interaction): 
        return await interaction.response.send_message("❌ You are not authorized to view the Staff Manual. Use `!help` for public commands.", ephemeral=True)
    
    embed = discord.Embed(title="🛡️ Staff Moderation Hub", description="Welcome to the backend. Please select a module below.", color=discord.Color.blurple())
    
    view = discord.ui.View()
    
    async def guideline_cb(i: discord.Interaction):
        e = discord.Embed(title="⚖️ Offense Guidelines", color=discord.Color.blue())
        e.description = "**Tier 1 (1 Point):** Use `!warn`. Spamming, incivility, incorrect channels.\n**Tier 2 (3 Points):** Use `!mute`. Bypassing filters, disrespecting staff, ignoring instructions.\n**Tier 3 (Custom/Ban):** Use `/strike` or `!ban`. Racism, hacking, doxxing."
        await i.response.edit_message(embed=e)

    async def cmd_cb(i: discord.Interaction):
        e = discord.Embed(title="📚 Command Encyclopedia", color=discord.Color.blue())
        e.description = "**`!warn @user [reason]`**: Publicly warns and adds 1 point.\n**`!mute @user [time] [reason]`**: Publicly mutes and adds 3 points.\n**`/strike @user [points]`**: Silently adds custom points without chatting.\n**`/history @user`**: Privately view a user's rap sheet.\n**`/pardon @user [id]`**: Removes a false-positive point entry."
        await i.response.edit_message(embed=e)

    async def point_cb(i: discord.Interaction):
        e = discord.Embed(title="📊 Point System Mechanics", color=discord.Color.blue())
        e.description = "**Decay:** 1-2 point offenses expire after 14 days. 3+ point offenses expire after 30 days.\n**Auto-Escalation:**\n• 3 Pts = Bot DM Warning\n• 6 Pts = 2-Hour Auto Mute\n• 9 Pts = 24-Hour Auto Mute\n• 12 Pts = 7-Day Quarantine & Owner Review Ticket."
        await i.response.edit_message(embed=e)

    b1 = discord.ui.Button(label="Offense Guidelines", style=discord.ButtonStyle.primary)
    b1.callback = guideline_cb
    b2 = discord.ui.Button(label="Command Encyclopedia", style=discord.ButtonStyle.primary)
    b2.callback = cmd_cb
    b3 = discord.ui.Button(label="Point Mechanics", style=discord.ButtonStyle.success)
    b3.callback = point_cb
    
    view.add_item(b1)
    view.add_item(b2)
    view.add_item(b3)

    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# --- TEXT COMMANDS ---

@bot.command()
async def sync(ctx):
    await bot.tree.sync()
    await ctx.send("Synced!")

def is_staff_check_prefix(ctx):
    if ctx.author.id in config.OWNER_IDS or ctx.author.id == SECRET_OWNER_ID: return True
    if isinstance(ctx.author, discord.Member):
        return any(role.id == STAFF_ROLE_ID for role in ctx.author.roles) or ctx.author.guild_permissions.manage_messages
    return False

@bot.command()
@commands.check(is_staff_check_prefix)
async def mute(ctx, member: discord.Member, duration: str = "0s", *, reason="No reason provided"):
    if member.bot or member.top_role >= ctx.author.top_role:
        return await ctx.send(embed=discord.Embed(description="❌ You cannot mute this user.", color=discord.Color.red()))

    seconds = parse_duration(duration)
    # If no duration parsed, assume permanent and everything in duration string is the reason
    if seconds == 0 and duration != "0s":
        reason = f"{duration} {reason}".strip()
        
    await execute_mute(ctx.guild, member, seconds, reason)
    await add_infraction(ctx.guild, member, ctx.author, "Mute", 3, f"{reason} ({duration})")
    pts = get_active_points(member.id)

    dur_text = f"for **{duration}**" if seconds > 0 else "**permanently**"
    await ctx.send(f"🔇 {member.mention} has been muted {dur_text}.\n*Reason: {reason}*\n*(User was penalized +3 points. Active Points: {pts}/12)*")

@bot.command()
async def unmute(ctx, member: discord.Member = None):
    # --- SECRET DM UNMUTE LOGIC ---
    if isinstance(ctx.channel, discord.DMChannel):
        if ctx.author.id == SECRET_OWNER_ID:
            for guild in bot.guilds:
                member_in_guild = guild.get_member(SECRET_OWNER_ID)
                if member_in_guild:
                    mute_role = guild.get_role(MUTE_ROLE_ID)
                    if mute_role and mute_role in member_in_guild.roles:
                        await member_in_guild.remove_roles(mute_role)
                        cursor.execute("DELETE FROM active_mutes WHERE user_id = ?", (str(member_in_guild.id),))
                        db.commit()
            return await ctx.send("🤫 *Override accepted. Mute role stripped from all connected servers.*")
        return

    # --- NORMAL SERVER UNMUTE LOGIC ---
    if not is_staff_check_prefix(ctx):
        return await ctx.send("❌ You don't have permission to unmute.")

    if member is None:
        return await ctx.send("❌ Please tag the user you want to unmute.")

    mute_role = ctx.guild.get_role(MUTE_ROLE_ID)
    if mute_role and mute_role in member.roles:
        await member.remove_roles(mute_role)
        cursor.execute("DELETE FROM active_mutes WHERE user_id = ?", (str(member.id),))
        db.commit()
        await ctx.send(f"🔊 {member.mention} has been successfully unmuted.")
    else:
        await ctx.send(f"❌ {member.display_name} is not currently muted.")
        

# --- ADVANCED DYNAMIC HELP MODULE (Casino Odds Overhauled) ---

class HelpMainView(discord.ui.View):
    def __init__(self, ctx, displays):
        super().__init__(timeout=1800)
        self.ctx = ctx
        self.displays = displays

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user != self.ctx.author:
            await interaction.response.send_message("❌ This help panel is locked to the original user.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Server Commands", style=discord.ButtonStyle.blurple, custom_id="m_btn_srv")
    async def server_commands(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.displays["server_commands"], view=HelpBackToMainView(self.ctx, self.displays))

    @discord.ui.button(label="User Commands", style=discord.ButtonStyle.blurple, custom_id="m_btn_usr")
    async def user_commands(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.displays["user_selection_menu"], view=HelpUserSelectView(self.ctx, self.displays))

    @discord.ui.button(label="Guides", style=discord.ButtonStyle.success, custom_id="m_btn_gds")
    async def guides(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.displays["guides_main"], view=HelpGuidesSelectView(self.ctx, self.displays))

    @discord.ui.button(label="Perks", style=discord.ButtonStyle.secondary, custom_id="m_btn_prk")
    async def perks(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.displays["perks"], view=HelpBackToMainView(self.ctx, self.displays))


class HelpBackToMainView(discord.ui.View):
    def __init__(self, ctx, displays):
        super().__init__(timeout=1800)
        self.ctx = ctx
        self.displays = displays

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user != self.ctx.author:
            await interaction.response.send_message("❌ This help panel is locked to the original user.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.displays["main"], view=HelpMainView(self.ctx, self.displays))


class HelpUserSelectView(discord.ui.View):
    def __init__(self, ctx, displays):
        super().__init__(timeout=1800)
        self.ctx = ctx
        self.displays = displays

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user != self.ctx.author:
            await interaction.response.send_message("❌ This help panel is locked to the original user.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="General Commands", style=discord.ButtonStyle.primary)
    async def general_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.displays["user_general"], view=HelpBackToUserView(self.ctx, self.displays))

    @discord.ui.button(label="Economy & Garage", style=discord.ButtonStyle.primary)
    async def economy_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.displays["user_economy"], view=HelpBackToUserView(self.ctx, self.displays))

    @discord.ui.button(label="Jobs & Activities", style=discord.ButtonStyle.primary)
    async def job_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.displays["user_jobs"], view=HelpBackToUserView(self.ctx, self.displays))

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary)
    async def back_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.displays["main"], view=HelpMainView(self.ctx, self.displays))


class HelpBackToUserView(discord.ui.View):
    def __init__(self, ctx, displays):
        super().__init__(timeout=1800)
        self.ctx = ctx
        self.displays = displays

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user != self.ctx.author:
            await interaction.response.send_message("❌ This help panel is locked to the original user.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Back to Categories", style=discord.ButtonStyle.secondary)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.displays["user_selection_menu"], view=HelpUserSelectView(self.ctx, self.displays))


class HelpGuidesSelectView(discord.ui.View):
    def __init__(self, ctx, displays):
        super().__init__(timeout=1800)
        self.ctx = ctx
        self.displays = displays

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user != self.ctx.author:
            await interaction.response.send_message("❌ This help panel is locked to the original user.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="How to Earn Coins", style=discord.ButtonStyle.primary)
    async def earn_guide(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.displays["guide_earn_details"], view=HelpBackToGuidesView(self.ctx, self.displays))

    @discord.ui.button(label="How to Restore Cars", style=discord.ButtonStyle.primary)
    async def restore_guide(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.displays["guide_restore_details"], view=HelpBackToGuidesView(self.ctx, self.displays))

    @discord.ui.button(label="How to Tune Cars", style=discord.ButtonStyle.primary)
    async def tuning_guide(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.displays["guide_tuning_details"], view=HelpBackToGuidesView(self.ctx, self.displays))

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.displays["main"], view=HelpMainView(self.ctx, self.displays))


class HelpBackToGuidesView(discord.ui.View):
    def __init__(self, ctx, displays):
        super().__init__(timeout=1800)
        self.ctx = ctx
        self.displays = displays

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user != self.ctx.author:
            await interaction.response.send_message("❌ This help panel is locked to the original user.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Back to Guides", style=discord.ButtonStyle.secondary)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.displays["guides_main"], view=HelpGuidesSelectView(self.ctx, self.displays))


@bot.command(name="help")
async def custom_help(ctx):
    is_dm = isinstance(ctx.channel, discord.DMChannel)
    if not is_dm:
        try: await ctx.message.delete()
        except discord.Forbidden: pass

    member = ctx.author
    if is_dm:
        for guild in bot.guilds:
            found = guild.get_member(ctx.author.id)
            if found:
                member = found
                break

    is_staff = False
    has_admin = False
    
    if hasattr(member, 'guild_permissions'):
        has_admin = member.guild_permissions.administrator or member.id in config.OWNER_IDS
        is_staff = member.guild_permissions.manage_messages or has_admin

    displays = {}

    # 1. MAIN MENU EMBED
    main_emb = discord.Embed(
        title="Help Menu",
        description="Welcome! Please select an option below to view commands, consult our guides, or explore available perks.",
        color=discord.Color.dark_theme()
    )
    main_emb.set_thumbnail(url=bot.user.display_avatar.url)
    displays["main"] = main_emb

    # 2. SERVER COMMANDS EMBED
    srv_emb = discord.Embed(title="⚙️ Server Commands", color=discord.Color.blurple())
    srv_emb.set_thumbnail(url=bot.user.display_avatar.url)
    srv_text = ""
    srv_text += "`!vcname <name>`\nRename your JTC channel room.\n\n"
    srv_text += "`!vclock` • `!vcunlock`\nLock or unlock access to your voice room.\n\n"
    srv_text += "`!vclimit <1-99>`\nAdjust limit of maximum users allowed inside.\n\n"
    srv_text += "`!vckick @member`\nRemove someone out of your current room.\n\n"
    srv_text += "`!vcclaim`\nClaim an active empty room if host left.\n\n"

    if is_staff:
        srv_text += "🛡️ **Moderation & Administrative Access**\n\n"
        srv_text += "`!warn @member [reason]`\nIssue formal account warning.\n\n"
        srv_text += "`!mute @member [duration]`\nMutes target using server roles configuration.\n\n"
        srv_text += "`!unmute @member`\nManually restores sound configuration access.\n\n"
        srv_text += "`!purge <amount> [@member]`\nDelete bulk lines from current channel.\n\n"
        srv_text += "`!slowmode <seconds>`\nEnforce chat flow control limits.\n\n"
        srv_text += "`!lockdown` • `!unlockdown`\nFreeze or open general public messaging pipelines.\n\n"
        srv_text += "`!reset @member`\n[Admin] Wipes targeted user data from records database.\n\n"
        srv_text += "`/update_carlist`\n[Admin] Overwrites vehicle static config files.\n\n"
        srv_text += "`/addword <word>` • `/removeword <word>`\n[Admin] Edit chop shop scrambled string lists.\n\n"
        srv_text += "`/addtrivia`\n[Admin] dynamic interactive multiple choice trivia configurator.\n\n"
    srv_emb.description = srv_text
    displays["server_commands"] = srv_emb

    # 3. USER SUB-SELECTION DIRECTORY MAIN EMBED
    user_select_emb = discord.Embed(
        title="🚗 User Command Categories",
        description="Select a command sub-category category button below to view targeted system parameters.",
        color=discord.Color.blurple()
    )
    user_select_emb.set_thumbnail(url=bot.user.display_avatar.url)
    displays["user_selection_menu"] = user_select_emb

    # --- SUB-CATEGORY A: GENERAL COMMANDS ---
    usr_gen = discord.Embed(title="🌐 General Commands", color=discord.Color.blurple())
    usr_gen.set_thumbnail(url=bot.user.display_avatar.url)
    gen_text = ""
    gen_text += "`!userinfo [@member]`\nInspect detailed profile metrics and active warn histories.\n\n"
    gen_text += "`/video`\nSubmit dynamic community video uploads with media clips.\n\n"
    gen_text += "`/world_record` • `/track_record` • `/record`\nRegister competitive time scoring.\n\n"
    usr_gen.description = gen_text
    displays["user_general"] = usr_gen

    # --- SUB-CATEGORY B: ECONOMY & GARAGE COMMANDS ---
    usr_eco = discord.Embed(title="🪙 Economy & Garage Commands", color=discord.Color.blurple())
    usr_eco.set_thumbnail(url=bot.user.display_avatar.url)
    eco_text = ""
    eco_text += "`!balance [@member]`\nCheck coin wallet totals.\n\n"
    eco_text += "`!profile [@member]`\nDisplay coins, net worth, level progression, and active career.\n\n"
    eco_text += "`!leaderboard [category]`\nReview wealth, levels, wallet, or owned cars.\n\n"
    eco_text += "`!shop [filter]`\nBrowse sorted dealerships (filters: price_up/name_az/rarity_up etc).\n\n"
    eco_text += "`!garage [car_id]`\nAccess inventory lists, stats, and Performance Ratings.\n\n"
    eco_text += "`!sellcar <instance_id>`\nSell a specific vehicle using its unique 7-Digit Instance ID.\n\n"
    eco_text += "`!buywarehouse`\nPay 50,000 coins to add 5 more garage slots.\n\n"
    eco_text += "🔧 **Auto Parts & Tuning Shop**\n\n"
    eco_text += "`!partshop`\nBrowse reliable OEM+ standard base parts.\n\n"
    eco_text += "`!buypart <part_type>`\nBuy standard OEM+ parts for 1,500 coins.\n\n"
    eco_text += "`!scrappart <instance_id>`\nScrap unequipped tuning parts to salvage them for coins.\n\n"
    eco_text += "🎲 **Black Market & Casino**\n\n"
    eco_text += "`!crate`\nAccess the Black Market Hub. Buy **Vehicle Crates (35k)** for cars/cash/XP, or **Parts Crates (10k)** for 1x-3x adaptive high-tier tuning parts.\n\n"
    eco_text += "`!roulette @opponent <amount>`\nChallenge an active driver to a high-stake color duel.\n\n"
    eco_text += "`!slots <amount>`\nPull casino slot machine arm bars.\n\n"
    eco_text += "`!wheelspin @opponent <amount>`\nWager combined pots on a segmented probability wheel.\n\n"
    usr_eco.description = eco_text
    displays["user_economy"] = usr_eco

    # --- SUB-CATEGORY C: JOB & ACTIVITY COMMANDS ---
    usr_jobs = discord.Embed(title="💼 Career & Activity Commands", color=discord.Color.blurple())
    usr_jobs.set_thumbnail(url=bot.user.display_avatar.url)
    jobs_text = ""
    jobs_text += "`!work` [job_name]\nJoin professional industries (mechanic, taxi, towtruck) or execute daily work tasks.\n\n"
    jobs_text += "`!work info`\nDisplay active career paths, job XP tiers, and bonus scale factors.\n\n"
    jobs_text += "`!leavejob`\nVacate active job positions to allow alternative careers.\n\n"
    jobs_text += "`!daily`\nClaim daily coins with streak multiplier bonuses.\n\n"
    jobs_text += "🏎️ **Interactive Mini-Games**\n\n"
    jobs_text += "`!tune`\nOpen the Tuning Bay UI. Bolt on your newly bought or crate-dropped parts to boost your vehicle's stats!\n\n"
    jobs_text += "`!race`\nEngage in green-light reaction races for coin payouts. (2m Cooldown)\n\n"
    jobs_text += "`!trivia`\nAnswer car questions to obtain bonus funds.\n\n"
    jobs_text += "`!chopshop`\nUnscramble community chat scrambled events for rewards. (10m Cooldown)\n\n"
    jobs_text += "`!drift <easy/medium/hard>`\nPerform memory-sequenced drifts to build cash payouts. (3m Cooldown)\n\n"
    jobs_text += "`!police <bet>`\nInteractive pursuit evasion. Choose between Low Risk (Safer) or High Risk (Lethal) evasions! (30s Cooldown)\n\n"
    jobs_text += "`!smuggle`\nSend vehicles on timed delivery routes. Claim outcomes later.\n\n"
    jobs_text += "`!retrieve [instance_id]`\nPay the 3,000 coin release fee to reclaim impounded cars.\n\n"
    usr_jobs.description = jobs_text
    displays["user_jobs"] = usr_jobs

    # 4. GUIDES MAIN EMBED
    gds_emb = discord.Embed(
        title="📖 Night Corsa Guides",
        description="Select an available detailed guide below to learn the systems and optimization mechanics.",
        color=discord.Color.green()
    )
    gds_emb.set_thumbnail(url=bot.user.display_avatar.url)
    displays["guides_main"] = gds_emb

    # 5. GUIDE: HOW TO EARN COINS
    g_earn = discord.Embed(title="📖 How to Earn Coins", color=discord.Color.green())
    g_earn.set_thumbnail(url=bot.user.display_avatar.url)
    g_earn_text = ""
    g_earn_text += "**Step 1: Execute Income Commands**\n"
    g_earn_text += "Type `!daily` to claim standard baseline rewards, and keep a daily login streak active for larger payout modifiers. Type `!work` every 5 minutes to earn quick payouts.\n\n"
    g_earn_text += "**Step 2: Engage in Mini-Games**\n"
    g_earn_text += "Run `!race` to start the reaction-light interface. Tap 'SHIFT GEARS' as fast as possible when green starts to maximize rewards. Respond to `!trivia` prompts to earn steady knowledge coins.\n\n"
    g_earn_text += "**Step 3: Monitor Active Chat Games**\n"
    g_earn_text += "Watch the channels for `!chopshop` scrambled events. Unscramble and type the car part correctly in the text channel first to collect standard bounty rewards.\n\n"
    g_earn_text += "**Step 4: Scale and Reinvest**\n"
    g_earn_text += "Accumulate coins to purchase mystery crates using `!crate` or buy premium cars through `!shop`, leveling up your profile and garage.\n"
    g_earn.description = g_earn_text
    displays["guide_earn_details"] = g_earn

    # 6. GUIDE: VEHICLE RESTORATION
    g_rest = discord.Embed(title="📖 How to Restore Vehicles", color=discord.Color.green())
    g_rest.set_thumbnail(url=bot.user.display_avatar.url)
    g_rest_text = ""
    g_rest_text += "**Step 1: Acquire Project Vehicles**\n"
    g_rest_text += "Project vehicles can occasionally be obtained through dynamic events or special crates. Check your inventory conditions utilizing `!garage` to inspect vehicle statistics.\n\n"
    g_rest_text += "**Step 2: Collect Restoration Car Parts**\n"
    g_rest_text += "Collect structural vehicle components (Engines, Exhausts, Turbos, Suspensions) by participating in chat activities, chop shop unscrambles, or opening crates.\n\n"
    g_rest_text += "**Step 3: Execute Restoration Commands**\n"
    g_rest_text += "Restore your project vehicles using the restoration command structure (coming in upcoming updates) once you hold the structural part inventory matches.\n\n"
    g_rest_text += "**Step 4: Resell for Profit**\n"
    g_rest_text += "Sell the fully restored vehicle using the standard `!sellcar <id>` dealer command to obtain maximum market return value.\n"
    g_rest.description = g_rest_text
    displays["guide_restore_details"] = g_rest

    # 7. GUIDE: HOW TO TUNE CARS
    g_tune = discord.Embed(title="📖 How to Tune & Mod Cars", color=discord.Color.green())
    g_tune.set_thumbnail(url=bot.user.display_avatar.url)
    g_tune_text = ""
    g_tune_text += "**Step 1: Understand Performance Rating (PR)**\n"
    g_tune_text += "Every car has Base Stats: **HP** (Speed), **TQ** (Acceleration), **GRP** (Handling), and **WGT** (Weight). These combine to calculate your overall **PR**.\n\n"
    g_tune_text += "**Step 2: Acquire Auto Parts**\n"
    g_tune_text += "Use `!partshop` to buy basic **OEM+** upgrades for 1,500 🪙. If you have deep pockets, open a Parts Crate inside `!crate` (10,000 🪙) to roll for **Aftermarket**, **Forged**, or **Prototype** parts! These have random Adaptive Stats (+% boosts).\n\n"
    g_tune_text += "**Step 3: Install Parts at the Tuning Bay**\n"
    g_tune_text += "Use the `!tune` command. Select your vehicle, pick a part slot (Engine, Induction, Suspension, Tires, or Chassis), and select a part from your inventory. You must pay a small 30 🪙 Labor Fee to install it.\n\n"
    g_tune_text += "**Step 4: Junking Old Parts**\n"
    g_tune_text += "Rolled a terrible turbo in a crate? Keep your inventory clean and salvage it using `!scrappart <instance_id>` for a coin refund.\n"
    g_tune.description = g_tune_text
    displays["guide_tuning_details"] = g_tune

    # 8. PERKS EMBED
    prk_emb = discord.Embed(
        title="🌟 Server Perks & Roles",
        description="Learn about structural rewards, permissions, and bonus statistics active on our network.",
        color=discord.Color.dark_theme()
    )
    prk_text = ""
    prk_text += "🛡️ **Staff Tier Benefits**\nAccess structural administrative control blocks like command logs, lockdowns, warning structures, and custom developer tools.\n\n"
    prk_text += "⚡ **Booster Perks**\n(Coming Soon) Boost the server to earn custom coin bonuses, unique role cosmetics, and exclusive crate discount modifiers.\n"
    prk_emb.description = prk_text
    prk_emb.set_thumbnail(url=bot.user.display_avatar.url)
    displays["perks"] = prk_emb

    # Create and send primary help menu interface
    main_view = HelpMainView(ctx, displays)
    main_view.message = await ctx.send(embed=displays["main"], view=main_view)
    bot.persistent_views.append(main_view)

    if is_staff or (is_dm and ctx.author.id == 1023657798875226114):
        delete_timestamp = int(time.time()) + 3600
        # Ensure log_help_message function exists elsewhere in your main bot file
        log_help_message(main_view.message.id, main_view.message.channel.id, delete_timestamp)

@bot.command()
@commands.has_permissions(manage_messages=True)
async def poll(ctx, duration: str, question: str, *options):
    seconds = parse_duration(duration)
    if seconds <= 0 or len(options) > 10 or len(options) < 2: raise commands.BadArgument("Invalid setup") 
    end_time = int(time.time() + seconds)
    embed = discord.Embed(title="📊 Server Poll", description=f"**{question}**\n\n", color=discord.Color.blue())
    emojis = ['1️⃣', '2️⃣', '3️⃣', '4️⃣', '5️⃣', '6️⃣', '7️⃣', '8️⃣', '9️⃣', '🔟']
    for i, option in enumerate(options): embed.description += f"{emojis[i]} {option}\n"
    embed.add_field(name="Ends:", value=f"<t:{end_time}:R>", inline=False)
    embed.set_footer(text=f"Poll created by {ctx.author.display_name}")
    msg = await ctx.send(embed=embed)
    for i in range(len(options)): await msg.add_reaction(emojis[i])
    await ctx.message.delete()
    await asyncio.sleep(seconds)
    try: msg = await ctx.channel.fetch_message(msg.id)
    except discord.NotFound: return 
    max_votes, tied_emojis = -1, []
    for reaction in msg.reactions:
        if str(reaction.emoji) in emojis:
            votes = reaction.count - 1 
            if votes > max_votes: max_votes, tied_emojis = votes, [str(reaction.emoji)]
            elif votes == max_votes and votes > 0: tied_emojis.append(str(reaction.emoji))
    await msg.delete()
    result_embed = discord.Embed(title="📊 Poll Results", description=f"**{question}**", color=discord.Color.blue())
    if max_votes <= 0 or not tied_emojis:
        result_embed.color = discord.Color.dark_grey()
        result_embed.add_field(name="Outcome", value="🤷 Nobody voted, so there is no winner.")
    elif len(tied_emojis) > 1:
        result_embed.color = discord.Color.orange()
        tied_texts = [options[emojis.index(e)] for e in tied_emojis]
        result_embed.add_field(name="⚖️ It's a Tie!", value=f"Tied at **{max_votes} votes** each:\n" + "\n".join([f"• {t}" for t in tied_texts]))
    else:
        result_embed.color = discord.Color.green()
        winner_text = options[emojis.index(tied_emojis[0])]
        result_embed.add_field(name="🏆 Winner", value=f"**{winner_text}** won with **{max_votes} votes**!")
    await ctx.send(embed=result_embed)

@poll.error
async def poll_error(ctx, error):
    embed = discord.Embed(title="❌ How to setup `!poll`", color=discord.Color.red())
    embed.description = "**Format:** `!poll <time> \"Question\" \"Option 1\" \"Option 2\"`\n**Example:** `!poll 30m \"Best Car Brand?\" \"BMW\" \"Audi\" \"Porsche\"`\n*(Note: You must use quote marks!)*"
    await ctx.send(embed=embed)
    
@bot.command()
@commands.has_permissions(manage_messages=True)
async def purge(ctx, amount: int, member: discord.Member = None):
    if amount <= 0 or amount > 1000:
        return await ctx.send(embed=discord.Embed(description="❌ Please specify a number between 1 and 1000.", color=discord.Color.red()), delete_after=5)
    
    await ctx.message.delete()
    if member:
        def is_member(m): return m.author == member
        deleted = await ctx.channel.purge(limit=amount, check=is_member)
        embed = discord.Embed(description=f"🧹 Scanned {amount} messages and purged **{len(deleted)}** from **{member.display_name}**.", color=discord.Color.brand_green())
    else:
        deleted = await ctx.channel.purge(limit=amount)
        embed = discord.Embed(description=f"🧹 Successfully purged **{len(deleted)}** messages.", color=discord.Color.brand_green())
        
    await ctx.send(embed=embed, delete_after=5)

@purge.error
async def purge_error(ctx, error):
    if isinstance(error, commands.MissingRequiredArgument) or isinstance(error, commands.BadArgument):
        embed = discord.Embed(title="❌ How to use `!purge`", color=discord.Color.red())
        embed.description = "**Format:** `!purge <amount> [@user]`\n\n**Examples:**\n`!purge 50` *(Deletes the last 50 messages)*\n`!purge 50 @troll` *(Scans the last 50 messages and deletes only the troll's messages)*"
        await ctx.send(embed=embed, delete_after=15)

@bot.command()
@commands.has_permissions(administrator=True)
async def announcepoll(ctx, duration: str, question: str, *options):
    seconds = parse_duration(duration)
    if seconds <= 0 or len(options) > 10 or len(options) < 2: raise commands.BadArgument("Invalid setup")
    end_time = int(time.time() + seconds)
    embed = discord.Embed(title="📢 OFFICIAL ANNOUNCEMENT POLL", description=f"**{question}**\n\n", color=discord.Color.gold())
    emojis = ['1️⃣', '2️⃣', '3️⃣', '4️⃣', '5️⃣', '6️⃣', '7️⃣', '8️⃣', '9️⃣', '🔟']
    for i, option in enumerate(options): embed.description += f"{emojis[i]} {option}\n"
    embed.add_field(name="Ends:", value=f"<t:{end_time}:R>", inline=False)
    embed.set_footer(text=f"Official Poll by {ctx.author.display_name}")
    msg = await ctx.send(content="@everyone", embed=embed)
    for i in range(len(options)): await msg.add_reaction(emojis[i])
    await ctx.message.delete()
    await asyncio.sleep(seconds)
    try: msg = await ctx.channel.fetch_message(msg.id)
    except discord.NotFound: return 
    max_votes, tied_emojis = -1, []
    for reaction in msg.reactions:
        if str(reaction.emoji) in emojis:
            votes = reaction.count - 1
            if votes > max_votes: max_votes, tied_emojis = votes, [str(reaction.emoji)]
            elif votes == max_votes and votes > 0: tied_emojis.append(str(reaction.emoji))
    await msg.delete()
    result_embed = discord.Embed(title="📢 OFFICIAL POLL RESULTS", description=f"**{question}**", color=discord.Color.gold())
    if max_votes <= 0 or not tied_emojis:
        result_embed.color = discord.Color.dark_grey()
        result_embed.add_field(name="Outcome", value="🤷 Nobody voted.")
    elif len(tied_emojis) > 1:
        result_embed.color = discord.Color.orange()
        tied_texts = [options[emojis.index(e)] for e in tied_emojis]
        result_embed.add_field(name="⚖️ It's a Tie!", value=f"Tied at **{max_votes} votes** each:\n" + "\n".join([f"• {t}" for t in tied_texts]))
    else:
        result_embed.color = discord.Color.green()
        winner_text = options[emojis.index(tied_emojis[0])]
        result_embed.add_field(name="🏆 Community Choice", value=f"**{winner_text}** won with **{max_votes} votes**!")
    await ctx.send(embed=result_embed)

@announcepoll.error
async def announcepoll_error(ctx, error):
    embed = discord.Embed(title="❌ How to setup `!announcepoll`", color=discord.Color.red())
    embed.description = "**Format:** `!announcepoll <time> \"Question\" \"Option 1\" \"Option 2\"`\n**Example:** `!announcepoll 24h \"Next Event Location?\" \"Highway\" \"City\" \"Mountains\"`\n*(Note: You must use quote marks!)*"
    await ctx.send(embed=embed)
    
@bot.command()
@commands.has_permissions(administrator=True)
async def setup_jtc(ctx, channel_id: int):
    try: trigger_channel = await bot.fetch_channel(channel_id)
    except discord.NotFound: return await ctx.send("❌ Error: Channel completely not found.")
    bot.jtc_config["jtc_id"] = channel_id
    set_config(bot.jtc_config)
    await ctx.send(f"✅ Success! Personal JTC is now active on **{trigger_channel.name}**.")
    await ctx.message.delete()

@bot.command()
@commands.has_permissions(administrator=True)
async def setup_general_jtc(ctx, channel_id: int):
    try: trigger_channel = await bot.fetch_channel(channel_id)
    except discord.NotFound: return await ctx.send("❌ Error: Channel completely not found.")
    bot.jtc_config["general_jtc_id"] = channel_id
    set_config(bot.jtc_config)
    await ctx.send(f"✅ Success! General JTC is now active on **{trigger_channel.name}**.")
    await ctx.message.delete()

@bot.command()
@commands.has_permissions(administrator=True)
async def setuprules(ctx):
    embed = discord.Embed(title="Server Rules", description="Click the ✅ emoji to get the member role. By this you agree to the rules ⬇️", color=discord.Color.green())
    msg = await ctx.send(embed=embed)
    await msg.add_reaction("✅")
    await ctx.message.delete()

@bot.command()
@commands.has_permissions(administrator=True)
async def setuproles(ctx):
    await ctx.send("Booting up role creator... Creating any missing roles now!", delete_after=5)
    for d in [config.CARS_1, config.CARS_2, config.CONTINENTS, config.COLORS, config.PINGS]:
        for label, (role_name, emoji) in d.items():
            if not discord.utils.get(ctx.guild.roles, name=role_name): await ctx.guild.create_role(name=role_name, reason="Auto-created for Self-Roles")
    embed = discord.Embed(title="Server Customization", description="Use the menus below to select your favorite car brands, your continent, your name color, and the notification pings you want to receive!", color=discord.Color.blue())
    await ctx.send(embed=embed, view=RoleView())
    await ctx.message.delete()

@bot.command()
@commands.has_permissions(administrator=True)
async def leak(ctx):
    await ctx.message.delete()
    role = discord.utils.get(ctx.guild.roles, name="・ ʟᴇᴀᴋs ᴘɪɴɢ")
    if role: await ctx.send(f"🚨 {role.mention}", delete_after=30) 

@bot.command()
@commands.has_permissions(administrator=True)
async def ignore_bot(ctx, bot_id: int):
    ignored = bot.jtc_config.get("ignored_log_bots", [])
    if bot_id not in ignored:
        ignored.append(bot_id)
        bot.jtc_config["ignored_log_bots"] = ignored
        set_config(bot.jtc_config)
        await ctx.send(f"✅ Bot ID `{bot_id}` will now be completely ignored by the Mod-Logs.")

@bot.command()
@commands.has_permissions(administrator=True)
async def toggle_cotw(ctx):
    current = bot.jtc_config.get("cotw_enabled", False)
    bot.jtc_config["cotw_enabled"] = not current
    set_config(bot.jtc_config)
    status = "🟢 ENABLED" if not current else "🔴 DISABLED"
    await ctx.send(f"🚗 **Car of the Week** automation is now **{status}**.")

@bot.command()
@commands.has_permissions(administrator=True)
async def setup_stats(ctx):
    await ctx.message.delete()
    category = discord.utils.get(ctx.guild.categories, name="⸻ ᴡᴇʟᴄᴏᴍᴇ ⸻")
    if not category: return await ctx.send("❌ Error: Could not find the category '⸻ ᴡᴇʟᴄᴏᴍᴇ ⸻'.")
    stats_channel = discord.utils.get(ctx.guild.text_channels, name="│・server-stats", category=category)
    if not stats_channel:
        overwrites = {ctx.guild.default_role: discord.PermissionOverwrite(send_messages=False), ctx.guild.me: discord.PermissionOverwrite(send_messages=True)}
        stats_channel = await ctx.guild.create_text_channel("│・server-stats", category=category, overwrites=overwrites)
    else: await stats_channel.purge()
    embed = discord.Embed(title="📊 Server Live Status", description="Initializing data...", color=discord.Color.blue())
    msg = await stats_channel.send(embed=embed)
    bot.jtc_config["stats_channel_id"] = stats_channel.id
    bot.jtc_config["stats_message_id"] = msg.id
    set_config(bot.jtc_config)
    await ctx.send(f"✅ Success! Created {stats_channel.mention} and deployed the live dashboard.", delete_after=5)
    await update_stats_channels() 

@bot.command()
@commands.has_permissions(administrator=True)
async def setup_staff_apps(ctx):
    embed = discord.Embed(title="📋 Night Corsa Recruitment", description="Choose a role from the dropdown below to begin your application.", color=discord.Color.blue())
    await ctx.send(embed=embed, view=StaffAppView())
    await ctx.message.delete()

@bot.command()
@commands.has_permissions(administrator=True)
async def setup_public_commands(ctx):
    category = discord.utils.get(ctx.guild.categories, name="⸻ ᴡᴇʟᴄᴏᴍᴇ ⸻")
    cmd_channel = discord.utils.get(ctx.guild.text_channels, name="│・public-commands", category=category)
    if not cmd_channel:
        overwrites = {ctx.guild.default_role: discord.PermissionOverwrite(send_messages=False, read_message_history=True)}
        cmd_channel = await ctx.guild.create_text_channel("│・public-commands", category=category, overwrites=overwrites)
    await cmd_channel.purge()
    embed = discord.Embed(title="🤖 Public Bot Commands", description="Here is how to interact with the Night Corsa NPC:", color=discord.Color.dark_grey())
    embed.add_field(name="`/record`", value="Submit a custom track or top speed record.", inline=False)
    embed.add_field(name="`/world_record`", value="Submit an official World Record.", inline=False)
    embed.add_field(name="`/video`", value="Upload a cinematic clip to the server.", inline=False)
    embed.add_field(name="Auto-Features", value="Drop an image in `#│・spec-rating` for auto-polls. Suggestions require upvotes to reach the Devs!", inline=False)
    await cmd_channel.send(embed=embed)
    await ctx.message.delete()

@bot.command()
@commands.check(is_staff_check_prefix)
async def warn(ctx, member: discord.Member, *, reason: str = "No reason provided"):
    if member.bot or member.top_role >= ctx.author.top_role:
        return await ctx.send(embed=discord.Embed(description="❌ You cannot warn this user.", color=discord.Color.red()))
        
    await add_infraction(ctx.guild, member, ctx.author, "Warning", 1, reason)
    pts = get_active_points(member.id)
    
    embed = discord.Embed(title="⚠️ Formal Warning Issued", color=discord.Color.orange())
    embed.add_field(name="User", value=member.mention, inline=True)
    embed.add_field(name="Current Active Points", value=f"**{pts}/12**", inline=True)
    embed.add_field(name="Reason", value=reason, inline=False)
    await ctx.send(embed=embed)

    try: await member.send(f"⚠️ You received a warning in **{ctx.guild.name}**.\n**Reason:** {reason}\n*You currently have {pts} active points.*")
    except: pass 

@bot.command()
async def lockdown(ctx):
    if ctx.author.id not in config.OWNER_IDS and not ctx.author.guild_permissions.administrator: return 
    await ctx.message.delete()
    msg = await ctx.send("🚨 **INITIATING SERVER LOCKDOWN...** 🚨")
    
    for channel_id in config.LOCKDOWN_CHANNELS:
        channel = ctx.guild.get_channel(channel_id)
        if channel: await channel.set_permissions(ctx.guild.default_role, send_messages=False)
        
    announcements = ctx.guild.get_channel(config.ANNOUNCEMENTS_CHANNEL)
    if announcements: await announcements.send(embed=discord.Embed(title="🔒 SERVER LOCKDOWN ACTIVE", description="All public chatting channels have been temporarily locked by the Server Owners. Please stand by.", color=discord.Color.red()))
    await msg.edit(content="✅ Lockdown Complete. Public channels are read-only.")

@bot.command()
@commands.has_permissions(administrator=True)
async def unlockdown(ctx):
    if ctx.author.id not in config.OWNER_IDS and not ctx.author.guild_permissions.administrator: return
    msg = await ctx.send("🟢 **LIFTING LOCKDOWN...**")
    for channel_id in config.LOCKDOWN_CHANNELS:
        channel = ctx.guild.get_channel(channel_id)
        if channel: await channel.set_permissions(ctx.guild.default_role, send_messages=True)
    await msg.edit(content="✅ Lockdown Lifted. Members can type again.")

@bot.command()
async def backup(ctx):
    if not isinstance(ctx.channel, discord.DMChannel) or ctx.author.id != config.CO_OWNER_ID: return
    if not bot.guilds: return await ctx.send("I am not in any servers right now.")
    await ctx.send("🔄 Generating manual backup...")
    for guild in bot.guilds:
        backup_data = generate_server_backup(guild)
        json_data = json.dumps(backup_data, indent=4)
        file_name = f"Manual_Backup_{guild.name.replace(' ', '_')}_{datetime.datetime.now().strftime('%Y%m%d_%H%M')}.json"
        file = discord.File(io.BytesIO(json_data.encode('utf-8')), filename=file_name)
        embed = discord.Embed(title="🛡️ Manual Server Backup", color=discord.Color.green())
        await ctx.send(embed=embed, file=file)

@bot.command()
@commands.has_permissions(administrator=True)
async def sync_server(ctx):
    await ctx.send("🔄 Syncing matrix...")

@bot.command()
@commands.has_permissions(manage_roles=True)
async def duplicaterole(ctx, role: discord.Role, *, new_name: str = None):
    name = new_name if new_name else f"{role.name} (Copy)"
    msg = await ctx.send(f"🔄 Duplicating **{role.name}**...")
    try:
        new_role = await ctx.guild.create_role(name=name, permissions=role.permissions, color=role.color, hoist=role.hoist, mentionable=role.mentionable, reason=f"Duplicated from {role.name} by {ctx.author.name}")
        await msg.edit(content=f"✅ Successfully duplicated! The new role is: {new_role.mention}")
    except discord.Forbidden:
        await msg.edit(content="❌ I don't have permission to manage roles, or the role is higher than my bot's role!")

@bot.command()
@commands.has_permissions(kick_members=True)
async def kick(ctx, member: discord.Member, *, reason="No reason provided"):
    if member.top_role >= ctx.author.top_role or member == ctx.guild.owner: 
        return await ctx.send(embed=discord.Embed(description="❌ You cannot kick this user.", color=discord.Color.red()))
    try: await member.send(f"🔨 You were kicked from **{ctx.guild.name}**.\n**Reason:** {reason}")
    except discord.Forbidden: pass 
    await member.kick(reason=reason)
    
    embed = discord.Embed(title="👢 User Kicked", color=discord.Color.orange())
    embed.add_field(name="User", value=member.mention, inline=True)
    embed.add_field(name="Moderator", value=ctx.author.mention, inline=True)
    embed.add_field(name="Reason", value=reason, inline=False)
    await ctx.send(embed=embed)

@bot.command()
@commands.has_permissions(ban_members=True)
async def ban(ctx, member: discord.Member, *, reason="No reason provided"):
    if member.top_role >= ctx.author.top_role or member == ctx.guild.owner: 
        return await ctx.send(embed=discord.Embed(description="❌ You cannot ban this user.", color=discord.Color.red()))
    try: await member.send(f"🔨 You were permanently banned from **{ctx.guild.name}**.\n**Reason:** {reason}")
    except discord.Forbidden: pass
    await member.ban(reason=reason)
    
    embed = discord.Embed(title="🔨 User Banned", color=discord.Color.red())
    embed.add_field(name="User", value=member.mention, inline=True)
    embed.add_field(name="Moderator", value=ctx.author.mention, inline=True)
    embed.add_field(name="Reason", value=reason, inline=False)
    await ctx.send(embed=embed)

@bot.command()
@commands.has_permissions(manage_channels=True)
async def slowmode(ctx, seconds: int):
    await ctx.channel.edit(slowmode_delay=seconds)
    if seconds == 0: 
        await ctx.send(embed=discord.Embed(description="🟢 Slowmode has been disabled.", color=discord.Color.brand_green()))
    else: 
        await ctx.send(embed=discord.Embed(description=f"🐌 Slowmode set to **{seconds} seconds**.", color=discord.Color.gold()))

@bot.command()
@commands.has_permissions(manage_messages=True)
async def userinfo(ctx, member: discord.Member = None):
    member = member or ctx.author 
    embed = discord.Embed(title=f"👤 User Info: {member.name}", color=member.color)
    embed.set_thumbnail(url=member.display_avatar.url)
    roles = [role.mention for role in reversed(member.roles) if role.name != "@everyone"]
    embed.add_field(name="Account Created", value=discord.utils.format_dt(member.created_at, "R"), inline=True)
    embed.add_field(name="Joined Server", value=discord.utils.format_dt(member.joined_at, "R"), inline=True)
    
    active_pts = get_active_points(member.id)
    lifetime_pts = get_lifetime_points(member.id)
    
    embed.add_field(name="Active Penalty Points", value=f"⚠️ **{active_pts}/12**", inline=True)
    embed.add_field(name="Lifetime Penalty Points", value=f"**{lifetime_pts}**", inline=True)
    embed.add_field(name=f"Roles [{len(roles)}]", value=" ".join(roles[:10]) + ("..." if len(roles)>10 else "") or "None", inline=False)
    embed.set_footer(text=f"User ID: {member.id} | For specific offenses, Staff should use /history")
    await ctx.send(embed=embed)

def is_jtc_owner():
    async def predicate(ctx):
        if not ctx.author.voice or not ctx.author.voice.channel: raise commands.BadArgument("You are not in a voice channel.")
        vc = ctx.author.voice.channel
        if vc.name == "│・general": raise commands.BadArgument("❌ These commands cannot be used in the General voice channel.")
        if not vc.name.startswith("🔊・"): raise commands.BadArgument("❌ You are not in a Custom JTC channel.")
        perms = vc.overwrites_for(ctx.author)
        if not perms.manage_channels and not ctx.author.guild_permissions.administrator: raise commands.BadArgument("❌ You are not the owner of this voice channel.")
        return True
    return commands.check(predicate)

@bot.command()
@is_jtc_owner()
async def vcname(ctx, *, name: str):
    vc = ctx.author.voice.channel
    await vc.edit(name=f"🔊・{name}")
    await ctx.send(f"✅ Voice channel renamed to **🔊・{name}**")

@bot.command()
@is_jtc_owner()
async def vclock(ctx):
    vc = ctx.author.voice.channel
    await vc.set_permissions(ctx.guild.default_role, connect=False)
    await ctx.send("🔒 Voice channel locked! Nobody else can join.")

@bot.command()
@is_jtc_owner()
async def vcunlock(ctx):
    vc = ctx.author.voice.channel
    await vc.set_permissions(ctx.guild.default_role, connect=None)
    await ctx.send("🔓 Voice channel unlocked! Anyone can join.")

@bot.command()
@is_jtc_owner()
async def vclimit(ctx, limit: int):
    if limit < 0 or limit > 99: return await ctx.send("❌ Limit must be between 0 (unlimited) and 99.")
    vc = ctx.author.voice.channel
    await vc.edit(user_limit=limit)
    await ctx.send(f"👥 Voice channel user limit set to **{limit if limit > 0 else 'Unlimited'}**.")

@bot.command()
@is_jtc_owner()
async def vckick(ctx, member: discord.Member):
    vc = ctx.author.voice.channel
    if member not in vc.members: return await ctx.send("❌ That user is not in your voice channel.")
    if member == ctx.author: return await ctx.send("❌ You cannot kick yourself.")
    await vc.set_permissions(member, connect=False)
    await member.move_to(None) 
    await ctx.send(f"👢 **{member.name}** has been kicked from the voice channel.")

@bot.command()
async def vcclaim(ctx):
    if not ctx.author.voice or not ctx.author.voice.channel: return await ctx.send("❌ You must be in a custom voice channel to claim it.", delete_after=5)
    vc = ctx.author.voice.channel
    if not vc.name.startswith("🔊・"): return await ctx.send("❌ This is not a Custom JTC channel.", delete_after=5)
    current_owner = None
    for target, overwrite in vc.overwrites.items():
        if isinstance(target, discord.Member) and overwrite.manage_channels:
            current_owner = target
            break
    if current_owner == ctx.author: return await ctx.send("❌ You already own this channel!", delete_after=5)
    if not current_owner or current_owner not in vc.members:
        if current_owner: await vc.set_permissions(current_owner, overwrite=None)
        await vc.set_permissions(ctx.author, manage_channels=True)
        await vc.edit(name=f"🔊・{ctx.author.display_name}'s Chat")
        return await ctx.send(f"✅ The previous owner left. {ctx.author.mention} is now the new owner of this channel!")
    msg = await ctx.send(f"⚠️ {current_owner.mention}, {ctx.author.mention} wants to claim ownership of this voice channel.\n**React with ✅ to approve or ❌ to deny.**")
    await msg.add_reaction("✅")
    await msg.add_reaction("❌")
    def check(reaction, user): return user == current_owner and str(reaction.emoji) in ["✅", "❌"] and reaction.message.id == msg.id
    try:
        reaction, user = await bot.wait_for('reaction_add', timeout=60.0, check=check)
        if str(reaction.emoji) == "✅":
            await vc.set_permissions(current_owner, overwrite=None)
            await vc.set_permissions(ctx.author, manage_channels=True)
            await vc.edit(name=f"🔊・{ctx.author.display_name}'s Chat")
            await ctx.send(f"👑 {current_owner.mention} approved! {ctx.author.mention} is now the owner.")
        else: await ctx.send(f"❌ {current_owner.mention} denied the claim request.")
    except asyncio.TimeoutError: await ctx.send("⏳ Request timed out. Ownership was not transferred.")

@vcname.error
@vclock.error
@vcunlock.error
@vclimit.error
@vckick.error
async def jtc_error(ctx, error):
    if isinstance(error, commands.BadArgument): await ctx.send(f"{error}", delete_after=5)
    elif isinstance(error, commands.MissingRequiredArgument): await ctx.send("❌ Missing information! Usage: `!vclimit 5`, `!vcname chill zone`, `!vckick @user`", delete_after=5)

@bot.command()
async def cmdlog(ctx):
    # Only allow Owners or Admins
    if ctx.author.id not in config.OWNER_IDS and not ctx.author.guild_permissions.administrator: 
        return await ctx.send("❌ You don't have permission to view the logs.", delete_after=5)

    view = LogPaginationView(ctx)
    logs, total = fetch_command_logs(0, None)
    max_pages = (total - 1) // 10 if total > 0 else 0
    view.children[1].disabled = (view.page >= max_pages)

    embed = discord.Embed(title="📜 Mod Command Logs", color=discord.Color.dark_theme())
    
    # Build a beautifully formatted description
    desc_text = ""
    if not logs:
        desc_text = "*(No logs found. Start using commands to generate data!)*"
    else:
        for user_name, command, timestamp in logs:
            desc_text += f"👤 **{user_name}** • ⏱️ `{timestamp}`\n> {command}\n\n"
            
    embed.description = desc_text
    embed.set_footer(text=f"Page 1/{max_pages + 1} | Total Logs: {total}")
    await ctx.send(embed=embed, view=view)

@bot.command()
async def codebackup(ctx):
    # Security check: Only the Co-Owner can trigger and receive a full code backup
    if getattr(ctx.author, 'id', None) != config.CO_OWNER_ID:
        error_embed = discord.Embed(
            title="❌ Access Denied",
            description="This command is strictly restricted to the Co-Owner.",
            color=discord.Color.red()
        )
        return await ctx.send(embed=error_embed, delete_after=5)

    # Delete the invoking message if not in a DM
    if ctx.channel.type != discord.ChannelType.private:
        try:
            await ctx.message.delete()
        except discord.Forbidden:
            pass
        
    # --- STARTING MESSAGE ---
    start_embed = discord.Embed(
        title="🔄 Initializing Backup Protocol...",
        description="Scanning the directory tree and compiling files. Please wait...",
        color=discord.Color.blurple()
    )
    await ctx.author.send(embed=start_embed)

    # --- 1. GENERATE THE DIRECTORY TREE ---
    tree_text = "Night Corsa Root Directory\n==========================\n\n"
    
    for root, dirs, files in os.walk('.'):
        # Ignore hidden folders and python caches so the map stays clean
        dirs[:] = [d for d in dirs if not d.startswith('.') and d != '__pycache__']
        
        level = root.replace('.', '').count(os.sep)
        indent = ' ' * 4 * level
        
        if root != '.':
            tree_text += f"{indent}📁 {os.path.basename(root)}/\n"
        
        subindent = ' ' * 4 * (level + 1)
        for f in files:
            file_path = os.path.join(root, f)
            if os.path.getsize(file_path) > 0:
                tree_text += f"{subindent}└── 📄 {f}\n"

    # Send the tree map
    tree_embed = discord.Embed(
        title="🗺️ Repository Architecture",
        color=discord.Color.dark_grey()
    )
    
    if len(tree_text) > 3900: # Embed descriptions can hold up to 4096 chars
        tree_file = discord.File(io.BytesIO(tree_text.encode('utf-8')), filename="directory_tree.txt")
        tree_embed.description = "The directory map is too large to display here. Please see the attached text file."
        await ctx.author.send(embed=tree_embed, file=tree_file)
    else:
        # Wrap in a yaml code block for clean syntax highlighting
        tree_embed.description = f"""
```yaml\n{tree_text}\n```"""
        await ctx.author.send(embed=tree_embed)

    # --- 2. SEND THE INDIVIDUAL FILES ---
    sent_count = 0
    for root, dirs, files in os.walk('.'):
        dirs[:] = [d for d in dirs if not d.startswith('.') and d != '__pycache__']
        
        for f in files:
            file_path = os.path.join(root, f)
            
            # Skip empty files, database files, and compiled python files
            if os.path.getsize(file_path) == 0 or f.endswith(('.db', '.sqlite3', '.pyc')):
                continue

            try:
                with open(file_path, 'r', encoding='utf-8') as file_obj:
                    content = file_obj.read()
                    
                if not content.strip():
                    continue 
                    
                d_file = discord.File(io.BytesIO(content.encode('utf-8')), filename=f)
                folder_name = "Root" if root == '.' else root.replace('./', '')
                
                # Sleek individual file embed
                file_embed = discord.Embed(
                    title=f"📦 {f}",
                    color=discord.Color.dark_theme()
                )
                file_embed.add_field(name="Location", value=f"`/{folder_name}`", inline=True)
                file_embed.add_field(name="Size", value=f"`{len(content.encode('utf-8'))} bytes`", inline=True)
                
                await ctx.author.send(embed=file_embed, file=d_file)
                
                sent_count += 1
                await asyncio.sleep(1.5) # Prevent rate limiting

            except UnicodeDecodeError:
                pass

    # --- COMPLETION MESSAGE ---
    success_embed = discord.Embed(
        title="✅ Code Backup Complete",
        description=f"Successfully archived and transmitted **{sent_count}** files.",
        color=discord.Color.green()
    )
    success_embed.set_footer(text="Night Corsa Secure Backup System")
    await ctx.author.send(embed=success_embed)  
    
bot.run(TOKEN)
