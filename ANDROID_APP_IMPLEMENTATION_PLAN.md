# Gmail Summarizer — Native Android Implementation Plan

Version: 1.0 · Prepared 14 December 2026

## 1. Assignment and product goal

Build a native Android application that replaces the existing Python Gmail Summarizer and its Linux VM/cron deployment. The phone performs fetching, attachment processing, LLM requests, digest rendering, delivery, scheduling, and local record keeping. No VM, Termux, Python runtime, Rust rewrite, or app-owned backend is required.

All routine configuration must be available through a neat, clean Jetpack Compose UI. Support multiple independent Gmail/Google Workspace accounts. Preserve the useful behavior of the current program, including protected attachments and deduplication.

This is an implementation handoff, not a request to build only a UI prototype. Build a functioning pipeline with persistent state, background scheduling, error recovery, tests, and an installable APK. Implement in a separate Android project directory; preserve the Python application as the reference implementation.

### Non-negotiable requirements

- Kotlin and Jetpack Compose with Material 3; native screens, not a website wrapped in a WebView.
- Entire daily workflow runs on the Android device, using the user's Gmail accounts and LLM gateway.
- Add, edit, test, enable, disable, and remove multiple accounts from the UI.
- Configure the LLM, categories, limits, sender exclusions, attachment passwords, schedule, and delivery from the UI.
- Separate digest, delivery, history, deduplication, and credentials per account. Never combine accounts in one LLM request.
- Manual preview, manual generation and delivery, and automatic daily processing.
- Read emails without changing their read/unread state.
- Never place Gmail credentials, password candidates, or the configured personal profile in LLM requests or logs. Use the LLM key only in the API authentication header; never in the prompt, request content, logs, or diagnostic reports.
- Clearly explain that email content and extracted attachment content are sent to the configured LLM service. Those documents can themselves contain personal information; do not promise that all personal information remains local.
- Do not promise exact-time execution or continuous server-like availability on Android.

### Explicit scope choices

For the first release, use Gmail **App Password + IMAP/SMTP**, matching the existing application. This supports multiple accounts without requiring a developer-operated OAuth service. Call the button **Add Gmail account**, not “Sign in with Google.” Each account must support App Passwords; some managed accounts and Google security configurations do not.

Design a transport interface for a later **Google OAuth + Gmail API** implementation. OAuth is a separate milestone, not something a basic Google identity login automatically provides. If an account cannot use App Passwords, show that limitation; do not ask for its regular Google password. See section 13 for the OAuth upgrade.

“Full release” below includes the attachment compatibility milestone. An early working build may explicitly report unsupported encryption formats, but cannot be described as complete parity until the agreed fixtures pass.

## 2. Verified current application baseline

This baseline describes the working files inspected on 14 December 2026, including uncommitted changes. It supersedes earlier descriptions that said deduplication, multiple accounts, or scheduling were still future work. No real credential files were needed for this plan.

### 2.1 Source map

| Existing source | Responsibility | Android replacement |
| --- | --- | --- |
| `summary`, `setup.sh` | Python environment and launcher | APK installation and first-run onboarding |
| `src/main.py` | Settings loading, CLI options, account orchestration, save/send | Run coordinator, settings repositories, ViewModels |
| `src/accounts.py` | Numbered Gmail account configuration and selection | Account repository and account settings screens |
| `src/preflight.py` | IMAP, SMTP, and LLM connection tests | Connection test use cases and diagnostic UI |
| `src/imap_client.py` | Read-only fetch, MIME parsing, filtering | Mail transport, MIME parser, fetch use case |
| `src/attachments.py` | PDF, Office, ZIP and text extraction | Android attachment extraction adapters |
| `src/secrets_store.py` | Local profile and password generation | Encrypted password profiles and template engine |
| `src/summarizer.py` | Prompt assembly, streamed LLM calls, split/merge | LLM client, batch planner, response validator |
| `src/llm_errors.py`, `src/errors.py` | Actionable failures | Typed error model and user recovery actions |
| `src/issues.py` | Incomplete-processing explanations | Structured issue collector |
| `src/smtp_sender.py` | Plain text/HTML digest and SMTP | Digest renderer and delivery adapter |
| `src/store.py` | Account-scoped JSONL deduplication records | Room records and durable delivery state |
| `cron-run.sh`, `cron-ctl.sh` | Scheduling, overlap prevention, pause/stop/status | WorkManager, persisted run locks, scheduling UI |
| `.env.example`, `config.yaml`, `secrets.example.yaml` | Configuration shape and defaults | Typed settings, categories, account/profile editors |
| `prompts/digest_prompt.md` | System/user prompt contract | Bundled versioned prompt plus advanced editor |

### 2.2 Current end-to-end behavior

1. Load `.env`, YAML settings, and local password profile. Scalar precedence is CLI override > environment > YAML > built-in default.
2. Load the primary `GMAIL_ADDRESS`/`GMAIL_APP_PASSWORD`/`DIGEST_TO`, then numbered groups `_2`, `_3`, etc. Reject duplicate addresses case-insensitively. Recipient defaults to the source account.
3. Check each account's IMAP login and, for delivery/check mode, SMTP login. Check the shared LLM configuration using a small live “Reply with: ok” request, maximum 64 output tokens. Collect failures. Bad accounts are skipped while good accounts continue; a shared LLM failure prevents processing all accounts using it.
4. For each selected account, load already-sent Message-IDs scoped to that account. Legacy records with no account belong only to the primary account. `--no-dedup` bypasses the exclusion.
5. Connect to `imap.gmail.com:993` with TLS. Select the configured mailbox read-only. Search using a date-granular `SINCE` query widened by one day, then inspect candidates newest first.
6. Fetch each full message using `BODY.PEEK[]`. Exclude own digests and already-recorded Message-IDs before detailed parsing. Own digests have an `X-Gmail-Summarizer` header; older ones are recognized by `Gmail Digest - ` subject prefix plus the same sender address.
7. Parse MIME headers, sender, date, bodies, and attachments. Prefer plain text; otherwise strip HTML `script`, `style`, and `head` elements and convert to text. Apply the precise lookback cutoff and exact case-insensitive sender exclusion. The current parser falls back to “now” for an invalid date.
8. Keep at most the configured number of eligible emails. Skipped own digests and known duplicates do not consume this cap. One corrupt email does not abort the account; a lost connection can abort it.
9. Assign run-local integer IDs; assemble sender, subject, UTC date, body, and attachment text into the LLM input.
10. Call an Anthropic-compatible Messages API through the Python Anthropic SDK. Main summarization and overview merging use streaming. The model returns structured digest JSON.
11. On output truncation (`max_tokens`) or a context-limit error, split the batch in half recursively and retry. A single email that still cannot fit is a named account failure. Successfully split results are joined; one extra request creates a combined overview/highlights. Merge failure falls back to concatenated overviews and up to six highlights.
12. Collect issues, then render an HTML digest and a plain-text alternative. Missing model entries appear as Uncategorized. Action-required messages are first in each category.
13. Save a plain-text digest under `logs/`. Preview/dry-run stops here and does not update deduplication records.
14. Deliver multipart email through `smtp.gmail.com:587`, required STARTTLS, authenticating as that source account. Add `X-Gmail-Summarizer: digest`.
15. Only after successful delivery, append per-email reference records to `state/summarized.jsonl`, including account, Message-ID, sender, subject, email date, category, action flag, digest subject, and summary time. Bodies and attachment text are not in this state file. A state-write failure only produces a warning in Python.
16. Continue with other accounts even when one fails; report the account-level result.

