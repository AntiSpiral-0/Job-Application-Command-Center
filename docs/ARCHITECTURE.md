# Architecture and safety model

This is a single-user local FastAPI application backed by SQLite. Public-source adapters normalize jobs into one schema, the scoring service applies deterministic rules, preparation uses only confirmed profile facts, and the server-rendered dashboard drives review and tracking. APScheduler runs the same idempotent service functions exposed by the command line.

The source boundary is `SourceAdapter.fetch() -> list[NormalizedJob]`. Arbeitnow uses its public API; Greenhouse and Ashby use their documented public job-board endpoints and require explicit board identifiers. The sample adapter is offline. Requests use identification, timeouts, conservative intervals, exponential retry, and a source circuit-breaker record. No authenticated scraping exists.

The submission boundary has three levels: `LINK_ONLY`, `ASSISTED`, and future allowlisted `AUTOMATIC`. Link-only records a dry-run receipt. Assisted mode launches Playwright Chromium and stops after form filling and DOM verification; there is no call to a submit button and no POST implementation. Automatic submission is absent, disabled by default, and additionally blocked by dry-run and a global kill switch. Enabling environment flags does not create an automatic adapter.

## Phase 2 assisted-fill pipeline

Application accessibility is classified before filling. Navigation success alone never means a form is ready. The assisted run persists final URL, page title, navigation status, frame URLs, control counts, resource/console/page errors, reason, and screenshot. Jobs persist the latest compatibility state. Login, CAPTCHA, bot challenges, and unsupported frames are never bypassed; legitimate inaccessible pages become assisted-manual runs.

Migration 004 adds persisted demo provenance and compatibility metadata to jobs, plus page-access diagnostics to assisted runs. Sample/example/test/local records are blocked independently in service and route boundaries, hidden from the default live pipeline once live data exists, and excluded from aggregate reports. Ashby waits for client hydration and follows only its known non-submitting **Apply for this Job** transition before detecting controls.

`BrowserSessionManager` owns a browser on a dedicated worker thread and retains each completed page for human review. It accepts only ordinary HTTP(S) URLs without embedded credentials. The browser defaults to headed mode. Chromium installed by Playwright is preferred; a configured or discovered local Chromium-family executable is a setup fallback.

`adapter_for()` selects `GreenhouseAdapter`, `AshbyAdapter`, or `GenericFormAdapter` by hostname and ATS markers. Each adapter marks detected controls with session-local selectors, classifies text, textarea, select, radio, checkbox, and file fields, and delegates facts to `AnswerResolver`. The resolver accepts only a confirmed profile, an explicitly verified selected CV, or exact approved reusable answers. It has deterministic mappings for name, contact details, location, URLs, education, latest work history, availability, relocation, authorization, and sponsorship. Missing answers are not guessed.

### Typed document identity

Migration 003 adds `documents.document_type`, `is_default_resume`, and `file_hash`, plus stable `applications.selected_resume_document_id` and assisted-run résumé snapshots. Legacy documents are classified conservatively: the supplied CV is `RESUME`, while `Personal Letter.pdf` is `PERSONAL_LETTER`. Legacy job references to non-résumé documents are cleared rather than copied into applications.

Preparation queries only verified `RESUME` rows. Selection uses a stable database ID; labels and upload order are never identity. The selected ID, original filename, type, verification state, and SHA-256 hash are written to the preparation audit. A deliberate résumé-change control validates the same facts before updating the application reference.

The assisted service reads only `applications.selected_resume_document_id`; it never falls back to `jobs.selected_document_id`, the first verified document, a PDF, a label, or upload order. It snapshots the selected résumé ID, filename, hash, type, and verification state before opening the form. `AnswerResolver` validates existence, exact ID equality, verification, allowed type, file existence, audited filename, and live hash. The adapter uploads bytes under the audited original filename and reads the DOM `File.name` back. Any failure returns `NEEDS_REVIEW` and leaves the input empty.

File fields are classified as `RESUME`, `COVER_LETTER`, or `OTHER`. A résumé field accepts only `RESUME`. A cover-letter field accepts only an explicitly selected `COVER_LETTER` or `PERSONAL_LETTER`. Unclassified file inputs are never populated.

Select and radio controls require exact normalized option equality. Checkboxes require a boolean. Files are verified by reading the uploaded DOM `File.name`. Every filled control is read back; mismatches, validation failures, required blanks, newly visible conditional fields, and sensitive unanswered questions are terminal review statuses. A full-page screenshot and structured per-field results are stored in `assisted_runs`, with a summarized immutable audit entry. Screenshot serving resolves paths beneath the configured screenshot directory.

Regardless of confidence, a completed assisted run sets both job and application to `NEEDS_REVIEW` and leaves the browser open. The code never invokes submit. Local fixtures cover all control types and conditional behavior, and their HTTP server counts submission attempts to assert zero. The public smoke script uses only fictional `.invalid` contact data and a fictional file, and always reports `submitted: false`.

Public ATS markup is unstable. Greenhouse and a current public Ashby form have been filled end to end with fictional data without submission. The originally reported Voxel Ashby URL now renders an explicit “Job not found” state and is classified as expired. Future inaccessible Ashby pages fail closed as assisted-manual rather than inheriting support from fixture results.

Profile and CV extraction are unverified until explicitly confirmed. Generated text cites confirmed profile and approved-answer sources in the audit log. Sensitive categories and unknown country authorization force review. The Swedish rule is country-specific and is never generalized.

SQLite and uploaded documents are plaintext on the local machine. File-system encryption (BitLocker) and a protected OS account are recommended. The app stores no passwords or browser cookies, rejects unsupported upload types and files over 5 MB, randomizes browser CSRF tokens, sanitizes imported HTML, prevents arbitrary file serving, and uses safe external links. Do not expose the server beyond localhost without authentication and TLS.
