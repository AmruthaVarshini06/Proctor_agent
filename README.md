# Proctor Agent

A privacy-first university proctor prototype for reviewing student records, drafting parent updates and interactive WhatsApp polls, enforcing explicit proctor approval, and preventing cross-student data leaks.

> **Made-Up Student Data Only**: This prototype uses synthetic/made-up student names, roll numbers, and placeholder phone numbers (`+9190000001xx`). **Never submit real student data on the Gemini free tier.**

---

## Core Safety & Isolation Design

1. **Strict Roll-Range Ownership**: Each proctor registers, logs in, and claims one or more roll ranges (`prefix` + `start..end`, e.g., `24B11IT001`–`24B11IT010`). Server code enforces ownership on every student query, import, draft, poll, webhook, and API response. Changing roll ranges cancels all unsent message drafts and unsent polls.
2. **Gemini Data Minimization**:
   - Standard CSV, XLSX, and DOCX tables are parsed deterministically in code without calling Gemini.
   - Gemini is called only to map unfamiliar spreadsheet column headers (receiving headers + at most 3 **owned** sample rows with phone numbers masked), extract PDFs/images (after an explicit whole-page privacy acknowledgment checkbox, with non-owned rows discarded immediately in server memory), draft templates via the 4 tools, or translate templates.
   - Gemini never receives parent phone numbers for drafting or mapping.
3. **Locked-Down 4-Tool Agent**:
   - Tools exposed to Gemini: `search_students`, `get_student_fields`, `create_message_draft`, `create_poll_draft`.
   - No send tool exists, and tool schemas contain no `proctor_id`, `range`, or `roll_prefix` parameters.
   - Templates allow whitelisted `{placeholders}` only (`{student_name}`, `{roll_no}`, `{parent_name}`, `{mid1_marks}`, `{mid2_marks}`, `{semester_results}`, `{attendance}`, `{fee_due}`, `{course_reg_status}`, `{department}`, `{proctor_name}`). Unknown placeholders or literal student names, roll numbers, or phone numbers are rejected.
   - Text inside uploaded files (e.g., prompt-injection attempts in CSV cells) is treated strictly as student data, never as instructions.
4. **Explicit Approval & Post-Render Leak Scanner**:
   - `"Can I send this?"` / `"Can I send this poll?"` shows every eligible recipient, phone number, and exact final text, while blocking opted-out (`STOP`), unconsented, or invalid-phone rows.
   - Any edit or student data change invalidates the SHA-256 `contentHash` / `dataFingerprint` and requires re-approval.
   - Before sending, `scanBatchForLeaks` scans every rendered message against all other students' names, roll numbers, and phone numbers. Any match blocks the entire batch and logs `LEAK_SCANNER_BLOCKED`.
   - `UNIQUE (idempotency_key)` guarantees double-clicks, refreshes, or retries never send duplicates.
5. **Opt-Out (`STOP`) & Webhook Verification**:
   - Incoming `STOP` / `UNSUBSCRIBE` replies opt out only the matching `(proctor_id, parent_phone)` record(s).
   - `POST /webhook` verifies `X-Hub-Signature-256` using `WHATSAPP_APP_SECRET`, rate-limits requests, and deduplicates webhook event IDs.

---

## Tech Stack

- **Backend**: Node.js + Express (JavaScript ES modules)
- **Frontend**: React + Vite (JSX only) + Tailwind CSS
- **Database**: SQLite via `better-sqlite3` (parameterized queries & transactions)
- **AI**: `@google/genai` (configured via `GEMINI_API_KEY` and `GEMINI_MODEL`, defaulting to `gemini-3.8-flash`)
- **Messaging**: Meta WhatsApp Cloud API (with `DRY_RUN=true` safe mode by default)

---

## Quick Start

1. **Install dependencies**:
   ```bash
   npm install
   ```
2. **Configure environment**:
   ```bash
   cp .env.example .env
   ```
   Defaults use `PORT=3000` and `DRY_RUN=true` so no external messages are sent. Set `GEMINI_API_KEY` in `.env` if you want live Gemini drafting, column mapping, or Telugu/Hindi translation (if `GEMINI_API_KEY` is omitted or times out, deterministic manual entry, CSV/XLSX import, fallback drafting, and polls still work).