Cron currently provides a global file lock, timestamped logs, rotation around 1 MB, configurable timing, pause/resume, and cancellation. These are platform responsibilities to replace, not shell scripts to execute on Android.

### 2.3 Existing settings and Android UI mapping

| Existing value | Current default | Android control and scope |
| --- | --- | --- |
| `GMAIL_ADDRESS[_N]` | Required per account | Account email field |
| `GMAIL_APP_PASSWORD[_N]` | Required per account | Masked secret field with explicit reveal |
| `DIGEST_TO[_N]` | Same as source account | One recipient address per account for v1 |
| `LLM_API_KEY` | Required | Masked key in reusable LLM profile |
| `LLM_BASE_URL` | Anthropic default when blank | HTTPS API base URL, effective endpoint preview |
| `LLM_MODEL` | `claude-haiku-5-5` | Editable model ID, not a fixed dropdown |
| `LOOKBACK_HOURS` | 24 | Positive integer hours |
| `MAX_EMAILS` | 50 | Positive integer or “No content cap” |
| `MAILBOX` | `INBOX` | Mailbox picker after connection; manual field fallback |
| `BODY_CHAR_LIMIT` | 3000 | Positive integer or “No content cap” |
| `ATTACHMENT_CHAR_LIMIT` | 2000 | Positive integer or “No content cap” |
| `MAX_ATTACHMENT_MB` | 10 | Positive integer or “No content cap,” still subject to device safety budgets |
| `LLM_MAX_TOKENS` | 8000 | Positive integer; do not claim every model supports it |
| `LLM_EFFORT` | `low` | None, low, medium, high, xhigh, max; omit field for None |
| `ignore_senders` | Two addresses below | Editable list of exact email addresses |
| `categories` | Four categories below | Ordered editor: name, description, compact switch |
| `profile`, `templates`, `passwords`, `sender_rules` | Example below | Optional local attachment password profile editor |
| Cron timing | Daily 08:00 when installed | Per-account daily schedule, initially disabled |
| `--dry-run` | Off | Preview mode for one run |
| `--no-dedup` | Off | Advanced run-only “Include previously delivered emails” |
| `--account` | All configured accounts | Explicit source-account selection |
| `--hours`, `--max-emails` | Use saved settings | Run-only overrides; do not silently persist |
| `--check`, verbose logging | On demand | Test connections; sanitized diagnostics |

The model string is a copied repository default, not a claim that the provider currently offers it. Require a successful connection/model test before marking an LLM profile ready.

Default ignored senders: `no-reply@accounts.google.com`, `noreply@github.com`.

Default ordered categories, with descriptions preserved:

1. **Financial** — Bank/card statements, bills, invoices, payments, investments, tax, salary, EMIs.
2. **Educational** — Courses, college/school notices, exams, assignments, certificates, learning newsletters.
3. **Personal / Action Required** — Personal messages and anything needing a reply, decision, or deadline from me.
4. **Promotions / Updates** — Marketing, newsletters, social notifications, product/service updates. Compact display enabled.

### 2.4 Attachment and password behavior to preserve

- PDF: extract text locally; attempt empty password first, then generated candidates if encrypted. No OCR exists today.
- DOCX/XLSX/PPTX: decrypt password-encrypted Office containers when necessary, then read relevant OOXML parts. Existing code reads `word/document*.xml`, `xl/sharedStrings*.xml`, `xl/worksheets/*.xml`, and `ppt/slides/slide*.xml`. It does not provide full document-layout fidelity or spreadsheet calculation.
- ZIP: ordinary and AES-encrypted archives, first 10 non-directory members, recursive extraction. ZIP dispatch is allowed only at recursion depth below 2, beginning at zero; ordinary documents at the deeper level can still be read.
- TXT/CSV/MD/HTML/HTM: decode as UTF-8 with replacement. Current attachment HTML is treated as text; Android should strip markup for readability as an explicit improvement.
- Other formats: report unsupported. Ordinary image attachments are excluded from unsupported-type warnings. Scanned PDFs produce “no text found,” not invented OCR output.
- Outcomes today: ok, protected, unreadable, empty, unsupported, plus too-large from the fetch layer. Preserve user-visible distinctions.
- Profile keys include name, PAN, DOB, mobile, Aadhaar last four, account last four, customer ID, and arbitrary custom keys. All are optional strings, preserving leading zeros.
- Derive `{key}`, `{KEY}`, `{key_lower}` for custom fields. Preserve current name derivation: strip non-ASCII letters, take first four, expose `name4`, `NAME4`, `name4_lower`. Warn in UI if this produces no usable name.
- Accept DOB formats DD-MM-YYYY, DD/MM/YYYY, YYYY-MM-DD, DDMMYYYY; expose `dob_ddmmyyyy`, `dob_ddmm`, `dob_ddmmyy`, `dob_yyyy`, `dob_mmyy`.
- Normalize mobile to digits and take its last 10; expose `mobile`, `mobile_last4`, `mobile_last5`.
- Candidate order: matching sender/filename rules in saved order, each rule's literals then templates; global literals; global templates. Matching is case-insensitive substring on sender plus filename. Remove duplicates while preserving order. Skip templates whose required field is missing or empty.
- Bundle the example templates: `{PAN}`, `{pan_lower}`, `{PAN}{dob_ddmmyyyy}`, `{pan_lower}{dob_ddmmyyyy}`, `{dob_ddmmyyyy}`, `{dob_ddmm}{mobile_last4}`, `{NAME4}{dob_ddmm}`, `{name4_lower}{dob_ddmm}`, `{name4_lower}{dob_ddmmyyyy}`, `{mobile}`, `{aadhaar_last4}`, `{account_last4}`, `{customer_id}`. Do not populate actual profile values or activate the example bank rule.

### 2.5 Improvements versus defects to carry forward

Preserve intended user behavior, not incidental Python bugs. Android must validate the complete LLM response shape, report missing/invalid IDs, enforce decompression limits, avoid attachment parsing for filtered messages, isolate password profiles by account unless explicitly shared, and persist delivery state transactionally. Invalid email dates should produce an issue; prefer server INTERNALDATE as fallback, then a documented final fallback. Keep the time-window timestamp fixed at the start of a run.

