import os
import queue
import re
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv
from playwright.sync_api import sync_playwright
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

from movies import find_movie, find_video
from player import (
    change_volume,
    open_player,
    pause_movie,
    play_movie,
    resume_movie,
    seek_movie,
    stop_movie,
    toggle_movie,
)

load_dotenv()
app = App(token=os.environ["SLACK_USER_TOKEN"])
MY_ID = os.environ["HUDDLEFLIX_USER_ID"]

CLIENT_URL = re.sub(r"/[CG]\w+/?$", "", os.environ["SLACK_CLIENT_URL"])

PROFILE = Path(__file__).with_name("slack-profile")

jobs = queue.Queue()


BUTTON_ACTIONS = {
    "hf_back": ("backward", "10"),
    "hf_fwd": ("forward", "10"),
    "hf_toggle": ("toggle", ""),
    "hf_vol_down": ("vol", "-10"),
    "hf_vol_up": ("vol", "10"),
    "hf_leave": ("leave", ""),
}


def player_card(film, user_id, playing=True, volume=100, pos=None, stopped=False):
    year = (film.get("release_date") or "")[:4]
    runtime = f"{film['runtime'] // 60}h {film['runtime'] % 60}m" if film.get("runtime") else ""
    genres = ", ".join(g["name"] for g in (film.get("genres") or [])[:3])
    meta = " · ".join(x for x in (year, runtime, genres) if x)
    section = {
        "type": "section",
        "text": {"type": "mrkdwn", "text": f"*{film['title']}*\n{meta}".strip()},
    }
    if film.get("poster_path"):
        section["accessory"] = {
            "type": "image",
            "image_url": f"https://image.tmdb.org/t/p/w200{film['poster_path']}",
            "alt_text": film["title"],
        }
    blocks = [
        section,
        {"type": "context", "elements": [{"type": "mrkdwn", "text": f"Added by <@{user_id}>"}]},
    ]
    if stopped:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": "Stopped · Left the huddle"}]})
        return blocks

    toggle_btn = {
        "type": "button",
        "action_id": "hf_toggle",
        "text": {"type": "plain_text", "text": "⏸️" if playing else "▶️", "emoji": True},
    }
    if playing:
        toggle_btn["style"] = "primary"

    footer = f"Volume: {volume}% · Host: <@{user_id}>"
    if pos is not None:
        footer = f"At: {timedelta(seconds=pos)} · {footer}"

    blocks.extend([
        {
            "type": "actions",
            "block_id": "hf_row1",
            "elements": [
                {"type": "button", "action_id": "hf_back", "text": {"type": "plain_text", "text": "⏪ -10s", "emoji": True}},
                toggle_btn,
                {"type": "button", "action_id": "hf_fwd", "text": {"type": "plain_text", "text": "⏩ +10s", "emoji": True}},
            ],
        },
        {
            "type": "actions",
            "block_id": "hf_row2",
            "elements": [
                {"type": "button", "action_id": "hf_vol_down", "text": {"type": "plain_text", "text": "🔉 -10%", "emoji": True}},
                {"type": "button", "action_id": "hf_vol_up", "text": {"type": "plain_text", "text": "🔊 +10%", "emoji": True}},
                {"type": "button", "action_id": "hf_leave", "style": "danger", "text": {"type": "plain_text", "text": "⏹️ Leave", "emoji": True}},
            ],
        },
        {"type": "context", "elements": [{"type": "mrkdwn", "text": footer}]},
    ])
    return blocks


def _update_card(card, stopped=False):
    if not card:
        return
    blocks = player_card(
        card["film"],
        card["user"],
        playing=card["playing"],
        volume=card["volume"],
        pos=card["pos"],
        stopped=stopped,
    )
    app.client.chat_update(
        channel=card["channel"],
        ts=card["ts"],
        text=f"{card['film']['title']} {'stopped' if stopped else 'playing' if card['playing'] else 'paused'}",
        blocks=blocks,
    )


