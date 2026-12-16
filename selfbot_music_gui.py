import os
import sys
import json
import time
import asyncio
import threading
import ctypes
import webview

# Hide Windows console window if opened
try:
    wh = ctypes.windll.kernel32.GetConsoleWindow()
    if wh:
        ctypes.windll.user32.ShowWindow(wh, 0) # 0 = SW_HIDE
except Exception:
    pass

# Import core selfbot logic from selfbot_music
try:
    import selfbot_music
    from selfbot_music import (
        bot, USER_TOKEN, COMMAND_PREFIX, extract_smart_audio, extract_playlist_items,
        make_source, play_next, current_songs, music_queues, music_history, history_indices,
        playlist_tracks, playlist_indices, loop_states, volumes, get_filters, reload_current,
        safe_send, safe_edit_or_send, duration_fmt, cleanup_local_file, get_spotify_track_info,
        ensure_unmuted_voice, purge_all_temp_audio
    )
except ImportError as e:
    print(f"Error importing selfbot_music: {e}")
    sys.exit(1)

HTML_FILE_PATH = os.path.join(os.path.dirname(__file__), "gui_template.html")

pending_logs = []

class LogCapture:
    def __init__(self, original_stdout):
        self.original_stdout = original_stdout

    def write(self, text):
        if self.original_stdout:
            try:
                self.original_stdout.write(text)
            except Exception:
                pass
        if text and text.strip():
            pending_logs.append(text.strip())

    def flush(self):
        if self.original_stdout:
            try:
                self.original_stdout.flush()
            except Exception:
                pass

if sys.stdout is not None:
    sys.stdout = LogCapture(sys.stdout)
else:
    sys.stdout = LogCapture(None)

global_window = None

