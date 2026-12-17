# systemd-docker-compose-automation

[![Checks](https://github.com/StephanKa/systemd-docker-compose-automation/actions/workflows/checks.yml/badge.svg)](https://github.com/StephanKa/systemd-docker-compose-automation/actions/workflows/checks.yml)

`src/compose-systemd.py` turns a list of Docker Compose project folders into
systemd units and (optionally) a borgmatic config, so that:

- every project is started at boot and can be stopped/started as a group,
- a backup stops the group, runs borgmatic (or a custom command), and
  attempts to restart all configured projects after success or failure.

## What gets generated

For a target name `<target>` (default `myapps`):

| File | Purpose |
|---|---|
| `<target>.target` | groups all projects |
| `<target>-<folder>.service` | one per project folder (`docker compose up -d` / `stop`) |
| `<target>-ntfy-notify@.service` | optional ntfy notification handler for project startup failures |
| `<target>-backup.service` | optional: stop target -> backup -> attempt to restart target |
| `<target>-backup.timer` | optional schedule for the backup |
| `/etc/borgmatic.d/<target>.yaml` | borgmatic config (with `--borg-repo`) |

Normal generation **overwrites files at generated unit paths**, even if they
were hand-written. Update mode checks the target and selected project units
and refuses files not marked as generated for that target.
Use a dedicated target name and preview before applying.
Stale units are disabled and removed only when marked as generated for the
same target; unrelated hand-written units are not pruned. An existing
borgmatic config without the script's generated marker is not overwritten.

Backups restart all configured projects, including projects that were stopped
before the backup. Restarting is not guaranteed if the host fails or Docker /
systemd cannot start a project. Project units wait up to four minutes for
Compose containers to reach `running` (or `healthy` when a health check is
configured); a startup failure is reported by systemd. This is a startup check,
not ongoing monitoring, so use `docker compose ps` and application health
checks to inspect containers after startup. When configured, a failed project
start triggers an ntfy notification with the failed unit name and a journal
lookup hint.

## Requirements

- Linux with systemd, Docker with the `docker compose` plugin
- Python 3.8+ (standard library only for non-interactive use; optional
  [Questionary](https://questionary.readthedocs.io/) framework for guided setup)
- For backups: `borgmatic` and `borg`, available to root on this host (and
  `borg` on the remote host if the repository is reached via SSH)
- For guided setup and development:
  [uv](https://docs.astral.sh/uv/getting-started/installation/)

The generated config uses borgmatic's flat configuration format, introduced
in **1.8.0**. The commands below assume **borgmatic 1.9.0+ and Borg 1.x**;
older borgmatic versions call `repo-create` / `repo-list` `init` / `rlist`.
Borg 2.x requires different encryption modes and repository migration; do
not use the Borg 1.x initialization commands below for Borg 2.x. See the
[borgmatic setup](https://torsion.org/borgmatic/how-to/set-up-backups/) and
[upgrade guidance](https://torsion.org/borgmatic/how-to/upgrade/).

## Quick start

Clone the repository and run all script commands from its root. No Python
dependencies are needed for non-interactive use. Project folders can be
relative to the current directory or absolute; these examples use absolute
paths to avoid ambiguity.

```bash
git clone https://github.com/StephanKa/systemd-docker-compose-automation.git
cd systemd-docker-compose-automation

# Preview units without writing files or starting projects.
python3 src/compose-systemd.py --dry-run -t myapp /opt/jellyfin /opt/nextcloud

# Generate units, enable them at boot, and start the projects now.
sudo python3 src/compose-systemd.py -t myapp /opt/jellyfin /opt/nextcloud
```

For a new backup repository, complete [first-time backup setup](#first-time-backup-setup)
before adding a timer. Starting projects once before generating the backup
config lets Docker create their named volumes so they can be discovered.

### Guided setup

From the repository checkout, install the optional terminal framework and
start the wizard:

```bash
uv sync --extra interactive
uv run python src/compose-systemd.py --interactive
```

The wizard explains project grouping, optional ntfy startup notifications,
backup choices (none, borgmatic, or a custom command), repositories, excludes,
retention, scheduling, and startup.
Enter accepts a displayed default; add directories, repositories, and exclude
patterns one at a time, then submit an empty answer to finish each list.
Command-line options and folders prefill the prompts, for example:

```bash
uv run python src/compose-systemd.py --interactive --dry-run -t myapp /opt/jellyfin
```

To choose projects from a parent directory, select **Scan a parent directory**
in the wizard, or prefill that mode and directory with:

```bash
uv run python src/compose-systemd.py --interactive --project-dir /srv/docker
```

For example, `/srv/docker/serviceA/docker-compose.yml` and
`/srv/docker/serviceB/docker-compose.yml` appear as `serviceA` and `serviceB`
in a sorted checkbox list. Press Space to toggle projects and Enter to accept;
select at least one. Only immediate subdirectories containing a supported
Compose file are listed; the parent itself and deeper nested projects are not
included. Relative paths and `~` are supported. Positional project folders
prefill checked entries when they match discovered projects; the final selection
replaces that folder list. Scanning errors or finding no projects stops setup
without changes.

Selected projects get service units and, if Borgmatic is enabled, their folders
and discovered volumes become backup sources. Unselected projects are excluded
from those sources. A custom backup command still controls its own backup scope.
Manual project-directory entry remains available.

The wizard reads generated units for the chosen target from the unit directory.
When available, **Select existing projects** offers their current
`WorkingDirectory` paths as a checked project list; paths without a Compose file
are reported and omitted. Existing projects also prefill checked entries when
scanning, unless positional folders supply the selection. Backup and ntfy
settings still come from command-line options and your answers, not from
existing unit files.

Review the live file plan and explicitly confirm before anything is generated.
It labels files as create, update, unchanged, or remove and displays unified
diffs, including the Borgmatic configuration and stale generated units.
Choose **Apply all changes** or **Choose changes individually** to update/remove
a file, keep it, or skip creating a new file.
**Refresh** rereads files and Docker backup sources; **Edit setup** returns to
the questions and discovers projects again. Unmanaged files and files generated
for another target are never overwritten.

After final confirmation, files and backup sources are checked again. If they
changed during the session, the wizard requires a refreshed review and another
confirmation. Unchanged and kept files are not rewritten, and only approved
stale units are disabled and removed. The selected boot-enabling and startup
options still apply to selected services, even when their files are unchanged.
Choose preview mode to print files and commands without changing anything.
Applying requires write access to the unit directory (normally root), just
like non-interactive use. To apply as root using the installed environment:

```bash
sudo .venv/bin/python src/compose-systemd.py --interactive
```

Ctrl-C, end-of-input, or declining the final confirmation cancels without
changes. Interactive mode requires a terminal; unattended invocations should
continue using the existing options. The wizard does **not** create passphrase
files, initialize Borg repositories, or configure SSH; follow the one-time
backup instructions below. A configured backup timer is enabled and
started even when project startup is disabled. For a new backup repository,
leave scheduling disabled until initialization and a successful first backup.

## Usage examples

### Updating generated services and backup configuration

Use `--update` to regenerate the target, selected project services, and optional
backup configuration. For unattended updates, supply the complete desired project
list and backup options again; previous options are not loaded from generated
files. Omitted projects and backup units are pruned as in normal generation.
Interactive updates discover existing projects and let you review diffs and
choose which changes and removals to apply, as described above. This does not
pull container images or restart already-active project services.

```bash
# Unattended update of an existing setup.
sudo python3 src/compose-systemd.py --update -t myapp \
  --borg-repo /mnt/backup/borg --timer '*-*-* 03:00:00' \
  /opt/jellyfin /opt/nextcloud

# Guided update, with command-line values prefilled.
sudo .venv/bin/python src/compose-systemd.py --interactive --update \
  -t myapp /opt/jellyfin /opt/nextcloud
```

The update checks for the generated target and each selected project service
in `--unit-dir` before making changes. If any are missing, interactive mode
offers to generate them and still requires final setup confirmation.
Non-interactive mode exits without changes and suggests running normal
generation or adding `--generate-missing`. Use that flag to explicitly allow
a first-time setup or newly added projects in unattended updates:

```bash
sudo python3 src/compose-systemd.py --update --generate-missing \
  -t myapp /opt/jellyfin /opt/nextcloud
```

`--generate-missing` requires `--update` and never bypasses checks on existing
target/project files. `--dry-run` works with either mode and applies the same
checks without writing files or changing systemd state.

### Generation examples

Preview everything, change nothing:

```bash
sudo python3 src/compose-systemd.py --dry-run -t myapp \
  --borg-repo /mnt/backup/borg /opt/jellyfin /opt/nextcloud
```

This preview does not write files or change systemd state, but it does query
Docker to discover backup sources. Use root (as above) or a user with access
to the Docker daemon; inspect any notes about omitted volumes.

Units only, no backup:

```bash
sudo python3 src/compose-systemd.py -t myapp /opt/jellyfin /opt/nextcloud
```

Units + borgmatic backup every night at 03:00, **after repository setup and
a successful first backup**:

```bash
sudo python3 src/compose-systemd.py -t myapp \
  --borg-repo ssh://user@host/./borg-repo \
  --timer '*-*-* 03:00:00' \
  /opt/jellyfin /opt/nextcloud
```

Timers use the host's timezone and `Persistent=true`: a missed run can fire
when the timer starts. Do not enable one before the repository is ready.

Two repositories, excludes, and bind mounts outside the project folders:

```bash
sudo python3 src/compose-systemd.py -t myapp \
  --borg-repo ssh://user@host/./borg-repo --borg-repo /mnt/usb/borg \
  --exclude '*/cache' --exclude '*/transcodes' \
  --include-external-binds \
  --keep-daily 14 --keep-weekly 8 --keep-monthly 12 \
  /opt/jellyfin /opt/nextcloud
```

Reuse a borgmatic service you already configured (no repository or config is
created; not combinable with `--borg-repo`/`--backup-cmd`). The script parses
`systemctl show` for the unit and warns if it is not loaded, if its own timer
would back up while the projects run, or if its config does not mention a
project folder. Two ways to integrate it:

```bash
# Recommended: myapp-backup.service stops the projects, runs
# `systemctl start --wait borgmatic.service`, then restarts the projects.
# Disable borgmatic.timer and schedule with --timer (single scheduler).
sudo python3 src/compose-systemd.py -t myapp \
  --borg-service borgmatic.service --timer '*-*-* 03:00:00' /opt/jellyfin /opt/nextcloud

# Alternative: keep borgmatic.timer. A drop-in
# borgmatic.service.d/myapp-compose.conf adds ExecStartPre/ExecStopPost to
# stop/start the projects around every run; no backup unit is generated.
sudo python3 src/compose-systemd.py -t myapp \
  --borg-service borgmatic.service --borg-service-patch /opt/jellyfin /opt/nextcloud
```

The wrapper is preferred: your service stays untouched, and manual runs
through `myapp-backup.service` and scheduled runs behave identically. The
drop-in is removed again on the next run without `--borg-service-patch`.
`--borg-service` is also available in the guided setup ("Existing borgmatic
service").

Custom backup command instead of borgmatic (not combinable with `--borg-repo`):

```bash
sudo python3 src/compose-systemd.py -t myapp \
  --backup-cmd '/opt/backup-all.sh' /opt/jellyfin /opt/nextcloud
```

Send ntfy notifications when a project service fails to start:

```bash
sudo python3 src/compose-systemd.py -t myapp \
  --ntfy-url https://ntfy.example/my-topic \
  --ntfy-token-file /etc/ntfy/token \
  /opt/jellyfin /opt/nextcloud
```

`--ntfy-url` is the full HTTP(S) publish URL, including its topic. The optional
token file contains only the bearer token; keep it readable only by root
(typically `chmod 600`). Omit `--ntfy-token-file` for an unauthenticated topic.
Use HTTPS when sending a token over an untrusted network.
The handler uses Python's standard library and sends a POST to ntfy when a
project unit fails; notification delivery errors are recorded in that handler's
systemd journal.

Enable the project services without starting them now:

```bash
sudo python3 src/compose-systemd.py -t myapp --no-start /opt/jellyfin /opt/nextcloud
```

`--no-start` does not stop already-running projects and does **not** suppress
timer activation. Reapplying without backup options removes the previously
generated backup service and timer for this target.

Run a backup manually and watch it:

```bash
sudo systemctl start myapp-backup.service
sudo journalctl -u myapp-backup.service -e
```

`systemctl start` waits for this oneshot backup to finish. To follow its
progress while it runs, use `sudo journalctl -u myapp-backup.service -f`
in a second terminal.

Stop / start all projects:

```bash
sudo systemctl stop myapp.target
sudo systemctl start myapp.target
```

Show what was generated:

```bash
systemctl cat myapp-backup.service
systemctl list-timers 'myapp-*'
```

## Options

| Option | Meaning |
|---|---|
| `-i, --interactive` | guided terminal setup with explanations and final confirmation; folders are optional in this mode |
| `--update` | regenerate units and backup configuration after checking for a generated target and selected project services |
| `--generate-missing` | explicitly allow missing target/project units to be generated during `--update`, without prompting |
| `--project-dir` | prefill interactive scanning of immediate subdirectories for a selectable list of Compose projects; requires `--interactive` |
| `FOLDER...` | project folders, each needs a compose file (`compose.yaml`, `compose.yml`, `docker-compose.yaml`, `docker-compose.yml`) |
| `-t, --target` | target name without `.target` (default `myapps`) |
| `--unit-dir` | where to write units (default `/etc/systemd/system`) |
| `--no-start` | enable project services without starting them now; timers still start |
| `--dry-run` | print generated files and commands, change nothing |
| `--ntfy-url` | ntfy HTTP(S) publish URL, including topic, for project startup failures |
| `--ntfy-token-file` | optional file containing a raw bearer token; requires `--ntfy-url` |
| `--backup-cmd` | absolute path (plus arguments) of a custom backup command |
| `--backup-dir` | extra path for `RequiresMountsFor=` in the backup unit |
| `--timer` | create, enable, and start a backup timer; systemd `OnCalendar` syntax; requires a backup |
| `--borg-service` | use an existing borgmatic service unit instead of generating a config |
| `--borg-service-patch` | with `--borg-service`: write a drop-in stopping/starting the projects around its runs instead of a backup unit |
| `--borg-repo` | borg repository path or URL, repeatable; enables borgmatic |
| `--borg-config` | config file (default `/etc/borgmatic.d/<target>.yaml`) |
| `--borg-passphrase-file` | passphrase file (default `/etc/borgmatic/<target>.passphrase`) |
| `--exclude` | borg exclude pattern, repeatable |
| `--include-external-binds` | also back up bind mounts outside the project folders |
| `--keep-daily` | daily archives to retain (default 7) |
| `--keep-weekly` | weekly archives to retain (default 4) |
| `--keep-monthly` | monthly archives to retain (default 6) |

## What goes into the borgmatic config

- every project folder (compose file, `.env`, bind mounts inside the folder)
- the mountpoint of every **named volume** of every project, found via
  `docker compose config` and `docker volume inspect`
- bind mounts outside the folders only with `--include-external-binds`
  (sockets are always skipped)

**Coverage is a snapshot taken before the script starts projects.** Named
volumes that do not exist yet are skipped with a note, so on a fresh install:

1. Generate project units without backup options and start the projects once.
2. Generate the backup config and review `source_directories` and all notes.
3. Rerun the script after adding or recreating services or volumes, or changing
   bind mounts, to refresh the source paths.

Anonymous volumes are not discovered. External bind mounts are omitted by
default, and missing paths and socket sources are skipped. A failed Docker
query can also omit volume data; do not treat successful file generation as
proof that the backup covers all application data. Remote or plugin-managed
volume storage may need its own backup procedure.

Stopping Compose projects does not stop other applications sharing their
volumes. Verify that all writers are stopped, and use application-specific
backup / restore procedures where needed.

## First-time backup setup

Run from the repository root and use root for Docker discovery and backup
commands, because the backup service runs as root. These steps assume a new
target with no enabled backup timer. If a timer already exists, stop and
disable it before changing backup credentials or repositories:

```bash
sudo systemctl disable --now myapp-backup.timer
```

Skip that command if no timer exists. **Do not add `--timer` until step 7.**
For an existing repository, reuse its passphrase and skip repository creation;
never replace an existing passphrase file with a new random passphrase.

### 1. Passphrase file

```bash
sudo mkdir -p /etc/borgmatic
openssl rand -base64 32 | sudo tee /etc/borgmatic/myapp.passphrase >/dev/null
sudo chmod 600 /etc/borgmatic/myapp.passphrase
```

The file name must match `--borg-passphrase-file` (default
`/etc/borgmatic/<target>.passphrase`). Without the passphrase the backup
cannot be decrypted, so store a copy in your password manager, outside this
machine.

### 2. SSH access (remote repositories only)

Root needs a key that the remote host accepts, and `borg` must be installed
there:

```bash
sudo ssh-keygen -t ed25519
sudo ssh-copy-id user@host
sudo ssh user@host true     # must work without a prompt
```

Repository formats:

- local or mounted path: `/mnt/backup/borg`
- remote, relative to the remote home: `ssh://user@host/./borg-repo`
- remote, absolute path: `ssh://user@host/mnt/backup/borg-repo`

### 3. Start projects once, then preview and generate the config

The first command creates / starts the projects so Docker can create their
named volumes. The next commands discover those volumes without enabling a
backup timer:

```bash
sudo python3 src/compose-systemd.py -t myapp /opt/jellyfin /opt/nextcloud
sudo python3 src/compose-systemd.py --dry-run --no-start -t myapp \
  --borg-repo ssh://user@host/./borg-repo /opt/jellyfin /opt/nextcloud
sudo python3 src/compose-systemd.py --no-start -t myapp \
  --borg-repo ssh://user@host/./borg-repo /opt/jellyfin /opt/nextcloud
sudo borgmatic --config /etc/borgmatic.d/myapp.yaml config validate
```

Review the preview's notes and `source_directories`; resolve missing data
before continuing. Repeat any desired excludes, retention settings, or
`--include-external-binds` on every generation, including step 7: options are
not loaded from previous generated files.

### 4. Create the repository

```bash
sudo borgmatic --config /etc/borgmatic.d/myapp.yaml repo-create --encryption repokey-blake2
```

For borgmatic 1.8.x, use `init` instead of `repo-create`.
`repokey-blake2` stores the encryption key inside the
repository, protected by your passphrase. The alternative `keyfile-blake2`
keeps the key only on this host (`~/.config/borg/keys`), so losing the host
means losing the backup unless you exported the key.

### 5. Export the key

```bash
sudo env BORG_PASSCOMMAND='cat /etc/borgmatic/myapp.passphrase' \
  borg key export ssh://user@host/./borg-repo /root/myapp-borg.key
sudo chmod 600 /root/myapp-borg.key
```

Use your actual repository path or URL. Export the key for each repository
if you configured more than one, using a different output filename for each.
Store the key files and passphrase away from this machine.
This uses Borg's [key export command](https://borgbackup.readthedocs.io/en/stable/usage/key.html#borg-key-export)
directly, with the same passphrase file as the generated config.

### 6. First backup and check

```bash
sudo systemctl start myapp-backup.service
sudo journalctl -u myapp-backup.service -e
sudo borgmatic --config /etc/borgmatic.d/myapp.yaml repo-list
sudo borgmatic --config /etc/borgmatic.d/myapp.yaml check
```

Confirm that the backup succeeded and projects are running again:

```bash
systemctl status myapp-jellyfin.service myapp-nextcloud.service
sudo docker compose --project-directory /opt/jellyfin ps
sudo docker compose --project-directory /opt/nextcloud ps
```

The first run is the slowest; later runs only transfer changed data. Complete
a staged [restore test](#restore) before relying on the backup.

### 7. Enable the schedule

Only after initialization, a successful backup, and a restore test:

```bash
sudo python3 src/compose-systemd.py --no-start -t myapp \
  --borg-repo ssh://user@host/./borg-repo \
  --timer '*-*-* 03:00:00' /opt/jellyfin /opt/nextcloud
systemctl list-timers 'myapp-*'
```

This regenerates the config and units and starts the timer, despite
`--no-start`. Include the same repositories and backup options as in step 3.

## Restore

First test extraction into a new staging directory without touching live
data. Paths inside archives have no leading slash; inspect them before
choosing what to restore:

```bash
sudo borgmatic --config /etc/borgmatic.d/myapp.yaml list --archive latest
restore_dir=$(mktemp -d /tmp/myapp-restore.XXXXXX)
sudo borgmatic --config /etc/borgmatic.d/myapp.yaml extract --archive latest \
  --path var/lib/docker/volumes/jellyfin_config/_data --destination "$restore_dir"
printf 'Inspect restored files in %s\n' "$restore_dir"
```

`jellyfin_config` is an example volume name, not a guaranteed Compose name.
Use the actual archived path. With multiple repositories, select one with
`--repository PATH_OR_URL` for listing and extraction. Compare restored
contents, numeric ownership, and permissions with the application's needs.

For a live restore, stop the timer (if configured) and all applications that
write to the affected data. Extraction into `/` can overwrite live files:

```bash
sudo systemctl stop myapp-backup.timer
sudo systemctl stop myapp.target
# Ensure no backup is running before proceeding.
systemctl status myapp-backup.service
```

Wait for any running backup to finish, then stop the target again: backup
completion attempts to restart it. Only proceed once all writers are stopped.
Restore the verified paths, then restart and check application health:

```bash
sudo borgmatic --config /etc/borgmatic.d/myapp.yaml extract --archive latest \
  --path var/lib/docker/volumes/jellyfin_config/_data --destination /
```

Only after successful extraction and verification of ownership / permissions:

```bash
sudo systemctl start myapp.target
sudo docker compose --project-directory /opt/jellyfin ps
sudo docker compose --project-directory /opt/nextcloud ps
```

Verify application health before resuming scheduled backups:

```bash
sudo systemctl start myapp-backup.timer
```

Skip timer commands when no timer is configured, and leave it stopped if
restore or health checks fail.

On a replacement host, restore project folders (including `.env`) first,
reinstall Docker / backup tools, and recover the passphrase and key. Create
the required named volumes without starting application containers (for
example, `docker compose create` in each project; create external volumes
separately). Use `docker volume inspect VOLUME_NAME` to find their actual
mountpoints; these may differ from archived paths. Restore the data to those
mountpoints with appropriate numeric ownership and permissions before starting
applications. Do not blindly extract the old Docker directory over a new
installation. Regenerate units and the backup config once paths are correct.

## Development

Non-interactive use needs only the standard library. The development tools
are managed with [uv](https://docs.astral.sh/uv/) (`pyproject.toml`,
dependency group `dev`, including Questionary for wizard tests):

| Path | Content |
|---|---|
| `src/compose-systemd.py` | the script |
| `test/` | pytest tests (docker and systemctl calls are faked) |
| `scripts/check.sh` | runs ruff, black (check), mypy (strict) and pytest |
| `.github/workflows/checks.yml` | runs those checks on pushes and pull requests |

```bash
scripts/check.sh          # check only
scripts/check.sh --fix    # apply ruff fixes and black formatting, then check
uv run pytest -v          # tests only
```

ruff and black use a line length of 180 characters.
CI runs the tests on Linux with Python 3.11 through 3.15. The CLI integration
tests run the script as a subprocess with isolated Docker and systemctl stubs;
they do not start containers or modify the host's systemd configuration.

## Troubleshooting

- **`cannot write to /etc/systemd/system`**: run with `sudo`.
- **`borgmatic: command not found` in the service**: check the path in
  `systemctl cat myapp-backup.service`; a pipx install is often not in root's
  `PATH`. Install borgmatic system-wide or use `--backup-cmd` with the full path.
- **Backup failed but apps are running**: expected, `ExecStopPost` attempts to
  start the whole target after success and failure, including previously
  stopped projects. Look at the journal and verify application health.
- **Repository on a mount that is missing**: local repository paths are added
  to `RequiresMountsFor=`, so the backup unit fails before the apps are
  stopped.
- **Old units from the earlier shell scripts** (`compose-<name>.service`) are
  not removed by the Python script; disable and delete them once with
  `sudo systemctl disable --now compose-<name>.service`.
- **Volume missing from the backup**: it did not exist when the script ran.
  Start the project once, then regenerate the backup config with the same
  options. Also check Docker discovery notes and whether the data uses an
  anonymous volume or an excluded external bind mount.
