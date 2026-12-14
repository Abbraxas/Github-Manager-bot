"""Rich messages with in-message buttons, premium emoji, and per-user state."""
import json, os, secrets
from contextvars import ContextVar
from html import escape as e
from aiogram.types import InputRichMessage
from aiogram.exceptions import TelegramBadRequest
from cryptography.fernet import Fernet

DATA = os.getenv("DATA_FILE", "data.json")
DB = os.getenv("DATABASE_URL")
MONGO = None
if DB and DB.startswith("mongodb"):
    from pymongo import MongoClient
    MONGO = MongoClient(DB, serverSelectionTimeoutMS=15000)["ghbot"]["kv"]
store = {"emoji": {}, "tokens": {}, "users": []}
if MONGO is not None:
    doc = MONGO.find_one({"_id": 1})
    if doc:
        store.update(json.loads(doc["data"]))
elif DB:
    import psycopg
    with psycopg.connect(DB) as c:
        c.execute("CREATE TABLE IF NOT EXISTS kv (id int PRIMARY KEY, data text NOT NULL)")
        row = c.execute("SELECT data FROM kv WHERE id=1").fetchone()
        if row:
            store.update(json.loads(row[0]))
elif os.path.exists(DATA):
    store.update(json.load(open(DATA)))
box = Fernet(os.environ["SECRET_KEY"])
UID = ContextVar("uid")
SESSIONS, ACTIONS = {}, {}

class Session:
    """Acts like a dict that always belongs to the current user."""
    def _d(self):
        return SESSIONS.setdefault(UID.get(), {"repo": None, "branch": None, "wait": None})
    def __getitem__(self, k): return self._d()[k]
    def __setitem__(self, k, v): self._d()[k] = v
    def update(self, **kw): self._d().update(kw)

def save():
    if MONGO is not None:
        MONGO.replace_one({"_id": 1}, {"data": json.dumps(store)}, upsert=True)
        return
    if DB:
        with psycopg.connect(DB) as c:
            c.execute("INSERT INTO kv VALUES (1, %s) ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data", (json.dumps(store),))
        return
    with open(DATA, "w") as f:
        json.dump(store, f)
    os.chmod(DATA, 0o600)

def get_token():
    t = store["tokens"].get(str(UID.get()))
    return box.decrypt(t.encode()).decode() if t else None

# slot -> code point of the emoji that a custom emoji stands for
SLOTS = {k: chr(v) for k, v in dict(
    hello=0x1F44B, repo=0x1F4E6, folder=0x1F4C1, file=0x1F4C4, edit=0x1F4DD, add=0x2795,
    delete=0x1F5D1, back=0x1F519, next=0x27A1, branch=0x1F33F, issue=0x1F41B, pr=0x1F500,
    action=0x2699, star=0x2B50, lock=0x1F512, ok=0x2705, no=0x274C, down=0x1F4E5,
    up=0x1F4E4, search=0x1F50D, user=0x1F464, commit=0x1F4CC).items()}

def em(slot):
    i = store["emoji"].get(slot)
    return f'<tg-emoji emoji-id="{i}">{SLOTS[slot]}</tg-emoji> ' if i else ""

def btn(text, fn, *args, icon=None, style=None):
    key = secrets.token_urlsafe(12)
    ACTIONS[key] = (UID.get(), fn, args)
    if len(ACTIONS) > 30000:
        ACTIONS.pop(next(iter(ACTIONS)))
    s = f' style="{style}"' if style else ""
    return f'<tg-button type="callback_data" data="{key}"{s}>{em(icon or "star")}{e(text[:60])}</tg-button>'

def url_btn(text, url, icon=None, style="primary"):
    return f'<tg-button type="url" style="{style}" url="{e(url)}">{em(icon or "star")}{e(text)}</tg-button>'

def head(slot, title):
    return f"<h2>{em(slot)}{e(title)}</h2>"

def p(*lines):
    return "".join(f"<p>{x}</p>" for x in lines)

def table(headers, rows):
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return "<table bordered striped><tr>" + "".join(f"<th>{h}</th>" for h in headers) + f"</tr>{body}</table>"

async def show(m, content, rows=(), edit=False, markdown=False):
    content += "\n\n" + "".join(f'<tg-button-row align="center">{"".join(r)}</tg-button-row>' for r in rows if r)
    rich = InputRichMessage(markdown=content) if markdown else InputRichMessage(html=content)
    if edit:
        try:
            return await m.bot.edit_message_text(chat_id=m.chat.id, message_id=m.message_id, rich_message=rich)
        except TelegramBadRequest:
            pass
    return await m.bot.send_rich_message(chat_id=m.chat.id, rich_message=rich)
