"""
Bot Discord tout-en-un (préfixe +) : tickets, modération, giveaways, annonces, DM all, anti-raid.

👉 Il n'y a RIEN à modifier dans ce fichier.
   Au premier lancement, le bot te demande ton token et le garde dans token.txt.
   Tous les réglages (rôles staff, annonces, anti-raid...) se font directement sur Discord,
   serveur par serveur, avec les commandes. Tape +help sur ton serveur.
"""
import asyncio
import json
import os
import random
import sys
import traceback
from collections import deque
from datetime import datetime, timedelta

def pause(message: str = "\nAppuie sur Entrée pour fermer...") -> None:
    """Attend une touche quand tu lances le bot à la main ; ne bloque pas sur un hébergeur."""
    if sys.stdin and sys.stdin.isatty():
        input(message)


try:
    import discord
    from discord.ext import commands, tasks
except ImportError:
    print("❌ La bibliothèque discord.py n'est pas installée.")
    print("   Ouvre un terminal et tape :  pip install discord.py")
    print("   (sur Windows, sinon :  py -m pip install discord.py)")
    pause()
    raise SystemExit

# =============================================================================
#  Réglages par défaut (tu n'as normalement pas besoin d'y toucher)
# =============================================================================
PREFIX = "+"
TOKEN = ""  # facultatif : sinon le bot te le demande au premier lancement (token.txt)

GLASS = 0x2B2D31  # même couleur que le fond de Discord : la barre de l'embed disparaît = bulle « transparente »

REMINDER_HOURS_BEFORE = 3   # rappel automatique X heures avant l'heure limite d'une annonce
DMALL_DELAY = 3.0           # secondes entre deux MP de +dmall (évite que Discord te sanctionne)
DURATION_CHOICES = (1, 2, 3, 5, 7, 10, 14, 30)  # durées proposées pour un giveaway (jours)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Railway : monter un Volume sur /data et définir DATA_DIR=/data.
# En local, les données restent dans le dossier du programme.
DATA_DIR = os.getenv("DATA_DIR", BASE_DIR)
os.makedirs(DATA_DIR, exist_ok=True)
TOKEN_FILE = os.path.join(DATA_DIR, "token.txt")
DATA_FILE = os.path.join(DATA_DIR, "data.json")
# Premier démarrage sur un volume vide : importer les données fournies avec le déploiement.
_SEED_DATA_FILE = os.path.join(BASE_DIR, "data.json")
if not os.path.exists(DATA_FILE) and os.path.abspath(_SEED_DATA_FILE) != os.path.abspath(DATA_FILE) and os.path.exists(_SEED_DATA_FILE):
    import shutil
    shutil.copy2(_SEED_DATA_FILE, DATA_FILE)


# =============================================================================
#  Token (demandé une seule fois, puis gardé dans token.txt)
# =============================================================================
def get_token() -> str:
    token = os.getenv("DISCORD_TOKEN", "").strip() or TOKEN.strip()
    if not token and os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "r", encoding="utf-8") as f:
            token = f.read().strip()
    if not token and not (sys.stdin and sys.stdin.isatty()):
        print("❌ Token introuvable. Sur un hébergeur, ajoute la variable d'environnement DISCORD_TOKEN")
        print("   (ou envoie un fichier token.txt à côté de bot.py).")
        return ""
    if not token:
        print("🔑 Premier lancement : colle le token de ton bot")
        print("   (portail développeur Discord > ton application > Bot > Reset Token).")
        token = input("Token : ").strip().strip('"').strip("'")
        if token:
            with open(TOKEN_FILE, "w", encoding="utf-8") as f:
                f.write(token)
            print("✅ Token enregistré dans token.txt (ne le partage jamais).\n")
    return token


# =============================================================================
#  Données sauvegardées (data.json) : tout est séparé par serveur
# =============================================================================
def _read_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


data = _read_json(DATA_FILE)
# Reprise des anciens fichiers des versions précédentes
for _key, _legacy in (("giveaways", "giveaways.json"), ("announcements", "announcements.json")):
    if _key not in data:
        data[_key] = _read_json(os.path.join(DATA_DIR, _legacy))
data.setdefault("staff_roles", {})   # { id_serveur: [id_role, ...] }
data.setdefault("command_roles", {})  # { id_serveur: {"moderation": [], "giveaway": [], "annonce": []} }
data.setdefault("command_logs", {})   # { id_serveur: id_salon }
data.setdefault("welcome_channels", {})  # { id_serveur: id_salon }
data.setdefault("welcome_roles", {})     # { id_serveur: id_role }
data.setdefault("welcome_role_enabled", {})  # { id_serveur: bool }
data.setdefault("antiraid", {})      # { id_serveur: {réglages} }
data.setdefault("sanctions", {})      # { id_serveur: { id_membre: [historique] } }
data.setdefault("role_saver", {})     # { id_serveur: { id_membre: [id_role, ...] } }
data.setdefault("giveaway_winner_roles", {})  # { id_serveur: id_role attribué aux gagnants }
data.setdefault("embed_color", GLASS)  # couleur globale des embeds, modifiable avec +couleur
# Migration unique vers le nouveau style transparent (si tu avais encore l'ancienne couleur bleue par défaut)
if not data.get("glass_migrated"):
    if data.get("embed_color") in (None, 0x5865F2):
        data["embed_color"] = GLASS
    data["glass_migrated"] = True

giveaways = data["giveaways"]          # { id_message: {...} }
announcements = data["announcements"]  # { id_message: {...} }


def save_data() -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f)


# =============================================================================
#  Jolis messages (embeds)
# =============================================================================
COLORS = {
    "ok": 0x57F287,
    "error": 0xED4245,
    "info": 0x5865F2,
    "warn": 0xFEE75C,
    "gold": 0xF1C40F,
    "dark": 0x2B2D31,
}


def get_embed_color() -> int:
    """Couleur des embeds (commune à tous les serveurs). Par défaut : transparent (GLASS)."""
    try:
        return int(data.get("embed_color", GLASS))
    except (TypeError, ValueError):
        return GLASS


def make_embed(title: str = "", description: str = "", kind: str = "info") -> discord.Embed:
    """Bulle « verre » : la barre de couleur se fond dans Discord, pas de pied de page ni d'horodatage."""
    return discord.Embed(
        title=title or None,
        description=description or None,
        color=get_embed_color(),
    )


def kv_line(icon: str, label: str, value) -> str:
    """Une ligne propre : « 👤 **Libellé** › valeur »."""
    return f"{icon} **{label}** › {value}"


def subtext(text: str) -> str:
    """Petit texte grisé (sous-texte Discord), ligne par ligne."""
    return "\n".join(f"-# {line}" for line in str(text).split("\n"))


def announce_embed(text: str, ts: int, role, guild) -> discord.Embed:
    embed = make_embed("📢 Annonce", (
        f"{text[:3600]}\n\n"
        + kv_line("⏰", "Heure limite", f"<t:{ts}:t> (<t:{ts}:R>)") + "\n"
        + kv_line("👥", "Rôle concerné", role.mention) + "\n"
        + subtext("✅ Réagis à ce message avec ✅")
    ))
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    return embed


async def ok(ctx: commands.Context, title: str, description: str = "", **kwargs):
    return await ctx.send(embed=make_embed(f"✅ {title}", description, "ok"), **kwargs)


async def fail(ctx: commands.Context, description: str, title: str = "Impossible", **kwargs):
    return await ctx.send(embed=make_embed(f"❌ {title}", description, "error"), **kwargs)


def tell(interaction: discord.Interaction, description: str, kind: str = "error"):
    """Réponse privée (visible uniquement par la personne qui a cliqué)."""
    icon = {"ok": "✅", "error": "❌", "warn": "⚠️", "info": "ℹ️"}.get(kind, "")
    return interaction.response.send_message(
        embed=make_embed(f"{icon} {description}", kind=kind), ephemeral=True
    )


class ConfirmView(discord.ui.View):
    """Boutons Confirmer / Annuler (seul l'auteur de la commande peut cliquer)."""

    def __init__(self, author_id: int, timeout: float = 60):
        super().__init__(timeout=timeout)
        self.author_id = author_id
        self.value = None

    async def _check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await tell(interaction, "Ce bouton n'est pas pour toi.")
            return False
        return True

    @discord.ui.button(label="Confirmer", emoji="✅", style=discord.ButtonStyle.green)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if await self._check(interaction):
            self.value = True
            await interaction.response.defer()
            self.stop()

    @discord.ui.button(label="Annuler", emoji="✖️", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if await self._check(interaction):
            self.value = False
            await interaction.response.defer()
            self.stop()


async def ask_confirmation(ctx: commands.Context, embed: discord.Embed) -> bool:
    view = ConfirmView(ctx.author.id)
    message = await ctx.send(embed=embed, view=view)
    await view.wait()
    if view.value:
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        return True
    try:
        await message.edit(
            embed=make_embed("✖️ Annulé", "Aucune action n'a été effectuée.", "dark"), view=None
        )
    except discord.HTTPException:
        pass
    return False


# =============================================================================
#  Le bot
# =============================================================================
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.voice_states = True


class MonBot(commands.Bot):
    async def setup_hook(self):
        # Les boutons restent actifs même après un redémarrage du bot
        self.add_view(TicketPanel())
        self.add_view(CloseView())
        self.add_view(GiveawayJoinView())
        await start_oauth_server()
        announce_loop.start()
        giveaway_loop.start()


bot = MonBot(command_prefix=PREFIX, intents=intents, help_command=None)


@bot.check
async def only_in_servers(ctx: commands.Context) -> bool:
    if ctx.guild is None:
        raise commands.NoPrivateMessage()
    return True


# =============================================================================
# =============================================================================
#  🔐 Accès aux catégories de commandes + salon de logs
# =============================================================================
async def set_command_role(ctx: commands.Context, category: str, role: discord.Role):
    ids = command_role_ids(ctx.guild, category)
    if role.id not in ids:
        ids.append(role.id)
        save_data()
    labels = {"moderation": "Modération", "giveaway": "Giveaway", "annonce": "Annonces"}
    await ok(ctx, "Accès accordé", f"{role.mention} peut maintenant utiliser les commandes **{labels[category]}**.")


@bot.command(name="moderationadd")
@commands.has_permissions(administrator=True)
async def moderation_add(ctx: commands.Context, role: discord.Role):
    await set_command_role(ctx, "moderation", role)


@bot.command(name="giveawayadd")
@commands.has_permissions(administrator=True)
async def giveaway_add(ctx: commands.Context, role: discord.Role):
    await set_command_role(ctx, "giveaway", role)


@bot.command(name="annonceadd")
@commands.has_permissions(administrator=True)
async def annonce_add(ctx: commands.Context, role: discord.Role):
    await set_command_role(ctx, "annonce", role)


@bot.command(name="moderationremove")
@commands.has_permissions(administrator=True)
async def moderation_remove(ctx: commands.Context, role: discord.Role):
    ids = command_role_ids(ctx.guild, "moderation")
    if role.id in ids:
        ids.remove(role.id)
        save_data()
    await ok(ctx, "Accès retiré", f"{role.mention} ne peut plus utiliser les commandes de modération.")


@bot.command(name="giveawayremove")
@commands.has_permissions(administrator=True)
async def giveaway_remove(ctx: commands.Context, role: discord.Role):
    ids = command_role_ids(ctx.guild, "giveaway")
    if role.id in ids:
        ids.remove(role.id)
        save_data()
    await ok(ctx, "Accès retiré", f"{role.mention} ne peut plus gérer les giveaways.")


@bot.command(name="annonceremove")
@commands.has_permissions(administrator=True)
async def annonce_remove(ctx: commands.Context, role: discord.Role):
    ids = command_role_ids(ctx.guild, "annonce")
    if role.id in ids:
        ids.remove(role.id)
        save_data()
    await ok(ctx, "Accès retiré", f"{role.mention} ne peut plus utiliser les commandes d'annonces.")


@bot.command(name="salonlogsadd")
@commands.has_permissions(administrator=True)
async def salon_logs_add(ctx: commands.Context, channel: discord.TextChannel):
    data["command_logs"][str(ctx.guild.id)] = channel.id
    save_data()
    await ok(ctx, "Salon de logs configuré", f"Les commandes seront enregistrées dans {channel.mention}.")


@bot.command(name="salonarriveconfig")
@commands.has_permissions(administrator=True)
async def salon_arrive_config(ctx: commands.Context, channel: discord.TextChannel):
    data["welcome_channels"][str(ctx.guild.id)] = channel.id
    save_data()
    await ok(ctx, "Salon d'arrivée configuré", f"La carte de bienvenue sera publiée dans {channel.mention}.")


@bot.command(name="roledebienvenue")
@commands.has_permissions(administrator=True)
async def role_de_bienvenue(ctx: commands.Context, role: discord.Role):
    data["welcome_roles"][str(ctx.guild.id)] = role.id
    save_data()
    enabled = data["welcome_role_enabled"].get(str(ctx.guild.id), False)
    status = "activée" if enabled else "désactivée pour le moment"
    await ok(ctx, "Rôle de bienvenue configuré", f"Le rôle {role.mention} est enregistré. Attribution automatique {status}.\nActive-la avec `{PREFIX}rolebienvenueon`.")


@bot.command(name="rolebienvenueon")
@commands.has_permissions(administrator=True)
async def role_bienvenue_on(ctx: commands.Context):
    if not data["welcome_roles"].get(str(ctx.guild.id)):
        return await fail(ctx, f"Configure d'abord un rôle avec `{PREFIX}roledebienvenue @role`.")
    data["welcome_role_enabled"][str(ctx.guild.id)] = True
    save_data()
    await ok(ctx, "Attribution automatique activée", "Les nouveaux membres recevront le rôle configuré.")


@bot.command(name="rolebienvenueoff")
@commands.has_permissions(administrator=True)
async def role_bienvenue_off(ctx: commands.Context):
    data["welcome_role_enabled"][str(ctx.guild.id)] = False
    save_data()
    await ok(ctx, "Attribution automatique désactivée", "Les nouveaux membres ne recevront plus automatiquement le rôle.")


@bot.listen("on_command_completion")
async def log_command_usage(ctx: commands.Context):
    if ctx.guild is None:
        return
    channel_id = data.get("command_logs", {}).get(str(ctx.guild.id))
    channel = ctx.guild.get_channel(channel_id) if channel_id else None
    if channel is None:
        return
    try:
        embed = make_embed("📋 Commande utilisée", kind="info")
        embed.add_field(name="Membre", value=f"{ctx.author.mention} (`{ctx.author.id}`)", inline=False)
        embed.add_field(name="Commande", value=f"`{ctx.message.content[:900]}`", inline=False)
        embed.add_field(name="Salon", value=ctx.channel.mention, inline=True)
        await channel.send(embed=embed)
    except discord.HTTPException:
        pass


#  🎫 Tickets
# =============================================================================
TICKET_TYPES = {
    "ticket": {
        "label": "Ticket",
        "emoji": "🎫",
        "style": discord.ButtonStyle.blurple,
        "category": "🎫 Tickets",
        "prefix": "ticket",
        "desc": "Ouvrir un ticket pour contacter le staff ou demander de l'aide.",
        "welcome": "Explique clairement **ta demande** et donne toutes les informations utiles. Le staff te répondra dès que possible.",
    },
    "gagnant": {
        "label": "Gagnant",
        "emoji": "🏆",
        "style": discord.ButtonStyle.green,
        "category": "🏆 Gagnants",
        "prefix": "gagnant",
        "desc": "Ouvrir un ticket si tu as gagné un giveaway et réclamer ton lot.",
        "welcome": "Félicitations ! 🎉 Indique **le giveaway que tu as gagné** et joins si possible une capture du résultat. Le staff vérifiera ta victoire et t'aidera à récupérer ton lot.",
    },
    "question": {
        "label": "Question",
        "emoji": "❓",
        "style": discord.ButtonStyle.gray,
        "category": "❓ Questions",
        "prefix": "question",
        "desc": "Poser une question ou demander une information.",
        "welcome": "Pose **ta question** avec un maximum de détails. Le staff te répondra dès que possible.",
    },
    "achat": {
        "label": "Achat",
        "emoji": "🛒",
        "style": discord.ButtonStyle.green,
        "category": "🛒 Achats",
        "prefix": "achat",
        "desc": "Faire une demande liée à un achat.",
        "welcome": "Indique **ce que tu souhaites acheter** (ou ton problème lié à un achat) avec un maximum de détails. Le staff te répondra dès que possible.",
    },
    "recrutement": {
        "label": "Recrutement",
        "emoji": "📋",
        "style": discord.ButtonStyle.blurple,
        "category": "📋 Recrutement",
        "prefix": "recrutement",
        "desc": "Déposer une candidature pour rejoindre l'équipe.",
        "welcome": "Présente ta **candidature** : indique le poste souhaité, tes motivations, tes disponibilités et toute expérience utile. Le staff étudiera ta demande et reviendra vers toi.",
    },
}


def is_ticket(channel) -> bool:
    return isinstance(channel, discord.TextChannel) and bool(
        channel.topic and channel.topic.startswith("ticket:")
    )


def ticket_owner_id(channel) -> int:
    return int(channel.topic.split(":")[1])


def staff_ids(guild: discord.Guild) -> list:
    return data["staff_roles"].get(str(guild.id), [])


def command_role_ids(guild: discord.Guild, category: str) -> list:
    cfg = data["command_roles"].setdefault(str(guild.id), {})
    return cfg.setdefault(category, [])


async def category_access(ctx: commands.Context, category: str) -> bool:
    if ctx.guild is None:
        return False
    if ctx.author.guild_permissions.administrator:
        return True
    if any(role.id in command_role_ids(ctx.guild, category) for role in ctx.author.roles):
        return True
    raise commands.CheckFailure(f"Accès réservé à la catégorie {category}.")


def moderation_access():
    return commands.check(lambda ctx: category_access(ctx, "moderation"))


def giveaway_access():
    return commands.check(lambda ctx: category_access(ctx, "giveaway"))


def annonce_access():
    return commands.check(lambda ctx: category_access(ctx, "annonce"))


def can_manage_ticket(member: discord.Member, channel) -> bool:
    return (
        member.guild_permissions.manage_channels
        or member.id == ticket_owner_id(channel)
        or any(r.id in staff_ids(member.guild) for r in member.roles)
    )


async def delete_ticket_later(channel: discord.TextChannel, who) -> None:
    await asyncio.sleep(5)
    try:
        await channel.delete(reason=f"Ticket fermé par {who}")
    except discord.HTTPException:
        pass


class CloseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Fermer le ticket",
        emoji="🔒",
        style=discord.ButtonStyle.secondary,
        custom_id="ticket:close",
    )
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = interaction.channel
        if not is_ticket(channel):
            return await tell(interaction, "Ce salon n'est pas un ticket.")
        if not can_manage_ticket(interaction.user, channel):
            return await tell(interaction, "Tu ne peux pas fermer ce ticket.")
        await interaction.response.send_message(
            embed=make_embed("🔒 Ticket fermé", f"Fermé par {interaction.user.mention}.\nSuppression dans **5 secondes**...", "warn")
        )
        await delete_ticket_later(channel, interaction.user)


async def create_ticket(interaction: discord.Interaction, kind: str):
    cfg = TICKET_TYPES[kind]
    guild = interaction.guild
    user = interaction.user
    topic = f"ticket:{user.id}:{kind}"

    # Un seul ticket ouvert par catégorie et par personne
    for ch in guild.text_channels:
        if ch.topic == topic or (kind == "ticket" and ch.topic == f"ticket:{user.id}"):
            return await tell(interaction, f"Tu as déjà un ticket « {cfg['label']} » ouvert : {ch.mention}", "warn")

    await interaction.response.defer(ephemeral=True)  # la création peut prendre quelques secondes

    category = discord.utils.get(guild.categories, name=cfg["category"])
    if category is None:
        category = await guild.create_category(
            cfg["category"],
            overwrites={guild.default_role: discord.PermissionOverwrite(view_channel=False)},
        )

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        user: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True, attach_files=True
        ),
        guild.me: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, manage_channels=True
        ),
    }
    staff_roles_found = []
    for role_id in staff_ids(guild):
        role = guild.get_role(role_id)
        if role:
            staff_roles_found.append(role)
            overwrites[role] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True
            )

    channel = await guild.create_text_channel(
        name=f"{cfg['prefix']}-{user.name}",
        category=category,
        overwrites=overwrites,
        topic=topic,
        reason=f"Ticket {cfg['label']} ouvert par {user}",
    )

    embed = discord.Embed(
        title=f"{cfg['emoji']}  {cfg['label']}",
        description=(
            f"-# SUPPORT · {guild.name}\n\n"
            f"Bienvenue {user.mention} 👋\n"
            f"{cfg['welcome']}\n\n"
            "Un membre du staff prendra ta demande en charge dès que possible.\n\n"
            f"-# 🛠️ `{PREFIX}add @membre` · `{PREFIX}remove @membre` · `{PREFIX}rename <nom>`\n"
            "-# 🔒 Quand c'est terminé, clique sur **Fermer le ticket**."
        ),
        color=get_embed_color(),
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)

    content = user.mention
    if staff_roles_found:
        content += " " + " ".join(r.mention for r in staff_roles_found)
    await channel.send(
        content=content,
        embed=embed,
        view=CloseView(),
        allowed_mentions=discord.AllowedMentions(users=True, roles=True),
    )
    await interaction.followup.send(
        embed=make_embed("🎫 Ticket créé", f"Ton ticket est ici : {channel.mention}", "ok"), ephemeral=True
    )


class TicketCategorySelect(discord.ui.Select):
    """Menu déroulant persistant pour choisir le motif du ticket."""

    def __init__(self):
        options = [
            discord.SelectOption(
                label="Achat",
                value="achat",
                emoji="🛒",
                description="Demande liée à un achat",
            ),
            discord.SelectOption(
                label="Ticket",
                value="ticket",
                emoji="🎫",
                description="Contacter le staff ou demander de l'aide",
            ),
            discord.SelectOption(
                label="Gagnant",
                value="gagnant",
                emoji="🏆",
                description="Réclamer un lot remporté lors d'un giveaway",
            ),
            discord.SelectOption(
                label="Question",
                value="question",
                emoji="❓",
                description="Poser une question ou demander une information",
            ),
            discord.SelectOption(
                label="Recrutement",
                value="recrutement",
                emoji="📋",
                description="Déposer une candidature pour rejoindre l'équipe",
            ),
        ]
        super().__init__(
            placeholder="Choisis une catégorie…",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="ticket:category_select",
        )

    async def callback(self, interaction: discord.Interaction):
        await create_ticket(interaction, self.values[0])


class TicketPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketCategorySelect())


def build_ticket_embed(guild: discord.Guild) -> discord.Embed:
    embed = discord.Embed(
        description=(
            "### 🎫 Support\n"
            "Choisis la catégorie de ta demande : un salon privé sera créé rien que pour toi.\n\n"
            "🛒 **Achat**\n-# Demande liée à un achat\n"
            "🎫 **Ticket**\n-# Aide, problème ou signalement\n"
            "🏆 **Gagnant**\n-# Récupérer ton lot après un giveaway\n"
            "❓ **Question**\n-# Demander une information\n"
            "📋 **Recrutement**\n-# Déposer une candidature pour rejoindre l'équipe\n\n"
            "-# Un ticket par catégorie · Merci pour ta compréhension"
        ),
        color=get_embed_color(),
    )
    # Nom et photo du serveur récupérés automatiquement
    embed.set_author(name=guild.name, icon_url=guild.icon.url if guild.icon else None)
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    return embed


@bot.command(name="ticketpanel")
@commands.has_permissions(administrator=True)
async def ticketpanel(ctx: commands.Context):
    """+ticketpanel : poste le panneau de tickets."""
    guild = ctx.guild
    embed = build_ticket_embed(guild)
    await ctx.send(embed=embed, view=TicketPanel())
    try:
        await ctx.message.delete()
    except discord.HTTPException:
        pass
    if not staff_ids(guild):
        await ctx.send(
            embed=make_embed(
                "💡 Astuce",
                f"Aucun rôle staff n'est configuré : seuls les administrateurs verront les tickets.\n"
                f"Utilise `{PREFIX}staffrole add @role` pour donner accès aux tickets à ton équipe.",
                "warn",
            ),
            delete_after=30,
        )


