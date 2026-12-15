# Gmail Summarizer

Python CLI that reads your recent Gmail (read-only), classifies the emails into categories (Financial, Educational, Personal / Action Required, Promotions / Updates), summarizes them with Claude (default `claude-haiku-5-5`) through your LLM gateway, and emails the digest back to you. A copy is saved in `logs/`. Run it by hand, or schedule it with cron on a remote VM (see [Deploy on a remote VM](#deploy-on-a-remote-vm) and [Scheduling with cron](#scheduling-with-cron)).

It can also open **password-protected attachments** (PDF, DOCX/XLSX/PPTX, ZIP) using personal details you provide (PAN, DOB, etc.). These details stay on your machine and are never sent to the LLM.

## How it works

0. **Accounts** (`src/accounts.py`): reads `GMAIL_ADDRESS` plus any `GMAIL_ADDRESS_2`, `_3`, ... and runs steps 1-4 for each.
1. **Fetch** (`src/imap_client.py`): connects to `imap.gmail.com` in read-only mode, so read/unread flags are not changed. Keeps emails within the lookback window, converts HTML to text, and trims long bodies.
2. **Attachments** (`src/attachments.py`, `src/secrets_store.py`): extracts text from attachments. For protected files it tries passwords generated from `secrets.yaml`.
3. **Summarize** (`src/summarizer.py`): one batch call to the Anthropic SDK against your gateway `base_url`, with the prompt in `prompts/digest_prompt.md`.
4. **Deliver** (`src/smtp_sender.py`): sends a text + HTML digest to yourself via `smtp.gmail.com:587` (STARTTLS).

## Setup

### 1. Prerequisites

- Linux with Python 3.10+
- A Gmail account with 2-Step Verification enabled
- An API key (and base URL, if you use a gateway) for the Anthropic API

### 2. Create a Gmail App Password

1. Enable 2-Step Verification: https://myaccount.google.com/security
2. Create an App Password: https://myaccount.google.com/apppasswords
3. Copy the 16-character password. Spaces are optional.

IMAP is always on for Gmail accounts now. If login fails, check Gmail Settings -> Forwarding and POP/IMAP.

### 3. Install

```bash
git clone <your-repo-url> gmail-summarizer
cd gmail-summarizer
./setup.sh
```

`setup.sh` is safe to re-run. It creates `.venv`, installs `requirements.txt`, creates `.env` and `secrets.yaml` from the examples if they don't exist (mode 600), and creates `logs/` and `state/`.

### 4. Configure `.env`

`./setup.sh` already created `.env` from `.env.example` with mode 600. Edit it:

| Variable               | Required | Description                                                |
| ---------------------- | -------- | ---------------------------------------------------------- |
| `GMAIL_ADDRESS`      | yes      | Your (primary) Gmail address. More accounts: see [Multiple Gmail accounts](#multiple-gmail-accounts) |
| `GMAIL_APP_PASSWORD` | yes      | The 16-character App Password                              |
| `LLM_API_KEY`        | yes      | API key for your gateway or Anthropic                      |
| `LLM_BASE_URL`       | no       | Gateway URL. Leave empty to use the Anthropic API directly |
| `LLM_MODEL`          | no       | Defaults to `claude-haiku-5-5`                           |
| `DIGEST_TO`          | no       | Where to send the digest. Defaults to `GMAIL_ADDRESS`    |
| `GMAIL_ADDRESS_2`, `GMAIL_APP_PASSWORD_2`, `DIGEST_TO_2` (then `_3`, `_4`, ...) | no | Additional Gmail accounts, same operation for each |

### 5. Tuning (optional)

Scalar settings live at the bottom of `.env` (see `.env.example`). Precedence: CLI flag > `.env` > `config.yaml` > built-in default.

| `.env` variable         | Default   | Meaning                                                                                    |
| ------------------------- | --------- | ------------------------------------------------------------------------------------------ |
| `LOOKBACK_HOURS`        | `24`    | Default window (overridden by `--hours`)                                                 |
| `MAX_EMAILS`            | `50`    | Cap per run, newest first (overridden by `--max-emails`)                                 |
| `MAILBOX`               | `INBOX` | IMAP folder                                                                                |
| `BODY_CHAR_LIMIT`       | `3000`  | Per-email body truncation sent to the LLM. Raise it if the digest reports truncated emails |
| `ATTACHMENT_CHAR_LIMIT` | `2000`  | Per-attachment text truncation                                                             |
| `MAX_ATTACHMENT_MB`     | `10`    | Larger attachments are skipped                                                             |
| `LLM_MAX_TOKENS`        | `8000`  | Output cap for the digest                                                                  |
| `LLM_EFFORT`            | `low`   | `low`/`medium`/`high`/`xhigh`/`max`, or `none` if your gateway rejects it      |

**No limit:** `MAX_EMAILS`, `BODY_CHAR_LIMIT`, `ATTACHMENT_CHAR_LIMIT` and `MAX_ATTACHMENT_MB` accept `unlimited` (also `no_limit`, `none`, `off`), e.g. `BODY_CHAR_LIMIT=unlimited`. Unlimited input uses more tokens, and a very large batch can exceed the model's context window; if that happens the run stops with a message telling you which limits to lower. `LLM_MAX_TOKENS` and `LOOKBACK_HOURS` need a number.

`config.yaml` now holds only the structured parts: `categories` (names and descriptions the LLM classifies into) and `ignore_senders`.

### 6. Protected attachments (optional)

Banks, brokers, and tax portals often send statements as PDFs or ZIPs locked with a password based on your PAN, date of birth, or mobile number.

`./setup.sh` already created `secrets.yaml` from `secrets.example.yaml` (mode 600). Fill in `profile:` with what you have (leave the rest blank):

```yaml
profile:
  name: "Firstname Lastname"
  pan: "ABCDE1234F"
  dob: "15-08-1990"      # DD-MM-YYYY
  mobile: "9876543210"
```

Then adjust the `templates:` list. Each template becomes one password guess, tried in order.

| Placeholder                                                         | Example output                              |
| ------------------------------------------------------------------- | ------------------------------------------- |
| `{PAN}` / `{pan_lower}`                                         | `ABCDE1234F` / `abcde1234f`             |
| `{NAME4}` / `{name4_lower}`                                     | `FIRS` / `firs`                         |
| `{dob_ddmmyyyy}`                                                  | `15081990`                                |
| `{dob_ddmm}` / `{dob_ddmmyy}` / `{dob_yyyy}` / `{dob_mmyy}` | `1508` / `150890` / `1990` / `0890` |
| `{mobile}` / `{mobile_last4}` / `{mobile_last5}`              | `9876543210` / `3210` / `43210`       |
| any `profile` key                                                 | `{key}`, `{KEY}`, `{key_lower}`       |

Examples: `"{PAN}{dob_ddmmyyyy}"`, `"{NAME4}{dob_ddmm}"`.

Other options in `secrets.yaml`:

- `passwords:` lists literal passwords that are always tried.
- `sender_rules:` lists passwords or templates tried first when the sender or filename contains the `match` text.

Notes:

- A template that needs a field you left blank is skipped.
- `secrets.yaml` is gitignored. The program warns if its permissions are too open.
- Only the extracted attachment text goes to the LLM, never the passwords or profile. If no password works, the LLM is told the attachment could not be opened.
- Supported: PDF, DOCX, XLSX, PPTX, ZIP (including AES), TXT, CSV, HTML. Other types are ignored.

## Usage

After filling in `.env`, verify everything first:

```bash
./summary --check
```

Every normal run also does this check first, so a bad gateway URL, API key, model, or Gmail login is reported up front (all problems together) before any email is read.

`./summary` works from any directory (it switches to its own folder), so absolute paths work in cron too:

```bash
cd <repo dir>

# Preview in the terminal, nothing is emailed (recommended first run)
./summary --dry-run

# Last 48 hours, emailed to you
./summary --hours 48

# Limit email count, show debug logs and tracebacks
./summary --dry-run --max-emails 10 -v
```

Failures print `ERROR: <what went wrong>` followed by `-> <how to fix it>` and exit with code 1 (2 for launcher problems such as a missing `.venv`, 130 on Ctrl+C). When output is not a terminal (cron), log lines are timestamped.

| Flag               | Description                                                                                                    |
| ------------------ | -------------------------------------------------------------------------------------------------------------- |
| `--hours N`      | Lookback window in hours                                                                                       |
| `--account EMAIL` | Process only this configured Gmail account (default: all accounts)                                            |
| `--no-dedup`     | Include emails already summarized in earlier digests (skipped by default)                                      |
| `--check`        | Only test Gmail (IMAP + SMTP) and the LLM gateway, report every problem, then exit. Use after editing `.env` |
| `--dry-run`      | Print the digest and save to `logs/`, don't send                                                             |
| `--max-emails N` | Override `MAX_EMAILS`                                                                                        |
| `-v`             | Verbose logging                                                                                                |

Digests are saved as `logs/digest-YYYYMMDD-HHMMSS.txt`.

## Deploy on a remote VM

```bash
git clone <your-repo-url> gmail-summarizer && cd gmail-summarizer
./setup.sh                 # venv, dependencies, .env + secrets.yaml templates
nano .env                  # Gmail address, App Password, LLM key, LOOKBACK_HOURS
./summary --check          # verifies Gmail (IMAP + SMTP) and the LLM gateway
./summary --dry-run        # preview a digest, nothing is emailed
./cron-ctl.sh install 0800 # schedule it daily at 08:00 (HHMM, 24-hour); cancel later with ./cron-ctl.sh remove
```

Requirements on the VM: Python 3.10+ with `venv` (Debian/Ubuntu: `sudo apt install python3-venv`), `cron`, `flock` (part of `util-linux`, installed by default) and outbound access to `imap.gmail.com:993`, `smtp.gmail.com:587` and your LLM gateway.

`.env` and `secrets.yaml` are gitignored, so they are never in the clone. Create them on the VM with `./setup.sh`, or copy them from another machine:

```bash
scp .env secrets.yaml user@vm:gmail-summarizer/ && ssh user@vm 'chmod 600 gmail-summarizer/.env gmail-summarizer/secrets.yaml'
```

## Scheduling with cron

The easiest way is `cron-ctl.sh`, which installs, pauses, resumes and cancels the schedule for you (see [Managing the schedule](#managing-the-schedule-start-pause-cancel)). Under the hood, `cron-run.sh` is the single entry point for cron. It sets a safe `PATH`, switches to the repo folder, takes a lock so a slow run is never overlapped by the next one, runs `./summary`, and appends timestamped output to `logs/cron.log` (rotated at 1 MB, one old file kept). Its exit code is the summarizer's exit code. Arguments are passed through to `./summary`.

Install with `./cron-ctl.sh install` (below), or edit the crontab yourself with `crontab -e`:

```cron
# Daily digest at 08:00 (VM local time), covering the last 24 hours
0 8 * * * /home/USER/gmail-summarizer/cron-run.sh

# Twice a day (12h window; a wider --hours is also fine, duplicates are skipped)
# 0 8,20 * * * /home/USER/gmail-summarizer/cron-run.sh --hours 12
```

Notes:

- **Use absolute paths** in the crontab. `~` and `$HOME` are not reliable there.
- **Time zone:** cron uses the VM's zone. Check it with `timedatectl`. To pin one for this entry, add `CRON_TZ=Asia/Kolkata` on its own line above it (supported by Vixie/cronie cron; if yours ignores it, use `sudo timedatectl set-timezone Asia/Kolkata`).
- **Lookback no longer has to match the interval.** Emails already in a sent digest are skipped (see [Deduplication](#deduplication)), so a wider window is safe and acts as a safety margin: with a daily schedule, `LOOKBACK_HOURS=48` still catches mail from a missed run (VM down, cron paused) without repeating anything. A window *shorter* than the interval still misses mail, so keep it at least as long as the gap between runs.
- **Where to look:** `logs/cron.log` (run status and errors), `logs/digest-*.txt` (copy of every digest), `grep CRON /var/log/syslog` (did cron start the job; on systemd-only systems `journalctl -u cron`).
- **Skipped runs:** if the previous run is still going, the log says `previous run still active, skipping` and exits 0.
- **Failures** appear in `logs/cron.log` as the usual `ERROR:` / `->` lines followed by `FAILED (exit N)`. Run `./summary --check` by hand to diagnose.
- Cron never needs your shell profile or the venv to be activated. The launcher uses `.venv/bin/python` directly.

### Managing the schedule (start, pause, cancel)

The start time is HHMM in 24-hour format and is read in the VM's time zone (`timedatectl`). Valid range is `0000` to `2359`; always use four digits (`0905`, not `905`). `install` prints the resulting time and cron line so you can confirm it.

`cron-ctl.sh` only touches its own crontab line (tagged with this folder's path). Your other cron jobs are never modified. It works from any directory.

| Command | What it does |
| ------- | ------------ |
| `./cron-ctl.sh install` | Schedule daily at the default start time, 08:00 (VM time). Replaces any existing entry for this folder |
| `./cron-ctl.sh install HHMM` | Schedule daily at a start time in **24-hour HHMM** format (VM time), e.g. `0830` = 08:30, `1745` = 17:45, `0000` = midnight |
| `./cron-ctl.sh install HHMM --hours 24` | Start time plus optional `./summary` arguments |
| `./cron-ctl.sh install "0 8,20 * * *" --hours 12` | Full 5-field cron schedule (quoted) instead of a time, for several runs a day or specific weekdays |
| `./cron-ctl.sh status` | Show active / paused / not installed, whether a run is in progress, and the last 3 log lines |
| `./cron-ctl.sh pause` | Keep the entry but disable it (commented out) |
| `./cron-ctl.sh resume` | Re-enable a paused entry |
| `./cron-ctl.sh remove` | **Cancel the schedule**: delete the entry. Nothing runs automatically afterwards |
| `./cron-ctl.sh stop` | Stop a run that is in progress right now (a digest is only emailed at the very end, so nothing partial is sent) |
| `./cron-ctl.sh cancel` | `remove` + `stop`: cancel everything |
| `./cron-ctl.sh help` | Show usage |

Manual alternatives: `crontab -l` lists entries; `crontab -e` and delete the line to cancel; `crontab -r` removes **all** your cron jobs, not just this one, so avoid it on a shared account. To pause without the script, put `#` at the start of the line.

Test the cron setup without waiting: `/home/USER/gmail-summarizer/cron-run.sh --dry-run`, then read `logs/cron.log`.

## All commands at a glance

```bash
# Setup (once per clone / VM)
./setup.sh                                  # venv, dependencies, .env and secrets.yaml templates

# Run by hand
./summary --check                           # test Gmail (IMAP+SMTP) and LLM gateway, then exit
./summary --dry-run                         # preview digest, don't email (still saved to logs/)
./summary                                   # run now, email the digest (window = LOOKBACK_HOURS)
./summary --hours 48                        # custom lookback window (already-summarized emails are skipped)
./summary --account partner@gmail.com       # only one of several configured accounts
./summary --no-dedup                        # include emails already summarized in earlier digests
./summary --max-emails 10                   # cap emails processed
./summary -v                                # debug logging with tracebacks
./summary --dry-run --max-emails 10 -v      # flags combine

# Run the way cron does (lock + logs/cron.log + exit code)
./cron-run.sh                               # same flags as ./summary are accepted, e.g. --dry-run

# Schedule
./cron-ctl.sh install                       # start the schedule, daily at 08:00
./cron-ctl.sh install 1745                  # daily at a start time, HHMM 24-hour (VM time zone)
./cron-ctl.sh install "0 8,20 * * *" --hours 12   # full cron expression + summary args
./cron-ctl.sh status                        # active / paused / not installed, run in progress
./cron-ctl.sh pause | resume                # temporarily disable / re-enable
./cron-ctl.sh remove                        # cancel the schedule
./cron-ctl.sh stop                          # kill a run in progress
./cron-ctl.sh cancel                        # remove + stop

# Inspect
tail -f logs/cron.log                       # live cron run output
ls -t logs/digest-*.txt | head              # saved digests
tail state/summarized.jsonl                 # records of summarized emails
```

Exit codes of `./summary` and `./cron-run.sh`: `0` success (or no emails), `1` error (message printed as `ERROR:` / `->`), `2` launcher problem (missing `.venv`), `130` Ctrl+C.

## Digest layout

The email has an HTML version (header, overview, highlights, an **Action required** box, a **Needs attention** box, then one colored section per category with a card per email showing sender, summary, key points, amount chips and due-date chips) and a plain-text version with the same sections, wrapped to 78 columns. Action-required emails are listed first in their category. Add `compact: true` to a category in `config.yaml` to show it as short one-line entries (the default config does this for Promotions / Updates).

## Challenges section in the digest

If anything went wrong while preparing the digest, the email starts with a **Needs attention** box (and the subject shows `N issue(s)`). It lists, with the email subject and sender:

- a protected attachment whose password wasn't found (and how many passwords were tried), or that couldn't be opened because `secrets.yaml` has no passwords
- attachments that were too large (`MAX_ATTACHMENT_MB`), corrupt, unreadable, scanned/image-only with no text, or of an unsupported type
- long emails truncated to `BODY_CHAR_LIMIT`
- emails that couldn't be read from Gmail, or that the model skipped
- the `MAX_EMAILS` cap being reached, with how many older messages weren't processed

When there are no problems, the section is omitted. The same text appears in the `logs/` copy and in `--dry-run` output.

## Previous digests are ignored

Digests this tool sent are never summarized again. New digests carry an `X-Gmail-Summarizer` header; older ones are recognized by the `Gmail Digest - ` subject prefix when sent from your own address. Ignored ones don't count toward `MAX_EMAILS`.

## Large batches

If the LLM cuts a batch off (`max_tokens`) or the batch exceeds the model's context window, the batch is split in half and each half is retried, repeating until the pieces fit. The partial summaries are then merged into one digest, with one extra small call for a combined overview and highlights. LLM calls are streamed, so large `LLM_MAX_TOKENS` values don't hit the SDK's 10-minute non-streaming limit. If a single email still doesn't fit, the run stops and names it, suggesting `LLM_MAX_TOKENS` or lower body/attachment limits.

## Summarized-email records

By default the lookback is the last 24 hours (`LOOKBACK_HOURS` in `.env`, or `--hours`).

After a digest is **sent**, one JSON line per email is appended to `state/summarized.jsonl`: Message-ID, sender, subject, email date, category, action flag, and when it was summarized. Bodies and attachment text are never stored. `state/` is gitignored. Dry runs don't write records.

## Multiple Gmail accounts

Add more accounts to `.env` with numbered variables. Each needs its own App Password (create it while signed in to that account, with 2-Step Verification on):

```bash
GMAIL_ADDRESS=you@gmail.com
GMAIL_APP_PASSWORD=abcdefghijklmnop

GMAIL_ADDRESS_2=partner@gmail.com
GMAIL_APP_PASSWORD_2=wxyzwxyzwxyzwxyz
DIGEST_TO_2=you@gmail.com            # optional

GMAIL_ADDRESS_3=work@gmail.com
GMAIL_APP_PASSWORD_3=qrstqrstqrstqrst
```

Every `./summary` run, scheduled or manual, then does the same thing for **each account in turn**: read-only fetch, deduplicate, summarize with the same categories and settings, save a copy to `logs/`, and email the digest. All accounts share the one LLM gateway and the same `config.yaml`, `ignore_senders` and `secrets.yaml` (attachment passwords).

- **One digest per account.** Subject is `Gmail Digest - <time> (N emails, last Hh) - <account>`, and the digest header shows the account. Saved copies are `logs/digest-YYYYMMDD-HHMMSS-<user>-<domain>.txt` when more than one account is configured (single-account setups keep the old name and subject).
- **Where it is sent.** By default each digest is sent from and to its own account. Set `DIGEST_TO_n` to send an account's digest elsewhere, e.g. everything to your main inbox. `DIGEST_TO` applies to the primary account only.
- **Numbering.** `_2`, `_3`, ... Gaps are fine (`_2` then `_4`). An extra account with both address and password blank is ignored, so you can leave a template in place. A half-filled one (address without password) is an error. The same address twice is an error.
- **Failures are isolated.** `--check` tests Gmail IMAP and SMTP for every account plus the LLM once and reports all problems together. In a normal run, an account that fails its check or errors while running is reported and skipped, and the others still complete. The run then prints `Accounts: N ok, M failed (...)` and exits `1` if any account failed (so `logs/cron.log` shows `FAILED`). If the LLM check fails, nothing runs.
- **Deduplication is per account.** The same email sent to two of your accounts has one Message-ID but is summarized in each account's digest. Records in `state/summarized.jsonl` carry an `account` field. Older records without it are treated as belonging to the primary account.
- **One account only:** `./summary --account partner@gmail.com` (also works with `--check`, `--dry-run`, and via `./cron-run.sh --account ...`). Match is case-insensitive.
- **Cost:** the LLM is called once per account with new mail, so more accounts use proportionally more tokens. `MAX_EMAILS` is per account.
- **Time zone and schedule** are shared: one cron entry covers all accounts. To use different schedules, install separate entries with `--account`, e.g. `./cron-ctl.sh install 0800 --account you@gmail.com` (note `install` replaces the entry for this folder, so for several schedules add the lines with `crontab -e`).

To remove an account, delete or blank its lines in `.env`. Its records stay in `state/` and are harmless.

## Deduplication

Before each run, the Message-IDs in `state/summarized.jsonl` for the account being processed are loaded, and any fetched email whose `Message-ID` is in that set is skipped before it is parsed. So an email appears in at most one **sent** digest, whatever `LOOKBACK_HOURS` or `--hours` is.

- Only **sent** digests count. `--dry-run` writes no records, so previews never hide emails from the real run.
- Skipped duplicates don't count toward `MAX_EMAILS`, and the log says how many were skipped.
- If every email in the window was already summarized, the run prints `No new emails ...` and sends nothing.
- `--no-dedup` ignores the records for one run, e.g. `./summary --no-dedup --hours 24` to rebuild a digest. Sending it records the emails again, which is harmless.
- Emails without a `Message-ID` header can't be matched, so they are always included.
- To start fresh, delete `state/summarized.jsonl` (or move it aside). A missing or partly damaged file never fails a run: bad lines are skipped.
- The file grows by one line per email (about 400 bytes) and is read in full each run, which is fine for years of normal use. Trim old lines if it ever gets large; only IDs inside your lookback window matter.
- If a run emails the digest but crashes before writing the record, those emails can repeat next time. The record is written right after sending, so this window is tiny.

## Project layout

```
.env / .env.example        credentials and gateway settings
secrets.yaml / .example    personal details for attachment passwords
config.yaml                categories, limits, ignore list
prompts/digest_prompt.md   LLM system and user prompt
summary                    launcher script (works from any directory)
setup.sh                   one-time bootstrap for a fresh clone / VM
cron-run.sh                cron entry point (lock, logging, exit code)
cron-ctl.sh                install / pause / resume / remove / stop the cron schedule
src/main.py                CLI entry point
src/accounts.py            Gmail account list (primary + numbered extras)
src/imap_client.py         read-only IMAP fetch and parsing
src/attachments.py         attachment text extraction and unlocking
src/secrets_store.py       password candidate generation
src/summarizer.py          LLM call
src/smtp_sender.py         digest rendering and sending
logs/                      saved digests and cron.log (gitignored)
state/                     summarized.jsonl: Message-IDs used for deduplication (gitignored)
```

## Troubleshooting

Run `./summary --check` first. It names the failing piece:

- **Invalid gateway: host not found**: typo in `LLM_BASE_URL` or no DNS/internet.
- **Gateway refused the connection**: wrong host/port, or the gateway isn't running.
- **Invalid gateway: ... not an API reply**: `LLM_BASE_URL` points at a web page, or ends with `/v1` (the SDK adds it).
- **Invalid API key (401)**: fix `LLM_API_KEY`.
- **404 / unknown model**: fix `LLM_MODEL` or the URL path.
- **One of several accounts fails**: the other accounts still run; fix the named account's `GMAIL_ADDRESS_n` / `GMAIL_APP_PASSWORD_n`. The run exits 1 until all accounts succeed.
- **`Missing in .env: GMAIL_APP_PASSWORD_2`**: an extra account has an address but no password (or the reverse). Fill both or delete both lines.
- **Gmail: Invalid address or App Password / App Password required / IMAP disabled / sign-in blocked**: each has its own message with the fix.
- **`Missing in .env`**: fill in the required variables above.
- **IMAP/SMTP `AUTHENTICATIONFAILED` or `535`**: use the App Password, not your normal password, and make sure 2-Step Verification is on.
- **`No emails in the last Nh`**: widen `--hours`, or check `ignore_senders` and `mailbox`.
- **LLM 400 error about `output_config`**: set `LLM_EFFORT=none` in `.env`.
- **`Even a single email did not fit`**: raise `LLM_MAX_TOKENS` or lower `BODY_CHAR_LIMIT` / `ATTACHMENT_CHAR_LIMIT`. Larger batches are split automatically.
- **Cron: nothing happens**: check `grep CRON /var/log/syslog` and `logs/cron.log`. Make sure the crontab uses the absolute path to `cron-run.sh` and the file is executable (`chmod +x cron-run.sh`; `./setup.sh` does this).
- **`virtualenv not found` (exit 2)**: run `./setup.sh` in the repo folder.
- **`.env not found` in cron.log**: `.env` is not in git; run `./setup.sh` and fill it in, or `scp` it over.
- **`previous run still active, skipping`**: normal if a run takes longer than the interval. If it repeats forever, look for a hung `python -m src.main` process.
- **Want to cancel the schedule**: `./cron-ctl.sh remove` (or `cancel` to also stop a run in progress). Confirm with `./cron-ctl.sh status` and `crontab -l`.
- **`cron-ctl.sh install` says crontab not found**: install cron (`sudo apt install cron`) and make sure the service is running (`systemctl status cron`).
- **Digest arrives at the wrong hour**: the VM time zone differs from yours; see `timedatectl` and `CRON_TZ` above.
- **Attachment says "password-protected ... could not be opened"**: add the right template or a `sender_rules` entry in `secrets.yaml`. Use `-v` to see warnings.

## Security notes

- `.env` (all accounts' App Passwords) and `secrets.yaml` are gitignored and live only on the VM. Never commit them; copy them with `scp` and keep them `chmod 600` (`cron-run.sh` also runs with `umask 077`, so logs and state are private).
- `logs/` contains digest text and `state/` contains email references. Restrict access to the VM user.
- Email content is sent to your LLM gateway. Review `ignore_senders` for anything you don't want summarized.
- The prompt tells the model to treat email text as data, not instructions.

## Roadmap

Done: cron scheduling (`cron-run.sh`, `cron-ctl.sh`) and Message-ID deduplication. Next: a `systemd` timer alternative, pruning old `state/summarized.jsonl` entries, Telegram/Slack/Discord notifications, and an optional Rust port that reuses the same `.env`, `config.yaml`, and prompt files.
