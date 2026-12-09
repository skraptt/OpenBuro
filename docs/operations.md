# Operations: backups, restore, updates

This page is for whoever looks after the firm's OpenBüro server. Read it once before
going live, and do the restore drill (below) before relying on the backups.

## What is backed up

The `backup` service in `docker-compose.yml` makes one encrypted file per night:

| Part | What it is |
|---|---|
| Database | Everything in PostgreSQL: clients, matters, inbound items, deadlines, tasks, users, audit log (`pg_dump`, custom format) |
| Documents | The storage volume: e-mails, attachments, uploads, voicemails |
| HTTPS CA | Caddy's local certificate authority, so restored servers keep the certificate the office computers already trust (docs/https.md) |
| `.env` | The configuration, including the database password and API keys |
| Manifest | Row counts per table, used to check a restore |

The file is called `openburo-YYYYMMDD-HHMMSS.obk` and is encrypted with AES-256-GCM. The
key is derived from a passphrase (scrypt). Without the passphrase the file is
useless to anyone, **including you**.

Not backed up: AI models (`models` volume, downloaded again) and the Ollama volume.

## Setting it up

1. Choose a passphrase of at least 16 characters, for example five random words. Put it in
   `.env`:

   ```
   OPENBURO_BACKUP_PASSPHRASE=<your own passphrase, never this example>
   ```

2. **Keep the passphrase somewhere other than the server**: on paper in the firm's safe,
   or in the partners' password manager. If the server's disk dies, `.env` dies
   with it, and a backup you cannot decrypt is no backup.

3. Create the backup folder. Ideally use a second disk or a NAS share, not the system disk:

   ```bash
   sudo install -d -o 10001 -m 700 /mnt/backup/openburo
   ```

   Then set it in `.env` (default `./backups` next to `docker-compose.yml`):

   ```
   OPENBURO_BACKUP_HOST_DIR=/mnt/backup/openburo
   OPENBURO_BACKUP_TIME=02:30        # local time (OPENBURO_TIMEZONE)
   OPENBURO_BACKUP_KEEP=14           # newest N files are kept, older ones deleted
   ```

4. `docker compose up -d`. Make the first backup right away and check it:

   ```bash
   docker compose run --rm backup python -m core.ops.backup create
   docker compose run --rm backup python -m core.ops.backup list
   ```

5. **Copy the backups off the premises.** A fire or a burglary takes the server and the
   NAS together. Copy the folder regularly to a second place: an external disk taken home
   by a partner, or a cloud storage. The files are encrypted, so a cloud copy does not
   expose client data. Still, check with your bar's rules (in Türkiye KVKK, in Germany
   § 43e BRAO for service providers) and prefer a provider in the EU/Türkiye. Example with
   rclone, nightly after the backup:

   ```
   15 4 * * *  rclone copy /mnt/backup/openburo remote:openburo-backups
   ```

The system status page (**Admin → System**) shows the time and size of the last backup. It
turns yellow when the last success is older than 26 hours and red when the last
attempt failed. Failures are also in the audit log (`system.backup.failed`, without
any content) and in `docker compose logs backup`.

## Restore drill: test a backup without touching anything

Do this after setting up, then every few months. `verify` decrypts the file, loads the
database into a temporary database next to the real one, compares the row counts
with the manifest, and deletes the temporary database again. Live data is not changed.

```bash
docker compose run --rm backup python -m core.ops.backup verify /var/lib/openburo/backups/openburo-20261208-023000.obk
```

`OK: 13 tables, … rows match the backup's manifest` means the backup is complete and
the passphrase is right. Write the date of the drill down somewhere.

## Restoring for real

For example after a broken disk, or to move to a new server.

1. Install OpenBüro on the server (README), with an `.env` containing at least
   `POSTGRES_PASSWORD` and the **same** `OPENBURO_BACKUP_PASSPHRASE`. Copy the `.obk`
   file into the backup folder.
2. Start the database and stop the services that write (on a new server they may not be running yet):

   ```bash
   docker compose up -d db
   docker compose stop api worker
   ```

3. If the server still has data worth keeping, make a backup of it first (`create`).
4. Restore:

   ```bash
   docker compose run --rm backup python -m core.ops.backup restore /var/lib/openburo/backups/openburo-20261208-023000.obk --yes
   ```

   This replaces the database and the documents, restores the HTTPS CA, and writes the
   backed-up configuration next to the backup file as `openburo-….env` (readable only
   by its owner). It does **not** overwrite your current `.env`. Compare the two and copy
   over what you need (API keys, mailbox settings). Delete the `.env` copy afterwards.

5. `docker compose up -d`, log in, look at a few matters and documents. The restore is
   in the audit log as `system.restore`.

Without `--yes`, `restore` only prints what it would do.

## Updating OpenBüro

Database migrations only go forward. The way back from a failed update is therefore
**the backup from just before the update**, not an older program version on the newer
database.

1. Read the release notes / the merged pull requests since your version.
2. Make a fresh backup and verify it:

   ```bash
   docker compose run --rm backup python -m core.ops.backup create
   docker compose run --rm backup python -m core.ops.backup verify /var/lib/openburo/backups/<newest file>
   ```

3. Note the current version, then fetch the new one:

   ```bash
   git rev-parse HEAD > ../openburo-previous-version
   git pull
   ```

4. Rebuild and restart. The `api` and `worker` containers run the database migrations
   when they start:

   ```bash
   docker compose build
   docker compose up -d
   docker compose logs -f api   # wait for "Application startup complete"
   ```

5. Check: log in, **Admin → System** shows the new version, all green.

### If the update goes wrong

```bash
docker compose stop api worker
git checkout "$(cat ../openburo-previous-version)"
docker compose build
docker compose run --rm backup python -m core.ops.backup restore /var/lib/openburo/backups/<backup from step 2> --yes
docker compose up -d
```

Anything that arrived between the backup and the rollback (e-mails) is fetched again
from the mailbox. Notes and approvals entered in that time must be entered again.

### Updating the base images

`postgres:16` and Caddy get security updates. `docker compose pull && docker compose up -d`
fetches them. Stay on PostgreSQL **16**. Moving to a new major version (17, …)
is a migration (backup, new volume, restore), not an update.