@bot.group(name="staffrole", invoke_without_command=True)
@commands.has_permissions(administrator=True)
async def staffrole_group(ctx: commands.Context):
    """+staffrole : liste les rôles qui ont accès aux tickets."""
    ids = staff_ids(ctx.guild)
    embed = make_embed("🛡️ Rôles staff (tickets)", kind="info")
    if ids:
        embed.description = "\n".join(f"• <@&{i}>" for i in ids)
    else:
        embed.description = "Aucun rôle configuré (seuls les administrateurs voient les tickets)."
    embed.add_field(
        name="Commandes",
        value=f"`{PREFIX}staffrole add @role`\n`{PREFIX}staffrole remove @role`",
        inline=False,
    )
    await ctx.send(embed=embed)


@staffrole_group.command(name="add")
@commands.has_permissions(administrator=True)
async def staffrole_add(ctx: commands.Context, role: discord.Role):
    ids = data["staff_roles"].setdefault(str(ctx.guild.id), [])
    if role.id not in ids:
        ids.append(role.id)
        save_data()
    count = 0
    for ch in ctx.guild.text_channels:  # accès aussi aux tickets déjà ouverts
        if is_ticket(ch):
            try:
                await ch.set_permissions(role, view_channel=True, send_messages=True, read_message_history=True)
                count += 1
            except discord.HTTPException:
                pass
    await ok(
        ctx, "Rôle staff ajouté",
        f"{role.mention} a maintenant accès aux tickets (nouveaux + **{count}** déjà ouvert(s)).",
        allowed_mentions=discord.AllowedMentions.none(),
    )


@staffrole_group.command(name="remove")
@commands.has_permissions(administrator=True)
async def staffrole_remove(ctx: commands.Context, role: discord.Role):
    ids = data["staff_roles"].setdefault(str(ctx.guild.id), [])
    if role.id in ids:
        ids.remove(role.id)
        save_data()
    for ch in ctx.guild.text_channels:
        if is_ticket(ch):
            try:
                await ch.set_permissions(role, overwrite=None)
            except discord.HTTPException:
                pass
    await ok(
        ctx, "Rôle staff retiré", f"{role.mention} n'a plus accès aux tickets.",
        allowed_mentions=discord.AllowedMentions.none(),
    )


async def ticket_guard(ctx: commands.Context) -> bool:
    if not is_ticket(ctx.channel):
        await fail(ctx, "Cette commande ne marche que **dans un ticket**.")
        return False
    if not can_manage_ticket(ctx.author, ctx.channel):
        await fail(ctx, "Tu n'as pas le droit de faire ça dans ce ticket.")
        return False
    return True


@bot.command(name="add")
async def add_to_ticket(ctx: commands.Context, member: discord.Member):
    """+add @membre : ajoute quelqu'un au ticket."""
    if not await ticket_guard(ctx):
        return
    await ctx.channel.set_permissions(
        member, view_channel=True, send_messages=True, read_message_history=True, attach_files=True
    )
    await ok(ctx, "Membre ajouté", f"{member.mention} a été ajouté au ticket.")


@bot.command(name="remove")
async def remove_from_ticket(ctx: commands.Context, member: discord.Member):
    """+remove @membre : retire quelqu'un du ticket."""
    if not await ticket_guard(ctx):
        return
    if member.id == ticket_owner_id(ctx.channel):
        return await fail(ctx, "Tu ne peux pas retirer le **créateur** du ticket.")
    await ctx.channel.set_permissions(member, overwrite=None)
    await ok(ctx, "Membre retiré", f"{member.mention} a été retiré du ticket.")


@bot.command(name="rename")
async def rename_ticket(ctx: commands.Context, *, new_name: str):
    """+rename <nom> : renomme le ticket."""
    if not await ticket_guard(ctx):
        return
    try:
        await ctx.channel.edit(name=new_name.strip()[:90], reason=f"Renommé par {ctx.author}")
    except discord.HTTPException:
        return await fail(ctx, "Discord limite à **2 renommages toutes les 10 minutes**. Réessaie plus tard.")
    await ok(ctx, "Ticket renommé", f"Nouveau nom : **{ctx.channel.name}**")


@bot.command(name="close")
async def close_ticket_cmd(ctx: commands.Context):
    """+close : ferme le ticket."""
    if not await ticket_guard(ctx):
        return
    await ctx.send(
        embed=make_embed("🔒 Ticket fermé", f"Fermé par {ctx.author.mention}.\nSuppression dans **5 secondes**...", "warn")
    )
    await delete_ticket_later(ctx.channel, ctx.author)


# =============================================================================
#  🛡️ Modération : lock / unlock / clear / ban / unban / timeout
# =============================================================================
@bot.command(name="lock")
@moderation_access()
async def lock(ctx: commands.Context, channel: discord.TextChannel = None):
    """+lock [#salon]"""
    channel = channel or ctx.channel
    overwrite = channel.overwrites_for(ctx.guild.default_role)
    overwrite.send_messages = False
    await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite)
    embed = make_embed("🔒 Salon verrouillé", f"{channel.mention} est maintenant **verrouillé**.\nLes membres ne peuvent plus y écrire.", "error")
    embed.add_field(name="👮 Modérateur", value=ctx.author.mention)
    embed.add_field(name="🔓 Pour rouvrir", value=f"`{PREFIX}unlock`")
    await ctx.send(embed=embed)


@bot.command(name="unlock")
@moderation_access()
async def unlock(ctx: commands.Context, channel: discord.TextChannel = None):
    """+unlock [#salon]"""
    channel = channel or ctx.channel
    overwrite = channel.overwrites_for(ctx.guild.default_role)
    overwrite.send_messages = None
    await channel.set_permissions(ctx.guild.default_role, overwrite=overwrite)
    embed = make_embed("🔓 Salon déverrouillé", f"{channel.mention} est de nouveau **ouvert**.\nLes membres peuvent y écrire.", "ok")
    embed.add_field(name="👮 Modérateur", value=ctx.author.mention)
    await ctx.send(embed=embed)


@bot.command(name="clear")
@moderation_access()
async def clear(ctx: commands.Context, amount: str):
    """+clear <nombre> ou +clear all"""
    if amount.lower() in ("all", "tout"):
        if not ctx.author.guild_permissions.administrator:
            return await fail(ctx, "La commande `+clear all` est réservée aux **administrateurs** (Soulless Only).")
        confirmed = await ask_confirmation(
            ctx,
            make_embed(
                "⚠️ Supprimer TOUT le salon ?",
                f"Tous les messages de {ctx.channel.mention} seront **définitivement supprimés** "
                f"(le salon est recréé à l'identique).",
                "warn",
            ),
        )
        if not confirmed:
            return
        channel = ctx.channel
        position = channel.position
        new_channel = await channel.clone(reason=f"Clear total par {ctx.author}")
        await new_channel.edit(position=position)
        await channel.delete(reason=f"Clear total par {ctx.author}")
        return await new_channel.send(
            embed=make_embed("🧹 Salon nettoyé", f"Tous les messages ont été supprimés par {ctx.author.mention}.", "ok"),
            delete_after=8,
        )

    if not amount.isdigit() or not 1 <= int(amount) <= 1000:
        return await fail(ctx, f"Donne un nombre entre **1 et 1000**, ou `{PREFIX}clear all`.")
    deleted = await ctx.channel.purge(limit=int(amount) + 1)  # +1 = la commande elle-même
    await ctx.send(
        embed=make_embed("🧹 Messages supprimés", f"**{len(deleted) - 1}** message(s) supprimé(s) par {ctx.author.mention}.", "ok"),
        delete_after=5,
    )


SALON_REPETITIONS = 1  # un seul message par salon (évite le spam)


@bot.command(name="salon")
@commands.has_permissions(administrator=True)
async def create_channels_cmd(ctx: commands.Context, nombre: int, *, message: str):
    """+salon <nombre> <message> : crée N salons et envoie le message une fois dans chacun."""
    if not 1 <= nombre <= 50:
        return await fail(ctx, "Le nombre de salons doit être entre **1 et 50** (pour éviter de bloquer Discord).")

    total_messages = nombre * SALON_REPETITIONS
    confirmed = await ask_confirmation(
        ctx,
        make_embed(
            "⚠️ Confirmer la création ?",
            f"**{nombre}** salon(s) seront créés, avec le message envoyé **{SALON_REPETITIONS} fois** dans "
            f"chacun ({total_messages} message(s) au total). Cela peut prendre plusieurs minutes.",
            "warn",
        ),
    )
    if not confirmed:
        return

    status = await ctx.send(embed=make_embed("📁 Création en cours...", f"0 / {nombre} salon(s) créé(s)", "info"))
    created = []
    sent_total = 0
    for i in range(1, nombre + 1):
        try:
            channel = await ctx.guild.create_text_channel(
                name=f"salon-{i}", category=ctx.channel.category, reason=f"+salon par {ctx.author}"
            )
            created.append(channel)
            for _ in range(SALON_REPETITIONS):
                try:
                    await channel.send(message)
                    sent_total += 1
                except discord.HTTPException:
                    pass
                await asyncio.sleep(0.4)  # laisse respirer l'API Discord
        except discord.HTTPException:
            pass
        try:
            await status.edit(embed=make_embed(
                "📁 Création en cours...",
                f"{i} / {nombre} salon(s) traité(s) • {sent_total} / {total_messages} message(s) envoyé(s)",
                "info",
            ))
        except discord.HTTPException:
            pass

    final = make_embed(
        "📁 Salons créés",
        f"**{len(created)}** / {nombre} salon(s) créé(s)\n**{sent_total}** / {total_messages} message(s) envoyé(s).",
        "ok",
    )
    if len(created) < nombre or sent_total < total_messages:
        final.add_field(name="⚠️ Incomplet", value="Certains salons ou messages n'ont pas pu être créés/envoyés (permissions ou limite Discord).")
    try:
        await status.edit(embed=final)
    except discord.HTTPException:
        await ctx.send(embed=final)


@bot.command(name="clearallsalon")
@commands.has_permissions(administrator=True)
async def clear_all_channels(ctx: commands.Context):
    """+clearallsalon : supprime TOUS les salons du serveur (sauf celui-ci, le temps de confirmer)."""
    others = [c for c in ctx.guild.channels if c.id != ctx.channel.id]
    if not others:
        return await fail(ctx, "Il n'y a aucun autre salon à supprimer.")

    confirmed = await ask_confirmation(
        ctx,
        make_embed(
            "⚠️ Supprimer TOUS les salons du serveur ?",
            f"**{len(others)}** salon(s)/catégorie(s) seront **définitivement supprimés**, "
            f"sauf {ctx.channel.mention} (pour garder cette confirmation visible).\n\n"
            f"**Cette action est irréversible.**",
            "warn",
        ),
    )
    if not confirmed:
        return

    status = await ctx.send(embed=make_embed("🧹 Suppression en cours...", f"0 / {len(others)} salon(s) supprimé(s)", "warn"))
    deleted = failed = 0
    for channel in others:
        try:
            await channel.delete(reason=f"+clearallsalon par {ctx.author}")
            deleted += 1
        except discord.HTTPException:
            failed += 1
        if (deleted + failed) % 5 == 0:
            try:
                await status.edit(embed=make_embed("🧹 Suppression en cours...", f"{deleted + failed} / {len(others)} salon(s) traité(s)", "warn"))
            except discord.HTTPException:
                pass

    final = make_embed("🧹 Salons supprimés", f"**{deleted}** salon(s) supprimé(s).", "ok")
    if failed:
        final.add_field(name="⚠️ Échecs", value=f"{failed} salon(s) n'ont pas pu être supprimés (permissions).")
    try:
        await status.edit(embed=final)
    except discord.HTTPException:
        await ctx.send(embed=final)


# =============================================================================
#  💾 +backup : copie les salons + messages vers un autre serveur où le bot est présent
# =============================================================================
async def _is_admin_in(guild: discord.Guild, user_id: int) -> bool:
    member = guild.get_member(user_id)
    if member is None:
        try:
            member = await guild.fetch_member(user_id)
        except discord.HTTPException:
            return False
    return guild.owner_id == user_id or member.guild_permissions.administrator


@bot.command(name="backup")
@commands.guild_only()
@commands.has_permissions(administrator=True)
async def backup_cmd(ctx: commands.Context, url: str):
    """+backup <lien d'invitation> : copie rôles, salons et messages vers l'autre serveur (admin des 2 serveurs)."""
    source = ctx.guild
    try:
        resolved = discord.utils.resolve_invite(url)
        invite = await bot.fetch_invite(getattr(resolved, "code", resolved))
    except (discord.NotFound, discord.HTTPException, ValueError):
        return await fail(ctx, "Lien d'invitation invalide ou expiré.")
    target = bot.get_guild(invite.guild.id) if invite.guild else None
    if target is None:
        return await fail(ctx, "Je ne suis pas présent sur ce serveur : ajoute d'abord le bot dessus.")
    if target.id == source.id:
        return await fail(ctx, "Le serveur de destination doit être différent de celui-ci.")
    if not await _is_admin_in(target, ctx.author.id):
        return await fail(ctx, f"Tu dois être **administrateur** de **{target.name}** pour y copier ce serveur.", "Accès refusé")
    needed = target.me.guild_permissions
    if not (needed.manage_channels and needed.manage_roles and needed.manage_webhooks):
        return await fail(ctx, f"Il me faut les permissions **Gérer les salons, Gérer les rôles et Gérer les webhooks** sur **{target.name}**.", "Permissions du bot")

    channels = sorted(source.channels, key=lambda c: c.position)
    categories = [c for c in channels if isinstance(c, discord.CategoryChannel)]
    texts = [c for c in channels if isinstance(c, discord.TextChannel)]
    voices = [c for c in channels if isinstance(c, (discord.VoiceChannel, discord.StageChannel))]
    roles = [r for r in sorted(source.roles, key=lambda r: r.position) if not r.is_default() and not r.managed]

    confirmed = await ask_confirmation(
        ctx,
        make_embed(
            "💾 Copier ce serveur ?",
            f"**{source.name}** ➜ **{target.name}**\n\n"
            f"• {len(roles)} rôle(s)\n• {len(categories)} catégorie(s)\n"
            f"• {len(texts)} salon(s) textuel(s) (avec **tous leurs messages**)\n• {len(voices)} salon(s) vocal(aux)\n\n"
            f"Les éléments sont **ajoutés** à **{target.name}** (rien n'y est supprimé).\n"
            f"⏳ Les messages sont renvoyés un par un : ça peut prendre **très longtemps** sur un gros serveur.",
            "warn",
        ),
    )
    if not confirmed:
        return

    status = await ctx.send(embed=make_embed("💾 Backup en cours...", "Création des rôles...", "warn"))

    async def update(text: str):
        try:
            await status.edit(embed=make_embed("💾 Backup en cours...", text, "warn"))
        except discord.HTTPException:
            pass

    reason = f"+backup depuis {source.name} par {ctx.author}"
    role_map = {source.default_role.id: target.default_role}
    for role in roles:
        try:
            role_map[role.id] = await target.create_role(
                name=role.name, permissions=role.permissions, colour=role.colour,
                hoist=role.hoist, mentionable=role.mentionable, reason=reason,
            )
        except discord.HTTPException:
            pass

    def convert_overwrites(channel):
        result = {}
        for key, ow in channel.overwrites.items():
            if isinstance(key, discord.Role) and key.id in role_map:
                result[role_map[key.id]] = ow
        return result

    cat_map = {}
    for cat in categories:
        try:
            cat_map[cat.id] = await target.create_category(cat.name, overwrites=convert_overwrites(cat), reason=reason)
        except discord.HTTPException:
            pass

    text_map = {}
    for ch in texts:
        try:
            text_map[ch.id] = await target.create_text_channel(
                ch.name, category=cat_map.get(ch.category_id), topic=ch.topic,
                nsfw=ch.nsfw, slowmode_delay=ch.slowmode_delay,
                overwrites=convert_overwrites(ch), reason=reason,
            )
        except discord.HTTPException:
            pass
    for vc in voices:
        try:
            if isinstance(vc, discord.VoiceChannel):
                await target.create_voice_channel(vc.name, category=cat_map.get(vc.category_id), overwrites=convert_overwrites(vc), reason=reason)
        except discord.HTTPException:
            pass

    total_msgs = 0
    for index, ch in enumerate(texts, start=1):
        new = text_map.get(ch.id)
        if new is None or not ch.permissions_for(source.me).read_message_history:
            continue
        try:
            hook = await new.create_webhook(name="Backup", reason=reason)
        except discord.HTTPException:
            continue
        count = 0
        try:
            async for msg in ch.history(limit=None, oldest_first=True):
                if msg.type not in (discord.MessageType.default, discord.MessageType.reply):
                    continue
                content = msg.content
                if msg.attachments:
                    content += "\n" + "\n".join(a.url for a in msg.attachments)
                embeds = [e for e in msg.embeds if e.type == "rich"][:10]
                if not content.strip() and not embeds:
                    continue
                try:
                    await hook.send(
                        content=content[:2000] or discord.utils.MISSING,
                        username=(msg.author.display_name or "Inconnu")[:80],
                        avatar_url=msg.author.display_avatar.url,
                        embeds=embeds or discord.utils.MISSING,
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                    count += 1
                    total_msgs += 1
                except discord.HTTPException:
                    pass
                await asyncio.sleep(0.5)
                if count and count % 100 == 0:
                    await update(f"Salon {index}/{len(texts)} • #{ch.name} : {count} message(s) copiés...")
        finally:
            try:
                await hook.delete(reason=reason)
            except discord.HTTPException:
                pass
        await update(f"Salon {index}/{len(texts)} terminé • {total_msgs} message(s) copiés au total.")

    final = make_embed(
        "💾 Backup terminé",
        f"**{source.name}** ➜ **{target.name}**\n"
        f"• {len(role_map) - 1} rôle(s) • {len(cat_map)} catégorie(s) • {len(text_map)} salon(s) textuel(s)\n"
        f"• **{total_msgs}** message(s) copiés",
        "ok",
    )
    try:
        await status.edit(embed=final)
    except discord.HTTPException:
        await ctx.send(embed=final)


# =============================================================================
#  🚪 +verifpanel / +everyonejoin : faire rejoindre un autre serveur aux membres qui ont AUTORISÉ le bot
#  (autorisation OAuth2 « Rejoindre des serveurs pour toi » : chaque membre l'accepte lui-même sur Discord)
# =============================================================================
import aiohttp
from aiohttp import web
from urllib.parse import quote, urlparse

OAUTH_FILE = os.path.join(DATA_DIR, "oauth.json")              # facultatif : préférer les variables Railway
OAUTH_TOKENS_FILE = os.path.join(DATA_DIR, "oauth_tokens.json")  # données privées persistées sur le Volume
oauth_tokens = _read_json(OAUTH_TOKENS_FILE)                    # { id_membre: {access_token, refresh_token, expires_at} }
API = "https://discord.com/api/v10"


def oauth_cfg() -> dict:
    file_cfg = _read_json(OAUTH_FILE)
    return {
        "client_id": os.getenv("OAUTH_CLIENT_ID") or str(file_cfg.get("client_id", "")),
        "client_secret": os.getenv("OAUTH_CLIENT_SECRET") or str(file_cfg.get("client_secret", "")),
        "redirect_uri": os.getenv("OAUTH_REDIRECT_URI") or str(file_cfg.get("redirect_uri", "")),
        "port": int(os.getenv("PORT") or file_cfg.get("port") or 8080),
    }


def save_oauth_tokens() -> None:
    with open(OAUTH_TOKENS_FILE, "w", encoding="utf-8") as f:
        json.dump(oauth_tokens, f)


def oauth_ready() -> bool:
    c = oauth_cfg()
    return bool(c["client_id"] and c["client_secret"] and c["redirect_uri"])


async def _token_request(session: aiohttp.ClientSession, payload: dict) -> dict | None:
    c = oauth_cfg()
    payload = {**payload, "client_id": c["client_id"], "client_secret": c["client_secret"]}
    async with session.post(f"{API}/oauth2/token", data=payload) as resp:
        if resp.status != 200:
            return None
        return await resp.json()


def _store_token(user_id: str, tok: dict) -> None:
    oauth_tokens[user_id] = {
        "access_token": tok["access_token"],
        "refresh_token": tok.get("refresh_token", ""),
        "expires_at": datetime.utcnow().timestamp() + int(tok.get("expires_in", 604800)) - 60,
    }
    save_oauth_tokens()


async def oauth_callback(request: web.Request) -> web.Response:
    code = request.query.get("code")
    if not code:
        return web.Response(text="Autorisation refusée ou incomplète. Tu peux fermer cette page.", content_type="text/plain")
    c = oauth_cfg()
    async with aiohttp.ClientSession() as session:
        tok = await _token_request(session, {
            "grant_type": "authorization_code", "code": code, "redirect_uri": c["redirect_uri"],
        })
        if not tok:
            return web.Response(text="Erreur pendant l'autorisation. Réessaie depuis Discord.", content_type="text/plain")
        async with session.get(f"{API}/users/@me", headers={"Authorization": f"Bearer {tok['access_token']}"}) as resp:
            if resp.status != 200:
                return web.Response(text="Impossible de récupérer ton compte Discord.", content_type="text/plain")
            user = await resp.json()
    _store_token(str(user["id"]), tok)
    return web.Response(
        text="✅ Autorisation enregistrée. Tu peux fermer cette page et retourner sur Discord.\n"
             "Tu peux la retirer à tout moment : Paramètres Discord > Applications autorisées.",
        content_type="text/plain",
    )


async def start_oauth_server() -> None:
    c = oauth_cfg()
    app = web.Application()
    if oauth_ready():
        app.router.add_get(urlparse(c["redirect_uri"]).path or "/", oauth_callback)
    else:
        print("ℹ️ +verifpanel / +everyonejoin désactivés : crée oauth.json (client_id, client_secret, redirect_uri).")
    app.router.add_get("/dashboard", dash_home)
    app.router.add_post("/dashboard/login", dash_login)
    app.router.add_get("/dashboard/logout", dash_logout)
    app.router.add_get("/dashboard/g/{gid}", dash_guild)
    app.router.add_post("/dashboard/g/{gid}/{action}", dash_action)
    dash_password()  # crée le mot de passe au premier lancement
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", c["port"]).start()   # Railway doit pouvoir joindre le serveur web
    print(f"🌐 Panel web démarré sur le port {c['port']} (dashboard : /dashboard)")


def oauth_link() -> str:
    c = oauth_cfg()
    return (
        f"https://discord.com/oauth2/authorize?client_id={c['client_id']}&response_type=code"
        f"&redirect_uri={quote(c['redirect_uri'], safe='')}&scope=identify%20guilds.join"
    )


@bot.command(name="verifpanel")
@commands.has_permissions(administrator=True)
async def verifpanel(ctx: commands.Context):
    """+verifpanel : poste le message où les membres autorisent le bot à les faire rejoindre un serveur."""
    if not oauth_ready():
        return await fail(ctx, "L'autorisation OAuth2 n'est pas configurée (fichier `oauth.json` : client_id, client_secret, redirect_uri).")
    embed = discord.Embed(
        description=(
            "### 🔐 Autorisation\n"
            "Clique sur le bouton ci-dessous pour **autoriser le bot**.\n\n"
            "⚠️ Discord t'affichera : **« Rejoindre des serveurs pour toi »**. En acceptant, tu permets au bot de "
            "t'ajouter à un autre serveur **quand un administrateur le demande** (par exemple si ce serveur est supprimé ou migré).\n\n"
            "-# Le bot ne voit ni tes messages, ni tes mots de passe.\n"
            "-# Tu peux retirer l'autorisation à tout moment dans Paramètres Discord > Applications autorisées."
        ),
        color=get_embed_color(),
    )
    embed.set_author(name=ctx.guild.name, icon_url=ctx.guild.icon.url if ctx.guild.icon else None)
    if ctx.guild.icon:
        embed.set_thumbnail(url=ctx.guild.icon.url)
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(style=discord.ButtonStyle.link, label="Autoriser le bot", emoji="✅", url=oauth_link()))
    await ctx.send(embed=embed, view=view)
    try:
        await ctx.message.delete()
    except discord.HTTPException:
        pass


