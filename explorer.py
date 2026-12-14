"""Every REST operation from GitHub's official OpenAPI description, as buttons."""
import json, os, re
from urllib.parse import quote
import aiohttp
from ui import *

SPEC_URL = os.getenv("SPEC_URL", "https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json")
OPS = {}   # category -> list of operations
S = Session()
gh = prompt = confirm = home = None

def setup(*funcs):
    global gh, prompt, confirm, home
    gh, prompt, confirm, home = funcs

def resolve(spec, node):
    while "$ref" in node:
        ref, node = node["$ref"], spec
        for part in ref[2:].split("/"):
            node = node[part]
    return node

def parse(spec):
    ops = {}
    for path, item in spec["paths"].items():
        for method, op in item.items():
            if method not in ("get", "post", "put", "patch", "delete"):
                continue
            params = [resolve(spec, x) for x in item.get("parameters", []) + op.get("parameters", [])]
            body = resolve(spec, op.get("requestBody", {})).get("content", {}).get("application/json", {}).get("schema", {})
            body = resolve(spec, body)
            fields = {x["name"]: (bool(x.get("required")), x["in"]) for x in params if x["in"] in ("path", "query")}
            for name in body.get("properties", {}):
                fields.setdefault(name, (name in body.get("required", []), "body"))
            ops.setdefault((op.get("tags") or ["other"])[0], []).append(dict(
                m=method.upper(), path=path, name=op.get("summary", path), fields=fields,
                host=(op.get("servers") or [{}])[0].get("url", "")))
    return ops

async def load():
    if OPS:
        return
    async with aiohttp.ClientSession() as s:
        async with s.get(SPEC_URL, timeout=aiohttp.ClientTimeout(total=120)) as r:
            r.raise_for_status()
            spec = json.loads(await r.read())
    OPS.update(parse(spec))

async def explorer(m, page=0, edit=False):
    await load()
    cats = sorted(OPS)
    rows = [[btn(f"{c} ({len(OPS[c])})", category, c, icon="folder") for c in cats[i:i + 2]] for i in range(page * 20, min(page * 20 + 20, len(cats)), 2)]
    nav = [btn("Prev", explorer, page - 1, icon="back")] if page else []
    if page * 20 + 20 < len(cats):
        nav.append(btn("Next", explorer, page + 1, icon="next"))
    total = sum(map(len, OPS.values()))
    await show(m, head("search", "All GitHub APIs") + p(f"<b>{total}</b> operations. Pick a category.") +
               p(f"Open repo: <code>{e(S['repo'] or 'none')}</code>"), rows + [nav, [btn("Home", home, icon="back")]], edit)

async def category(m, cat, page=0, edit=False):
    ops = OPS[cat]
    rows = [[btn(o["name"], detail, o, style={"DELETE": "danger", "GET": "primary"}.get(o["m"], "success"))] for o in ops[page * 10:page * 10 + 10]]
    nav = [btn("Prev", category, cat, page - 1, icon="back")] if page else []
    if page * 10 + 10 < len(ops):
        nav.append(btn("Next", category, cat, page + 1, icon="next"))
    await show(m, head("folder", cat) + p(f"Page {page + 1}"), rows + [nav, [btn("Categories", explorer, icon="back")]], edit)

def defaults(op):
    got = {}
    if S["repo"]:
        owner, repo = S["repo"].split("/")
        got = {k: v for k, v in (("owner", owner), ("repo", repo)) if k in op["fields"]}
    return got

async def detail(m, op, edit=False):
    auto = defaults(op)
    rows = [[f"<code>{e(k)}</code>", "Yes" if req else "No", "Filled" if k in auto else where] for k, (req, where) in list(op["fields"].items())[:40]]
    html = head("action", op["name"]) + p(f"<code>{op['m']} {e(op['path'])}</code>") + (table(["Field", "Required", "Where"], rows) if rows else p("No inputs needed."))
    buttons = [[btn("Run Now", start, op, {}, icon="ok", style="success")]]
    if op["fields"]:
        buttons.append([btn("Enter Values", ask_values, op, icon="edit", style="primary")])
    await show(m, html, buttons + [[btn("Categories", explorer, icon="back")]], edit)

async def ask_values(m, op, edit=False):
    async def step(msg, text):
        if text.lstrip().startswith("{"):
            values = json.loads(text)
        else:
            values = {}
            for line in filter(str.strip, text.splitlines()):
                name, sep, raw = line.partition("=")
                if not sep:
                    raise ValueError("Use one name=value per line.")
                raw = raw.strip()
                if raw[:1] in "[{" or raw in ("true", "false", "null") or raw.isdigit():
                    try:
                        raw = json.loads(raw)
                    except ValueError:
                        pass
                values[name.strip()] = raw
        await start(msg, op, values)
    await prompt(m, "Send one name=value per line, or one JSON object.", step)

async def start(m, op, values, edit=False):
    values = {**defaults(op), **values}
    missing = [k for k, (req, _) in op["fields"].items() if req and k not in values]
    if missing:
        await show(m, head("no", "Missing values") + p(e(", ".join(missing))), [[btn("Enter Values", ask_values, op, icon="edit", style="primary")]], edit)
    elif op["m"] == "GET":
        await run(m, op, values)
    else:
        target = ", ".join(f"{k}={v}" for k, v in values.items())[:500]
        await confirm(m, f"Run {op['m']} {op['path']} with {target or 'no values'}?", run, op, values)

async def run(m, op, values, edit=False):
    path, query, body = op["path"], {}, {}
    for k, v in values.items():
        where = op["fields"].get(k, (False, "body"))[1]
        if where == "path":
            text = str(v)
            if ".." in text.split("/"):
                raise ValueError("Invalid path value.")
            path = path.replace("{" + k + "}", quote(text, safe="/" if k in ("path", "ref", "branch") else ""))
        elif where == "query":
            query[k] = str(v).lower() if isinstance(v, bool) else str(v)
        else:
            body[k] = v
    if re.search(r"{\w+}", path):
        raise ValueError("A path value is missing.")
    if "uploads." in op["host"]:
        raise ValueError("To upload files, use Releases inside a repository.")
    result = await gh(op["m"], path, body or None, params=query or None)
    out = result.decode(errors="replace") if isinstance(result, bytes) else json.dumps(result, indent=2, ensure_ascii=False)
    if len(out) > 12000:
        await m.bot.send_document(m.chat.id, aiogram_file(out.encode(), "result.json"))
    await show(m, head("ok", "Result") + f'<pre><code class="language-json">{e(out[:12000])}</code></pre>',
               [[btn("Run Again", detail, op, icon="action", style="primary"), btn("Categories", explorer, icon="back")]])

from aiogram.types import BufferedInputFile as aiogram_file