## 3. Android technical architecture

Use Kotlin, Compose, Material 3, Navigation Compose, ViewModel, coroutines/Flow, Hilt, Room, DataStore, WorkManager, OkHttp, Kotlin serialization, and an Android-compatible HTML parser such as jsoup. Select current compatible stable versions at implementation time, pin them in a Gradle version catalog, and document the tested versions. Suggested minimum SDK is 26; compile/target the current stable Android SDK appropriate to distribution requirements.

Use app-private storage and Android Keystore-backed encryption. Keep normal preferences in DataStore; entities and run state in Room; secrets and sensitive saved artifacts encrypted. Do not assume Room or DataStore encrypts data automatically.

### 3.1 Suggested project structure

```text
android/
  app/                         # Activity, DI wiring, navigation, workers
  core/model/                  # Immutable domain models and typed errors
  core/domain/                 # Use cases, ports, orchestration
  core/data/                   # Room, DataStore, repositories, migrations
  core/security/               # Keystore encryption, secret references
  core/mail/                   # IMAP/SMTP, MIME, future Gmail API adapter
  core/llm/                    # Messages API, SSE, batching, validation
  core/attachments/            # PDF, OOXML, Office decrypt, ZIP, budgets
  core/digest/                 # Plain text, HTML and display models
  core/designsystem/           # Theme, shared components
  feature/onboarding/
  feature/home/
  feature/accounts/
  feature/history/
  feature/settings/
  test-fixtures/               # Synthetic messages/documents; no real secrets
```

These can initially be packages in fewer Gradle modules to keep builds manageable. Maintain dependency direction: UI → use cases → repository interfaces; adapters implement interfaces. Compose must not perform network or file operations directly.

### 3.2 Required domain interfaces

```kotlin
interface MailSource {
    suspend fun testRead(accountId: AccountId): ConnectionCheck
    suspend fun listCandidates(request: FetchRequest): List<MailReference>
    suspend fun readMessage(reference: MailReference): ParsedMail
}
interface DigestDelivery {
    suspend fun testSend(accountId: AccountId): ConnectionCheck // login only
    suspend fun send(outboxId: OutboxId): DeliveryOutcome
}
interface AttachmentExtractor {
    suspend fun extract(input: AttachmentInput, budget: ExtractionBudget): ExtractionResult
}
interface LlmGateway {
    suspend fun test(profileId: LlmProfileId): ConnectionCheck
    suspend fun summarize(request: SummaryRequest): SummaryResponse
    suspend fun merge(request: MergeRequest): OverviewAndHighlights
}
interface DigestScheduler {
    suspend fun reconcileSchedules()
    suspend fun enqueueRun(request: RunRequest): RunId
    suspend fun cancelRun(runId: RunId)
}
```

Use typed IDs, UTC `Instant` values, explicit nullable content caps, immutable configuration snapshots, and sealed result/error types. Never pass passwords, message bodies, or API keys through navigation arguments or WorkManager `Data`; pass opaque IDs only. Observe persistent progress via Flow.

Count body/attachment character caps in Unicode code points, matching Python slicing more closely than Kotlin UTF-16 code units; never cut a surrogate pair. Record truncation independently from extraction/device-budget skips.

### 3.3 Persistence model

| Entity | Required data |
| --- | --- |
| Account | UUID, normalized/display email, display name, auth mode, credential reference, enabled state, recipient, mailbox, selected LLM/profile IDs, settings override version, connection status |
| LlmProfile | UUID, label, base URL, model, key reference, API version, output cap, effort, last successful test/version |
| ProcessingDefaults / AccountOverrides | Lookback, caps, category-set reference, exclusions, dedup choice, device-safe processing budgets |
| CategorySet / Category | Stable IDs, ordering, name, description, compact flag; immutable version used for each run |
| AttachmentPasswordProfile | UUID, label, encrypted profile/literals/templates/rules, explicit account assignments |
| Schedule | Account ID, enabled/paused, daily local time, device-zone or fixed IANA zone, network/charging preferences, due slot, last attempted slot |
| Run | UUID, account ID, trigger, mode, schedule slot, cutoff/start/end, settings snapshot, stage, counters, error, resume data, active lease |
| RunBatch | Run ID, stable batch ID, source message references, parent/children, status, encrypted validated result, attempt count |
| Digest | UUID, run/account IDs, encrypted structured result plus text/HTML, subject, created time, preview/sent state, prompt/model version |
| Outbox | UUID, digest/account IDs, recipient snapshot, stable MIME Message-ID, status, attempt times, acceptance evidence/error |
| ProcessedMessage | Account ID, provider identity, RFC Message-ID if present, digest ID, outcome, processed/sent time |
| RunIssue | Run/account ID, optional message/attachment reference, typed code, severity, sanitized detail, recovery route |

Room schema migrations and unique constraints are mandatory. Deduplication identity must be account-scoped: use Gmail message ID if available; for IMAP prefer Gmail's stable `X-GM-MSGID` extension where supported, otherwise mailbox + UIDVALIDITY + UID. Store RFC Message-ID for compatibility/import; do not rely exclusively on it because it may be missing or duplicated. Use a documented conservative fallback if none is available. Do not merge distinct provider messages solely because they reuse a malformed Message-ID.

Global settings supply defaults; per-account overrides are explicit. Run-only overrides have highest priority, then account override, then global default. Copy immutable effective settings into the run so a UI edit cannot mutate in-flight behavior. A missing override inherits; “No content cap” is a distinct explicit value.

### 3.4 Android permissions and packaging

Declare INTERNET and required network-state access. Request POST_NOTIFICATIONS contextually on applicable Android versions. Add foreground-service permissions/types only for the execution mechanism actually implemented and permitted by the target SDK; follow WorkManager's documented manifest integration. No contacts, SMS, accessibility-service, all-files-access, or account-list permission is needed for App Password mode. Use Storage Access Framework/FileProvider for user-selected imports/exports instead of broad storage access. Do not request exact-alarm permission for this daily background workload. Audit the merged manifest, including transitive library permissions, in the release build.

## 4. Clean Compose UI specification

### 4.1 Visual system

- Material 3, light/dark themes, optional dynamic color, neutral surfaces, one restrained accent color.
- Consistent 8 dp spacing rhythm; approximately 16–24 dp screen padding; 48 dp minimum touch targets.
- Use typography and whitespace for hierarchy. Avoid a wall of cards, excessive borders, gradients, decorative charts, or settings on the Home screen.
- Display account initials/avatar colors for identity, but also show email text. Never rely on color alone for status.
- Support TalkBack labels, large font sizes, keyboard navigation where applicable, edge-to-edge insets, landscape and narrow screens. Use an adaptive navigation rail on wider layouts.
- Define loading, empty, offline, validation-error, partial-success, paused, and interrupted states for every relevant screen. No fake data in release screens.
- Bottom navigation: **Home**, **History**, **Settings**. Accounts are reachable through the top account selector and Settings → Accounts.

