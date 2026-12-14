import asyncio, base64, io, json, logging, os, re, zipfile
from urllib.parse import quote
import aiohttp
from aiohttp import web
from nacl.public import PublicKey, SealedBox
from dotenv import load_dotenv
load_dotenv()
from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, CallbackQuery, BufferedInputFile, BotCommand, InputRichMessage
from aiogram.exceptions import TelegramBadRequest
from ui import *
import explorer as api

OWNER = int(os.environ["OWNER_ID"])
dp = Dispatcher()
S = Session()
OWNER_LINK = None
http: aiohttp.ClientSession

class GHError(Exception):
    pass

async def gh(method, url, body=None, raw=False, params=None, accept=None):
    token = get_token()
    if not token:
        raise GHError("Connect GitHub first. Send /login")
    h = {"Authorization": f"Bearer {token}", "X-GitHub-Api-Version": "2026-03-10",
         "Accept": accept or ("application/vnd.github.raw+json" if raw else "application/vnd.github+json")}
    async with http.request(method, "https://api.github.com" + url, json=body, params=params, headers=h) as r:
        data = await r.read()
        if r.status >= 400:
            raise GHError(f"GitHub {r.status}: {data.decode(errors='replace')[:500]}")
        if raw or accept or "zip" in r.content_type:
            return data
        return json.loads(data) if data else {}

def R():
    if not S["repo"]:
        raise GHError("Open a repo first: /repos")
    return "/repos/" + S["repo"]

def cpath(path):
    return f"{R()}/contents/{quote(path)}"

def ask(prompt_fn):
    S["wait"] = prompt_fn

async def prompt(m, text, fn, edit=False):
    ask(fn)
    await show(m, head("edit", "Your turn") + p(e(text), "Send /cancel to stop."))

async def done(m, text, rows=()):
    await show(m, head("ok", "Done") + p(e(text)), rows)

async def confirm(m, text, fn, *args):
    await show(m, head("delete", "Are you sure?") + p(e(text)),
               [[btn("Yes, do it", fn, *args, icon="ok", style="danger"), btn("No", home, icon="no")]], True)

# ---------- home ----------
HELP = {
 "Account": [("/login", "connect your GitHub"), ("/logout", "delete your saved token"), ("/me", "your profile")],
 "Repositories": [("/repos", "list your repos"), ("/newrepo name", "new private repo"), ("/open owner/repo", "open any repo"), ("/search words", "search code")],
 "Code": [("/files", "browse, edit, upload"), ("/branches", "switch or delete"), ("/newbranch name", "create a branch"), ("/commits", "latest commits")],
 "Teamwork": [("/issues", "open issues"), ("/newissue title", "create an issue"), ("/pulls", "view and merge"), ("/actions", "workflow runs")],
 "Advanced": [("/api GET /user", "call any REST API"), ("/graphql query", "call GraphQL"), ("/cancel", "stop the current step"), ("/explorer", "every GitHub REST API"), ("/help", "this page")],
}
TOKEN_URL = "https://github.com/settings/tokens/new?scopes=repo,workflow,delete_repo,gist,notifications,read:org,admin:repo_hook,project,user:follow&description=Telegram+Bot"

async def home(m, edit=False):
    S["wait"] = None
    logged = get_token() is not None
    html = (head("hello", "GitHub Manager") +
        "<blockquote><b>Your whole GitHub, inside Telegram.</b><br><i>No website. No app switching.</i></blockquote><hr/>" +
        "<h4>Start in 3 easy steps</h4><ol><li><b>Connect</b> your GitHub</li><li><b>Pick</b> a repository</li><li><b>Edit</b> any file</li></ol>" +
        table(["You can", "How"], [["Edit code", "Lines, find and replace, upload"], ["Manage repos", "Create, delete, public or private"], ["Team work", "Issues, pull requests, Actions"]]) +
        "<details><summary><b>Is my token safe?</b></summary><p>It is stored <b>encrypted</b>. Your token message is deleted. Use /logout any time. The bot owner runs the server, so only use a bot you <u>trust</u>.</p></details>" +
        (p(f"Open repo: <code>{e(S['repo'] or 'none')}</code>") if logged else p(f'First, <a href="{e(TOKEN_URL)}">create a GitHub token</a>.')) +
        "<footer>Tip: open All Commands to see everything.</footer>")
    rows = [[btn("My Repos", repos, 1, icon="repo", style="primary"), btn("New Repo", new_repo, icon="add", style="success")],
            [btn("Profile", me, icon="user"), btn("Log out", ask_logout, icon="no", style="danger")]] if logged else [
            [btn("Connect GitHub", login, icon="lock", style="success")], [url_btn("Get Token", TOKEN_URL, icon="star")]]
    if logged:
        rows.append([btn("All GitHub APIs", api.explorer, icon="search", style="success")])
        rows.append([btn("Account Tools", account, icon="user", style="primary")])
    rows.append([btn("All Commands", help_, icon="search", style="primary")])
    if OWNER_LINK:
        rows.append([url_btn("Owner", OWNER_LINK, icon="user")])
    await show(m, html, rows, edit)

async def help_(m, edit=False):
    html = head("search", "All Commands") + "".join(
        f"<details open><summary><b>{k}</b></summary>{table(['Command', 'What it does'], [[f'<code>{e(c)}</code>', d] for c, d in v])}</details>"
        for k, v in HELP.items())
    if UID.get() == OWNER:
        html += "<h4>Owner only</h4>" + p("<code>/stats</code>, <code>/broadcast text</code>, <code>/emojipack link</code>, <code>/setemoji slot emoji</code>, <code>/emojis</code>")
    await show(m, html, [[btn("Home", home, icon="back", style="primary")]], edit)

async def login(m, edit=False):
    async def step(msg, text):
        await connect(msg, text)
    await prompt(m, "Send your GitHub token. I will delete that message.", step)