@bot.command(name="everyonejoin")
@commands.guild_only()
@commands.has_permissions(administrator=True)
async def everyonejoin(ctx: commands.Context, url: str):
    """+everyonejoin <lien du serveur> : ajoute au serveur cible les membres ayant autorisé le bot."""
    if not oauth_ready():
        return await fail(ctx, "L'autorisation OAuth2 n'est pas configurée (fichier `oauth.json`).")
    try:
        resolved = discord.utils.resolve_invite(url)
        invite = await bot.fetch_invite(getattr(resolved, "code", resolved))
    except (discord.NotFound, discord.HTTPException, ValueError):
        return await fail(ctx, "Lien d'invitation invalide ou expiré.")
    target = bot.get_guild(invite.guild.id) if invite.guild else None
    if target is None:
        return await fail(ctx, "Je ne suis pas présent sur ce serveur : ajoute d'abord le bot dessus.")
    if target.id == ctx.guild.id:
        return await fail(ctx, "Le serveur de destination doit être différent de celui-ci.")
    if not await _is_admin_in(target, ctx.author.id):
        return await fail(ctx, f"Tu dois être **administrateur** de **{target.name}**.", "Accès refusé")
    if not target.me.guild_permissions.create_instant_invite:
        return await fail(ctx, f"Il me faut la permission **Créer une invitation** sur **{target.name}**.", "Permissions du bot")

    members = [m for m in ctx.guild.members if not m.bot]
    authorized = [m for m in members if str(m.id) in oauth_tokens]
    if not authorized:
        return await fail(ctx, f"Aucun membre n'a encore autorisé le bot. Poste `{PREFIX}verifpanel` pour qu'ils le fassent.")

    confirmed = await ask_confirmation(
        ctx,
        make_embed(
            "🚪 Faire rejoindre le serveur ?",
            f"**{len(authorized)}** membre(s) sur {len(members)} ont autorisé le bot et seront ajoutés à **{target.name}**.\n"
            f"Les {len(members) - len(authorized)} autres ne peuvent pas être ajoutés (Discord l'interdit sans leur accord).",
            "warn",
        ),
    )
    if not confirmed:
        return

    status = await ctx.send(embed=make_embed("🚪 Ajout en cours...", f"0 / {len(authorized)}", "warn"))
    added = already = failed = 0
    headers = {"Authorization": f"Bot {bot.http.token}"}
    async with aiohttp.ClientSession() as session:
        for i, m in enumerate(authorized, start=1):
            entry = oauth_tokens[str(m.id)]
            if entry["expires_at"] < datetime.utcnow().timestamp() and entry.get("refresh_token"):
                tok = await _token_request(session, {"grant_type": "refresh_token", "refresh_token": entry["refresh_token"]})
                if tok:
                    _store_token(str(m.id), tok)
                    entry = oauth_tokens[str(m.id)]
            for _attempt in range(3):
                async with session.put(
                    f"{API}/guilds/{target.id}/members/{m.id}",
                    headers=headers, json={"access_token": entry["access_token"]},
                ) as resp:
                    if resp.status == 201:
                        added += 1
                    elif resp.status == 204:
                        already += 1
                    elif resp.status == 429:
                        await asyncio.sleep((await resp.json()).get("retry_after", 2) + 0.5)
                        continue
                    else:
                        failed += 1
                break
            await asyncio.sleep(1)
            if i % 10 == 0:
                try:
                    await status.edit(embed=make_embed("🚪 Ajout en cours...", f"{i} / {len(authorized)}", "warn"))
                except discord.HTTPException:
                    pass
    await status.edit(embed=make_embed(
        "🚪 Terminé",
        f"**{added}** ajouté(s) • **{already}** déjà présent(s) • **{failed}** échec(s) (autorisation expirée ou retirée, ou banni du serveur).",
        "ok",
    ))


# =============================================================================
#  🌐 PANEL WEB : /dashboard  (connexion Discord, choix du serveur, actions du bot)
# =============================================================================
import html as _html
import secrets

DASH_COOKIE = "hp_sid"
dash_sessions = {}   # { cookie: {uid, name, csrf, exp} }  (en mémoire : reconnexion après redémarrage)


def _esc(x) -> str:
    return _html.escape(str(x), quote=True)


def _now() -> float:
    return datetime.now().timestamp()


def dash_origin() -> str:
    p = urlparse(oauth_cfg()["redirect_uri"])
    return f"{p.scheme}://{p.netloc}"


def dash_redirect_uri() -> str:
    return dash_origin() + "/dashboard/callback"


def dash_user(request: web.Request):
    sess = dash_sessions.get(request.cookies.get(DASH_COOKIE, ""))
    return sess if sess and sess["exp"] > _now() else None


DASH_PASSWORD_FILE = os.path.join(DATA_DIR, "dashboard_password.txt")
dash_fails = {}   # { ip: [timestamps d'échecs] }


def dash_password() -> str:
    """Mot de passe du panel : variable DASHBOARD_PASSWORD, sinon fichier dashboard_password.txt (créé au 1er lancement)."""
    pwd = os.getenv("DASHBOARD_PASSWORD", "").strip()
    if pwd:
        return pwd
    if os.path.exists(DASH_PASSWORD_FILE):
        with open(DASH_PASSWORD_FILE, "r", encoding="utf-8") as fh:
            pwd = fh.read().strip()
    if not pwd:
        pwd = secrets.token_urlsafe(12)
        with open(DASH_PASSWORD_FILE, "w", encoding="utf-8") as fh:
            fh.write(pwd)
        print(f"🔑 Mot de passe du panel web créé : {pwd}  (aussi dans dashboard_password.txt)")
    return pwd


def dash_access(request: web.Request):
    """Vérifie À CHAQUE requête : session valide + serveur où le bot est présent."""
    sess = dash_user(request)
    if not sess:
        raise web.HTTPFound("/dashboard")
    try:
        guild = bot.get_guild(int(request.match_info["gid"]))
    except ValueError:
        raise web.HTTPNotFound()
    if not guild:
        raise web.HTTPNotFound(text="Serveur introuvable (le bot n'y est plus ?).")
    return sess, guild, guild.me   # les actions se font au nom du bot (hiérarchie de rôles du bot)


CSS = """
:root{--bg:#0a0c16;--glass:rgba(255,255,255,.07);--glass-2:rgba(255,255,255,.12);--line:rgba(255,255,255,.15);--txt:#eef0f7;--mut:#a4abc2;--acc:#7c8cff;--acc2:#b67cff}
*{box-sizing:border-box}
html{color-scheme:dark}
body{margin:0;min-height:100vh;color:var(--txt);font-family:Inter,system-ui,-apple-system,"Segoe UI",sans-serif;
background:radial-gradient(1100px 800px at 8% -10%,#2a3478 0,transparent 60%),radial-gradient(900px 700px at 100% 5%,#4d2478 0,transparent 55%),radial-gradient(1000px 700px at 50% 115%,#0e5470 0,transparent 55%),var(--bg);background-attachment:fixed}
.bubbles{position:fixed;inset:0;overflow:hidden;pointer-events:none;z-index:0}
.bubbles span{position:absolute;border-radius:50%;border:1px solid rgba(255,255,255,.14);background:radial-gradient(circle at 30% 28%,rgba(255,255,255,.30),rgba(255,255,255,.05) 55%,transparent 72%);backdrop-filter:blur(4px);-webkit-backdrop-filter:blur(4px);animation:float 20s ease-in-out infinite}
.bubbles span:nth-child(1){width:240px;height:240px;left:4%;top:16%}
.bubbles span:nth-child(2){width:130px;height:130px;right:9%;top:10%;animation-delay:-6s}
.bubbles span:nth-child(3){width:320px;height:320px;right:-60px;bottom:6%;animation-delay:-11s}
.bubbles span:nth-child(4){width:90px;height:90px;left:30%;bottom:10%;animation-delay:-3s}
@keyframes float{0%,100%{transform:translate(0,0)}50%{transform:translate(18px,-38px)}}
@media (prefers-reduced-motion:reduce){.bubbles span{animation:none}}
header{position:sticky;top:12px;z-index:10;width:calc(100% - 32px);max-width:1000px;margin:12px auto 0;padding:12px 22px;display:flex;justify-content:space-between;align-items:center;
background:var(--glass);border:1px solid var(--line);border-radius:999px;backdrop-filter:blur(22px) saturate(150%);-webkit-backdrop-filter:blur(22px) saturate(150%);box-shadow:0 10px 34px rgba(0,0,0,.35),inset 0 1px 0 rgba(255,255,255,.14)}
header b{background:linear-gradient(90deg,#fff,#c7ceff);-webkit-background-clip:text;background-clip:text;color:transparent}
header span{color:var(--mut);font-size:14px}
main{position:relative;z-index:1;max-width:1000px;margin:30px auto 70px;padding:0 16px}
a{color:#a9b6ff;text-decoration:none}a:hover{color:#fff}
h1{margin:0 0 4px;font-size:30px;letter-spacing:-.02em}
h2{margin:38px 0 14px;font-size:12px;letter-spacing:.16em;text-transform:uppercase;color:var(--mut)}
.sub{color:var(--mut);margin:0 0 22px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:16px}
.card{background:var(--glass);border:1px solid var(--line);border-radius:24px;padding:18px;backdrop-filter:blur(20px) saturate(150%);-webkit-backdrop-filter:blur(20px) saturate(150%);
box-shadow:0 12px 34px rgba(0,0,0,.30),inset 0 1px 0 rgba(255,255,255,.14);transition:transform .2s,background .2s,border-color .2s}
a.card{color:var(--txt)}
a.card:hover{transform:translateY(-4px);background:var(--glass-2);border-color:rgba(255,255,255,.28)}
.card h3{margin:0 0 10px;font-size:15px}
label{display:block;font-size:12px;color:var(--mut);margin:10px 0 4px}
input,select,textarea{width:100%;background:rgba(0,0,0,.28);color:var(--txt);border:1px solid var(--line);border-radius:14px;padding:10px 12px;font:inherit;outline:none;transition:border-color .15s,box-shadow .15s}
input:focus,select:focus,textarea:focus{border-color:var(--acc);box-shadow:0 0 0 3px rgba(124,140,255,.28)}
option{background:#12152a;color:#fff}
#q{margin:14px 0 4px;border-radius:999px;padding:12px 18px;background:var(--glass)}
button,.btn{margin-top:14px;background:linear-gradient(135deg,var(--acc),var(--acc2));color:#fff;border:0;border-radius:999px;padding:10px 20px;cursor:pointer;font-weight:600;display:inline-block;box-shadow:0 8px 20px rgba(124,140,255,.35);transition:transform .15s,filter .15s}
button:hover,.btn:hover{transform:translateY(-1px);filter:brightness(1.08)}
button.danger{background:linear-gradient(135deg,#ff6b7a,#ff4d6d);box-shadow:0 8px 20px rgba(255,90,110,.35)}
.flash{padding:13px 18px;border-radius:18px;margin:14px 0;border:1px solid var(--line);backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px)}
.flash.ok{background:rgba(61,220,151,.14);border-color:rgba(61,220,151,.45)}
.flash.err{background:rgba(255,107,122,.14);border-color:rgba(255,107,122,.45)}
.srv{display:flex;align-items:center;gap:14px}
.srv img,.srv .ph{width:48px;height:48px;border-radius:50%;background:var(--glass-2);border:1px solid var(--line);object-fit:cover}
small{color:var(--mut)}
"""

SEARCH_JS = ("<script>(function(){var q=document.getElementById('q');if(!q)return;q.addEventListener('input',function(){"
             "var v=q.value.toLowerCase();document.querySelectorAll('form.card').forEach(function(c){"
             "var h=c.querySelector('h3');c.style.display=(h&&h.textContent.toLowerCase().indexOf(v)>-1)?'':'none';});});})();</script>")


def dash_page(title: str, body: str, user: dict | None = None) -> web.Response:
    right = f'<span>{_esc(user["name"])} • <a href="/dashboard/logout">Déconnexion</a></span>' if user else ""
    text = (f'<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{_esc(title)}</title><style>{CSS}</style></head><body><div class="bubbles"><span></span><span></span><span></span><span></span></div><header><b>🫧 Panel du bot</b>{right}</header><main>{body}</main></body></html>')
    return web.Response(text=text, content_type="text/html")


LOGIN_FORM = ('<div class="card" style="max-width:380px;margin:60px auto"><h3>🔐 Connexion au panel</h3>{err}'
              '<form method="post" action="/dashboard/login"><label>Mot de passe</label>'
              '<input type="password" name="password" autofocus required><button>Se connecter</button></form></div>')


async def dash_home(request: web.Request) -> web.Response:
    sess = dash_user(request)
    if not sess:
        return dash_page("Connexion", LOGIN_FORM.format(err=""))
    cards = []
    for g in sorted(bot.guilds, key=lambda x: x.name.casefold()):
        icon = f'<img src="{_esc(g.icon.url)}" alt="">' if g.icon else '<div class="ph"></div>'
        cards.append(f'<a class="card srv" href="/dashboard/g/{g.id}">{icon}<div><b>{_esc(g.name)}</b><br><small>{g.member_count or "?"} membres</small></div></a>')
    body = "<h1>Serveurs</h1><p class='sub'>Choisis un serveur pour contrôler le bot à distance.</p>" + (f'<div class="grid">{"".join(cards)}</div>' if cards else "<p>Le bot n'est sur aucun serveur.</p>")
    return dash_page("Serveurs", body, sess)


async def dash_login(request: web.Request) -> web.Response:
    ip = (request.headers.get("X-Forwarded-For", request.remote or "?")).split(",")[0].strip()
    recent = [t for t in dash_fails.get(ip, []) if t > _now() - 300]
    dash_fails[ip] = recent
    if len(recent) >= 5:
        return dash_page("Connexion", LOGIN_FORM.format(err='<div class="flash err">Trop d\'essais. Réessaie dans 5 minutes.</div>'))
    form = await request.post()
    if not secrets.compare_digest(str(form.get("password", "")).encode(), dash_password().encode()):
        dash_fails[ip].append(_now())
        return dash_page("Connexion", LOGIN_FORM.format(err='<div class="flash err">Mot de passe incorrect.</div>'))
    sid = secrets.token_urlsafe(32)
    dash_sessions[sid] = {"uid": 0, "name": "Propriétaire", "csrf": secrets.token_urlsafe(16), "exp": _now() + 8 * 3600}
    resp = web.HTTPSeeOther("/dashboard")
    resp.set_cookie(DASH_COOKIE, sid, max_age=8 * 3600, httponly=True, samesite="Lax", secure=request.headers.get("X-Forwarded-Proto") == "https")
    raise resp


async def dash_logout(request: web.Request) -> web.Response:
    dash_sessions.pop(request.cookies.get(DASH_COOKIE, ""), None)
    resp = web.HTTPFound("/dashboard")
    resp.del_cookie(DASH_COOKIE)
    raise resp


# ---- Les actions (nom, titre, champs, bouton rouge ?) -------------------------------------------
DASH_SECTIONS = [
    ("📢 Annonces & messages", [
        ("send_message", "Envoyer un message (+message)", [("channel", "Salon", "channel"), ("text", "Message", "textarea")], False),
        ("send_embed", "Envoyer un embed", [("channel", "Salon", "channel"), ("title", "Titre", "text"), ("text", "Texte", "textarea")], False),
        ("annonce", "Annonce + heure limite (+annonce)", [("channel", "Salon", "channel"), ("role", "Rôle concerné", "role"), ("heure", "Heure limite (ex : 20:00)", "text"), ("text", "Texte", "text")], False),
        ("rappel", "Rappel : ping ceux qui n'ont pas réagi (+rappel)", [("message_id", "ID du message d'annonce (vide = la dernière)", "text")], False),
        ("dmall", "Message privé à tous les membres (+dmall)", [("message", "Message", "textarea")], True),
    ]),
    ("🛡️ Modération", [
        ("lock", "Verrouiller un salon", [("channel", "Salon", "channel")], False),
        ("unlock", "Déverrouiller un salon", [("channel", "Salon", "channel")], False),
        ("clear", "Supprimer des messages (+clear)", [("channel", "Salon", "channel"), ("amount", "Nombre (1 à 100)", "number")], True),
        ("clear_all", "Vider entièrement un salon (+clear all)", [("channel", "Salon", "channel")], True),
        ("clearallsalon", "Supprimer TOUS les salons (+clearallsalon)", [], True),
        ("salon", "Créer plusieurs salons + message (+salon)", [("nombre", "Nombre de salons (1 à 50)", "number"), ("message", "Message envoyé dans chacun", "text")], True),
        ("unban_all", "Débannir tout le monde (+unban all)", [], True),
        ("ban", "Bannir", [("user_id", "ID du membre", "text"), ("reason", "Raison", "text")], True),
        ("unban", "Débannir", [("user_id", "ID du membre", "text")], False),
        ("casier", "Casier d'un membre (+casier)", [("user_id", "ID du membre", "text")], False),
        ("baninfo", "Infos d'un bannissement (+baninfo)", [("user_id", "ID du membre", "text")], False),
        ("rolesaver", "Sauvegarder les rôles d'un membre", [("user_id", "ID du membre", "text")], False),
        ("removerolesaver", "Supprimer la sauvegarde de rôles", [("user_id", "ID du membre", "text")], False),
        ("timeout", "Timeout (+to)", [("user_id", "ID du membre", "text"), ("minutes", "Minutes (1 à 40320)", "number"), ("reason", "Raison", "text")], True),
        ("untimeout", "Retirer un timeout (+unto)", [("user_id", "ID du membre", "text")], False),
    ]),
    ("🎉 Giveaways", [
        ("giveaway", "Lancer un giveaway (+giveaway)", [("channel", "Salon", "channel"), ("days", "Durée (jours)", "number"), ("prize", "Lot", "text"), ("condition", "Condition (facultatif)", "text")], False),
        ("gend", "Terminer maintenant (+gend)", [("message_id", "ID du message (vide = le dernier)", "text")], False),
        ("reroll", "Nouveau gagnant (+reroll)", [("message_id", "ID du message (vide = le dernier terminé)", "text")], False),
        ("gagnantrole", "Rôle donné aux gagnants (+gagnantrole)", [("role", "Rôle", "role")], False),
    ]),
    ("🎫 Tickets", [
        ("ticketpanel", "Poster le panneau de tickets", [("channel", "Salon", "channel")], False),
        ("staff_add", "Ajouter un rôle staff", [("role", "Rôle", "role")], False),
        ("staff_remove", "Retirer un rôle staff", [("role", "Rôle", "role")], False),
        ("verifpanel", "Poster le message d'autorisation (+verifpanel)", [("channel", "Salon", "channel")], False),
    ]),

    ("💾 Transfert de serveur", [
        ("backup", "Copier salons + messages vers un autre serveur (+backup)", [("url", "Lien d'invitation du serveur de destination", "text")], True),
        ("everyonejoin", "Ajouter à un autre serveur les membres ayant autorisé le bot (+everyonejoin)", [("url", "Lien d'invitation du serveur de destination", "text")], True),
    ]),
    ("⚙️ Configuration des accès", [
        ("access_add", "Autoriser un rôle (modération / giveaways / annonces)", [("cat", "Catégorie", "cat"), ("role", "Rôle", "role")], False),
        ("access_remove", "Retirer l'accès d'un rôle", [("cat", "Catégorie", "cat"), ("role", "Rôle", "role")], False),
        ("set_logs", "Salon des logs (+salonlogsadd)", [("channel", "Salon", "channel")], False),
        ("set_welcome", "Salon des cartes de bienvenue", [("channel", "Salon", "channel")], False),
        ("welcome_role", "Rôle automatique des nouveaux membres", [("role", "Rôle", "role"), ("state", "Attribution", "onoff")], False),
    ]),
    ("🎨 Apparence", [
        ("couleur", "Couleur des embeds (tous les serveurs)", [("hex", "Couleur hexadécimale (ex : #5865F2)", "text")], False),
    ]),
    ("🚨 Anti-raid", [
        ("antiraid_toggle", "Activer / désactiver l'anti-raid", [("state", "État", "onoff")], False),
        ("antiraid_log", "Salon des alertes anti-raid", [("channel", "Salon", "optchannel")], False),
        ("antiraid_joins", "Arrivées en masse", [("n", "Nombre d'arrivées", "number"), ("sec", "en … secondes", "number")], False),
        ("antiraid_age", "Âge minimum des comptes (0 = off)", [("n", "Jours", "number")], False),
        ("antiraid_spam", "Spam", [("n", "Nombre de messages", "number"), ("sec", "en … secondes", "number")], False),
        ("antiraid_mentions", "Mentions max par message", [("n", "Nombre", "number")], False),
        ("raidmode", "Mode raid", [("state", "État", "onoff"), ("minutes", "Durée (minutes)", "number")], True),
    ]),
]


def _chan(guild, form):
    try:
        ch = guild.get_channel(int(form.get("channel", "0")))
    except ValueError:
        ch = None
    if not isinstance(ch, discord.TextChannel):
        raise ValueError("Salon invalide.")
    return ch


def _num(form, key, lo, hi):
    try:
        n = int(form.get(key, ""))
    except ValueError:
        raise ValueError("Nombre invalide.")
    if not lo <= n <= hi:
        raise ValueError(f"Le nombre doit être entre {lo} et {hi}.")
    return n


def _uid(form) -> int:
    try:
        return int(form.get("user_id", "").strip())
    except ValueError:
        raise ValueError("ID de membre invalide.")


def _can_target(guild, mod, uid):
    target = guild.get_member(uid)
    if target and guild.owner_id != mod.id and target.top_role >= mod.top_role:
        raise ValueError("Ce membre est au même niveau ou au-dessus de toi.")
    return target


def _who(mod) -> str:
    return f"Panel web : {mod} ({mod.id})"


async def act_send_message(g, f, mod):
    text = f.get("text", "").strip()
    if not text or len(text) > 2000:
        raise ValueError("Message vide ou trop long (2000 max).")
    ch = _chan(g, f)
    await ch.send(text, allowed_mentions=discord.AllowedMentions(users=True, roles=True, everyone=False))
    return f"Message envoyé dans #{ch.name}."


async def act_send_embed(g, f, mod):
    text = f.get("text", "").strip()
    if not text or len(text) > 4000:
        raise ValueError("Texte vide ou trop long.")
    ch = _chan(g, f)
    await ch.send(embed=discord.Embed(title=f.get("title", "")[:256] or None, description=text, color=get_embed_color()))
    return f"Embed envoyé dans #{ch.name}."


async def act_clear(g, f, mod):
    ch = _chan(g, f)
    deleted = await ch.purge(limit=_num(f, "amount", 1, 100))
    return f"{len(deleted)} message(s) supprimé(s) dans #{ch.name}."


async def act_ticketpanel(g, f, mod):
    ch = _chan(g, f)
    await ch.send(embed=build_ticket_embed(g), view=TicketPanel())
    return f"Panneau de tickets posté dans #{ch.name}."


def _role(g, f):
    try:
        role = g.get_role(int(f.get("role", "0")))
    except ValueError:
        role = None
    if not role:
        raise ValueError("Rôle invalide.")
    return role


async def act_staff_add(g, f, mod):
    role = _role(g, f)
    ids = data["staff_roles"].setdefault(str(g.id), [])
    if role.id not in ids:
        ids.append(role.id)
        save_data()
    return f"Le rôle {role.name} a maintenant accès aux tickets."


async def act_staff_remove(g, f, mod):
    role = _role(g, f)
    ids = data["staff_roles"].setdefault(str(g.id), [])
    if role.id in ids:
        ids.remove(role.id)
        save_data()
    return f"Le rôle {role.name} n'a plus accès aux tickets."


async def act_lock(g, f, mod):
    ch = _chan(g, f)
    ow = ch.overwrites_for(g.default_role)
    ow.send_messages = False
    await ch.set_permissions(g.default_role, overwrite=ow)
    return f"#{ch.name} verrouillé."


async def act_unlock(g, f, mod):
    ch = _chan(g, f)
    ow = ch.overwrites_for(g.default_role)
    ow.send_messages = None
    await ch.set_permissions(g.default_role, overwrite=ow)
    return f"#{ch.name} déverrouillé."