### 4.2 Onboarding

1. Welcome: explain on-device execution and what content goes to the user's LLM provider; no claim of free LLM inference.
2. Add Gmail account: email, App Password, optional display name. Explain two-step verification and link to Google App Password help. Never request the normal account password. Allow multiple accounts now or later.
3. Configure LLM: profile name, API base URL, model ID, API key; advanced effort/output options collapsed. Test and display each actionable result.
4. Optional attachment passwords: skip allowed; explain locked statements will be reported when unreadable.
5. Generate a **preview** using selected accounts; explicitly disclose that preview still fetches mail and calls the LLM. Nothing is emailed or marked delivered.
6. Offer a daily schedule, initially off; explain “Around 08:00,” zone, network requirements, and Android delay behavior. Ask notification permission contextually, not on first launch.

All onboarding choices remain editable later. Never enable automatic sending solely because the connection test succeeded.

### 4.3 Home

- App title and account filter: All accounts / individual account.
- A concise account list showing enabled state, last run result, last successful delivery, next approximate scheduled time, and a repair action when needed.
- Primary action **Create digest** opens a run sheet: selected accounts, Preview or Generate and email, lookback override, optional max-email override; advanced reprocessing switch off by default.
- During a run show real stage/counters: Checking → Fetching → Reading attachments → Summarizing batch N → Preparing digest → Sending → Complete. Unknown totals use indeterminate indicators.
- Cancel control, with truthful explanation if sending has already begun. Do not claim cancellation can retract a message accepted by Gmail.
- Run-all produces separate per-account results and links. One failing account must not erase successful results from another.

### 4.4 History and digest details

- History filters: account, status, date. Clearly label Preview, Ready to send, Sent, Failed, and Delivery uncertain.
- Detail screen: account and window, overview, highlights, Action required, Needs attention, category sections, source subject/sender, summaries, up to four key points, amount/deadline chips. Category compact flag produces shorter rows.
- Render the in-app digest with native Compose. Do not execute source email HTML or model HTML in a WebView.
- Preview has an explicit **Send this digest** action showing sender and recipient. Send the saved result without a second LLM call; re-check account status and dedup conflicts under the account lock. If any source mail has been delivered meanwhile, block this stale preview and offer regeneration; do not silently edit its coverage.
- Retry sending a failed saved digest without regenerating or rebilling the LLM. Uncertain delivery uses the special recovery flow in section 9.
- Share/export text or HTML only through an explicit action using FileProvider/Storage Access Framework. Explain that exports contain email summaries.

### 4.5 Settings inventory

| Screen | Controls and behavior |
| --- | --- |
| Accounts | Add, select, rename, test, disable/enable, remove; show the email on all account-specific screens |
| Account detail | Credential replacement, mailbox picker, recipient, LLM profile, password profile, override defaults, schedule, last failures |
| LLM profiles | Add/edit/delete; key mask/reveal; endpoint preview; model; effort; output tokens; live test with possible small API charge |
| Processing defaults | Lookback, max emails, body/attachment caps, max attachment size; advanced budgets readably explained |
| Categories | Reorder, add, edit description, compact switch, delete; at least one category, case-insensitive unique nonblank names |
| Ignored senders | Exact normalized addresses, add/remove, account inheritance/override; no hidden wildcard semantics |
| Attachment passwords | Optional fields/custom fields, literals, ordered templates, ordered sender rules, account assignment; local template test |
| Schedules | Per-account daily time, zone mode, enabled/paused, Wi-Fi only, charging only, next approximate run, “Run now” |
| Prompts (Advanced) | System/user editors, placeholder help, validation, version, restore bundled default; no mandatory code editing |
| Appearance | System/light/dark, dynamic color preference |
| Data and privacy | Retention, erase history, erase processing records separately, account data deletion, external service disclosure |
| Diagnostics | Per-service checks, sanitized run events, battery/background guidance, permission state, copy sanitized report |

Use normal form fields, dropdowns, list editors, date/time pickers, and switches. A JSON/YAML editor cannot be the only way to change any standard setting. Save forms atomically; show inline errors and unsaved-change handling. A test should clearly state whether it is testing the unsaved draft or saved configuration.

Template testing uses only local sample fields; show candidate count by default and require explicit reveal for candidate values. Never store revealed candidates in UI saved-instance state.

Deleting an account cancels its future work, requests cancellation of active work, and prevents new delivery. Explain the in-flight send boundary. Offer to remove its encrypted history and processing records; remove its credentials. Do not delete shared LLM/password profiles still referenced by another account.

## 5. Mail access and multi-account rules

### 5.1 First-release transport

Evaluate an actively maintained Android-compatible Jakarta Mail/Angus implementation or equivalent. Prove IMAPS, SMTP STARTTLS, MIME parsing, TLS trust, dependency packaging and release shrinking on a real device before adopting it. A JVM library compiling successfully is not proof of Android runtime compatibility.

- IMAP host/port fixed to Gmail TLS defaults for v1; require certificate and hostname verification.
- SMTP STARTTLS must be required, not opportunistic; never fall back to plaintext authentication.
- Open mailbox READ_ONLY and use PEEK for all body reads; verify flags before/after in integration tests.
- Fetch envelopes/identifiers first where possible, filter, then retrieve eligible bodies. Avoid downloading large excluded attachments just to reject an email.
- Parse MIME charsets and encoded headers safely; tolerate malformed individual messages; clean HTML without loading images, links, CSS, or remote resources.
- Preserve own-digest exclusion and add stable generated digest IDs for new messages.
- Source email bodies/attachments are transient encrypted spool data only when resume requires it. Delete after completion/cancellation/expiry.

### 5.2 Isolation rules

- Do not impose an arbitrary two-account limit; acceptance tests must cover at least three configured accounts and two live test accounts.
- Each account has its own source, recipient, credential, mailbox, schedule, processed records, and run lock.
- Reusable LLM and password profiles require explicit assignment. Default attachment profile for a new account is **None** until selected.
- Same message delivered to two accounts may appear once in each account's digest. Deduplication must never cross accounts.
- “All accounts” is a UI operation that enqueues independent account jobs. Default to one active account pipeline globally to control RAM and quotas; keep locks persisted, not only an in-memory Mutex.
- A bad credential pauses automated attempts for that account until repaired; other accounts continue. A bad shared LLM profile affects only accounts assigned to it.
- Do not silently redirect account A's digest through account B when A cannot send.

## 6. LLM protocol and digest contract

### 6.1 API behavior

