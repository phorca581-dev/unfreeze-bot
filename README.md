# unfreeze-bot

Telegram bot that lifts account freezes on the `gta-kenya` database: clears
`users.unfreeze_at` and deletes the matching `user_self_exclusions` rows.

Long polling, so the container opens **no inbound port** and needs no TLS
certificate or reverse proxy. Only outbound 443 (Telegram) and 3306 (RDS).

```
[ container ] ──outbound HTTPS, getUpdates(30s)──► Telegram Bot API
      │
      └──outbound TLS 3306──► RDS MySQL (user: unfreeze_bot, column-level grants)
```

## Step 0 — test Telegram connectivity first

Needs nothing but a token from @BotFather. No database, no whitelist.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
BOT_TOKEN=123456:AA... .venv/bin/python -m app.hello
```

Send the bot any message; it replies `hello 👋` **and tells you your numeric
user_id** — that is the value you put in `ALLOWED_USER_IDS` for the real bot.

## Commands

| Command | Effect |
| --- | --- |
| `/check <門號> …` | Read-only: shows `unfreeze_at` and the self-exclusion rows |
| `/unfreeze <門號> …` | Clears `unfreeze_at`, deletes self-exclusion rows, shows before → after |
| `/ping` | Liveness check; does not touch the database |
| `/help` | Usage |

Numbers may be written `0721221619`, `254721221619`, `+254 721 221 619`,
`0721-221-619`, separated by spaces or commas. `MAX_PHONES_PER_CMD` (default
10) caps one command.

## Phone number storage format

The format actually stored in `users.phone_number` is **not yet confirmed**, so
the default (`PHONE_DB_FORMAT=auto`) queries all four spellings at once:

```sql
WHERE phone_number IN ('0721221619','721221619','254721221619','+254721221619')
```

If a number matches more than one user row, the bot reports `AMBIGUOUS` and
changes nothing rather than guessing. Once the real format is known, pin it —
`PHONE_DB_FORMAT=local|nsn|cc|plus` — for a single-value indexed lookup.

Check the parser without any database access:

```bash
.venv/bin/python -m app.cli normalize 0721221619 +254721221619 0921221619
```

## Running the real bot

```bash
cp .env.example .env      # fill in BOT_TOKEN, ALLOWED_USER_IDS, DB_*
docker compose up -d --build
docker compose logs -f
```

`ALLOWED_USER_IDS` must be non-empty — the bot refuses to start otherwise,
because an unrestricted bot holding UPDATE rights on production is not a state
worth allowing. Non-whitelisted senders match no handler and get no reply.
Keep BotFather's privacy mode **ON**; only private chats are handled.

## CLI (no Telegram involved)

The development harness and the fallback path if Telegram is unreachable:

```bash
python -m app.cli probe                     # connectivity + grant boundaries
python -m app.cli check 0721221619
python -m app.cli unfreeze 0721221619 --yes
python -m app.cli normalize 0721221619      # works without DB settings
```

`probe` asserts both directions: that the allowed reads work, **and** that
`SELECT * FROM users`, `INSERT` and `DELETE` on `users` are all refused. A FAIL
on those lines means the grants in `sql/grants.sql` are too wide.

## Database account

See [sql/grants.sql](sql/grants.sql). The account can only ever set
`users.unfreeze_at` and delete from `user_self_exclusions`; it cannot read
balances, statuses or credentials, cannot INSERT anywhere, and cannot DELETE
from `users`. Column-level grants mean that holds even if this code is
compromised.

Connection: `REQUIRE SSL` with the RDS CA bundle baked into the image at
`/etc/ssl/certs/rds-global-bundle.pem`, `pool_pre_ping=True` and
`pool_recycle=280` (RDS drops idle connections without warning).

Connection settings come from a single `DATABASE_URL`:

```
DATABASE_URL=mysql+pymysql://unfreeze_bot:PASSWORD@endpoint:3306/gta-kenya
```

Special characters in the password must be percent-encoded (`@` → `%40`,
`/` → `%2F`, `#` → `%23`). Setting `DB_HOST`/`DB_USER`/`DB_PASSWORD`/`DB_NAME`
separately still works and is used when `DATABASE_URL` is empty; that form
needs no encoding.

Secrets come from the environment. `.env` is gitignored; in production inject
`BOT_TOKEN` and `DATABASE_URL` from Secrets Manager.

## Operational rules

**Exactly one instance.** Two processes polling the same token get 409 Conflict
from Telegram and updates are split randomly between them. `replicas: 1`,
deploy stop-then-start, never rolling.

**Startup drops the backlog** (`drop_pending_updates=True`). After two days of
downtime, a queue of `/unfreeze` commands must not all execute at once.

**Crash replay is safe.** The offset only advances on the next `getUpdates`, so
a process killed mid-command re-runs it on restart. `unfreeze` is idempotent by
construction (set NULL, DELETE) so a re-run is a no-op. **If a non-idempotent
command is ever added, an `update_id` dedupe table becomes mandatory.**

**Health.** No HTTP port to probe, so `HEALTHCHECK` runs `python -m
app.healthcheck`, which fails if the event loop has not refreshed its heartbeat
file within `HEARTBEAT_MAX_AGE` (90s).

**Audit.** Every unfreeze logs actor, user_id, phone, the previous
`unfreeze_at`, and the row counts changed, to stdout → CloudWatch.

## Tests

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests -q
```

The service tests run against in-memory SQLite with a `users` table that
carries extra columns (`balance`, `status`), so they can assert the unfreeze
path never writes to anything but `unfreeze_at`.