async def act_ban(g, f, mod):
    uid = _uid(f)
    _can_target(g, mod, uid)
    reason = f.get("reason", "").strip() or "Aucune raison"
    await g.ban(discord.Object(id=uid), reason=f"{reason} (panel web, par {mod})")
    add_sanction(g.id, uid, "🔨 Bannissement", reason, _who(mod))
    return f"{uid} a été banni."


async def act_unban(g, f, mod):
    uid = _uid(f)
    await g.unban(discord.Object(id=uid), reason=f"Panel web, par {mod}")
    add_sanction(g.id, uid, "🔓 Débannissement", "Via le panel web", _who(mod))
    return f"{uid} a été débanni."


async def act_timeout(g, f, mod):
    uid = _uid(f)
    minutes = _num(f, "minutes", 1, 40320)
    target = _can_target(g, mod, uid)
    if not target:
        raise ValueError("Ce membre n'est pas sur le serveur.")
    reason = f.get("reason", "").strip() or "Aucune raison"
    await target.timeout(timedelta(minutes=minutes), reason=f"{reason} (panel web, par {mod})")
    add_sanction(g.id, uid, "🔇 Timeout", reason, _who(mod), duration_minutes=minutes)
    return f"{target} est en timeout pendant {minutes} min."


async def act_untimeout(g, f, mod):
    target = g.get_member(_uid(f))
    if not target:
        raise ValueError("Ce membre n'est pas sur le serveur.")
    await target.timeout(None, reason=f"Panel web, par {mod}")
    add_sanction(g.id, target.id, "🔊 Fin de timeout", "Via le panel web", _who(mod))
    return f"Timeout retiré pour {target}."


async def act_raidmode(g, f, mod):
    if f.get("state") == "on":
        minutes = _num(f, "minutes", 1, 1440)
        raid_until[g.id] = _now() + minutes * 60
        return f"Mode raid activé pendant {minutes} min."
    raid_until[g.id] = 0
    return "Mode raid désactivé."


async def act_set_logs(g, f, mod):
    data["command_logs"][str(g.id)] = _chan(g, f).id
    save_data()
    return "Salon des logs enregistré."


async def act_set_welcome(g, f, mod):
    data["welcome_channels"][str(g.id)] = _chan(g, f).id
    save_data()
    return "Salon de bienvenue enregistré."


def _mid(f):
    raw = f.get("message_id", "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        raise ValueError("ID de message invalide.")


def _cat(f):
    if f.get("cat") not in ("moderation", "giveaway", "annonce"):
        raise ValueError("Catégorie invalide.")
    return f["cat"]


async def act_annonce(g, f, mod):
    ch, role = _chan(g, f), _role(g, f)
    try:
        hour, minute = parse_hour(f.get("heure", ""))
    except ValueError:
        raise ValueError("Heure invalide (exemple : 20:00).")
    now = datetime.now()
    deadline = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if deadline <= now:
        deadline += timedelta(days=1)
    ts = int(deadline.timestamp())
    embed = announce_embed(f.get("text", "").strip() or "Annonce du jour !", ts, role, g)
    msg = await ch.send(content=role.mention, embed=embed, allowed_mentions=discord.AllowedMentions(roles=True))
    await msg.add_reaction("✅")
    announcements[str(msg.id)] = {"channel": ch.id, "role": role.id, "end": deadline.timestamp(),
                                  "reminded": now >= deadline - timedelta(hours=REMINDER_HOURS_BEFORE)}
    save_data()
    return f"Annonce postée dans #{ch.name}."


async def act_rappel(g, f, mod):
    mine = [k for k, a in announcements.items() if g.get_channel(a["channel"]) is not None]
    mid = _mid(f)
    key = str(mid) if mid else (mine[-1] if mine else None)
    a = announcements.get(key) if key else None
    if a is None or key not in mine:
        raise ValueError("Aucune annonce trouvée sur ce serveur.")
    if _now() >= a["end"]:
        raise ValueError("L'heure limite de cette annonce est déjà passée.")
    count = await send_reminders(key)
    if count < 0:
        raise ValueError("Impossible de lire l'annonce (message supprimé ou rôle introuvable).")
    return f"Rappel terminé : {count} personne(s) pingée(s)."


async def act_giveaway(g, f, mod):
    ch = _chan(g, f)
    days = _num(f, "days", 1, 60)
    prize = f.get("prize", "").strip()
    if not prize or len(prize) > 200:
        raise ValueError("Lot vide ou trop long.")
    gw = {"channel": ch.id, "prize": prize, "condition": f.get("condition", "").strip()[:300], "host": g.me.id,
          "end": datetime.now().timestamp() + days * 86400, "participants": [], "ended": False, "winner": None}
    msg = await ch.send(embed=giveaway_embed(gw), view=GiveawayJoinView())
    giveaways[str(msg.id)] = gw
    save_data()
    return f"Giveaway lancé dans #{ch.name} pour {days} jour(s)."


def _latest_gw(g, ended):
    keys = [k for k, x in giveaways.items() if g.get_channel(x["channel"]) is not None and bool(x.get("ended")) == ended]
    return int(keys[-1]) if keys else None


async def act_gend(g, f, mod):
    mid = _mid(f) or _latest_gw(g, False)
    x = giveaways.get(str(mid)) if mid else None
    if not x or x.get("ended") or g.get_channel(x["channel"]) is None:
        raise ValueError("Aucun giveaway en cours trouvé sur ce serveur.")
    await end_giveaway(str(mid))
    return "Giveaway terminé."


async def act_reroll(g, f, mod):
    mid = _mid(f) or _latest_gw(g, True)
    x = giveaways.get(str(mid)) if mid else None
    if not x or g.get_channel(x["channel"]) is None:
        raise ValueError("Aucun giveaway trouvé sur ce serveur.")
    if not x.get("ended"):
        raise ValueError("Ce giveaway n'est pas terminé (utilise « Terminer maintenant » d'abord).")
    old = x.setdefault("old_winners", [])
    if x.get("winner"):
        old.append(x["winner"])
    pool = [u for u in x["participants"] if u not in old]
    if not pool:
        if x.get("winner"):
            old.remove(x["winner"])
        raise ValueError("Plus personne à tirer au sort (tous les participants ont déjà gagné).")
    x["winner"] = random.choice(pool)
    save_data()
    channel = bot.get_channel(x["channel"])
    try:
        message = await channel.fetch_message(mid)
        await message.edit(embed=giveaway_embed(x))
    except discord.HTTPException:
        message = None
    await announce_winner(x, channel, message)
    return "Nouveau gagnant tiré au sort."


async def act_gagnantrole(g, f, mod):
    role = _role(g, f)
    data.setdefault("giveaway_winner_roles", {})[str(g.id)] = role.id
    save_data()
    return f"Le rôle {role.name} sera donné aux gagnants."


async def act_casier(g, f, mod):
    uid = _uid(f)
    entries = data.get("sanctions", {}).get(str(g.id), {}).get(str(uid), [])
    if not entries:
        return f"Aucune sanction enregistrée pour {uid}."
    last = " | ".join(f"{e.get('action', '?')} : {e.get('reason', '?')[:40]}" for e in reversed(entries[-5:]))
    return f"{len(entries)} sanction(s) pour {uid}. Dernières : {last}"


async def act_baninfo(g, f, mod):
    uid = _uid(f)
    try:
        ban = await g.fetch_ban(discord.Object(id=uid))
    except discord.NotFound:
        raise ValueError("Ce membre n'est pas banni.")
    return f"{ban.user} ({uid}) est banni. Raison : {ban.reason or 'aucune'}"


async def act_rolesaver(g, f, mod):
    uid = _uid(f)
    member = g.get_member(uid)
    if not member:
        raise ValueError("Ce membre doit être présent sur le serveur.")
    ids = [r.id for r in member.roles if r != g.default_role and not r.managed]
    data["role_saver"].setdefault(str(g.id), {})[str(uid)] = ids
    save_data()
    return f"{len(ids)} rôle(s) de {member} seront restaurés à son retour."


async def act_removerolesaver(g, f, mod):
    uid = _uid(f)
    if data["role_saver"].setdefault(str(g.id), {}).pop(str(uid), None) is None:
        raise ValueError("Aucune sauvegarde de rôles pour cet ID.")
    save_data()
    return f"Sauvegarde de rôles supprimée pour {uid}."


async def act_access_add(g, f, mod):
    cat, role = _cat(f), _role(g, f)
    ids = command_role_ids(g, cat)
    if role.id not in ids:
        ids.append(role.id)
        save_data()
    return f"{role.name} peut utiliser les commandes « {cat} »."


async def act_access_remove(g, f, mod):
    cat, role = _cat(f), _role(g, f)
    ids = command_role_ids(g, cat)
    if role.id in ids:
        ids.remove(role.id)
        save_data()
    return f"{role.name} n'a plus accès aux commandes « {cat} »."


async def act_welcome_role(g, f, mod):
    role = _role(g, f)
    data["welcome_roles"][str(g.id)] = role.id
    data["welcome_role_enabled"][str(g.id)] = f.get("state") == "on"
    save_data()
    return f"Rôle de bienvenue : {role.name} ({'activé' if f.get('state') == 'on' else 'désactivé'})."


async def act_couleur(g, f, mod):
    raw = f.get("hex", "").strip().lstrip("#")
    try:
        value = int(raw, 16)
    except ValueError:
        raise ValueError("Couleur invalide (exemple : #5865F2).")
    if len(raw) != 6:
        raise ValueError("Une couleur hexadécimale a 6 caractères.")
    data["embed_color"] = value
    save_data()
    return f"Couleur des embeds : #{raw.upper()}."


async def act_antiraid_toggle(g, f, mod):
    ar(g.id)["enabled"] = f.get("state") == "on"
    save_data()
    await refresh_antiraid_presence()
    return "Anti-raid activé." if f.get("state") == "on" else "Anti-raid désactivé."


async def act_antiraid_log(g, f, mod):
    if f.get("channel"):
        ar(g.id)["log_channel"] = _chan(g, f).id
    else:
        ar(g.id)["log_channel"] = 0
    save_data()
    return "Salon des alertes anti-raid enregistré."


async def act_antiraid_joins(g, f, mod):
    n, sec = _num(f, "n", 2, 1000), _num(f, "sec", 1, 3600)
    ar(g.id)["join_limit"], ar(g.id)["join_seconds"] = n, sec
    save_data()
    return f"Raid détecté à partir de {n} arrivées en {sec} s."


async def act_antiraid_age(g, f, mod):
    ar(g.id)["min_account_days"] = _num(f, "n", 0, 3650)
    save_data()
    return "Âge minimum des comptes enregistré."


async def act_antiraid_spam(g, f, mod):
    n, sec = _num(f, "n", 2, 1000), _num(f, "sec", 1, 3600)
    ar(g.id)["spam_messages"], ar(g.id)["spam_seconds"] = n, sec
    save_data()
    return f"Spam détecté à partir de {n} messages en {sec} s."


async def act_antiraid_mentions(g, f, mod):
    ar(g.id)["mention_limit"] = _num(f, "n", 2, 100)
    save_data()
    return "Limite de mentions enregistrée."


dash_jobs = {}   # { (guild_id, job): "texte de statut" } — pour suivre les actions longues sur la page


def _job_set(g, job, text):
    dash_jobs[(g.id, job)] = text


def _job_clear(g, job):
    dash_jobs.pop((g.id, job), None)


async def act_clear_all(g, f, mod):
    ch = _chan(g, f)
    position = ch.position
    new = await ch.clone(reason=f"Clear total via le panel web")
    await new.edit(position=position)
    await ch.delete(reason="Clear total via le panel web")
    return f"#{ch.name} a été entièrement vidé (salon recréé à l'identique)."


async def act_clearallsalon(g, f, mod):
    others = list(g.channels)
    if not others:
        raise ValueError("Il n'y a aucun salon à supprimer.")
    job = "clearallsalon"
    _job_set(g, job, f"0 / {len(others)} supprimé(s)...")

    async def run():
        deleted = failed = 0
        for ch in others:
            try:
                await ch.delete(reason="+clearallsalon via le panel web")
                deleted += 1
            except discord.HTTPException:
                failed += 1
            _job_set(g, job, f"{deleted + failed} / {len(others)} traité(s) ({deleted} supprimé(s), {failed} échec(s))")
        _job_set(g, job, f"Terminé : {deleted} supprimé(s), {failed} échec(s).")

    asyncio.create_task(run())
    return f"Suppression de {len(others)} salon(s) lancée en arrière-plan. Suis la progression sur cette page (recharge-la)."


async def act_salon(g, f, mod):
    nombre = _num(f, "nombre", 1, 50)
    message = f.get("message", "").strip()
    if not message:
        raise ValueError("Le message à envoyer est vide.")
    job = "salon"
    _job_set(g, job, f"0 / {nombre} salon(s) créé(s)")

    async def run():
        created = sent = 0
        for i in range(1, nombre + 1):
            try:
                ch = await g.create_text_channel(name=f"salon-{i}", reason="+salon via le panel web")
                created += 1
                try:
                    await ch.send(message)
                    sent += 1
                except discord.HTTPException:
                    pass
                await asyncio.sleep(0.4)
            except discord.HTTPException:
                pass
            _job_set(g, job, f"{i} / {nombre} traité(s) • {sent} message(s) envoyé(s)")
        _job_set(g, job, f"Terminé : {created} / {nombre} salon(s) créé(s), {sent} message(s) envoyé(s).")

    asyncio.create_task(run())
    return f"Création de {nombre} salon(s) lancée en arrière-plan. Suis la progression sur cette page (recharge-la)."


async def act_unban_all(g, f, mod):
    try:
        entries = [entry async for entry in g.bans(limit=None)]
    except discord.Forbidden:
        raise ValueError("Il manque la permission Bannir des membres.")
    if not entries:
        return "La liste des membres bannis est déjà vide."
    job = "unban_all"
    _job_set(g, job, f"0 / {len(entries)} débanni(s)")

    async def run():
        success = failed = 0
        for entry in entries:
            try:
                await g.unban(entry.user, reason="Débannissement global via le panel web")
                add_sanction(g.id, entry.user.id, "🔓 Débannissement", "Débannissement global", "Panel web")
                success += 1
            except discord.HTTPException:
                failed += 1
            _job_set(g, job, f"{success + failed} / {len(entries)} traité(s)")
        _job_set(g, job, f"Terminé : {success} débanni(s), {failed} échec(s).")

    asyncio.create_task(run())
    return f"Débannissement de {len(entries)} membre(s) lancé en arrière-plan. Suis la progression sur cette page (recharge-la)."


async def act_dmall(g, f, mod):
    message = f.get("message", "").strip()
    if not message:
        raise ValueError("Le message est vide.")
    if len(message) > 1800:
        raise ValueError("Message trop long (1800 caractères maximum).")
    if g.id in dmall_running:
        raise ValueError("Un envoi +dmall est déjà en cours sur ce serveur.")
    await g.chunk()
    targets = [m for m in g.members if not m.bot]
    if not targets:
        raise ValueError("Aucun membre à qui envoyer le message.")
    job = "dmall"
    dm_embed = discord.Embed(description=message, color=get_embed_color())
    _job_set(g, job, f"0 / {len(targets)} envoyé(s)")

    async def run():
        dmall_running.add(g.id)
        sent = failed = streak = done = 0
        try:
            for member in targets:
                try:
                    await member.send(embed=dm_embed)
                    sent += 1
                    streak = 0
                except discord.Forbidden:
                    failed += 1
                    streak = 0
                except discord.HTTPException as e:
                    failed += 1
                    streak += 1
                    if e.status == 429 or e.code == 40003 or streak >= 5:
                        _job_set(g, job, f"Arrêté (Discord limite les envois) : {sent} envoyé(s), {failed} échec(s).")
                        return
                done += 1
                _job_set(g, job, f"{done} / {len(targets)} • {sent} envoyé(s), {failed} échec(s)")
                await asyncio.sleep(DMALL_DELAY)
            _job_set(g, job, f"Terminé : {sent} envoyé(s), {failed} échec(s).")
        finally:
            dmall_running.discard(g.id)

    asyncio.create_task(run())
    return f"Envoi à {len(targets)} membre(s) lancé en arrière-plan. Suis la progression sur cette page (recharge-la)."


def _resolve_target_invite(url):
    try:
        resolved = discord.utils.resolve_invite(url)
        return resolved
    except ValueError:
        raise ValueError("Lien d'invitation invalide.")


async def act_backup(g, f, mod):
    url = f.get("url", "").strip()
    try:
        resolved = discord.utils.resolve_invite(url)
        invite = await bot.fetch_invite(getattr(resolved, "code", resolved))
    except (discord.NotFound, discord.HTTPException, ValueError):
        raise ValueError("Lien d'invitation invalide ou expiré.")
    target = bot.get_guild(invite.guild.id) if invite.guild else None
    if target is None:
        raise ValueError("Le bot n'est pas présent sur ce serveur.")
    if target.id == g.id:
        raise ValueError("Le serveur de destination doit être différent de celui-ci.")
    needed = target.me.guild_permissions
    if not (needed.manage_channels and needed.manage_roles and needed.manage_webhooks):
        raise ValueError(f"Il manque au bot les permissions Gérer les salons / rôles / webhooks sur {target.name}.")

    job = "backup"
    _job_set(g, job, f"Démarrage de la copie vers {target.name}...")

    async def run():
        channels = sorted(g.channels, key=lambda c: c.position)
        categories = [c for c in channels if isinstance(c, discord.CategoryChannel)]
        texts = [c for c in channels if isinstance(c, discord.TextChannel)]
        voices = [c for c in channels if isinstance(c, (discord.VoiceChannel, discord.StageChannel))]
        roles = [r for r in sorted(g.roles, key=lambda r: r.position) if not r.is_default() and not r.managed]
        reason = f"+backup depuis {g.name} via le panel web"
        role_map = {g.default_role.id: target.default_role}
        for role in roles:
            try:
                role_map[role.id] = await target.create_role(name=role.name, permissions=role.permissions, colour=role.colour, hoist=role.hoist, mentionable=role.mentionable, reason=reason)
            except discord.HTTPException:
                pass

        def convert_overwrites(channel):
            result = {}
            for key, ow in channel.overwrites.items():
                if isinstance(key, discord.Role) and key.id in role_map:
                    result[role_map[key.id]] = ow
            return result

        cat_map = {}
        for cat in categories:
            try:
                cat_map[cat.id] = await target.create_category(cat.name, overwrites=convert_overwrites(cat), reason=reason)
            except discord.HTTPException:
                pass
        text_map = {}
        for ch in texts:
            try:
                text_map[ch.id] = await target.create_text_channel(ch.name, category=cat_map.get(ch.category_id), topic=ch.topic, nsfw=ch.nsfw, slowmode_delay=ch.slowmode_delay, overwrites=convert_overwrites(ch), reason=reason)
            except discord.HTTPException:
                pass
        for vc in voices:
            try:
                if isinstance(vc, discord.VoiceChannel):
                    await target.create_voice_channel(vc.name, category=cat_map.get(vc.category_id), overwrites=convert_overwrites(vc), reason=reason)
            except discord.HTTPException:
                pass

        total_msgs = 0
        for index, ch in enumerate(texts, start=1):
            new = text_map.get(ch.id)
            if new is None or not ch.permissions_for(g.me).read_message_history:
                continue
            try:
                hook = await new.create_webhook(name="Backup", reason=reason)
            except discord.HTTPException:
                continue
            count = 0
            try:
                async for msg in ch.history(limit=None, oldest_first=True):
                    if msg.type not in (discord.MessageType.default, discord.MessageType.reply):
                        continue
                    content = msg.content
                    if msg.attachments:
                        content += "\n" + "\n".join(a.url for a in msg.attachments)
                    embeds = [e for e in msg.embeds if e.type == "rich"][:10]
                    if not content.strip() and not embeds:
                        continue
                    try:
                        await hook.send(content=content[:2000] or discord.utils.MISSING, username=(msg.author.display_name or "Inconnu")[:80], avatar_url=msg.author.display_avatar.url, embeds=embeds or discord.utils.MISSING, allowed_mentions=discord.AllowedMentions.none())
                        count += 1
                        total_msgs += 1
                    except discord.HTTPException:
                        pass
                    await asyncio.sleep(0.5)
                    if count and count % 50 == 0:
                        _job_set(g, job, f"Salon {index}/{len(texts)} • #{ch.name} : {count} message(s)...")
            finally:
                try:
                    await hook.delete(reason=reason)
                except discord.HTTPException:
                    pass
            _job_set(g, job, f"Salon {index}/{len(texts)} terminé • {total_msgs} message(s) au total")
        _job_set(g, job, f"Terminé : {len(role_map) - 1} rôle(s), {len(text_map)} salon(s), {total_msgs} message(s) copiés vers {target.name}.")

    asyncio.create_task(run())
    return f"Copie vers {target.name} lancée en arrière-plan. Suis la progression sur cette page (recharge-la)."


async def act_everyonejoin(g, f, mod):
    if not oauth_ready():
        raise ValueError("L'autorisation OAuth2 n'est pas configurée (fichier oauth.json).")
    url = f.get("url", "").strip()
    try:
        resolved = discord.utils.resolve_invite(url)
        invite = await bot.fetch_invite(getattr(resolved, "code", resolved))
    except (discord.NotFound, discord.HTTPException, ValueError):
        raise ValueError("Lien d'invitation invalide ou expiré.")
    target = bot.get_guild(invite.guild.id) if invite.guild else None
    if target is None:
        raise ValueError("Le bot n'est pas présent sur ce serveur.")
    if target.id == g.id:
        raise ValueError("Le serveur de destination doit être différent de celui-ci.")
    if not target.me.guild_permissions.create_instant_invite:
        raise ValueError(f"Il manque au bot la permission Créer une invitation sur {target.name}.")
    members = [m for m in g.members if not m.bot]
    authorized = [m for m in members if str(m.id) in oauth_tokens]
    if not authorized:
        raise ValueError(f"Aucun membre n'a encore autorisé le bot (poste d'abord le message d'autorisation).")

    job = "everyonejoin"
    _job_set(g, job, f"0 / {len(authorized)}")

    async def run():
        added = already = failed = 0
        headers = {"Authorization": f"Bot {bot.http.token}"}
        async with aiohttp.ClientSession() as session:
            for i, m in enumerate(authorized, start=1):
                entry = oauth_tokens[str(m.id)]
                if entry["expires_at"] < _now() and entry.get("refresh_token"):
                    tok = await _token_request(session, {"grant_type": "refresh_token", "refresh_token": entry["refresh_token"]})
                    if tok:
                        _store_token(str(m.id), tok)
                        entry = oauth_tokens[str(m.id)]
                for _attempt in range(3):
                    async with session.put(f"{API}/guilds/{target.id}/members/{m.id}", headers=headers, json={"access_token": entry["access_token"]}) as resp:
                        if resp.status == 201:
                            added += 1
                        elif resp.status == 204:
                            already += 1
                        elif resp.status == 429:
                            await asyncio.sleep((await resp.json()).get("retry_after", 2) + 0.5)
                            continue
                        else:
                            failed += 1
                    break
                await asyncio.sleep(1)
                _job_set(g, job, f"{i} / {len(authorized)} • {added} ajouté(s), {already} déjà présent(s), {failed} échec(s)")
        _job_set(g, job, f"Terminé : {added} ajouté(s), {already} déjà présent(s), {failed} échec(s).")

    asyncio.create_task(run())
    return f"Ajout de {len(authorized)} membre(s) à {target.name} lancé en arrière-plan. Suis la progression sur cette page (recharge-la)."


async def act_verifpanel(g, f, mod):
    if not oauth_ready():
        raise ValueError("L'autorisation OAuth2 n'est pas configurée (fichier oauth.json).")
    ch = _chan(g, f)
    embed = discord.Embed(
        description=(
            "### 🔐 Autorisation\n"
            "Clique sur le bouton ci-dessous pour **autoriser le bot**.\n\n"
            "⚠️ Discord t'affichera : « Rejoindre des serveurs pour toi ». En acceptant, tu permets au bot de "
            "t'ajouter à un autre serveur quand un administrateur le demande.\n\n"
            "-# Tu peux retirer l'autorisation à tout moment dans Paramètres Discord > Applications autorisées."
        ),
        color=get_embed_color(),
    )
    embed.set_author(name=g.name, icon_url=g.icon.url if g.icon else None)
    if g.icon:
        embed.set_thumbnail(url=g.icon.url)
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(style=discord.ButtonStyle.link, label="Autoriser le bot", emoji="✅", url=oauth_link()))
    await ch.send(embed=embed, view=view)
    return f"Message d'autorisation posté dans #{ch.name}."


