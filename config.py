# ==========================================
# NIGHT CORSA NPC - CONFIGURATION FILE
# ==========================================

# --- SERVER IDS ---
# Note: Since you made a new server, you will need to update these channel IDs!
WELCOME_ID = 1393631532953894964
MOD_LOGS_ID = 1394014923914215648
ANNOUNCEMENTS_CHANNEL = 1393859872696828084
LOCKDOWN_CHANNELS = [
    1394057905346445593, 
    1393874245867540490, 
    1393877026364067880, 
    1393877061625577553, 
    1393877138486071377
]

# --- PERMISSIONS & ROLES ---
OWNER_IDS = [1056664927110176960, 1023657798875226114]
CO_OWNER_ID = 1023657798875226114  # <-- Changed this to YOUR ID!

# Replace these 0s with the actual Role IDs from your new server settings
DEV_ROLE_ID = 0
MOD_ROLE_ID = 0
ADMIN_ROLE_ID = 0

# Your !ping command aliases mapping to actual Role IDs
PING_ALIASES = {
    "dev": DEV_ROLE_ID,
    "mod": MOD_ROLE_ID,
    "admin": ADMIN_ROLE_ID,
    # Add more here as needed: "shortcut": ROLE_ID
}

# --- SECURITY ---
# Server IDs where staff applicants will trigger an alert
EXPLOIT_SERVERS = [123456789, 987654321] 

# --- REACTION ROLES DATA ---
CARS_1 = {
    "◯◯◯◯ Audi": ("・ ᴀᴜᴅɪ", None), 
    "☤ Alfa Romeo": ("・ ᴀʟғᴀ ʀᴏᴍᴇᴏ", None), 
    "ʚBɞ Bentley": ("・ ʙᴇɴᴛʟᴇʏ", None), 
    "⊕ BMW": ("・ ʙᴍᴡ", None), 
    "ЄB Bugatti": ("・ ʙᴜɢᴀᴛᴛɪ", None), 
    "✛ Chevrolet": ("・ ᴄʜᴇᴠʀᴏʟᴇᴛ", None), 
    "// Dodge": ("・ ᴅᴏᴅɢᴇ", None), 
    "♞ Ferrari": ("・ ғᴇʀʀᴀʀɪ", None), 
    "⬭ Ford": ("・ ғᴏʀᴅ", None), 
    "Ⱨ Honda": ("・ ʜᴏɴᴅᴀ", None), 
    "ℋ Hyundai": ("・ ʜʏᴜɴᴅᴀɪ", None), 
    "Ꝏ Infiniti": ("・ ɪɴғɪɴɪᴛɪ", None), 
    "⟆ Jaguar": ("・ ᴊᴀɢᴜᴀʀ", None)
}

CARS_2 = {
    "🛡 Koenigsegg": ("・ ᴋᴏᴇɴɪɢsᴇɢɢ", None), 
    "♉ Lamborghini": ("・ ʟᴀᴍʙᴏʀɢʜɪɴɪ", None), 
    "Ⱡ Lexus": ("・ ʟᴇxᴜs", None), 
    "⋏ McLaren": ("・ ᴍᴄʟᴀʀᴇɴ", None), 
    "✇ Mercedes": ("・ ᴍᴇʀᴄᴇᴅᴇs", None), 
    "❖ Mitsubishi": ("・ ᴍɪᴛsᴜʙɪsʜɪ", None), 
    "Ƥ Pagani": ("・ ᴘᴀɢᴀɴɪ", None), 
    "🛡 Porsche": ("・ ᴘᴏʀsᴄʜᴇ", None), 
    "ℜℜ Rolls Royce": ("・ ʀᴏʟʟs ʀᴏʏᴄᴇ", None), 
    "✧ Subaru": ("・ sᴜʙᴀʀᴜ", None), 
    "♈ Toyota": ("・ ᴛᴏʏᴏᴛᴀ", None), 
    "Ⓥ Volkswagen": ("・ ᴠᴏʟᴋsᴡᴀɢᴇɴ", None), 
    "♂ Volvo": ("・ ᴠᴏʟᴠᴏ", None)
}

CONTINENTS = {
    "North America": ("・ ɴᴏʀᴛʜ ᴀᴍᴇʀɪᴄᴀ", "🌎"), 
    "South America": ("・ sᴏᴜᴛʜ ᴀᴍᴇʀɪᴄᴀ", "🌎"), 
    "Europe": ("・ ᴇᴜʀᴏᴘᴇ", "🌍"), 
    "Africa": ("・ ᴀғʀɪᴄᴀ", "🌍"), 
    "Asia": ("・ ᴀsɪᴀ", "🌏"), 
    "Oceania": ("・ ᴏᴄᴇᴀɴɪᴀ", "🌏")
}

COLORS = {
    "Red": ("・ ʀᴇᴅ", "🔴"), 
    "Blue": ("・ ʙʟᴜᴇ", "🔵"), 
    "Green": ("・ ɢʀᴇᴇɴ", "🟢"), 
    "Yellow": ("・ ʏᴇʟʟᴏᴡ", "🟡"), 
    "Purple": ("・ ᴘᴜʀᴘʟᴇ", "🟣"), 
    "Orange": ("・ ᴏʀᴀɴɢᴇ", "🟠"), 
    "Black": ("・ ʙʟᴀᴄᴋ", "⚫"), 
    "White": ("・ ᴡʜɪᴛᴇ", "⚪")
}

PINGS = {
    "Announcements": ("・ ᴀɴɴᴏᴜɴᴄᴇᴍᴇɴᴛs ᴘɪɴɢ", "📢"), 
    "Leaks": ("・ ʟᴇᴀᴋs ᴘɪɴɢ", "🚨"), 
    "Giveaways": ("・ ɢɪᴠᴇᴀᴡᴀʏs ᴘɪɴɢ", "🎉"), 
    "Events": ("・ ᴇᴠᴇɴᴛs ᴘɪɴɢ", "📅"), 
    "News": ("・ ɴᴇᴡs ᴘɪɴɢ", "📰")
}