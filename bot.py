"""
Bot de música para RPG: toca faixas da pasta ./music em loop.
Uso no Discord: /play <nome da faixa>  (com autocompletar)
"""
import os
from pathlib import Path

import discord
from discord import app_commands

TOKEN = os.environ["DISCORD_TOKEN"]          # vem do Codespaces Secret
GUILD_ID = os.environ.get("GUILD_ID")        # opcional: sincroniza os comandos na hora
MUSIC_DIR = Path(__file__).parent / "music"
EXTENSIONS = {".mp3", ".ogg", ".wav", ".m4a", ".opus", ".flac"}


def list_tracks() -> dict[str, Path]:
    """Nome (sem extensão) -> caminho do arquivo."""
    if not MUSIC_DIR.exists():
        return {}
    return {
        p.stem[:100]: p
        for p in sorted(MUSIC_DIR.iterdir())
        if p.suffix.lower() in EXTENSIONS
    }


class MusicBot(discord.Client):
    def __init__(self):
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)
        self.volume = 0.5

    async def setup_hook(self):
        if GUILD_ID:
            guild = discord.Object(id=int(GUILD_ID))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()

    async def on_ready(self):
        print(f"Bot online como {self.user} | {len(list_tracks())} faixas encontradas")


bot = MusicBot()


async def track_autocomplete(interaction: discord.Interaction, current: str):
    current = current.lower()
    names = [n for n in list_tracks() if current in n.lower()]
    return [app_commands.Choice(name=n, value=n) for n in names[:25]]


@bot.tree.command(name="play", description="Toca uma faixa da biblioteca em loop")
@app_commands.describe(faixa="Nome da faixa")
@app_commands.autocomplete(faixa=track_autocomplete)
@app_commands.guild_only()
async def play(interaction: discord.Interaction, faixa: str):
    voice_state = interaction.user.voice
    if voice_state is None or voice_state.channel is None:
        await interaction.response.send_message(
            "Entre em um canal de voz primeiro.", ephemeral=True
        )
        return

    path = list_tracks().get(faixa)
    if path is None:
        await interaction.response.send_message(
            "Faixa não encontrada. Use /lista para ver as opções.", ephemeral=True
        )
        return

    await interaction.response.defer()
    channel = voice_state.channel
    vc = interaction.guild.voice_client
    try:
        if vc is None:
            vc = await channel.connect()
        elif vc.channel != channel:
            await vc.move_to(channel)
    except Exception as e:
        await interaction.followup.send(f"Não consegui entrar no canal: {e}")
        return

    if vc.is_playing() or vc.is_paused():
        vc.stop()

    source = discord.FFmpegPCMAudio(
        str(path), before_options="-stream_loop -1", options="-vn"
    )
    vc.play(discord.PCMVolumeTransformer(source, volume=bot.volume))
    await interaction.followup.send(f"▶️ Tocando **{path.stem}** em loop.")


@bot.tree.command(name="stop", description="Para a música e sai do canal")
@app_commands.guild_only()
async def stop(interaction: discord.Interaction):
    vc = interaction.guild.voice_client
    if vc is None:
        await interaction.response.send_message("Não estou em nenhum canal.", ephemeral=True)
        return
    vc.stop()
    await vc.disconnect()
    await interaction.response.send_message("⏹️ Parei e saí do canal.")


@bot.tree.command(name="pause", description="Pausa a música")
@app_commands.guild_only()
async def pause(interaction: discord.Interaction):
    vc = interaction.guild.voice_client
    if vc and vc.is_playing():
        vc.pause()
        await interaction.response.send_message("⏸️ Pausado.")
    else:
        await interaction.response.send_message("Nada tocando.", ephemeral=True)


@bot.tree.command(name="resume", description="Continua a música pausada")
@app_commands.guild_only()
async def resume(interaction: discord.Interaction):
    vc = interaction.guild.voice_client
    if vc and vc.is_paused():
        vc.resume()
        await interaction.response.send_message("▶️ Continuando.")
    else:
        await interaction.response.send_message("Nada pausado.", ephemeral=True)


@bot.tree.command(name="volume", description="Ajusta o volume (0 a 100)")
@app_commands.describe(nivel="Volume de 0 a 100")
@app_commands.guild_only()
async def volume(interaction: discord.Interaction, nivel: app_commands.Range[int, 0, 100]):
    bot.volume = nivel / 100
    vc = interaction.guild.voice_client
    if vc and isinstance(vc.source, discord.PCMVolumeTransformer):
        vc.source.volume = bot.volume
    await interaction.response.send_message(f"🔊 Volume em {nivel}%.")


@bot.tree.command(name="lista", description="Mostra as faixas disponíveis")
async def lista(interaction: discord.Interaction):
    names = list(list_tracks())
    if not names:
        await interaction.response.send_message("A pasta music está vazia.", ephemeral=True)
        return
    text = "\n".join(f"• {n}" for n in names)
    if len(text) > 1900:
        text = text[:1900] + "\n…"
    await interaction.response.send_message(f"**Faixas ({len(names)}):**\n{text}", ephemeral=True)


bot.run(TOKEN)