async def connect(m, token):
    try:
        await m.delete()
    except Exception:
        logging.warning("Could not delete the token message")
    old = store["tokens"].get(str(UID.get()))
    store["tokens"][str(UID.get())] = box.encrypt(token.strip().encode()).decode()
    try:
        user = await gh("GET", "/user")
    except Exception:
        if old:
            store["tokens"][str(UID.get())] = old
        else:
            store["tokens"].pop(str(UID.get()), None)
        raise GHError("This token did not work. Please check it and try /login again.")
    save()
    S.update(repo=None, branch=None)
    await done(m, f"Connected as {user['login']}", [[btn("Open Home", home, style="success")]])

async def ask_logout(m, edit=False):
    await confirm(m, "Delete your saved token?", logout)

async def logout(m, edit=False):
    store["tokens"].pop(str(UID.get()), None)
    save()
    S.update(repo=None, branch=None, wait=None)
    await done(m, "Logged out. Your token is deleted.", [[btn("Home", home)]])

async def me(m, edit=False):
    u = await gh("GET", "/user")
    await show(m, head("user", u["login"]) + f'<blockquote><i>{e(u.get("bio") or "No bio yet")}</i></blockquote>' +
               table(["Public repos", "Followers", "Following"], [[u["public_repos"], u["followers"], u["following"]]]) +
               p(f'<a href="{u["html_url"]}">Open on GitHub</a>'),
               [[btn("Home", home, icon="back")]], edit)

# ---------- repos ----------
async def repos(m, page=1, edit=False):
    data = await gh("GET", "/user/repos", params={"per_page": 8, "page": page, "sort": "updated"})
    rows = [[btn(r["full_name"], open_repo, r["full_name"], icon="lock" if r["private"] else "repo")] for r in data]
    nav = [btn("Prev", repos, page - 1, icon="back")] if page > 1 else []
    if len(data) == 8:
        nav.append(btn("Next", repos, page + 1, icon="next"))
    await show(m, head("repo", f"Repositories, page {page}"), rows + [nav, [btn("Home", home)]], edit)

async def open_repo(m, name, edit=False):
    r = await gh("GET", "/repos/" + name)
    S.update(repo=r["full_name"], branch=r["default_branch"])
    await repo_menu(m, edit)

async def repo_menu(m, edit=False):
    r = await gh("GET", R())
    html = (head("repo", r["full_name"]) + f'<blockquote>{e(r["description"] or "No description")}</blockquote>' +
        table(["Branch", "Stars", "Forks", "Type"], [[f"<code>{e(S['branch'])}</code>", r["stargazers_count"], r["forks_count"], "Private" if r["private"] else "Public"]]) +
        p(f'<a href="{r["html_url"]}">Open on GitHub</a>'))
    await show(m, html, [
        [btn("Files", browse, "", icon="folder", style="primary"), btn("Commits", commits, icon="commit")],
        [btn("Branches", branches, icon="branch"), btn("Issues", issues, icon="issue")],
        [btn("Pull Requests", pulls, icon="pr"), btn("Actions", actions, icon="action")],
        [btn("Star", star, icon="star", style="success"), btn("Fork", fork, icon="branch"), btn("ZIP", zipball, icon="down")],
        [btn("Make Public" if r["private"] else "Make Private", visibility, not r["private"], icon="lock"),
         btn("Delete Repo", ask_del_repo, icon="delete", style="danger")],
        [btn("More Tools", tools, icon="action", style="primary")],
        [btn("Back", repos, 1, icon="back")]], edit)

async def new_repo(m, edit=False):
    await prompt(m, "Send the new repo name.", create_repo)

async def create_repo(m, name):
    r = await gh("POST", "/user/repos", {"name": name.strip(), "private": True, "auto_init": True})
    await done(m, "Created " + r["full_name"], [[btn("Open", open_repo, r["full_name"], style="success")]])

async def star(m, edit=False):
    await gh("PUT", "/user/starred/" + S["repo"]); await done(m, "Starred.")

async def fork(m, edit=False):
    r = await gh("POST", R() + "/forks"); await done(m, "Fork started: " + r["full_name"])

async def zipball(m, edit=False):
    data = await gh("GET", f"{R()}/zipball/{quote(S['branch'])}")
    await m.bot.send_document(m.chat.id, BufferedInputFile(data, S["repo"].split("/")[1] + ".zip"))

async def visibility(m, private, edit=False):
    await confirm(m, f"Change {S['repo']} to {'private' if private else 'public'}?", set_visibility, S["repo"], private)

async def set_visibility(m, repo, private, edit=False):
    await gh("PATCH", "/repos/" + repo, {"private": private}); await done(m, "Visibility changed.")

async def ask_del_repo(m, edit=False):
    await confirm(m, f"Delete {S['repo']} forever?", del_repo, S["repo"])

async def del_repo(m, repo, edit=False):
    await gh("DELETE", "/repos/" + repo)
    S["repo"] = None
    await done(m, "Deleted " + repo)

# ---------- files ----------
async def browse(m, path="", page=0, edit=False):
    items = await gh("GET", cpath(path), params={"ref": S["branch"]})
    if isinstance(items, dict):
        return await view(m, path, edit=edit)
    items.sort(key=lambda x: (x["type"] != "dir", x["name"].lower()))
    rows = [[btn(x["name"], browse if x["type"] == "dir" else view, x["path"],
                 icon="folder" if x["type"] == "dir" else "file")] for x in items[page * 20:page * 20 + 20]]
    nav = [btn("Prev", browse, path, page - 1, icon="back")] if page else []
    if len(items) > page * 20 + 20:
        nav.append(btn("Next", browse, path, page + 1, icon="next"))
    up = btn("Up", browse, path.rpartition("/")[0], icon="back") if path else btn("Repo", repo_menu, icon="back")
    await show(m, head("folder", "/" + path), rows + [nav,
        [btn("New File", new_file, path, icon="add", style="success"), btn("Upload", upload_here, path, icon="up", style="primary")],
        [btn("Upload ZIP", upload_zip, path, icon="up", style="primary")]] + ([[btn("Delete Folder", ask_del_folder, path, icon="delete", style="danger")]] if path else []) + [
        [up]], edit)

async def load(path):
    meta = await gh("GET", cpath(path), params={"ref": S["branch"]})
    data = await gh("GET", cpath(path), params={"ref": S["branch"]}, raw=True)
    return data, meta["sha"]

