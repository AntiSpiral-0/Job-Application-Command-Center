# Job Application Command Center

A private, local-first job-search pipeline for one user: import, deduplicate, score, review, prepare, track, and report. It ships in safe mode: no code path performs an automatic application submission.

## Quick start (Windows PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m playwright install chromium
Copy-Item .env.example .env
.\.venv\Scripts\python -m app.cli seed
.\.venv\Scripts\python -m uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000>. The first launch also seeds five fictional roles if the database is empty. Start locally with one command after setup: `.\.venv\Scripts\python -m uvicorn app.main:app`.

On macOS/Linux, use `python3.12 -m venv .venv`, `source .venv/bin/activate`, and `python -m ...`.
If the Playwright download is unavailable but Chrome, Edge, or a prior Playwright Chromium is installed, the app discovers it conservatively. You can set `PLAYWRIGHT_EXECUTABLE_PATH` explicitly in `.env`.

## Assisted browser filling (Phase 2)

Application access is a separate safety gate. Successful navigation is not treated as a form. The browser records the final URL, title, HTTP result, frames, controls, failed resources, console/page errors, screenshot, and a precise status: form ready, action required, login required, CAPTCHA/bot challenge, unsupported embedded form, expired posting, network failure, safe timeout, or demo URL. CAPTCHA, authentication, and bot protection are never bypassed. Legitimate inaccessible pages remain open for manual completion and are marked `ASSISTED_MANUAL`.

Ashby commonly renders a description first. The adapter waits for hydration and activates the known non-submitting **Apply for this Job** transition before detecting fields. The Voxel QA URL now renders “Job not found” and is correctly classified as expired. A current public Ashby form was detected and filled with fictional data and a fictional résumé without pressing **Submit Application**.

Sample-source jobs and `example.com`, `.test`, `localhost`, and loopback URLs are labeled **DEMO** and are non-actionable. They are hidden by default once live jobs exist, excluded from reports and statistics, and cannot be prepared, filled, handed off, or submitted.

1. Confirm the candidate profile and structured details under **Profile & CVs**.
2. Confirm the selected CV document. Unverified files are never uploaded.
3. Prepare a viable application.
4. Select **Fill application** on the job page.
5. A headed Chromium window opens. The Greenhouse, Ashby, or conservative generic adapter detects and fills fields, reads every result back from the DOM, captures validation and conditional questions, uploads the verified CV, and takes a screenshot.
6. The dashboard opens the assisted review page. Compare intended and actual values; the live ATS form remains open. Finish or correct it yourself, but do not submit until you have reviewed every field.

Unknown facts stay empty. Dropdown and radio options require an exact normalized match. Sensitive legal, citizenship, demographic, disability, criminal-history, security-clearance, authorization, sponsorship, salary, relocation, and consent questions remain empty unless the exact question has an explicitly approved reusable answer. Every assisted run forces the application to `NEEDS_REVIEW`.

Before a file upload, the application validates the prepared application's exact document ID, verification state, document type, audited filename, file existence, and SHA-256 hash. The DOM upload uses the audited original filename and reads that filename back. Any mismatch produces `NEEDS_REVIEW` and uploads nothing; it never substitutes another verified file. Résumé and cover-letter controls are classified separately, and cover/personal letters can never satisfy a résumé field.

Configure `ASSISTED_BROWSER_HEADLESS=false`, timeout, screenshot directory, and optional browser executable in `.env`. Headed mode is required for normal operation because the completed form must remain visible.

## Add the supplied documents

The source PDFs are never placed in the repository. Import copies into ignored local storage and marks extraction as pending confirmation:

```powershell
.\.venv\Scripts\python -m app.cli add-document "C:\path\to\resume.pdf" --label "Full-stack CV" --category "Full-stack / mobile / games" --type RESUME
.\.venv\Scripts\python -m app.cli add-document "C:\path\to\personal-letter.pdf" --label "General personal letter" --category "Reference letter" --type PERSONAL_LETTER
```

Review and confirm them under **Profile & CVs**. Extracted CV fields in seed data are deliberately marked unconfirmed.

Every document has an explicit type: `RESUME`, `COVER_LETTER`, `PERSONAL_LETTER`, `REFERENCE_LETTER`, `CERTIFICATE`, or `OTHER`. Verification and purpose are independent. Only a verified `RESUME` can be selected as the application résumé. You can designate one default résumé and deliberately change the exact selected résumé ID on each prepared application.

## Operations

- Safe sample import: `python -m app.cli import --sample-only`
- Live public import: `python -m app.cli import`
- Re-score: `python -m app.cli score`
- Write daily report: `python -m app.cli report`
- Tests: `python -m pytest`
- Quality: `python -m ruff check app tests scripts` and `python -m mypy app`
- Fictional public-form smoke check: `python -m scripts.verify_public_forms`

The in-process scheduler imports/scores/reports hourly while the server runs. Configure interval, thresholds, public board identifiers, and limits in `.env`. A standalone task scheduler may run the same CLI commands if preferred.

## What is safe by design

- Automatic submission is off; dry-run and the global kill switch are on.
- Link-only creates a local receipt. Assisted mode fills and verifies a form but contains no submit action.
- Unknown facts, work authorization outside Sweden, sensitive declarations, and unsupported claims block automation or require review.
- Source/external IDs, canonical URLs, and content fingerprints prevent duplicate imports; submission idempotency keys prevent duplicate receipts.
- No LinkedIn automation, CAPTCHA bypass, authenticated scraping, or bot-evasion code exists.
- Screenshots and browser state remain local and are ignored by Git.

## Current ATS limitations

Greenhouse's current public application form was successfully detected and filled with fictional data without submission (30 fields detected; unknown/sensitive fields remained blank). Ashby is fully exercised against local Ashby-style fixtures, but the current public Ashby page used by the smoke test rendered no controls in automated Chromium and therefore stopped with a safe timeout. Ashby pages may change their client-side rendering or automation behavior; the adapter intentionally fails closed. Re-run the public smoke script before relying on an ATS after an ATS UI change. No public smoke-test data is submitted.

Phase 3 is intentionally absent. Automatic submission must only be added later for individually tested and explicitly allowlisted ATS adapters.

See [architecture and safety details](docs/ARCHITECTURE.md). The local database and documents are plaintext; keep the `data` directory private and use disk encryption. Greenhouse/Ashby boards are disabled until public board identifiers are configured. Review each employer's terms before adding any future submission adapter.