@app.event("message")
def on_message(event, client):
    text = event.get("text", "")

    if event.get("user") == MY_ID or f"<@{MY_ID}>" not in text:
        return

    command = re.sub(r"<[^>]*>", "", text).strip()
    print("Command:", command)

    match = re.match(r"(play|pause|resume|forward|backward|leave)\b\s*(.*)", command, re.IGNORECASE)
    if not match:
        return
    action = match.group(1).lower()
    movie = match.group(2).strip()
    if action in ("forward", "backward") and movie and not re.fullmatch(r"\d+\s*s?", movie, re.IGNORECASE):
        return

    thread = event.get("thread_ts", event["ts"])

    client.reactions_add(channel=event["channel"], timestamp=event["ts"], name="eyes")
    jobs.put((event["channel"], event["ts"], thread, action, movie, event.get("user", MY_ID), False))


@app.action(re.compile(r"^hf_"))
def on_button(ack, body, action):
    ack()
    mapped = BUTTON_ACTIONS.get(action["action_id"])
    if not mapped:
        return
    channel = body["channel"]["id"]
    ts = body["message"]["ts"]
    thread = body["message"].get("thread_ts", ts)
    jobs.put((channel, ts, thread, mapped[0], mapped[1], body["user"]["id"], True))


def join_huddle(page, channel):

    page.goto(f"{CLIENT_URL}/{channel}")
    try:
        with page.expect_popup() as popup:
            page.get_by_role("button", name="Join Huddle").click()
    except Exception:
        print(f"Could not find Join Huddle on: {page.url} ({page.title()})")
        raise
    huddle = popup.value
    huddle.on("console", lambda msg: print(msg.text) if "HuddleFlix" in msg.text else None)

    try:
        huddle.get_by_role("switch", name="Microphone").uncheck()
        join = huddle.get_by_role("button", name="Join", exact=True)
        join.click()
        join.wait_for(state="hidden")
    except Exception:
        huddle.close()
        raise
    return huddle


def leave_huddle(page, huddle):
    leave = huddle.get_by_role("button", name=re.compile(r"^Leave", re.IGNORECASE)).first
    try:
        leave.click()
    except Exception:
        if not huddle.is_closed():
            raise
    for _ in range(10):
        page.wait_for_timeout(500)
        if huddle.is_closed():
            return
        if not leave.is_visible():
            huddle.close()
            return
    raise RuntimeError("Clicked Leave, but still in the huddle")


def share_player(huddle):
    share = huddle.get_by_role("button", name=re.compile(r"share.*screen", re.IGNORECASE))
    share.first.click()