class JSBridge:
    OWNER_USER_ID = 1024702383919480944
    PRIMARY_GUILD_ID = 1503334182498205819
    TARGET_VC_IDS = {
        1506860975435813016, 1506861674764832798, 1523642827911725117,
        1504268901687492608, 1503992824142757928, 1503334183953633370,
        1503334183718617168, 1503334183718617167, 1503334183718617166,
        1523641958063669269, 1503334183718617164, 1503334183718617165
    }

    def __init__(self, loop):
        self.loop = loop

    def get_active_ctx_info(self):
        # 1. ALWAYS check where YOU (Owner 1024702383919480944) are sitting FIRST across all servers
        for g in bot.guilds:
            mem = g.get_member(self.OWNER_USER_ID)
            if mem and mem.voice and mem.voice.channel:
                return g, mem.voice.channel
            if hasattr(g, '_voice_states') and self.OWNER_USER_ID in g._voice_states:
                vs = g._voice_states[self.OWNER_USER_ID]
                if vs and vs.channel:
                    return g, vs.channel

        # 2. Check if ANY user is sitting inside one of your target VCs
        for g in bot.guilds:
            for vcid in self.TARGET_VC_IDS:
                ch = g.get_channel(vcid)
                if ch and isinstance(ch, discord.VoiceChannel) and len(ch.members) > 0:
                    return g, ch

        # 3. Check where selfbot is currently connected
        for g in bot.guilds:
            if g.voice_client and g.voice_client.channel:
                return g, g.voice_client.channel
            mem = g.get_member(bot.user.id) if bot.user else None
            if mem and mem.voice and mem.voice.channel:
                return g, mem.voice.channel

        # 4. Check Target Guild (1503334182498205819) target VCs
        target_guild = bot.get_guild(self.PRIMARY_GUILD_ID)
        if target_guild:
            for vcid in self.TARGET_VC_IDS:
                ch = target_guild.get_channel(vcid)
                if ch and isinstance(ch, discord.VoiceChannel):
                    return target_guild, ch

        # 5. Fallback to first available VC
        for g in ([target_guild] if target_guild else []) + list(bot.guilds):
            if g and g.voice_channels:
                return g, g.voice_channels[0]

        return None, None

    def play(self, query):
        print(f"\n[GUI ACTION] Play requested for: '{query}'")
        async def _async_play():
            try:
                target_query = query
                guild, channel = self.get_active_ctx_info()
                if not channel:
                    print("[GUI ERROR] No Voice Channel found! Join a VC in Discord first.")
                    return

                gid = guild.id
                try:
                    vc = await ensure_unmuted_voice(guild, channel)
                    print(f"[GUI] Voice Channel Connected: {channel.name}")
                except Exception as e:
                    print(f"[GUI ERROR] Voice connection failed: {e}")
                    return

                # Check if query is a Playlist (YouTube / Spotify)
                playlist_items = await extract_playlist_items(target_query)
                if playlist_items and len(playlist_items) > 1:
                    print(f"[PLAYLIST] Playing 1st track & loading {len(playlist_items)} playlist tracks into UI...")
                    first_song = await extract_smart_audio(playlist_items[0]['query'], gid)
                    if first_song:
                        full_p_tracks = [first_song]
                        for item in playlist_items[1:]:
                            full_p_tracks.append({
                                'title': item['title'],
                                'query': item['query'],
                                'duration': 0,
                                'is_playlist_placeholder': True
                            })
                        playlist_tracks[gid] = full_p_tracks
                        playlist_indices[gid] = 0

                        if vc.is_playing() or vc.is_paused():
                            curr = current_songs.get(gid)
                            if curr:
                                curr['is_going_back'] = True
                            vc.stop()
                            await asyncio.sleep(0.2)

                        current_songs[gid] = first_song
                        if gid not in music_history: music_history[gid] = []
                        music_history[gid].append(first_song)
                        history_indices[gid] = len(music_history[gid]) - 1
                        source = make_source(gid, first_song['url'])
                        first_song['last_update'] = time.time()
                        class DummyCtx:
                            def __init__(self):
                                self.guild = guild
                                self.voice_client = vc
                                self.author = bot.user
                            async def send(self, *a, **k): pass
                        vc.play(source, after=lambda e: play_next(DummyCtx()))
                        print(f"🎶 [GUI] Now Playing 1st Playlist Track: '{first_song['title']}' in {channel.name}")
                        print(f"[PLAYLIST QUEUE] Successfully loaded {len(full_p_tracks)} playlist tracks in UI!")
                        return

                print(f"[GUI DEBUG] Loading track: '{target_query}'...")
                song_data = await extract_smart_audio(target_query, gid)
                if not song_data:
                    print("[GUI ERROR] Could not extract audio track.")
                    return

                if gid not in playlist_tracks: playlist_tracks[gid] = []
                playlist_tracks[gid].append(song_data)

                if vc.is_playing() or vc.is_paused():
                    print(f"[GUI] Added to Playlist: '{song_data['title']}'")
                else:
                    playlist_indices[gid] = len(playlist_tracks[gid]) - 1
                    current_songs[gid] = song_data
                    if gid not in music_history: music_history[gid] = []
                    music_history[gid].append(song_data)
                    history_indices[gid] = len(music_history[gid]) - 1
                    source = make_source(gid, song_data['url'])
                    song_data['last_update'] = time.time()
                    class DummyCtx:
                        def __init__(self):
                            self.guild = guild
                            self.voice_client = vc
                            self.author = bot.user
                        async def send(self, *a, **k): pass
                    vc.play(source, after=lambda e: play_next(DummyCtx()))
                    print(f"🎶 [GUI] Now Playing: '{song_data['title']}' in {channel.name}")
            except Exception as ex:
                print(f"[GUI PLAY ERROR] {ex}")
                import traceback
                traceback.print_exc()

        asyncio.run_coroutine_threadsafe(_async_play(), self.loop)

    def connect_vc(self):
        async def _async_connect():
            guild, channel = self.get_active_ctx_info()
            if not channel:
                print("[GUI ERROR] No Voice Channel found! Join a VC in Discord first.")
                return
            vc = await ensure_unmuted_voice(guild, channel)
            print(f"[GUI] Connected & Unmuted in Voice Channel: 🎙️ {channel.name} ({guild.name})")
        asyncio.run_coroutine_threadsafe(_async_connect(), self.loop)

    def skip(self):
        async def _async_skip():
            guild, _ = self.get_active_ctx_info()
            if guild:
                gid = guild.id
                p_list = playlist_tracks.get(gid, [])
                p_idx = playlist_indices.get(gid, 0)
                if p_list and p_idx + 1 < len(p_list):
                    self.play_queue_index(p_idx + 1)
                elif guild.voice_client:
                    guild.voice_client.stop()
                    print("[GUI] Skipped track.")
        asyncio.run_coroutine_threadsafe(_async_skip(), self.loop)

    def play_queue_index(self, index):
        async def _async_play_idx():
            guild, channel = self.get_active_ctx_info()
            if not guild or not channel:
                print("[GUI ERROR] No active Guild or Voice Channel found! Join a VC in Discord first.")
                return

            gid = guild.id
            idx = int(index)
            p_list = playlist_tracks.get(gid, [])
            if 0 <= idx < len(p_list):
                target_song = p_list[idx]
                if target_song.get('is_playlist_placeholder'):
                    real_song = await extract_smart_audio(target_song['query'], gid)
                    if real_song:
                        p_list[idx] = real_song
                        target_song = real_song

                # Auto-connect & unmute in user's Voice Channel
                vc = await ensure_unmuted_voice(guild, channel)
                if not vc:
                    print("[GUI ERROR] Could not connect to Voice Channel!")
                    return

                playlist_indices[gid] = idx
                curr_song = current_songs.get(gid)
                if curr_song:
                    curr_song['is_reloading'] = True

                if vc.is_playing() or vc.is_paused():
                    vc.stop()
                    await asyncio.sleep(0.3)

                current_songs[gid] = target_song
                if gid not in music_history: music_history[gid] = []
                music_history[gid].append(target_song)
                history_indices[gid] = len(music_history[gid]) - 1

                source = make_source(gid, target_song['url'])
                target_song['last_update'] = time.time()

                class DummyCtx:
                    def __init__(self):
                        self.guild = guild
                        self.voice_client = vc
                        self.author = bot.user
                    async def send(self, *a, **k): pass

                try:
                    vc.play(source, after=lambda e: play_next(DummyCtx()))
                except Exception as ex:
                    print(f"[GUI RETRY PLAY] Retrying play in 200ms: {ex}")
                    await asyncio.sleep(0.2)
                    if vc.is_playing(): vc.stop()
                    await asyncio.sleep(0.1)
                    vc.play(source, after=lambda e: play_next(DummyCtx()))

                await asyncio.sleep(0.2)
                if curr_song: curr_song.pop('is_reloading', None)
                print(f"🎶 [GUI] Now Playing Selected Playlist Track [{idx+1}/{len(p_list)}]: '{target_song['title']}' in {channel.name}")
        asyncio.run_coroutine_threadsafe(_async_play_idx(), self.loop)

    def reorder_playlist(self, from_index, to_index):
        async def _async_reorder():
            guild, _ = self.get_active_ctx_info()
            if guild:
                gid = guild.id
                p_list = playlist_tracks.get(gid, [])
                from_idx, to_idx = int(from_index), int(to_index)
                if 0 <= from_idx < len(p_list) and 0 <= to_idx < len(p_list) and from_idx != to_idx:
                    item = p_list.pop(from_idx)
                    p_list.insert(to_idx, item)
                    
                    # Synchronize active playlist index with currently playing song object
                    curr_song = current_songs.get(gid)
                    if curr_song:
                        new_idx = -1
                        for i, track in enumerate(p_list):
                            if track.get('title') == curr_song.get('title') or track.get('query') == curr_song.get('query'):
                                new_idx = i
                                break
                        if new_idx != -1:
                            playlist_indices[gid] = new_idx
                    print(f"🔀 [GUI] Reordered Playlist: Track moved from #{from_idx+1} to #{to_idx+1}. Active index: {playlist_indices.get(gid)}")
        asyncio.run_coroutine_threadsafe(_async_reorder(), self.loop)

    def pause(self):
        async def _async_pause():
            guild, _ = self.get_active_ctx_info()
            if guild and guild.voice_client and guild.voice_client.is_playing():
                guild.voice_client.pause()
                gid = guild.id
                song = current_songs.get(gid)
                if song and 'last_update' in song:
                    song['pause_elapsed'] = time.time() - song['last_update']
                print("[GUI] Playback paused.")
        asyncio.run_coroutine_threadsafe(_async_pause(), self.loop)

    def resume(self):
        async def _async_resume():
            guild, _ = self.get_active_ctx_info()
            if guild and guild.voice_client and guild.voice_client.is_paused():
                guild.voice_client.resume()
                gid = guild.id
                song = current_songs.get(gid)
                if song and 'pause_elapsed' in song:
                    song['last_update'] = time.time() - song['pause_elapsed']
                    song.pop('pause_elapsed', None)
                print("[GUI] Playback resumed.")
        asyncio.run_coroutine_threadsafe(_async_resume(), self.loop)

    def stop(self):
        async def _async_stop():
            guild, _ = self.get_active_ctx_info()
            if guild:
                gid = guild.id
                music_queues[gid] = []
                playlist_tracks[gid] = []
                playlist_indices[gid] = -1
                prev_s = current_songs.pop(gid, None)
                if prev_s: cleanup_local_file(prev_s)
                if guild.voice_client:
                    guild.voice_client.stop()
                print("[GUI] Stopped playback & cleared playlist.")
        asyncio.run_coroutine_threadsafe(_async_stop(), self.loop)

    def leave(self):
        async def _async_leave():
            guild, _ = self.get_active_ctx_info()
            if guild:
                gid = guild.id
                music_queues[gid] = []
                playlist_tracks[gid] = []
                playlist_indices[gid] = -1
                prev_s = current_songs.pop(gid, None)
                if prev_s: cleanup_local_file(prev_s)
                if guild.voice_client:
                    await guild.voice_client.disconnect()
                purge_all_temp_audio()
                print("[GUI] Disconnected from VC & completely cleared playlist.")
        asyncio.run_coroutine_threadsafe(_async_leave(), self.loop)

    def prev_song(self):
        async def _async_prev():
            guild, _ = self.get_active_ctx_info()
            if guild:
                gid = guild.id
                p_list = playlist_tracks.get(gid, [])
                p_idx = playlist_indices.get(gid, 0)
                
                if p_list and p_idx > 0:
                    target_idx = p_idx - 1
                    self.play_queue_index(target_idx)
                elif current_songs.get(gid):
                    curr_song = current_songs[gid]
                    curr_song['is_going_back'] = True
                    if guild.voice_client and (guild.voice_client.is_playing() or guild.voice_client.is_paused()):
                        guild.voice_client.stop()
                        await asyncio.sleep(0.2)
                    source = make_source(gid, curr_song['url'])
                    curr_song['last_update'] = time.time()
                    class DummyCtx:
                        def __init__(self):
                            self.guild = guild
                            self.voice_client = guild.voice_client
                            self.author = bot.user
                        async def send(self, *a, **k): pass
                    guild.voice_client.play(source, after=lambda e: play_next(DummyCtx()))
                    await asyncio.sleep(0.3)
                    curr_song.pop('is_going_back', None)
                    print(f"⏮️ [GUI] Restarted current track: '{curr_song['title']}'")
        asyncio.run_coroutine_threadsafe(_async_prev(), self.loop)

    def seek(self, seconds):
        async def _async_seek():
            guild, _ = self.get_active_ctx_info()
            if guild and guild.voice_client:
                gid = guild.id
                song = current_songs.get(gid)
                if song:
                    seek_sec = float(seconds)
                    song['is_seeking'] = True
                    song['is_reloading'] = True
                    if guild.voice_client.is_playing() or guild.voice_client.is_paused():
                        guild.voice_client.stop()
                    source = make_source(gid, song['url'], seek_seconds=seek_sec)
                    song['last_update'] = time.time() - seek_sec
                    class DummyCtx:
                        def __init__(self):
                            self.guild = guild
                            self.voice_client = guild.voice_client
                            self.author = bot.user
                        async def send(self, *a, **k): pass
                    guild.voice_client.play(source, after=lambda e: play_next(DummyCtx()))
                    await asyncio.sleep(0.5)
                    song.pop('is_seeking', None)
                    song.pop('is_reloading', None)
                    print(f"[GUI] Seeked track to {seek_sec:.1f}s")
        asyncio.run_coroutine_threadsafe(_async_seek(), self.loop)

    def set_volume(self, val):
        async def _async_vol():
            guild, _ = self.get_active_ctx_info()
            level = int(val)
            new_vol = max(0.0, min(2.0, level / 100.0))
            if guild:
                gid = guild.id
                volumes[gid] = new_vol
                if guild.voice_client and guild.voice_client.source:
                    guild.voice_client.source.volume = new_vol
            print(f"🔊 [GUI] Volume updated to {level}%")
        asyncio.run_coroutine_threadsafe(_async_vol(), self.loop)

    def toggle_filter(self, filter_name):
        async def _async_filter():
            guild, _ = self.get_active_ctx_info()
            if guild:
                gid = guild.id
                filters = get_filters(gid)
                filters[filter_name] = not filters[filter_name]
                st = "ON" if filters[filter_name] else "OFF"
                print(f"[GUI] Filter '{filter_name.upper()}' is now {st}")
                class DummyCtx:
                    def __init__(self):
                        self.guild = guild
                        self.voice_client = guild.voice_client
                        self.author = bot.user
                    async def send(self, *a, **k): pass
                await reload_current(DummyCtx())
        asyncio.run_coroutine_threadsafe(_async_filter(), self.loop)

    def reset_filters(self):
        async def _async_reset():
            guild, _ = self.get_active_ctx_info()
            if guild:
                gid = guild.id
                filters = get_filters(gid)
                for k in filters: filters[k] = False
                print("[GUI] All sound filters reset to Normal.")
                class DummyCtx:
                    def __init__(self):
                        self.guild = guild
                        self.voice_client = guild.voice_client
                        self.author = bot.user
                    async def send(self, *a, **k): pass
                await reload_current(DummyCtx())
        asyncio.run_coroutine_threadsafe(_async_reset(), self.loop)

