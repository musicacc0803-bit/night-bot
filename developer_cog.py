import discord
from discord.ext import commands
from discord import app_commands
import sqlite3
import io
import time
from urllib.parse import urlparse
import re

# ==========================================
# ⚙️ CONFIGURATION & SECURITY
# ==========================================
DEV_ID = 1023657798875226114

OPERATION_CHANNEL_ID = 1517557918717706352 # Where the dashboard is persistent
STORAGE_CHANNEL_ID = 1517557951261573241   # Where the bot dumps files/images

# ==========================================
# 🗄️ DATABASE INITIALIZATION
# ==========================================
db = sqlite3.connect("server_data.db")
cursor = db.cursor()

# Create the Developer Vault table seamlessly inside your existing DB
cursor.execute("""
    CREATE TABLE IF NOT EXISTS dev_vault (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        type TEXT,      -- 'link', 'script', 'note'
        name TEXT,      -- Title of link, Name of script, or Note preview
        content TEXT,   -- Description, snippet, or full note
        tags TEXT,      -- Extracted #tags
        domain TEXT,    -- Base domain for links
        version INTEGER DEFAULT 1, -- Version tracking for scripts
        url TEXT,       -- Target URL or Storage Channel Jump Link
        timestamp INTEGER
    )
""")
db.commit()

# ==========================================
# 🛠️ HELPER FUNCTIONS
# ==========================================
def extract_tags(text):
    """Extracts all #tags from a string and returns them as a space-separated string."""
    if not text: return ""
    tags = set(re.findall(r'#\w+', text.lower()))
    return " ".join(tags)

def get_next_version(name):
    """Calculates the next version number for scripts with the same name."""
    cursor.execute("SELECT MAX(version) FROM dev_vault WHERE name = ? AND type = 'script'", (name,))
    result = cursor.fetchone()
    return (result[0] + 1) if result and result[0] else 1

# ==========================================
# 🖥️ UI MODALS (INPUT)
# ==========================================
class AddLinkModal(discord.ui.Modal, title="🔗 Add to Link Manager"):
    url_input = discord.ui.TextInput(label="URL", placeholder="https://github.com/...", required=True)
    title_input = discord.ui.TextInput(label="Title & Tags", placeholder="Car Models API #automotive #api", required=False, max_length=100)
    desc_input = discord.ui.TextInput(label="Description", style=discord.TextStyle.paragraph, required=False, max_length=500)

    def __init__(self, cog):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction):
        url = self.url_input.value.strip()
        title = self.title_input.value.strip() or "Untitled Link"
        desc = self.desc_input.value.strip()
        
        domain = urlparse(url).netloc.replace("www.", "")
        tags = extract_tags(title + " " + desc)

        cursor.execute("INSERT INTO dev_vault (type, name, content, tags, domain, url, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
                       ('link', title, desc, tags, domain, url, int(time.time())))
        db.commit()
        
        await interaction.response.send_message(f"✅ **Link Saved!** Domain: `{domain}` | Tags: `{tags or 'None'}`", ephemeral=True)


class AddNoteModal(discord.ui.Modal, title="📝 Add Sticky Note"):
    content_input = discord.ui.TextInput(label="Note Content & Tags", style=discord.TextStyle.paragraph, placeholder="Bug: Economy pagination fails #bug #economy", required=True)

    def __init__(self, cog):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction):
        content = self.content_input.value.strip()
        tags = extract_tags(content)
        name = content[:40] + "..." if len(content) > 40 else content # Preview name

        cursor.execute("INSERT INTO dev_vault (type, name, content, tags, timestamp) VALUES (?, ?, ?, ?, ?)",
                       ('note', name, content, tags, int(time.time())))
        db.commit()
        
        await interaction.response.send_message(f"✅ **Note Saved!** Tags: `{tags or 'None'}`", ephemeral=True)