def pages(text, size=12000):
    out, cur, start, n = [], "", 1, 0
    for n, line in enumerate(text.splitlines(), 1):
        chunk = f"{n:>4}  {line[:size - 10]}\n"
        if cur and len(cur) + len(chunk) > size:
            out.append((start, n - 1, cur)); cur, start = "", n
        cur += chunk
    return out + [(start, n, cur)]

async def view(m, path, page=0, raw=False, edit=False):
    data, _ = await load(path)
    file_rows = [[btn("Rename or Move", move_file, path, icon="edit")], [btn("Download", download, path, icon="down"), btn("Delete", ask_del_file, path, icon="delete", style="danger")],
             [btn("Back to folder", browse, path.rpartition("/")[0], icon="back")]]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return await show(m, head("file", path) + p("Binary file. Download it, or upload a new one."), file_rows, edit)
    pg = pages(text)
    a, b, body = pg[min(page, len(pg) - 1)]
    nav = [btn("Prev", view, path, page - 1, True, icon="back")] if page else []
    if page + 1 < len(pg):
        nav.append(btn("Next", view, path, page + 1, True, icon="next"))
    lang = path.rsplit(".", 1)[-1]
    if page == 0 and lang.lower() == "md" and not raw and len(text) < 25000:
        try:
            return await show(m, text, [[btn("Source and Edit", view, path, 0, True, icon="edit", style="primary")]] + file_rows, edit, markdown=True)
        except TelegramBadRequest:
            pass
    await show(m, head("file", path) + p(f"Lines {a} to {b}, page {page + 1} of {len(pg)}") +
               f'<pre><code class="language-{e(lang)}">{e(body) or " "}</code></pre>', [nav,
        [btn("Edit Lines", edit_lines, path, icon="edit", style="primary"), btn("Find and Replace", find, path, icon="search", style="primary")],
        [btn("Add at End", append, path, icon="add", style="success"), btn("Replace File", replace_all, path, icon="up", style="success")]] + file_rows, edit)

async def commit(m, path, data, sha=None):
    body = {"message": f"{'Update' if sha else 'Create'} {path}", "branch": S["branch"],
            "content": base64.b64encode(data).decode()}
    if sha:
        body["sha"] = sha
    await gh("PUT", cpath(path), body)
    await done(m, "Saved " + path, [[btn("Open File", view, path, icon="file", style="primary")]])

async def edit_lines(m, path, edit=False):
    async def step(msg, text):
        first, _, new = text.partition("\n")
        x = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", first)
        data, sha = await load(path)
        lines = data.decode().split("\n")
        a, b = (int(x[1]), int(x[2] or x[1])) if x else (0, 0)
        if not 1 <= a <= b <= len(lines):
            raise GHError("Wrong line range. Tap Edit Lines and try again.")
        lines[a - 1:b] = new.split("\n") if new else []
        await commit(msg, path, "\n".join(lines).encode(), sha)
    await prompt(m, "First line: range like 10-12. Next lines: new code. Only a range deletes those lines.", step)

async def find(m, path, edit=False):
    async def step(msg, old):
        async def step2(msg2, new):
            data, sha = await load(path)
            text = data.decode()
            if old not in text:
                raise GHError("Text not found.")
            await commit(msg2, path, text.replace(old, new).encode(), sha)
        await prompt(msg, "Now send the new text.", step2)
    await prompt(m, "Send the exact text to find. All matches will be replaced.", step)

async def append(m, path, edit=False):
    async def step(msg, text):
        data, sha = await load(path)
        await commit(msg, path, data.rstrip(b"\n") + b"\n" + text.encode() + b"\n", sha)
    await prompt(m, "Send the text to add at the end.", step)

async def replace_all(m, path, edit=False):
    async def step(msg, content):
        _, sha = await load(path)
        await commit(msg, path, content if isinstance(content, bytes) else content.encode(), sha)
    step.files = True
    await prompt(m, "Send the new content as text, or as a file for long code.", step)

async def new_file(m, folder, edit=False):
    async def step(msg, text):
        name, _, content = text.partition("\n")
        await commit(msg, f"{folder}/{name.strip()}".lstrip("/"), content.encode())
    await prompt(m, "First line: file name. Next lines: content.", step)

async def upload_here(m, folder, edit=False):
    async def step(msg, content):
        if not isinstance(content, bytes):
            raise GHError("Please send a file, not text.")
        path = f"{folder}/{msg.document.file_name}".lstrip("/")
        try:
            sha = (await gh("GET", cpath(path), params={"ref": S["branch"]}))["sha"]
        except GHError:
            sha = None
        await commit(msg, path, content, sha)
    step.files = True
    await prompt(m, "Send the file to upload (max 20 MB).", step)

async def download(m, path, edit=False):
    data, _ = await load(path)
    await m.bot.send_document(m.chat.id, BufferedInputFile(data, path.split("/")[-1]))

async def ask_del_file(m, path, edit=False):
    await confirm(m, f"Delete {path}?", del_file, path)

async def del_file(m, path, edit=False):
    _, sha = await load(path)
    await gh("DELETE", cpath(path), {"message": "Delete " + path, "sha": sha, "branch": S["branch"]})
    await done(m, "Deleted " + path)

# ---------- branches, commits, issues, pulls, actions ----------
BACK = lambda: [btn("Back", repo_menu, icon="back")]

async def branches(m, edit=False):
    data = await gh("GET", R() + "/branches", params={"per_page": 50})
    rows = [[btn(b["name"], use_branch, b["name"], icon="branch", style="success" if b["name"] == S["branch"] else None),
             btn("Delete", ask_del_branch, b["name"], icon="delete", style="danger")] for b in data]
    await show(m, head("branch", "Branches") + p("Tap a name to switch. New: /newbranch name"), rows + [BACK()], edit)

async def use_branch(m, name, edit=False):
    S["branch"] = name; await repo_menu(m, edit)

async def ask_del_branch(m, name, edit=False):
    await confirm(m, f"Delete branch {name}?", del_branch, R(), name)

