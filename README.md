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

## Interface

There are no commands. Anyone sends a plain message; every all-digit token in
it is treated as a phone number and unfrozen:

```
727669645
716801764
748068283 他此前无限期关闭了账户，如今希望回归
```

Tokens are split on whitespace only and must be digits end to end, so the
trailing note above is ignored and `727669645,` with a comma is not a number.
`MAX_PHONES_PER_CMD` (default 100) caps one message; a larger paste is refused
rather than executed.

The reply is two lists of phone numbers — the ones unfrozen, and the ones with
no matching user — plus a third only when something was found but deliberately
not written.

## Phone numbers are opaque strings

A `phone_number` is a string that happens to consist entirely of digits. This
code does not interpret its structure: there is no country code to strip, no
trunk prefix to remove, no length or leading digit to validate.

**A leading zero is part of the value.** `0724833070` and `724833070` are two
different phone numbers, not two spellings of one, and neither is rewritten
before it reaches the database:

```sql
WHERE phone_number IN ('0724833070', '727669645', …)   -- exactly as received
```

The consequence is that the stored value must match what was sent, character
for character. If a number appears on more than one row, the bot reports it as
ambiguous and changes nothing rather than guessing.

Check what a message parses into, without touching the database:

```bash
.venv/bin/python -m app.cli parse "0724833070 727669645 他希望回歸"
```

## Running the real bot

```bash
cp .env.example .env      # fill in BOT_TOKEN and DATABASE_URL
docker compose up -d --build
docker compose logs -f
```

### Who can use it

There is no sender whitelist. Any Telegram user who can reach the bot — in a
private chat or in any group it has been added to — can cause an unfreeze by
sending digits. `MAX_PHONES_PER_CMD` (default 100) is the only limit on a single
message.

**For group messages to arrive at all, BotFather's privacy mode must be
DISABLED** (`/setprivacy` → Disable). While privacy mode is on, a bot with no
commands receives nothing in a group, so it will look inert there. Disabling it
means Telegram delivers *every* message in every group the bot is in.

## CLI (no Telegram involved)

The development harness and the fallback path if Telegram is unreachable:

```bash
python -m app.cli probe                     # connectivity + grant boundaries
python -m app.cli lookup 0721221619         # read-only: does a user exist?
python -m app.cli check 0721221619          # read-only, with detail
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
downtime, a queue of messages must not all execute at once — every one of them
is a write.

**Crash replay is safe.** The offset only advances on the next `getUpdates`, so
a process killed mid-message re-runs it on restart. The unfreeze is idempotent
by construction (set NULL, DELETE) so a re-run is a no-op. **If a
non-idempotent action is ever added, an `update_id` dedupe table becomes
mandatory.**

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
