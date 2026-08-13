-- Dedicated RDS account for unfreeze-bot.
--
-- Principle: even if the application code is compromised or injected into,
-- this account can only ever set `users.unfreeze_at` and delete rows from
-- `user_self_exclusions`. It cannot read balances, statuses or credentials,
-- cannot INSERT anywhere, and cannot DELETE from `users`.
--
-- Run as an admin user. Replace the password with the value stored in
-- AWS Secrets Manager — do not commit a real password to this file.

CREATE USER 'unfreeze_bot'@'%' IDENTIFIED BY '<from-secrets-manager>' REQUIRE SSL;

-- users: read only the three columns the bot needs, write only one.
GRANT SELECT (id, phone_number, unfreeze_at) ON `gta-kenya`.`users` TO 'unfreeze_bot'@'%';
GRANT UPDATE (unfreeze_at)                   ON `gta-kenya`.`users` TO 'unfreeze_bot'@'%';

-- user_self_exclusions: full-row SELECT is needed for the before/after
-- snapshot shown in the reply; DELETE performs the actual unfreeze.
GRANT SELECT, DELETE ON `gta-kenya`.`user_self_exclusions` TO 'unfreeze_bot'@'%';

FLUSH PRIVILEGES;

-- Optional but recommended: cap the blast radius of a runaway loop.
ALTER USER 'unfreeze_bot'@'%' WITH MAX_QUERIES_PER_HOUR 5000 MAX_CONNECTIONS_PER_HOUR 500;

-- Verify. Expect exactly the four grants above and nothing else.
--   SHOW GRANTS FOR 'unfreeze_bot'@'%';
--
-- Then verify the boundaries from inside the container:
--   python -m app.cli probe
-- which asserts that `SELECT * FROM users`, INSERT and DELETE on users are all
-- refused. A PASS on those lines means the grants are correctly narrow.