async def del_branch(m, repo, name, edit=False):
    await gh("DELETE", f"{repo}/git/refs/heads/{quote(name)}"); await done(m, "Branch deleted.")

# ---------- generic helpers ----------
async def do(m, method, url, body=None, edit=False):
    await gh(method, url, body)
    await done(m, "Completed.", [[btn("Home", home)]])

async def ask_do(m, text, method, url, body=None, edit=False):
    await confirm(m, text, do, method, url, body)

async def form(m, text, method, url, make, edit=False):
    async def step(msg, value):
        x = await gh(method, url, make(value.strip()))
        link = x.get("html_url") if isinstance(x, dict) else None
        await done(msg, "Saved.", [[url_btn("Open", link)]] if link else [[btn("Home", home)]])
    await prompt(m, text, step)

async def screen(m, slot, title, headers, data, rows, edit=False):
    html = head(slot, title) + (table(headers, data) if data else p("<i>Nothing here yet.</i>"))
    await show(m, html, rows[:40] + [[btn("Repo", repo_menu, icon="back") if S["repo"] else btn("Home", home, icon="back")]], edit)

def two(v):
    a, _, b = v.partition("\n")
    return a.strip(), b

# ---------- menus ----------
async def tools(m, edit=False):
    await show(m, head("action", "Repo Tools: " + S["repo"]), [
        [btn("Settings", settings, icon="action"), btn("Releases", releases, icon="up"), btn("Tags", tags, icon="commit")],
        [btn("Workflows", workflows, icon="action"), btn("Artifacts", artifacts, icon="down"), btn("Secrets", secrets_, icon="lock")],
        [btn("Variables", variables, icon="edit"), btn("People", people, icon="user"), btn("Webhooks", hooks, icon="branch")],
        [btn("Pages", pages_, icon="file"), btn("Discussions", discussions, icon="issue"), btn("Traffic", traffic, icon="search")],
        [btn("Back", repo_menu, icon="back")]], edit)

async def account(m, edit=False):
    await show(m, head("user", "Account Tools"), [
        [btn("Notifications", notes, icon="issue"), btn("Gists", gists, icon="file")],
        [btn("Starred", starred, icon="star"), btn("Organizations", orgs, icon="user")],
        [btn("Projects", projects, icon="folder"), btn("Followers", followers, icon="user")],
        [btn("Search Repos", find_repos, icon="search"), btn("Follow User", follow, icon="add", style="success")],
        [btn("Home", home, icon="back")]], edit)

# ---------- repo settings ----------
async def settings(m, edit=False):
    u = R()
    f = lambda label, ask, key: btn(label, form, ask, "PATCH", u, lambda v: {key: v}, icon="edit")
    r = await gh("GET", u)
    flags = [[btn(f"{'Disable' if r[k] else 'Enable'} {n}", do, "PATCH", u, {k: not r[k]}, style="danger" if r[k] else "success")]
             for k, n in (("has_issues", "Issues"), ("has_wiki", "Wiki"), ("has_projects", "Projects"), ("has_discussions", "Discussions"), ("archived", "Archive"))]
    await show(m, head("action", "Settings"), [
        [btn("Rename", rename_repo, icon="edit"), f("Description", "Send the new description.", "description")],
        [f("Website", "Send the website link.", "homepage"), f("Default Branch", "Send the branch name.", "default_branch")],
        [btn("Topics", form, "Send topics separated by spaces.", "PUT", u + "/topics", lambda v: {"names": v.lower().split()})]]
        + flags + [[btn("Back", tools, icon="back")]], edit)

async def rename_repo(m, edit=False):
    u = R()
    async def step(msg, name):
        r = await gh("PATCH", u, {"name": name.strip()})
        await open_repo(msg, r["full_name"])
    await prompt(m, "Send the new repo name.", step)

# ---------- git tree: rename, delete folder, zip upload ----------
async def tree_now():
    ref = await gh("GET", f"{R()}/git/ref/heads/{quote(S['branch'])}")
    head_sha = ref["object"]["sha"]
    c = await gh("GET", f"{R()}/git/commits/{head_sha}")
    t = await gh("GET", f"{R()}/git/trees/{c['tree']['sha']}", params={"recursive": "1"})
    if t.get("truncated"):
        raise GHError("This repo is too large for this action.")
    return head_sha, c["tree"]["sha"], t["tree"]

async def commit_tree(head_sha, base, entries, message):
    t = await gh("POST", R() + "/git/trees", {"base_tree": base, "tree": entries})
    c = await gh("POST", R() + "/git/commits", {"message": message, "tree": t["sha"], "parents": [head_sha]})
    await gh("PATCH", f"{R()}/git/refs/heads/{quote(S['branch'])}", {"sha": c["sha"]})

async def move_file(m, path, edit=False):
    async def step(msg, new):
        new = new.strip().strip("/")
        h, base, tree = await tree_now()
        if any(x["path"] == new for x in tree):
            raise GHError("That path already exists.")
        old = next((x for x in tree if x["path"] == path), None)
        if not old:
            raise GHError("File not found.")
        await commit_tree(h, base, [{"path": new, "mode": old["mode"], "type": "blob", "sha": old["sha"]},
                                    {"path": path, "mode": old["mode"], "type": "blob", "sha": None}], f"Move {path} to {new}")
        await done(msg, "Moved to " + new)
    await prompt(m, "Send the new path, like src/app.py", step)

async def ask_del_folder(m, path, edit=False):
    await confirm(m, f"Delete folder {path} and all its files?", del_folder, R(), S["branch"], path)

async def del_folder(m, repo, branch, path, edit=False):
    if (repo, branch) != (R(), S["branch"]):
        raise GHError("Repo or branch changed. Open the folder again.")
    h, base, tree = await tree_now()
    gone = [{"path": x["path"], "mode": x["mode"], "type": x["type"], "sha": None}
            for x in tree if x["type"] != "tree" and x["path"].startswith(path + "/")]
    await commit_tree(h, base, gone, "Delete folder " + path)
    await done(m, f"Deleted {len(gone)} files")

