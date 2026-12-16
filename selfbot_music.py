import discord
from discord.ext import commands

# Ensure Opus audio library is loaded for Discord Voice
try:
    if not discord.opus.is_loaded():
        discord.opus._load_default()
        print("[OPUS] Opus audio library loaded successfully.")
except Exception as e:
    print(f"[OPUS WARNING] {e}")
import yt_dlp
import asyncio
import os
import urllib.request
import re
import datetime
import time
import sys
import discord.http
import aiohttp

# ─── ULTIMATE SELFBOT PATCH (USER ACCOUNT TOKEN SUPPORT) ───
ua = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'

_orig_session_req = aiohttp.ClientSession._request
async def custom_session_req(self, method, url, **kwargs):
    headers = kwargs.get('headers', {})
    if 'Authorization' in headers and headers['Authorization'].startswith('Bot '):
        headers['Authorization'] = headers['Authorization'][4:]
    headers['User-Agent'] = ua
    kwargs['headers'] = headers
    return await _orig_session_req(self, method, url, **kwargs)

aiohttp.ClientSession._request = custom_session_req

class DummyAppInfo:
    id = 0
    name = 'UserBot'
    flags = discord.ApplicationFlags._from_value(0)
    interactions_endpoint_url = None

async def dummy_app_info(self):
    return DummyAppInfo()

discord.Client.application_info = dummy_app_info

# ═══════════════════════════════════════════════════════════════
#             🎵 FULL FEATURE SELFBOT MUSIC PLAYER 🎵
# ═══════════════════════════════════════════════════════════════
def _load_token():
    """Load Discord token from environment variable or local .env file."""
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token:
        env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
        if os.path.exists(env_path):
            with open(env_path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip().startswith("DISCORD_TOKEN="):
                        token = line.split("=", 1)[1].strip().strip('"').strip("'")
                        break
    return token


USER_TOKEN = _load_token()
COMMAND_PREFIX = "!"

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix=COMMAND_PREFIX, self_bot=True, intents=intents, help_command=None)

@bot.event
async def on_message(message):
    if message.author.bot:
        return
    ctx = await bot.get_context(message)
    if ctx.valid:
        await bot.invoke(ctx)

# State Management
music_queues = {}
music_history = {}
history_indices = {}
playlist_tracks = {}
playlist_indices = {}
current_songs = {}
loop_states = {}
volumes = {}
guild_filters = {}

async def ensure_unmuted_voice(guild, channel):
    """Ensures selfbot account is connected, unmuted, and undeafened in Discord VC."""
    vc = guild.voice_client
    if not vc:
        vc = await channel.connect(self_deaf=False, self_mute=False)
    elif vc.channel.id != channel.id:
        await vc.move_to(channel)
    try:
        await guild.change_voice_state(channel=channel, self_mute=False, self_deaf=False)
    except Exception as e:
        print(f"[VC UNMUTE LOG] {e}")
    return vc

TEMP_AUDIO_DIR = os.path.join(os.path.dirname(__file__), "temp_audio")
os.makedirs(TEMP_AUDIO_DIR, exist_ok=True)

def cleanup_local_file(song_data):
    """Safely cleans up local downloaded MP3 files when playback ends."""
    if song_data and song_data.get('is_local') and song_data.get('file_path'):
        try:
            if os.path.exists(song_data['file_path']):
                os.remove(song_data['file_path'])
                print(f"[CLEANUP] Deleted temp audio file: {os.path.basename(song_data['file_path'])}")
        except Exception as e:
            print(f"[CLEANUP ERROR] {e}")

def find_downloaded_audio_file(file_id):
    """Finds any downloaded audio/video file matching file_id regardless of extension (mp4, m4a, webm, mp3)."""
    if not os.path.exists(TEMP_AUDIO_DIR):
        return None
    for filename in os.listdir(TEMP_AUDIO_DIR):
        if filename.startswith(file_id) and not filename.endswith(".part"):
            return os.path.join(TEMP_AUDIO_DIR, filename)
    return None

def sync_fetch_info(target, opts):
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(target, download=False)
            if info and 'entries' in info and info['entries']:
                return info['entries'][0]
            return info
    except Exception as e:
        print(f"[SMART AUDIO FETCH LOG] {e}")
        return None

def sync_download_audio(target, opts):
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([target])
    except Exception as e:
        print(f"[SMART AUDIO DOWNLOAD LOG] {e}")

