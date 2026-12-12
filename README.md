# Gmail Summarizer

On-demand Python CLI that reads your recent Gmail (read-only), classifies the emails into categories (Financial, Educational, Personal / Action Required, Promotions / Updates), summarizes them with Claude (default `claude-haiku-5-5`) through your LLM gateway, and emails the digest back to you. A copy is saved in `logs/`.

It can also open **password-protected attachments** (PDF, DOCX/XLSX/PPTX, ZIP) using personal details you provide (PAN, DOB, etc.). These details stay on your machine and are never sent to the LLM.

## How it works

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
cd ~/Projects/gmail-summarizer
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 4. Configure `.env`

```bash
cp .env.example .env
chmod 600 .env
```

Edit `.env`:

| Variable               | Required | Description                                                |
| ---------------------- | -------- | ---------------------------------------------------------- |
| `GMAIL_ADDRESS`      | yes      | Your Gmail address                                         |
| `GMAIL_APP_PASSWORD` | yes      | The 16-character App Password                              |
| `LLM_API_KEY`        | yes      | API key for your gateway or Anthropic                      |
| `LLM_BASE_URL`       | no       | Gateway URL. Leave empty to use the Anthropic API directly |
| `LLM_MODEL`          | no       | Defaults to `claude-haiku-5-5`                           |
| `DIGEST_TO`          | no       | Where to send the digest. Defaults to `GMAIL_ADDRESS`    |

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

```bash
cp secrets.example.yaml secrets.yaml
chmod 600 secrets.yaml
```

Fill in `profile:` with what you have (leave the rest blank):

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

Run `./summary` from the project directory. It refuses to run from anywhere else:

```bash
cd ~/Projects/gmail-summarizer

# Preview in the terminal, nothing is emailed (recommended first run)
./summary --dry-run

# Last 48 hours, emailed to you
./summary --hours 48

# Limit email count, show debug logs and tracebacks
./summary --dry-run --max-emails 10 -v
```

Failures print `ERROR: <what went wrong>` followed by `-> <how to fix it>` and exit with code 1 (2 for launcher problems, 130 on Ctrl+C).

| Flag               | Description                                                                                                    |
| ------------------ | -------------------------------------------------------------------------------------------------------------- |
| `--hours N`      | Lookback window in hours                                                                                       |
| `--check`        | Only test Gmail (IMAP + SMTP) and the LLM gateway, report every problem, then exit. Use after editing `.env` |
| `--dry-run`      | Print the digest and save to `logs/`, don't send                                                             |
| `--max-emails N` | Override `MAX_EMAILS`                                                                                        |
| `-v`             | Verbose logging                                                                                                |

Digests are saved as `logs/digest-YYYYMMDD-HHMMSS.txt`.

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

After a digest is **sent**, one JSON line per email is appended to `state/summarized.jsonl`: Message-ID, sender, subject, email date, category, action flag, and when it was summarized. Bodies and attachment text are never stored. `state/` is gitignored. Dry runs don't write records. Nothing reads this file yet; it's the base for Phase 2 deduplication.

## Project layout

```
.env / .env.example        credentials and gateway settings
secrets.yaml / .example    personal details for attachment passwords
config.yaml                categories, limits, ignore list
prompts/digest_prompt.md   LLM system and user prompt
summary                    launcher script (run as ./summary)
src/main.py                CLI entry point
src/imap_client.py         read-only IMAP fetch and parsing
src/attachments.py         attachment text extraction and unlocking
src/secrets_store.py       password candidate generation
src/summarizer.py          LLM call
src/smtp_sender.py         digest rendering and sending
logs/                      saved digests (gitignored)
state/                     summarized.jsonl references (gitignored)
```

## Troubleshooting

Run `./summary --check` first. It names the failing piece:

- **Invalid gateway: host not found**: typo in `LLM_BASE_URL` or no DNS/internet.
- **Gateway refused the connection**: wrong host/port, or the gateway isn't running.
- **Invalid gateway: ... not an API reply**: `LLM_BASE_URL` points at a web page, or ends with `/v1` (the SDK adds it).
- **Invalid API key (401)**: fix `LLM_API_KEY`.
- **404 / unknown model**: fix `LLM_MODEL` or the URL path.
- **Gmail: Invalid address or App Password / App Password required / IMAP disabled / sign-in blocked**: each has its own message with the fix.
- **`Missing in .env`**: fill in the required variables above.
- **IMAP/SMTP `AUTHENTICATIONFAILED` or `535`**: use the App Password, not your normal password, and make sure 2-Step Verification is on.
- **`No emails in the last Nh`**: widen `--hours`, or check `ignore_senders` and `mailbox`.
- **LLM 400 error about `output_config`**: set `LLM_EFFORT=none` in `.env`.
- **`Even a single email did not fit`**: raise `LLM_MAX_TOKENS` or lower `BODY_CHAR_LIMIT` / `ATTACHMENT_CHAR_LIMIT`. Larger batches are split automatically.
- **Attachment says "password-protected ... could not be opened"**: add the right template or a `sender_rules` entry in `secrets.yaml`. Use `-v` to see warnings.

## Security notes

- `.env` and `secrets.yaml` are gitignored. Keep them `chmod 600`.
- Email content is sent to your LLM gateway. Review `ignore_senders` for anything you don't want summarized.
- The prompt tells the model to treat email text as data, not instructions.

## Roadmap (Phase 2)

Scheduling via `systemd` timer or cron, Message-ID deduplication, Telegram/Slack/Discord notifications, and an optional Rust port that reuses the same `.env`, `config.yaml`, and prompt files.