async def upload_zip(m, folder, edit=False):
    async def step(msg, data):
        if not isinstance(data, bytes) or not zipfile.is_zipfile(io.BytesIO(data)):
            raise GHError("Please send a .zip file.")
        z = zipfile.ZipFile(io.BytesIO(data))
        files = [i for i in z.infolist() if not i.is_dir()]
        if len(files) > 300 or sum(i.file_size for i in files) > 50_000_000:
            raise GHError("Limit is 300 files and 50 MB.")
        h, base, _ = await tree_now()
        entries = []
        for i in files:
            parts = i.filename.split("/")
            if i.filename.startswith("/") or ".." in parts or ".git" in parts:
                continue
            blob = await gh("POST", R() + "/git/blobs", {"content": base64.b64encode(z.read(i)).decode(), "encoding": "base64"})
            entries.append({"path": f"{folder}/{i.filename}".lstrip("/"), "mode": "100644", "type": "blob", "sha": blob["sha"]})
        await commit_tree(h, base, entries, "Upload ZIP")
        await done(msg, f"Uploaded {len(entries)} files in one commit")
    step.files = True
    await prompt(m, "Send a .zip file. It will be unpacked here.", step)

# ---------- commits, issues, pull requests ----------
async def send_diff(m, url, edit=False):
    d = (await gh("GET", url, accept="application/vnd.github.diff")).decode(errors="replace")
    html = head("commit", "Changes") + f'<pre><code class="language-diff">{e(d[:25000])}</code></pre>'
    await show(m, html, [[btn("Full Diff File", diff_file, url, icon="down")], [btn("Repo", repo_menu, icon="back")]])

async def diff_file(m, url, edit=False):
    d = await gh("GET", url, accept="application/vnd.github.diff")
    await m.bot.send_document(m.chat.id, BufferedInputFile(d, "changes.diff"))

async def commits(m, edit=False):
    data = await gh("GET", R() + "/commits", params={"sha": S["branch"], "per_page": 15})
    await screen(m, "commit", "Latest commits", ["ID", "Message"],
        [[f'<a href="{c["html_url"]}">{c["sha"][:7]}</a>', e(c["commit"]["message"].splitlines()[0][:70])] for c in data],
        [[btn("View " + c["sha"][:7], send_diff, f"{R()}/commits/{c['sha']}", icon="commit")] for c in data], edit)

async def issues(m, state="open", edit=False):
    data = [i for i in await gh("GET", R() + "/issues", params={"per_page": 30, "state": state}) if "pull_request" not in i]
    other = "closed" if state == "open" else "open"
    await screen(m, "issue", state.title() + " issues", ["No", "Title"], [[i["number"], e(i["title"])] for i in data],
        [[btn(f"#{i['number']} {i['title']}", item, R(), "issues", i["number"], icon="issue")] for i in data]
        + [[btn("New Issue", form, "First line: title. Next lines: details.", "POST", R() + "/issues", lambda v: dict(zip(("title", "body"), two(v))), style="success"),
            btn("Show " + other, issues, other)]], edit)

async def pulls(m, state="open", edit=False):
    data = await gh("GET", R() + "/pulls", params={"per_page": 30, "state": state})
    other = "closed" if state == "open" else "open"
    await screen(m, "pr", state.title() + " pull requests", ["No", "Title"], [[x["number"], e(x["title"])] for x in data],
        [[btn(f"#{x['number']} {x['title']}", item, R(), "pulls", x["number"], icon="pr")] for x in data]
        + [[btn("New PR", new_pr, icon="add", style="success"), btn("Show " + other, pulls, other)]], edit)

async def new_pr(m, edit=False):
    repo, base = R(), (await gh("GET", R()))["default_branch"]
    await form(m, f"Branch {S['branch']} into {base}. Send the title.", "POST", repo + "/pulls",
               lambda v: {"title": v, "head": S["branch"], "base": base})

async def item(m, repo, kind, n, edit=False):
    x = await gh("GET", f"{repo}/{kind}/{n}")
    notes_ = await gh("GET", f"{repo}/issues/{n}/comments", params={"per_page": 10})
    html = (head("pr" if kind == "pulls" else "issue", f"#{n} {x['title']}") + p(f"<i>{x['state']} by {e(x['user']['login'])}</i>")
            + f"<blockquote>{e((x.get('body') or 'No details')[:3000])}</blockquote>"
            + "".join(f"<details><summary>{e(c['user']['login'])}</summary>{p(e(c['body'][:1000]))}</details>" for c in notes_)
            + p(f'<a href="{x["html_url"]}">Open on GitHub</a>'))
    new = "closed" if x["state"] == "open" else "open"
    rows = [[btn("Comment", form, "Send your comment.", "POST", f"{repo}/issues/{n}/comments", lambda v: {"body": v}, icon="edit", style="primary"),
             btn("Close" if new == "closed" else "Reopen", ask_do, f"Set #{n} to {new}?", "PATCH", f"{repo}/{kind}/{n}", {"state": new}, style="danger")]]
    if kind == "pulls":
        rows.append([btn("Diff", send_diff, f"{repo}/pulls/{n}", icon="commit"),
                     btn("Approve", ask_do, f"Approve #{n}?", "POST", f"{repo}/pulls/{n}/reviews", {"event": "APPROVE"}, icon="ok", style="success")])
        rows.append([btn(f"{w.title()} Merge", ask_do, f"{w.title()} merge #{n}?", "PUT", f"{repo}/pulls/{n}/merge", {"merge_method": w}, icon="pr", style="success")
                     for w in ("merge", "squash", "rebase")])
    await show(m, html, rows + [[btn("Repo", repo_menu, icon="back")]], edit)

