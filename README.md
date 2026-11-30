# Telegram Direct Link Uploader

A self-hosted Telegram bot that takes a **direct HTTP(S) download link**, downloads the file to its own disk, and uploads it into the Telegram chat — for **$0 in software and API costs**.

It uses **Pyrogram (MTProto)** instead of the HTTP Bot API, so it can upload files up to **2,000 MB** instead of the Bot API's 50 MB.

```
You: https://cdn.example.com/video.mp4?token=...
Bot: ⬇️ Downloading  [########----] 68.4%  1.3 GB / 1.9 GB  12.4 MB/s  ETA 48s
Bot: ⬆️ Uploading to Telegram ...
Bot: [video.mp4]  ← the actual file
```

---

## 1. What you need

| Item | Cost | Where |
|---|---|---|
| Telegram bot token | Free | [@BotFather](https://t.me/BotFather) |
| Telegram API ID + hash | Free | [my.telegram.org](https://my.telegram.org/apps) |
| Python 3.10 or 3.11 | Free | python.org / Linux package manager |
| A place to run it 24/7 | Free options below | your PC, Raspberry Pi, or Oracle Always Free |

You do **not** need a domain, a public IP, or an inbound port. The bot connects outbound to Telegram.

---

## 2. Create the Telegram bot

1. Open [@BotFather](https://t.me/BotFather), send `/newbot`, pick a name and a username ending in `bot`.
2. Copy the **bot token** (`123456789:AA...`).
3. Go to [my.telegram.org/apps](https://my.telegram.org/apps), log in, and create an application (any name; "Desktop" is fine).
4. Copy the **API ID** (a number) and **API Hash** (a 32-character string).

Both are free. The API ID/hash identify the Telegram client library, not a paid service.

---

## 3. Run it locally (5 minutes)

> Use Python 3.10 or 3.11 for the prebuilt `TgCrypto` speed-up. Python 3.12+ also works, but `TgCrypto` is skipped and uploads use slower pure-Python crypto.

```bash
cd telegram-direct-link-bot
python -m venv .venv
```

Activate the virtual environment:

```powershell
# Windows PowerShell
.venv\Scripts\Activate.ps1
```

```bash
# Linux / macOS
source .venv/bin/activate
```

Install and configure:

```bash
pip install -r requirements.txt
cp .env.example .env        # Windows: copy .env.example .env
```

Edit `.env` and fill in `API_ID`, `API_HASH`, `BOT_TOKEN`.

Start the bot:

```bash
python bot.py
```

You should see `Bot started as @yourbot`. Open your bot in Telegram and send `/start`.

### Authorize yourself

By default `ALLOWED_USER_IDS` is empty, which means **anyone who finds the bot can use it**. Fix that before sharing it:

1. Send `/id` to your bot; it replies with your numeric Telegram ID.
2. Put it into `.env`: `ALLOWED_USER_IDS=123456789`
3. Restart the bot.

For multiple people: `ALLOWED_USER_IDS=123456789,987654321`.

---

## 4. Run it 24/7 for free

### Option A — an existing PC, laptop, or Raspberry Pi (truly $0)

This is the best option if you already have hardware that stays on. It also gives you unmetered disk and no cloud egress bill.

- Raspberry Pi 4/5 with 2 GB+ RAM and 8 GB+ free disk (a 2 GB file plus headroom).
- An old laptop/desktop running Linux, or Windows with the bot started at login.
- Make sure the machine does not sleep, and that its upload bandwidth can handle the file sizes you expect.

Use the included `deploy/telegram-direct-link-bot.service` (instructions in Option B) or just keep `python bot.py` running in a terminal / Task Scheduler job.

### Option B — Oracle Cloud Always Free (recommended for cloud)

Oracle's Always Free tier is the best free cloud fit because it includes a generous **10 TB/month outbound transfer** allowance — important, since uploading files to Telegram is outbound traffic. Most other free tiers charge for or cap egress at ~1 GB, which a single video would exceed.

> Oracle asks for a credit/debit card for identity verification. Always Free resources are not supposed to be charged, but check the current terms and stay within the Always Free limits. Capacity for free shapes varies by region, and Oracle may reclaim instances that remain idle for long periods — keep your `.env` and project files so you can recreate the instance if needed.

1. Create an Oracle Cloud account and go to **Compute → Instances → Create instance**.
2. Image: **Ubuntu 22.04**. Shape: **VM.Standard.E2.1.Micro** (Always Free) or **VM.Standard.A1.Flex** (1 OCPU / 6 GB is within the Always Free allowance).
3. Boot volume: **50 GB** (within the Always Free storage allowance).
4. Add your SSH public key and create the instance.
5. **No ingress/security-list changes are needed.** The bot only makes outbound connections.
6. SSH in: `ssh ubuntu@<PUBLIC_IP>`.

Install Python and create a dedicated user:

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip build-essential python3-dev
sudo useradd --system --create-home --shell /usr/sbin/nologin telegrambot
```

`build-essential`/`python3-dev` are only needed on ARM shapes (for example A1), where Pyrogram's optional `TgCrypto` speed-up has no prebuilt wheel and is compiled locally.

Copy the project from your computer (run this on your computer). If you created `.venv` or `downloads` locally, delete them first or copy only the source files — those folders are platform-specific and will be recreated on the server:

```bash
scp -r ./telegram-direct-link-bot ubuntu@<PUBLIC_IP>:/tmp/
```

On the server:

```bash
sudo mv /tmp/telegram-direct-link-bot /opt/telegram-direct-link-bot
sudo chown -R telegrambot:telegrambot /opt/telegram-direct-link-bot
cd /opt/telegram-direct-link-bot

sudo -u telegrambot python3 -m venv .venv
sudo -u telegrambot .venv/bin/pip install -r requirements.txt

sudo cp .env.example .env
sudo nano .env                 # fill in API_ID, API_HASH, BOT_TOKEN, ALLOWED_USER_IDS
sudo chown telegrambot:telegrambot .env
sudo chmod 600 .env
sudo -u telegrambot mkdir -p downloads

sudo cp deploy/telegram-direct-link-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now telegram-direct-link-bot
sudo journalctl -u telegram-direct-link-bot -f
```

The service restarts on crashes and starts on boot. To update later: stop the service, replace the `.py` files, `pip install -r requirements.txt`, start it again.

> If you change `DOWNLOAD_DIR` in `.env`, also update `ReadWritePaths=` in the systemd unit; otherwise `ProtectSystem=strict` will block writes outside the default `downloads/` folder.

### Option C — Docker (any free host or your own machine)

```bash
cp .env.example .env    # edit it first
docker compose up -d --build
docker compose logs -f
```

The SQLite session and temporary files live in the `bot-data` volume. Do not run two containers against the same bot token — Telegram only allows one long-polling/MTProto session per bot, and SQLite will lock. The image installs build tools temporarily so `TgCrypto` can compile on ARM hosts too.

### Free-hosting reality check

| Host | Cost | Suitable? |
|---|---|---|
| Your own PC / Raspberry Pi | $0 | ✅ Best if it stays online |
| Oracle Cloud Always Free | $0, card verification | ✅ 10 TB/month egress, 50 GB boot volume |
| Google Cloud e2-micro free tier | $0 within limits | ⚠️ Only ~1 GB/month egress in many regions; 2 GB uploads can incur charges |
| Render / Koyeb free web services | $0 | ❌ Sleep after inactivity, ephemeral disk, limited RAM |
| Fly.io / Railway | Trial credit, then paid | ❌ Not free long-term |
| Cloudflare Workers | Free tier | ❌ No long-running process or large local disk |

"Free" here means no payment for Telegram or the bot software. Free cloud tiers still have quotas and terms, and your own electricity/bandwidth is not free.

---

## 5. Limits and supported links

### Telegram limits

| Upload method | Max upload | Max download |
|---|---|---|
| HTTP Bot API (`api.telegram.org`) | 50 MB | 20 MB |
| MTProto bot — **this bot** | **~2,000 MB** | n/a (downloads come from HTTP) |

Telegram Premium's 4 GB limit does **not** apply to bot accounts. `MAX_FILE_SIZE_MB` defaults to 2000 and is clamped to that value.

### Direct links only

A direct link starts the file download immediately, without a click-through page. Good examples:

```
https://example.com/files/archive.zip
https://cdn.example.com/video.mp4?token=abc123
https://downloads.example.org/app/release.apk
```

**Not supported** by this version:

- HTML pages with a "Download" button — the bot would save the page, not the file.
- Google Drive / Dropbox / OneDrive **share pages**. (A true `drive.usercontent.google.com/download?...&confirm=t` URL sometimes works for small files, but large files need cookies/confirmation.)
- YouTube, Instagram, TikTok, torrents, magnet links.
- Links that require a logged-in browser session or cookies.
- Sites that block datacenter/cloud IPs or require a browser CAPTCHA.

If a link opens a page in your browser instead of starting a download, it is not a direct link.

### Per-job behavior

- One active job per user; `/cancel` stops it and deletes the partial file.
- `MAX_CONCURRENT_JOBS` (default 2) limits total simultaneous transfers.
- Progress updates every `PROGRESS_INTERVAL` seconds (default 5) to respect Telegram edit rate limits.
- The original file is uploaded byte-for-byte — no transcoding or re-encoding.

---

## 6. How it works

1. The bot receives a private message and extracts the first `http(s)://` URL.
2. The URL is checked: scheme, credentials, DNS resolution, and every redirect hop must point to a **public** IP (basic SSRF protection).
3. The file streams to `downloads/job_.../name.ext.part` in 1 MB chunks; `Content-Length` and the running total are checked against `MAX_FILE_SIZE_MB`.
4. On completion the `.part` file is renamed, then uploaded with `send_document` through MTProto.
5. The job directory is deleted in a `finally` block — success, failure, or cancellation.

No database, Redis, or web server is required. The only persistent state is the Pyrogram session file under `downloads/.session/` and your `.env`.

---

## 7. Security notes

- **Set `ALLOWED_USER_IDS`.** An open bot is an open proxy: strangers can fill your disk and burn your bandwidth.
- Keep `BOT_TOKEN`, `API_HASH`, and `.env` private. If a token leaks, revoke it with `/revoke` in BotFather.
- Leave `ALLOW_PRIVATE_HOSTS=0` on any cloud host. It blocks localhost, LAN, and cloud-metadata addresses.
- Run only one instance per bot token.
- The bot refuses empty files and files over the configured limit, and cleans partial downloads.
- You are responsible for what you download and redistribute. Do not operate a public bot for copyrighted or illegal material.

---

## 8. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `AUTH_KEY_UNREGISTERED`, `401`, or `Access token expired` | Wrong `BOT_TOKEN`, or `API_ID`/`API_HASH` from a different app. Recheck all three; revoke/recreate the token if needed. |
| `API_ID_INVALID` | `API_ID` must be the numeric ID, not the app name. |
| `database is locked` | Two bot processes are using the same session. Stop the extra one (`systemctl status`, `docker ps`). |
| `FloodWait` in logs | Telegram is rate-limiting message edits. Raise `PROGRESS_INTERVAL` to 8–10. |
| `The file is ... over the ... limit` | Telegram's bot upload cap is about 2 GB. Use a smaller file or split it. |
| `Could not resolve the host` | Typo, dead domain, or DNS blocked on the server. |
| `HTTP 403` / `HTTP 401` from the file host | The host blocks cloud IPs, needs cookies, or the token expired. Try the link in a browser; if it needs a login, the bot cannot use it. |
| `TgCrypto` fails to install | Install a C compiler (`sudo apt install build-essential python3-dev`) or remove `TgCrypto` from `requirements.txt`. Pyrogram still works, but uploads use slower pure-Python AES. |
| Downloads fill the disk | Check `df -h`; set a lower `MAX_FILE_SIZE_MB`; stale `job_*` dirs are cleaned at startup. |
| Bot silent in a group | This version only responds in **private chats**, by design. |
| Bot does not start after reboot | `sudo systemctl status telegram-direct-link-bot` and check that `downloads/` exists and is writable by `telegrambot`. |

Run the tests:

```bash
python -m unittest discover -s tests -v
```

---

## 9. Project layout

```
telegram-direct-link-bot/
├── bot.py                  # Telegram handlers, job queue, progress, upload
├── downloader.py           # streaming HTTP download, redirects, SSRF/size checks
├── config.py               # .env parsing and validation
├── utils.py                # filenames, sizes, URL/progress formatting
├── tests/test_utils.py     # unit tests: parsing and formatting
├── tests/test_downloader.py # local-server tests: redirects, limits, cancel, SSRF
├── tests/test_bot_flow.py  # job flow/cleanup tests with mocked Telegram
├── requirements.txt
├── .env.example
├── Dockerfile
├── docker-compose.yml
└── deploy/telegram-direct-link-bot.service
```

## License

MIT — see [LICENSE](LICENSE).
