# prozorro-tender-bot

[![CI](https://github.com/IjdmLoverI/prozorro-tender-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/IjdmLoverI/prozorro-tender-bot/actions/workflows/ci.yml)

A Telegram bot that watches [ProZorro](https://prozorro.gov.ua), Ukraine's public procurement
system, and sends you new tenders that match your filters while they still accept offers.
It is a personal portfolio project by Kyrylo Buchynskyi, not a client product.

> 🇺🇦 **Коротко українською.** Бот стежить за новими тендерами на Prozorro і надсилає ті, що
> підходять під ваші фільтри: ключові слова, коди ДК021, області, бюджет. Тендери приходять
> одразу або раз на день дайджестом; усі збіги за тиждень можна забрати в Excel.

<p align="center">
  <img src="docs/screenshot-chat.png" width="460"
       alt="The real bot in Telegram: a saved filter, the Excel export and a new tender card">
</p>

## Try it without a token

```bash
docker compose up
```

Then open <http://127.0.0.1:8080>. There is no login and no key. The page replays a short chat:
a new user builds a filter, gets the Excel file, then a new tender arrives and is sent as a
card. It runs the real dialogue, matcher, poller and notifier against four tenders recorded
from the live ProZorro API on 1 October 2026. Only Telegram and the live API are replaced.
To see the same chat in a terminal: `docker compose run --rm demo python -m tenderbot demo`.

## Features

- **Filters** built in a five-step dialogue:
  - keywords, matched by word start, so «ноутбук» finds «ноутбуків»;
  - minus-words;
  - ДК021 (CPV) codes in full or by prefix;
  - regions picked with buttons;
  - a budget range.
- **Instant cards** for every new tender: title, buyer, region, amount with VAT note,
  deadline, ДК021 code, and a button that opens the tender on Prozorro.
- **Daily digest** at an hour you choose, Kyiv time. Long digests come with an Excel file.
- **Excel export** of everything matched in the last 7 days, with clickable links.
- **A new filter checks tenders already seen.** They go to Excel instead of a burst of
  messages, so you get value from the first minute.
- **Pause / resume**, and auto-pause for users who blocked the bot.
- Only open competitive procedures are sent. Direct-contract reports and negotiations are
  skipped.

## How it works

```
ProZorro public API ──► poller ──► SQLite ──► notifier ──► Telegram
  /tenders feed           │         tenders      instant / daily digest
  /tenders/{id}           │         matches
                          └─ matcher: keywords · ДК021 · regions · budget
```

**Polling the feed**
- The ProZorro `/tenders` feed lists every change, oldest first, with an opaque `offset` for
  the next page.
- On the first start the bot reads the feed backwards for `BACKFILL_HOURS`, then follows it
  forward from the saved offset, so a restart neither loses nor repeats tenders.
- The feed only carries status and procedure type. Full details are fetched once per tender
  (5 at a time), with retries and backoff on 429/5xx. A stored tender is not read again, so the
  bot does not notice a moved deadline or a cancellation.

**Storing and sending**
- Stored tenders are trimmed to the fields the bot uses; buyers' contact persons are never
  saved.
- Tenders that have ended are deleted 30 days after the bot first saw them.
- The notifier stays under Telegram's limits: about 25 messages a second overall and one a
  second per chat. It honours `retry_after`.

## Run it

Run the real bot with a token from [@BotFather](https://t.me/BotFather):

```bash
cp .env.example .env              # set BOT_TOKEN
docker compose up -d --build bot
docker compose logs -f bot
```

Open the bot in Telegram, press **/start** and then **➕ Новий фільтр**. Without Docker, use
Python 3.12+: `pip install -e . && python -m tenderbot`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `BOT_TOKEN` | — | Token from @BotFather (required) |
| `ADMIN_CHAT_ID` | — | Your chat id; enables `/digest_now` to send your digest immediately |
| `DATABASE_URL` | `sqlite+aiosqlite:///data/tenderbot.db` | Any SQLAlchemy async URL |
| `POLL_INTERVAL` | `60` | Seconds between feed checks when nothing is new |
| `BACKFILL_HOURS` | `6` | How far back to look on the very first start |
| `TZ` | `Europe/Kyiv` | Time zone for digests, dates and Excel |

## Development

Tests and lint run in Docker, so nothing is installed on your machine (145 tests):

```bash
docker build --target dev -t tenderbot-dev .
docker run --rm tenderbot-dev sh -c "pytest -q && ruff check . && ruff format --check ."
```

Or with Python 3.12+: `pip install -e ".[dev]"`, then the same three commands.

What the tests cover:
- the API client against a mocked transport: paging, backfill, retries, `Retry-After`;
- the matcher on real tenders recorded from the live API (`scripts/record_fixtures.py`);
- storage on a temporary SQLite file;
- the poller with a fake client;
- the no-token demo and its page (`src/tenderbot/demo/`);
- delivery and the whole Telegram dialogue, through a recording Bot session that never
  talks to Telegram.

```
src/tenderbot/
  prozorro.py   API client: feed pages, backfill, tender details, retries
  poller.py     follows the feed, stores open tenders, records matches
  matcher.py    filter logic and parsing of what users type
  db.py         SQLAlchemy models and queries
  notifier.py   instant cards and daily digests with rate limiting
  texts.py      every message, card and summary (Ukrainian)
  export.py     Excel workbook
  bot/          aiogram handlers: menu, filter wizard, keyboards
  demo/         no-token demo: recorded tenders, recording Bot session, HTML page
```

## Data

The bot reads only the public, key-less ProZorro API (open data under the Law of Ukraine
"On Public Procurement"). For each user it stores the Telegram chat id, the filters and the
delivery settings.

## License

MIT