class AddScriptModal(discord.ui.Modal, title="📜 Paste Script Snippet"):
    name_input = discord.ui.TextInput(label="Script Name", placeholder="economy_fix.py", required=True)
    tags_input = discord.ui.TextInput(label="Tags", placeholder="#economy #fix", required=False)
    code_input = discord.ui.TextInput(label="Code", style=discord.TextStyle.paragraph, required=True)

    def __init__(self, cog):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        
        name = self.name_input.value.strip()
        tags = extract_tags(self.tags_input.value.strip() + " " + self.code_input.value)
        code = self.code_input.value
        version = get_next_version(name)

        # Send Physical File to Storage Channel
        storage_channel = interaction.guild.get_channel(STORAGE_CHANNEL_ID)
        if not storage_channel:
            return await interaction.followup.send("❌ Storage Channel not found! Check IDs.", ephemeral=True)

        file_obj = discord.File(io.BytesIO(code.encode('utf-8')), filename=f"{name}_v{version}.py")
        
        embed = discord.Embed(title=f"📜 Script Backup: {name} [V{version}]", description=f"Tags: {tags}", color=discord.Color.dark_grey())
        backup_msg = await storage_channel.send(embed=embed, file=file_obj)

        # Save Metadata to SQLite
        cursor.execute("INSERT INTO dev_vault (type, name, content, tags, version, url, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
                       ('script', name, "Pasted Snippet", tags, version, backup_msg.jump_url, int(time.time())))
        db.commit()

        await interaction.followup.send(f"✅ **Script Saved!** Version `[V{version}]` stored safely. Tags: `{tags or 'None'}`", ephemeral=True)


# ==========================================
# 🗂️ UI NAVIGATION & PAGINATION
# ==========================================
class VaultBrowseView(discord.ui.View):
    def __init__(self, filter_type, tag_filter=None, page=0):
        super().__init__(timeout=None)
        self.filter_type = filter_type
        self.tag_filter = tag_filter
        self.page = page
        self.per_page = 5

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != DEV_ID:
            await interaction.response.send_message("❌ Access Denied.", ephemeral=True)
            return False
        return True

    async def generate_embed(self):
        query = "SELECT id, name, content, tags, domain, version, url, timestamp FROM dev_vault WHERE type = ?"
        params = [self.filter_type]

        if self.tag_filter:
            query += " AND tags LIKE ?"
            params.append(f"%{self.tag_filter}%")
            
        query += " ORDER BY id DESC"
        
        cursor.execute(query, tuple(params))
        all_items = cursor.fetchall()

        max_pages = max(0, (len(all_items) - 1) // self.per_page)
        self.page = max(0, min(self.page, max_pages))

        start = self.page * self.per_page
        page_items = all_items[start:start + self.per_page]

        titles = {'link': "🔗 Link Manager", 'script': "📜 Script Vault", 'note': "📝 Sticky Notes"}
        embed = discord.Embed(title=titles[self.filter_type], color=discord.Color.blurple())
        
        if self.tag_filter:
            embed.description = f"🔎 **Filtering by tag:** `{self.tag_filter}`"

        if not page_items:
            embed.description = (embed.description or "") + "\n\n*No entries found in this category.*"
        else:
            for item in page_items:
                i_id, name, content, tags, domain, version, url, ts = item
                time_str = f"<t:{ts}:R>"
                
                if self.filter_type == 'link':
                    embed.add_field(name=f"🌐 {name}", value=f"**Domain:** `{domain}`\n**URL:** [Click Here]({url})\n**Tags:** {tags}\n*Saved: {time_str}*", inline=False)
                elif self.filter_type == 'script':
                    embed.add_field(name=f"📜 {name} [V{version}]", value=f"**Source:** [Jump to File Backup]({url})\n**Tags:** {tags}\n*Saved: {time_str}*", inline=False)
                elif self.filter_type == 'note':
                    # Truncate content for display if too long
                    display_content = content if len(content) < 200 else content[:200] + "..."
                    embed.add_field(name=f"📌 Note #{i_id}", value=f"```\n{display_content}\n```**Tags:** {tags}\n*Saved: {time_str}*", inline=False)

        embed.set_footer(text=f"Page {self.page + 1} of {max_pages + 1} | Total: {len(all_items)}")
        
        # Update button states
        self.children[0].disabled = (self.page == 0)
        self.children[1].disabled = (self.page >= max_pages)
        
        return embed

    @discord.ui.button(label="◀ Prev", style=discord.ButtonStyle.secondary, row=0)
    async def prev_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page -= 1
        embed = await self.generate_embed()
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Next ▶", style=discord.ButtonStyle.secondary, row=0)
    async def next_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        embed = await self.generate_embed()
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="🏠 Back to Main", style=discord.ButtonStyle.danger, row=1)
    async def back_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=DevDashboardView.get_main_embed(), view=DevDashboardView(interaction.client.get_cog("DeveloperCog")))


