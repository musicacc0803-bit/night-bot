import discord
from discord.ext import commands, tasks
from discord import app_commands
import json
import io
import random
import asyncio
import time
import math

# ==========================================
# ⚙️ CONFIGURATION & IDs
# ==========================================
DB_SERVER_ID = 1278089202851909642       
DB_CAR_ASSETS_CHANNEL = 1495199553626837074 
DB_USER_DATA_CHANNEL = 1512017884669542541 
DB_LOG_CHANNEL_ID = 1513212801684865155
ALLOWED_CHANNEL_ID = 1394029988516462609 

CRATE_GIF = "https://images-ext-1.discordapp.net/external/pXnBSQlwQvda8flaGVbDir3l-gpkwlhX7whemwb1J7w/https/media.tenor.com/ou3J6scu25cAAAPo/acme-crate-multiversus.mp4"

RARITY_COLORS = {
    "Common": discord.Color.light_grey(),
    "Rare": discord.Color.blue(),
    "Epic": discord.Color.purple(),
    "Legendary": discord.Color.gold()
}

PART_RARITY_COLORS = {
    "OEM+": discord.Color.green(),
    "Aftermarket": discord.Color.blue(),
    "Forged": discord.Color.purple(),
    "Prototype": discord.Color.gold()
}

def is_allowed_channel():
    async def predicate(ctx):
        if ctx.channel.id == ALLOWED_CHANNEL_ID or ctx.guild.id == DB_SERVER_ID:
            return True
        raise commands.CheckFailure(f"Commands can only be used in <#{ALLOWED_CHANNEL_ID}>.")
    return commands.check(predicate)

def create_xp_bar(xp, required_xp, length=10):
    filled = int((xp / required_xp) * length)
    return "🟩" * filled + "⬛" * (length - filled)

def get_7digit_id():
    return str(random.randint(1000000, 9999999))

def calculate_pr(car_base_stats, equipped_parts_data):
    if not car_base_stats or car_base_stats.get("hp") is None:
        return None, None
        
    hp = car_base_stats.get("hp", 0)
    tq = car_base_stats.get("tq", 0)
    grp = car_base_stats.get("grp", 0)
    wgt = car_base_stats.get("wgt", 0)
    
    hp_mod = 1.0; tq_mod = 1.0; grp_mod = 1.0; wgt_flat = 0
    
    for part in equipped_parts_data:
        if not part: continue
        stats = part.get("stats", {})
        hp_mod += (stats.get("hp_pct", 0) / 100.0)
        tq_mod += (stats.get("tq_pct", 0) / 100.0)
        grp_mod += (stats.get("grp_pct", 0) / 100.0)
        wgt_flat += stats.get("wgt_flat", 0)
        
    final_hp = hp * hp_mod
    final_tq = tq * tq_mod
    final_grp = grp * grp_mod
    final_wgt = wgt + wgt_flat
    
    pr = (final_hp * 1.2) + (final_tq * 1.5) + (final_grp * 2.0) - (final_wgt * 0.1)
    return int(pr), {"hp": final_hp, "tq": final_tq, "grp": final_grp, "wgt": final_wgt}

# ==========================================
# 🎮 INTERACTIVE UI COMPONENTS
# ==========================================
class ShopDropdown(discord.ui.Select):
    def __init__(self, options, placeholder="🔍 Select a car from the catalog..."):
        super().__init__(placeholder=placeholder, min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        await self.view.dropdown_callback(interaction, self.values)

class ShopView(discord.ui.View):
    def __init__(self, cog, author, sorted_cars):
        super().__init__(timeout=120)
        self.cog = cog
        self.author = author
        self.sorted_cars = sorted_cars  
        self.page = 0
        self.selected_car_id = None
        
        self.dropdown = None
        self.buy_button = None
        self.prev_button = None
        self.next_button = None
        
        self.setup_ui()

    def setup_ui(self):
        self.clear_items()
        
        start = self.page * 25
        end = start + 25
        page_cars = self.sorted_cars[start:end]
        
        options = []
        for cid, info in page_cars:
            name = info.get('name', 'Unknown')[:25]
            desc = f"{info.get('price', 0)} 🪙 | {info.get('rarity', 'Common')}"
            options.append(discord.SelectOption(label=name, description=desc, value=cid, emoji="🚗"))
        
        if options:
            self.dropdown = ShopDropdown(options, placeholder=f"🔍 Catalog Page {self.page + 1}")
            self.add_item(self.dropdown)
        
        max_pages = (len(self.sorted_cars) - 1) // 25
        
        self.prev_button = discord.ui.Button(label="◀ Prev", style=discord.ButtonStyle.secondary, disabled=(self.page == 0), row=1)
        self.prev_button.callback = self.prev_page_callback
        self.add_item(self.prev_button)
        
        self.next_button = discord.ui.Button(label="Next ▶", style=discord.ButtonStyle.secondary, disabled=(self.page >= max_pages), row=1)
        self.next_button.callback = self.next_page_callback
        self.add_item(self.next_button)

        btn_label = "Select a Car First"
        if self.selected_car_id:
            car_info = self.cog.cars_db.get(self.selected_car_id)
            if car_info:
                btn_label = f"💳 Buy for {car_info.get('price', 0)} 🪙"
        
        self.buy_button = discord.ui.Button(style=discord.ButtonStyle.success, label=btn_label, disabled=(self.selected_car_id is None), row=1)
        self.buy_button.callback = self.buy_callback
        self.add_item(self.buy_button)

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user != self.author:
            await interaction.response.send_message("❌ This shop menu belongs to someone else.", ephemeral=True)
            return False
        return True

    async def prev_page_callback(self, interaction: discord.Interaction):
        self.page -= 1
        self.setup_ui()
        await interaction.response.edit_message(view=self)

    async def next_page_callback(self, interaction: discord.Interaction):
        self.page += 1
        self.setup_ui()
        await interaction.response.edit_message(view=self)

    async def dropdown_callback(self, interaction: discord.Interaction, values: list):
        self.selected_car_id = values[0]
        car_info = self.cog.cars_db.get(self.selected_car_id)
        
        if not car_info:
            return await interaction.response.send_message("❌ This car no longer exists.", ephemeral=True)
        
        self.setup_ui() 
        
        name = car_info.get('name', 'Unknown Car')
        rarity = car_info.get('rarity', 'Common')
        
        embed = discord.Embed(
            title=f"🏪 Dealership Showcase: {name}", 
            description=f"**ID:** `{self.selected_car_id}`\n**Rarity:** {rarity}\n**Price:** {car_info.get('price', 0)} 🪙", 
            color=RARITY_COLORS.get(rarity, discord.Color.blue())
        )
        
        if "image_url" in car_info and car_info["image_url"]:
            embed.set_image(url=car_info["image_url"])
        
        await interaction.response.edit_message(embed=embed, view=self)

    async def buy_callback(self, interaction: discord.Interaction):
        if not self.selected_car_id or self.selected_car_id not in self.cog.cars_db:
            return await interaction.response.send_message("❌ This car is unavailable.", ephemeral=True)
            
        car_info = self.cog.cars_db[self.selected_car_id]
        user_data = self.cog.get_user(interaction.user.id)
        price = car_info.get('price', 0)
        
        if user_data["coins"] < price:
            return await interaction.response.send_message(f"❌ You need **{price}** 🪙.", ephemeral=True)
            
        if len(user_data["inventory"]) >= user_data.get("garage_slots", 10):
            return await interaction.response.send_message("❌ Your garage is full! Buy a warehouse upgrade (`!buywarehouse`).", ephemeral=True)
            
        instance_id = get_7digit_id()
        
        user_data["coins"] -= price
        user_data["inventory"].append({
            "instance_id": instance_id,
            "car_id": self.selected_car_id,
            "from_crate": False,
            "impounded": False,
            "damaged": False,
            "equipped_parts": {"engine": None, "induction": None, "suspension": None, "tires": None, "chassis": None}
        })
        self.cog.save_user(interaction.user.id, user_data)
        
        embed = discord.Embed(title="🎉 Purchase Successful!", description=f"The keys to the **{car_info.get('name', 'Car')}** are yours!\nUnique ID: `{instance_id}`", color=discord.Color.green())
        if "image_url" in car_info and car_info["image_url"]:
            embed.set_image(url=car_info["image_url"])
            
        self.clear_items()
        await interaction.response.edit_message(embed=embed, view=None)

class GaragePagination(discord.ui.View):
    def __init__(self, cog, user, inventory, max_slots, start_index=0):
        super().__init__(timeout=120)
        self.cog = cog
        self.user = user
        self.inventory = inventory
        self.max_slots = max_slots
        self.index = start_index

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user != self.user:
            await interaction.response.send_message("❌ This garage panel belongs to someone else.", ephemeral=True)
            return False
        return True

    async def update_view(self, interaction: discord.Interaction, is_first_time=False, ctx=None):
        if not self.inventory:
            embed = discord.Embed(title="🚘 Garage Empty", description="Your garage is completely empty.", color=discord.Color.dark_grey())
            self.clear_items()
            if is_first_time and ctx:
                await ctx.send(embed=embed, view=None)
            else:
                await interaction.response.edit_message(embed=embed, view=None)
            return

        user_data = self.cog.get_user(self.user.id)
        car_item = self.inventory[self.index]
        instance_id = car_item.get("instance_id", "Unknown")
        car_id = car_item.get("car_id")
        from_crate = car_item.get("from_crate", False)
        impounded = car_item.get("impounded", False)
        damaged = car_item.get("damaged", False)
        
        car_info = self.cog.cars_db.get(car_id, {"name": "Unknown/Deleted Car", "rarity": "Common", "price": 0, "base_stats": None})
        rarity = car_info.get('rarity', 'Common')
        
        rate = 0.30 if from_crate else 0.70
        sell_value = int(car_info.get("price", 0) * rate)

        equipped_ids = car_item.get("equipped_parts", {})
        equipped_data = []
        for k, v in equipped_ids.items():
            if v:
                pt = next((p for p in user_data.get("parts_inventory", []) if p.get("instance_id") == v), None)
                if pt: equipped_data.append(pt)
                
        pr_val, final_stats = calculate_pr(car_info.get("base_stats"), equipped_data)
        if pr_val is None:
            pr_text = "[PR: N/A - Unverified]"
        else:
            pr_text = f"**PR: {pr_val}** (HP: {int(final_stats['hp'])} | TQ: {int(final_stats['tq'])} | GRP: {int(final_stats['grp'])} | WGT: {int(final_stats['wgt'])})"

        status_text = "🟢 Ready"
        embed_color = RARITY_COLORS.get(rarity, discord.Color.blue())
        
        if impounded:
            status_text = "🚨 **IMPOUNDED** (Retrieve with `!retrieve`)"
            embed_color = discord.Color.red()
        elif damaged:
            status_text = "🔥 **ENGINE BLOWN** (Rebuild with `!repair`)"
            embed_color = discord.Color.orange()

        embed = discord.Embed(
            title=f"🚘 {self.user.name}'s Garage", 
            color=embed_color
        )
        
        embed.description = (
            f"### **{car_info.get('name', 'Unknown Car')}**\n"
            f"**Model ID:** `{car_id}`\n"
            f"**Instance ID:** `{instance_id}`\n"
            f"**Status:** {status_text}\n"
            f"**Rarity:** {rarity}\n"
            f"{pr_text}\n"
            f"**Dealer Purchase Value:** {car_info.get('price', 0)} 🪙\n"
            f"**Dealership Return Rate:** {int(rate * 100)}% ({sell_value} 🪙)\n\n"
            f"*Car {self.index + 1} of {len(self.inventory)} (Capacity: {self.max_slots})*"
        )
        
        if "image_url" in car_info and car_info["image_url"]:
            embed.set_image(url=car_info["image_url"])
        else:
            embed.set_thumbnail(url=self.user.display_avatar.url)
        
        self.children[0].disabled = (self.index == 0)
        self.children[1].disabled = (self.index == 0)
        self.children[2].disabled = (self.index == len(self.inventory) - 1)
        self.children[3].disabled = (self.index == len(self.inventory) - 1)
        
        if is_first_time and ctx:
            await ctx.send(embed=embed, view=self)
        else:
            await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="⏪", style=discord.ButtonStyle.secondary, row=0)
    async def first_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.index = 0
        await self.update_view(interaction)

    @discord.ui.button(label="◀", style=discord.ButtonStyle.primary, row=0)
    async def prev_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.index -= 1
        await self.update_view(interaction)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.primary, row=0)
    async def next_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.index += 1
        await self.update_view(interaction)
        
    @discord.ui.button(label="⏩", style=discord.ButtonStyle.secondary, row=0)
    async def last_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.index = len(self.inventory) - 1
        await self.update_view(interaction)

    @discord.ui.button(label="💰 Sell Current Car", style=discord.ButtonStyle.danger, row=1)
    async def sell_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        user_id = self.user.id
        user_data = self.cog.get_user(user_id)
        
        car_item = self.inventory[self.index]
        instance_id = car_item.get("instance_id")
        car_id = car_item.get("car_id")
        from_crate = car_item.get("from_crate", False)
        impounded = car_item.get("impounded", False)
        
        if impounded:
            return await interaction.response.send_message("❌ This vehicle is impounded! Pay the release fee using `!retrieve` first.", ephemeral=True)

        car_info = self.cog.cars_db.get(car_id)
        if not car_info:
            user_data["inventory"] = [item for item in user_data["inventory"] if item.get("instance_id") != instance_id]
            self.cog.save_user(user_id, user_data)
            self.inventory = user_data["inventory"]
            self.index = max(0, self.index - 1)
            await interaction.response.send_message("⚠️ Cleaned invalid vehicle config.", ephemeral=True)
            return await self.update_view(interaction)

        rate = 0.30 if from_crate else 0.70
        price = car_info.get("price", 0)
        payout = int(price * rate)

        # Unbind parts so they aren't lost to the void
        equipped_ids = car_item.get("equipped_parts", {})
        for slot, part_id in equipped_ids.items():
            pass # Parts just stay in parts_inventory silently!

        user_data["inventory"] = [item for item in user_data["inventory"] if item.get("instance_id") != instance_id]
        user_data["coins"] += payout
        self.cog.save_user(user_id, user_data)
        
        self.inventory = user_data["inventory"]
        self.index = max(0, min(self.index, len(self.inventory) - 1))

        await interaction.response.defer()
        await interaction.followup.send(f"💰 Sold **{car_info.get('name', 'Car')}** back to dealership for **{payout}** 🪙! *(Equipped parts were safely unbolted)*", ephemeral=True)

        if not self.inventory:
            embed = discord.Embed(title="🚘 Garage Empty", description="Your garage is completely empty.", color=discord.Color.dark_grey())
            self.clear_items()
            await interaction.followup.edit_message(message_id=interaction.message.id, embed=embed, view=None)
        else:
            await self.update_view(interaction)

