from playwright.sync_api import Error as PlaywrightError

PLAYER_URL = "https://huddleflix.example/"

PLAYER = """<!doctype html>
<title>HuddleFlix Player</title>
<style>
  html, body { margin: 0; padding: 0; width: 100%; height: 100%; overflow: hidden; background: #000; }
  iframe { position: fixed; inset: 0; width: 100%; height: 100%; border: 0; display: block; }
</style>
<body>
<iframe id="movie" allow="autoplay; fullscreen" allowfullscreen></iframe>
"""


def _block_popup(popup):
    try:
        popup.close()
    except PlaywrightError:
        pass


def _video_state(player):
    state = "idle"
    for frame in player.frames:
        if frame == player.main_frame:
            continue
        try:
            result = frame.evaluate("""() => {
                const videos = [...document.querySelectorAll('video')];
                if (videos.some(v => !v.paused && !v.ended && v.currentTime > 0)) return 'playing';
                if (videos.some(v => !v.paused && !v.ended)) return 'buffering';
                return 'idle';
            }""")
            if result == "playing":
                return "playing"
            if result == "buffering":
                state = "buffering"
        except PlaywrightError:
            continue
    return state


def open_player(browser):
    player = browser.new_page()
    player.on("popup", _block_popup)
    player.add_init_script("window.open = () => null;")
    player.route(PLAYER_URL, lambda route: route.fulfill(content_type="text/html", body=PLAYER))
    player.goto(PLAYER_URL)
    return player


def play_movie(player, url, max_clicks=8):
    frame = player.locator("#movie")
    frame.evaluate(
        """(el, url) => new Promise(resolve => {
            const done = () => resolve();
            el.addEventListener('load', done, { once: true });
            setTimeout(done, 5000);
            el.src = url;
        })""",
        url,
    )
    player.wait_for_timeout(1500)
    for _ in range(max_clicks):
        state = _video_state(player)
        if state == "playing":
            return True
        if state == "idle":
            player.bring_to_front()
            frame.click()
        for _ in range(4):
            player.wait_for_timeout(500)
            if _video_state(player) == "playing":
                return True
    print(f"Warning: playback not confirmed after {max_clicks} clicks")
    return False


def _with_video(player, script, arg=None):
    for frame in player.frames:
        if frame == player.main_frame:
            continue
        try:
            result = frame.evaluate(script, arg)
            if result is not None:
                return result
        except PlaywrightError:
            continue
    return None


def pause_movie(player):
    return bool(_with_video(player, """() => {
        const v = document.querySelector('video');
        if (!v) return null;
        v.pause();
        return true;
    }"""))


def resume_movie(player):
    return bool(_with_video(player, """async () => {
        const v = document.querySelector('video');
        if (!v) return null;
        await v.play();
        return true;
    }"""))


def seek_movie(player, seconds):
    return _with_video(player, """(delta) => {
        const v = document.querySelector('video');
        if (!v) return null;
        const end = Number.isFinite(v.duration) ? v.duration : v.currentTime + Math.max(0, delta);
        v.currentTime = Math.max(0, Math.min(end, v.currentTime + delta));
        return Math.round(v.currentTime);
    }""", seconds)


def toggle_movie(player):
    return _with_video(player, """async () => {
        const v = document.querySelector('video');
        if (!v) return null;
        if (v.paused) await v.play();
        else v.pause();
        return { playing: !v.paused, pos: Math.round(v.currentTime) };
    }""")


def change_volume(player, delta):
    return _with_video(player, """(d) => {
        const v = document.querySelector('video');
        if (!v) return null;
        v.muted = false;
        v.volume = Math.max(0, Math.min(1, v.volume + d / 100));
        return Math.round(v.volume * 100);
    }""", delta)


def stop_movie(player):
    player.locator("#movie").evaluate("frame => frame.src = 'about:blank'")