# ---------- releases, tags, actions ----------
async def releases(m, edit=False):
    data = await gh("GET", R() + "/releases")
    rows = [[btn("Upload " + x["tag_name"], asset, x["upload_url"].split("{")[0], icon="up"),
             btn("Delete", ask_do, f"Delete release {x['tag_name']}?", "DELETE", f"{R()}/releases/{x['id']}", icon="delete", style="danger")] for x in data[:15]]
    rows.append([btn("New Release", form, "First line: tag like v1.0. Next lines: notes.", "POST", R() + "/releases",
                     lambda v: {"tag_name": two(v)[0], "name": two(v)[0], "body": two(v)[1], "target_commitish": S["branch"]}, icon="add", style="success")])
    await screen(m, "up", "Releases", ["Tag", "Files"], [[f'<a href="{x["html_url"]}">{e(x["tag_name"])}</a>', len(x["assets"])] for x in data], rows, edit)

async def asset(m, url, edit=False):
    async def step(msg, data):
        if not isinstance(data, bytes):
            raise GHError("Please send a file.")
        h = {"Authorization": "Bearer " + get_token(), "Content-Type": "application/octet-stream"}
        async with http.post(url, params={"name": msg.document.file_name}, data=data, headers=h) as r:
            if r.status >= 400:
                raise GHError(f"Upload failed: {r.status}")
        await done(msg, "Asset uploaded")
    step.files = True
    await prompt(m, "Send the release file.", step)

async def tags(m, edit=False):
    data = await gh("GET", R() + "/tags")
    await screen(m, "commit", "Tags", ["Tag", "Commit"], [[e(t["name"]), t["commit"]["sha"][:7]] for t in data],
        [[btn("Delete " + t["name"], ask_do, f"Delete tag {t['name']}?", "DELETE", f"{R()}/git/refs/tags/{quote(t['name'])}", icon="delete", style="danger")] for t in data[:20]], edit)

async def actions(m, edit=False):
    data = (await gh("GET", R() + "/actions/runs", params={"per_page": 10}))["workflow_runs"]
    rows = []
    for x in data:
        u, n = f"{R()}/actions/runs/{x['id']}", x["run_number"]
        live = x["status"] != "completed"
        rows.append([btn(f"{'Cancel' if live else 'Rerun'} #{n}", ask_do, f"{'Cancel' if live else 'Rerun'} run #{n}?", "POST", u + ("/cancel" if live else "/rerun"),
                         icon="action", style="danger" if live else "primary"), btn(f"Logs #{n}", logs, u, icon="down")])
    await screen(m, "action", "Workflow runs", ["Run", "Name", "Result"], [[x["run_number"], e(x["name"]), x["conclusion"] or x["status"]] for x in data], rows, edit)

async def logs(m, url, edit=False):
    await m.bot.send_document(m.chat.id, BufferedInputFile(await gh("GET", url + "/logs", raw=True), "logs.zip"))

async def workflows(m, edit=False):
    data = (await gh("GET", R() + "/actions/workflows"))["workflows"]
    await screen(m, "action", "Workflows", ["Name", "State"], [[e(w["name"]), w["state"]] for w in data],
        [[btn("Run " + w["name"], ask_do, f"Run {w['name']} on {S['branch']}?", "POST", f"{R()}/actions/workflows/{w['id']}/dispatches", {"ref": S["branch"]}, icon="action", style="success")] for w in data], edit)

async def artifacts(m, edit=False):
    data = (await gh("GET", R() + "/actions/artifacts"))["artifacts"]
    await screen(m, "down", "Artifacts", ["Name", "Bytes"], [[e(a["name"]), a["size_in_bytes"]] for a in data],
        [[btn("Get " + a["name"], artifact, f"{R()}/actions/artifacts/{a['id']}/zip", icon="down")] for a in data[:20]], edit)

async def artifact(m, url, edit=False):
    await m.bot.send_document(m.chat.id, BufferedInputFile(await gh("GET", url, raw=True), "artifact.zip"))

# ---------- secrets, variables, people, hooks, pages ----------
async def secrets_(m, edit=False):
    u = R() + "/actions/secrets"
    data = (await gh("GET", u))["secrets"]
    await screen(m, "lock", "Secrets", ["Name"], [[e(s["name"])] for s in data],
        [[btn("Delete " + s["name"], ask_do, f"Delete {s['name']}?", "DELETE", f"{u}/{s['name']}", style="danger", icon="delete")] for s in data]
        + [[btn("Set Secret", set_secret, u, icon="add", style="success")]], edit)

async def set_secret(m, u, edit=False):
    async def step(msg, v):
        name, value = two(v)
        await msg.delete()
        key = await gh("GET", u + "/public-key")
        sealed = SealedBox(PublicKey(base64.b64decode(key["key"]))).encrypt(value.encode())
        await gh("PUT", f"{u}/{quote(name)}", {"encrypted_value": base64.b64encode(sealed).decode(), "key_id": key["key_id"]})
        await done(msg, "Secret saved. Your message was deleted.")
    await prompt(m, "First line: NAME. Next lines: value.", step)

async def variables(m, edit=False):
    u = R() + "/actions/variables"
    data = (await gh("GET", u))["variables"]
    await screen(m, "edit", "Variables", ["Name", "Value"], [[e(v["name"]), e(v["value"][:80])] for v in data],
        [[btn("Delete " + v["name"], ask_do, f"Delete {v['name']}?", "DELETE", f"{u}/{v['name']}", style="danger", icon="delete")] for v in data]
        + [[btn("New Variable", form, "First line: NAME. Next lines: value.", "POST", u, lambda v: dict(zip(("name", "value"), two(v))), style="success", icon="add")]], edit)

async def people(m, edit=False):
    u = R() + "/collaborators"
    data = await gh("GET", u)
    async def step(msg, name):
        await gh("PUT", f"{u}/{quote(name.strip())}", {"permission": "push"})
        await done(msg, "Invite sent")
    await screen(m, "user", "Collaborators", ["User", "Role"], [[e(x["login"]), x.get("role_name", "")] for x in data],
        [[btn("Remove " + x["login"], ask_do, f"Remove {x['login']}?", "DELETE", f"{u}/{x['login']}", style="danger", icon="delete")] for x in data]
        + [[btn("Invite", prompt, "Send the username.", step, icon="add", style="success")]], edit)

