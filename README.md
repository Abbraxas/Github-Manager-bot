# GitHub Manager Bot
A **public** Telegram bot. Every user connects their **own** GitHub token.

## Setup
1. Create a bot in @BotFather. That account needs *Telegram Premium* for custom emoji.
2. `pip install -r requirements.txt`
3. `cp .env.example .env` and fill `BOT_TOKEN`, `OWNER_ID`, `SECRET_KEY`.
4. `python bot.py`
5. As owner, send `/start`, then `/emojipack https://t.me/addemoji/PACKNAME`. Restart once so the Owner button appears.

Docker: `docker build -t ghbot .` then `docker run -d --env-file .env -v ghbot:/data ghbot`

## Security
Tokens are encrypted with `SECRET_KEY`. Keep `.env` and `data.json` private.
The server owner can technically decrypt tokens, so tell your users.

## Heroku (needs a paid dyno and Postgres)
    heroku login
    git init && git add . && git commit -m "bot"
    heroku create YOUR-APP
    heroku addons:create heroku-postgresql:essential-0
    heroku config:set BOT_TOKEN=xxx OWNER_ID=123 SECRET_KEY=xxx
    git push heroku HEAD:main
    heroku ps:scale worker=1
    heroku logs --tail

## VPS
Fill `.env`, then `docker compose up -d --build`

## Render, Railway, Koyeb
Push to GitHub, create a service from the repo (Dockerfile), and add `BOT_TOKEN`, `OWNER_ID`, `SECRET_KEY`, `DATABASE_URL`.
On Koyeb and Render use a web service with `PORT` set. Free web services may sleep.

**Run only one copy of the bot at a time**, or Telegram returns a Conflict error.

## All GitHub APIs
`/explorer` reads GitHub's official OpenAPI description and shows every REST operation as buttons.
It loads on first use and needs some memory. Some operations need special token types or paid plans.