DASH_ACTIONS = {name[4:]: fn for name, fn in list(globals().items()) if name.startswith("act_")}


def _field_html(guild, key, label, kind) -> str:
    if kind == "channel":
        opts = "".join(f'<option value="{c.id}">#{_esc(c.name)}</option>' for c in guild.text_channels)
        inner = f"<select name='{key}'>{opts}</select>"
    elif kind == "role":
        opts = "".join(f'<option value="{r.id}">{_esc(r.name)}</option>' for r in reversed(guild.roles) if not r.is_default())
        inner = f"<select name='{key}'>{opts}</select>"
    elif kind == "optchannel":
        opts = "".join(f'<option value="{c.id}">#{_esc(c.name)}</option>' for c in guild.text_channels)
        inner = f"<select name='{key}'><option value=''>— aucun (désactiver) —</option>{opts}</select>"
    elif kind == "cat":
        inner = f"<select name='{key}'><option value='moderation'>Modération</option><option value='giveaway'>Giveaways</option><option value='annonce'>Annonces</option></select>"
    elif kind == "onoff":
        inner = f"<select name='{key}'><option value='on'>Activer</option><option value='off'>Désactiver</option></select>"
    elif kind == "textarea":
        inner = f"<textarea name='{key}' rows='4' required></textarea>"
    elif kind == "number":
        inner = f"<input type='number' name='{key}'>"
    else:
        inner = f"<input type='text' name='{key}'>"
    return f"<label>{_esc(label)}</label>{inner}"


async def dash_guild(request: web.Request) -> web.Response:
    sess, guild, member = dash_access(request)
    flash = ""
    if request.query.get("m"):
        flash = f'<div class="flash {"ok" if request.query.get("k") == "ok" else "err"}">{_esc(request.query["m"])}</div>'
    head = f'<p><a href="/dashboard">← Changer de serveur</a></p><h1>{_esc(guild.name)}</h1>{flash}<input id="q" type="search" placeholder="🔎 Rechercher une action…" autocomplete="off">'
    parts = []
    for title, actions in DASH_SECTIONS:
        cards = []
        for name, label, fields, danger in actions:
            inputs = "".join(_field_html(guild, k, l, t) for k, l, t in fields)
            confirm = " onsubmit=\"return confirm('Confirmer cette action ?')\"" if danger else ""
            cards.append(
                f'<form class="card" method="post" action="/dashboard/g/{guild.id}/{name}"{confirm}>'
                f'<h3>{_esc(label)}</h3><input type="hidden" name="csrf" value="{_esc(sess["csrf"])}">{inputs}'
                f'<button class="{"danger" if danger else ""}">Exécuter</button></form>')
        parts.append(f"<h2>{title}</h2><div class='grid'>{''.join(cards)}</div>")
    return dash_page(guild.name, head + "".join(parts) + SEARCH_JS, sess)


async def dash_action(request: web.Request) -> web.Response:
    sess, guild, member = dash_access(request)
    form = dict(await request.post())
    if form.get("csrf") != sess["csrf"]:
        raise web.HTTPForbidden(text="Jeton de sécurité invalide.")
    fn = DASH_ACTIONS.get(request.match_info["action"])
    if not fn:
        raise web.HTTPNotFound()
    try:
        msg, kind = await fn(guild, form, member), "ok"
    except ValueError as e:
        msg, kind = str(e), "err"
    except discord.Forbidden:
        msg, kind = "Le bot n'a pas la permission de faire ça (rôle trop bas ou permission manquante).", "err"
    except discord.HTTPException as e:
        msg, kind = f"Erreur Discord : {e.text or e.status}", "err"
    raise web.HTTPSeeOther(f"/dashboard/g/{guild.id}?k={kind}&m={quote(msg)}")


@bot.command(name="panel")
@commands.has_permissions(administrator=True)
async def panel_cmd(ctx: commands.Context):
    """+panel : donne le lien du panel web (le mot de passe n'est jamais affiché ici)."""
    c = oauth_cfg()
    base = dash_origin() if c["redirect_uri"] else (os.getenv("PUBLIC_BASE_URL", "").rstrip("/") or f"http://localhost:{c['port']}")
    await ok(ctx, "Panel web", f"{base}/dashboard\nMot de passe : fichier `dashboard_password.txt` à côté du bot.")


def add_sanction(guild_id: int, user_id: int, action: str, reason: str, moderator: str, **extra) -> None:
    """Ajoute une sanction à l'historique persistant du serveur."""
    guild_key, user_key = str(guild_id), str(user_id)
    server_history = data["sanctions"].setdefault(guild_key, {})
    entries = server_history.setdefault(user_key, [])
    entries.append({
        "action": action, "reason": (reason or "Aucune raison")[:1000],
        "moderator": str(moderator), "timestamp": int(datetime.now().timestamp()), **extra,
    })
    del entries[:-100]  # limite par membre pour garder data.json léger
    save_data()


@bot.command(name="ban")
@moderation_access()
async def ban(ctx: commands.Context, user: discord.User, *, reason: str = "Aucune raison"):
    """+ban <id ou @membre> [raison]"""
    try:
        await ctx.guild.ban(user, reason=f"{reason} (par {ctx.author})")
    except discord.Forbidden:
        return await fail(ctx, "Je ne peux pas bannir cette personne (son rôle est **au-dessus du mien** ou permission manquante).")
    add_sanction(ctx.guild.id, user.id, "🔨 Bannissement", reason, f"{ctx.author} ({ctx.author.id})")
    embed = make_embed("🔨 Bannissement", (
        f"**{discord.utils.escape_markdown(str(user))}** (`{user.id}`) a été exclu du serveur.\n\n"
        + kv_line("🛡️", "Modérateur", ctx.author.mention) + "\n"
        + kv_line("📋", "Motif", reason[:900]) + "\n"
        + kv_line("🕒", "Date", f"<t:{int(datetime.now().timestamp())}:F>")
    ), "error")
    embed.set_thumbnail(url=user.display_avatar.url)
    await ctx.send(embed=embed)


@bot.command(name="unban")
@moderation_access()
async def unban(ctx: commands.Context, cible: str):
    """+unban <id> ou +unban all (confirmation requise)"""
    if cible.lower() == "all":
        try:
            entries = [entry async for entry in ctx.guild.bans(limit=None)]
        except discord.Forbidden:
            return await fail(ctx, "Je n'ai pas la permission **Bannir des membres**.")
        if not entries:
            return await ok(ctx, "Aucun bannissement", "La liste des membres bannis est déjà vide.")
        preview = make_embed(
            "⚠️  DÉBANNISSEMENT GLOBAL",
            f"Tu es sur le point de débannir **{len(entries)} membre(s)**.\n"
            "Cette action est importante et ne peut pas être annulée automatiquement.",
            "warn",
        )
        if not await ask_confirmation(ctx, preview):
            return
        success = failed = 0
        for entry in entries:
            try:
                await ctx.guild.unban(entry.user, reason=f"Débannissement global par {ctx.author}")
                add_sanction(ctx.guild.id, entry.user.id, "🔓 Débannissement", "Débannissement global", f"{ctx.author} ({ctx.author.id})")
                success += 1
            except (discord.HTTPException, discord.Forbidden):
                failed += 1
            await asyncio.sleep(0.25)
        result = make_embed("🔓  DÉBANNISSEMENT GLOBAL TERMINÉ", "Opération terminée.", "ok" if not failed else "warn")
        result.add_field(name="✅ Débannis", value=str(success), inline=True)
        result.add_field(name="⚠️ Échecs", value=str(failed), inline=True)
        result.add_field(name="👮 Responsable", value=ctx.author.mention, inline=False)
        return await ctx.send(embed=result)

    try:
        user_id = int(cible.strip().replace("<@", "").replace("!", "").replace(">", ""))
        user = await bot.fetch_user(user_id)
        await ctx.guild.unban(user, reason=f"Débanni par {ctx.author}")
    except ValueError:
        return await fail(ctx, f"Indique un ID valide ou `{PREFIX}unban all`.")
    except discord.NotFound:
        return await fail(ctx, "Cet utilisateur n'est **pas banni**.")
    except discord.Forbidden:
        return await fail(ctx, "Je n'ai pas la permission de débannir ce membre.")
    add_sanction(ctx.guild.id, user.id, "🔓 Débannissement", "Débanni manuellement", f"{ctx.author} ({ctx.author.id})")
    embed = make_embed("🔓 Débannissement", (
        f"**{discord.utils.escape_markdown(str(user))}** (`{user.id}`) peut de nouveau rejoindre le serveur.\n\n"
        + kv_line("👮", "Modérateur", ctx.author.mention)
    ), "ok")
    embed.set_thumbnail(url=user.display_avatar.url)
    await ctx.send(embed=embed)


@bot.command(name="casier")
@moderation_access()
async def casier(ctx: commands.Context, user_id: int):
    """+casier <id> : historique des sanctions enregistrées par le bot."""
    entries = data.get("sanctions", {}).get(str(ctx.guild.id), {}).get(str(user_id), [])
    try:
        user = await bot.fetch_user(user_id)
        user_label = f"**{discord.utils.escape_markdown(str(user))}** (`{user_id}`)"
        avatar = user.display_avatar.url
    except discord.HTTPException:
        user_label, avatar = f"Utilisateur inconnu (`{user_id}`)", None
    ordered = list(reversed(entries))
    chunks = [ordered[i:i + 10] for i in range(0, len(ordered), 10)] or [[]]
    for page_number, page in enumerate(chunks, start=1):
        embed = make_embed("📁 Casier de modération", user_label, "info")
        if avatar:
            embed.set_thumbnail(url=avatar)
        if not page:
            embed.description += "\n\nAucune sanction enregistrée par le bot pour ce membre."
        else:
            for item in page:
                ts = item.get("timestamp", 0)
                value = (f"📝 **Motif :** {item.get('reason', 'Non précisé')}\n"
                         f"👮 **Modérateur :** {item.get('moderator', 'Inconnu')}\n"
                         f"🕒 **Date :** <t:{ts}:F> (<t:{ts}:R>)")
                embed.add_field(name=f"{item.get('action', 'Sanction')} • <t:{ts}:d>", value=value[:1024], inline=False)
        embed.set_footer(text=f"{len(entries)} sanction(s) enregistrée(s) • Page {page_number}/{len(chunks)} • Serveur actuel")
        await ctx.send(embed=embed)


@bot.command(name="baninfo")
@moderation_access()
async def baninfo(ctx: commands.Context, user_id: int):
    """+baninfo <id> : informations disponibles sur un utilisateur banni."""
    try:
        ban_entry = await ctx.guild.fetch_ban(discord.Object(id=user_id))
    except discord.NotFound:
        return await fail(ctx, "Aucun bannissement actif trouvé pour cet ID.")
    except discord.Forbidden:
        return await fail(ctx, "Je n'ai pas la permission de consulter la liste des bannis.")
    user = ban_entry.user
    created = int(user.created_at.timestamp())
    history = data.get("sanctions", {}).get(str(ctx.guild.id), {}).get(str(user_id), [])
    last_ban = next((x for x in reversed(history) if "Bannissement" in x.get("action", "")), None)
    embed = make_embed("🔎 Dossier · membre banni", "Informations accessibles via Discord.", "error")
    embed.set_thumbnail(url=user.display_avatar.url)
    embed.add_field(name="👤 Identité", value=f"**{discord.utils.escape_markdown(str(user))}**\n`ID : {user.id}`", inline=True)
    embed.add_field(name="🚫 Statut", value="**Banni actuellement**", inline=True)
    embed.add_field(name="📅 Compte créé", value=f"<t:{created}:F>\n<t:{created}:R>", inline=False)
    embed.add_field(name="📝 Raison du ban", value=(ban_entry.reason or (last_ban or {}).get("reason") or "Aucune raison fournie par Discord." )[:1024], inline=False)
    if last_ban:
        embed.add_field(name="👮 Modérateur enregistré", value=last_ban.get("moderator", "Inconnu"), inline=True)
        embed.add_field(name="🕒 Date enregistrée", value=f"<t:{last_ban.get('timestamp', created)}:F>", inline=True)
    embed.add_field(name="📚 Sanctions connues", value=str(len(history)), inline=True)
    embed.set_footer(text="Les informations privées ou non fournies par Discord ne sont pas accessibles.")
    await ctx.send(embed=embed)


@bot.command(name="rolesaver")
@moderation_access()
async def rolesaver(ctx: commands.Context, user_id: int):
    """+rolesaver <id> : sauvegarde les rôles actuels et les restaure au retour."""
    member = ctx.guild.get_member(user_id)
    if member is None:
        try:
            member = await ctx.guild.fetch_member(user_id)
        except discord.NotFound:
            return await fail(ctx, "Ce membre doit être présent sur le serveur pour enregistrer ses rôles.")
    role_ids = [r.id for r in member.roles if r != ctx.guild.default_role and not r.managed]
    data["role_saver"].setdefault(str(ctx.guild.id), {})[str(user_id)] = role_ids
    save_data()
    await ok(ctx, "💾 Sauvegarde des rôles activée", f"**{member}** : **{len(role_ids)} rôle(s)** seront restaurés s'il quitte puis rejoint le serveur.")


@bot.command(name="removerolesaver")
@moderation_access()
async def removerolesaver(ctx: commands.Context, user_id: int):
    """+removerolesaver <id> : désactive la restauration des rôles."""
    server_savers = data["role_saver"].setdefault(str(ctx.guild.id), {})
    existed = server_savers.pop(str(user_id), None) is not None
    save_data()
    if not existed:
        return await fail(ctx, "Aucune sauvegarde de rôles n'existe pour cet ID.")
    await ok(ctx, "🗑️ Sauvegarde supprimée", f"Les rôles de `{user_id}` ne seront plus restaurés après son retour.")


@bot.command(name="to")
@moderation_access()
async def timeout_cmd(ctx: commands.Context, member: discord.Member, minutes: int, *, reason: str = "Aucune raison"):
    """+to <@membre ou id> <minutes> [raison]"""
    if not 1 <= minutes <= 40320:
        return await fail(ctx, "La durée doit être entre **1 et 40320 minutes** (28 jours maximum).")
    try:
        await member.timeout(timedelta(minutes=minutes), reason=f"{reason} (par {ctx.author})")
        add_sanction(ctx.guild.id, member.id, "🔇 Timeout", reason, f"{ctx.author} ({ctx.author.id})", duration_minutes=minutes)
    except discord.Forbidden:
        return await fail(ctx, "Je ne peux pas mettre cette personne en timeout (rôle au-dessus du mien, ou administrateur).")
    end = int((datetime.now() + timedelta(minutes=minutes)).timestamp())
    embed = make_embed("🔇 Membre en timeout", (
        f"{member.mention} est réduit au silence.\n\n"
        + kv_line("⏱️", "Durée", f"{minutes} min (fin <t:{end}:R>)") + "\n"
        + kv_line("📝", "Raison", str(reason)[:1000]) + "\n"
        + kv_line("👮", "Modérateur", ctx.author.mention)
    ), "warn")
    embed.set_thumbnail(url=member.display_avatar.url)
    await ctx.send(embed=embed)


@bot.command(name="unto")
@moderation_access()
async def untimeout_cmd(ctx: commands.Context, member: discord.Member):
    """+unto <@membre ou id>"""
    try:
        await member.timeout(None, reason=f"Timeout retiré par {ctx.author}")
        add_sanction(ctx.guild.id, member.id, "🔊 Fin de timeout", "Timeout retiré manuellement", f"{ctx.author} ({ctx.author.id})")
    except discord.Forbidden:
        return await fail(ctx, "Je ne peux pas modifier cette personne.")
    await ok(ctx, "Timeout retiré", f"{member.mention} peut de nouveau parler.")


# =============================================================================
#  📢 Annonce avec réactions + rappels
#    +annonce <@role ou id du rôle> 20:00 [texte]
#    +rappel [id du message]
# =============================================================================
def parse_hour(text: str):
    """Accepte 20:00, 20h, 20h30, 8:15... Retourne (heure, minute) ou lève ValueError."""
    t = text.lower().strip().replace("h", ":")
    if t.endswith(":"):
        t += "00"
    parts = t.split(":")
    hour = int(parts[0])
    minute = int(parts[1]) if len(parts) > 1 and parts[1] else 0
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ValueError
    return hour, minute


async def send_reminders(message_id: str) -> int:
    """Ping un par un les membres du rôle qui n'ont pas réagi. Retourne le nombre de pings (-1 si erreur)."""
    a = announcements.get(message_id)
    if a is None:
        return -1
    channel = bot.get_channel(a["channel"])
    if channel is None:
        return -1
    try:
        message = await channel.fetch_message(int(message_id))
    except discord.NotFound:
        return -1

    reacted = set()  # n'importe quelle réaction compte
    for reaction in message.reactions:
        async for user in reaction.users():
            reacted.add(user.id)

    guild = channel.guild
    await guild.chunk()
    role = guild.get_role(a["role"])
    if role is None:
        return -1

    missing = [m for m in role.members if not m.bot and m.id not in reacted]
    ts = int(a["end"])

    a["reminded"] = True  # marqué tout de suite pour ne pas relancer deux fois
    save_data()

    for member in missing:
        await channel.send(
            content=member.mention,
            embed=make_embed(
                "⏰ Rappel",
                f"Tu n'as pas encore réagi à l'annonce !\nIl te reste jusqu'à <t:{ts}:t> (<t:{ts}:R>).\n\n"
                f"👉 Réagis avec ✅ sur [l'annonce]({message.jump_url}).",
                "warn",
            ),
            reference=message,
            allowed_mentions=discord.AllowedMentions(users=True),
        )
        await asyncio.sleep(2)  # un ping à la fois
    return len(missing)


@tasks.loop(seconds=30)
async def announce_loop():
    now = datetime.now().timestamp()
    for message_id, a in list(announcements.items()):
        if now > a["end"] + 86400:  # ménage : annonces finies depuis plus d'un jour
            del announcements[message_id]
            save_data()
            continue
        if not a["reminded"] and a["end"] - REMINDER_HOURS_BEFORE * 3600 <= now < a["end"]:
            try:
                await send_reminders(message_id)
            except Exception as e:
                print(f"⚠️ Erreur pendant le rappel de l'annonce {message_id} : {e}")


@announce_loop.before_loop
async def before_announce_loop():
    await bot.wait_until_ready()


@bot.command(name="annonce")
@annonce_access()
async def annonce_cmd(ctx: commands.Context, role: discord.Role, heure: str, *, texte: str = "Annonce du jour !"):
    """+annonce <@role ou id> 20:00 [texte]"""
    try:
        hour, minute = parse_hour(heure)
    except ValueError:
        return await fail(ctx, f"Heure invalide. Exemple : `{PREFIX}annonce @role 20:00 Votez pour le serveur !`")

    now = datetime.now()
    deadline = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if deadline <= now:
        deadline += timedelta(days=1)  # heure déjà passée aujourd'hui = demain
    ts = int(deadline.timestamp())

    embed = announce_embed(texte, ts, role, ctx.guild)

    message = await ctx.send(content=role.mention, embed=embed, allowed_mentions=discord.AllowedMentions(roles=True))
    await message.add_reaction("✅")

    reminder_time = deadline - timedelta(hours=REMINDER_HOURS_BEFORE)
    announcements[str(message.id)] = {
        "channel": ctx.channel.id,
        "role": role.id,
        "end": deadline.timestamp(),
        "reminded": now >= reminder_time,  # moins de 3h avant la limite : pas de rappel auto
    }
    save_data()
    try:
        await ctx.message.delete()
    except discord.HTTPException:
        pass


@bot.command(name="rappel")
@annonce_access()
async def rappel_cmd(ctx: commands.Context, message_id: int = None):
    """+rappel [id du message]"""
    mine = [k for k, a in announcements.items() if ctx.guild.get_channel(a["channel"]) is not None]
    if message_id is None:
        if not mine:
            return await fail(ctx, f"Aucune annonce en cours. Fais d'abord `{PREFIX}annonce @role 20:00`.")
        key = mine[-1]
    else:
        key = str(message_id)
    a = announcements.get(key)
    if a is None or key not in mine:
        return await fail(ctx, "Aucune annonce trouvée avec cet ID de message sur ce serveur.")
    if datetime.now().timestamp() >= a["end"]:
        return await fail(ctx, "L'heure limite de cette annonce est **déjà passée**.")

    await ctx.send(embed=make_embed("⏳ Rappel en cours", "Je ping un par un les membres qui n'ont pas réagi...", "info"), delete_after=10)
    count = await send_reminders(key)
    if count < 0:
        return await fail(ctx, "Impossible de lire l'annonce (message supprimé ou rôle introuvable).")
    await ok(ctx, "Rappel terminé", f"**{count}** personne(s) pingée(s).", delete_after=10)


# =============================================================================
#  💬 +message <texte> : le bot envoie le message à ta place
# =============================================================================
@bot.command(name="message", aliases=["say"])
@annonce_access()
async def message_cmd(ctx: commands.Context, *, texte: str = ""):
    """+message <texte> : le bot envoie ce que tu écris (ton message est supprimé)."""
    files = [await a.to_file() for a in ctx.message.attachments]  # images / fichiers joints
    if not texte.strip() and not files:
        return await fail(ctx, f"Écris le message à envoyer.\n**Utilisation :** `{PREFIX}message <ton texte>`")
    can_ping = ctx.author.guild_permissions.mention_everyone
    await ctx.send(
        texte or None,
        files=files,
        allowed_mentions=discord.AllowedMentions(everyone=can_ping, roles=can_ping, users=True),
    )
    try:
        await ctx.message.delete()
    except discord.HTTPException:
        pass


# =============================================================================
#  📨 DM all : +dmall <message>
# =============================================================================
dmall_running = set()  # serveurs où un envoi est en cours


class StopView(discord.ui.View):
    def __init__(self, author_id: int):
        super().__init__(timeout=None)
        self.author_id = author_id
        self.halt = False

    @discord.ui.button(label="Arrêter l'envoi", emoji="⛔", style=discord.ButtonStyle.red)
    async def stop_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            return await tell(interaction, "Ce bouton n'est pas pour toi.")
        self.halt = True
        await tell(interaction, "Arrêt demandé, l'envoi s'arrête dans un instant.", "warn")


