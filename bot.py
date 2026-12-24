import os
import re

from dotenv import load_dotenv
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

load_dotenv()
app = App(token=os.environ["SLACK_USER_TOKEN"])
MY_ID = os.environ["HUDDLEFLIX_USER_ID"]


@app.event("message")
def on_message(event,client):
    text = event.get("text","")

    if event.get("user") == MY_ID:
        return

    if f"<@{MY_ID}>" not in text:
        return

    print("Command:",text)
    client.reactions_add(channel=event["channel"], timestamp=event["ts"], name="eyes")
    client.reactions_add(channel=event["channel"], timestamp=event["ts"], name="white_check_mark")
    client.reactions_remove(channel=event["channel"], timestamp=event["ts"], name="eyes")
print(" Starting Huddle Flix...")
SocketModeHandler(app, os.environ["SLACK_APP_TOKEN"]).start()