class TagSearchModal(discord.ui.Modal, title="Search by Tag"):
    tag_input = discord.ui.TextInput(label="Enter Tag (e.g., #economy)", placeholder="#economy", required=True)

    def __init__(self, filter_type):
        super().__init__()
        self.filter_type = filter_type

    async def on_submit(self, interaction: discord.Interaction):
        tag = self.tag_input.value.strip().lower()
        if not tag.startswith('#'): tag = '#' + tag
        
        view = VaultBrowseView(self.filter_type, tag_filter=tag)
        embed = await view.generate_embed()
        await interaction.response.edit_message(embed=embed, view=view)


class AddEntrySelect(discord.ui.Select):
    def __init__(self, cog):
        self.cog = cog
        options = [
            discord.SelectOption(label="🔗 Save a Link", value="link", description="Bookmark a URL with smart domain parsing."),
            discord.SelectOption(label="📜 Save a Script Snippet", value="script", description="Paste code into the vault securely."),
            discord.SelectOption(label="📝 Save a Sticky Note", value="note", description="Jot down a bug, idea, or quick text.")
        ]
        super().__init__(placeholder="Select what you want to add...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        val = self.values[0]
        if val == "link":
            await interaction.response.send_modal(AddLinkModal(self.cog))
        elif val == "script":
            await interaction.response.send_modal(AddScriptModal(self.cog))
        elif val == "note":
            await interaction.response.send_modal(AddNoteModal(self.cog))


class DevDashboardView(discord.ui.View):
    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != DEV_ID:
            await interaction.response.send_message("❌ Access Denied.", ephemeral=True)
            return False
        return True

    @staticmethod
    def get_main_embed():
        embed = discord.Embed(title="🛡️ Developer Master Control", description="Welcome to your private vault. Select an archive to browse, or add a new entry.", color=discord.Color.dark_theme())
        embed.add_field(name="Storage Architecture", value="Metadata operates via `SQLite3`.\nPayloads deploy to `Storage Channel`.", inline=False)
        return embed

    @discord.ui.button(label="🔗 Links", style=discord.ButtonStyle.primary, row=0)
    async def btn_links(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = VaultBrowseView('link')
        embed = await view.generate_embed()
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="📜 Scripts", style=discord.ButtonStyle.primary, row=0)
    async def btn_scripts(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = VaultBrowseView('script')
        embed = await view.generate_embed()
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="📝 Notes", style=discord.ButtonStyle.primary, row=0)
    async def btn_notes(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = VaultBrowseView('note')
        embed = await view.generate_embed()
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="➕ Add Entry", style=discord.ButtonStyle.success, row=1)
    async def btn_add(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = discord.ui.View()
        
        # Add the interaction check to the inner view dynamically
        async def inner_check(i: discord.Interaction):
            return i.user.id == DEV_ID
        view.interaction_check = inner_check

        view.add_item(AddEntrySelect(self.cog))
        
        back_btn = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.danger)
        async def back_cb(i: discord.Interaction):
            await i.response.edit_message(embed=self.get_main_embed(), view=self)
        back_btn.callback = back_cb
        view.add_item(back_btn)

        await interaction.response.edit_message(embed=discord.Embed(title="➕ Add to Vault", color=discord.Color.green()), view=view)

    @discord.ui.button(label="🔍 Filter by Tag", style=discord.ButtonStyle.secondary, row=1)
    async def btn_search(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = discord.ui.View()
        
        async def inner_check(i: discord.Interaction):
            return i.user.id == DEV_ID
        view.interaction_check = inner_check

        async def link_cb(i): await i.response.send_modal(TagSearchModal('link'))
        async def script_cb(i): await i.response.send_modal(TagSearchModal('script'))
        async def note_cb(i): await i.response.send_modal(TagSearchModal('note'))
        
        l_btn = discord.ui.Button(label="Search Links", style=discord.ButtonStyle.primary); l_btn.callback = link_cb
        s_btn = discord.ui.Button(label="Search Scripts", style=discord.ButtonStyle.primary); s_btn.callback = script_cb
        n_btn = discord.ui.Button(label="Search Notes", style=discord.ButtonStyle.primary); n_btn.callback = note_cb
        
        view.add_item(l_btn); view.add_item(s_btn); view.add_item(n_btn)
        
        back_btn = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.danger)
        async def back_cb(i: discord.Interaction):
            await i.response.edit_message(embed=self.get_main_embed(), view=self)
        back_btn.callback = back_cb
        view.add_item(back_btn)

        await interaction.response.edit_message(embed=discord.Embed(title="🔍 Select Category to Filter", color=discord.Color.blue()), view=view)


# ==========================================
# 🤖 THE COG ARCHITECTURE
# ==========================================
class DeveloperCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="own", description="[Dev Only] Access your personal Super-Clipboard and Script Vault.")
    @app_commands.describe(file="Upload a physical script/file directly to the vault (Optional)", tags="Append tags to your file upload (e.g. #economy)")
    async def own_dashboard(self, interaction: discord.Interaction, file: discord.Attachment = None, tags: str = None):
        
        # ABSOLUTE SECURITY: Re-verified inside the command execution natively
        if interaction.user.id != DEV_ID:
            return await interaction.response.send_message("❌ **Security Exception:** Unauthorized access block enforced.", ephemeral=True)

        is_ephemeral = interaction.channel_id != OPERATION_CHANNEL_ID

        # ----------------------------------------------------
        # FILE UPLOAD BYPASS (If user attaches a file to command)
        # ----------------------------------------------------
        if file:
            await interaction.response.defer(ephemeral=is_ephemeral)
            
            name = file.filename
            extracted_tags = extract_tags(tags or "")
            version = get_next_version(name)

            storage_channel = interaction.guild.get_channel(STORAGE_CHANNEL_ID)
            if not storage_channel:
                return await interaction.followup.send("❌ **Error:** STORAGE_CHANNEL_ID is invalid or missing. Setup aborted.", ephemeral=True)

            # Re-upload to the secure storage channel
            file_bytes = await file.read()
            backup_file = discord.File(io.BytesIO(file_bytes), filename=f"[V{version}]_{name}")
            
            embed = discord.Embed(title=f"📜 Script Backup: {name} [V{version}]", description=f"Tags: {extracted_tags}", color=discord.Color.dark_grey())
            backup_msg = await storage_channel.send(embed=embed, file=backup_file)

            cursor.execute("INSERT INTO dev_vault (type, name, content, tags, version, url, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?)",
                           ('script', name, f"Direct File Upload ({file.size} bytes)", extracted_tags, version, backup_msg.jump_url, int(time.time())))
            db.commit()

            return await interaction.followup.send(f"✅ **File Securely Vaulted!** `{name} [V{version}]` has been synced to the Storage Channel.", ephemeral=is_ephemeral)

        # ----------------------------------------------------
        # STANDARD DASHBOARD ROUTING
        # ----------------------------------------------------
        embed = DevDashboardView.get_main_embed()
        view = DevDashboardView(self)
        
        await interaction.response.send_message(embed=embed, view=view, ephemeral=is_ephemeral)

async def setup(bot):
    await bot.add_cog(DeveloperCog(bot))