def sync_fetch_playlist(target):
    opts = {
        'quiet': True,
        'no_warnings': True,
        'extract_flat': True,
        'nocheckcertificate': True,
        'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36',
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(target, download=False)
            if info and 'entries' in info:
                tracks = []
                for entry in info['entries']:
                    if not entry: continue
                    title = entry.get('title')
                    vid = entry.get('id')
                    url = entry.get('url') or entry.get('webpage_url') or (f'https://www.youtube.com/watch?v={vid}' if vid else None)
                    if title and url:
                        tracks.append({'title': title, 'query': url})
                return tracks
    except Exception as e:
        print(f"[PLAYLIST FETCH LOG] {e}")
    return None

async def extract_playlist_items(query):
    """
    Extracts playlist items ONLY if query is an explicit URL link containing playlist parameters:
    - YouTube Playlist Link: starts with http/https AND contains 'list='
    - Spotify Playlist Link: starts with http/https AND contains '/playlist/'
    - Spotify Album Link: starts with http/https AND contains '/album/'
    Text search queries (e.g. 'lofi playlist', 'tum hi ho') are treated strictly as single song searches.
    """
    query_str = query.strip().lower()
    is_link = query_str.startswith("http://") or query_str.startswith("https://")
    is_playlist_url = is_link and ("list=" in query_str or "/playlist/" in query_str or "/album/" in query_str)
    
    if not is_playlist_url:
        return None

    print(f"[PLAYLIST LINK DETECTED] Extracting tracks for playlist URL: '{query}'...")
    tracks = await asyncio.to_thread(sync_fetch_playlist, query)
    if tracks and len(tracks) > 1:
        print(f"[PLAYLIST SUCCESS] Extracted {len(tracks)} tracks from playlist URL!")
        return tracks
    return None

def purge_all_temp_audio():
    """Deletes ALL files in temp_audio directory upon leave/disconnect."""
    if not os.path.exists(TEMP_AUDIO_DIR):
        return
    for filename in os.listdir(TEMP_AUDIO_DIR):
        try:
            full_path = os.path.join(TEMP_AUDIO_DIR, filename)
            os.remove(full_path)
            print(f"[PURGE] Deleted temp audio file: {filename}")
        except Exception:
            pass

def clean_temp_audio_cache():
    """Keeps at most 5 active track files in temp_audio (2 past, 1 current, 2 next) and deletes older files."""
    if not os.path.exists(TEMP_AUDIO_DIR):
        return

    active_file_ids = set()
    for gid in list(current_songs.keys()):
        curr = current_songs.get(gid)
        if curr and curr.get('file_id'):
            active_file_ids.add(curr['file_id'])
        
        hist = music_history.get(gid, [])
        for item in hist[-2:]: # 2 past songs
            if item.get('file_id'):
                active_file_ids.add(item['file_id'])
                
        queue = music_queues.get(gid, [])
        for item in queue[:2]: # 2 next songs
            if item.get('file_id'):
                active_file_ids.add(item['file_id'])

    for filename in os.listdir(TEMP_AUDIO_DIR):
        if filename.endswith(".part"):
            continue
        file_id = os.path.splitext(filename)[0]
        if file_id and file_id not in active_file_ids:
            try:
                full_path = os.path.join(TEMP_AUDIO_DIR, filename)
                os.remove(full_path)
                print(f"[CACHE CLEAN] Purged old temp audio file: {filename}")
            except Exception:
                pass

async def bg_download_and_shift(gid, song_data, webpage_url, file_id):
    """Background downloader that saves the MP3/MP4 locally and shifts the song source to local file."""
    try:
        download_opts = {
            'format': 'ba/ba*/bestaudio/best',
            'outtmpl': os.path.join(TEMP_AUDIO_DIR, f"{file_id}.%(ext)s"),
            'quiet': True,
            'no_warnings': True,
            'noplaylist': True,
            'nocheckcertificate': True,
            'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36',
            'extractor_args': {
                'youtube': {
                    'player_client': ['ios', 'android', 'mweb']
                }
            }
        }
        await asyncio.to_thread(sync_download_audio, webpage_url, download_opts)
        local_file = find_downloaded_audio_file(file_id)
        if local_file and os.path.exists(local_file):
            song_data['url'] = local_file
            song_data['is_local'] = True
            song_data['file_path'] = local_file
            print(f"[SMART AUDIO] Background Download Complete & Shifted to Local: {os.path.basename(local_file)}")
            clean_temp_audio_cache()
    except Exception as e:
        print(f"[SMART AUDIO BG LOG] {e}")

async def extract_smart_audio(query, gid=None):
    """
    Smart Zero-Lag Audio Extractor:
    1. Starts song instantly via YouTube direct stream.
    2. Downloads local MP3/MP4 in background and shifts source to local file for zero lag.
    3. Auto-cleans temp folder keeping max 5 songs (2 past, 1 current, 2 next).
    """
    # Step 1: Extract info with 403 bypass options
    opts = {
        'quiet': True,
        'no_warnings': True,
        'noplaylist': True,
        'nocheckcertificate': True,
        'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36',
        'extractor_args': {
            'youtube': {
                'player_client': ['ios', 'android', 'mweb']
            }
        }
    }
    
    target = query if query.startswith("http") else f"ytsearch:{query}"
    info = await asyncio.to_thread(sync_fetch_info, target, opts)
    
    if not info:
        fallback_opts = {
            'quiet': True,
            'no_warnings': True,
            'noplaylist': True,
            'nocheckcertificate': True,
            'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36'
        }
        info = await asyncio.to_thread(sync_fetch_info, target, fallback_opts)

    if not info:
        print(f"[SMART AUDIO ERROR] Could not fetch metadata for '{query}'")
        return None

    duration = info.get('duration', 0)
    title = info.get('title', 'Unknown Track')
    webpage_url = info.get('webpage_url', query)
    file_id = info.get('id', 'song')
    stream_url = info.get('url')

    # Check if already downloaded locally
    local_file = find_downloaded_audio_file(file_id)
    if local_file and os.path.exists(local_file):
        print(f"[SMART AUDIO] Instant Local Audio Ready: {os.path.basename(local_file)}")
        clean_temp_audio_cache()
        return {
            'title': title,
            'url': local_file,
            'webpage_url': webpage_url,
            'duration': duration,
            'is_local': True,
            'file_path': local_file,
            'file_id': file_id
        }

    # Instant YouTube Direct Stream Start
    song_data = {
        'title': title,
        'url': stream_url or webpage_url,
        'webpage_url': webpage_url,
        'duration': duration,
        'is_local': False,
        'file_path': None,
        'file_id': file_id
    }

    # Launch Background Download & Local Shift only for normal duration songs (< 3 hours / 10800s)
    is_live_or_long = info.get('is_live') or (duration > 10800)
    if is_live_or_long:
        dur_str = f"{duration//3600}h {(duration%3600)//60}m" if duration else "24/7 Live Stream"
        print(f"[SMART AUDIO] Long Video / Stream Detected ({dur_str}) -> 100% Direct Stream Active (Skipped BG Download to save disk).")
    else:
        print(f"[SMART AUDIO] Instant Stream Started for '{title}', downloading MP3 in background...")
        asyncio.create_task(bg_download_and_shift(gid, song_data, webpage_url, file_id))

    clean_temp_audio_cache()
    return song_data

class Colors:
    BLURPLE    = 0x5865F2
    EMERALD    = 0x2ecc71
    RUBY       = 0xe74c3c
    SAPPHIRE   = 0x3498db
    AMBER      = 0xf39c12
    AMETHYST   = 0x9b59b6
    CYAN       = 0x1abc9c
    SPOTIFY    = 0x1DB954

def print_cmd_status(msg_text):
    """Cleanly prints status updates to CMD terminal without Unicode encoding errors."""
    try:
        if not msg_text: return
        clean_text = msg_text.encode('ascii', 'ignore').decode('ascii').strip()
        if clean_text:
            print(f"\n[STATUS UPDATE] {clean_text}\n")
    except Exception:
        pass

async def safe_send(ctx, content=None, embed=None):
    """Sends embed or text; prints to CMD window, and if channel lacks permissions (403), fails silently."""
    if embed:
        desc = embed.description or ''
        title = embed.title or ''
        print_cmd_status(f"{title} - {desc}")
    elif content:
        print_cmd_status(content.replace("```", ""))

    if not ctx:
        return None

    target = ctx
    use_vc_chat = False
    if hasattr(ctx, 'guild') and ctx.guild and ctx.guild.voice_client and ctx.guild.voice_client.channel:
        if not ('DummyCtx' in str(type(ctx)) or getattr(ctx, '__class__', None).__name__ == 'DummyCtx'):
            target = ctx.guild.voice_client.channel
            use_vc_chat = True

    try:
        if embed:
            return await target.send(content=content, embed=embed)
        elif content:
            return await target.send(content=content)
    except discord.errors.Forbidden:
        try:
            if embed:
                txt = f"=== {embed.title or 'MUSIC BOT'} ===\n{embed.description or ''}\n"
                for f in embed.fields:
                    txt += f"• {f.name}: {f.value}\n"
                return await target.send(content=f"```\n{txt.strip()}\n```")
        except Exception:
            pass
    except Exception:
        if use_vc_chat:
            try:
                if embed:
                    return await ctx.send(content=content, embed=embed)
                elif content:
                    return await ctx.send(content=content)
            except Exception:
                pass
    return None

async def safe_edit_or_send(ctx, msg, content=None, embed=None):
    """Edits or sends message with embed; prints to CMD window and fails silently on 403 Forbidden."""
    if embed:
        desc = embed.description or ''
        title = embed.title or ''
        print_cmd_status(f"{title} - {desc}")
    elif content:
        print_cmd_status(content.replace("```", ""))

    try:
        if msg:
            if embed:
                return await msg.edit(content=content, embed=embed)
            return await msg.edit(content=content)
        return await safe_send(ctx, content=content, embed=embed)
    except discord.errors.Forbidden:
        try:
            if embed:
                txt = f"=== {embed.title or 'MUSIC BOT'} ===\n{embed.description or ''}\n"
                for f in embed.fields:
                    txt += f"• {f.name}: {f.value}\n"
                if msg:
                    return await msg.edit(content=f"```\n{txt.strip()}\n```", embed=None)
                return await ctx.send(content=f"```\n{txt.strip()}\n```")
        except Exception:
            pass
    except Exception:
        pass
    return None

def volume_bar(vol_pct: int, bar_len: int = 12) -> str:
    filled = round(vol_pct / 100 * bar_len)
    filled = min(bar_len, max(0, filled))
    return "▰" * filled + "▱" * (bar_len - filled)

def duration_fmt(seconds: int) -> str:
    if not seconds:
        return "LIVE 🔴"
    hours, remainder = divmod(seconds, 3600)
    mins, secs = divmod(remainder, 60)
    if hours > 0:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"

yt_dlp.utils.bug_reports_message = lambda *args, **kwargs: ''

YDL_OPTIONS = {
    'format': 'bestaudio*/best',
    'extractaudio': True,
    'audioformat': 'mp3',
    'restrictfilenames': True,
    'noplaylist': True,
    'nocheckcertificate': True,
    'ignoreerrors': False,
    'quiet': True,
    'no_warnings': True,
    'default_search': 'auto',
    'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36',
    'cachedir': False,
    'rm_cachedir': True,
    'extractor_args': {
        'youtube': {
            'player_client': ['ios', 'android', 'mweb'],
            'skip': ['hls']
        }
    }
}

FFMPEG_OPTIONS = {
    'options': '-vn -ar 48000 -ac 2 -f s16le',
}

async def get_spotify_track_info(url):
    try:
        url = url.split('?')[0]
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        loop = asyncio.get_event_loop()
        html = await loop.run_in_executor(None, lambda: urllib.request.urlopen(req).read().decode('utf-8', errors='ignore'))
        title_match = re.search(r'<meta property="og:title" content="([^"]+)"', html)
        desc_match = re.search(r'<meta property="og:description" content="([^"]+)"', html)
        if title_match:
            track_name = title_match.group(1)
            if desc_match:
                parts = re.split(r'[·•\-\|]', desc_match.group(1))
                if len(parts) > 0 and parts[0].strip().lower() not in ["song", "spotify", "music"]:
                    return f"{track_name} {parts[0].strip()}"
            return track_name
    except Exception:
        pass
    return None

def get_filters(guild_id):
    if guild_id not in guild_filters:
        guild_filters[guild_id] = {'bass': False, 'lofi': False, '360': False, '8d': False, 'cinema': False, 'vocal': False}
    return guild_filters[guild_id]

def get_ffmpeg_options(guild_id):
    filters = get_filters(guild_id)
    af_parts = []
    if filters['bass']:
        af_parts.extend(["volume=0.82", "bass=g=8:f=110:w=0.6", "equalizer=f=55:width_type=h:width=30:g=5"])
    if filters['lofi']:
        af_parts.extend(["atempo=0.95", "equalizer=f=8000:width_type=h:width=3000:g=-10", "aecho=0.8:0.9:50:0.3", "aecho=0.8:0.85:100:0.2"])
    if filters['360']:
        af_parts.extend(["bass=g=5:f=95:w=0.5", "aecho=0.88:0.88:35|75:0.28|0.18", "equalizer=f=2800:width_type=h:width=1200:g=3.5", "equalizer=f=10000:width_type=h:width=3000:g=2.5"])
    if filters['8d']:
        af_parts.extend(["apulsator=hz=0.08:amount=0.75:mode=sine", "aecho=0.85:0.85:35|35:0.2|0.2"])
    if filters['cinema']:
        af_parts.extend(["bass=g=6:f=85:w=0.5", "equalizer=f=3500:width_type=h:width=1500:g=3.5", "aecho=0.9:0.8:25|25:0.2|0.2"])
    if filters['vocal']:
        af_parts.extend(["equalizer=f=3000:width_type=h:width=1500:g=5", "equalizer=f=150:width_type=h:width=100:g=-3", "compand=attacks=0:decays=0.08:points=-80/-80|-20/-15|0/-3|20/-3"])
    if af_parts:
        af_parts.append("alimiter=level_in=1:level_out=0.96:attack=5:release=50")
    opts = "-vn"
    if af_parts:
        opts += f' -af {",".join(af_parts)}'
    return opts

def make_source(guild_id, url, seek_seconds=0):
    opts = get_ffmpeg_options(guild_id)
    before_opts = ""
    if url.startswith("http://") or url.startswith("https://"):
        before_opts = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 3 -analyzeduration 0 -probesize 32000 -fflags +nobuffer"
    else:
        before_opts = "-analyzeduration 0 -probesize 32000 -fflags +nobuffer"
    
    if seek_seconds > 0.5:
        before_opts += f" -ss {seek_seconds:.2f}"

    source = discord.FFmpegPCMAudio(url, before_options=before_opts if before_opts else None, options=opts)
    source = discord.PCMVolumeTransformer(source)
    vol = volumes.get(guild_id, 1.0)
    source.volume = vol
    return source

async def reload_current(ctx):
    gid = ctx.guild.id
    song = current_songs.get(gid)
    if song and ctx.voice_client and (ctx.voice_client.is_playing() or ctx.voice_client.is_paused()):
        elapsed = 0.0
        if 'last_update' in song:
            elapsed = max(0.0, time.time() - song['last_update'])
        
        song['is_reloading'] = True
        song['is_seeking'] = True
        ctx.voice_client.stop()
        await asyncio.sleep(0.15)
        
        source = make_source(gid, song['url'], seek_seconds=elapsed)
        song['last_update'] = time.time() - elapsed
        
        class DummyCtx:
            def __init__(self):
                self.guild = ctx.guild
                self.voice_client = ctx.voice_client
                self.author = bot.user
            async def send(self, *a, **k): pass

        ctx.voice_client.play(source, after=lambda e: play_next(DummyCtx()))
        await asyncio.sleep(0.4)
        song.pop('is_reloading', None)
        song.pop('is_seeking', None)

def play_next(ctx):
    asyncio.run_coroutine_threadsafe(play_next_async(ctx), bot.loop)

async def play_next_async(ctx):
    gid = ctx.guild.id
    if not ctx.voice_client:
        return

    prev_song = current_songs.get(gid)
    if prev_song and (prev_song.get('is_reloading') or prev_song.get('is_seeking') or prev_song.get('is_going_back')):
        # Ignore stop callback triggered by filter reloading, seeking, or previous track navigation
        return

    queue = music_queues.get(gid, [])
    is_looping = loop_states.get(gid, False)

    if is_looping and prev_song:
        song = prev_song
        source = make_source(gid, song['url'])
        song['elapsed_time'] = 0.0
        song['last_update'] = time.time()
        ctx.voice_client.play(source, after=lambda e: play_next(ctx))
        return

    # Clean up previous non-looping local file
    if prev_song:
        cleanup_local_file(prev_song)

    p_list = playlist_tracks.get(gid, [])
    p_idx = playlist_indices.get(gid, -1)

    if p_list and p_idx + 1 < len(p_list):
        next_idx = p_idx + 1
        playlist_indices[gid] = next_idx
        song = p_list[next_idx]

        if song.get('is_playlist_placeholder'):
            real_song = await extract_smart_audio(song['query'], gid)
            if real_song:
                p_list[next_idx] = real_song
                song = real_song

        current_songs[gid] = song
        if gid not in music_history: music_history[gid] = []
        music_history[gid].append(song)
        history_indices[gid] = len(music_history[gid]) - 1

        source = make_source(gid, song['url'])
        song['elapsed_time'] = 0.0
        song['last_update'] = time.time()
        ctx.voice_client.play(source, after=lambda e: play_next(ctx))
        mode_str = " (⚡ Direct Stream)" if not song.get('is_local') else " (📁 Local Fallback)"
        embed = discord.Embed(description=f"🎶 **Now Playing:** [{song['title']}]({song['webpage_url']}){mode_str}", color=Colors.EMERALD)
        await safe_send(ctx, embed=embed)
    elif queue:
        song = queue.pop(0)
        if song.get('is_playlist_placeholder'):
            real_song = await extract_smart_audio(song['query'], gid)
            if real_song:
                song = real_song

        current_songs[gid] = song
        if gid not in music_history:
            music_history[gid] = []
        music_history[gid].append(song)
        history_indices[gid] = len(music_history[gid]) - 1
        source = make_source(gid, song['url'])
        song['elapsed_time'] = 0.0
        song['last_update'] = time.time()
        ctx.voice_client.play(source, after=lambda e: play_next(ctx))
    else:
        current_songs.pop(gid, None)

@bot.event
async def on_ready():
    print(f"==========================================")
    print(f"   SELFBOT MUSIC READY! Logged in as: {bot.user}")
    print(f"   Prefix: {COMMAND_PREFIX}")
    print(f"   Hybrid Stream + Download Fallback Active!")
    print(f"==========================================")
    asyncio.create_task(console_input_loop())

async def console_input_loop():
    if sys.stdin is None or not hasattr(sys.stdin, 'readline'):
        return  # GUI / Silent mode: no terminal attached

    await bot.wait_until_ready()
    loop = asyncio.get_event_loop()
    print("\n" + "=" * 65)
    print("   INTERACTIVE CMD CONSOLE COMMANDS ENABLED!")
    print(" You can now type music commands DIRECTLY in this CMD window!")
    print(" Examples:")
    print("   play tum hi ho      - Search & play song (Hybrid Stream/Download)")
    print("   bass / lofi / 8d    - Toggle sound filters")
    print("   skip / stop / leave - Playback controls")
    print("   vol 80 / queue      - Volume & queue status")
    print("   help                - View all console commands")
    print("=" * 65 + "\n")

    while not bot.is_closed():
        try:
            line = await loop.run_in_executor(None, input, "CMD Music > ")
            line = line.strip()
            if not line:
                continue

            parts = line.split(maxsplit=1)
            cmd_name = parts[0].lower().lstrip("!")
            args = parts[1] if len(parts) > 1 else ""

            # Find active voice channel of self user
            active_guild = None
            active_channel = None
            for g in bot.guilds:
                mem = g.get_member(bot.user.id)
                if mem and mem.voice and mem.voice.channel:
                    active_guild = g
                    active_channel = mem.voice.channel
                    break

            if cmd_name in ["help", "h", "commands"]:
                print("\n" + "=" * 50)
                print("AVAILABLE CMD COMMANDS:")
                print("  connect / join / j     - Connect to your voice channel (or name)")
                print("  play <song> / p <song>  - Play song (Hybrid Direct/Download)")
                print("  skip / s               - Skip song")
                print("  pause / resume         - Pause / Resume playback")
                print("  stop                   - Stop & clear queue")
                print("  leave / dc             - Disconnect from voice")
                print("  queue / q              - Show queue")
                print("  loop                   - Toggle repeat mode")
                print("  volume <0-200> / vol   - Change volume")
                print("  bass / lofi / 8d / 360 - Toggle audio filters")
                print("  cinema / vocal / reset - Advanced filters & reset")
                print("=" * 50 + "\n")
                continue

            if cmd_name in ["connect", "join", "j"]:
                target_channel = None
                target_guild = None
                if args:
                    search_name = args.lower()
                    for g in bot.guilds:
                        for vc_chan in g.voice_channels:
                            if search_name in vc_chan.name.lower():
                                target_channel = vc_chan
                                target_guild = g
                                break
                        if target_channel: break
                    if not target_channel:
                        print(f"[CMD] Could not find any Voice Channel matching '{args}'.")
                        continue
                else:
                    if active_channel:
                        target_channel = active_channel
                        target_guild = active_guild
                    else:
                        print("[CMD] Please join a Voice Channel in Discord or specify name: connect <channel name>")
                        continue

                try:
                    vc = await ensure_unmuted_voice(target_guild, target_channel)
                    print(f"[CMD] Connected & Unmuted in Voice Channel: {target_channel.name}")
                except Exception as e:
                    print(f"[CMD] Failed to connect: {e}")
                continue

            if not active_channel:
                print("[CMD] Join a Voice Channel in Discord first, then try again!")
                continue

            gid = active_guild.id
            vc = active_guild.voice_client

            if cmd_name in ["play", "p"]:
                if not args:
                    print("[CMD] Usage: play <song name or link>")
                    continue
                try:
                    vc = await ensure_unmuted_voice(active_guild, active_channel)
                except Exception as e:
                    print(f"[CMD] Voice connection failed: {e}")
                    continue

                print(f"[CMD] Loading song (Hybrid Direct/Download): '{args}'...")
                if "spotify.com/track/" in args:
                    resolved = await get_spotify_track_info(args)
                    if resolved: args = resolved

                song_data = await extract_smart_audio(args)
                if not song_data:
                    print("[CMD] Could not find or download song.")
                    continue

                if gid not in playlist_tracks:
                    playlist_tracks[gid] = []

                if vc.is_playing() or vc.is_paused():
                    playlist_tracks[gid].append(song_data)
                    print(f"[CMD] Added to Queue: '{song_data['title']}'")
                else:
                    playlist_tracks[gid].append(song_data)
                    playlist_indices[gid] = len(playlist_tracks[gid]) - 1
                    current_songs[gid] = song_data
                    if gid not in music_history: music_history[gid] = []
                    music_history[gid].append(song_data)
                    history_indices[gid] = len(music_history[gid]) - 1
                    source = make_source(gid, song_data['url'])
                    song_data['last_update'] = time.time()
                    class DummyCtx:
                        guild = active_guild
                        voice_client = vc
                        author = bot.user
                        async def send(self, *a, **k): pass
                    vc.play(source, after=lambda e: play_next(DummyCtx()))
                    mode_type = "📁 Local Fallback MP3" if song_data['is_local'] else "⚡ Direct Stream"
                    print(f"🎶 [CMD] Now Playing ({mode_type}): '{song_data['title']}' in {active_channel.name}")

            elif cmd_name in ["skip", "s"]:
                if vc and (vc.is_playing() or vc.is_paused()):
                    vc.stop()
                    print("[CMD] Skipped to next song.")
                else:
                    print("[CMD] Nothing to skip.")

            elif cmd_name == "pause":
                if vc and vc.is_playing():
                    vc.pause()
                    print("[CMD] Playback paused.")

            elif cmd_name == "resume":
                if vc and vc.is_paused():
                    vc.resume()
                    print("[CMD] Playback resumed.")

            elif cmd_name == "stop":
                music_queues[gid] = []
                playlist_tracks[gid] = []
                playlist_indices[gid] = -1
                prev_s = current_songs.pop(gid, None)
                if prev_s: cleanup_local_file(prev_s)
                loop_states[gid] = False
                if vc: vc.stop()
                print("[CMD] Stopped playback and cleared queue.")

            elif cmd_name in ["leave", "dc"]:
                music_queues.pop(gid, None)
                playlist_tracks.pop(gid, None)
                playlist_indices.pop(gid, None)
                prev_s = current_songs.pop(gid, None)
                if prev_s: cleanup_local_file(prev_s)
                if vc: await vc.disconnect()
                print("[CMD] Disconnected from voice channel.")

            elif cmd_name in ["queue", "q"]:
                p_list = playlist_tracks.get(gid, [])
                p_idx = playlist_indices.get(gid, -1)
                curr = current_songs.get(gid)
                print("\n" + "=" * 40)
                if curr: print(f"Now Playing: {curr['title']}")
                if p_list and p_idx + 1 < len(p_list):
                    print("Up Next:")
                    for i, s in enumerate(p_list[p_idx + 1 : p_idx + 6], 1):
                        print(f"  {i}. {s['title']} ({duration_fmt(s['duration'])})")
                if not curr and (not p_list or p_idx + 1 >= len(p_list)):
                    print("Queue is empty!")
                print("=" * 40 + "\n")

            elif cmd_name == "loop":
                loop_states[gid] = not loop_states.get(gid, False)
                st = "ON" if loop_states[gid] else "OFF"
                print(f"[CMD] Loop mode: {st}")

            elif cmd_name in ["volume", "vol"]:
                if args and args.isdigit():
                    level = int(args)
                    new_vol = max(0.0, min(2.0, level / 100.0))
                    volumes[gid] = new_vol
                    if vc and vc.source: vc.source.volume = new_vol ** 2
                    print(f"[CMD] Volume set to {level}%")
                else:
                    cur = int(volumes.get(gid, 1.0) * 100)
                    print(f"[CMD] Current Volume: {cur}%")

            elif cmd_name in ["bass", "lofi", "8d", "eightd", "360", "spatial", "cinema", "vocal", "reset"]:
                class DummyCtx:
                    guild = active_guild
                    voice_client = vc
                    author = bot.user
                    async def send(self, *a, **k): pass

                f = get_filters(gid)
                if cmd_name == "reset":
                    for k in f: f[k] = False
                    print("[CMD] All sound filters reset to Normal.")
                else:
                    k = "8d" if cmd_name == "eightd" else ("360" if cmd_name == "spatial" else cmd_name)
                    f[k] = not f[k]
                    st = "ON" if f[k] else "OFF"
                    print(f"[CMD] {cmd_name.upper()} filter is now {st}")

                await reload_current(DummyCtx())

            else:
                print(f"[CMD] Unknown command '{cmd_name}'. Type 'help' for command list.")

        except Exception as e:
            print(f"[CMD] Error: {e}")

@bot.command(name="connect", aliases=["join", "j"])
async def connect_cmd(ctx, *, channel_name: str = None):
    channel = None
    if channel_name:
        for vc_chan in ctx.guild.voice_channels:
            if channel_name.lower() in vc_chan.name.lower():
                channel = vc_chan
                break
        if not channel:
            return await safe_send(ctx, content=f"```ansi\n[1;31m❌ [VC MATCH ERROR][0m\nVoice channel matching [1;36m'{channel_name}'[0m not found.\n```")
    elif ctx.author.voice:
        channel = ctx.author.voice.channel
    else:
        return await safe_send(ctx, content="```ansi\n[1;31m❌ [VC JOIN ERROR][0m\nJoin a voice channel first or type: [1;32m!connect <channel_name>[0m\n```")

    vc = await ensure_unmuted_voice(ctx.guild, channel)
    ansi_content = (
        "```ansi\n"
        "[1;32m📡 [VC CONNECT SUCCESS][0m\n"
        "[1;34m🎙️ Channel:[0m [1;36m" + channel.name + "[0m\n"
        "[1;34m🔊 Status:[0m  [1;32mConnected, Unmuted & Undeafened[0m\n"
        "```"
    )
    await safe_send(ctx, content=ansi_content)

@bot.command(name="play", aliases=["p"])
async def play(ctx, *, query: str):
    if not ctx.author.voice:
        return await safe_send(ctx, content="```ansi\n[1;31m❌ [PLAY VOICE ERROR][0m\nJoin a voice channel first to play music!\n```")
    channel = ctx.author.voice.channel
    vc = await ensure_unmuted_voice(ctx.guild, channel)

    gid = ctx.guild.id

    if "spotify.com/track/" in query:
        msg = await safe_send(ctx, content="🔍 Resolving Spotify link...")
        resolved = await get_spotify_track_info(query)
        if resolved:
            query = resolved
        else:
            return await safe_edit_or_send(ctx, msg, content="❌ Could not resolve Spotify track.")

    msg = await safe_send(ctx, content=f"🔄 **Searching & loading:** `{query}`...")

    song_data = await extract_smart_audio(query)
    if not song_data:
        return await safe_edit_or_send(ctx, msg, content="❌ Could not find or download song.")

    song_data['requester'] = ctx.author

    vc = ctx.voice_client
    if vc.is_playing() or vc.is_paused():
        if gid not in playlist_tracks:
            playlist_tracks[gid] = []
        playlist_tracks[gid].append(song_data)
        ansi_content = (
            "```ansi\n"
            "[1;34m📥 [ADDED TO PLAYLIST QUEUE][0m\n"
            "[1;36m🎵 Title:   [0m[1;37m" + song_data['title'] + "[0m\n"
            "[1;36m⏱️ Length:  [0m[1;35m" + duration_fmt(song_data['duration']) + "[0m\n"
            "[1;36m👤 Requester:[0m[1;32m" + str(ctx.author.name) + "[0m\n"
            "```"
        )
        return await safe_edit_or_send(ctx, msg, content=ansi_content)

    current_songs[gid] = song_data
    if gid not in music_history:
        music_history[gid] = []
    music_history[gid].append(song_data)
    history_indices[gid] = len(music_history[gid]) - 1

    if gid not in playlist_tracks:
        playlist_tracks[gid] = []
    playlist_tracks[gid].append(song_data)
    playlist_indices[gid] = len(playlist_tracks[gid]) - 1

    source = make_source(gid, song_data['url'])
    song_data['last_update'] = time.time()
    vc.play(source, after=lambda e: play_next(ctx))

    mode_type = "⚡ Direct Stream" if not song_data['is_local'] else "📁 Local Fallback"
    ansi_content = (
        "```ansi\n"
        "[1;35m🎶 [NOW PLAYING][0m\n"
        "[1;36m🎵 Title:    [0m[1;32m" + song_data['title'] + "[0m\n"
        "[1;36m⏱️ Duration: [0m[1;33m" + duration_fmt(song_data['duration']) + "[0m\n"
        "[1;36m⚙️ Mode:     [0m[1;34m" + mode_type + "[0m\n"
        "[1;36m👤 Requested:[0m[1;37m" + str(ctx.author.name) + "[0m\n"
        "```\n" + song_data['webpage_url']
    )
    await safe_edit_or_send(ctx, msg, content=ansi_content)

@bot.command(name="skip", aliases=["s"])
async def skip(ctx):
    if ctx.voice_client and (ctx.voice_client.is_playing() or ctx.voice_client.is_paused()):
        ctx.voice_client.stop()
        ansi_content = (
            "```ansi\n"
            "\u001b[1;33m⏭️ [TRACK SKIPPED]\u001b[0m\n"
            "\u001b[1;37mLoading the next song in the queue...\u001b[0m\n"
            "```"
        )
        await safe_send(ctx, content=ansi_content)

@bot.command(name="pause")
async def pause(ctx):
    vc = ctx.voice_client
    if vc and vc.is_playing():
        vc.pause()
        ansi_content = (
            "```ansi\n"
            "\u001b[1;31m⏸️ [PLAYBACK PAUSED]\u001b[0m\n"
            "\u001b[1;37mType \u001b[1;32m!resume\u001b[1;37m to continue listening.\u001b[0m\n"
            "```"
        )
        await safe_send(ctx, content=ansi_content)

@bot.command(name="resume")
async def resume(ctx):
    vc = ctx.voice_client
    if vc and vc.is_paused():
        vc.resume()
        ansi_content = (
            "```ansi\n"
            "\u001b[1;32m▶️ [PLAYBACK RESUMED]\u001b[0m\n"
            "\u001b[1;37mContinuing audio stream...\u001b[0m\n"
            "```"
        )
        await safe_send(ctx, content=ansi_content)

@bot.command(name="stop")
async def stop(ctx):
    gid = ctx.guild.id
    music_queues[gid] = []
    playlist_tracks[gid] = []
    playlist_indices[gid] = -1
    current_songs.pop(gid, None)
    loop_states[gid] = False
    if ctx.voice_client:
        ctx.voice_client.stop()
        ansi_content = (
            "```ansi\n"
            "\u001b[1;31m⏹️ [STUDIO STOPPED]\u001b[0m\n"
            "\u001b[1;37mPlayback stopped and playlist queue has been cleared.\u001b[0m\n"
            "```"
        )
        await safe_send(ctx, content=ansi_content)

@bot.command(name="leave", aliases=["dc"])
async def leave(ctx):
    gid = ctx.guild.id
    music_queues.pop(gid, None)
    playlist_tracks.pop(gid, None)
    playlist_indices.pop(gid, None)
    current_songs.pop(gid, None)
    if ctx.voice_client:
        await ctx.voice_client.disconnect()
        ansi_content = (
            "```ansi\n"
            "\u001b[1;31m🚪 [DISCONNECTED]\u001b[0m\n"
            "\u001b[1;37mDisconnected from Voice Channel and cleared playlist.\u001b[0m\n"
            "```"
        )
        await safe_send(ctx, content=ansi_content)

@bot.command(name="queue", aliases=["q"])
async def queue_cmd(ctx):
    gid = ctx.guild.id
    p_list = playlist_tracks.get(gid, [])
    p_idx = playlist_indices.get(gid, -1)
    curr = current_songs.get(gid)
    if not curr and (not p_list or p_idx + 1 >= len(p_list)):
        return await safe_send(ctx, content="```ansi\n\u001b[1;33m⚠️ [QUEUE EMPTY]\u001b[0m\n\u001b[1;37mNo songs are currently queued.\u001b[0m\n```")
    desc = "```ansi\n"
    desc += "\u001b[1;35m📜 [SELFBOT MUSIC QUEUE]\u001b[0m\n"
    if curr:
        desc += "\u001b[1;32m▶️ Now Playing:\u001b[0m \u001b[1;37m" + curr['title'] + "\u001b[0m\n\n"
    if p_list and p_idx + 1 < len(p_list):
        desc += "\u001b[1;34m⏭️ Up Next:\u001b[0m\n"
        up_next = p_list[p_idx + 1 :]
        for i, s in enumerate(up_next[:6], 1):
            desc += "  \u001b[1;36m" + str(i) + ".\u001b[0m \u001b[1;37m" + s['title'] + "\u001b[0m \u001b[1;35m(" + duration_fmt(s['duration']) + ")\u001b[0m\n"
        if len(up_next) > 6:
            desc += "\n  \u001b[1;33m*+ " + str(len(up_next) - 6) + " more track(s) in queue*\u001b[0m\n"
    desc += "```"
    await safe_send(ctx, content=desc)

@bot.command(name="loop")
async def loop_cmd(ctx):
    gid = ctx.guild.id
    loop_states[gid] = not loop_states.get(gid, False)
    st = "ENABLED 🔁" if loop_states[gid] else "DISABLED 🛑"
    color = "\u001b[1;32m" if loop_states[gid] else "\u001b[1;31m"
    ansi_content = (
        "```ansi\n"
        "🔁 [LOOP MODE CHANGED]\n"
        "Loop state: " + color + st + "\u001b[0m\n"
        "```"
    )
    await safe_send(ctx, content=ansi_content)

@bot.command(name="volume", aliases=["vol"])
async def vol_cmd(ctx, level: int = None):
    gid = ctx.guild.id
    if level is None:
        cur = int(volumes.get(gid, 1.0) * 100)
        ansi_content = (
            "```ansi\n"
            "🔊 [VOLUME LEVEL]\n"
            "Current Volume: \u001b[1;36m" + str(cur) + "%\u001b[0m\n"
            "\u001b[1;34m" + volume_bar(cur) + "\u001b[0m\n"
            "```"
        )
        return await safe_send(ctx, content=ansi_content)
    new_vol = max(0.0, min(2.0, level / 100.0))
    volumes[gid] = new_vol
    if ctx.voice_client and ctx.voice_client.source:
        ctx.voice_client.source.volume = new_vol ** 2
    ansi_content = (
        "```ansi\n"
        "🔊 [VOLUME CHANGED]\n"
        "Volume set to:  \u001b[1;32m" + str(level) + "%\u001b[0m\n"
        "\u001b[1;34m" + volume_bar(level) + "\u001b[0m\n"
        "```"
    )
    await safe_send(ctx, content=ansi_content)

# ─── AUDIO FILTERS ───
@bot.command(name="bass")
async def bass_cmd(ctx):
    gid = ctx.guild.id
    f = get_filters(gid)
    f['bass'] = not f['bass']
    st = "ENABLED 🎸" if f['bass'] else "DISABLED ❌"
    color = "\u001b[1;32m" if f['bass'] else "\u001b[1;31m"
    await safe_send(ctx, content=f"```ansi\n🎸 [BASS BOOST]\nStatus: {color}{st}\u001b[0m\n```")
    await reload_current(ctx)

@bot.command(name="lofi")
async def lofi_cmd(ctx):
    gid = ctx.guild.id
    f = get_filters(gid)
    f['lofi'] = not f['lofi']
    st = "ENABLED ☕" if f['lofi'] else "DISABLED ❌"
    color = "\u001b[1;32m" if f['lofi'] else "\u001b[1;31m"
    await safe_send(ctx, content=f"```ansi\n☕ [LOFI MODE]\nStatus: {color}{st}\u001b[0m\n```")
    await reload_current(ctx)

@bot.command(name="8d", aliases=["eightd"])
async def eightd_cmd(ctx):
    gid = ctx.guild.id
    f = get_filters(gid)
    f['8d'] = not f['8d']
    st = "ENABLED 🎧" if f['8d'] else "DISABLED ❌"
    color = "\u001b[1;32m" if f['8d'] else "\u001b[1;31m"
    await safe_send(ctx, content=f"```ansi\n🎧 [8D SPATIAL SURROUND]\nStatus: {color}{st}\u001b[0m\n```")
    await reload_current(ctx)

@bot.command(name="360", aliases=["spatial"])
async def spatial_cmd(ctx):
    gid = ctx.guild.id
    f = get_filters(gid)
    f['360'] = not f['360']
    st = "ENABLED 🏛️" if f['360'] else "DISABLED ❌"
    color = "\u001b[1;32m" if f['360'] else "\u001b[1;31m"
    await safe_send(ctx, content=f"```ansi\n🏛️ [360° SURROUND]\nStatus: {color}{st}\u001b[0m\n```")
    await reload_current(ctx)

@bot.command(name="cinema")
async def cinema_cmd(ctx):
    gid = ctx.guild.id
    f = get_filters(gid)
    f['cinema'] = not f['cinema']
    st = "ENABLED 🎬" if f['cinema'] else "DISABLED ❌"
    color = "\u001b[1;32m" if f['cinema'] else "\u001b[1;31m"
    await safe_send(ctx, content=f"```ansi\n🎬 [DOLBY IMAX CINEMA]\nStatus: {color}{st}\u001b[0m\n```")
    await reload_current(ctx)

@bot.command(name="vocal")
async def vocal_cmd(ctx):
    gid = ctx.guild.id
    f = get_filters(gid)
    f['vocal'] = not f['vocal']
    st = "ENABLED 🎙️" if f['vocal'] else "DISABLED ❌"
    color = "\u001b[1;32m" if f['vocal'] else "\u001b[1;31m"
    await safe_send(ctx, content=f"```ansi\n🎙️ [VOCAL BOOST]\nStatus: {color}{st}\u001b[0m\n```")
    await reload_current(ctx)

@bot.command(name="reset")
async def reset_cmd(ctx):
    gid = ctx.guild.id
    f = get_filters(gid)
    for k in f:
        f[k] = False
    await safe_send(ctx, content="```ansi\n🎵 [AUDIO FILTERS RESET]\nAll filters returned to \u001b[1;32mNormal\u001b[0m.\n```")
    await reload_current(ctx)

@bot.command(name="help", aliases=["h", "commands"])
async def help_cmd(ctx):
    ansi_help = (
        "```ansi\n"
        "\u001b[1;35m═══════════════════════════════════════════════════\u001b[0m\n"
        "            \u001b[1;36m🎵 SELFBOT MUSIC STUDIO HELP 🎵\u001b[0m\n"
        "\u001b[1;35m═══════════════════════════════════════════════════\u001b[0m\n"
        "\u001b[1;33m🎶 [MUSIC CONTROLS]\u001b[0m\n"
        "  \u001b[1;32m!play <song> / !p\u001b[0m  \u001b[1;37m- Play song from YouTube or Spotify\u001b[0m\n"
        "  \u001b[1;32m!skip / !s       \u001b[0m  \u001b[1;37m- Skip current song\u001b[0m\n"
        "  \u001b[1;32m!pause           \u001b[0m  \u001b[1;37m- Pause music playback\u001b[0m\n"
        "  \u001b[1;32m!resume          \u001b[0m  \u001b[1;37m- Resume music playback\u001b[0m\n"
        "  \u001b[1;32m!stop            \u001b[0m  \u001b[1;37m- Stop music & clear playlist\u001b[0m\n"
        "  \u001b[1;32m!leave / !dc     \u001b[0m  \u001b[1;37m- Disconnect from Voice Channel\u001b[0m\n"
        "  \u001b[1;32m!queue / !q      \u001b[0m  \u001b[1;37m- Show current queue list\u001b[0m\n"
        "  \u001b[1;32m!loop            \u001b[0m  \u001b[1;37m- Toggle loop repeat mode\u001b[0m\n"
        "  \u001b[1;32m!volume <0-200>  \u001b[0m  \u001b[1;37m- Change playback volume\u001b[0m\n"
        "\n"
        "\u001b[1;33m🎛️ [STUDIO AUDIO FILTERS]\u001b[0m\n"
        "  \u001b[1;34m!bass   \u001b[0m \u001b[1;37m- 🎸 Deep Studio Bass Boost\u001b[0m\n"
        "  \u001b[1;34m!lofi   \u001b[0m \u001b[1;37m- ☕ LoFi Mode (Slowed + Reverb)\u001b[0m\n"
        "  \u001b[1;34m!8d     \u001b[0m \u001b[1;37m- 🎧 8D Orbiting Spatial Surround\u001b[0m\n"
        "  \u001b[1;34m!360    \u001b[0m \u001b[1;37m- 🏛️ 360° Panoramic Surround Hall\u001b[0m\n"
        "  \u001b[1;34m!cinema \u001b[0m \u001b[1;37m- 🎬 Dolby IMAX Cinema Surround\u001b[0m\n"
        "  \u001b[1;34m!vocal  \u001b[0m \u001b[1;37m- 🎙️ Studio Vocal Enhancer Boost\u001b[0m\n"
        "  \u001b[1;34m!reset  \u001b[0m \u001b[1;37m- 🎵 Turn off all active filters\u001b[0m\n"
        "\u001b[1;35m═══════════════════════════════════════════════════\u001b[0m\n"
        "\u001b[1;32m💡 Tip:\u001b[0m \u001b[1;37mCommands work in text channels and VC text chats!\u001b[0m\n"
        "```"
    )
    await safe_send(ctx, content=ansi_help)

if __name__ == "__main__":
    if "--gui" in sys.argv or "-gui" in sys.argv:
        import subprocess
        gui_path = os.path.join(os.path.dirname(__file__), "selfbot_music_gui.py")
        subprocess.run([sys.executable, gui_path])
        sys.exit(0)

    # Clean token (remove quotes if copied from LocalStorage)
    USER_TOKEN = USER_TOKEN.strip().strip('"').strip("'")

    if USER_TOKEN == "YOUR_USER_ACCOUNT_TOKEN_HERE" or not USER_TOKEN or len(USER_TOKEN) < 20:
        print("\n" + "=" * 65)
        print("ERROR: YOU NEED TO PUT YOUR USER ACCOUNT TOKEN IN THE SCRIPT!")
        print("=" * 65)
        print("1. Open selfbot_music.py in Notepad / VS Code")
        print("2. Go to Line 33:")
        print("   USER_TOKEN = \"your_real_discord_token_here\"")
        print("3. Replace with your active User Account Token")
        print("4. Save the file and run python selfbot_music.py again!")
        print("=" * 65 + "\n")
        sys.exit(1)

    try:
        bot.run(USER_TOKEN)
    except discord.errors.LoginFailure:
        print("\n" + "=" * 65)
        print("LOGIN FAILED: INVALID OR EXPIRED TOKEN!")
        print("=" * 65)
        print("The token on Line 33 is expired, invalid, or incorrect.")
        print("Please copy your fresh Discord User Token and update Line 33:")
        print("USER_TOKEN = \"your_fresh_discord_token_here\"")
        print("=" * 65 + "\n")
    except Exception as e:
        print(f"\nUnexpected startup error: {e}\n")