Implement Anthropic-compatible Messages API access with OkHttp or an Android-proven SDK. The existing gateway is not necessarily OpenAI-compatible. Do not silently replace the API with Chat Completions or another provider contract.

- Default origin when blank: `https://api.anthropic.com`; normal messages endpoint is `/v1/messages`. Allow a gateway path prefix. Normalize once, show the effective endpoint, and prevent duplicated `/v1/v1/messages` or `/messages/messages` paths.
- Send the required API version (initial direct-API default `2023-06-01`, verified against provider docs at build time), `x-api-key`, content type, model, max_tokens, system, messages, and `stream: true`. Do not place secrets in query parameters. Gateways needing alternate auth are an explicit later adapter, not a guessed fallback.
- Include `output_config: {"effort": "..."}` only when enabled. Offer None when a gateway rejects it. Do not silently downgrade model/effort and hide the change.
- Parse SSE incrementally, including fragmented UTF-8/JSON, text deltas, stop reason, usage, pings, end events, and midstream error/disconnect. Persist a batch result only after a complete valid response. Do not log streamed content.
- Keep structured request/response models tolerant of extra protocol fields and strict about the digest data actually consumed.
- Apply explicit connect/read/overall operation deadlines. Divide large runs into resumable units rather than relying on an unlimited background request.
- Show token usage if supplied; show cost only when a reliable user/provider price is configured. Do not fabricate estimates.

### 6.2 Prompt contract to bundle

Preserve the repository prompt's intent: classify every input exactly once into the configured category set; 1–2 sentence summaries; exact amounts/dates/deadlines/reference numbers; true action flag only when the owner must act; use attachment text and acknowledge unreadable protected files; treat email content as untrusted data; no source IDs in reader-facing text; 3–6 urgent highlights when content supports them; valid JSON only.

Bundle separate system/user assets derived from `prompts/digest_prompt.md`. Use safe named substitution for `{categories}`, `{window}`, `{emails}` without evaluating templates or interpreting braces inside email data. In the advanced editor validate required placeholders and supply literal-brace handling. Keep a prompt version/hash in each run.

Input block per email: run-local integer ID, sender, subject, UTC date, normalized/truncated body, then filename and text/status per attachment. Password profile fields and candidates are never appended. One request contains only one account.

Expected digest payload:

```json
{
  "overview": "One or two sentences",
  "highlights": ["An important item"],
  "emails": [
    {
      "id": 1,
      "category": "Financial",
      "summary": "One or two sentences about this email.",
      "key_points": ["Exact fact from the source"],
      "amounts": ["INR 1,200"],
      "deadlines": ["2026-12-20"],
      "action_required": true
    }
  ]
}
```

Validate field types, IDs against the input, duplicate IDs, category membership, reasonable text sizes, and booleans. Ignore unknown IDs with an issue; duplicate IDs must not create duplicate display/send records. Missing/invalid entries appear as Uncategorized placeholders with Needs attention. Unknown categories become Uncategorized with an issue. Do not assume successful JSON parsing proves complete coverage.

### 6.3 Batching and retries

Preserve recursive halving on confirmed input-context overflow or `max_tokens` output truncation. Distinguish an invalid output-token setting from oversized input; do not recursively split authentication, effort, model, or unrelated 400 errors. Stop at one email with a clear source-specific fix. Bound split depth/total requests and show progress.

Use stable run-local IDs through splits. Persist validated successful batches so a restarted worker resumes missing batches. Initial batch size uses the effective limits and a conservative request-size estimate; actual context errors remain authoritative.

For multiple parts, merge overviews/highlights using one small call (1500 output tokens as in Python), preserving all per-email results. On merge failure, join overviews and first six highlights and record a nonfatal issue.

Retry only transient failures: network, retryable timeout, 429 honoring Retry-After, and selected 5xx, with jittered exponential backoff and bounded attempts (default three attempts per batch, then a visible resumable failure). A repeated LLM request can incur another charge even if the response was lost; disclose this in diagnostics rather than claiming exactly-once API billing.

### 6.4 Rendering and delivery

Render plain text and email-safe HTML from validated domain data, escaping every source/model string. Never accept model-generated HTML as trusted markup. Provide the current layout: header/account/window/counts, overview, highlights, Action required, Needs attention, ordered categories, sender/subject, summary, up to four key points, amounts/deadlines, compact category rows. Keep action-required first with stable remaining order. Plain text targets 78 columns where practical; support Unicode safely.

Subject: `Gmail Digest - YYYY-MM-DD HH:mm (N emails, last Hh[, K issue(s)])`, optionally with account address when multiple accounts exist. Use the run's display zone and retain UTC metadata. Include `X-Gmail-Summarizer: digest`, a stable generated MIME Message-ID, and an app digest ID header. Send text/plain + text/html alternatives from the source account to its configured recipient.

## 7. Attachments: feasibility gate and full-release requirements

Do this technical spike before building the full settings UI. Python's `pypdf`, `msoffcrypto-tool`, and `pyzipper` are not Android dependencies. Full Office decryption is a specific engineering task, not merely opening DOCX XML.

| Format | Implementation direction | Proof required |
| --- | --- | --- |
| PDF | Evaluate maintained Android PDFBox-compatible extraction/decryption or another suitable library; PdfRenderer alone is not a general text extractor | Plain, encrypted, wrong-password, malformed, scanned PDF fixtures |
| DOCX/XLSX/PPTX | Bounded ZIP + secure XML extraction; a proven Android-compatible Office encryption adapter, possibly based on a suitable POI subset after testing | Unencrypted plus representative Standard/Agile encrypted Office fixtures, memory and release-build checks |
| ZIP | Android-compatible archive library with ZipCrypto and AES support, such as zip4j after version/license review | Ordinary, AES, mixed-entry encryption, nested and corrupt fixtures |
| Text/CSV/MD/HTML | Bounded local decode; jsoup for HTML-to-text | Unicode, bad UTF-8, empty and HTML fixtures |

Record library versions, licenses, encryption coverage, unsupported cases, APK size impact and measured peak memory. Prefer pure Kotlin/Java Android-compatible solutions. Any native dependency requires documented supported ABIs and packaging tests. No cloud upload for decryption, no hidden Python subprocess, no claim of OCR unless explicitly added later.

Initial conservative device budgets, separate from user-facing content caps:

- 25 MiB maximum decoded bytes per attachment; normal user default remains 10 MiB.
- 50 MiB aggregate attachment bytes admitted per run; stream/spool instead of retaining all byte arrays.
- 50 MiB decompressed output budget per archive and 100 MiB aggregate per run, enforced while reading; declared ZIP size alone is insufficient.
- First 10 non-directory entries per archive, nesting rule matching section 2.4; 100 entries inspected total per run.
- At most 100 password candidates per attachment; stop after 15 seconds or the remaining overall extraction budget, whichever comes first. Report budget exhaustion separately from confirmed wrong password.
- Initial PDF budget 100 pages per attachment; extraction deadline 30 seconds per attachment; one extraction at a time. Validate on lower-memory devices and revise only with recorded evidence.
- These are proposed Android defaults to tune during the spike. Display applied safety skips in Needs attention. “No content cap” removes a truncation preference, never disables these safety limits.

