# Automated Gmail Summarizer Agent — Project Overview (Python v1)

## 1. Objective

Build a lightweight, Python-based command-line agent running on a Linux VM that fetches recent emails on demand, classifies them into meaningful categories (such as **Financial**, **Educational**, **Personal/Action Required**, and **Promotions/Updates**), generates a concise digest using your **Claude** or **OpenAI** API gateway, and emails the final summary back to your own Gmail inbox.

## 2. Core Architecture (v1 — Python Direct Pipeline)

The initial working model runs as an on-demand Python CLI pipeline triggered manually from your Linux terminal:

1. **Email Ingestion Layer (`imaplib` + `email`):**

   * Connects directly to Gmail's IMAP server (`imap.gmail.com`) using Python's built-in libraries and a dedicated 16-character Google App Password.

   * Queries recent or unread messages in read-only mode so your inbox flags and read statuses remain untouched.

   * Extracts plain-text content, strips HTML clutter (via `beautifulsoup4` or `html2text`), and trims overly long newsletters to optimize token usage.

2. **Intelligence & Classification Layer (LLM Gateway):**

   * Routes the cleaned email batch to your Claude or OpenAI gateway endpoint using your API key via the official Python SDK (`openai` or `anthropic`) configured with your custom gateway `base_url`.

   * Instructs the model to group messages into domain-specific buckets (Financial statements/bills, Educational notices/courses, Action items, and General updates) while extracting key dates, amounts, and deadlines.

3. **Self-Email Delivery Layer (`smtplib`):**

   * Formats the categorized output into a clean, readable digest (with both plain-text and HTML formatting).

   * Sends the summary email directly back to your own Gmail address via `smtp.gmail.com` using the same App Password, alongside saving a local copy in the `logs/` directory.

4. **Manual CLI Trigger (`argparse` / `click`):**

   * Invoked directly via a single Python command on the Linux VM, supporting optional flags (such as custom lookback hours or dry-run mode to preview output in the terminal without sending an email).

## 3. Recommended Python Project File Layout

Provide this structure to your coding agent so it builds a modular, maintainable Python CLI tool:

* **`gmail-summarizer/`** *(Project root directory on the Linux VM)*

  * **`.env`** — Environment secrets and configuration (Gmail address, 16-character App Password, LLM Gateway base URL, API key, and target model name). Excluded from Git.

  * **`.env.example`** — Template documenting all required environment variables with placeholder values.

  * **`requirements.txt`** — Python dependencies (`openai` or `anthropic`, `beautifulsoup4`, `html2text`, `pyyaml`, `python-dotenv`).

  * **`config.yaml`** — Domain rules defining your summary categories (Financial, Educational, Personal, etc.), default lookback window (e.g., last 24 hours), max emails per batch, sender ignore-lists, and character truncation limits.

  * **`src/`** *(Core Python application modules)*

    * **`main.py`** — CLI entry point that parses optional command-line arguments (e.g., `--hours`, `--dry-run`), loads configuration, orchestrates IMAP fetching, calls the summarizer, and triggers self-email delivery.

    * **`imap_client.py`** — Connects to `imap.gmail.com` in read-only mode, filters messages by date/criteria, decodes MIME headers/bodies, strips HTML tags into clean plain text, and returns structured email dataclasses/dictionaries.

    * **`summarizer.py`** — Formats the email batch into a structured prompt using your category rules, calls your Claude or OpenAI gateway endpoint, and returns the categorized digest.

    * **`smtp_sender.py`** — Connects to `smtp.gmail.com` (port 587 with STARTTLS) using your Gmail address and App Password, builds a clean subject line with the date range, and emails the digest back to yourself.

  * **`prompts/`**

    * **`digest_prompt.md`** — System and user prompt templates instructing the LLM on how to categorize emails, extract key figures/deadlines, and format the output cleanly for email reading.

  * **`logs/`** — Directory for runtime execution logs and locally archived copies of generated digests.

## 4. Implementation Strategy

* **Single-Pass Batch Pipeline:**
  The Python script fetches all emails within the requested lookback window in a single IMAP session, cleans and truncates the payloads, sends them to your LLM gateway in one batch call for categorization, and emails the resulting digest back to you via SMTP. Keeping the data models (`config.yaml` and `prompts/digest_prompt.md`) cleanly separated from the code makes it straightforward to port the runtime to Rust later without changing your prompts or configuration rules.

## 5. Future Roadmap (Phase 2)

* **Automated Scheduling:** Add `systemd` service and timer units (or a `cron` job) on the Linux VM to run the CLI command automatically at fixed intervals (e.g., every morning at 8:00 AM IST) without manual intervention.

* **State Tracking / Deduplication:** Track processed Message-IDs in a lightweight local SQLite database or JSON state file so scheduled runs never re-summarize the same email twice.

* **Multi-Channel Notifications:** Extend `smtp_sender.py` into a multi-channel notifier supporting Telegram, Slack, or Discord webhooks alongside self-email delivery.

* **Rust Migration (Optional Performance Port):** Once the prompts, category rules, and pipeline logic are validated in Python, port the core modules (`imap_client`, `summarizer`, `smtp_sender`) into a standalone Rust binary using the exact same `.env`, `config.yaml`, and `digest_prompt.md` files.