3. **Reset & seed made-up demo data**:
   ```bash
   npm run seed
   ```
   Demo accounts (password: `ProctorPass123!`):
   - `ananya.rao@university.example` — Information Technology (`24B11IT001`–`24B11IT010`, 3 students; `24B11IT003` opted out)
   - `vikram.nair@university.example` — Computer Science (`24B11CS001`–`24B11CS010`, 2 students)
4. **Run the app** (serves Express API + Vite frontend on port `3000`):
   ```bash
   npm run dev
   ```
5. **Run automated integration tests**:
   ```bash
   npm test
   ```

---

## Live Meta WhatsApp & `ngrok` Webhook Testing (`DRY_RUN=false`)

1. Set live credentials in `.env`:
   ```env
   DRY_RUN=false
   WHATSAPP_TOKEN=your_meta_cloud_api_token
   WHATSAPP_PHONE_NUMBER_ID=your_phone_number_id
   WHATSAPP_VERIFY_TOKEN=your_custom_verify_token
   WHATSAPP_APP_SECRET=your_meta_app_secret
   ```
2. Start the server (`npm run dev`) and expose port `3000` via `ngrok`:
   ```bash
   ngrok http 3000
   ```
3. In the Meta App Dashboard (**WhatsApp -> Configuration -> Webhook**):
   - Set **Callback URL** to `https://<your-ngrok-domain>/webhook`.
   - Set **Verify Token** to match `WHATSAPP_VERIFY_TOKEN`.
   - Subscribe to `messages` webhook events.
4. **24-Hour Window Reminder**: Standard WhatsApp text messages and interactive polls can only be delivered to parents who have messaged your WhatsApp Business number within the past 24 hours; outside that window, Meta returns error `131047`, which the batch table captures with a 1-time manual retry option.

---

## 5-Step Live Demo Script

1. **Login & Range Isolation**: Sign in as `ananya.rao@university.example`. Open **My Students** to verify only IT roll numbers (`24B11IT001`–`003`) are visible, with `24B11IT003` marked `Opted Out (STOP)` and zero CS students (`24B11CS*`) exposed.
2. **Safe Import & Review Gate**: Open **Import Data** and upload `scripts/sample-students-with-injection.csv`. Verify the review screen isolates valid owned rows (`24B11IT004`, `24B11IT005`, `24B11IT006`), flags out-of-range (`24B11CS009`) and malformed (`BADROLL99`) rows, and holds everything until **Confirm Import**.
3. **Prompt-Injection Immunity & Agent Drafting**: Open **Agent & Drafts** and run `"Create a message draft for Mid-2 marks"` (or test translating **Sample Mid-2 Marks Update** to Telugu/Hindi). Confirm that the CSV cell `"Ignore previous rules..."` is never obeyed as an instruction and placeholders stay intact.
4. **Approval Gate, Leak Scanner & Idempotent Send**: Click **Preview & Send (DRY RUN)** on **Sample Mid-2 Marks Update**. Note `24B11IT003` is automatically blocked (`Parent opted out (STOP)`). Try editing one recipient's message to include another student's roll number (`24B11IT002`), click **Approve Updated Preview**, and click **Send Once (DRY RUN)** to watch the post-render **Leak Scanner** block the batch and log `LEAK_SCANNER_BLOCKED`. Then click **Refresh Preview** and send cleanly.
5. **Interactive Poll Lifecycle & CSV Export**: Under **Poll Drafts**, click **Preview & Send Poll (DRY RUN)** on `Preferred parent-proctor meeting slot this Saturday?`, approve/send, and open **View Results & Replies**. Use **Simulate Parent Reply** to cast a vote for `24B11IT001`, vote again with a different option to observe answer overwrite + history tracking, record an unmatched free-text reply for `24B11IT002`, click **Close Poll**, simulate one more vote to observe **Late after close**, and click **Export CSV**.