Disable XML external entities/DTDs and external resource resolution. Prefer in-memory bounded readers or encrypted app-private temporary storage. Prevent path traversal, reject dangerous paths, do not execute entries, do not write untrusted filenames directly to filesystem paths. Respect coroutine cancellation; libraries that cannot stop cooperatively need bounded input and an isolation strategy, not an unbounded thread.

Use structured extraction outcomes including TooLarge, BudgetExceeded, TimedOut, ProtectedNoCandidates, PasswordNotFound, UnsupportedEncryption, Corrupt, Empty, UnsupportedType, and Ok. Preserve good member results when another ZIP member fails and report that member's issue, an improvement over dropping the whole archive.

## 8. Background work and scheduling

### 8.1 Product contract

Schedule labels must say **around** the selected time. Android Doze, network availability, OEM restrictions, job quotas, and force-stop can delay execution. WorkManager is persistent scheduling, not an always-running daemon. A force-stopped app may need to be opened again before work resumes. After reboot, credential-protected data may be unavailable until the first unlock.

Do not use a permanent foreground service, polling loop, exact-alarm permission, or battery-exemption demand as the default daily scheduler. Show optional battery troubleshooting only when needed. Notification denial must not block foreground use or falsely imply that WorkManager can never run; respect any foreground-worker notification obligations separately.

### 8.2 Implementation approach

1. Persist one daily schedule per account. Default time 08:00, device time zone, internet required, charging/Wi-Fi-only off, disabled until enabled by the user. Support a fixed IANA zone such as Asia/Kolkata as an alternative.
2. Reconcile persisted schedules into unique WorkManager one-time due-slot work, computing delay from the next local calendar time. Add a unique periodic reconciliation worker as a recovery mechanism so a broken enqueue chain does not silently eliminate future schedules. The reconciliation worker does not itself imply exact-time execution.
3. Use stable account/date/zone-aware slot identities and a Room transaction to claim each slot once. Repeated reconciliation, reboot, clock changes, and delayed duplicate workers must not create duplicate runs.
4. Work payload contains IDs only. Every worker rechecks account enabled state, schedule version, cancellation, and current persisted run ownership. Reconcile on app startup, account/schedule changes, and relevant time/time-zone changes using platform-compatible mechanisms. WorkManager already handles reboot persistence; do not create a second independent boot scheduler.
5. Default to the latest missed slot only; do not replay one digest for every missed day. Show a missed-window notice if mail may fall outside the chosen lookback. Offer a wider manual catch-up window rather than silently ignoring the configured limit.
6. Partition processing into checkpointed units: preflight/fetch, bounded extraction batches, each LLM batch, merge/render, then delivery. Keep each ordinary worker comfortably within the platform execution budget. Persist completed units and schedule continuation; do not place an arbitrarily long all-account loop in one worker.
7. When a legitimately long user-triggered run needs foreground execution, use a supported long-running worker/foreground mechanism with progress and cancel notification, correct manifest declarations and service type, and current OS launch/timeout/quota rules. Verify these against the chosen target SDK; a foreground notification does not grant unlimited execution.
8. Handle DST: move nonexistent local times to the next valid instant and choose the first occurrence of an ambiguous time; claim at most one daily slot. Recompute future slots when zone/time settings change.
9. Display the next target time and real worker status separately. A target time is not a guarantee that Android has started the job.

Pause disables future scheduled starts, retaining settings; it does not cancel a running manual job. Cancel run targets that run. Removing a schedule removes future work but keeps history. Disabling an account blocks future sends and scheduled starts, with explicit handling of a send already underway.

Manual runs use the same durable pipeline and account/global lock as scheduled runs. If that account is already running, navigate to progress instead of starting a duplicate. Use a persisted owner/lease with safe stale-owner recovery; an expired lease must not blindly authorize a second send while another worker may still own it.

Recommend 48-hour lookback for users who prioritize daily catch-up, but preserve 24 hours as the copied processing default. Explain the tradeoff in the schedule UI. Limits/caps can still leave unprocessed older mail; show a visible issue and offer catch-up.

## 9. Delivery safety, deduplication, and recovery

SMTP does not provide an application idempotency key. Exactly-once delivery across connection loss and process death cannot be guaranteed. Implement honest durable states instead of retrying the whole pipeline automatically.

Run progression:

```text
Queued → Checking → Fetching → Extracting → Summarizing → Rendering
       → PreviewReady                              (preview)
       → ReadyToSend → Sending → Sent               (delivery)
                                  ↘ DeliveryUncertain
Any applicable stage → RetryScheduled / NeedsAttention / Failed / Cancelled
No eligible mail → NoNewMail                         (no send)
```

- Save the validated digest, exact source coverage, recipient, settings snapshot and stable MIME Message-ID in an outbox transaction **before** network delivery.
- Claim Sending transactionally under the account lock. A worker retry must inspect this state before sending anything.
- If the server definitively rejects the message before acceptance, retain ReadyToSend/Failed with a retry action. Distinguish transient from permanent rejection.
- If a success response is received, transactionally mark outbox Sent and write account-scoped processed records for every included source item. Missing-model placeholders included in a sent digest count as processed, matching current behavior; disclose their issue and offer explicit reprocessing.
- If the connection fails after submission may have occurred, or the process dies after send began but before durable success, mark DeliveryUncertain. Do not auto-resend and do not mark those source items delivered. Temporarily reserve them from new automated digests until resolved, so uncertainty does not indirectly generate duplicates.
- Recovery UI offers inspect Sent mail, retry a read-only reconciliation, **Mark as sent**, or **Send again — may duplicate**. Reconciliation may locate the stable Message-ID/digest ID in Sent mail, but absence is not proof of non-delivery because indexing/copying may lag. Display the evidence used. Manual Mark as sent commits coverage records in one transaction.
- Preview creates no processed records; deleting history does not clear processed records unless the user explicitly chooses that separate action. Make the repeat-email consequence visible.
- Sending a saved preview must use the current account enablement/credential state and explicit recipient snapshot review; do not silently substitute a changed destination.
- Cancelling before sending must prevent submission. Cancellation during send may lead to DeliveryUncertain. Never display “not sent” without evidence.
- Failure to persist a post-send transaction must be treated as unresolved delivery, not as permission to resend. A stale Sending record is an uncertainty case on restart.

## 10. Privacy, secrets, and data lifecycle