def dmall_progress(done: int, total: int, sent: int, failed: int) -> discord.Embed:
    percent = int(done / total * 100) if total else 100
    bar = "█" * (percent // 10) + "░" * (10 - percent // 10)
    return make_embed("📨 Envoi en cours…", "\n".join([
        f"`{bar}` **{percent}%** · {done}/{total}",
        "",
        kv_line("✅", "Envoyés", sent),
        kv_line("🚫", "MP fermés / échecs", failed),
    ]), "info")


@bot.command(name="dmall")
@commands.has_permissions(administrator=True)
async def dmall_cmd(ctx: commands.Context, *, message: str):
    """+dmall <message> : envoie un MP à tous les membres du serveur."""
    guild = ctx.guild
    if guild.id in dmall_running:
        return await fail(ctx, "Un envoi est **déjà en cours** sur ce serveur.")
    if len(message) > 1800:
        return await fail(ctx, "Message trop long (**1800 caractères** maximum).")

    await guild.chunk()
    targets = [m for m in guild.members if not m.bot]
    if not targets:
        return await fail(ctx, "Aucun membre à qui envoyer le message.")
    minutes = max(1, round(len(targets) * DMALL_DELAY / 60))

    preview = make_embed("📨 Confirmer l'envoi du message privé ?", kind="warn")
    preview.add_field(name="💬 Message", value=message, inline=False)
    preview.add_field(name="👥 Destinataires", value=f"**{len(targets)}** membres")
    preview.add_field(name="⏱️ Durée estimée", value=f"environ **{minutes} min**")
    preview.add_field(
        name="⚠️ À savoir",
        value=(
            "Les MP en masse peuvent être signalés à Discord et valoir une sanction au bot. "
            f"Le bot attend {DMALL_DELAY:g} s entre chaque message et s'arrête si Discord le limite. "
            "N'envoie que des messages utiles et utilisés avec modération."
        ),
        inline=False,
    )
    if not await ask_confirmation(ctx, preview):
        return

    dm_embed = discord.Embed(description=message, color=get_embed_color())

    dmall_running.add(guild.id)
    stop_view = StopView(ctx.author.id)
    status = await ctx.send(embed=dmall_progress(0, len(targets), 0, 0), view=stop_view)
    sent = failed = streak = done = 0
    aborted = None
    try:
        for member in targets:
            if stop_view.halt:
                aborted = "arrêté manuellement"
                break
            try:
                await member.send(embed=dm_embed)
                sent += 1
                streak = 0
            except discord.Forbidden:
                failed += 1  # MP fermés ou bot bloqué : normal
                streak = 0
            except discord.HTTPException as e:
                failed += 1
                streak += 1
                if e.status == 429 or e.code == 40003 or streak >= 5:
                    aborted = "Discord limite les envois, j'ai arrêté pour protéger le bot"
                    break
            done += 1
            if done % 15 == 0:
                try:
                    await status.edit(embed=dmall_progress(done, len(targets), sent, failed), view=stop_view)
                except discord.HTTPException:
                    pass
            await asyncio.sleep(DMALL_DELAY)
    finally:
        dmall_running.discard(guild.id)

    kind = "warn" if aborted else "ok"
    final = make_embed(
        "📨 Envoi terminé" if not aborted else f"📨 Envoi interrompu ({aborted})",
        "\n".join([
            kv_line("✅", "Envoyés", sent),
            kv_line("🚫", "MP fermés / échecs", failed),
            kv_line("👥", "Total", len(targets)),
        ]),
        kind,
    )
    try:
        await status.edit(embed=final, view=None)
    except discord.HTTPException:
        await ctx.send(embed=final)


# =============================================================================
#  🎉 Giveaway : +giveaway (panneau > durée en jours > lot > bouton Participer)
# =============================================================================
def giveaway_embed(g: dict) -> discord.Embed:
    """Carte giveaway : lot mis en avant, infos séparées et condition visible en bas."""
    end = int(g["end"])
    prize = str(g.get("prize") or "Lot non renseigné").strip()
    participants = len(g.get("participants", []))

    embed = discord.Embed(
        title="🎉  GIVEAWAY",
        description=(
            "## 🎁 LOT À GAGNER\n"
            f"# {prize[:200]}\n"
            "\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "✨ **Tente ta chance et participe dès maintenant !**"
        ),
        color=0xF1C40F if not g.get("ended") else 0x2B2D31,
    )

    if g.get("ended"):
        winner = f"<@{g['winner']}>" if g.get("winner") else "Aucun participant"
        embed.description = (
            "## 🎁 LOT QUI ÉTAIT À GAGNER\n"
            f"# {prize[:200]}\n"
            "\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🏆 **Gagnant :** {winner}"
        )
        embed.add_field(
            name="👥 Participants",
            value=f"**{participants}** personne(s)",
            inline=True,
        )
        embed.add_field(
            name="📌 Organisé par",
            value=f"<@{g['host']}>",
            inline=True,
        )
        embed.set_footer(text="Giveaway terminé • Merci à tous les participants !")
        return embed

    embed.add_field(
        name="⏳ FIN DU GIVEAWAY",
        value=f"<t:{end}:R>\n<t:{end}:F>",
        inline=True,
    )
    embed.add_field(
        name="👥 PARTICIPANTS",
        value=f"**{participants}**",
        inline=True,
    )
    embed.add_field(
        name="👑 ORGANISÉ PAR",
        value=f"<@{g['host']}>",
        inline=True,
    )

    condition = str(g.get("condition") or "").strip()
    if condition:
        embed.add_field(
            name="📌 CONDITION DE PARTICIPATION",
            value=f"> ⚠️ **À RESPECTER POUR VALIDER TA PARTICIPATION**\n> {condition[:900]}",
            inline=False,
        )
    else:
        embed.add_field(
            name="📌 CONDITION",
            value="> Aucune condition particulière : tout le monde peut participer !",
            inline=False,
        )

    embed.set_footer(text="Clique sur le bouton « Participer » pour tenter ta chance 🍀")
    return embed


class GiveawayJoinView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Participer", emoji="🎉", style=discord.ButtonStyle.success, custom_id="giveaway:join")
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
        g = giveaways.get(str(interaction.message.id))
        if g is None or g.get("ended"):
            return await tell(interaction, "Ce giveaway est terminé.")
        uid = interaction.user.id
        if uid in g["participants"]:
            g["participants"].remove(uid)
            text, kind = "Tu ne participes plus au giveaway.", "warn"
        else:
            g["participants"].append(uid)
            text, kind = "Tu participes au giveaway, bonne chance ! 🍀", "ok"
        save_data()
        await interaction.response.edit_message(embed=giveaway_embed(g))
        await interaction.followup.send(embed=make_embed(f"{'✅' if kind == 'ok' else '⚠️'} {text}", kind=kind), ephemeral=True)


class PrizeModal(discord.ui.Modal, title="Créer le giveaway"):
    prize = discord.ui.TextInput(label="Lot à gagner", placeholder="Ex : Nitro 1 mois", max_length=200)
    condition = discord.ui.TextInput(
        label="Condition (facultatif)",
        placeholder="Ex : Être membre du serveur X, avoir le rôle Y...",
        required=False,
        max_length=300,
        style=discord.TextStyle.paragraph,
    )

    def __init__(self, days: int, panel_message):
        super().__init__()
        self.days = days
        self.panel_message = panel_message

    async def on_submit(self, interaction: discord.Interaction):
        g = {
            "channel": interaction.channel.id,
            "prize": str(self.prize),
            "condition": str(self.condition).strip(),
            "host": interaction.user.id,
            "end": datetime.now().timestamp() + self.days * 86400,
            "participants": [],
            "ended": False,
            "winner": None,
        }
        message = await interaction.channel.send(embed=giveaway_embed(g), view=GiveawayJoinView())
        giveaways[str(message.id)] = g
        save_data()
        try:
            await self.panel_message.delete()
        except discord.HTTPException:
            pass
        await interaction.response.send_message(
            embed=make_embed("✅ Giveaway lancé", f"Durée : **{self.days} jour(s)**\n{message.jump_url}", "ok"), ephemeral=True
        )


class DurationSelect(discord.ui.Select):
    def __init__(self, author_id: int):
        self.author_id = author_id
        options = [
            discord.SelectOption(label=f"{d} jour{'s' if d > 1 else ''}", value=str(d), emoji="⏳")
            for d in DURATION_CHOICES
        ]
        super().__init__(placeholder="⏳ Choisis la durée (en jours)", options=options)

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.author_id:
            return await tell(interaction, "Ce panneau n'est pas à toi.")
        await interaction.response.send_modal(PrizeModal(int(self.values[0]), interaction.message))


class GiveawayPanel(discord.ui.View):
    def __init__(self, author_id: int):
        super().__init__(timeout=300)
        self.add_item(DurationSelect(author_id))


async def announce_winner(g: dict, channel, message) -> None:
    """Attribue le rôle gagnant configuré, puis annonce le résultat."""
    guild = channel.guild
    role_id = data.get("giveaway_winner_roles", {}).get(str(guild.id))
    if role_id:
        role = guild.get_role(int(role_id))
        if role is None:
            try:
                role = await guild.fetch_role(int(role_id))
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                role = None
        if role is not None:
            try:
                winner_member = guild.get_member(int(g["winner"])) or await guild.fetch_member(int(g["winner"]))
                if role not in winner_member.roles:
                    await winner_member.add_roles(role, reason="Gagnant d'un giveaway")
            except discord.Forbidden:
                await channel.send(embed=make_embed(
                    "⚠️ Rôle gagnant non attribué",
                    "Je n'ai pas la permission d'attribuer le rôle configuré. Vérifie que mon rôle est au-dessus du rôle gagnant.",
                    "warn",
                ))
            except (discord.NotFound, discord.HTTPException):
                await channel.send(embed=make_embed(
                    "⚠️ Rôle gagnant non attribué",
                    "Je n'ai pas pu retrouver le gagnant ou attribuer son rôle.",
                    "warn",
                ))
        else:
            await channel.send(embed=make_embed(
                "⚠️ Rôle gagnant introuvable",
                "Le rôle configuré avec +gagantrole n'existe plus. Configure-le à nouveau.",
                "warn",
            ))

    await channel.send(
        content=f"<@{g['winner']}>",
        embed=make_embed("🎉 Félicitations !", f"<@{g['winner']}> a gagné **{g['prize']}** !\nOuvre un ticket **Gagnant** pour récupérer ton lot.", "gold"),
        reference=message,
        allowed_mentions=discord.AllowedMentions(users=True),
    )
    try:
        user = await bot.fetch_user(g["winner"])
        await user.send(
            embed=make_embed(
                "🎉 Tu as gagné !",
                f"Félicitations, tu as gagné **{g['prize']}** sur **{channel.guild.name}** !\n"
                f"Ouvre un ticket **Gagnant** pour récupérer ton lot : {message.jump_url if message else channel.mention}",
                "gold",
            )
        )
    except discord.HTTPException:
        await channel.send(embed=make_embed("⚠️ MP impossible", f"Je n'ai pas pu envoyer de message privé à <@{g['winner']}> (MP fermés).", "warn"))


async def end_giveaway(message_id: str) -> None:
    g = giveaways.get(message_id)
    if g is None or g.get("ended"):
        return
    channel = bot.get_channel(g["channel"])
    if channel is None:
        try:
            channel = await bot.fetch_channel(g["channel"])
        except discord.HTTPException:
            return
    try:
        message = await channel.fetch_message(int(message_id))
    except discord.NotFound:
        message = None

    g["ended"] = True
    g["winner"] = random.choice(g["participants"]) if g["participants"] else None
    save_data()

    if message is not None:
        await message.edit(embed=giveaway_embed(g), view=None)
    if g["winner"] is None:
        return await channel.send(
            embed=make_embed("😕 Giveaway terminé", f"Personne n'a participé au giveaway **{g['prize']}**.", "warn"),
            reference=message,
        )
    await announce_winner(g, channel, message)


@tasks.loop(seconds=30)
async def giveaway_loop():
    now = datetime.now().timestamp()
    for message_id, g in list(giveaways.items()):
        if not g.get("ended") and now >= g["end"]:
            try:
                await end_giveaway(message_id)
            except Exception as e:
                print(f"⚠️ Erreur en terminant le giveaway {message_id} : {e}")


@giveaway_loop.before_loop
async def before_giveaway_loop():
    await bot.wait_until_ready()


@bot.command(name="gagantrole")
@commands.has_permissions(administrator=True)
async def gagantrole_cmd(ctx: commands.Context, role: discord.Role):
    """+gagantrole @role : définit le rôle automatiquement attribué aux gagnants."""
    data.setdefault("giveaway_winner_roles", {})[str(ctx.guild.id)] = role.id
    save_data()
    await ok(
        ctx,
        "Rôle des gagnants configuré",
        f"Le rôle {role.mention} sera automatiquement attribué aux gagnants des prochains giveaways et des rerolls.",
    )


@bot.command(name="giveaway", aliases=["gw"])
@giveaway_access()
async def giveaway_cmd(ctx: commands.Context):
    """+giveaway"""
    embed = make_embed(
        "🎉 Nouveau giveaway",
        "**1️⃣** Choisis la **durée en jours** dans le menu ci-dessous.\n"
        "**2️⃣** Écris le **lot** et, si tu veux, une **condition** dans la fenêtre qui s'ouvre.\n\n"
        "Le giveaway sera posté dans ce salon.",
        "gold",
    )
    await ctx.send(embed=embed, view=GiveawayPanel(ctx.author.id))


def my_giveaway(ctx: commands.Context, message_id: int):
    g = giveaways.get(str(message_id))
    if g is None or ctx.guild.get_channel(g["channel"]) is None:
        return None
    return g


def latest_giveaway(ctx: commands.Context, ended: bool):
    """ID (int) du dernier giveaway de ce serveur, en cours (ended=False) ou terminé (ended=True)."""
    keys = [
        k for k, g in giveaways.items()
        if ctx.guild.get_channel(g["channel"]) is not None and bool(g.get("ended")) == ended
    ]
    return int(keys[-1]) if keys else None


@bot.command(name="gend")
@giveaway_access()
async def giveaway_end_cmd(ctx: commands.Context, message_id: int = None):
    """+gend [id du message] : termine un giveaway tout de suite (le dernier par défaut)."""
    if message_id is None:
        message_id = latest_giveaway(ctx, ended=False)
        if message_id is None:
            return await fail(ctx, "Aucun giveaway **en cours** sur ce serveur.")
    g = my_giveaway(ctx, message_id)
    if g is None or g.get("ended"):
        return await fail(ctx, "Aucun giveaway **en cours** avec cet ID de message sur ce serveur.")
    await end_giveaway(str(message_id))


@bot.command(name="reroll")
@giveaway_access()
async def giveaway_reroll_cmd(ctx: commands.Context, message_id: int = None):
    """+reroll [id du message] : nouveau gagnant (le dernier giveaway terminé par défaut)."""
    if message_id is None:
        message_id = latest_giveaway(ctx, ended=True)
        if message_id is None:
            return await fail(ctx, f"Aucun giveaway **terminé** sur ce serveur. Utilise `{PREFIX}gend` pour en terminer un.")
    g = my_giveaway(ctx, message_id)
    if g is None:
        return await fail(ctx, "Aucun giveaway trouvé avec cet ID de message sur ce serveur.")
    if not g.get("ended"):
        return await fail(ctx, f"Ce giveaway n'est pas terminé. Utilise `{PREFIX}gend {message_id}` d'abord.")

    old_winners = g.setdefault("old_winners", [])
    if g.get("winner"):
        old_winners.append(g["winner"])
    pool = [uid for uid in g["participants"] if uid not in old_winners]
    if not pool:
        if g.get("winner"):
            old_winners.remove(g["winner"])
        return await fail(ctx, "Il n'y a plus personne à tirer au sort (tous les participants ont déjà gagné).")

    g["winner"] = random.choice(pool)
    save_data()
    channel = bot.get_channel(g["channel"]) or ctx.channel
    try:
        message = await channel.fetch_message(message_id)
        await message.edit(embed=giveaway_embed(g))
    except discord.HTTPException:
        message = None
    await announce_winner(g, channel, message)


# =============================================================================
#  🚨 Anti-raid (réglages propres à chaque serveur, modifiables avec +antiraid)
# =============================================================================
ANTIRAID_DEFAULTS = {
    "enabled": False,
    "log_channel": 0,        # salon où le bot signale ce qu'il fait (0 = aucun)
    "join_limit": 5,         # nombre d'arrivées...
    "join_seconds": 10,      # ...en ce nombre de secondes = raid
    "raid_minutes": 10,      # durée du mode raid après détection
    "min_account_days": 0,   # expulse les comptes plus récents que X jours (0 = désactivé)
    "spam_messages": 6,      # nombre de messages...
    "spam_seconds": 5,       # ...en ce nombre de secondes = spam
    "mention_limit": 5,      # mentions dans un seul message = abus
    "timeout_minutes": 10,   # durée du timeout pour spam / mentions
}

raid_until = {}    # id_serveur -> fin du mode raid (timestamp)
recent_joins = {}  # id_serveur -> deque[(timestamp, membre)]
spam_tracker = {}  # (id_serveur, id_membre) -> deque[(timestamp, message)]
duplicate_tracker = {}  # (id_serveur, id_membre, contenu) -> deque[(timestamp, message)]


def ar(guild_id: int) -> dict:
    cfg = data["antiraid"].setdefault(str(guild_id), {})
    for key, value in ANTIRAID_DEFAULTS.items():
        cfg.setdefault(key, value)
    return cfg


async def raid_log(guild: discord.Guild, text: str) -> None:
    print(f"[anti-raid] {guild.name} : {text}")
    channel_id = ar(guild.id)["log_channel"]
    channel = guild.get_channel(channel_id) if channel_id else None
    if channel is not None:
        try:
            owner_ping = guild.owner.mention if guild.owner else ""
            await channel.send(
                content=owner_ping or None,
                embed=make_embed("🚨 Anti-raid", text, "error"),
                allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
            )
        except discord.HTTPException:
            pass


async def safe_kick(member: discord.Member, reason: str) -> bool:
    try:
        await member.kick(reason=reason)
        return True
    except discord.HTTPException:
        return False


@bot.listen("on_member_remove")
async def rolesaver_on_leave(member: discord.Member):
    """Actualise les rôles au départ pour conserver les changements récents."""
    saved = data.get("role_saver", {}).get(str(member.guild.id), {}).get(str(member.id))
    if saved is not None:
        role_ids = [r.id for r in member.roles if r != member.guild.default_role and not r.managed]
        data["role_saver"][str(member.guild.id)][str(member.id)] = role_ids
        save_data()


@bot.listen("on_member_join")
async def rolesaver_on_join(member: discord.Member):
    saved = data.get("role_saver", {}).get(str(member.guild.id), {}).get(str(member.id))
    if not saved:
        return
    roles = [member.guild.get_role(role_id) for role_id in saved]
    roles = [r for r in roles if r is not None and not r.managed and r < member.guild.me.top_role]
    if roles:
        try:
            await member.add_roles(*roles, reason="Restauration automatique des rôles sauvegardés")
        except discord.HTTPException as exc:
            print(f"[rolesaver] Échec pour {member.id} dans {member.guild.id}: {exc}")


@bot.listen("on_member_join")
async def welcome_on_join(member: discord.Member):
    if member.bot:
        return
    guild = member.guild
    guild_key = str(guild.id)

    # Attribution automatique du rôle, uniquement si l'option est activée.
    role_id = data.get("welcome_roles", {}).get(guild_key)
    role_enabled = data.get("welcome_role_enabled", {}).get(guild_key, False)
    if role_enabled and role_id:
        role = guild.get_role(role_id)
        if role is not None:
            try:
                await member.add_roles(role, reason="Rôle de bienvenue automatique")
            except discord.HTTPException:
                print(f"[bienvenue] Impossible d'attribuer le rôle {role_id} à {member.id} dans {guild.id}")

    # Carte de bienvenue dans le salon choisi par l'administrateur.
    channel_id = data.get("welcome_channels", {}).get(guild_key)
    channel = guild.get_channel(channel_id) if channel_id else None
    if not isinstance(channel, discord.TextChannel):
        return

    created = int(member.created_at.timestamp())
    joined_at = member.joined_at or discord.utils.utcnow()
    joined = int(joined_at.timestamp())
    embed = discord.Embed(
        title="👋 Bienvenue !",
        description=(
            f"Bienvenue {member.mention} !\nNous sommes maintenant **{guild.member_count}** membres.\n\n"
            + kv_line("📅", "Compte créé", f"<t:{created}:D> (<t:{created}:R>)") + "\n"
            + kv_line("🚪", "Arrivée", f"<t:{joined}:D> (<t:{joined}:R>)") + "\n"
            + subtext(f"ID membre : {member.id}")
        ),
        color=get_embed_color(),
    )
    embed.set_thumbnail(url=member.display_avatar.url)
    try:
        await channel.send(content=member.mention, embed=embed)
    except discord.HTTPException:
        pass


@bot.listen("on_member_join")
async def antiraid_on_join(member: discord.Member):
    if member.bot:
        return
    guild = member.guild
    cfg = ar(guild.id)
    now = datetime.now().timestamp()

    # 1) Mode raid actif (automatique ou manuel) : tout nouveau est expulsé
    if now < raid_until.get(guild.id, 0):
        if await safe_kick(member, "Anti-raid : mode raid actif"):
            await raid_log(guild, f"🛡️ Mode raid : **{member}** (`{member.id}`) expulsé.")
        return

    if not cfg["enabled"]:
        return

    # 2) Compte trop récent
    min_days = cfg["min_account_days"]
    if min_days > 0:
        age_days = (discord.utils.utcnow() - member.created_at).days
        if age_days < min_days:
            if await safe_kick(member, f"Anti-raid : compte de moins de {min_days} jour(s)"):
                await raid_log(guild, f"🛡️ **{member}** (`{member.id}`) expulsé : compte créé il y a {age_days} jour(s) (minimum {min_days}).")
            return

    # 3) Arrivées en rafale
    joins = recent_joins.setdefault(guild.id, deque())
    joins.append((now, member))
    while joins and now - joins[0][0] > cfg["join_seconds"]:
        joins.popleft()

    if len(joins) >= cfg["join_limit"]:
        victims = [m for _, m in joins]
        joins.clear()
        raid_until[guild.id] = now + cfg["raid_minutes"] * 60
        kicked = 0
        for m in victims:
            if await safe_kick(m, "Anti-raid : arrivées en masse"):
                kicked += 1
        await raid_log(
            guild,
            f"**RAID détecté** : {len(victims)} arrivées en {cfg['join_seconds']} s.\n"
            f"{kicked} membre(s) expulsé(s). Mode raid actif pendant {cfg['raid_minutes']} min "
            f"(les nouveaux sont expulsés).",
        )


async def punish(message: discord.Message, member: discord.Member, why: str, to_delete=None, minutes: int = None):
    minutes = minutes if minutes is not None else ar(message.guild.id)["timeout_minutes"]
    for m in (to_delete or [message]):
        try:
            await m.delete()
        except discord.HTTPException:
            pass
    try:
        await member.timeout(timedelta(minutes=minutes), reason=f"Anti-raid : {why}")
        result = f"mis en timeout pendant {minutes} min"
    except discord.HTTPException:
        result = "n'a pas pu être mis en timeout (permissions du bot)"
    await message.channel.send(
        embed=make_embed("🛡️ Anti-raid", f"{member.mention} {result}.\n**Raison :** {why}", "error"),
        delete_after=10,
    )
    await raid_log(message.guild, f"**{member}** (`{member.id}`) {result} : {why} (dans {message.channel.mention}).")


@bot.listen("on_message")
async def antiraid_on_message(message: discord.Message):
    if message.guild is None or message.author.bot:
        return
    cfg = ar(message.guild.id)
    if not cfg["enabled"]:
        return
    member = message.author
    perms = member.guild_permissions
    if perms.administrator or perms.manage_messages:
        return
    now = datetime.now().timestamp()

    # Quatre images jointes dans un seul message : timeout de 10 heures.
    image_attachments = [
        a for a in message.attachments
        if (a.content_type and a.content_type.startswith("image/"))
        or a.filename.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"))
    ]
    if len(image_attachments) >= 4:
        return await punish(
            message, member, f"envoi de {len(image_attachments)} images dans un seul message",
            minutes=600,
        )

    # Cinq messages identiques ou plus en 10 secondes : timeout d'une heure.
    normalized = message.content.strip().casefold()
    if normalized:
        key = (message.guild.id, member.id, normalized)
        duplicates = duplicate_tracker.setdefault(key, deque())
        duplicates.append((now, message))
        while duplicates and now - duplicates[0][0] > 10:
            duplicates.popleft()
        if len(duplicates) >= 5:
            repeated = [m for _, m in duplicates]
            duplicates.clear()
            return await punish(
                message, member, "envoi du même message 5 fois ou plus en 10 secondes",
                to_delete=repeated, minutes=60,
            )

    # Mentions en masse
    mentioned = {u.id for u in message.mentions} | {r.id for r in message.role_mentions}
    if len(mentioned) >= cfg["mention_limit"]:
        return await punish(message, member, f"{len(mentioned)} mentions dans un seul message")

    # Spam général (réglage existant)
    queue = spam_tracker.setdefault((message.guild.id, member.id), deque())
    queue.append((now, message))
    while queue and now - queue[0][0] > cfg["spam_seconds"]:
        queue.popleft()
    if len(queue) >= cfg["spam_messages"]:
        recent = [m for _, m in queue]
        queue.clear()
        await punish(message, member, f"spam ({len(recent)} messages en {cfg['spam_seconds']} s)", to_delete=recent)


async def alert_suspicious_action(guild: discord.Guild, action, label: str):
    """Signale les actions destructrices faites par un autre compte que le bot/propriétaire."""
    if not ar(guild.id)["enabled"]:
        return
    await asyncio.sleep(1.5)  # laisse Discord écrire l'entrée dans le journal d'audit
    try:
        async for entry in guild.audit_logs(limit=6, action=action):
            executor = entry.user
            if executor is None or executor.id == bot.user.id:
                return
            if guild.owner_id and executor.id == guild.owner_id:
                return
            age = (discord.utils.utcnow() - entry.created_at).total_seconds()
            if age > 12:
                return
            await raid_log(
                guild,
                f"⚠️ **Action potentiellement malveillante détectée : {label}**\n"
                f"Compte : {executor.mention} (`{executor.id}`)\n"
                f"Action : {label}. Vérifie immédiatement les journaux d'audit Discord.",
            )
            return
    except (discord.Forbidden, discord.HTTPException, AttributeError):
        await raid_log(guild, f"⚠️ {label} détecté, mais je n'ai pas pu lire les journaux d'audit. Vérifie mes permissions.")


@bot.listen("on_guild_channel_delete")
async def antiraid_channel_delete(channel: discord.abc.GuildChannel):
    await alert_suspicious_action(channel.guild, discord.AuditLogAction.channel_delete, "suppression d'un salon")


@bot.listen("on_guild_role_delete")
async def antiraid_role_delete(role: discord.Role):
    await alert_suspicious_action(role.guild, discord.AuditLogAction.role_delete, "suppression d'un rôle")


@bot.listen("on_member_ban")
async def antiraid_member_ban(guild: discord.Guild, user: discord.User):
    await alert_suspicious_action(guild, discord.AuditLogAction.ban, f"bannissement de {user}")


@bot.listen("on_member_ban")
async def record_external_ban(guild: discord.Guild, user: discord.User):
    """Enregistre aussi les bans faits depuis le client Discord ou un autre bot."""
    await asyncio.sleep(1)
    reason, moderator = "Bannissement effectué hors commande du bot", "Inconnu"
    try:
        async for entry in guild.audit_logs(limit=8, action=discord.AuditLogAction.ban):
            if entry.target and entry.target.id == user.id and (discord.utils.utcnow() - entry.created_at).total_seconds() < 30:
                reason = entry.reason or reason
                moderator = f"{entry.user} ({entry.user.id})" if entry.user else moderator
                break
    except (discord.Forbidden, discord.HTTPException):
        pass
    existing = data.get("sanctions", {}).get(str(guild.id), {}).get(str(user.id), [])
    if not any(x.get("action") == "🔨 Bannissement" and datetime.now().timestamp() - x.get("timestamp", 0) < 15 for x in existing):
        add_sanction(guild.id, user.id, "🔨 Bannissement", reason, moderator)


@bot.listen("on_member_unban")
async def record_external_unban(guild: discord.Guild, user: discord.User):
    existing = data.get("sanctions", {}).get(str(guild.id), {}).get(str(user.id), [])
    if not any(x.get("action") == "🔓 Débannissement" and datetime.now().timestamp() - x.get("timestamp", 0) < 15 for x in existing):
        add_sanction(guild.id, user.id, "🔓 Débannissement", "Débannissement effectué hors commande du bot", "Inconnu")


async def refresh_antiraid_presence():
    """La présence Discord est globale : ON si au moins un serveur l'a activé."""
    enabled_anywhere = any(
        bool(data.get("antiraid", {}).get(str(guild.id), {}).get("enabled", False))
        for guild in bot.guilds
    )
    label = "🛡️ Anti-raid ON" if enabled_anywhere else "⛔ Anti-raid OFF"
    await bot.change_presence(activity=discord.Game(name=label))


@bot.command(name="creeradmin", aliases=["adminrole", "roleadmin"])
@commands.guild_only()
async def creeradmin_cmd(ctx: commands.Context):
    """Crée ou remet en place le rôle Administrateur au plus haut niveau gérable par le bot."""
    guild = ctx.guild
    if ctx.author.id != guild.owner_id:
        return await fail(ctx, "Seul le propriétaire du serveur peut créer ce rôle, car il donne tous les pouvoirs d'administration.", "Accès refusé")

    bot_member = guild.me
    if bot_member is None or not bot_member.guild_permissions.manage_roles:
        return await fail(ctx, "Il me manque la permission **Gérer les rôles**.")
    if bot_member.top_role.position <= 1:
        return await fail(ctx, "Mon rôle est trop bas dans la hiérarchie. Place mon rôle au-dessus des rôles que je dois gérer, puis réessaie.")

    role_name = "👑 Administrateur"
    role = discord.utils.get(guild.roles, name=role_name)
    try:
        if role is None:
            role = await guild.create_role(
                name=role_name,
                permissions=discord.Permissions(administrator=True),
                colour=discord.Colour.gold(),
                hoist=True,
                mentionable=False,
                reason=f"Rôle Administrateur créé à la demande du propriétaire {ctx.author}",
            )
        else:
            await role.edit(
                permissions=discord.Permissions(administrator=True),
                colour=discord.Colour.gold(),
                hoist=True,
                reason=f"Mise à jour du rôle Administrateur à la demande du propriétaire {ctx.author}",
            )
        await role.edit(
            position=bot_member.top_role.position - 1,
            reason="Placement au plus haut niveau autorisé par la hiérarchie du bot",
        )
    except discord.Forbidden:
        return await fail(ctx, "Discord m'empêche de créer ou déplacer ce rôle. Vérifie que ma permission **Gérer les rôles** est active et que mon rôle est assez haut.")
    except discord.HTTPException as exc:
        return await fail(ctx, f"Discord a refusé la modification du rôle : {exc}")

    await ok(ctx, "Rôle Administrateur prêt", f"Le rôle {role.mention} possède la permission **Administrateur** et a été placé au plus haut niveau que je peux gérer.\n\n⚠️ Il reste sous le rôle le plus élevé du bot : Discord interdit à un bot de dépasser son propre rôle.")


@bot.group(name="antiraid", invoke_without_command=True)
@commands.has_permissions(administrator=True)
async def antiraid_group(ctx: commands.Context):
    """+antiraid : état et réglages."""
    c = ar(ctx.guild.id)
    log = f"<#{c['log_channel']}>" if c["log_channel"] else "aucun"
    min_age = f"{c['min_account_days']} jour(s)" if c["min_account_days"] > 0 else "désactivé"
    raid_active = datetime.now().timestamp() < raid_until.get(ctx.guild.id, 0)
    embed = make_embed(
        "🛡️ Anti-raid",
        f"**État :** {'✅ activé' if c['enabled'] else '❌ désactivé'}\n"
        f"**Mode raid :** {'🚨 ACTIF' if raid_active else '😴 inactif'}",
        "ok" if c["enabled"] else "dark",
    )
    embed.add_field(name="👥 Arrivées en masse", value=f"**{c['join_limit']}** en **{c['join_seconds']}** s\n(mode raid {c['raid_minutes']} min)")
    embed.add_field(name="🕒 Âge minimum du compte", value=min_age)
    embed.add_field(name="💬 Spam", value=f"**{c['spam_messages']}** messages en **{c['spam_seconds']}** s")
    embed.add_field(name="📣 Mentions max / message", value=str(c["mention_limit"]))
    embed.add_field(name="🔇 Timeout", value=f"{c['timeout_minutes']} min")
    embed.add_field(name="📜 Salon de logs", value=log)
    embed.add_field(
        name="⚙️ Commandes",
        value=(
            f"`{PREFIX}antiraid on` / `off`\n"
            f"`{PREFIX}antiraid log #salon` (sans salon = désactiver)\n"
            f"`{PREFIX}antiraid joins <nombre> <secondes>`\n"
            f"`{PREFIX}antiraid age <jours>` (0 = désactivé)\n"
            f"`{PREFIX}antiraid spam <messages> <secondes>`\n"
            f"`{PREFIX}antiraid mentions <nombre>`\n"
            f"`{PREFIX}raidmode on [minutes]` / `off`"
        ),
        inline=False,
    )
    await ctx.send(embed=embed)


@antiraid_group.command(name="on")
@commands.has_permissions(administrator=True)
async def antiraid_on(ctx: commands.Context):
    ar(ctx.guild.id)["enabled"] = True
    save_data()
    await refresh_antiraid_presence()
    await ok(ctx, "Anti-raid activé", "Le serveur est protégé 🛡️")


@antiraid_group.command(name="off")
@commands.has_permissions(administrator=True)
async def antiraid_off(ctx: commands.Context):
    ar(ctx.guild.id)["enabled"] = False
    save_data()
    await refresh_antiraid_presence()
    await ctx.send(embed=make_embed("⛔ Anti-raid désactivé", "Le serveur n'est plus protégé automatiquement.", "dark"))


@antiraid_group.command(name="log")
@commands.has_permissions(administrator=True)
async def antiraid_log(ctx: commands.Context, channel: discord.TextChannel = None):
    ar(ctx.guild.id)["log_channel"] = channel.id if channel else 0
    save_data()
    await ok(ctx, "Logs anti-raid", f"Les alertes seront envoyées dans {channel.mention}." if channel else "Logs désactivés.")


@antiraid_group.command(name="joins")
@commands.has_permissions(administrator=True)
async def antiraid_joins(ctx: commands.Context, nombre: int, secondes: int):
    if nombre < 2 or secondes < 1:
        return await fail(ctx, "Il faut au moins **2 arrivées** et **1 seconde**.")
    cfg = ar(ctx.guild.id)
    cfg["join_limit"], cfg["join_seconds"] = nombre, secondes
    save_data()
    await ok(ctx, "Réglage enregistré", f"Raid détecté à partir de **{nombre}** arrivées en **{secondes}** s.")


@antiraid_group.command(name="age")
@commands.has_permissions(administrator=True)
async def antiraid_age(ctx: commands.Context, jours: int):
    if jours < 0:
        return await fail(ctx, "Le nombre de jours doit être positif (0 = désactivé).")
    ar(ctx.guild.id)["min_account_days"] = jours
    save_data()
    await ok(ctx, "Réglage enregistré", f"Les comptes de moins de **{jours}** jour(s) seront expulsés." if jours else "Vérification de l'âge du compte désactivée.")


@antiraid_group.command(name="spam")
@commands.has_permissions(administrator=True)
async def antiraid_spam(ctx: commands.Context, messages: int, secondes: int):
    if messages < 2 or secondes < 1:
        return await fail(ctx, "Il faut au moins **2 messages** et **1 seconde**.")
    cfg = ar(ctx.guild.id)
    cfg["spam_messages"], cfg["spam_seconds"] = messages, secondes
    save_data()
    await ok(ctx, "Réglage enregistré", f"Spam détecté à partir de **{messages}** messages en **{secondes}** s.")


@antiraid_group.command(name="mentions")
@commands.has_permissions(administrator=True)
async def antiraid_mentions(ctx: commands.Context, nombre: int):
    if nombre < 2:
        return await fail(ctx, "Il faut au moins **2 mentions**.")
    ar(ctx.guild.id)["mention_limit"] = nombre
    save_data()
    await ok(ctx, "Réglage enregistré", f"Abus détecté à partir de **{nombre}** mentions dans un message.")


@bot.command(name="raidmode")
@commands.has_permissions(administrator=True)
async def raidmode_cmd(ctx: commands.Context, etat: str, minutes: int = 30):
    """+raidmode on [minutes] / off"""
    if etat.lower() in ("on", "oui"):
        if minutes < 1:
            return await fail(ctx, "La durée doit être d'au moins **1 minute**.")
        raid_until[ctx.guild.id] = datetime.now().timestamp() + minutes * 60
        await ctx.send(embed=make_embed("🚨 Mode raid activé", f"Pendant **{minutes} min**, tous les nouveaux membres sont **expulsés**.\nPour arrêter : `{PREFIX}raidmode off`", "error"))
    elif etat.lower() in ("off", "non"):
        raid_until[ctx.guild.id] = 0
        await ok(ctx, "Mode raid désactivé", "Les nouveaux membres peuvent de nouveau rejoindre.")
    else:
        await fail(ctx, f"Utilisation : `{PREFIX}raidmode on [minutes]` ou `{PREFIX}raidmode off`.")


@bot.command(name="listeserveurs", aliases=["serveursbot"])
@commands.has_permissions(administrator=True)
async def listeserveurs_cmd(ctx: commands.Context):
    """Affiche les serveurs Discord auxquels le bot est connecté."""
    guilds = sorted(bot.guilds, key=lambda guild: guild.name.casefold())
    if not guilds:
        return await ctx.send(embed=make_embed("🌐 Serveurs du bot", "Le bot n'est actuellement connecté à aucun serveur.", "warn"))

    # Découpe la liste pour respecter la limite de caractères des embeds Discord.
    lines = [f"**{index}. {discord.utils.escape_markdown(guild.name)}**\n`ID : {guild.id}` • {guild.member_count or '?'} membres"
             for index, guild in enumerate(guilds, start=1)]
    pages = []
    current = []
    current_length = 0
    for line in lines:
        if current and current_length + len(line) + 1 > 3800:
            pages.append(current)
            current = []
            current_length = 0
        current.append(line)
        current_length += len(line) + 1
    if current:
        pages.append(current)

    for page_number, page_lines in enumerate(pages, start=1):
        embed = make_embed(
            f"🌐 Serveurs de hpbot ({len(guilds)})",
            "\n\n".join(page_lines),
            "info",
        )
        embed.set_footer(text=f"Page {page_number}/{len(pages)} • Commande réservée aux administrateurs")
        await ctx.send(embed=embed)


# =============================================================================
#  🎨 Palette de couleurs des embeds
# =============================================================================
class EmbedColorModal(discord.ui.Modal, title="Choisir la couleur des embeds"):
    hex_color = discord.ui.TextInput(
        label="Code HEX de la couleur",
        placeholder="#5865F2",
        default=f"#{get_embed_color():06X}",
        min_length=6,
        max_length=7,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.guild is None or not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "❌ Cette fonction est réservée aux administrateurs du serveur.", ephemeral=True
            )

        raw = str(self.hex_color.value).strip().removeprefix("#")
        if len(raw) != 6 or any(char not in "0123456789abcdefABCDEF" for char in raw):
            return await interaction.response.send_message(
                "❌ Code invalide. Entre une couleur au format `#RRGGBB`, par exemple `#00FF55`.",
                ephemeral=True,
            )

        selected = int(raw, 16)
        data["embed_color"] = selected
        save_data()

        preview = discord.Embed(
            title="🎨 Couleur mise à jour !",
            description=(
                f"La nouvelle couleur des embeds est **#{selected:06X}**.\n"
                "Elle sera utilisée par les prochains messages avec embed du bot."
            ),
            color=selected,
        )
        preview.set_footer(text="Couleur sauvegardée automatiquement")
        await interaction.response.send_message(embed=preview, ephemeral=True)


class EmbedColorView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)
        self.add_item(discord.ui.Button(
            label="Ouvrir la palette de couleurs",
            emoji="🎨",
            style=discord.ButtonStyle.link,
            url="https://htmlcolorcodes.com/color-picker/",
        ))

    @discord.ui.button(
        label="Valider ma couleur",
        emoji="✅",
        style=discord.ButtonStyle.success,
    )
    async def enter_color(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None or not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "❌ Cette fonction est réservée aux administrateurs.", ephemeral=True
            )
        await interaction.response.send_modal(EmbedColorModal())

    @discord.ui.button(label="Transparent", emoji="🫧", style=discord.ButtonStyle.secondary)
    async def glass_color(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None or not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "❌ Cette fonction est réservée aux administrateurs.", ephemeral=True
            )
        data["embed_color"] = GLASS
        save_data()
        await interaction.response.send_message(
            embed=make_embed("🫧 Mode transparent activé", "Les prochaines bulles du bot se fondent dans le fond de Discord."),
            ephemeral=True,
        )