# ==========================================
# 🚨 POLICE PURSUIT VIEWS
# ==========================================
class PoliceRiskView(discord.ui.View):
    def __init__(self, cog, user_id, bet):
        super().__init__(timeout=30)
        self.cog = cog
        self.user_id = user_id
        self.bet = bet

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ This prompt isn't yours!", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="🟢 Low Risk (Felony Evasion)", style=discord.ButtonStyle.success)
    async def low_risk(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        self.stop()
        view = PolicePursuitView(self.cog, self.user_id, self.bet, penalty_ratio=0.10, reward_ratio=0.45)
        embed = discord.Embed(
            title="🚨 Pursuit Initiated [LOW RISK]!", 
            description=f"Patrol units are behind you! Will you flee or seek cover?\n\n"
                        f"💰 **Current Bet:** `{self.bet}` 🪙\n"
                        f"⚠️ **Reward Factor:** `45%`\n"
                        f"🛡️ **Impound Penalty if Busted:** `10%` of Wallet", 
            color=discord.Color.orange()
        )
        await interaction.edit_original_response(embed=embed, view=view)

    @discord.ui.button(label="🔴 High Risk (High-Speed Pursuit)", style=discord.ButtonStyle.danger)
    async def high_risk(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        self.stop()
        view = PolicePursuitView(self.cog, self.user_id, self.bet, penalty_ratio=0.50, reward_ratio=1.0)
        embed = discord.Embed(
            title="🚨 Pursuit Initiated [HIGH RISK]!", 
            description=f"The Highway Patrol is authorized to use lethal force!\n\n"
                        f"💰 **Current Bet:** `{self.bet}` 🪙\n"
                        f"⚠️ **Reward Factor:** `100%`\n"
                        f"💀 **Impound Penalty if Busted:** `50%` of Wallet", 
            color=discord.Color.red()
        )
        await interaction.edit_original_response(embed=embed, view=view)

class PolicePursuitView(discord.ui.View):
    def __init__(self, cog, user_id, bet, penalty_ratio, reward_ratio):
        super().__init__(timeout=45)
        self.cog = cog
        self.user_id = user_id
        self.bet = bet
        self.penalty_ratio = penalty_ratio
        self.reward_ratio = reward_ratio
        self.round = 1
        self.potential_winnings = int(bet * reward_ratio)
        
    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ This pursuit isn't yours!", ephemeral=True)
            return False
        return True

    def get_bust_chance(self):
        chances = {1: 15, 2: 30, 3: 50, 4: 75}
        return chances.get(self.round, 90)

    async def process_evasion(self, interaction, method_name):
        chance = self.get_bust_chance()
        roll = random.randint(1, 100)
        
        if roll <= chance:
            self.stop()
            user_data = self.cog.get_user(self.user_id)
            fine = int(user_data["coins"] * self.penalty_ratio)
            user_data["coins"] = max(0, user_data["coins"] - fine)
            self.cog.save_user(self.user_id, user_data)
            
            embed = discord.Embed(
                title="🚨 BUSTED!", 
                description=f"The police boxed you in and impounded your car!\n\n"
                            f"💸 **Wager Lost:** {self.bet} 🪙\n"
                            f"❌ **Impound Fine Penalty:** -{fine:,} 🪙 *({int(self.penalty_ratio*100)}% of your total balance)*\n"
                            f"🪙 **New Balance:** {user_data['coins']:,} 🪙", 
                color=discord.Color.red()
            )
            await interaction.response.edit_message(embed=embed, view=None)
        else:
            self.round += 1
            multiplier = 1.0 + (self.round * 0.5) 
            self.potential_winnings = int((self.bet * multiplier) * self.reward_ratio)
            
            embed = discord.Embed(
                title=f"🚔 Evasion Round {self.round - 1} Successful!",
                description=f"You successfully {method_name}!\n\n"
                            f"💰 **Current Winnings Pot:** `{self.potential_winnings:,}` 🪙\n"
                            f"🚨 **Next Round Bust Chance:** `{self.get_bust_chance()}%`",
                color=discord.Color.green()
            )
            await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="🏃 Flee", style=discord.ButtonStyle.success, row=0)
    async def flee_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.process_evasion(interaction, "sped through the highway units")

    @discord.ui.button(label="🙈 Hide", style=discord.ButtonStyle.success, row=0)
    async def hide_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.process_evasion(interaction, "slipped behind an industrial warehouse")

    @discord.ui.button(label="💰 Cash Out", style=discord.ButtonStyle.danger, row=1)
    async def cash_out_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        user_data = self.cog.get_user(self.user_id)
        user_data["coins"] += self.potential_winnings
        self.cog.save_user(self.user_id, user_data)
        
        embed = discord.Embed(
            title="💰 Clean Escape!",
            description=f"You shook off the local heat completely!\n\n"
                        f"🏆 **Winnings Claimed:** `{self.potential_winnings:,}` 🪙\n"
                        f"🪙 **New Balance:** {user_data['coins']:,} 🪙",
            color=discord.Color.gold()
        )
        await interaction.response.edit_message(embed=embed, view=None)

# ==========================================
# 🏁 THE GRAND PRIX SYSTEM VIEWS
# ==========================================
RACE_CLASSES = {
    "street": {"name": "🟢 Street Class", "pr": 300, "laps_mult": 1.0, "entry": 500, "win": 3000, "tow": 250},
    "pro-am": {"name": "🔵 Pro-Am Class", "pr": 600, "laps_mult": 1.5, "entry": 2500, "win": 10000, "tow": 1250},
    "elite": {"name": "🟣 Elite Class", "pr": 900, "laps_mult": 2.0, "entry": 7500, "win": 25000, "tow": 3750},
    "outlaw": {"name": "🔴 Outlaw Class", "pr": 1200, "laps_mult": 2.5, "entry": 15000, "win": 65000, "tow": 7500}
}

class GrandPrixLobby(discord.ui.View):
    def __init__(self, cog, user_id, valid_cars):
        super().__init__(timeout=120)
        self.cog = cog
        self.user_id = user_id
        
        self.selected_class = None
        self.selected_car_id = None
        self.selected_tires = None
        
        # 1. Class Dropdown
        class_opts = [discord.SelectOption(label=c["name"], description=f"Entry: {c['entry']} 🪙 | PR Req: {c['pr']}+", value=k) for k, c in RACE_CLASSES.items()]
        self.class_sel = discord.ui.Select(placeholder="🏆 Select Race Class...", options=class_opts, custom_id="gp_class")
        self.class_sel.callback = self.update_state
        self.add_item(self.class_sel)
        
        # 2. Car Dropdown
        car_opts = []
        for c in valid_cars[:25]:
            info = cog.cars_db.get(c["car_id"], {"name": "Unknown"})
            car_opts.append(discord.SelectOption(label=f"{info['name'][:20]} [{c['instance_id'][:6]}]", value=c["instance_id"], emoji="🚘"))
        self.car_sel = discord.ui.Select(placeholder="🚘 Select Vehicle...", options=car_opts, custom_id="gp_car")
        self.car_sel.callback = self.update_state
        self.add_item(self.car_sel)
        
        # 3. Tire Dropdown
        tire_opts = [
            discord.SelectOption(label="Soft Slicks", description="Massive Grip, Shreds fast.", value="soft", emoji="🔴"),
            discord.SelectOption(label="Hard Compounds", description="Lower Grip, Lasts forever.", value="hard", emoji="⚪"),
            discord.SelectOption(label="Wet Treads", description="Godlike in rain, melts on dry.", value="wet", emoji="🔵")
        ]
        self.tire_sel = discord.ui.Select(placeholder="🛞 Select Tire Strategy...", options=tire_opts, custom_id="gp_tires")
        self.tire_sel.callback = self.update_state
        self.add_item(self.tire_sel)

        # 4. Launch Button
        self.launch_btn = discord.ui.Button(label="Waiting for setup...", style=discord.ButtonStyle.secondary, disabled=True, row=3)
        self.launch_btn.callback = self.start_race
        self.add_item(self.launch_btn)

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ This is not your lobby.", ephemeral=True)
            return False
        return True

    async def update_state(self, interaction: discord.Interaction):
        if interaction.data["custom_id"] == "gp_class": self.selected_class = self.class_sel.values[0]
        if interaction.data["custom_id"] == "gp_car": self.selected_car_id = self.car_sel.values[0]
        if interaction.data["custom_id"] == "gp_tires": self.selected_tires = self.tire_sel.values[0]
        
        if self.selected_class and self.selected_car_id and self.selected_tires:
            cfg = RACE_CLASSES[self.selected_class]
            user = self.cog.get_user(self.user_id)
            if user["coins"] < cfg["entry"]:
                self.launch_btn.label = f"Insufficient Funds ({cfg['entry']} 🪙)"
                self.launch_btn.style = discord.ButtonStyle.danger
            else:
                self.launch_btn.disabled = False
                self.launch_btn.label = f"🏁 PAY {cfg['entry']} 🪙 & START RACE"
                self.launch_btn.style = discord.ButtonStyle.success
                
        await interaction.response.edit_message(view=self)

    async def start_race(self, interaction: discord.Interaction):
        user = self.cog.get_user(self.user_id)
        cfg = RACE_CLASSES[self.selected_class]
        user["coins"] -= cfg["entry"]
        self.cog.save_user(self.user_id, user)
        
        car_data = next((c for c in user["inventory"] if c["instance_id"] == self.selected_car_id), None)
        base_info = self.cog.cars_db.get(car_data["car_id"])
        
        # Resolve Equipped Parts & PR
        equipped_data = []
        for v in car_data.get("equipped_parts", {}).values():
            if v:
                pt = next((p for p in user.get("parts_inventory", []) if p.get("instance_id") == v), None)
                if pt: equipped_data.append(pt)
        pr_val, final_stats = calculate_pr(base_info.get("base_stats"), equipped_data)

        # Track & Weather Setup
        track_key = random.choice(list(self.cog.tracks_db.keys()))
        track = self.cog.tracks_db[track_key]
        weathers = ["Clear", "Rain", "Snow", "Fog", "Overcast"]
        weather = track.get("climate_bias", "Clear") if random.random() < 0.6 else random.choice(weathers)
        total_laps = int(track.get("base_laps", 5) * cfg["laps_mult"])

        state = {
            "class_id": self.selected_class, "track": track, "weather": weather, 
            "laps": total_laps, "current_lap": 1, "position": 5, 
            "engine_temp": 0, "tire_wear": 100.0, "focus": 3,
            "pr": pr_val, "stats": final_stats, "tires": self.selected_tires, "car_inst": self.selected_car_id
        }

        self.stop()
        view = GrandPrixActiveView(self.cog, self.user_id, state)
        await view.render_frame(interaction, is_first=True)

class GrandPrixActiveView(discord.ui.View):
    def __init__(self, cog, user_id, state):
        super().__init__(timeout=300)
        self.cog = cog
        self.user_id = user_id
        self.state = state
        self.current_event = self.roll_event()

    def roll_event(self):
        sector = random.choice(self.state["track"].get("sector_pool", ["any"]))
        w = self.state["weather"]
        valid = [e for e in self.cog.events_db.values() if (e.get("trigger_sector") in [sector, "any"]) and (e.get("trigger_weather") in [w, "any"])]
        return random.choice(valid) if valid else list(self.cog.events_db.values())[0]

    def get_ui_bars(self):
        # Temp Bar
        t = self.state["engine_temp"]
        temp_icons = ["🟩","🟩","🟨","🟥","🟥"]
        temp_str = "".join(temp_icons[:t]) + "⬛" * (5-t)
        
        # Tire Bar
        tw = max(0, int(self.state["tire_wear"] / 20))
        tire_str = "🟩" * tw + "⬛" * (5-tw)
        
        # Focus Bar
        f = self.state["focus"]
        focus_str = "🟦" * f + "⬛" * (3-f)
        
        # Position Tracker
        pos = self.state["position"]
        track_vis = ["═"] * 8
        if 1 <= pos <= 8: track_vis[pos-1] = "🏎️"
        track_str = "🏁 " + "".join(track_vis) + " 🚩"
        
        return temp_str, tire_str, focus_str, track_str

    async def render_frame(self, interaction: discord.Interaction, is_first=False, event_result_text=None, dnf=False, win=False):
        cls_info = RACE_CLASSES[self.state["class_id"]]
        
        if dnf or win:
            self.clear_items()
            embed = discord.Embed(title=f"🏁 GRAND PRIX FINISH: {self.state['track']['name']}", color=discord.Color.gold() if win else discord.Color.red())
            
            if dnf:
                embed.description = f"💥 **CATASTROPHIC FAILURE!**\n\n{event_result_text}\n\n**Penalty:** Entry Fee Lost + {cls_info['tow']:,} 🪙 Tow Fee applied. Vehicle requires Engine Rebuild."
            else:
                winnings = cls_info["win"]
                notes = []
                
                # Underdog Bonus
                if self.state["pr"] <= cls_info["pr"] - 300:
                    winnings = int(winnings * 1.75)
                    notes.append("🏆 **David vs Goliath Bonus!** (+75% Payout for huge PR deficit!)")
                
                # Flawless Bonus
                if self.state["engine_temp"] == 0 and self.state["tire_wear"] > 20:
                    user = self.cog.get_user(self.user_id)
                    user["coins"] += cls_info["entry"]
                    notes.append(f"🧠 **Tactical Mastermind!** (Entry Fee {cls_info['entry']:,} 🪙 Refunded & Earned 1x Parts Crate!)")
                    # Grant a crate item
                    user["parts_inventory"].append({"instance_id": str(random.randint(1000000,9999999)), "part_type": "engine", "name": "Flawless Forged Part", "rarity": "Forged", "stats": {"hp_pct": 15}})
                    self.cog.save_user(self.user_id, user)

                embed.description = f"{event_result_text}\n\n🥇 **YOU WON THE RACE!**\n💰 **Payout:** `{winnings:,}` 🪙\n" + "\n".join(notes)
                
                user = self.cog.get_user(self.user_id)
                user["coins"] += winnings
                self.cog.save_user(self.user_id, user)

            if is_first: await interaction.response.send_message(embed=embed)
            else: await interaction.followup.edit_message(message_id=interaction.message.id, embed=embed, view=None)
            return

        temp_str, tire_str, focus_str, track_str = self.get_ui_bars()
        
        embed = discord.Embed(
            title=f"🏎️ GRAND PRIX: {self.state['track']['name']}", 
            description=f"**[ LAP {self.state['current_lap']} / {self.state['laps']} ]** 🌤️ {self.state['weather']} - 🌡️ {self.state['track']['base_temp_f']}°F\n"
                        f"**P{self.state['position']}** {track_str}",
            color=discord.Color.blue()
        )
        
        embed.add_field(name="📊 LIVE TELEMETRY", value=f"🌡️ **Engine Temp:** `[{temp_str}]`\n🛞 **Tire Wear ({self.state['tires'].title()}):** `[{tire_str}]` ({int(self.state['tire_wear'])}%)\n🧠 **Focus:** `[{focus_str}]`\n⚖️ **Specs:** `PR {self.state['pr']} | HP {int(self.state['stats']['hp'])} | WGT {int(self.state['stats']['wgt'])}`", inline=False)
        
        if event_result_text:
            embed.add_field(name="⏮️ Last Action", value=f"*{event_result_text}*", inline=False)
            
        embed.add_field(name="⚠️ TRACK EVENT INCOMING", value=f"**{self.current_event['prompt']}**\n*(Dominant Stat: {self.current_event['dominant_stat'].upper()})*", inline=False)

        if is_first: await interaction.response.send_message(embed=embed, view=self)
        else: await interaction.followup.edit_message(message_id=interaction.message.id, embed=embed, view=self)

    async def process_turn(self, interaction, action):
        await interaction.response.defer()
        
        # Animation
        anim_embed = discord.Embed(title="⚙️ SHIFTING GEARS & EXECUTING MANEUVER...", color=discord.Color.dark_grey())
        anim_embed.set_image(url="https://i.imgur.com/vHq4R7J.jpeg") # Generic race blur
        await interaction.followup.edit_message(message_id=interaction.message.id, embed=anim_embed, view=None)
        await asyncio.sleep(1.2)

        s = self.state
        e = self.current_event
        res_text = ""
        dnf = False

        # Tire Modifiers
        t_mult = 1.0; w_mult = 1.0
        if s["tires"] == "soft": t_mult = 1.3; w_mult = 2.5
        elif s["tires"] == "hard": t_mult = 0.8; w_mult = 0.4
        elif s["tires"] == "wet":
            if s["weather"] == "Rain": t_mult = 1.5; w_mult = 0.8
            else: t_mult = 0.6; w_mult = 3.0

        # Action Execution
        if action == "throttle":
            if s["engine_temp"] >= 5:
                # ENGINE BLOWOUT DNF
                dnf = True
                res_text = "🔥 **ENGINE EXPLOSION!** You pushed the redline too hard with a maxed temperature! Rods went through the block!"
                user = self.cog.get_user(self.user_id)
                user["coins"] = max(0, user["coins"] - RACE_CLASSES[s["class_id"]]["tow"])
                car = next((c for c in user["inventory"] if c["instance_id"] == s["car_inst"]), None)
                if car: car["damaged"] = True
                self.cog.save_user(self.user_id, user)
            else:
                s["engine_temp"] += 2
                s["tire_wear"] -= (15 * w_mult)
                stat_val = s["stats"].get(e["dominant_stat"], 0) * t_mult
                if stat_val > 500: # Success threshold
                    s["position"] = max(1, s["position"] - 1)
                    res_text = e["success_text"] + " (Pushed hard! Temp spiked!)"
                else:
                    res_text = e["fail_text"] + " (Lacked the power to execute.)"
                    
        elif action == "defend":
            s["tire_wear"] -= (8 * w_mult)
            if s["stats"]["wgt"] > 2500: # Heavy car wins defense
                res_text = "🛡️ You block the racing line perfectly using your heavy chassis! Position maintained."
            else:
                s["position"] = min(8, s["position"] + 1)
                res_text = "🛡️ You tried to block, but your light car was bullied off the apex! Dropped a spot."
                
        elif action == "coast":
            s["engine_temp"] = 0
            s["position"] = min(8, s["position"] + 1)
            res_text = "🧊 You lift off the throttle, catching cool air. Engine cooled entirely, but you lost a position!"
            
        elif action == "apex":
            s["focus"] -= 1
            s["engine_temp"] += 1
            s["tire_wear"] -= (10 * w_mult)
            if s["stats"]["grp"] * t_mult > 500 and s["tire_wear"] > 20:
                s["position"] = max(1, s["position"] - 1)
                res_text = "⚡ Perfect late apex! You dive inside and steal the position!"
            else:
                res_text = "⚡ You botched the divebomb! Tires locked up!"
                
        elif action == "pit":
            s["tire_wear"] = 100.0
            s["engine_temp"] = 0
            s["focus"] = 3
            s["position"] = min(8, s["position"] + 2)
            res_text = "🛠️ BOX BOX! Perfect pit stop. Temps 0, Tires 100%, Focus maxed! Dropped 2 spots."

        # Clamp Values
        s["engine_temp"] = min(5, s["engine_temp"])
        s["tire_wear"] = max(0.0, s["tire_wear"])
        
        # Check Win / Next Lap
        s["current_lap"] += 1
        win = False
        
        if s["tire_wear"] <= 0 and not dnf:
            dnf = True
            res_text += "\n💥 **TIRE BLOWOUT!** You rode on rims and crashed into the wall!"
            user = self.cog.get_user(self.user_id)
            user["coins"] = max(0, user["coins"] - RACE_CLASSES[s["class_id"]]["tow"])
            self.cog.save_user(self.user_id, user)

        if not dnf and s["current_lap"] > s["laps"]:
            if s["position"] == 1: win = True
            else:
                dnf = True # Technically just a loss, handled via DNF screen for simplicity
                res_text += f"\n❌ **RACE OVER.** You crossed the line in P{s['position']}. Only 1st place gets the payout."
                
        self.current_event = self.roll_event()
        await self.render_frame(interaction, event_result_text=res_text, dnf=dnf, win=win)

    @discord.ui.button(label="🔥 Throttle Out", style=discord.ButtonStyle.danger, row=0)
    async def btn_throttle(self, interaction, button): await self.process_turn(interaction, "throttle")

    @discord.ui.button(label="🛡️ Hold Line", style=discord.ButtonStyle.secondary, row=0)
    async def btn_defend(self, interaction, button): await self.process_turn(interaction, "defend")

    @discord.ui.button(label="🧊 Coast", style=discord.ButtonStyle.primary, row=0)
    async def btn_coast(self, interaction, button): await self.process_turn(interaction, "coast")

    @discord.ui.button(label="⚡ Late Apex (-1 Focus)", style=discord.ButtonStyle.success, row=1)
    async def btn_apex(self, interaction, button):
        if self.state["focus"] < 1: return await interaction.response.send_message("❌ Out of Focus!", ephemeral=True)
        await self.process_turn(interaction, "apex")

    @discord.ui.button(label="🛠️ BOX BOX (Pit Stop)", style=discord.ButtonStyle.danger, row=1)
    async def btn_pit(self, interaction, button): await self.process_turn(interaction, "pit")

# ==========================================
# 📦 CRATE HUB & PARTS VIEWS
# ==========================================
class CrateHubView(discord.ui.View):
    def __init__(self, cog, user_id):
        super().__init__(timeout=60)
        self.cog = cog
        self.user_id = user_id

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ This is not your crate menu.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="📦 Vehicle Crate (35,000 🪙)", style=discord.ButtonStyle.primary, emoji="🏎️")
    async def btn_vehicle(self, interaction: discord.Interaction, button: discord.ui.Button):
        user = self.cog.get_user(self.user_id)
        if user["coins"] < 35000:
            return await interaction.response.send_message("❌ You do not have **35,000** 🪙.", ephemeral=True)
        if len(user["inventory"]) >= user.get("garage_slots", 10): 
            return await interaction.response.send_message("❌ Your garage is full! Upgrade via `!buywarehouse`.", ephemeral=True)

        user["coins"] -= 35000
        self.cog.save_user(self.user_id, user)
        self.stop()
        await interaction.response.defer()

        # Generate Original Vehicle Crate Logic
        drop_roll = random.randint(1, 100)
        tier_roll = random.randint(1, 100)
        
        if tier_roll <= 75: 
            tier, tier_emoji, color = "Common", "⚪", RARITY_COLORS["Common"]
        elif tier_roll <= 95: 
            tier, tier_emoji, color = "Rare", "🟢", RARITY_COLORS["Rare"]
        elif tier_roll <= 99: 
            tier, tier_emoji, color = "Epic", "🔵", RARITY_COLORS["Epic"]
        else: 
            tier, tier_emoji, color = "Legendary", "🟣", RARITY_COLORS["Legendary"]

        if drop_roll <= 60: drop_type, item_emoji = "Money", "💵"
        elif drop_roll <= 90: drop_type, item_emoji = "XP", "🌟"
        else: drop_type, item_emoji = "Car", "🏎️"

        anim_embed = discord.Embed(title="⚙️ ROLLING CONVEYOR...", color=discord.Color.dark_grey())
        def gen_filler(): return f"[{random.choice(['⚪','🟢','🔵','🟣'])}{random.choice(['💵','🌟','🏎️'])}]"
        target_str = f"{tier_emoji}{item_emoji}"
        
        f1 = f"⚙️ ROLLING CONVEYOR...\n▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬\n{gen_filler()} ➖ {gen_filler()} ➖ {gen_filler()} ➖ {gen_filler()} ➖ {gen_filler()}\n🔺\n▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬"
        f2 = f"⚙️ ROLLING CONVEYOR...\n▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬\n{gen_filler()} ➖ {gen_filler()} ➖ {gen_filler()} ➖ {gen_filler()} ➖ {gen_filler()}\n🔺\n▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬"
        f3 = f"⚙️ ROLLING CONVEYOR...\n▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬\n{gen_filler()} ➖ {gen_filler()} ➖ 》{target_str}《 ➖ {gen_filler()} ➖ {gen_filler()}\n🔺\n▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬"

        anim_embed.description = f1
        anim_msg = await interaction.followup.send(embed=anim_embed)
        await asyncio.sleep(0.8)
        anim_embed.description = f2
        await anim_msg.edit(embed=anim_embed)
        await asyncio.sleep(1.0)
        anim_embed.title = "🎉 CRATE OPENED!"
        anim_embed.description = f3
        anim_embed.color = color
        await anim_msg.edit(embed=anim_embed)
        await asyncio.sleep(1.2)

        result_embed = discord.Embed(title=f"🎉 Decryption Complete! [{tier}]", color=color)

        if drop_type == "Money":
            payouts = {"Common": (1000, 1500), "Rare": (2000, 3000), "Epic": (4000, 6000), "Legendary": (10000, 15000)}
            payout = random.randint(*payouts[tier])
            user = self.cog.get_user(self.user_id)
            user["coins"] += payout
            self.cog.save_user(self.user_id, user)
            result_embed.description = f"🪙 Decrypted standard coin matrix core!\n\n**Awarded:** `{payout:,}` 🪙\n**Tier Class:** {tier}"

        elif drop_type == "XP":
            xps = {"Common": 150, "Rare": 300, "Epic": 750, "Legendary": 2000}
            result_embed.description = f"⚡ Captured progression core bytes!\n\n**XP Gain:** `+{xps[tier]}` XP\n**Tier Class:** {tier}"
            # Safe call, missing context for full Add_xp but we manually add
            user = self.cog.get_user(self.user_id)
            user["xp"] += xps[tier]
            self.cog.save_user(self.user_id, user)

        else:
            eligible = [c for c in self.cog.cars_db.values() if c.get("rarity") == tier]
            if not eligible: eligible = list(self.cog.cars_db.values())
            eligible_sorted = sorted(eligible, key=lambda x: x.get("price", 0))
            weights = [1.0 / (i + 1) ** 3 for i in range(len(eligible_sorted))]
            pulled_car = random.choices(eligible_sorted, weights=weights, k=1)[0]
            instance_id = get_7digit_id()
            
            user = self.cog.get_user(self.user_id)
            user["inventory"].append({
                "instance_id": instance_id, "car_id": pulled_car["id"],
                "from_crate": True, "impounded": False, "damaged": False,
                "equipped_parts": {"engine": None, "induction": None, "suspension": None, "tires": None, "chassis": None}
            })
            self.cog.save_user(self.user_id, user)
            
            result_embed.description = f"🚘 **{pulled_car.get('name')}** has been added to your garage!\n\n**Rarity Rank:** {tier}\n**Vehicle Instance ID:** `{instance_id}`\n⚠️ *Resell Notice: Crate prize returns 30% of standard value.*"
            if "image_url" in pulled_car and pulled_car["image_url"]:
                result_embed.set_image(url=pulled_car["image_url"])

        await anim_msg.delete()
        await interaction.followup.send(embed=result_embed)


    @discord.ui.button(label="🔧 Parts Crate (10,000 🪙)", style=discord.ButtonStyle.secondary, emoji="⚙️")
    async def btn_parts(self, interaction: discord.Interaction, button: discord.ui.Button):
        user = self.cog.get_user(self.user_id)
        if user["coins"] < 10000:
            return await interaction.response.send_message("❌ You do not have **10,000** 🪙.", ephemeral=True)
            
        user["coins"] -= 10000
        self.cog.save_user(self.user_id, user)
        self.stop()
        await interaction.response.defer()

        anim_embed = discord.Embed(title="🔍 X-RAY SCANNER INITIATED...", description="Scanning crate manifest...", color=discord.Color.dark_grey())
        anim_msg = await interaction.followup.send(embed=anim_embed)
        await asyncio.sleep(1.5)

        # 1. Rarity Roll
        r = random.randint(1, 100)
        if r <= 60: box_rarity = "OEM+"
        elif r <= 85: box_rarity = "Aftermarket"
        elif r <= 97: box_rarity = "Forged"
        else: box_rarity = "Prototype"

        color = PART_RARITY_COLORS[box_rarity]
        box_emoji = {"OEM+": "🟩", "Aftermarket": "🟦", "Forged": "🟪", "Prototype": "🟨"}[box_rarity]

        anim_embed.title = f"📦 {box_emoji} {box_rarity.upper()} PARTS BOX GOTTEN!"
        anim_embed.description = "Analyzing internal layout multiplier..."
        anim_embed.color = color
        await anim_msg.edit(embed=anim_embed)
        await asyncio.sleep(1.5)

        # 2. Multiplier Roll
        m = random.randint(1, 100)
        multiplier = 1
        if box_rarity == "OEM+": multiplier = 3 if m<=60 else (2 if m<=90 else 1)
        elif box_rarity == "Aftermarket": multiplier = 3 if m<=15 else (2 if m<=75 else 1)
        elif box_rarity == "Forged": multiplier = 3 if m<=5 else (2 if m<=30 else 1)
        elif box_rarity == "Prototype": multiplier = 2 if m<=5 else 1

        anim_embed.description = f"**Multiplier Locked:** `{multiplier}x` Drops Detected!\nExtracting hardware..."
        await anim_msg.edit(embed=anim_embed)
        await asyncio.sleep(1.5)

        # 3. Generate Parts
        part_types = ["engine", "induction", "suspension", "tires", "chassis"]
        part_names = {
            "engine": ["Forged V6 Block", "Titanium V8 Internals", "High-Flow ECU", "Race Cams"],
            "induction": ["Twin Turbo Kit", "Procharger System", "Supercharger Bolt-On", "High-Flow Intake"],
            "suspension": ["Track Coilovers", "Air Ride System", "Stiffened Sway Bars"],
            "tires": ["Racing Slicks", "Sport Compound", "Drag Radials"],
            "chassis": ["Carbon Fiber Hood", "Stripped Interior", "Tubular Chassis"]
        }

        generated_parts = []
        user = self.cog.get_user(self.user_id)

        for _ in range(multiplier):
            ptype = random.choice(part_types)
            pname = random.choice(part_names[ptype])
            pid = get_7digit_id()
            
            stats = {}
            if box_rarity == "OEM+": boost = round(random.uniform(2.0, 5.0), 1)
            elif box_rarity == "Aftermarket": boost = round(random.uniform(6.0, 10.0), 1)
            elif box_rarity == "Forged": boost = round(random.uniform(11.0, 18.0), 1)
            else: boost = round(random.uniform(19.0, 30.0), 1)

            if ptype == "engine": stats["hp_pct"] = boost
            elif ptype == "induction": stats["tq_pct"] = boost; stats["hp_pct"] = boost * 0.5; stats["wgt_flat"] = random.randint(50, 150)
            elif ptype == "suspension": stats["grp_pct"] = boost
            elif ptype == "tires": stats["grp_pct"] = boost; stats["tq_pct"] = boost * 0.3
            elif ptype == "chassis": stats["wgt_flat"] = -random.randint(100, 300)

            # Trade-offs for Forged/Prototype
            if box_rarity in ["Forged", "Prototype"]:
                pen = round(random.uniform(1.0, 5.0) if box_rarity=="Prototype" else random.uniform(1.0, 2.0), 1)
                if ptype == "engine": stats["wgt_flat"] += random.randint(20, 80)
                elif ptype == "suspension": stats["tq_pct"] = -pen

            part_obj = {
                "instance_id": pid,
                "part_type": ptype,
                "name": f"{box_rarity} {pname}",
                "rarity": box_rarity,
                "stats": stats
            }
            generated_parts.append(part_obj)
            user["parts_inventory"].append(part_obj)

        self.cog.save_user(self.user_id, user)

        res_desc = f"**Box Rarity:** {box_rarity} {box_emoji}\n**Loot Multiplier:** `{multiplier}x`\n\n"
        for p in generated_parts:
            s_text = ", ".join([f"{k}: {v}" for k,v in p["stats"].items()])
            res_desc += f"🔧 `{p['instance_id']}` **{p['name']}**\n└ *{s_text}*\n\n"

        res_embed = discord.Embed(title="🎉 Extract Complete!", description=res_desc, color=color)
        await anim_msg.delete()
        await interaction.followup.send(embed=res_embed)


