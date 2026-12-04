"""
Bot de música para RPG.

Estrutura da pasta music:
  music/
    ambiente1.mp3          -> faixa solta (tocada com /play, em loop)
    taverna/               -> cada subpasta vira uma playlist
      01 lareira.mp3
      02 bardo.mp3
    batalha/
      ...

Comandos: /play, /playlist, /pular, /stop, /pause, /resume, /volume, /lista
"""
import asyncio
import os
import random
import re
from pathlib import Path

import discord
from discord import app_commands

MUSIC_DIR = Path(__file__).parent / "music"
EXTENSIONS = {".mp3", ".ogg", ".wav", ".m4a", ".opus", ".flac"}


# ---------------------------------------------------------------- biblioteca
def natural_key(path: Path):
    """Ordena '2 x' antes de '10 x'."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", path.name)]


def audio_files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in EXTENSIONS]
    return sorted(files, key=natural_key)


def list_playlists() -> dict[str, list[Path]]:
    """Nome da pasta -> faixas em ordem. Só pastas com pelo menos 1 áudio."""
    playlists = {}
    if not MUSIC_DIR.is_dir():
        return playlists
    folders = sorted(
        (d for d in MUSIC_DIR.iterdir() if d.is_dir() and not d.name.startswith(".")),
        key=natural_key,
    )
    for folder in folders:
        files = audio_files(folder)
        if files:
            playlists[folder.name[:100]] = files
    return playlists


def list_single_tracks() -> dict[str, Path]:
    """Faixas para o /play: soltas ('nome') e dentro de playlists ('pasta/nome')."""
    tracks = {p.stem[:100]: p for p in audio_files(MUSIC_DIR)}
    for pl_name, files in list_playlists().items():
        for p in files:
            tracks[f"{pl_name}/{p.stem}"[:100]] = p
    return tracks


# ------------------------------------------------------------------- estado
class GuildPlayer:
    """Estado de reprodução de um servidor."""

    def __init__(self):
        self.token = 0          # muda a cada novo comando; invalida callbacks antigos
        self.queue: list[Path] = []
        self.index = 0
        self.random = False
        self.name = ""

    def wrap(self):
        """Chegou ao fim da playlist: recomeça (re-embaralhando no modo random)."""
        last = self.queue[-1]
        if self.random:
            random.shuffle(self.queue)
            if len(self.queue) > 1 and self.queue[0] == last:
                j = random.randrange(1, len(self.queue))
                self.queue[0], self.queue[j] = self.queue[j], self.queue[0]
        self.index = 0


class MusicBot(discord.Client):
    def __init__(self):
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)
        self.volume = 0.5
        self.players: dict[int, GuildPlayer] = {}

    def player_for(self, guild_id: int) -> GuildPlayer:
        return self.players.setdefault(guild_id, GuildPlayer())

    async def setup_hook(self):
        guild_id = os.environ.get("GUILD_ID")
        if guild_id:
            guild = discord.Object(id=int(guild_id))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()

    async def on_ready(self):
        print(
            f"Bot online como {self.user} | "
            f"{len(list_single_tracks())} faixas | {len(list_playlists())} playlists"
        )


bot = MusicBot()


# ---------------------------------------------------------------- reprodução
def _play_file(vc: discord.VoiceClient, path: Path, token: int, guild_id: int, loop: bool):
    source = discord.FFmpegPCMAudio(
        str(path),
        before_options="-stream_loop -1" if loop else None,
        options="-vn",
    )
    source = discord.PCMVolumeTransformer(source, volume=bot.volume)

    def after(error):
        if error:
            print(f"Erro de reprodução: {error}")
        # só avança se este ainda for o comando mais recente
        asyncio.run_coroutine_threadsafe(advance(guild_id, token), bot.loop)

    vc.play(source, after=after)


def _play_current(vc: discord.VoiceClient, guild_id: int, player: GuildPlayer) -> bool:
    """Toca player.queue[index], pulando arquivos que sumiram."""
    for _ in range(len(player.queue)):
        path = player.queue[player.index]
        if path.exists():
            _play_file(vc, path, player.token, guild_id, loop=False)
            return True
        player.index = (player.index + 1) % len(player.queue)
    return False


async def advance(guild_id: int, token: int):
    player = bot.players.get(guild_id)
    guild = bot.get_guild(guild_id)
    if player is None or guild is None or player.token != token or not player.queue:
        return
    vc = guild.voice_client
    if vc is None or not vc.is_connected():
        return
    player.index += 1
    if player.index >= len(player.queue):
        player.wrap()
    _play_current(vc, guild_id, player)


async def ensure_voice(interaction: discord.Interaction):
    """Entra (ou muda) para o canal de voz de quem chamou. Retorna o VoiceClient."""
    state = interaction.user.voice
    if state is None or state.channel is None:
        await interaction.followup.send("Entre em um canal de voz primeiro.")
        return None
    vc = interaction.guild.voice_client
    try:
        if vc is None:
            vc = await state.channel.connect()
        elif vc.channel != state.channel:
            await vc.move_to(state.channel)
    except Exception as e:
        await interaction.followup.send(f"Não consegui entrar no canal: {e}")
        return None
    return vc


def interrupt(vc: discord.VoiceClient, player: GuildPlayer):
    """Invalida o que estava tocando e para o áudio atual."""
    player.token += 1
    if vc.is_playing() or vc.is_paused():
        vc.stop()


# ------------------------------------------------------------- autocompletar
async def track_autocomplete(interaction: discord.Interaction, current: str):
    current = current.lower()
    names = [n for n in list_single_tracks() if current in n.lower()]
    return [app_commands.Choice(name=n, value=n) for n in names[:25]]


async def playlist_autocomplete(interaction: discord.Interaction, current: str):
    current = current.lower()
    names = [n for n in list_playlists() if current in n.lower()]
    return [app_commands.Choice(name=n, value=n) for n in names[:25]]


# ------------------------------------------------------------------ comandos
@bot.tree.command(name="play", description="Toca uma faixa individual em loop")
@app_commands.describe(faixa="Nome da faixa (ou pasta/faixa)")
@app_commands.autocomplete(faixa=track_autocomplete)
@app_commands.guild_only()
async def play(interaction: discord.Interaction, faixa: str):
    path = list_single_tracks().get(faixa)
    if path is None:
        await interaction.response.send_message(
            "Faixa não encontrada. Use /lista para ver as opções.", ephemeral=True
        )
        return
    await interaction.response.defer()
    vc = await ensure_voice(interaction)
    if vc is None:
        return
    player = bot.player_for(interaction.guild.id)
    interrupt(vc, player)
    player.queue, player.index, player.name = [], 0, ""
    _play_file(vc, path, player.token, interaction.guild.id, loop=True)
    await interaction.followup.send(f"🔁 Tocando **{faixa}** em loop.")


@bot.tree.command(name="playlist", description="Toca uma playlist (pasta) em sequência")
@app_commands.describe(nome="Nome da playlist", modo="Em ordem (padrão) ou aleatório")
@app_commands.autocomplete(nome=playlist_autocomplete)
@app_commands.choices(
    modo=[
        app_commands.Choice(name="Em ordem", value="ordem"),
        app_commands.Choice(name="Aleatório (random)", value="random"),
    ]
)
@app_commands.guild_only()
async def playlist(
    interaction: discord.Interaction,
    nome: str,
    modo: app_commands.Choice[str] | None = None,
):
    files = list_playlists().get(nome)
    if not files:
        await interaction.response.send_message(
            "Playlist não encontrada. Use /lista para ver as opções.", ephemeral=True
        )
        return
    await interaction.response.defer()
    vc = await ensure_voice(interaction)
    if vc is None:
        return

    shuffle = modo is not None and modo.value == "random"
    player = bot.player_for(interaction.guild.id)
    interrupt(vc, player)
    player.queue = list(files)
    if shuffle:
        random.shuffle(player.queue)
    player.index, player.random, player.name = 0, shuffle, nome

    if not _play_current(vc, interaction.guild.id, player):
        await interaction.followup.send("Os arquivos dessa playlist não foram encontrados.")
        return
    label = "aleatório" if shuffle else "em ordem"
    await interaction.followup.send(
        f"▶️ Playlist **{nome}** ({len(files)} faixas, {label}). Use /pular para avançar."
    )


@bot.tree.command(name="pular", description="Pula para a próxima música da playlist")
@app_commands.guild_only()
async def pular(interaction: discord.Interaction):
    vc = interaction.guild.voice_client
    player = bot.players.get(interaction.guild.id)
    if vc is None or player is None or not player.queue:
        await interaction.response.send_message(
            "Nenhuma playlist tocando. (O /pular só vale para playlists.)", ephemeral=True
        )
        return
    vc.stop()  # o callback 'after' avança para a próxima
    await interaction.response.send_message("⏭️ Pulando.")


@bot.tree.command(name="stop", description="Para a música e sai do canal")
@app_commands.guild_only()
async def stop(interaction: discord.Interaction):
    vc = interaction.guild.voice_client
    if vc is None:
        await interaction.response.send_message("Não estou em nenhum canal.", ephemeral=True)
        return
    player = bot.player_for(interaction.guild.id)
    interrupt(vc, player)
    player.queue = []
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


@bot.tree.command(name="lista", description="Mostra as playlists e faixas disponíveis")
async def lista(interaction: discord.Interaction):
    playlists = list_playlists()
    loose = [p.stem for p in audio_files(MUSIC_DIR)]
    if not playlists and not loose:
        await interaction.response.send_message("A pasta music está vazia.", ephemeral=True)
        return
    lines = []
    if playlists:
        lines.append("**Playlists** (/playlist):")
        lines += [f"• {n} ({len(f)} faixas)" for n, f in playlists.items()]
    if loose:
        lines.append("\n**Faixas soltas** (/play):")
        lines += [f"• {n}" for n in loose]
    text = "\n".join(lines)
    if len(text) > 1900:
        text = text[:1900] + "\n…"
    await interaction.response.send_message(text, ephemeral=True)


if __name__ == "__main__":
    bot.run(os.environ["DISCORD_TOKEN"])