@bot.command(name="couleur")
@commands.has_permissions(administrator=True)
async def couleur_cmd(ctx: commands.Context):
    """+couleur : ouvre la palette et permet d'appliquer une couleur HEX (administrateurs)."""
    current = get_embed_color()
    color_text = f"`#{current:06X}`" + (" (transparent)" if current == GLASS else "")
    embed = discord.Embed(
        description=(
            "### 🎨 Couleur des bulles\n"
            "Par défaut le bot est en **mode transparent** : la barre de couleur se fond dans le fond de Discord.\n\n"
            "**Choisir une couleur personnalisée**\n"
            "1. Clique sur **Ouvrir la palette de couleurs**.\n"
            "2. Choisis ta couleur et copie le code HEX (exemple : `#00FF55`).\n"
            "3. Clique sur **Valider ma couleur** et colle le code.\n\n"
            + kv_line("🎨", "Couleur actuelle", color_text) + "\n"
            + subtext("Réservé aux administrateurs · appliqué aux prochains messages")
        ),
        color=current,
    )
    await ctx.send(embed=embed, view=EmbedColorView())


# =============================================================================
#  📖 Aide
# =============================================================================
def build_help_pages(p: str) -> list:
    """(clé, emoji, titre, résumé, contenu) — dans l'ordre d'affichage."""
    return [
        ("annonces", "📢", "Annonces & messages", "Annonces, rappels et messages", (
            f"`{p}annonce <@role ou id du rôle> 20:00 [texte]` ➜ annonce + heure limite pour réagir\n"
            f"`{p}rappel` ➜ ping un par un ceux qui n'ont pas réagi\n"
            f"`{p}message <texte>` ➜ le bot envoie ton message à ta place (images acceptées)"
        )),
        ("moderation", "🛡️", "Modération", "Ban, timeout, casier, clear, lock", (
            f"`{p}lock [#salon]` / `{p}unlock [#salon]`\n"
            f"`{p}clear <nombre>`\n"
            f"`{p}ban <id ou @membre> [raison]` / `{p}unban <id|all>`\n"
            f"`{p}casier <id>` • `{p}baninfo <id>`\n"
            f"`{p}rolesaver <id>` / `{p}removerolesaver <id>`\n"
            f"`{p}to <@membre ou id> <minutes> [raison]` / `{p}unto <@membre>`"
        )),
        ("giveaways", "🎉", "Giveaways", "Créer, terminer, relancer un tirage", (
            f"`{p}giveaway` ➜ ouvre le panneau (durée en jours + lot)\n"
            f"`{p}gagantrole @role` ➜ rôle attribué automatiquement aux gagnants (admin)\n"
            f"`{p}gend` ➜ terminer maintenant le dernier giveaway\n"
            f"`{p}reroll` ➜ nouveau gagnant pour le dernier giveaway terminé"
        )),
        ("tickets", "🎫", "Tickets", "Panneau de support et outils de ticket", (
            f"`{p}ticketpanel` ➜ poste le panneau (Achat, Ticket, Gagnant, Question, Recrutement)\n"
            f"`{p}staffrole add @role` / `remove @role` ➜ rôle qui voit les tickets\n"
            f"Dans un ticket : `{p}add @membre` • `{p}remove @membre` • `{p}rename <nom>` • `{p}close`"
        )),
        ("acces", "⚙️", "Configuration des accès", "Rôles autorisés, salons, bienvenue", (
            "**Rôles autorisés à utiliser les commandes**\n"
            f"`{p}moderationadd @role`  •  `{p}moderationremove @role` — Modération\n"
            f"`{p}giveawayadd @role`  •  `{p}giveawayremove @role` — Giveaways\n"
            f"`{p}annonceadd @role`  •  `{p}annonceremove @role` — Annonces\n"
            f"`{p}staffrole add @role`  •  `{p}staffrole remove @role` — Accès aux tickets\n\n"
            "**Salons**\n"
            f"`{p}salonlogsadd #salon` — définir le salon des logs\n"
            f"`{p}salonarriveconfig #salon` — définir le salon des cartes de bienvenue\n"
            f"`{p}listeserveurs` — afficher tous les serveurs où le bot est présent\n\n"
            "**Rôle automatique des nouveaux membres**\n"
            f"`{p}roledebienvenue @role` — choisir le rôle\n"
            f"`{p}rolebienvenueon` — activer l'attribution\n"
            f"`{p}rolebienvenueoff` — désactiver l'attribution\n\n"
            "-# Toutes les commandes de configuration ci-dessus sont réservées aux administrateurs."
        )),
        ("admin", "🔒", "Commandes réservées aux administrateurs", "Clear all, backup, panel, couleur…", (
            f"• `{p}clear all` — supprimer tous les messages du salon\n"
            f"• `{p}clearallsalon` — supprimer tous les salons\n"
            f"• `{p}salon <nombre> <message>` — créer plusieurs salons\n"
            f"• `{p}dmall <message>` — envoyer un message aux membres\n"
            f"• `{p}panel` — lien du panel web (toutes les actions depuis le navigateur)\n"
            f"• `{p}verifpanel` — poster le message d'autorisation pour les membres\n"
            f"• `{p}everyonejoin <lien du serveur>` — ajouter à un autre serveur les membres qui ont autorisé le bot\n"
            f"• `{p}backup <lien du serveur>` — copier rôles, salons et messages vers un autre serveur\n"
            f"• `{p}couleur` — choisir la couleur des embeds du bot (ou le mode transparent)\n"
            f"• `{p}creeradmin` — créer le rôle Administrateur au plus haut niveau possible (propriétaire uniquement)"
        )),
        ("antiraid", "🚨", "Anti-raid", "État, réglages et mode raid", (
            f"`{p}antiraid` ➜ état et réglages  •  `{p}raidmode on [minutes]` / `off`"
        )),
    ]


def help_embed(guild, pages: list, key: str) -> discord.Embed:
    p = PREFIX
    if key == "home":
        rows = "\n".join(f"{emoji} **{title}**\n-# {short}" for _k, emoji, title, short, _b in pages)
        embed = make_embed(description=(
            "### 📖 Centre d'aide\n"
            f"Préfixe **{p}** · tout se règle directement sur Discord.\n\n"
            f"{rows}\n\n"
            "-# Choisis une catégorie dans le menu ci-dessous ⬇️"
        ))
    else:
        _k, emoji, title, _short, body = next(x for x in pages if x[0] == key)
        embed = make_embed(f"{emoji} {title}", f"{body}\n\n-# Menu ci-dessous pour changer de catégorie · 🏠 Accueil pour revenir")
    if guild is not None and guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    return embed


class HelpView(discord.ui.View):
    """Aide interactive : un menu déroulant pour passer d'une catégorie à l'autre."""

    def __init__(self, author_id: int, guild):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.guild = guild
        self.message = None
        self.pages = build_help_pages(PREFIX)
        options = [discord.SelectOption(label="Accueil", value="home", emoji="🏠", description="Toutes les catégories")]
        options += [
            discord.SelectOption(label=title[:100], value=key, emoji=emoji, description=short[:100])
            for key, emoji, title, short, _body in self.pages
        ]
        self.select = discord.ui.Select(placeholder="📂 Choisis une catégorie…", options=options)
        self.select.callback = self.on_select
        self.add_item(self.select)

    async def on_select(self, interaction: discord.Interaction):
        if interaction.user.id != self.author_id:
            return await tell(interaction, f"Ce menu n'est pas pour toi. Tape `{PREFIX}help` pour avoir le tien.")
        await interaction.response.edit_message(embed=help_embed(self.guild, self.pages, self.select.values[0]), view=self)

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


@bot.command(name="help", aliases=["aide"])
async def help_cmd(ctx: commands.Context):
    view = HelpView(ctx.author.id, ctx.guild)
    view.message = await ctx.send(embed=help_embed(ctx.guild, view.pages, "home"), view=view)


# =============================================================================
#  Événements + gestion des erreurs
# =============================================================================
@bot.event
async def on_ready():
    print(f"✅ Connecté en tant que {bot.user} • {len(bot.guilds)} serveur(s) • préfixe : {PREFIX}")
    await refresh_antiraid_presence()