# ==========================================
# 🔧 TUNING BAY VIEWS
# ==========================================
class TuningCarDropdown(discord.ui.Select):
    def __init__(self, cars, cog):
        options = []
        for c in cars[:25]:
            cinfo = cog.cars_db.get(c["car_id"], {"name": "Unknown"})
            options.append(discord.SelectOption(label=f"{cinfo['name']} [{c['instance_id']}]", value=c["instance_id"], emoji="🚘"))
        super().__init__(placeholder="Select a vehicle to tune...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        await self.view.select_car(interaction, self.values[0])

class TuningPartDropdown(discord.ui.Select):
    def __init__(self, parts, slot_name):
        options = []
        for p in parts[:25]:
            s_text = ", ".join([f"{k}:{v}" for k,v in p["stats"].items()])
            options.append(discord.SelectOption(label=f"{p['name']} [{p['instance_id']}]", description=s_text[:100], value=p['instance_id'], emoji="🔧"))
        options.append(discord.SelectOption(label="[ Revert to Factory Stock ]", value="REMOVE", emoji="🗑️"))
        super().__init__(placeholder=f"Select {slot_name.capitalize()} part...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        await self.view.apply_part(interaction, self.values[0])

class TuningBayView(discord.ui.View):
    def __init__(self, cog, user_id):
        super().__init__(timeout=120)
        self.cog = cog
        self.user_id = user_id
        self.selected_car_id = None
        self.selected_slot = None
        
        user = self.cog.get_user(self.user_id)
        cars = [c for c in user.get("inventory", []) if not c.get("impounded", False)]
        if cars:
            self.add_item(TuningCarDropdown(cars, self.cog))
            
    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ This tuning bay belongs to someone else.", ephemeral=True)
            return False
        return True

    async def select_car(self, interaction: discord.Interaction, car_inst_id: str):
        self.selected_car_id = car_inst_id
        await self.render_car(interaction)

    async def render_car(self, interaction: discord.Interaction):
        user = self.cog.get_user(self.user_id)
        car = next((c for c in user["inventory"] if c["instance_id"] == self.selected_car_id), None)
        if not car: return await interaction.response.send_message("Error: Car not found.", ephemeral=True)

        cinfo = self.cog.cars_db.get(car["car_id"], {"name": "Unknown", "base_stats": None})
        
        equipped = car.get("equipped_parts", {})
        equipped_data = []
        part_display = ""
        
        for slot in ["engine", "induction", "suspension", "tires", "chassis"]:
            pid = equipped.get(slot)
            if pid:
                pt = next((p for p in user.get("parts_inventory", []) if p.get("instance_id") == pid), None)
                if pt:
                    equipped_data.append(pt)
                    part_display += f"**{slot.capitalize()}:** {pt['name']} `[{pid}]`\n"
                else:
                    part_display += f"**{slot.capitalize()}:** [ Empty - Factory Stock ]\n"
            else:
                part_display += f"**{slot.capitalize()}:** [ Empty - Factory Stock ]\n"

        pr_val, final_stats = calculate_pr(cinfo.get("base_stats"), equipped_data)
        if pr_val is None:
            stats_display = "*Base stats unavailable. PR calculation failed.*"
        else:
            stats_display = f"**Performance Rating:** `PR {pr_val}`\n" \
                            f"**HP:** {int(final_stats['hp'])} | **TQ:** {int(final_stats['tq'])} | **GRP:** {int(final_stats['grp'])} | **WGT:** {int(final_stats['wgt'])} lbs"

        embed = discord.Embed(title=f"🔧 Tuning Bay: {cinfo['name']}", description=f"{stats_display}\n\n**Equipped Setup:**\n{part_display}", color=discord.Color.blue())
        
        self.clear_items()
        
        # Add buttons for slots
        for slot in ["engine", "induction", "suspension", "tires", "chassis"]:
            btn = discord.ui.Button(label=f"Mod {slot.capitalize()}", style=discord.ButtonStyle.secondary, custom_id=f"tune_{slot}")
            btn.callback = self.make_slot_callback(slot)
            self.add_item(btn)

        # Back button
        back = discord.ui.Button(label="Select Different Car", style=discord.ButtonStyle.danger, row=1)
        back.callback = self.back_to_cars
        self.add_item(back)

        await interaction.response.edit_message(embed=embed, view=self)

    def make_slot_callback(self, slot):
        async def callback(interaction: discord.Interaction):
            self.selected_slot = slot
            user = self.cog.get_user(self.user_id)
            
            # Find unequipped parts for this slot
            equipped_ids = set()
            for c in user["inventory"]:
                for v in c.get("equipped_parts", {}).values():
                    if v: equipped_ids.add(v)
                    
            available = [p for p in user.get("parts_inventory", []) if p["part_type"] == slot and p["instance_id"] not in equipped_ids]
            
            self.clear_items()
            if available:
                self.add_item(TuningPartDropdown(available, slot))
            else:
                self.add_item(discord.ui.Button(label="No available parts in inventory.", disabled=True))
                
            back = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.danger, row=1)
            back.callback = self.cancel_slot
            self.add_item(back)
            
            await interaction.response.edit_message(view=self)
        return callback

    async def cancel_slot(self, interaction: discord.Interaction):
        await self.render_car(interaction)

    async def back_to_cars(self, interaction: discord.Interaction):
        self.clear_items()
        user = self.cog.get_user(self.user_id)
        cars = [c for c in user.get("inventory", []) if not c.get("impounded", False)]
        self.add_item(TuningCarDropdown(cars, self.cog))
        await interaction.response.edit_message(embed=discord.Embed(title="🔧 Tuning Bay", description="Select a car to tune."), view=self)

    async def apply_part(self, interaction: discord.Interaction, part_id: str):
        user = self.cog.get_user(self.user_id)
        if user["coins"] < 30:
            return await interaction.response.send_message("❌ You lack the **30 🪙** Labor Fee to install parts.", ephemeral=True)

        user["coins"] -= 30
        car = next((c for c in user["inventory"] if c["instance_id"] == self.selected_car_id), None)
        
        if part_id == "REMOVE":
            car["equipped_parts"][self.selected_slot] = None
        else:
            car["equipped_parts"][self.selected_slot] = part_id

        self.cog.save_user(self.user_id, user)
        await interaction.response.send_message(f"✅ Labor performed! Reconfigured {self.selected_slot}. Paid 30 🪙.", ephemeral=True)
        await self.render_car(interaction) # re-renders the base view without closing interaction. Edit original instead.

# ==========================================
# 🏁 RESTORED UI VIEWS
# ==========================================
class TriviaView(discord.ui.View):
    def __init__(self, cog, user_id, question_data):
        super().__init__(timeout=20)
        self.cog = cog
        self.user_id = user_id
        self.correct_answer = question_data["correct"]
        
        answers = [question_data["correct"], question_data["wrong1"]]
        if question_data.get("wrong2"): answers.append(question_data["wrong2"])
        if question_data.get("wrong3"): answers.append(question_data["wrong3"])
        random.shuffle(answers)
        
        for ans in answers:
            btn = discord.ui.Button(label=ans, style=discord.ButtonStyle.primary)
            btn.callback = self.create_callback(ans)
            self.add_item(btn)

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ Not your trivia question!", ephemeral=True)
            return False
        return True

    def create_callback(self, answer):
        async def button_callback(interaction: discord.Interaction):
            await interaction.response.defer()
            for child in self.children: child.disabled = True
            
            if answer == self.correct_answer:
                user_data = self.cog.get_user(self.user_id)
                user_data["coins"] += 600
                self.cog.save_user(self.user_id, user_data)
                
                embed = discord.Embed(title="✅ Correct!", description=f"You earned **600** 🪙!", color=discord.Color.green())
                await interaction.edit_original_response(embed=embed, view=self)
                await self.cog.add_xp(interaction, self.user_id, 40)
            else:
                embed = discord.Embed(title="❌ Incorrect!", description=f"The right answer was **{self.correct_answer}**.", color=discord.Color.red())
                await interaction.edit_original_response(embed=embed, view=self)
                
        return button_callback


class DriftTrialView(discord.ui.View):
    def __init__(self, cog, user_id, sequence, base_payout, xp_reward):
        super().__init__(timeout=15)
        self.cog = cog
        self.user_id = user_id
        self.sequence = sequence
        self.payout = base_payout
        self.xp_reward = xp_reward
        self.user_input = []
        
    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ This drift trial isn't yours!", ephemeral=True)
            return False
        return True

    async def process_input(self, interaction, emoji):
        self.user_input.append(emoji)
        step = len(self.user_input)
        
        if self.user_input != self.sequence[:step]:
            self.stop()
            embed = discord.Embed(title="💥 Crash!", description="You lost traction and crashed! Drift Trial failed.", color=discord.Color.red())
            return await interaction.response.edit_message(embed=embed, view=None)
            
        if len(self.user_input) == len(self.sequence):
            self.stop()
            user_data = self.cog.get_user(self.user_id)
            multiplier = 1.0 + (user_data.get("job_xp", 0) * 0.01)
            payout = int(self.payout * multiplier)
            user_data["coins"] += payout
            self.cog.save_user(self.user_id, user_data)
            
            embed = discord.Embed(title="🏆 Perfect Drift!", description=f"You cleared the line beautifully!\nAwarded: **{payout}** 🪙", color=discord.Color.green())
            await interaction.response.edit_message(embed=embed, view=None)
            await self.cog.add_xp(interaction, self.user_id, self.xp_reward)
        else:
            progress_str = " ".join(self.user_input) + " " + " ".join(["❓" for _ in range(len(self.sequence) - step)])
            embed = discord.Embed(title="🏎️ Drift Trial Active", description=f"Match the path:\n**{progress_str}**", color=discord.Color.orange())
            await interaction.response.edit_message(embed=embed)

    @discord.ui.button(emoji="⬅️", style=discord.ButtonStyle.primary)
    async def left_btn(self, interaction: discord.Interaction, button: discord.ui.Button): await self.process_input(interaction, "⬅️")

    @discord.ui.button(emoji="⬆️", style=discord.ButtonStyle.primary)
    async def up_btn(self, interaction: discord.Interaction, button: discord.ui.Button): await self.process_input(interaction, "⬆️")

    @discord.ui.button(emoji="➡️", style=discord.ButtonStyle.primary)
    async def right_btn(self, interaction: discord.Interaction, button: discord.ui.Button): await self.process_input(interaction, "➡️")

    @discord.ui.button(emoji="⬇️", style=discord.ButtonStyle.primary)
    async def down_btn(self, interaction: discord.Interaction, button: discord.ui.Button): await self.process_input(interaction, "⬇️")


class ChallengeButtons(discord.ui.View):
    def __init__(self, challenger, target, timeout=60):
        super().__init__(timeout=timeout)
        self.challenger = challenger
        self.target = target
        self.accepted = None

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user != self.target:
            await interaction.response.send_message("❌ This prompt is not for you.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Accept challenge", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.accepted = True
        self.stop()
        await interaction.response.defer()

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.accepted = False
        self.stop()
        await interaction.response.defer()


class RouletteChoiceButtons(discord.ui.View):
    def __init__(self, player_a, player_b, timeout=60):
        super().__init__(timeout=timeout)
        self.player_a = player_a
        self.player_b = player_b
        self.choices = {player_a.id: None, player_b.id: None}

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user not in [self.player_a, self.player_b]:
            await interaction.response.send_message("❌ You are not participating in this game.", ephemeral=True)
            return False
        return True

    async def check_choices(self, interaction: discord.Interaction):
        if self.choices[self.player_a.id] and self.choices[self.player_b.id]:
            self.stop()
            try: await interaction.response.defer()
            except discord.InteractionResponded: pass
        else:
            await interaction.response.send_message(f"✅ You locked in your color choice!", ephemeral=True)

    @discord.ui.button(label="🔴 Red", style=discord.ButtonStyle.danger)
    async def red_choice(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.choices[interaction.user.id] = "Red"
        await self.check_choices(interaction)

    @discord.ui.button(label="⚫ Black", style=discord.ButtonStyle.secondary)
    async def black_choice(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.choices[interaction.user.id] = "Black"
        await self.check_choices(interaction)

    @discord.ui.button(label="🟢 Green", style=discord.ButtonStyle.success)
    async def green_choice(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.choices[interaction.user.id] = "Green"
        await self.check_choices(interaction)


class SmuggleRouteDropdown(discord.ui.Select):
    def __init__(self, options):
        super().__init__(placeholder="🗺️ Choose your delivery route...", min_values=1, max_values=1, options=options)
    async def callback(self, interaction: discord.Interaction):
        await self.view.route_callback(interaction, self.values[0])

class SmuggleCarDropdown(discord.ui.Select):
    def __init__(self, options):
        super().__init__(placeholder="🚘 Choose a vehicle for the run...", min_values=1, max_values=1, options=options)
    async def callback(self, interaction: discord.Interaction):
        await self.view.car_callback(interaction, self.values[0])

class SmuggleView(discord.ui.View):
    def __init__(self, cog, author, eligible_cars):
        super().__init__(timeout=120)
        self.cog = cog
        self.author = author
        self.eligible_cars = eligible_cars
        
        self.selected_route = None
        self.selected_instance_id = None
        
        route_options = [
            discord.SelectOption(label="Alleyways (Safe)", description="90% success | Low Payout | 5m duration", value="alleyways", emoji="🏘️"),
            discord.SelectOption(label="Main Streets (Risky)", description="50% success | Med Payout | 15m duration", value="main_streets", emoji="🛣️"),
            discord.SelectOption(label="The Highway (Extreme)", description="20% success | Massive Payout | 30m duration", value="highway", emoji="🏎️")
        ]
        self.add_item(SmuggleRouteDropdown(route_options))
        
        car_options = []
        for item in eligible_cars[:24]:
            instance_id = item["instance_id"]
            car_info = cog.cars_db.get(item["car_id"], {"name": "Unknown"})
            car_options.append(discord.SelectOption(label=f"{car_info.get('name', 'Unknown')} ({instance_id[:10]})", value=instance_id, emoji="🚘"))
            
        if car_options:
            self.add_item(SmuggleCarDropdown(car_options))
            
        self.launch_button = discord.ui.Button(style=discord.ButtonStyle.success, label="Complete Selections", disabled=True, row=2)
        self.launch_button.callback = self.launch_callback
        self.add_item(self.launch_button)

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user != self.author:
            await interaction.response.send_message("❌ This delivery planner isn't yours.", ephemeral=True)
            return False
        return True

    async def route_callback(self, interaction: discord.Interaction, route: str):
        self.selected_route = route
        await self.update_state(interaction)

    async def car_callback(self, interaction: discord.Interaction, instance_id: str):
        self.selected_instance_id = instance_id
        await self.update_state(interaction)

    async def update_state(self, interaction: discord.Interaction):
        if self.selected_route and self.selected_instance_id:
            self.launch_button.disabled = False
            self.launch_button.label = "🚀 Launch Smuggle Mission"
        await interaction.response.edit_message(view=self)

    async def launch_callback(self, interaction: discord.Interaction):
        user_data = self.cog.get_user(self.author.id)
        
        car_item = next((item for item in user_data["inventory"] if item.get("instance_id") == self.selected_instance_id), None)
        if not car_item:
            return await interaction.response.send_message("❌ Selected vehicle no longer exists.", ephemeral=True)
        if car_item.get("impounded", False):
            return await interaction.response.send_message("❌ That vehicle is impounded!", ephemeral=True)
        if car_item.get("damaged", False):
            return await interaction.response.send_message("❌ That vehicle needs its engine rebuilt! (`!repair`)", ephemeral=True)

        now = time.time()
        
        routes_config = {
            "alleyways": {"duration": 300, "payout": 1000, "success": 90},
            "main_streets": {"duration": 900, "payout": 3500, "success": 50},
            "highway": {"duration": 1800, "payout": 12000, "success": 20}
        }
        
        cfg = routes_config[self.selected_route]
        
        user_data["active_smuggle"] = {
            "instance_id": self.selected_instance_id,
            "route": self.selected_route,
            "end_time": int(now + cfg["duration"]),
            "payout": cfg["payout"],
            "success_rate": cfg["success"]
        }
        
        self.cog.save_user(self.author.id, user_data)
        
        embed = discord.Embed(
            title="📦 Smuggler's Run Initiated!",
            description=f"Your driver loaded the cargo and headed for **{self.selected_route.replace('_', ' ').capitalize()}**.\n\n"
                        f"⏱️ **Duration:** `{cfg['duration'] // 60}m` (Unlocks <t:{int(now + cfg['duration'])}:R>)\n"
                        f"💰 **Expected Return:** {cfg['payout']:,} 🪙\n"
                        f"⚠️ *The vehicle will be locked until the mission is processed.*",
            color=discord.Color.orange()
        )
        self.clear_items()
        await interaction.response.edit_message(embed=embed, view=None)

# ==========================================
# 🤖 ENTERPRISE DATABASE ARCHITECTURE
# ==========================================
class EconomyCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.cars_db = {}
        self.users_db = {}
        self.trivia_db = []
        self.chopshop_words = []
        
        # --- NEW GRAND PRIX DATABASES ---
        self.tracks_db = {}
        self.events_db = {}
        self.tracks_msg_id = None
        self.events_msg_id = None
        self.sync_pending_tracks = False
        self.sync_pending_events = False
        # --------------------------------
        
        self.cars_msg_id = None
        self.users_msg_id = None
        self.trivia_msg_id = None
        self.chopshop_msg_id = None
        
        self.sync_pending_cars = False
        self.sync_pending_users = False
        self.sync_pending_trivia = False
        self.sync_pending_chopshop = False

    async def cog_load(self):
        await self.load_databases()
        self.auto_sync.start() 
        print("✅ Dual JSON Database Online!")

    async def cog_unload(self):
        self.auto_sync.cancel()
        await self.force_save()

    async def load_databases(self):
        asset_channel = self.bot.get_channel(DB_CAR_ASSETS_CHANNEL)
        if asset_channel:
            async for msg in asset_channel.history(limit=50):
                if msg.attachments and msg.attachments[0].filename == "cars_db.json":
                    try:
                        file_bytes = await msg.attachments[0].read()
                        self.cars_db = json.loads(file_bytes.decode('utf-8'))
                        self.cars_msg_id = msg.id
                        
                        # NULL FALLBACK: Inject base_stats if missing
                        for cid, cinfo in self.cars_db.items():
                            if "base_stats" not in cinfo:
                                cinfo["base_stats"] = {"hp": None, "tq": None, "grp": None, "wgt": None}
                                self.sync_pending_cars = True
                    except Exception: pass
                elif msg.attachments and msg.attachments[0].filename == "trivia_db.json":
                    try:
                        file_bytes = await msg.attachments[0].read()
                        self.trivia_db = json.loads(file_bytes.decode('utf-8'))
                        self.trivia_msg_id = msg.id
                    except Exception: pass
                elif msg.attachments and msg.attachments[0].filename == "chopshop_db.json":
                    try:
                        file_bytes = await msg.attachments[0].read()
                        self.chopshop_words = json.loads(file_bytes.decode('utf-8'))
                        self.chopshop_msg_id = msg.id
                    except Exception: pass
                elif msg.attachments and msg.attachments[0].filename == "tracks_db.json":
                    try:
                        self.tracks_db = json.loads((await msg.attachments[0].read()).decode('utf-8'))
                        self.tracks_msg_id = msg.id
                    except Exception: pass
                elif msg.attachments and msg.attachments[0].filename == "events_db.json":
                    try:
                        self.events_db = json.loads((await msg.attachments[0].read()).decode('utf-8'))
                        self.events_msg_id = msg.id
                    except Exception: pass

        # --- DEFAULT GRAND PRIX INJECTION (If files are missing) ---
        if not self.tracks_db:
            self.tracks_db = {
                "tokyo_express": {"name": "Tokyo Expressway", "description": "Endless high-speed highways.", "base_laps": 8, "climate_bias": "Clear", "base_temp_f": 70, "sector_pool": ["long_straight", "tunnel", "sweeping_curve"]},
                "alpine_pass": {"name": "The Alpine Pass", "description": "Brutal, icy mountain descent.", "base_laps": 5, "climate_bias": "Snow", "base_temp_f": 30, "sector_pool": ["hairpin", "cliff_edge", "s_curves"]}
            }
            self.sync_pending_tracks = True
            
        if not self.events_db:
            self.events_db = {
                "e1": {"trigger_sector": "long_straight", "trigger_weather": "any", "prompt": "The track opens up! The rival drops a gear to pass!", "dominant_stat": "hp", "success_text": "Your turbo spools! You absolutely gap them!", "fail_text": "You lacked top-end speed. They slipstream past."},
                "e2": {"trigger_sector": "hairpin", "trigger_weather": "Rain", "prompt": "Approaching a tight hairpin! The rival is sliding into your line!", "dominant_stat": "grp", "success_text": "Tires bite the wet asphalt perfectly! You carve the inside line.", "fail_text": "Understeer! You slide outside and lose momentum!"},
                "e3": {"trigger_sector": "any", "trigger_weather": "any", "prompt": "A sharp S-curve approaches fast!", "dominant_stat": "tq", "success_text": "You punch out of the corner with massive torque!", "fail_text": "You bog down exiting the corner."}
            }
            self.sync_pending_events = True
        # -----------------------------------------------------------

        if not self.chopshop_words:
            self.chopshop_words = ["ENGINE", "EXHAUST", "TURBO", "RADIATOR", "SPOILER", "TRANSMISSION", "SUSPENSION"]
            self.sync_pending_chopshop = True

        user_channel = self.bot.get_channel(DB_USER_DATA_CHANNEL)
        if user_channel:
            async for msg in user_channel.history(limit=50):
                if msg.attachments and msg.attachments[0].filename == "users_db.json":
                    try:
                        file_bytes = await msg.attachments[0].read()
                        self.users_db = json.loads(file_bytes.decode('utf-8'))
                        self.users_msg_id = msg.id
                        break
                    except Exception: pass

        if asset_channel:
            try:
                async for msg in asset_channel.history(limit=500):
                    if msg.content.startswith("CAR_ID:") and msg.attachments:
                        cid = msg.content.split(":")[1].strip()
                        if cid in self.cars_db:
                            self.cars_db[cid]["image_url"] = msg.attachments[0].url
            except Exception as e:
                pass

        await self.force_save()

    async def force_save(self):
        asset_channel = self.bot.get_channel(DB_CAR_ASSETS_CHANNEL)
        user_channel = self.bot.get_channel(DB_USER_DATA_CHANNEL)

        if self.sync_pending_tracks and asset_channel:
            json_str = json.dumps(self.tracks_db, indent=4)
            file = discord.File(io.BytesIO(json_str.encode('utf-8')), filename="tracks_db.json")
            new_msg = await asset_channel.send(content="💾 **Tracks Database**", file=file)
            if self.tracks_msg_id:
                try:
                    old_msg = await asset_channel.fetch_message(self.tracks_msg_id)
                    await old_msg.delete()
                except discord.NotFound: pass
            self.tracks_msg_id = new_msg.id
            self.sync_pending_tracks = False

        if self.sync_pending_events and asset_channel:
            json_str = json.dumps(self.events_db, indent=4)
            file = discord.File(io.BytesIO(json_str.encode('utf-8')), filename="events_db.json")
            new_msg = await asset_channel.send(content="💾 **Events Database**", file=file)
            if self.events_msg_id:
                try:
                    old_msg = await asset_channel.fetch_message(self.events_msg_id)
                    await old_msg.delete()
                except discord.NotFound: pass
            self.events_msg_id = new_msg.id
            self.sync_pending_events = False

        if self.sync_pending_cars and asset_channel:
            json_str = json.dumps(self.cars_db, indent=4)
            file = discord.File(io.BytesIO(json_str.encode('utf-8')), filename="cars_db.json")
            new_msg = await asset_channel.send(content="💾 **Cars Database**", file=file)
            if self.cars_msg_id:
                try:
                    old_msg = await asset_channel.fetch_message(self.cars_msg_id)
                    await old_msg.delete()
                except discord.NotFound: pass
            self.cars_msg_id = new_msg.id
            self.sync_pending_cars = False

        if self.sync_pending_trivia and asset_channel:
            json_str = json.dumps(self.trivia_db, indent=4)
            file = discord.File(io.BytesIO(json_str.encode('utf-8')), filename="trivia_db.json")
            new_msg = await asset_channel.send(content="💾 **Trivia Database**", file=file)
            if self.trivia_msg_id:
                try:
                    old_msg = await asset_channel.fetch_message(self.trivia_msg_id)
                    await old_msg.delete()
                except discord.NotFound: pass
            self.trivia_msg_id = new_msg.id
            self.sync_pending_trivia = False

        if self.sync_pending_chopshop and asset_channel:
            json_str = json.dumps(self.chopshop_words, indent=4)
            file = discord.File(io.BytesIO(json_str.encode('utf-8')), filename="chopshop_db.json")
            new_msg = await asset_channel.send(content="💾 **Chop Shop Words**", file=file)
            if self.chopshop_msg_id:
                try:
                    old_msg = await asset_channel.fetch_message(self.chopshop_msg_id)
                    await old_msg.delete()
                except discord.NotFound: pass
            self.chopshop_msg_id = new_msg.id
            self.sync_pending_chopshop = False

        if self.sync_pending_users and user_channel:
            json_str = json.dumps(self.users_db, indent=4)
            file = discord.File(io.BytesIO(json_str.encode('utf-8')), filename="users_db.json")
            new_msg = await user_channel.send(content="💾 **Users Database**", file=file)
            if self.users_msg_id:
                try:
                    old_msg = await user_channel.fetch_message(self.users_msg_id)
                    await old_msg.delete()
                except discord.NotFound: pass
            self.users_msg_id = new_msg.id
            self.sync_pending_users = False

    @tasks.loop(seconds=15)
    async def auto_sync(self):
        await self.force_save()

    def queue_save_cars(self): self.sync_pending_cars = True
    def queue_save_users(self): self.sync_pending_users = True
    def queue_save_trivia(self): self.sync_pending_trivia = True
    def queue_save_chopshop(self): self.sync_pending_chopshop = True

    def apply_job_decay(self, user):
        if not user.get("current_job"):
            return False
        now = time.time()
        last_work = user.get("last_work", 0)
        if last_work == 0:
            return False
        
        hours_passed = int((now - last_work) // 3600)
        if hours_passed > 0:
            old_xp = user.get("job_xp", 0)
            decay = min(old_xp, hours_passed)
            if decay > 0:
                user["job_xp"] = old_xp - decay
                user["last_work"] += decay * 3600
                return True
        return False

    def get_user(self, user_id: int):
        uid = str(user_id)
        if uid not in self.users_db:
            self.users_db[uid] = {
                "coins": 500, "inventory": [], "parts_inventory": [], "xp": 0, "level": 1, 
                "last_daily": 0, "streak": 0, "last_work": 0,
                "current_job": None, "job_xp": 0, "last_crate": 0, "last_chopshop": 0,
                "last_race": 0, "last_drift": 0, "last_police": 0, "last_mechanic": 0,
                "active_smuggle": None
            }
            self.queue_save_users()
        else:
            user = self.users_db[uid]
            defaults = {
                "xp": 0, "level": 1, "last_daily": 0, "streak": 0, 
                "last_work": 0, "current_job": None, "job_xp": 0,
                "last_crate": 0, "last_chopshop": 0, "parts_inventory": [],
                "last_race": 0, "last_drift": 0, "last_police": 0, "last_mechanic": 0,
                "active_smuggle": None
            }
            updated = False
            for key, val in defaults.items():
                if key not in user:
                    user[key] = val
                    updated = True
            
            if self.apply_job_decay(user):
                updated = True
            
            # SILENT MIGRATION TO 7-DIGIT IDs and EQUIPPED PARTS INJECTION
            if "inventory" in user and isinstance(user["inventory"], list):
                migrated_inv = []
                for item in user["inventory"]:
                    if isinstance(item, str):
                        migrated_inv.append({
                            "instance_id": get_7digit_id(),
                            "car_id": item,
                            "from_crate": False,
                            "impounded": False,
                            "damaged": False,
                            "equipped_parts": {"engine": None, "induction": None, "suspension": None, "tires": None, "chassis": None}
                        })
                        updated = True
                    else:
                        if "instance_id" not in item or str(item["instance_id"]).startswith("inst_") or not str(item["instance_id"]).isdigit():
                            item["instance_id"] = get_7digit_id()
                            updated = True
                        if "from_crate" not in item:
                            item["from_crate"] = False
                            updated = True
                        if "impounded" not in item:
                            item["impounded"] = False
                            updated = True
                        if "equipped_parts" not in item:
                            item["equipped_parts"] = {"engine": None, "induction": None, "suspension": None, "tires": None, "chassis": None}
                            updated = True
                        if "damaged" not in item:
                            item["damaged"] = False
                            updated = True
                        migrated_inv.append(item)
                
                if updated:
                    user["inventory"] = migrated_inv

            if updated:
                self.queue_save_users()
                
        return self.users_db[uid]

    def save_user(self, user_id: int, data: dict):
        self.users_db[str(user_id)] = data
        self.queue_save_users()

    async def add_xp(self, arg, user_id: int, amount: int):
        channel = arg.channel
        user_mention = arg.user.mention if hasattr(arg, 'user') else arg.author.mention
        
        user = self.get_user(user_id)
        user["xp"] += amount
        required_xp = 1000 + (user["level"] * 250)
        
        if user["xp"] >= required_xp:
            user["xp"] -= required_xp
            user["level"] += 1
            user["coins"] += user["level"] * 1500
            
            # Garage Slot Upgrade logic of +1 garage slot every 5 levels
            if user["level"] % 5 == 0:
                user["garage_slots"] += 1
                
            self.save_user(user_id, user)
            
            lvl_embed = discord.Embed(
                title="🆙 LEVEL UP!", 
                description=f"Congratulations {user_mention}!\nYou are now **Level {user['level']}**!\n\n**Rewards:**\n💰 +{user['level'] * 1500} Coins\n🏢 +{1 if user['level'] % 5 == 0 else 0} Garage Slot", 
                color=discord.Color.gold()
            )
            await channel.send(embed=lvl_embed)
        else:
            self.save_user(user_id, user)

    async def log_prefix_admin_action(self, ctx, action: str, details: str):
        log_channel = self.bot.get_channel(DB_LOG_CHANNEL_ID)
        if log_channel:
            embed = discord.Embed(title=f"🛠️ Admin Action: {action}", description=details, color=discord.Color.red(), timestamp=discord.utils.utcnow())
            embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
            await log_channel.send(embed=embed)

    def check_admin_prefix(self, ctx):
        is_admin = getattr(ctx.author.guild_permissions, 'administrator', False)
        is_secret = ctx.author.id == 1023657798875226114
        return is_admin or is_secret

    def check_admin_interaction(self, interaction: discord.Interaction):
        is_admin = getattr(interaction.user.guild_permissions, 'administrator', False)
        is_secret = interaction.user.id == 1023657798875226114
        return is_admin or is_secret

    # ==========================================
    # 👑 ADMIN COMMANDS (Prefix & Slash)
    # ==========================================
    @app_commands.command(name="update_carlist", description="[Admin] Overwrite the existing local car database with a new JSON configuration.")
    @app_commands.describe(json_str="Raw JSON string structure", json_file="Attach a valid JSON file to load")
    async def update_carlist_slash(self, interaction: discord.Interaction, json_str: str = None, json_file: discord.Attachment = None):
        if not self.check_admin_interaction(interaction):
            return await interaction.response.send_message("❌ This command is restricted to server administrators.", ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        data = None

        if json_file:
            if not json_file.filename.endswith(".json"):
                return await interaction.followup.send("❌ Error: Attached file must be a `.json` configuration file.")
            try:
                file_bytes = await json_file.read()
                data = json.loads(file_bytes.decode('utf-8'))
            except Exception as e:
                return await interaction.followup.send(f"❌ Failed to parse JSON file structure: `{e}`")
        elif json_str:
            cleaned = json_str.strip()
            if cleaned.startswith("```json"): cleaned = cleaned[7:]
            elif cleaned.startswith("```"): cleaned = cleaned[3:]
            if cleaned.endswith("```"): cleaned = cleaned[:-3]
            cleaned = cleaned.strip()
            try:
                data = json.loads(cleaned)
            except Exception as e:
                return await interaction.followup.send(f"❌ Failed to parse inline JSON block: `{e}`")
        else:
            return await interaction.followup.send("❌ Error: You must paste a JSON string or upload a JSON attachment.")

        if not isinstance(data, dict):
            return await interaction.followup.send("❌ Error: JSON structure must map unique Car IDs as key-value configurations.")

        # Ensure base stats inject on load
        for cid, cinfo in data.items():
            if "base_stats" not in cinfo:
                cinfo["base_stats"] = {"hp": None, "tq": None, "grp": None, "wgt": None}

        self.cars_db = data
        self.queue_save_cars()
        await self.force_save()
        
        log_channel = self.bot.get_channel(DB_LOG_CHANNEL_ID)
        if log_channel:
            embed = discord.Embed(title="🛠️ Admin Action: Carlist Overwritten", description=f"Catalog completely refreshed. Total Registered Models: {len(data)}", color=discord.Color.red(), timestamp=discord.utils.utcnow())
            embed.set_author(name=interaction.user.name, icon_url=interaction.user.display_avatar.url)
            await log_channel.send(embed=embed)

        await interaction.followup.send(f"✅ Overwrite successful! Loaded **{len(data)}** registered car entries.")

    @commands.command(name="reset")
    async def reset_db_profile(self, ctx, target: discord.Member):
        if not self.check_admin_prefix(ctx):
            return await ctx.send("❌ Admin permissions required to invoke database hard reset.", delete_after=5)
            
        uid = str(target.id)
        if uid in self.users_db:
            del self.users_db[uid]
            self.queue_save_users()
            
            await self.log_prefix_admin_action(ctx, "Profile Wiped", f"Hard reset performed on {target.mention} database record lines.")
            await ctx.send(f"⚠️ **Database Hard Reset Completed** on {target.mention} data values. All states were overwritten.")
        else:
            await ctx.send("❌ Target user does not hold a saved active database profile line.")

    @commands.command(name="addcar")
    async def addcar(self, ctx, price: int, rarity: str, hp: int, tq: int, grp: int, wgt: int, *, name: str):
        if not self.check_admin_prefix(ctx) or ctx.guild.id != DB_SERVER_ID:
            return await ctx.send("❌ Admin command restricted to the DB server.", delete_after=5)

        if not ctx.message.attachments:
            return await ctx.send("❌ You must attach a car image directly to your command.", delete_after=5)

        rarity_val = rarity.capitalize()
        if rarity_val not in ["Common", "Rare", "Epic", "Legendary"]:
            return await ctx.send("❌ Invalid rarity. Choose: Common, Rare, Epic, Legendary.", delete_after=5)

        image = ctx.message.attachments[0]
        
        while True:
            car_id = str(random.randint(1000, 9999))
            if car_id not in self.cars_db: break

        asset_channel = self.bot.get_channel(DB_CAR_ASSETS_CHANNEL)
        image_bytes = await image.read()
        file = discord.File(fp=io.BytesIO(image_bytes), filename=image.filename)
        msg = await asset_channel.send(content=f"CAR_ID:{car_id}", file=file)
        
        self.cars_db[car_id] = {
            "id": car_id, "name": name, "price": price, "rarity": rarity_val, "image_url": msg.attachments[0].url,
            "base_stats": {"hp": hp, "tq": tq, "grp": grp, "wgt": wgt}
        }
        self.queue_save_cars()
        
        await self.log_prefix_admin_action(ctx, "Car Added", f"Name: {name}\nID: `{car_id}`\nPrice: {price}")
        await ctx.send(f"✅ Added **{name}** ({rarity_val})! ID: `{car_id}`")

    @commands.command(name="delcar")
    async def delcar(self, ctx, car_id: str):
        if not self.check_admin_prefix(ctx) or ctx.guild.id != DB_SERVER_ID: 
            return await ctx.send("❌ Restricted command.", delete_after=5)
        if car_id not in self.cars_db: 
            return await ctx.send("❌ ID not found in database.", delete_after=5)

        name = self.cars_db[car_id].get("name", "Unknown")
        del self.cars_db[car_id]
        self.queue_save_cars()
        
        await self.log_prefix_admin_action(ctx, "Car Deleted", f"Name: {name}\nID: `{car_id}`")
        await ctx.send(f"🗑️ Erased **{name}** from database.")

    @commands.command(name="addcoins")
    async def addcoins(self, ctx, target: discord.Member, amount: int):
        if not self.check_admin_prefix(ctx): 
            return await ctx.send("❌ Restricted command.", delete_after=5)
        
        user_data = self.get_user(target.id)
        user_data["coins"] += amount
        self.save_user(target.id, user_data)
        
        await self.log_prefix_admin_action(ctx, "Coins Added", f"Target: {target.mention}\nAmount: +{amount} 🪙")
        await ctx.send(f"✅ Added **{amount}** 🪙 to {target.name}.")

    @commands.command(name="removecoins")
    async def removecoins(self, ctx, target: discord.Member, amount: int):
        if not self.check_admin_prefix(ctx): 
            return await ctx.send("❌ Restricted command.", delete_after=5)
        
        user_data = self.get_user(target.id)
        user_data["coins"] = max(0, user_data["coins"] - amount)
        self.save_user(target.id, user_data)
        
        await self.log_prefix_admin_action(ctx, "Coins Removed", f"Target: {target.mention}\nAmount: -{amount} 🪙")
        await ctx.send(f"✅ Removed **{amount}** 🪙 from {target.name}.")

    @commands.command(name="addtrivia")
    async def addtrivia_prefix(self, ctx, *, raw_data: str):
        if not self.check_admin_prefix(ctx): 
            return await ctx.send("❌ Restricted command.", delete_after=5)
        
        parts = [p.strip() for p in raw_data.split("|")]
        if len(parts) < 3 or len(parts) > 5:
            return await ctx.send("❌ Use format: `!addtrivia Question | Correct | Wrong1 | Wrong2 (Optional) | Wrong3 (Optional)`", delete_after=10)
            
        question = parts[0]
        correct = parts[1]
        wrong1 = parts[2]
        wrong2 = parts[3] if len(parts) >= 4 else None
        wrong3 = parts[4] if len(parts) == 5 else None

        self.trivia_db.append({
            "question": question, 
            "correct": correct, 
            "wrong1": wrong1, 
            "wrong2": wrong2, 
            "wrong3": wrong3
        })
        self.queue_save_trivia()
        
        await self.log_prefix_admin_action(ctx, "Trivia Added", f"Q: {question}")
        await ctx.send("✅ Trivia question saved successfully!")

    # ==========================================
    # 🏆 PLAYER PREFIX COMMANDS
    # ==========================================
    @commands.command(name="repair")
    @is_allowed_channel()
    async def repair_car(self, ctx, instance_id: str):
        user = self.get_user(ctx.author.id)
        car = next((c for c in user.get("inventory", []) if c.get("instance_id") == instance_id), None)
        
        if not car: return await ctx.send("❌ Vehicle not found.")
        if not car.get("damaged", False): return await ctx.send("✅ This vehicle's engine is perfectly fine.")
        if user["coins"] < 2000: return await ctx.send("❌ You need **2,000 🪙** for an engine rebuild.")
        
        user["coins"] -= 2000
        car["damaged"] = False
        self.save_user(ctx.author.id, user)
        
        embed = discord.Embed(title="🔧 Engine Rebuilt", description=f"Paid 2,000 🪙. The vehicle `[{instance_id}]` is ready to race again!", color=discord.Color.green())
        await ctx.send(embed=embed)
        
    @commands.command(name="balance")
    @is_allowed_channel()
    async def balance(self, ctx, member: discord.Member = None):
        target = member or ctx.author
        user_data = self.get_user(target.id)
        embed = discord.Embed(
            title="🪙 Balance Information",
            description=f"{target.mention}'s current balance is **{user_data['coins']:,}** 🪙.",
            color=discord.Color.blurple()
        )
        await ctx.send(embed=embed)

    @commands.command(name="profile")
    @is_allowed_channel()
    async def profile(self, ctx, member: discord.Member = None):
        target = member or ctx.author
        user = self.get_user(target.id)
        
        net_worth = user["coins"]
        for car_item in user["inventory"]:
            car_id = car_item.get("car_id")
            net_worth += self.cars_db.get(car_id, {}).get("price", 0)
            
        required_xp = 1000 + (user["level"] * 250)
        xp_bar = create_xp_bar(user["xp"], required_xp)
        
        embed = discord.Embed(title=f"💳 {target.name}'s Driver Profile", color=discord.Color.blurple())
        embed.set_thumbnail(url=target.display_avatar.url)
        
        embed.add_field(name="Level", value=f"**{user['level']}**", inline=True)
        embed.add_field(name="Wallet", value=f"**{user['coins']:,}** 🪙", inline=True)
        embed.add_field(name="Net Worth", value=f"**{net_worth:,}** 🪙", inline=True)
        
        embed.add_field(name="Garage Space", value=f"{len(user['inventory'])} / {user['garage_slots']} Cars", inline=True)
        embed.add_field(name="Active Career", value=f"**{str(user.get('current_job')).capitalize() if user.get('current_job') else 'Unemployed'}**", inline=True)
        embed.add_field(name="Career XP", value=f"**{user.get('job_xp', 0)}** XP", inline=True)
        
        embed.add_field(name=f"XP Progress ({user['xp']}/{required_xp})", value=f"`{xp_bar}`", inline=False)
        
        await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions(users=False))

    @commands.command(name="leaderboard")
    @is_allowed_channel()
    async def leaderboard(self, ctx, category: str = "wallet"):
        cat = category.lower().strip()
        if cat not in ["level", "networth", "wallet", "cars"]:
            return await ctx.send("❌ Invalid category. Choose from: `level`, `networth`, `wallet`, `cars`.")

        def get_sort_value(uid_data):
            uid, data = uid_data
            if cat == "wallet":
                return data.get("coins", 0)
            elif cat == "level":
                return data.get("level", 1)
            elif cat == "cars":
                return len(data.get("inventory", []))
            elif cat == "networth":
                nw = data.get("coins", 0)
                for car_item in data.get("inventory", []):
                    cid = car_item.get("car_id")
                    nw += self.cars_db.get(cid, {}).get("price", 0)
                return nw
            return 0

        sorted_users = sorted(self.users_db.items(), key=get_sort_value, reverse=True)[:10]

        cat_titles = {
            "wallet": "Wallet Balance",
            "level": "Driver Level",
            "networth": "Net Worth (Wallet + Garage)",
            "cars": "Cars Owned"
        }

        embed = discord.Embed(title=f"🏆 Global Wealth Leaderboard - {cat_titles[cat]}", color=discord.Color.gold())
        
        medals = ["🥇", "🥈", "🥉"]
        for i, (uid, data) in enumerate(sorted_users):
            member = ctx.guild.get_member(int(uid))
            name = member.name if member else f"Unknown ({uid})"
            medal = medals[i] if i < 3 else "🏅"
            
            if cat == "wallet":
                val_str = f"**{data['coins']:,}** 🪙"
            elif cat == "level":
                val_str = f"Level **{data.get('level', 1)}**"
            elif cat == "cars":
                val_str = f"**{len(data.get('inventory', []))}** Cars"
            elif cat == "networth":
                val_str = f"**{get_sort_value((uid, data)):,}** 🪙"

            embed.add_field(name=f"{medal} #{i+1} {name}", value=f"{val_str}", inline=False)
            
        await ctx.send(embed=embed)

    @commands.command(name="daily")
    @is_allowed_channel()
    async def daily(self, ctx):
        user = self.get_user(ctx.author.id)
        now = time.time()
        
        if now - user["last_daily"] < 86400:
            remaining = int(86400 - (now - user["last_daily"]))
            hours, remainder = divmod(remaining, 3600)
            mins, _ = divmod(remainder, 60)
            return await ctx.send(f"⏰ You already claimed your daily! Come back in **{hours}h {mins}m**.")
            
        if now - user["last_daily"] > 172800:
            user["streak"] = 1
        else:
            user["streak"] = min(7, user.get("streak", 0) + 1)
            
        streak = user["streak"]
        if streak >= 7:
            reward_coins = 2250
            reward_xp = 300
        else:
            reward_coins = 750 + ((streak - 1) * 250)
            reward_xp = 150 + ((streak - 1) * 25)

        user["coins"] += reward_coins
        user["last_daily"] = now
        self.save_user(ctx.author.id, user)
        
        embed = discord.Embed(title="📅 Daily Reward Claimed!", description=f"You received **{reward_coins}** 🪙 and **{reward_xp}** XP!\nCurrent Streak: **{user['streak']} Days 🔥**", color=discord.Color.green())
        await ctx.send(embed=embed)
        await self.add_xp(ctx, ctx.author.id, reward_xp)

    # ==========================================
    # 💼 JOB SYSTEM
    # ==========================================
    @commands.command(name="work")
    @is_allowed_channel()
    async def work(self, ctx, job_name: str = None):
        user = self.get_user(ctx.author.id)
        now = time.time()
        
        if job_name and job_name.lower() == "info":
            current = user.get("current_job")
            job_xp = user.get("job_xp", 0)
            embed = discord.Embed(
                title="💼 Career Information",
                description=f"**Active Equipped Profession:** {str(current).capitalize() if current else 'Unemployed'}\n"
                            f"**Exact Career Progress XP:** `{job_xp}` XP\n"
                            f"**Active Work Multiplier:** `{1.0 + (job_xp * 0.01):.2f}x` payout factor.",
                color=discord.Color.blue()
            )
            return await ctx.send(embed=embed)

        if job_name:
            target_job = job_name.lower()
            if target_job not in ["mechanic", "towtruck", "taxi"]:
                return await ctx.send("❌ Invalid job selected. Available options: `mechanic`, `towtruck`, `taxi`.")
                
            if user.get("current_job"):
                return await ctx.send(f"❌ You are locked into your job as a **{str(user['current_job']).capitalize()}**! Leave first with `!leavejob`.")
                
            user["current_job"] = target_job
            self.save_user(ctx.author.id, user)
            return await ctx.send(f"💼 Career locked in! You are now employed as a **{target_job.capitalize()}**.")
            
        if not user.get("current_job"):
            embed = discord.Embed(
                title="💼 Career Path Required", 
                description="You are currently unemployed! Select a role to secure work.\n\n"
                            "Available Jobs:\n"
                            "🔧 `mechanic` • Perform roadside repairs\n"
                            "🏗️ `towtruck` • Tow abandoned drag cars\n"
                            "🚕 `taxi` • Chauffeur high-profile drivers\n\n"
                            "**Format:** `!work <job_name>` *(e.g., `!work mechanic`)*\n"
                            "Use `!work info` to view career progress diagnostics.",
                color=discord.Color.blue()
            )
            return await ctx.send(embed=embed)

        COOLDOWN_SECONDS = 300
        if now - user["last_work"] < COOLDOWN_SECONDS:
            mins, secs = divmod(int(COOLDOWN_SECONDS - (now - user["last_work"])), 60)
            return await ctx.send(f"⏳ Rest your engine! You can work again in **{mins}m {secs}s**.")

        scenarios = {
            "mechanic": [
                "serviced a custom twin-turbo charger", "realigned a tracking system", 
                "replaced high-performance racing tires", "flushed transmission fluids"
            ],
            "towtruck": [
                "hauled an abandoned vehicle from the drag strip", "cleared a wrecked drift chassis", 
                "towed a supercar out of a standard parking zone"
            ],
            "taxi": [
                "shuttled a street racer back home safely", "chauffeured an automotive VIP", 
                "negotiated drift streets to deliver a passenger on time"
            ]
        }
        
        job_type = user["current_job"]
        scenario = random.choice(scenarios[job_type])
        
        base_reward = random.randint(250, 500)
        job_xp = user.get("job_xp", 0)
        multiplier = 1.0 + (job_xp * 0.01)
        earned = int(base_reward * multiplier)

        user["coins"] += earned
        user["job_xp"] += 1
        user["last_work"] = now
        self.save_user(ctx.author.id, user)
        
        await ctx.send(f"💼 **{str(job_type).capitalize()} Task:** You {scenario} and earned **{earned}** 🪙! *(Career XP +1 • Multiplier: {multiplier:.2f}x)*")
        await self.add_xp(ctx, ctx.author.id, 25)

    @commands.command(name="leavejob")
    @is_allowed_channel()
    async def leavejob(self, ctx):
        user = self.get_user(ctx.author.id)
        current = user.get("current_job")
        
        if not current:
            return await ctx.send("❌ You do not have an active career path to leave.", delete_after=5)
            
        user["current_job"] = None
        self.save_user(ctx.author.id, user)
        await ctx.send(f"🚶 You vacated your role as a **{str(current).capitalize()}**. You can now select a different career path.")

    @commands.command(name="buywarehouse")
    @is_allowed_channel()
    async def buywarehouse(self, ctx):
        user = self.get_user(ctx.author.id)
        cost = 50000
        
        if user["coins"] < cost:
            return await ctx.send(f"❌ You need **{cost}** 🪙 to buy a warehouse upgrade.")
            
        user["coins"] -= cost
        user["garage_slots"] += 5
        self.save_user(ctx.author.id, user)
        
        embed = discord.Embed(title="🏗️ Warehouse Upgraded!", description=f"You expanded your property! Your garage can now hold **{user['garage_slots']}** cars.", color=discord.Color.green())
        await ctx.send(embed=embed)

    @commands.command(name="trivia")
    @is_allowed_channel()
    async def trivia(self, ctx):
        user = self.get_user(ctx.author.id)
        now = time.time()
        
        if now - user.get("last_trivia", 0) < 600:
            rem = int(600 - (now - user.get("last_trivia", 0)))
            return await ctx.send(f"⏳ Trivia cooldown active. Stand by for **{rem}s**.")
            
        if not self.trivia_db: 
            return await ctx.send("❌ No trivia questions in the database.")
            
        user["last_trivia"] = now
        self.save_user(ctx.author.id, user)
        
        q_data = random.choice(self.trivia_db)
        embed = discord.Embed(title="🧠 Car Trivia", description=f"**{q_data['question']}**\nSelect the correct answer below!", color=discord.Color.blue())
        
        view = TriviaView(self, ctx.author.id, q_data)
        await ctx.send(embed=embed, view=view)

    # ==========================================
    # 🛒 SHOP, GARAGE, CRATES, TUNE & SELL
    # ==========================================
    @commands.command(name="shop")
    @is_allowed_channel()
    async def shop(self, ctx, sort_filter: str = "price_up"):
        if not self.cars_db: 
            return await ctx.send("The dealership is empty!")
        
        cars_list = list(self.cars_db.items())
        flt = sort_filter.lower().strip()
        
        rarity_ranks = {"Common": 1, "Rare": 2, "Epic": 3, "Legendary": 4}
        
        if flt in ["price_up", "price"]:
            cars_list.sort(key=lambda x: x[1].get("price", 0))
        elif flt == "price_down":
            cars_list.sort(key=lambda x: x[1].get("price", 0), reverse=True)
        elif flt in ["name_az", "name"]:
            cars_list.sort(key=lambda x: x[1].get("name", "").lower())
        elif flt == "name_za":
            cars_list.sort(key=lambda x: x[1].get("name", "").lower(), reverse=True)
        elif flt in ["rarity_up", "rarity"]:
            cars_list.sort(key=lambda x: rarity_ranks.get(x[1].get("rarity", "Common"), 1))
        elif flt == "rarity_down":
            cars_list.sort(key=lambda x: rarity_ranks.get(x[1].get("rarity", "Common"), 1), reverse=True)
        else:
            cars_list.sort(key=lambda x: x[1].get("price", 0))
            
        embed = discord.Embed(title="🏪 The Dealership", description=f"Browse the active car catalog. Sorted by: `{flt}`\nUse `!shop [price_up/price_down/name_az/name_za/rarity_up/rarity_down]` to sort.", color=discord.Color.dark_theme())
        embed.set_image(url="https://i.imgur.com/vHq4R7J.jpeg")
        await ctx.send(embed=embed, view=ShopView(self, ctx.author, cars_list))

    @commands.command(name="partshop")
    @is_allowed_channel()
    async def partshop(self, ctx):
        embed = discord.Embed(
            title="🔧 Auto Parts Shop",
            description="Buy reliable OEM+ upgrades. They provide minor +2% to +5% boosts without the heavy RNG.\n\n"
                        "🟢 `Engine Block` (OEM+) - **1,500 🪙**\n"
                        "🟢 `Induction Kit` (OEM+) - **1,500 🪙**\n"
                        "🟢 `Suspension` (OEM+) - **1,500 🪙**\n"
                        "🟢 `Racing Tires` (OEM+) - **1,500 🪙**\n"
                        "🟢 `Chassis Kit` (OEM+) - **1,500 🪙**\n\n"
                        "*Use `!buypart <name>` to purchase.*",
            color=discord.Color.green()
        )
        await ctx.send(embed=embed)

    @commands.command(name="buypart")
    @is_allowed_channel()
    async def buypart(self, ctx, part_type: str):
        ptypes = {"engine": "Engine Block", "induction": "Induction Kit", "suspension": "Suspension", "tires": "Racing Tires", "chassis": "Chassis Kit"}
        pt = part_type.lower()
        if pt not in ptypes:
            return await ctx.send("❌ Invalid part type. Valid options: `engine`, `induction`, `suspension`, `tires`, `chassis`.")
            
        user = self.get_user(ctx.author.id)
        if user["coins"] < 1500:
            return await ctx.send("❌ You need **1,500** 🪙.")
            
        user["coins"] -= 1500
        
        boost = round(random.uniform(2.0, 5.0), 1)
        stats = {}
        if pt == "engine": stats["hp_pct"] = boost
        elif pt == "induction": stats["tq_pct"] = boost; stats["hp_pct"] = boost * 0.5; stats["wgt_flat"] = random.randint(20, 50)
        elif pt == "suspension": stats["grp_pct"] = boost
        elif pt == "tires": stats["grp_pct"] = boost; stats["tq_pct"] = boost * 0.3
        elif pt == "chassis": stats["wgt_flat"] = -random.randint(50, 100)
        
        pid = get_7digit_id()
        p_obj = {
            "instance_id": pid,
            "part_type": pt,
            "name": f"OEM+ {ptypes[pt]}",
            "rarity": "OEM+",
            "stats": stats
        }
        user["parts_inventory"].append(p_obj)
        self.save_user(ctx.author.id, user)
        
        await ctx.send(f"✅ Purchased **{p_obj['name']}** for **1,500** 🪙.\nID: `{pid}`\nStats: {', '.join([f'{k}:{v}' for k,v in stats.items()])}")

    @commands.command(name="scrappart")
    @is_allowed_channel()
    async def scrappart(self, ctx, part_id: str):
        user = self.get_user(ctx.author.id)
        
        # Check if equipped
        for c in user["inventory"]:
            for slot, pid in c.get("equipped_parts", {}).items():
                if pid == part_id:
                    return await ctx.send("❌ This part is currently equipped to a vehicle! Remove it at the `!tune` bay first.")
        
        part = next((p for p in user.get("parts_inventory", []) if p["instance_id"] == part_id), None)
        if not part:
            return await ctx.send("❌ Part ID not found in your unequipped parts inventory.")
            
        user["parts_inventory"].remove(part)
        
        scrap_val = {"OEM+": 250, "Aftermarket": 1000, "Forged": 2500, "Prototype": 7500}
        val = scrap_val.get(part["rarity"], 100)
        user["coins"] += val
        
        self.save_user(ctx.author.id, user)
        await ctx.send(f"🗑️ Scrapped **{part['name']}** and salvaged **{val}** 🪙.")

    @commands.command(name="garage")
    @is_allowed_channel()
    async def garage(self, ctx, car_id: str = None):
        user = self.get_user(ctx.author.id)
        inventory = user.get("inventory", [])
        
        if not inventory: 
            return await ctx.send("Your garage is empty!")
            
        start_index = 0
        if car_id:
            match_index = next((i for i, item in enumerate(inventory) if item.get("car_id") == car_id or item.get("instance_id") == car_id), None)
            if match_index is None:
                return await ctx.send(f"❌ You don't own any vehicles matching `{car_id}`.")
            start_index = match_index

        view = GaragePagination(self, ctx.author, inventory, user.get("garage_slots", 10), start_index)
        
        if len(inventory) <= 1: 
            for child in view.children: child.disabled = True 
            
        await view.update_view(None, is_first_time=True, ctx=ctx)

    @commands.command(name="crate")
    @is_allowed_channel()
    async def crate(self, ctx):
        user = self.get_user(ctx.author.id)
        now = time.time()
        
        if now - user.get("last_crate", 0) < 300:
            rem = int(300 - (now - user.get("last_crate", 0)))
            return await ctx.send(f"⏳ Crate mechanism cooling down. Stand by for **{rem}s**.")
            
        user["last_crate"] = now
        self.save_user(ctx.author.id, user)
        
        embed = discord.Embed(
            title="📦 Black Market Crate Hub",
            description="Select which container to extract:\n\n"
                        "🏎️ **Vehicle Crate (35,000 🪙)**: Drops Money, XP, or full Vehicles.\n"
                        "⚙️ **Parts Crate (10,000 🪙)**: Drops 1-3x random Adaptive Car Parts.",
            color=discord.Color.dark_theme()
        )
        
        view = CrateHubView(self, ctx.author.id)
        await ctx.send(embed=embed, view=view)

    @commands.command(name="tune")
    @is_allowed_channel()
    async def tune(self, ctx):
        user = self.get_user(ctx.author.id)
        inventory = [c for c in user.get("inventory", []) if not c.get("impounded", False)]
        if not inventory:
            return await ctx.send("❌ You don't have any ready vehicles to tune.")
            
        embed = discord.Embed(title="🔧 Tuning Bay", description="Select a car to configure from the dropdown below.", color=discord.Color.blue())
        view = TuningBayView(self, ctx.author.id)
        await ctx.send(embed=embed, view=view)

    # ==========================================
    # 🕹️ MINI-GAMES & DYNAMIC CHOP SHOP
    # ==========================================
    @commands.command(name="race")
    @is_allowed_channel()
    async def race_grand_prix(self, ctx):
        user = self.get_user(ctx.author.id)
        now = time.time()
        
        if now - user.get("last_race", 0) < 60:
            rem = int(60 - (now - user.get("last_race", 0)))
            return await ctx.send(f"⏳ Track officials are resetting the barriers. Race again in **{rem}s**.")

        # Filter cars: Not impounded, Not damaged
        valid_cars = [c for c in user.get("inventory", []) if not c.get("impounded", False) and not c.get("damaged", False)]
        if not valid_cars:
            return await ctx.send("❌ You have no eligible cars! They are either all Impounded (`!retrieve`) or have Blown Engines (`!repair`).")

        user["last_race"] = now
        self.save_user(ctx.author.id, user)

        embed = discord.Embed(
            title="🏁 GRAND PRIX LOBBY", 
            description="Welcome to the pinnacle of motorsport. Select your Class, Vehicle, and Tire Strategy below.\n\n"
                        "⚠️ **WARNING:** Pushing max Temp causes Engine Explosions. Running out of tires causes crashes. Use the Pit Stop!", 
            color=discord.Color.dark_grey()
        )
        embed.set_image(url="https://i.imgur.com/vHq4R7J.jpeg")
        
        view = GrandPrixLobby(self, ctx.author.id, valid_cars)
        await ctx.send(embed=embed, view=view)

    @commands.command(name="chopshop")
    @is_allowed_channel()
    async def chopshop(self, ctx):
        if not self.chopshop_words:
            return await ctx.send("❌ Words dictionary empty.", delete_after=5)
            
        user = self.get_user(ctx.author.id)
        now = time.time()
        
        if now - user.get("last_chopshop", 0) < 600:
            rem = int(600 - (now - user.get("last_chopshop", 0)))
            return await ctx.send(f"⏳ Chop Shop tools are cooling down. Try again in **{rem}s**.")

        user["last_chopshop"] = now
        self.save_user(ctx.author.id, user)
            
        word = random.choice(self.chopshop_words)
        
        scrambled_list = list(word)
        while True:
            random.shuffle(scrambled_list)
            scrambled_str = "".join(scrambled_list)
            if scrambled_str != word or len(word) <= 2:
                break
                
        scrambled_formatted = " ".join(list(scrambled_str))
        embed = discord.Embed(title="🔧 Chop Shop", description=f"Unscramble this word fast:\n**{scrambled_formatted}**\n\n*Type the answer in chat!*", color=discord.Color.orange())
        await ctx.send(embed=embed)
        
        def check(m): return m.channel == ctx.channel and m.content.upper() == word and not m.author.bot
            
        try:
            msg = await self.bot.wait_for('message', timeout=15.0, check=check)
            payout = 600
            user_data = self.get_user(msg.author.id)
            user_data["coins"] += payout
            self.save_user(msg.author.id, user_data)
            
            await ctx.send(f"🏁 {msg.author.mention} got it! The word was **{word}**. They earned **{payout}** 🪙!")
            await self.add_xp(ctx, msg.author.id, 40)
        except asyncio.TimeoutError:
            await ctx.send(f"⏰ Time's up! The correct part was **{word}**.")

    @commands.command(name="drift")
    @is_allowed_channel()
    async def drift_command(self, ctx, difficulty: str = "medium"):
        user = self.get_user(ctx.author.id)
        now = time.time()
        
        if now - user.get("last_drift", 0) < 180:
            rem = int(180 - (now - user.get("last_drift", 0)))
            return await ctx.send(f"⏳ Cool down your turbo! Drift again in **{rem}s**.")

        diff = difficulty.lower().strip()
        if diff not in ["easy", "medium", "hard"]:
            return await ctx.send("❌ Invalid difficulty level. Choose from: `easy`, `medium`, `hard`.")

        user["last_drift"] = now
        self.save_user(ctx.author.id, user)

        diff_config = {
            "easy": {"len": 3, "payout": 350, "xp": 15},
            "medium": {"len": 5, "payout": 600, "xp": 30},
            "hard": {"len": 7, "payout": 950, "xp": 50}
        }
        config_data = diff_config[diff]

        dirs = ["⬅️", "⬆️", "➡️", "⬇️"]
        sequence = [random.choice(dirs) for _ in range(config_data["len"])]
        seq_str = " ".join(sequence)
        
        embed = discord.Embed(
            title=f"🏎️ Drift Trial: {diff.capitalize()} starting...", 
            description=f"Remember this sequence:\n**{seq_str}**\n\n*Disappearing in 4.5 seconds!*", 
            color=discord.Color.blue()
        )
        msg = await ctx.send(embed=embed)
        await asyncio.sleep(4.5)

        progress_placeholder = " ".join(["❓" for _ in range(config_data["len"])])
        embed.description = f"Perform the drift line now! Press buttons in correct order:\n**{progress_placeholder}**"
        embed.color = discord.Color.orange()
        view = DriftTrialView(self, ctx.author.id, sequence, config_data["payout"], config_data["xp"])
        await msg.edit(embed=embed, view=view)

    @commands.command(name="police")
    @is_allowed_channel()
    async def police_command(self, ctx, bet: int):
        if bet <= 0:
            return await ctx.send("❌ Police pursuit wagers must exceed 0 coins.")
        if bet > 25000:
            return await ctx.send("❌ Maximum police pursuit wager cap is **25,000** 🪙.")
            
        user = self.get_user(ctx.author.id)
        now = time.time()
        
        if now - user.get("last_police", 0) < 30:
            rem = int(30 - (now - user.get("last_police", 0)))
            return await ctx.send(f"⏳ Scanner tracking cooled down. Start a chase in **{rem}s**.")

        if user["coins"] < bet:
            return await ctx.send(f"❌ You do not have **{bet}** 🪙.")

        user["last_police"] = now
        self.save_user(ctx.author.id, user)

        embed = discord.Embed(
            title="🚨 Select Pursuit Threat Level", 
            description=f"Your scanner picked up units responding to your sector. Engage them or play it safe?\n\n"
                        f"💰 **Locked Bet:** `{bet}` 🪙", 
            color=discord.Color.orange()
        )
        view = PoliceRiskView(self, ctx.author.id, bet)
        await ctx.send(embed=embed, view=view)

    @commands.command(name="smuggle")
    @is_allowed_channel()
    async def smuggle_command(self, ctx, route: str = None, instance_id: str = None):
        user = self.get_user(ctx.author.id)
        now = time.time()
        
        active = user.get("active_smuggle")
        
        if active:
            end_time = active.get("end_time", 0)
            if now >= end_time:
                rate = active.get("success_rate", 50)
                payout = active.get("payout", 0)
                selected_route = active.get("route", "alleyways")
                car_instance = active.get("instance_id")
                
                roll = random.randint(1, 100)
                if roll <= rate:
                    user["coins"] += payout
                    user["active_smuggle"] = None
                    self.save_user(ctx.author.id, user)
                    
                    embed = discord.Embed(
                        title="📦 Shipment Secured!",
                        description=f"Your driver arrived safely! The illicit cargo was delivered.\n\n"
                                    f"🛣️ **Route:** `{selected_route.replace('_', ' ').capitalize()}`\n"
                                    f"💰 **Payout Claimed:** +`{payout}` 🪙",
                        color=discord.Color.green()
                    )
                    await ctx.send(embed=embed)
                    await self.add_xp(ctx, ctx.author.id, 50)
                else:
                    user["active_smuggle"] = None
                    
                    if selected_route == "highway":
                        for item in user["inventory"]:
                            if item.get("instance_id") == car_instance:
                                item["impounded"] = True
                                break
                        self.save_user(ctx.author.id, user)
                        
                        embed = discord.Embed(
                            title="🚨 BUSTED ON THE HIGHWAY!",
                            description=f"The Highway Patrol intercepted your cargo and **impounded** your vehicle!\n"
                                        f"Pay **3,000** 🪙 utilizing `!retrieve` to release it.",
                            color=discord.Color.red()
                        )
                        await ctx.send(embed=embed)
                    else:
                        self.save_user(ctx.author.id, user)
                        embed = discord.Embed(
                            title="❌ Mission Intercepted!",
                            description=f"Your driver was forced to ditch the vehicle's cargo contents to evade patrol units. The car returned empty.",
                            color=discord.Color.red()
                        )
                        await ctx.send(embed=embed)
            else:
                rem = int(end_time - now)
                embed = discord.Embed(
                    title="📦 Shipment In Transit",
                    description=f"Your driver is still en route. Time remaining: **{rem // 60}m {rem % 60}s**.",
                    color=discord.Color.orange()
                )
                await ctx.send(embed=embed)
            return

        inventory = user.get("inventory", [])
        eligible_cars = [item for item in inventory if not item.get("impounded", False)]
        
        if not eligible_cars:
            return await ctx.send("❌ You do not have any non-impounded cars in your garage to run deliveries.")

        embed = discord.Embed(
            title="📦 Illicit Shipment Operations",
            description="Organize your Smuggler's Run. Choose your driver details below:\n\n"
                        "🏘️ **Alleyways Route:** `90%` Success Rate | Low Profit | 5m duration\n"
                        "🛣️ **Main Streets Route:** `50%` Success Rate | Med Profit | 15m duration\n"
                        "🏎️ **The Highway Route:** `20%` Success Rate | Extreme Profit | 30m duration (Risk of vehicle Impound)",
            color=discord.Color.dark_theme()
        )
        view = SmuggleView(self, ctx.author, eligible_cars)
        await ctx.send(embed=embed, view=view)

    @commands.command(name="retrieve")
    @is_allowed_channel()
    async def retrieve_command(self, ctx, instance_id: str = None):
        user = self.get_user(ctx.author.id)
        inventory = user.get("inventory", [])
        
        if not instance_id:
            impounded_cars = [item for item in inventory if item.get("impounded", False)]
            if not impounded_cars:
                return await ctx.send("✅ You have no impounded vehicles inside the lot.")
            
            desc = "Pay **3,000** 🪙 utilizing `!retrieve <instance_id>` to release:\n\n"
            for item in impounded_cars:
                car_info = self.cars_db.get(item["car_id"], {"name": "Unknown"})
                desc += f"🚘 **{car_info['name']}** • ID: `{item['instance_id']}`\n"
                
            embed = discord.Embed(title="🚨 Impound Lot Registry", description=desc, color=discord.Color.red())
            return await ctx.send(embed=embed)

        match = next((item for item in inventory if item.get("instance_id") == instance_id), None)
        if not match:
            return await ctx.send("❌ Vehicle with that Instance ID was not found in your inventory.")
            
        if not match.get("impounded", False):
            return await ctx.send("❌ That vehicle is not currently impounded.")

        if user["coins"] < 3000:
            return await ctx.send("❌ You do not have **3,000** 🪙 to pay the impound release fee.")

        user["coins"] -= 3000
        match["impounded"] = False
        self.save_user(ctx.author.id, user)

        await ctx.send(f"🔓 **Vehicle Released!** You paid **3,000** 🪙 to recover your vehicle. It is now ready to drive.")

    # ==========================================
    # 🎰 GAMBLING SYSTEMS
    # ==========================================
    @commands.command(name="roulette")
    @is_allowed_channel()
    async def roulette_multiplayer(self, ctx, target: discord.Member, amount: int):
        if target == ctx.author:
            return await ctx.send("❌ You cannot challenge yourself.")
        if target.bot:
            return await ctx.send("❌ You cannot challenge computer systems.")
        if amount <= 0:
            return await ctx.send("❌ Challenge wagers must exceed 0 coins.")

        p_a = ctx.author
        p_b = target

        user_a = self.get_user(p_a.id)
        user_b = self.get_user(p_b.id)

        if user_a["coins"] < amount:
            return await ctx.send(f"❌ You do not hold **{amount}** 🪙 inside your wallet.")
        if user_b["coins"] < amount:
            return await ctx.send(f"❌ Challenged driver {p_b.mention} does not hold **{amount}** 🪙.")

        chal_embed = discord.Embed(
            title="🎯 Roulette Match Challenge",
            description=f"{p_b.mention}, you have been challenged by {p_a.mention} to a Roulette Duel!\n"
                        f"**Challenge Bet:** `{amount}` 🪙\n\n*Select a button option below to respond!*",
            color=discord.Color.blue()
        )
        chal_view = ChallengeButtons(p_a, p_b)
        chal_msg = await ctx.send(content=p_b.mention, embed=chal_embed, view=chal_view)

        await chal_view.wait()
        if not chal_view.accepted:
            try: await chal_msg.delete()
            except Exception: pass
            return await ctx.send(f"❌ Challenge rejected or timed out by {p_b.name}.")

        try: await chal_msg.delete()
        except Exception: pass

        user_a = self.get_user(p_a.id)
        user_b = self.get_user(p_b.id)
        if user_a["coins"] < amount or user_b["coins"] < amount:
            return await ctx.send("❌ Funds check verification failed. Challenge cancelled.")

        user_a["coins"] -= amount
        user_b["coins"] -= amount
        self.save_user(p_a.id, user_a)
        self.save_user(p_b.id, user_b)

        choice_embed = discord.Embed(
            title="🎰 Select Your Board Color",
            description="**Board payouts rates:**\n🔴 **Red** (2x Return) | ⚫ **Black** (2x Return) | 🟢 **Green** (14x Jackpot)\n\n"
                        "*Both players must click a button choice option below to lock in color choices!*",
            color=discord.Color.orange()
        )
        choice_view = RouletteChoiceButtons(p_a, p_b)
        choice_msg = await ctx.send(embed=choice_embed, view=choice_view)

        await choice_view.wait()

        choice_a = choice_view.choices[p_a.id] or "Red"
        choice_b = choice_view.choices[p_b.id] or "Black"

        try: await choice_msg.delete()
        except Exception: pass

        anim_embed = discord.Embed(title="Spinning... 🎰", description="👇\n⬛ 🟥 ⬛ 🟩 🟥 ⬛ 🟥", color=discord.Color.dark_theme())
        anim_msg = await ctx.send(embed=anim_embed)
        await asyncio.sleep(0.8)

        strips = [
            "🟥 ⬛ 🟥 ⬛ 🟥 ⬛ 🟩",
            "🟩 🟥 ⬛ 🟥 ⬛ 🟥 ⬛",
            "⬛ 🟩 🟥 ⬛ 🟥 ⬛ 🟥",
            "🟥 ⬛ 🟩 🟥 ⬛ 🟥 ⬛"
        ]
        for f in strips:
            anim_embed.description = f"👇\n{f}"
            try: await anim_msg.edit(embed=anim_embed)
            except Exception: pass
            await asyncio.sleep(0.7)

        roll_weight = random.randint(1, 100)
        if roll_weight <= 47: 
            outcome = "Red"
            outcome_emoji = "🟥"
            outcome_color = discord.Color.red()
        elif roll_weight <= 94: 
            outcome = "Black"
            outcome_emoji = "⬛"
            outcome_color = discord.Color.dark_grey()
        else: 
            outcome = "Green"
            outcome_emoji = "🟩"
            outcome_color = discord.Color.green()

        result_embed = discord.Embed(title="Winner! 🎉", color=outcome_color)
        result_embed.description = f"👇\n🟥 ⬛ 🟥 ⬛ 🟥 ⬛ 🟩\nYou landed on **{outcome_emoji} {outcome}**!\n\n"
        
        result_desc = ""
        payout_a, payout_b = 0, 0
        if choice_a == outcome:
            payout_a = int(amount * 14) if outcome == "Green" else int(amount * 2)
        if choice_b == outcome:
            payout_b = int(amount * 14) if outcome == "Green" else int(amount * 2)

        user_a = self.get_user(p_a.id)
        user_b = self.get_user(p_b.id)

        if payout_a > 0:
            user_a["coins"] += payout_a
            result_desc += f"🏆 **{p_a.name} Won {payout_a:,} 🪙!**\n"
        else:
            result_desc += f"💀 {p_a.name} Lost bet.\n"

        if payout_b > 0:
            user_b["coins"] += payout_b
            result_desc += f"🏆 **{p_b.name} Won {payout_b:,} 🪙!**\n"
        else:
            result_desc += f"💀 {p_b.name} Lost bet.\n"

        self.save_user(p_a.id, user_a)
        self.save_user(p_b.id, user_b)

        result_embed.description += result_desc
        try: await anim_msg.delete()
        except Exception: pass
        await ctx.send(embed=result_embed)

    @commands.command(name="slots")
    @is_allowed_channel()
    async def slots_command(self, ctx, amount: str = None):
        if amount is None:
            embed = discord.Embed(
                title="❌ Slots Wager Missing",
                description="Usage: `!slots <amount>`\nExample: `!slots 500`",
                color=discord.Color.red()
            )
            return await ctx.send(embed=embed)
            
        try:
            bet_amount = int(amount)
        except ValueError:
            return await ctx.send("❌ Please enter a valid number for your bet.")

        if bet_amount <= 0:
            return await ctx.send("❌ Slot bets must exceed 0 coins.")
        if bet_amount > 10000:
            return await ctx.send("❌ Maximum slots wager cap is **10,000** 🪙.")

        user = self.get_user(ctx.author.id)
        if user["coins"] < bet_amount:
            return await ctx.send(f"❌ You do not hold **{bet_amount}** 🪙 in your wallet.")

        user["coins"] -= bet_amount
        self.save_user(ctx.author.id, user)

        symbols = {
            "🍒": {"weight": 50, "mult": 2},
            "🍋": {"weight": 35, "mult": 3},
            "🍇": {"weight": 20, "mult": 5},
            "💎": {"weight": 10, "mult": 10},
            "7️⃣": {"weight": 5, "mult": 25}
        }
        
        sym_list = list(symbols.keys())
        sym_weights = [item["weight"] for item in symbols.values()]

        embed = discord.Embed(title="🎰 Slots: Spinning Bars...", color=discord.Color.orange())
        embed.description = "🎰 [ ⬛ | ⬛ | ⬛ ] 🎰"
        slots_msg = await ctx.send(embed=embed)

        for roll_idx in range(4):
            r1 = random.choice(sym_list)
            r2 = random.choice(sym_list)
            r3 = random.choice(sym_list)
            embed.description = f"🎰 [  {r1}  |  {r2}  |  {r3}  ] 🎰"
            try: await slots_msg.edit(embed=embed)
            except Exception: pass
            await asyncio.sleep(1.0)

        landed = random.choices(sym_list, weights=sym_weights, k=3)
        res_r1, res_r2, res_r3 = landed

        embed.description = f"🎰 [  {res_r1}  |  {res_r2}  |  {res_r3}  ] 🎰"
        
        winnings = 0
        if res_r1 == res_r2 == res_r3:
            multiplier = symbols[res_r1]["mult"]
            winnings = bet_amount * multiplier
            embed.title = "🎰 Slots: JACKPOT!"
            embed.color = discord.Color.gold()
            embed.description += f"\n\n🎉 Triple matches! **Landed {res_r1} Jackpot!**\n**Returned:** `{winnings}` 🪙 ({multiplier}x wager multiplier)"
        elif res_r1 == res_r2 or res_r2 == res_r3 or res_r1 == res_r3:
            matched_sym = res_r2 if (res_r1 == res_r2 or res_r2 == res_r3) else res_r1
            multiplier = max(1, int(symbols[matched_sym]["mult"] * 0.5))
            winnings = bet_amount * multiplier
            embed.title = "🎰 Slots: Double Match Win!"
            embed.color = discord.Color.green()
            embed.description += f"\n\n✅ Double matches! **Landed {matched_sym} Double!**\n**Returned:** `{winnings}` 🪙 ({multiplier}x wager multiplier)"
        else:
            penalty = int(bet_amount * 0.25)
            user["coins"] = max(0, user["coins"] - penalty)
            self.save_user(ctx.author.id, user)
            
            embed.title = "🎰 Slots: Loser"
            embed.color = discord.Color.red()
            embed.description += f"\n\n❌ No matches. Better luck next spin!\n⚠️ **Penalty Applied:** Lost your wager + an additional **{penalty}** 🪙 (25% bet penalty)."

        user = self.get_user(ctx.author.id)
        if winnings > 0:
            user["coins"] += winnings
            self.save_user(ctx.author.id, user)
            
        try: await slots_msg.edit(embed=embed)
        except Exception: pass

    @commands.command(name="wheelspin")
    @is_allowed_channel()
    async def wheelspin_multiplayer(self, ctx, target: discord.Member, amount: int):
        if target == ctx.author:
            return await ctx.send("❌ Challenge must be initiated on another driver.")
        if target.bot:
            return await ctx.send("❌ Challenge must be initiated on a player.")
        if amount <= 0:
            return await ctx.send("❌ Wager must exceed 0 coins.")

        p_a = ctx.author
        p_b = target

        user_a = self.get_user(p_a.id)
        user_b = self.get_user(p_b.id)

        if user_a["coins"] < amount:
            return await ctx.send(f"❌ You do not hold **{amount}** 🪙 in your wallet.")
        if user_b["coins"] < amount:
            return await ctx.send(f"❌ Challenged driver does not hold **{amount}** 🪙.")

        chal_embed = discord.Embed(
            title="🎡 Wheelspin Challenge Invite",
            description=f"{p_b.mention}, you have been challenged by {p_a.mention} to a Wheelspin Duel!\n"
                        f"**Combined Wager Pot:** `{amount * 2}` 🪙 (`{amount}` 🪙 each)\n\n*Select options below to proceed!*",
            color=discord.Color.blue()
        )
        chal_view = ChallengeButtons(p_a, p_b)
        chal_msg = await ctx.send(content=p_b.mention, embed=chal_embed, view=chal_view)

        await chal_view.wait()
        if not chal_view.accepted:
            try: await chal_msg.delete()
            except Exception: pass
            return await ctx.send(f"❌ Duel rejected or timed out by {p_b.name}.")

        try: await chal_msg.delete()
        except Exception: pass

        user_a = self.get_user(p_a.id)
        user_b = self.get_user(p_b.id)
        if user_a["coins"] < amount or user_b["coins"] < amount:
            return await ctx.send("❌ Balance verification check failed. Cancelled.")

        user_a["coins"] -= amount
        user_b["coins"] -= amount
        self.save_user(p_a.id, user_a)
        self.save_user(p_b.id, user_b)

        anim_embed = discord.Embed(title="🎡 Spinning Wheel...", color=discord.Color.dark_grey())
        anim_msg = await ctx.send(embed=anim_embed)
        
        outcomes = [" [1] ", " [2] ", " [Blank] "]
        for idx in range(5):
            random.shuffle(outcomes)
            anim_embed.description = f"Wheel rotating...\n\n### `[  {outcomes[0]}  |  ⭐ {outcomes[1]} ⭐  |  {outcomes[2]}  ]`"
            try: await anim_msg.edit(embed=anim_embed)
            except Exception: pass
            await asyncio.sleep(0.8)

        roll = random.randint(1, 100)
        if roll <= 42:
            landed = "1"
            winner = p_a
            color = discord.Color.green()
        elif roll <= 84:
            landed = "2"
            winner = p_b
            color = discord.Color.green()
        else:
            landed = "Blank"
            winner = None
            color = discord.Color.red()

        result_embed = discord.Embed(title="🎡 Wheel spin landed!", color=color)
        user_a = self.get_user(p_a.id)
        user_b = self.get_user(p_b.id)

        pot = amount * 2

        if winner:
            result_embed.description = f"Wheel landed on: **[{landed}]**\n\n👑 **Winner:** {winner.mention}\n**Coins Won:** `{pot:,}` 🪙"
            if winner == p_a:
                user_a["coins"] += pot
            else:
                user_b["coins"] += pot
        else:
            consolation = int(amount * 0.25)
            user_a["coins"] += consolation
            user_b["coins"] += consolation
            result_embed.description = f"Wheel landed on: **[Blank]**\n\n❌ **Both drivers lost the primary pot!**\n" \
                                       f"🛡️ *Consolidation 25% refund applied: both players refunded `{consolation:,}` 🪙.*"

        self.save_user(p_a.id, user_a)
        self.save_user(p_b.id, user_b)

        try: await anim_msg.delete()
        except Exception: pass
        await ctx.send(embed=result_embed)

async def setup(bot):
    await bot.add_cog(EconomyCog(bot))