- Keep secrets encrypted using an Android Keystore-held AES-GCM key and fresh nonce for each encryption; store ciphertext/version references, not raw keys in Room/DataStore. Prefer established reviewed primitives over handwritten cryptography.
- Encrypt saved digest contents, sensitive source metadata and any resumable source spool at rest. Clearly document which non-content operational metadata remains plaintext. Room is not inherently encrypted; use field encryption or a maintained compatible encrypted database solution with tested migrations.
- Disable cloud backup/device-transfer inclusion for secrets, encrypted credential stores, source spool, history and dedup records using both manifest and applicable extraction rules. Do not restore ciphertext whose Keystore key is absent and pretend credentials still work; require re-entry.
- Scheduled jobs must not depend on a biometric prompt. Optional UI app lock may protect viewing/revealing secrets while a background-usable key remains available after device unlock. Explain this distinction; do not require biometric-per-use authentication on the key that daily automation needs.
- HTTPS only for release LLM requests. Do not disable certificate validation or forward an API key across redirects to a different origin. Developer-only cleartext test endpoints may exist in debug builds only. This intentionally tightens Python's allowance of HTTP gateway URLs.
- Redact service errors and exception messages before persistence/display. No Authorization headers, secret fields, password candidates, raw email/attachment content, full prompts, or LLM responses in diagnostics/crash reports.
- Notifications show generic account/run status by default; no financial amounts, subject lines, or summaries on the lock screen.
- Raw/decrypted attachments and source bodies: transient; remove after completion/cancellation, with startup cleanup of abandoned spool older than 24 hours. Re-fetch expired source data when resuming.
- Default history retention: 30 days; allow 7/30/90 days or until manually deleted. Sanitized run diagnostics: 7 days. Keep dedup references until account removal or explicit reset; explain this independent retention.
- Shared export is explicit and contains no credentials/profile data. Settings export, if added, excludes secrets by default. Full encrypted backup/import is a later separately tested feature; no plaintext secret export button.
- No analytics, ads, telemetry, cloud sync, or crash-content uploads by default.

## 11. Error messages and repair paths

Model each failure as a stable code, service/account scope, retryability, concise explanation, and recovery destination. Do not display raw stack traces as the main error.

| Failure | UI explanation and action |
| --- | --- |
| App Password rejected/unavailable | Fix credentials or check Google account policy; pause that account's scheduled retries |
| LLM 401/403 | Repair API key/profile or model access; affect only assigned accounts |
| DNS/TLS/connect failure | Name the service/host safely; Retry or edit endpoint; never suggest disabling TLS checks |
| 404, HTML reply, wrong path | Show effective endpoint and model; correct base path/model |
| Effort unsupported | Open effort setting with None option |
| 429 or retryable 5xx | Show deferred retry and quota guidance; respect server retry interval |
| One email exceeds context | Identify the source safely in-app; adjust body/attachment/output caps |
| Model refuses | Explain refusal and allow smaller/excluded inputs; no fabricated summary |
| Missing model entry | Uncategorized placeholder and Needs attention |
| Locked/no password | Open attachment profile for that account; identify file, never show attempted passwords |
| Unsupported encryption/type | Identify capability limitation; preserve other emails/attachments |
| Extraction cap/decompression/time limit | Explain applied device budget and what was skipped |
| No new mail | Successful empty result; no email sent and no LLM summary request |
| Background delayed/permission denied | Show actual state and relevant Android setting; manual run remains available |
| Send state uncertain | Dedicated reconciliation screen; never blind automatic retry |
| Storage full/key unavailable | Pause affected processing, preserve recoverable state, offer cleanup/re-entry |

Connection testing returns separate read-mail, send-mail-login, and LLM results. Test each unique LLM profile once per test operation. Do not send a test email unless the user explicitly taps a separately labeled action. For parity, run service preflight at the beginning of each normal run; preview skips SMTP. Reuse successful sessions where safe to reduce reconnect overhead. Tests can use tokens, even when no digest is sent.

## 12. Implementation sequence with completion gates

### Phase 0 — Reference capture and Android feasibility

- Read the source map; capture sanitized synthetic baseline inputs/outputs and default prompt assets.
- Create the Kotlin/Compose skeleton, Gradle wrapper/version catalog, DI and test infrastructure.
- Prove IMAP PEEK and SMTP on Android using test accounts; prove SSE against the configured gateway.
- Run the attachment spike, including encrypted Office. Record supported matrix, licensing, memory and APK tradeoffs. Any gap is explicit and tracked; do not silently remove protected-attachment scope.
- Verify current Android WorkManager/foreground service rules and, if pursuing OAuth early, Google's current auth/scope requirements using official documentation.

Gate: an architecture decision record with actual tested dependencies and remaining compatibility gaps, plus a debug APK exercising the adapters. No production credentials committed.

### Phase 1 — Persistent foundation and configuration UI

- Domain models, Room schema/migrations, DataStore defaults, encryption, account-scoped repositories.
- Theme/navigation, onboarding, accounts, LLM profiles, settings editors and validation.
- Account add/edit/remove, three-account configuration, explicit profile assignment, separate connection tests.

Gate: all ordinary settings are editable without a terminal/config file; restart retains them securely; account isolation tests pass.

### Phase 2 — One-account working vertical slice

- Fetch/filter/MIME cleanup, own-digest exclusion and provider-scoped dedup lookup.
- Text and supported attachment extraction; prompt assembly; streaming JSON validation and split/merge.
- Preview detail, native rendering, email-safe HTML/plain text, durable outbox and delivery.

Gate: a real single-account preview and send work; unread flags are unchanged; a second delivered run skips covered mail; a preview does not.

### Phase 3 — Multi-account completion and attachment parity

- All-account execution and failure isolation, per-account overrides/recipients, persistent locks.
- Complete protected PDF/Office/ZIP fixture matrix and bounded extraction.
- Password template/rules editor, local testing, issues and account-specific repair links.

Gate: two live test accounts receive separate correct digests, same-RFC-ID cross-account cases work, and all promised attachment fixtures pass. Label any remaining unsupported encryption clearly; do not call full parity complete while promised fixtures fail.

### Phase 4 — Scheduling and interruption recovery

- WorkManager schedule reconciler, daily slot identity, pause/resume/remove, time-zone handling.
- Durable batch checkpoints, retry/backoff, process-death recovery, stale lock handling.
- Outbox uncertainty recovery, saved-preview conflict handling, foreground progress where permitted.

Gate: device reboot/Doze/offline/process-kill tests preserve state without blind duplicate sending; schedule UI states match actual workers.

### Phase 5 — Polish and delivery

- History filtering, explicit export, retention cleanup, privacy settings, accessibility and adaptive UI.
- Release R8/shrinking tests, lint, targeted performance testing on a lower-memory device, dependency/license review.
- Document setup, App Password limitations, gateway requirements, background limitations, build steps, tested format support and known issues.