@bot.event
async def on_guild_join(guild: discord.Guild):
    channel = guild.system_channel
    if channel is None or not channel.permissions_for(guild.me).send_messages:
        channel = next((c for c in guild.text_channels if c.permissions_for(guild.me).send_messages), None)
    if channel is None:
        return
    embed = make_embed(
        "👋 Merci de m'avoir ajouté !",
        f"Tape `{PREFIX}help` pour voir toutes mes commandes.\n\n"
        f"**Pour bien démarrer :**\n"
        f"1️⃣ `{PREFIX}staffrole add @role` ➜ qui voit les tickets\n"
        f"2️⃣ `{PREFIX}ticketpanel` ➜ poster le panneau de tickets\n"
        f"3️⃣ `{PREFIX}antiraid log #salon` ➜ où recevoir les alertes anti-raid\n\n"
        f"⚠️ Mets mon rôle **au-dessus** des autres rôles pour que la modération fonctionne.",
        "ok",
    )
    try:
        await channel.send(embed=embed)
    except discord.HTTPException:
        pass


USAGES = {
    "everyonejoin": f"{PREFIX}everyonejoin <lien d'invitation du serveur>",
    "backup": f"{PREFIX}backup <lien d'invitation du serveur>",
    "moderationadd": f"{PREFIX}moderationadd @role",
    "moderationremove": f"{PREFIX}moderationremove @role",
    "giveawayadd": f"{PREFIX}giveawayadd @role",
    "giveawayremove": f"{PREFIX}giveawayremove @role",
    "annonceadd": f"{PREFIX}annonceadd @role",
    "annonceremove": f"{PREFIX}annonceremove @role",
    "salonlogsadd": f"{PREFIX}salonlogsadd #salon",
    "salonarriveconfig": f"{PREFIX}salonarriveconfig #salon",
    "roledebienvenue": f"{PREFIX}roledebienvenue @role",
    "annonce": f"{PREFIX}annonce <@role ou id du rôle> 20:00 [texte]",
    "rappel": f"{PREFIX}rappel [id du message]",
    "dmall": f"{PREFIX}dmall <message>",
    "message": f"{PREFIX}message <ton texte>",
    "salon": f"{PREFIX}salon <nombre> <message>",
    "to": f"{PREFIX}to @membre <minutes> [raison]",
    "unto": f"{PREFIX}unto @membre",
    "ban": f"{PREFIX}ban <id ou @membre> [raison]",
    "unban": f"{PREFIX}unban <id> ou {PREFIX}unban all",
    "casier": f"{PREFIX}casier <id>",
    "baninfo": f"{PREFIX}baninfo <id>",
    "rolesaver": f"{PREFIX}rolesaver <id>",
    "removerolesaver": f"{PREFIX}removerolesaver <id>",
    "clear": f"{PREFIX}clear <nombre>  ou  {PREFIX}clear all",
    "add": f"{PREFIX}add @membre",
    "remove": f"{PREFIX}remove @membre",
    "rename": f"{PREFIX}rename <nouveau nom>",
    "reroll": f"{PREFIX}reroll [id du message du giveaway]",
    "gend": f"{PREFIX}gend [id du message du giveaway]",
    "raidmode": f"{PREFIX}raidmode on [minutes]  ou  {PREFIX}raidmode off",
    "staffrole add": f"{PREFIX}staffrole add @role",
    "staffrole remove": f"{PREFIX}staffrole remove @role",
    "antiraid joins": f"{PREFIX}antiraid joins <nombre> <secondes>",
    "antiraid age": f"{PREFIX}antiraid age <jours>",
    "antiraid spam": f"{PREFIX}antiraid spam <messages> <secondes>",
    "antiraid mentions": f"{PREFIX}antiraid mentions <nombre>",
}


@bot.event
async def on_command_error(ctx: commands.Context, error):
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.NoPrivateMessage):
        return await ctx.send("❌ Cette commande ne marche que dans un serveur.")
    if isinstance(error, commands.MissingPermissions):
        perms = ", ".join(p.replace("_", " ") for p in error.missing_permissions)
        return await fail(ctx, f"Tu n'as pas la permission d'utiliser cette commande.\n**Permission requise :** {perms}", "Accès refusé")
    if isinstance(error, commands.BotMissingPermissions):
        perms = ", ".join(p.replace("_", " ") for p in error.missing_permissions)
        return await fail(ctx, f"Il me manque des permissions : **{perms}**.", "Permissions du bot")
    if isinstance(error, commands.CheckFailure):
        return await fail(ctx, "Tu n'as pas accès à cette catégorie de commandes. Demande à un administrateur de t'ajouter avec la commande correspondante.", "Accès refusé")

    usage = USAGES.get(ctx.command.qualified_name) if ctx.command else None
    usage_text = f"\n**Utilisation :** `{usage}`" if usage else f"\nTape `{PREFIX}help` pour l'aide."
    if isinstance(error, commands.MissingRequiredArgument):
        return await fail(ctx, f"Il manque un argument : `{error.param.name}`.{usage_text}", "Commande incomplète")
    if isinstance(error, commands.BadArgument):
        return await fail(ctx, f"Un argument est invalide (membre, rôle, salon ou nombre introuvable).{usage_text}", "Argument invalide")

    original = getattr(error, "original", error)
    if isinstance(original, discord.Forbidden):
        return await fail(ctx, "Je n'ai pas la permission de faire ça : vérifie mes permissions et que **mon rôle est au-dessus** des autres.", "Permissions du bot")
    traceback.print_exception(type(error), error, error.__traceback__)
    await fail(ctx, "Une erreur inattendue est survenue (détails dans la console du bot).", "Erreur")



# =============================================================================
#  📚 JOURNAUX COMPLETS DU SERVEUR — salon configuré avec +salonlogsadd
# =============================================================================
async def server_log(guild: discord.Guild, title: str, description: str,
                     *, color: int = 0x5865F2, fields=None):
    """Envoie un événement détaillé dans le salon de logs principal."""
    channel_id = data.get("command_logs", {}).get(str(guild.id))
    channel = guild.get_channel(channel_id) if channel_id else None
    if not isinstance(channel, discord.TextChannel):
        return
    embed = discord.Embed(title=title[:250], description=(description or "Aucun détail")[:4000],
                          color=color, timestamp=discord.utils.utcnow())
    embed.add_field(name="Serveur", value=f"{guild.name} (`{guild.id}`)", inline=False)
    if fields:
        for name, value, inline in fields:
            embed.add_field(name=str(name)[:256], value=str(value)[:1024] or "—", inline=inline)
    try:
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except (discord.Forbidden, discord.HTTPException):
        pass


async def find_audit_executor(guild: discord.Guild, action, *, target_id=None,
                              max_age: float = 12):
    """Retourne l'entrée d'audit récente correspondant à l'action et à la cible."""
    try:
        async for entry in guild.audit_logs(limit=8, action=action):
            age = (discord.utils.utcnow() - entry.created_at).total_seconds()
            if age > max_age:
                continue
            if target_id is not None and getattr(entry.target, "id", None) != target_id:
                continue
            return entry
    except (discord.Forbidden, discord.HTTPException, AttributeError):
        return None
    return None


def audit_actor(entry):
    if entry and entry.user:
        return f"{entry.user.mention} (`{entry.user.id}`)"
    return "Inconnu (journal d'audit inaccessible ou entrée non disponible)"


def fmt_member(member):
    return f"{member.mention} · **{member}** (`{member.id}`)"


def fmt_channel(channel):
    return f"{getattr(channel, 'mention', channel.name)} (`{channel.id}`)"


@bot.listen("on_voice_state_update")
async def detailed_voice_logs(member: discord.Member, before: discord.VoiceState,
                              after: discord.VoiceState):
    """Ne journalise que les sanctions vocales appliquées côté serveur par un modérateur.

    Les états personnels (self_mute/self_deaf), les entrées/sorties vocales,
    les déplacements, la caméra et le partage d'écran sont volontairement ignorés.
    """
    changes = []
    if before.mute != after.mute:
        changes.append(("Micro du serveur", after.mute,
                        "a rendu muet" if after.mute else "a rendu la parole à"))
    if before.deaf != after.deaf:
        changes.append(("Sourdine du serveur", after.deaf,
                        "a mis en sourdine" if after.deaf else "a retiré la sourdine de"))

    if not changes:
        return

    # L'entrée d'audit peut arriver légèrement après l'événement vocal.
    await asyncio.sleep(1.0)
    entry = await find_audit_executor(
        member.guild, discord.AuditLogAction.member_update,
        target_id=member.id, max_age=15,
    )
    actor = audit_actor(entry) if entry else (
        "Modérateur non identifiable (journal d'audit indisponible ou entrée absente)"
    )
    reason = (entry.reason or "Aucune raison indiquée") if entry else "Indisponible"

    for label, enabled, action_text in changes:
        state = "activé" if enabled else "retiré"
        await server_log(
            member.guild,
            "🔇 Sanction vocale — " + label,
            f"**Membre concerné :** {fmt_member(member)}\n"
            f"**Action :** {action_text} {member.mention}\n"
            f"**État :** {state}\n"
            f"**Modérateur :** {actor}\n"
            f"**Raison :** {reason}",
            color=0xED4245 if enabled else 0x57F287,
        )


@bot.listen("on_message_delete")
async def detailed_message_delete(message: discord.Message):
    if not message.guild or message.author.bot:
        return
    content = message.content or "(message sans texte)"
    attachments = "\n".join(a.url for a in message.attachments) or "Aucune"
    entry = await find_audit_executor(message.guild, discord.AuditLogAction.message_delete,
                                      target_id=message.author.id, max_age=8)
    deleter = audit_actor(entry) if entry else "Auteur de la suppression non identifiable"
    await server_log(message.guild, "🗑️ Message supprimé",
                     f"**Auteur :** {fmt_member(message.author)}\n"
                     f"**Salon :** {fmt_channel(message.channel)}\n"
                     f"**Supprimé par :** {deleter}\n"
                     f"**Contenu :**\n{content[:1800]}\n"
                     f"**Pièces jointes :** {attachments[:800]}",
                     color=0xED4245)


@bot.listen("on_message_edit")
async def detailed_message_edit(before: discord.Message, after: discord.Message):
    if not before.guild or before.author.bot or before.content == after.content:
        return
    await server_log(before.guild, "✏️ Message modifié",
                     f"**Auteur :** {fmt_member(before.author)}\n"
                     f"**Salon :** {fmt_channel(before.channel)}\n"
                     f"**Ancien contenu :**\n{(before.content or '(vide)')[:1500]}\n"
                     f"**Nouveau contenu :**\n{(after.content or '(vide)')[:1500]}\n"
                     f"[Ouvrir le message]({after.jump_url})",
                     color=0xFEE75C)


@bot.listen("on_member_update")
async def detailed_member_update(before: discord.Member, after: discord.Member):
    guild = after.guild
    if before.nick != after.nick:
        await server_log(guild, "📝 Pseudonyme modifié",
                         f"**Membre :** {fmt_member(after)}\n"
                         f"**Avant :** {before.nick or before.name}\n**Après :** {after.nick or after.name}")
    old_roles = {r.id: r for r in before.roles if r != guild.default_role}
    new_roles = {r.id: r for r in after.roles if r != guild.default_role}
    added = [r for rid, r in new_roles.items() if rid not in old_roles]
    removed = [r for rid, r in old_roles.items() if rid not in new_roles]
    if added or removed:
        bits = []
        if added:
            bits.append("**Rôles ajoutés :** " + ", ".join(r.mention for r in added))
        if removed:
            bits.append("**Rôles retirés :** " + ", ".join(f"`{r.name}`" for r in removed))
        entry = await find_audit_executor(guild, discord.AuditLogAction.member_role_update,
                                          target_id=after.id, max_age=10)
        bits.append("**Action effectuée par :** " + audit_actor(entry))
        await server_log(guild, "🎭 Rôles d'un membre modifiés",
                         f"{fmt_member(after)}\n" + "\n".join(bits), color=0xFEE75C)
    if before.timed_out_until != after.timed_out_until:
        state = f"Jusqu'au <t:{int(after.timed_out_until.timestamp())}:F>" if after.timed_out_until else "Retiré"
        await server_log(guild, "🔇 Modification du timeout",
                         f"{fmt_member(after)}\n**Nouvel état :** {state}")


@bot.listen("on_member_join")
async def detailed_member_join(member: discord.Member):
    age = int((discord.utils.utcnow() - member.created_at).total_seconds())
    await server_log(member.guild, "📥 Nouveau membre",
                     f"{fmt_member(member)}\n**Compte créé :** <t:{int(member.created_at.timestamp())}:F>\n"
                     f"**Âge du compte :** {age // 86400} jour(s)", color=0x57F287)


@bot.listen("on_member_remove")
async def detailed_member_remove(member: discord.Member):
    entry = await find_audit_executor(member.guild, discord.AuditLogAction.kick,
                                      target_id=member.id, max_age=10)
    if entry:
        title = "👢 Membre expulsé"
        detail = f"**Expulsé par :** {audit_actor(entry)}\n**Raison :** {entry.reason or 'Aucune raison'}"
    else:
        title = "📤 Départ d'un membre"
        detail = "Départ volontaire ou expulsion non identifiable dans les journaux d'audit."
    await server_log(member.guild, title, f"{fmt_member(member)}\n{detail}", color=0xED4245)


@bot.listen("on_member_join")
async def detailed_bot_added(member: discord.Member):
    if not member.bot:
        return
    entry = await find_audit_executor(member.guild, discord.AuditLogAction.bot_add,
                                      target_id=member.id, max_age=15)
    await server_log(member.guild, "🤖 Bot ajouté au serveur",
                     f"**Bot :** {fmt_member(member)}\\n**Ajouté par :** {audit_actor(entry)}",
                     color=0xED4245)
    await suspicious_audit_alert(member.guild, entry, "Ajout d'un bot au serveur")


@bot.listen("on_bulk_message_delete")
async def detailed_bulk_message_delete(messages):
    messages = list(messages)
    if not messages:
        return
    guild = messages[0].guild
    if guild is None:
        return
    channel = messages[0].channel
    authors = {}
    for message in messages:
        if message.author:
            authors[message.author.id] = str(message.author)
    entry = await find_audit_executor(guild, discord.AuditLogAction.message_bulk_delete,
                                      max_age=10)
    await server_log(guild, "🧹 Suppression groupée de messages",
                     f"**Salon :** {fmt_channel(channel)}\\n"
                     f"**Nombre de messages :** {len(messages)}\\n"
                     f"**Auteurs concernés :** {', '.join(authors.values())[:900] or 'Inconnus'}\\n"
                     f"**Supprimé par :** {audit_actor(entry)}",
                     color=0xED4245)


@bot.listen("on_member_ban")
async def detailed_member_ban(guild: discord.Guild, user: discord.User):
    entry = await find_audit_executor(guild, discord.AuditLogAction.ban,
                                      target_id=user.id, max_age=10)
    await server_log(guild, "🔨 Membre banni",
                     f"**Membre :** {user} (`{user.id}`)\n"
                     f"**Par :** {audit_actor(entry)}\n**Raison :** {entry.reason or 'Aucune raison' if entry else 'Indisponible'}",
                     color=0xED4245)


@bot.listen("on_member_unban")
async def detailed_member_unban(guild: discord.Guild, user: discord.User):
    entry = await find_audit_executor(guild, discord.AuditLogAction.unban,
                                      target_id=user.id, max_age=10)
    await server_log(guild, "🔓 Membre débanni",
                     f"**Membre :** {user} (`{user.id}`)\n**Par :** {audit_actor(entry)}",
                     color=0x57F287)


@bot.listen("on_guild_channel_create")
async def detailed_channel_create(channel: discord.abc.GuildChannel):
    entry = await find_audit_executor(channel.guild, discord.AuditLogAction.channel_create,
                                      target_id=channel.id)
    await server_log(channel.guild, "📁 Salon créé",
                     f"**Salon :** {fmt_channel(channel)}\n**Type :** {type(channel).__name__}\n"
                     f"**Catégorie :** {channel.category.name if channel.category else 'Aucune'}\n"
                     f"**Par :** {audit_actor(entry)}", color=0x57F287)
    await suspicious_audit_alert(channel.guild, entry, "Création d'un salon")


@bot.listen("on_guild_channel_delete")
async def detailed_channel_delete(channel: discord.abc.GuildChannel):
    entry = await find_audit_executor(channel.guild, discord.AuditLogAction.channel_delete,
                                      target_id=channel.id)
    await server_log(channel.guild, "🗑️ Salon supprimé",
                     f"**Salon :** #{channel.name} (`{channel.id}`)\n"
                     f"**Par :** {audit_actor(entry)}\n**Raison :** {entry.reason or 'Aucune'}" if entry
                     else f"**Salon :** #{channel.name} (`{channel.id}`)\n**Par :** Inconnu",
                     color=0xED4245)
    await suspicious_audit_alert(channel.guild, entry, "Suppression d'un salon")


@bot.listen("on_guild_channel_update")
async def detailed_channel_update(before: discord.abc.GuildChannel,
                                  after: discord.abc.GuildChannel):
    changes = []
    if before.name != after.name:
        changes.append(f"**Nom :** `{before.name}` → `{after.name}`")
    if before.category_id != after.category_id:
        changes.append(f"**Catégorie :** `{before.category}` → `{after.category}`")
    if getattr(before, "slowmode_delay", None) != getattr(after, "slowmode_delay", None):
        changes.append(f"**Slowmode :** {getattr(before, 'slowmode_delay', 0)} → {getattr(after, 'slowmode_delay', 0)} s")
    if before.overwrites != after.overwrites:
        changes.append("**Permissions :** les permissions du salon ont été modifiées.")
    if changes:
        entry = await find_audit_executor(after.guild, discord.AuditLogAction.channel_update,
                                          target_id=after.id)
        await server_log(after.guild, "⚙️ Salon modifié",
                         f"**Salon :** {fmt_channel(after)}\n" + "\n".join(changes) +
                         f"\n**Par :** {audit_actor(entry)}", color=0xFEE75C)


@bot.listen("on_guild_role_create")
async def detailed_role_create(role: discord.Role):
    entry = await find_audit_executor(role.guild, discord.AuditLogAction.role_create,
                                      target_id=role.id)
    await server_log(role.guild, "🆕 Rôle créé",
                     f"**Rôle :** {role.mention} (`{role.id}`)\n**Par :** {audit_actor(entry)}\n"
                     f"**Permissions :** `{role.permissions.value}`", color=0x57F287)
    if role.permissions.administrator or role.permissions.manage_guild or role.permissions.manage_roles:
        await suspicious_audit_alert(role.guild, entry, "Création d'un rôle avec permissions sensibles")


@bot.listen("on_guild_role_delete")
async def detailed_role_delete(role: discord.Role):
    entry = await find_audit_executor(role.guild, discord.AuditLogAction.role_delete,
                                      target_id=role.id)
    await server_log(role.guild, "🗑️ Rôle supprimé",
                     f"**Rôle :** `{role.name}` (`{role.id}`)\n**Par :** {audit_actor(entry)}",
                     color=0xED4245)
    await suspicious_audit_alert(role.guild, entry, "Suppression d'un rôle")


@bot.listen("on_guild_role_update")
async def detailed_role_update(before: discord.Role, after: discord.Role):
    changes = []
    for label, old, new in (("Nom", before.name, after.name),
                            ("Couleur", str(before.color), str(after.color)),
                            ("Position", before.position, after.position),
                            ("Permissions", before.permissions.value, after.permissions.value)):
        if old != new:
            changes.append(f"**{label} :** `{old}` → `{new}`")
    if changes:
        entry = await find_audit_executor(after.guild, discord.AuditLogAction.role_update,
                                          target_id=after.id)
        await server_log(after.guild, "🛠️ Rôle modifié",
                         f"**Rôle :** {after.mention} (`{after.id}`)\n" +
                         "\n".join(changes) + f"\n**Par :** {audit_actor(entry)}",
                         color=0xFEE75C)
        if after.permissions.administrator and not before.permissions.administrator:
            await suspicious_audit_alert(after.guild, entry, "Attribution de la permission Administrateur")


@bot.listen("on_guild_update")
async def detailed_guild_update(before: discord.Guild, after: discord.Guild):
    changes = []
    if before.name != after.name:
        changes.append(f"**Nom :** `{before.name}` → `{after.name}`")
    if before.icon != after.icon:
        changes.append("**Icône du serveur modifiée**")
    if before.verification_level != after.verification_level:
        changes.append(f"**Vérification :** `{before.verification_level}` → `{after.verification_level}`")
    if changes:
        entry = await find_audit_executor(after, discord.AuditLogAction.guild_update)
        await server_log(after, "🏠 Serveur modifié",
                         "\n".join(changes) + f"\n**Par :** {audit_actor(entry)}",
                         color=0xFEE75C)


async def suspicious_audit_alert(guild: discord.Guild, entry, label: str):
    """Alerte non punitive : signale les opérations sensibles, sans bannir automatiquement."""
    if not entry:
        return
    age = (discord.utils.utcnow() - entry.created_at).total_seconds()
    if age > 15 or entry.user is None or entry.user.id in (guild.owner_id, bot.user.id if bot.user else 0):
        return
    await server_log(guild, "🚨 ACTION SENSIBLE DÉTECTÉE",
                     f"**Événement :** {label}\n**Compte responsable :** {audit_actor(entry)}\n"
                     f"**Raison fournie :** {entry.reason or 'Aucune'}\n"
                     f"**Horodatage :** <t:{int(entry.created_at.timestamp())}:F>",
                     color=0xED4245)


@bot.listen("on_webhooks_update")
async def detailed_webhook_update(channel: discord.abc.GuildChannel):
    await asyncio.sleep(1)
    # Discord ne fournit pas toujours l'auteur de l'événement webhook_update.
    entry = await find_audit_executor(channel.guild, discord.AuditLogAction.webhook_create,
                                      max_age=8)
    if entry is None:
        entry = await find_audit_executor(channel.guild, discord.AuditLogAction.webhook_update,
                                          max_age=8)
    if entry is None:
        entry = await find_audit_executor(channel.guild, discord.AuditLogAction.webhook_delete,
                                          max_age=8)
    await server_log(channel.guild, "🪝 Webhook modifié",
                     f"**Salon concerné :** {fmt_channel(channel)}\n**Compte responsable :** {audit_actor(entry)}",
                     color=0xED4245)
    if entry:
        await suspicious_audit_alert(channel.guild, entry, "Modification ou création de webhook")


@bot.listen("on_member_update")
async def detailed_admin_permission_gain(before: discord.Member, after: discord.Member):
    # Alerte complémentaire si les permissions effectives du membre changent.
    if not before.guild_permissions.administrator and after.guild_permissions.administrator:
        entry = await find_audit_executor(after.guild, discord.AuditLogAction.member_role_update,
                                          target_id=after.id)
        await suspicious_audit_alert(after.guild, entry, "Un membre a obtenu les permissions Administrateur")

# =============================================================================
#  Lancement
# =============================================================================
_instance_lock = None  # garde le verrou ouvert tant que le bot tourne


def ensure_single_instance() -> None:
    """Empêche de lancer le bot plusieurs fois sur la même machine (sinon les commandes s'exécutent en double)."""
    global _instance_lock
    import socket
    lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        lock.bind(("127.0.0.1", 48571))
    except OSError:
        print("❌ Le bot est DÉJÀ lancé sur cet ordinateur (une autre fenêtre / un autre processus).")
        print("   Ferme les autres instances (ou redémarre le PC), puis relance un seul bot.")
        pause()
        raise SystemExit
    _instance_lock = lock


def main():
    ensure_single_instance()
    token = get_token()
    if not token:
        print("❌ Aucun token fourni.")
        pause()
        return
    try:
        bot.run(token)
    except discord.LoginFailure:
        print("❌ Token invalide.")
        if os.path.exists(TOKEN_FILE):
            os.remove(TOKEN_FILE)
            print("   J'ai supprimé token.txt : relance le bot et colle le bon token")
        print("   (portail développeur > Bot > Reset Token, copie-le sans espace).")
    except discord.PrivilegedIntentsRequired:
        print("❌ Les « Privileged Gateway Intents » ne sont pas activés.")
        print("   Portail développeur > ton application > Bot > active les 3 options")
        print("   (Presence Intent, Server Members Intent, Message Content Intent) puis clique sur Save.")
    except Exception as e:
        print(f"❌ Erreur : {type(e).__name__}: {e}")
    finally:
        pause("\nLe bot s'est arrêté. Appuie sur Entrée pour fermer...")


if __name__ == "__main__":
    main()