login_failed_error = False

async def state_sync_loop(bridge):
    global pending_logs, global_window, login_failed_error
    while True:
        try:
            await asyncio.sleep(0.8)
            if not global_window:
                continue
            active_guild, _ = bridge.get_active_ctx_info()
            current_song = None
            is_playing = False
            p_list = []
            p_idx = -1
            f_map = {}

            if active_guild:
                gid = active_guild.id
                song_obj = current_songs.get(gid)
                is_paused = False
                if active_guild.voice_client:
                    is_playing = active_guild.voice_client.is_playing()
                    is_paused = active_guild.voice_client.is_paused()
                
                if song_obj:
                    current_song = dict(song_obj)
                    if is_paused and 'pause_elapsed' in song_obj:
                        current_song['elapsed'] = song_obj['pause_elapsed']
                    elif 'last_update' in song_obj:
                        current_song['elapsed'] = time.time() - song_obj['last_update']
                p_list = playlist_tracks.get(gid, [])
                p_idx = playlist_indices.get(gid, -1)
                f_map = get_filters(gid)

            logs_to_send = list(pending_logs)
            pending_logs.clear()

            bot_user_str = str(bot.user) if bot.user else ("❌ LOGIN FAILED: Invalid/Expired Token" if login_failed_error else "Not logged in")

            state = {
                'bot_ready': bot.is_ready(),
                'bot_user': bot_user_str,
                'current_song': current_song,
                'is_playing': is_playing,
                'queue': p_list,
                'playlist_index': p_idx,
                'filters': f_map,
                'logs': logs_to_send
            }
            js_code = f"updateUIState({json.dumps(state)});"
            global_window.evaluate_js(js_code)
        except Exception:
            pass