async def hooks(m, edit=False):
    u = R() + "/hooks"
    data = await gh("GET", u)
    await screen(m, "branch", "Webhooks", ["URL", "Active"], [[e(h["config"].get("url", "")), h["active"]] for h in data],
        [[btn(f"Delete {h['id']}", ask_do, "Delete this webhook?", "DELETE", f"{u}/{h['id']}", style="danger", icon="delete")] for h in data]
        + [[btn("New Webhook", form, "Send the webhook URL.", "POST", u, lambda v: {"config": {"url": v, "content_type": "json"}, "events": ["push"]}, style="success", icon="add")]], edit)

async def pages_(m, edit=False):
    u = R() + "/pages"
    try:
        x = await gh("GET", u)
        rows = [[url_btn("Open Site", x["html_url"])], [btn("Disable Pages", ask_do, "Disable Pages?", "DELETE", u, style="danger")]]
        data = [[e(x["html_url"]), x.get("status") or "unknown"]]
    except GHError as ex:
        if "404" not in str(ex):
            raise
        data, rows = [], [[btn("Enable Pages", ask_do, f"Publish branch {S['branch']}?", "POST", u, {"source": {"branch": S["branch"], "path": "/"}}, style="success")]]
    await screen(m, "file", "GitHub Pages", ["Site", "Status"], data, rows, edit)

async def traffic(m, edit=False):
    v, c = await gh("GET", R() + "/traffic/views"), await gh("GET", R() + "/traffic/clones")
    await screen(m, "search", "Traffic, 14 days", ["Type", "Total", "Unique"], [["Views", v["count"], v["uniques"]], ["Clones", c["count"], c["uniques"]]], [], edit)

async def graph(query, **variables_):
    x = await gh("POST", "/graphql", {"query": query, "variables": variables_})
    if x.get("errors"):
        raise GHError(x["errors"][0]["message"])
    return x["data"]

async def discussions(m, edit=False):
    o, n = S["repo"].split("/")
    d = await graph("query($o:String!,$n:String!){repository(owner:$o,name:$n){discussions(first:20){nodes{title url}}}}", o=o, n=n)
    await screen(m, "issue", "Discussions", ["Title"], [[f'<a href="{x["url"]}">{e(x["title"])}</a>'] for x in d["repository"]["discussions"]["nodes"]], [], edit)

# ---------- account ----------
async def projects(m, edit=False):
    d = await graph("{viewer{projectsV2(first:20){nodes{title url}}}}")
    await show(m, head("folder", "Projects") + table(["Name"], [[f'<a href="{x["url"]}">{e(x["title"])}</a>'] for x in d["viewer"]["projectsV2"]["nodes"]]), [[btn("Back", account, icon="back")]], edit)

async def listing(m, slot, title, items, rows, edit):
    html = head(slot, title) + ("<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>" if items else p("<i>Nothing here.</i>"))
    await show(m, html, rows[:40] + [[btn("Back", account, icon="back")]], edit)

async def notes(m, edit=False):
    data = await gh("GET", "/notifications", params={"per_page": 25})
    await listing(m, "issue", "Notifications", [f'<b>{e(x["repository"]["full_name"])}</b>: {e(x["subject"]["title"])}' for x in data],
        [[btn("Mark All Read", do, "PUT", "/notifications", {}, icon="ok", style="success")]], edit)

async def gists(m, edit=False):
    data = await gh("GET", "/gists", params={"per_page": 20})
    await listing(m, "file", "Gists", [f'<a href="{g["html_url"]}">{e(", ".join(g["files"]))}</a>' for g in data],
        [[btn("Delete " + next(iter(g["files"]), g["id"]), ask_do, "Delete this gist?", "DELETE", "/gists/" + g["id"], icon="delete", style="danger")] for g in data]
        + [[btn("New Gist", form, "First line: file name. Next lines: content.", "POST", "/gists",
                lambda v: {"public": False, "files": {two(v)[0]: {"content": two(v)[1]}}}, icon="add", style="success")]], edit)

async def starred(m, edit=False):
    data = await gh("GET", "/user/starred", params={"per_page": 25})
    await listing(m, "star", "Starred", [e(r["full_name"]) for r in data], [[btn(r["full_name"], open_repo, r["full_name"], icon="star")] for r in data], edit)

async def orgs(m, edit=False):
    data = await gh("GET", "/user/orgs")
    await listing(m, "user", "Organizations", [e(o["login"]) for o in data], [[btn(o["login"], org, o["login"])] for o in data], edit)

async def org(m, name, edit=False):
    data = await gh("GET", f"/orgs/{name}/repos", params={"per_page": 30, "sort": "updated"})
    await listing(m, "repo", name, [e(r["name"]) for r in data], [[btn(r["name"], open_repo, r["full_name"], icon="repo")] for r in data], edit)

async def followers(m, edit=False):
    data = await gh("GET", "/user/followers", params={"per_page": 50})
    await listing(m, "user", "Followers", [f'<a href="{u["html_url"]}">{e(u["login"])}</a>' for u in data], [], edit)

async def follow(m, edit=False):
    async def step(msg, name):
        await gh("PUT", "/user/following/" + quote(name.strip()))
        await done(msg, "Followed")
    await prompt(m, "Send the username to follow.", step)

async def find_repos(m, edit=False):
    async def step(msg, q):
        data = (await gh("GET", "/search/repositories", params={"q": q, "per_page": 15}))["items"]
        await listing(msg, "search", "Results", [f'<a href="{r["html_url"]}">{e(r["full_name"])}</a>' for r in data],
                      [[btn(r["full_name"], open_repo, r["full_name"], icon="repo")] for r in data], False)
    await prompt(m, "Send search words.", step)