def main():
    print("Starting Huddle Flix...")

    with sync_playwright() as p:
        browser = p.chromium.launch_persistent_context(
            PROFILE,
            channel="chrome",
            headless=False,
            no_viewport=True,
            permissions=["microphone", "camera"],
            args=[
                "--use-fake-device-for-media-stream",
                "--auto-select-tab-capture-source-by-title=HuddleFlix Player",
                "--autoplay-policy=no-user-gesture-required",
            ],
        )
        browser.set_default_timeout(20_000)
        browser.add_init_script("""(() => {
            if ((!location.hostname.endsWith('slack.com') && location.href !== 'about:blank') || !navigator.mediaDevices?.getDisplayMedia) return;
            const orig = navigator.mediaDevices.getDisplayMedia.bind(navigator.mediaDevices);
            navigator.mediaDevices.getDisplayMedia = async (constraints = {}) => {
                const opts = constraints.audio ? constraints : { ...constraints, audio: true };
                const stream = await orig(opts);
                console.log('HuddleFlix getDisplayMedia', JSON.stringify(opts), 'audioTracks:', stream.getAudioTracks().map(t => t.label));
                return stream;
            };
        })();""")
        page = browser.pages[0]
        player = open_player(browser)
        huddle = None
        sharing = False
        current = None
        card = None
        SocketModeHandler(app, os.environ["SLACK_APP_TOKEN"]).connect()
        print("Ready! Press Ctrl+C to stop.")

        while True:
            page.wait_for_timeout(500)
            if jobs.empty():
                continue

            channel, ts, thread, action, movie, user_id, is_button = jobs.get()
            try:
                in_huddle = huddle is not None and not huddle.is_closed()
                result = "white_check_mark"
                reply = None

                if in_huddle and channel != current:
                    reply = "I'm Busy in another Huddle right now"
                    result = "x"
                elif action == "leave":
                    if in_huddle:
                        stop_movie(player)
                        leave_huddle(page, huddle)
                        _update_card(card, stopped=True)
                        card = None
                        sharing = False
                        current = None
                        reply = "I left the huddle"
                    else:
                        if is_button and card:
                            _update_card(card, stopped=True)
                            card = None
                        reply = "I'm not in a huddle now"
                elif action in ("pause", "resume", "toggle", "vol", "forward", "backward") or (action == "play" and not movie):
                    if not in_huddle:
                        if is_button and card:
                            _update_card(card, stopped=True)
                            card = None
                        reply = "I'm not in a huddle now"
                    elif action == "toggle":
                        state = toggle_movie(player)
                        if state and card:
                            card["playing"] = state["playing"]
                            card["pos"] = state["pos"]
                            _update_card(card)
                    elif action == "vol":
                        vol = change_volume(player, int(movie))
                        if vol is not None and card:
                            card["volume"] = vol
                            _update_card(card)
                    elif action == "pause":
                        ok = pause_movie(player)
                        if ok and card:
                            card["playing"] = False
                            _update_card(card)
                        reply = "Paused" if ok else "No active video to pause"
                        result = "white_check_mark" if ok else "x"
                    elif action in ("resume", "play"):
                        ok = resume_movie(player)
                        if ok and card:
                            card["playing"] = True
                            _update_card(card)
                        reply = "Resumed" if ok else "No active video to resume"
                        result = "white_check_mark" if ok else "x"
                    else:
                        secs = int(re.match(r"\d+", movie).group()) if movie else 10
                        delta = secs if action == "forward" else -secs
                        pos = seek_movie(player, delta)
                        if pos is None:
                            reply = "No active video to seek"
                            result = "x"
                        else:
                            if card:
                                card["pos"] = pos
                                _update_card(card)
                            reply = f"Skipped {action} {secs}s (at {timedelta(seconds=pos)})"
                else:
                    film = find_movie(movie)
                    url = find_video(film) if film else None
                    if url is None:
                        reply = f"I couldn't find anything to play for {movie}"
                        result = "x"
                    else:
                        if not in_huddle:
                            huddle = join_huddle(page, channel)
                            current = channel
                            sharing = False
                        play_movie(player, url)
                        if not sharing:
                            share_player(huddle)
                            sharing = True
                        if card:
                            _update_card(card, stopped=True)
                        blocks = player_card(film, user_id, playing=True, volume=100, pos=0)
                        posted = app.client.chat_postMessage(
                            channel=channel,
                            thread_ts=thread,
                            text=f"{film['title']} playing",
                            blocks=blocks,
                        )
                        card = {
                            "channel": channel,
                            "ts": posted["ts"],
                            "film": film,
                            "user": user_id,
                            "playing": True,
                            "volume": 100,
                            "pos": 0,
                        }

                if not is_button and reply:
                    app.client.chat_postMessage(channel=channel, thread_ts=thread, text=reply)

            except Exception as error:
                print("Failed:", error)
                result = "x"

            if not is_button:
                app.client.reactions_add(channel=channel, timestamp=ts, name=result)
                app.client.reactions_remove(channel=channel, timestamp=ts, name="eyes")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Stopped.")