async def main_async(bridge):
    global login_failed_error
    bot_task = asyncio.create_task(bot.start(USER_TOKEN))
    sync_task = asyncio.create_task(state_sync_loop(bridge))
    try:
        await asyncio.gather(bot_task, sync_task)
    except discord.errors.LoginFailure:
        login_failed_error = True
        print("\n[GUI ERROR] ❌ LOGIN FAILED: INVALID OR EXPIRED TOKEN!")
        print("[GUI ERROR] Please get a fresh Discord User Token and update USER_TOKEN in selfbot_music.py!\n")
    except Exception as ex:
        print(f"\n[GUI ERROR] Bot startup error: {ex}\n")

def start_asyncio_thread(loop, bridge):
    asyncio.set_event_loop(loop)
    loop.run_until_complete(main_async(bridge))

if __name__ == "__main__":
    print("[GUI] Launching Cyberpunk Music Studio Dashboard v3.0...")
    
    main_loop = asyncio.new_event_loop()
    js_bridge = JSBridge(main_loop)

    # Launch PyWebView Window
    global_window = webview.create_window(
        title="🎵 Selfbot Music Studio Ultimate Dashboard",
        url=HTML_FILE_PATH,
        js_api=js_bridge,
        width=1340,
        height=880,
        min_size=(1120, 680),
        resizable=True,
        background_color="#070913"
    )

    # Start Asyncio bot background thread
    bot_thread = threading.Thread(target=start_asyncio_thread, args=(main_loop, js_bridge), daemon=True)
    bot_thread.start()

    # Run PyWebView GUI Main Loop
    webview.start(debug=False)