# ---------- commands ----------
async def command(m, cmd, arg):
    simple = {"start": home, "help": help_, "repos": repos, "me": me, "files": browse,
              "branches": branches, "commits": commits, "issues": issues, "pulls": pulls, "actions": actions, "explorer": api.explorer}
    if cmd in simple:
        await simple[cmd](m)
    elif cmd == "cancel":
        await done(m, "Cancelled.")
    elif cmd == "newrepo":
        await create_repo(m, arg) if arg else await new_repo(m)
    elif cmd == "open" and arg:
        await open_repo(m, arg.strip())
    elif cmd == "newbranch" and arg:
        sha = (await gh("GET", f"{R()}/git/ref/heads/{quote(S['branch'])}"))["object"]["sha"]
        await gh("POST", R() + "/git/refs", {"ref": "refs/heads/" + arg, "sha": sha})
        S["branch"] = arg
        await done(m, "Created and switched to " + arg)
    elif cmd == "newissue" and arg:
        x = await gh("POST", R() + "/issues", {"title": arg}); await done(m, f"Issue #{x['number']} created")
    elif cmd == "search" and arg:
        R()
        x = await gh("GET", "/search/code", params={"q": f"{arg} repo:{S['repo']}", "per_page": 10})
        await show(m, head("search", "Results"), [[btn(i["path"], view, i["path"], icon="file")] for i in x["items"]] + [BACK()])
    elif cmd == "graphql" and arg:
        out = json.dumps(await graph(arg), indent=2)
        await show(m, f'<pre><code class="language-json">{e(out[:25000])}</code></pre>')
    elif cmd == "api" and arg:
        parts = arg.split(maxsplit=2)
        if len(parts) < 2 or not parts[1].startswith("/"):
            raise GHError("Use: /api GET /user")
        x = await gh(parts[0].upper(), parts[1], json.loads(parts[2]) if len(parts) > 2 else None)
        out = json.dumps(x, indent=2) if not isinstance(x, bytes) else "Binary response"
        await show(m, f'<pre><code class="language-json">{e(out[:25000])}</code></pre>')
    elif cmd == "login":
        await connect(m, arg) if arg else await login(m)
    elif cmd == "logout":
        await logout(m)
    elif cmd in ("emojipack", "setemoji", "emojis", "stats", "broadcast") and UID.get() != OWNER:
        await done(m, "This command is for the owner only.")
    elif cmd == "stats":
        await show(m, head("user", "Bot stats") + table(["Users", "Connected"], [[len(store["users"]), len(store["tokens"])]]))
    elif cmd == "broadcast" and arg:
        sent = 0
        for uid in store["users"]:
            try:
                await m.bot.send_rich_message(chat_id=uid, rich_message=InputRichMessage(html=head("hello", "News") + p(e(arg))))
                sent += 1
            except Exception:
                logging.info("Broadcast skipped %s", uid)
            await asyncio.sleep(0.05)
        await done(m, f"Sent to {sent} users")
    elif cmd == "emojipack" and arg:
        pack = await m.bot.get_sticker_set(arg.strip().rstrip("/").split("/")[-1])
        found = {(s.emoji or "").replace("\ufe0f", ""): s.custom_emoji_id for s in pack.stickers if s.custom_emoji_id}
        new = {k: found[v] for k, v in SLOTS.items() if v in found}
        store["emoji"].update(new); save()
        await done(m, f"Set {len(new)} of {len(SLOTS)} slots. See /emojis")
    elif cmd == "setemoji" and arg:
        slot = arg.split()[0]
        ent = next((x for x in m.entities or [] if x.type == "custom_emoji"), None)
        if slot not in SLOTS or not ent:
            raise GHError("Use: /setemoji repo (then one premium emoji)")
        store["emoji"][slot] = ent.custom_emoji_id; save()
        await done(m, "Emoji set for " + slot)
    elif cmd == "emojis":
        await show(m, head("star", "Emoji slots") + p(*[f"{em(k)}<code>{k}</code>: {'set' if k in store['emoji'] else 'empty'}" for k in SLOTS]))
    else:
        await help_(m)

async def fail(m, err):
    await show(m, head("no", "Problem") + p(e(str(err)[:700])), [[btn("Home", home, icon="back")]])

@dp.message(F.chat.type == "private")
async def on_message(m: Message):
    UID.set(m.from_user.id)
    if m.from_user.id not in store["users"]:
        store["users"].append(m.from_user.id)
        save()
    try:
        text = m.text or ""
        if text.startswith(("ghp_", "github_pat_")):
            S["wait"] = None
            return await connect(m, text)
        if text.startswith("/"):
            S["wait"] = None
            parts = text.split(maxsplit=1)
            return await command(m, parts[0][1:].split("@")[0], parts[1] if len(parts) > 1 else "")
        fn, S["wait"] = S["wait"], None
        if not fn:
            return await home(m)
        if m.document:
            if not getattr(fn, "files", False):
                raise GHError("This step needs text. Use Replace File or Upload for files.")
            return await fn(m, (await m.bot.download(m.document)).read())
        if not text:
            raise GHError("Please send text or a file.")
        await fn(m, text)
    except Exception as ex:
        logging.exception("message")
        await fail(m, ex)

@dp.callback_query()
async def on_button(c: CallbackQuery):
    UID.set(c.from_user.id)
    action = ACTIONS.get(c.data)
    if not action or action[0] != c.from_user.id:
        return await c.answer("Old button. Send /start", show_alert=True)
    await c.answer()
    S["wait"] = None
    try:
        await action[1](c.message, *action[2], edit=True)
    except Exception as ex:
        logging.exception("button")
        await fail(c.message, ex)

async def ok(request):
    return web.Response(text="OK")

async def main():
    global http
    logging.basicConfig(level=logging.INFO)
    bot = Bot(os.environ["BOT_TOKEN"])
    global OWNER_LINK
    try:
        chat = await bot.get_chat(OWNER)
        OWNER_LINK = f"https://t.me/{chat.username}" if chat.username else None
    except Exception:
        logging.warning("Owner profile not found. The owner should press /start, then restart.")
    if os.getenv("PORT"):  # Render and Koyeb web services need an open port
        app = web.Application()
        app.router.add_get("/", ok)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(os.environ["PORT"])).start()
    await bot.delete_webhook()
    api.setup(gh, prompt, confirm, home)
    async with aiohttp.ClientSession() as http:
        await bot.set_my_commands([BotCommand(command=c, description=d) for c, d in [
            ("start", "Home"), ("repos", "My repositories"), ("files", "Browse files"),
            ("help", "All commands"), ("cancel", "Stop current step")]])
        await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