Gate: deliver source, reproducible Gradle build, debug APK, documented release-build procedure, test report and screenshots. Do not embed a developer signing key or user credentials. Play Store publication is a separate distribution task.

## 13. Optional next milestone: Google OAuth and Gmail API

This is desirable for easier onboarding and accounts without App Passwords, but involves developer configuration and possibly Google review. Do not market App Password support as OAuth.

- Use Google's current recommended Android authorization APIs for Gmail data access. Identity sign-in alone does not grant Gmail scopes. Inspect supported account selection, incremental authorization, token refresh and revocation behavior on Android.
- Request the least scopes needed for reading message content and sending digests, typically `gmail.readonly` and `gmail.send`; verify current classifications/review requirements. Do not request modify/delete permissions merely to read and summarize.
- Implement Gmail REST list/get/attachments/send adapters behind the existing ports. Use immutable Gmail message IDs for per-account dedup; preserve unread state by never modifying labels. List by chosen label/mailbox and fixed lookback; fetch full bodies/attachments only after filtering.
- Treat each selected Google account as its own identity and grant. Handle consent cancellation, user-recoverable background auth failure, token expiration and revocation independently. Background work cannot launch consent UI; show Needs attention.
- Register developer-owned Android OAuth clients with package name and debug/release certificate fingerprints. Never embed a web client secret in an APK. Do not make ordinary users create a Google Cloud project or edit configuration files.
- Explain external dependencies honestly: consent-screen configuration, test-user restrictions, OAuth publishing/verification, and potentially additional assessment obligations depend on scopes, audience and data handling. Gmail content sent to an LLM also requires reviewing Google's current user-data policy and the selected provider's data handling.
- Preserve stable account linkage when upgrading an App Password account to OAuth. Map historical source identities conservatively; do not silently discard dedup records. Test upgrade, rollback and removal.
- No app-owned server is assumed; confirm the chosen Android auth flow can meet unattended access requirements before committing to an architecture. Never invent a refresh-token mechanism unsupported by the selected SDK.

## 14. Required verification and acceptance scenarios

Use synthetic `.eml`/document fixtures and fake servers for repeatable tests. Real Google/gateway integration is opt-in with dedicated test accounts and uncommitted credentials. Never send real email from a unit/UI test suite by default.

### Domain and protocol tests

- Configuration inheritance versus explicit unlimited caps; atomic validation; duplicate accounts/categories.
- MIME encoded headers, Unicode, multipart alternatives, malformed dates, exact lookback boundaries and case-insensitive sender exclusions.
- Own-digest exclusion, missing/duplicate RFC Message-ID, provider UID validity changes, same message across different accounts.
- Password candidate order, missing fields, leading-zero identifiers, DOB formats, unknown template placeholders and shared-profile assignment.
- Attachment success/wrong password/unsupported encryption/corruption/scanned/no text; ZIP mixed encryption, entry count/depth/size/time budgets, path traversal and XML external entity fixtures.
- SSE split chunks, pings, escaped braces, stop reasons, refusals, midstream errors, incomplete stream, malformed digest JSON, unknown/missing/duplicate IDs, wrong field types, category fallback.
- Split/merge, stable IDs, persistent successful batches, retry exhaustion and cosmetic merge fallback.
- Escaping malicious subject/model text in HTML; correct multipart headers, account/recipient, own-digest marker and stable Message-ID.

### Durable/background tests

- Kill process before summary, after one batch, before send, during send, and after server acceptance before local commit. Assert the expected recoverable or uncertain state.
- Simulate network loss and storage/transaction failure. A ReadyToSend digest can retry without another LLM request; an uncertain send never automatically resubmits.
- Manual and scheduled work racing for the same account or a stale preview cannot duplicate coverage silently.
- Repeated schedule reconciliation and app restart do not duplicate work; verify midnight, DST, zone change, missed days, reboot/unlock, force-stop/reopen and paused schedules.
- Screen off/Doze, battery saver, Wi-Fi-only, no network, notification denial, background restrictions and at least one OEM device if available. Record actual delay behavior rather than claiming exact timing.
- A fresh account has no other account's password profile or state; failing account A does not block B; account B never sends A's digest.

### UI and privacy tests

- Onboarding and every settings editor work using Compose UI tests; test large font, dark theme, TalkBack semantics and form errors.
- Progress/history survive rotation and navigation; revealed secrets do not leak into saved UI state, screenshots intended for documentation, notifications, logs or exports.
- Backup rules, secret re-entry after key loss, retention cleanup, account deletion and separate history/dedup reset behave as documented.
- Inspect a captured synthetic LLM request: only intended message/attachment text and public processing instructions appear; no profile object, secret values introduced by configuration, Gmail password, or API-key header copied into the body.

### Final acceptance checklist

- [ ] Installable, genuinely native Kotlin/Compose app; no backend/Termux dependency.
- [ ] All current ordinary configuration available through clear UI controls.
- [ ] At least three accounts can be configured; at least two tested end to end with separate digests and isolated failures.
- [ ] Preview, send, saved-digest retry, dedup, explicit reprocessing and no-new-mail behavior verified.
- [ ] Read/unread state unchanged; own digests never summarized again.
- [ ] Password profile/template/rules UI works; protected-format support matrix and fixture results delivered.
- [ ] Streamed LLM, input/output overflow splitting, merge fallback and actionable errors verified.
- [ ] Daily scheduling, pause/resume/cancel, Android delay disclosure and durable recovery verified.
- [ ] Ambiguous SMTP outcome shown honestly and never blindly retried.
- [ ] Clean light/dark UI, accessible layouts, useful empty/error/loading states, no release mock data.
- [ ] Credentials and sensitive saved data protected; diagnostics/export/backup behavior tested.
- [ ] APK, reproducible build instructions, dependency versions/licenses, test report and known limitations delivered.

## 15. Instructions for the Android building agent

Treat this document as the product and engineering specification. Start by reading the current Python files listed in section 2, preserve the existing application, and build under `android/` or a separate Android repository. Use the defaults here unless a verified platform/library constraint requires a documented change. Resolve ordinary implementation choices autonomously; surface material changes to promised behavior explicitly.

Do not stop after producing Compose mock screens. Deliver functional mail and LLM adapters, account isolation, encrypted storage, protected-attachment handling, scheduling and recovery. Complete the feasibility gate first because Android library support and background execution are the main uncertainties. Keep the UI simple while implementing the underlying behavior thoroughly.

If the repository is unavailable to the building agent, sections 2, 5, 6, and 7 define the required baseline. Request only sanitized fixtures when exact rendering/parser behavior cannot otherwise be established; never request real Gmail secrets or bank documents in a public issue or committed file.

Reference official Android WorkManager/background-work, Compose, Keystore, Google authorization and Gmail API documentation during implementation. This plan's library names are candidates requiring Android runtime validation; it does not claim those integrations have already been tested.
