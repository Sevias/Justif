# Justif — Project plan

> *"Envoie-moi tes justifs"*: what every accountant says to their clients.
> Justif turns photos of receipts and invoices into checked, categorized
> records that are ready for the accountant.

## 1. Product scope

**Users**
- **Owner / member**: freelancer or small-company staff. Captures documents, reviews them and fixes mistakes.
- **Accountant** (after the MVP): one login with access to many client organizations. Reviews documents and exports them.

**MVP user: one person (the founder), one organization.** The schema stays multi-tenant from day one (every row carries `organization_id`), but there are no invites, no accountant role and no organization switcher until after the MVP.

**MVP (v0.1)**
1. Ingestion: camera photo (mobile web), file upload (JPG, PNG, HEIC, PDF) and multi-page documents.
2. Extraction: supplier, supplier VAT number, date, invoice/ticket number, total incl. VAT, VAT breakdown (rate → base, amount), currency and payment method.
3. Categorization: document type (receipt, invoice, credit note, other) and expense account (Luxembourg PCN).
4. A confidence score for every field and every document.
5. Review UI: the image next to the fields, with low-confidence fields highlighted, one-click fixes and keyboard navigation.
6. Export, in two formats:
   - **Excel (XLSX)**: one row per document (or per VAT line), with links to the originals, plus a ZIP of the original files.
   - **Odoo**: a vendor-bill import file (CSV/XLSX matching Odoo's import template: partner, date, reference, account, tax, amounts), with the attachments in the ZIP. Pushing directly through Odoo's API comes later.

**Out of MVP (later)**: LLM fallback, accountant role and multiple users, bank reconciliation, dashboards, direct Odoo API sync, Belgium and France rule packs, native mobile app, email ingestion.

## 2. Guiding principles
- **No LLM in the main pipeline.** It uses OCR, rules and classic ML. The LLM VM (Qwen/Gemma) is an optional fallback for low-confidence documents only, and it is **not in the MVP**. When it arrives it is off by default and every field it produces is labelled as LLM output. Before then, those documents simply go to manual review.
- **Confidence comes from evidence, not guesses.** Combine OCR confidence, how certain the parser is, cross-field checks (base + VAT = total, valid VAT number, plausible date) and calibrated ML probabilities.
- **Learn from corrections.** Every manual edit is stored and used: supplier memory first, retraining second.
- **Originals are never changed.** Store an immutable original with its SHA-256 hash, keep a full audit trail and retain documents for 10 years, as Luxembourg law requires for accounting records.
- **Country rules are data, not code.** Charts of accounts, VAT rates and VAT-number formats live in per-country rule packs (LU, then BE, then FR).

## 3. Architecture

```
[React PWA] ──HTTPS──> [FastAPI API] ──> [PostgreSQL]
     │                      │
     │ upload               ├──> [SeaweedFS / S3]  originals, derived images
     │                      │
     │                      └──> [job queue] ──> [worker: pipeline]
     │                                               ├─ preprocessing (OpenCV)
     │                                               ├─ OCR (PaddleOCR, CPU)
     │                                               ├─ field extraction (rules + ML)
     │                                               ├─ categorization (ML + supplier memory)
     │                                               ├─ validation + confidence
     │                                               └─ (after MVP) LLM fallback → LLM VM
```

| Layer | Choice | Why |
|---|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2, Alembic, uv | The OCR/ML ecosystem is in Python, so the whole stack stays in one language |
| Queue | Procrastinate (Postgres-based) | No Redis to run; enough for this volume |
| DB | PostgreSQL 16 | JSONB for raw OCR output; row-level tenant isolation |
| Storage | SeaweedFS (S3 API) | Self-hosted, Apache 2.0 (MinIO stopped publishing free images in 2025); any S3 works later |
| OCR | PaddleOCR (PP-OCR, latin/fr models), with docTR as the comparison | Best CPU accuracy on photographed receipts; Tesseract is the baseline |
| Image prep | OpenCV: document edge detection, perspective fix, deskew, denoise, contrast | Photos are the main input |
| ML | scikit-learn, LightGBM | Fast, light, explainable, runs on CPU |
| Frontend | React, TypeScript, Vite, TanStack Query, PWA (camera capture) | One codebase for desktop and mobile now; native app later |
| Auth | Email + password (Argon2); HTTP-only cookie sessions, stored hashed in Postgres | One user to start; add invites, magic link and OIDC later |
| Deploy | Docker Compose deployed through **Coolify** on the `app` VM (Coolify's proxy handles TLS) | Matches the current infrastructure |

**Resource budget (dev VM: 6 vCPU, 7.7 GB RAM, no GPU)**: PaddleOCR on CPU should take about 1–3 s per receipt. Run one or two worker processes. This needs to be confirmed in phase 2.

## 4. Data model (core)

- `organization` (country, VAT number, chart of accounts, settings)
- `user`, `membership` (user ↔ organization, role: owner / member / accountant; only `owner` is used in the MVP)
- `document` (org, status, type, uploaded_by, source, sha256, created_at)
  - status: `uploaded → processing → needs_review → validated → exported` (plus `failed` and `duplicate`)
- `page` (document, index, original_key, processed_key, width, height)
- `ocr_result` (page, engine, version, raw JSONB: lines and words with bounding boxes and confidence)
- `extracted_field` (document, name, value, normalized_value, confidence, method [rule / ml / supplier_memory / llm / manual], bbox, page)
- `vat_line` (document, rate, base, amount, confidence)
- `supplier` (org-scoped plus shared global table: name, VAT number, aliases, default account, default VAT)
- `account` (chart of accounts per country: code, label, parent) and `org_account` overrides
- `correction` (field, old value, new value, user, timestamp): the audit trail and the training data
- `export_batch` (org, period, format, file_key, documents)

Every tenant table carries `organization_id`, and PostgreSQL row-level security policies enforce the separation.

## 5. Extraction pipeline in detail

1. **Normalize**: convert HEIC/PDF to images, fix EXIF rotation, compute the SHA-256 hash and detect duplicates (exact hash first, then perceptual hash).
2. **Preprocess**: find the receipt outline, warp it flat, deskew, run adaptive thresholding for OCR (keep a color copy for display) and score quality (blur, glare). Warn the user right away if the photo is poor ("photo floue, reprendre ?").
3. **OCR**: lines and words, each with a bounding box and confidence.
4. **Candidate generation** (rules):
   - Dates: French, English and German formats, plus numeric formats.
   - Amounts: comma or dot decimals and thousands separators, with nearby keywords (TOTAL, TTC, NET À PAYER, MONTANT, TVA, HTVA…).
   - VAT numbers: `LU\d{8}` with checksum, plus BE and FR formats for later. Validate against the EU VIES service, cached.
   - VAT rates: LU 17 / 14 / 8 / 3 %.
   - Invoice/ticket numbers, IBAN, payment method (CB, VISA, ESPÈCES, BANCONTACT, PAYCONIQ…).
5. **Candidate ranking**: rules choose the best candidate at first. Once enough corrected data exists, a LightGBM model ranks candidates using keyword distance, position on the page, font size (box height) and the OCR confidence.
6. **Supplier identification**: look up the VAT number first, then match the header lines against known suppliers with fuzzy matching (rapidfuzz). Supplier memory gives the default account and VAT treatment.
7. **Categorization**:
   - Document type: rules first, then a classifier.
   - Expense account: (a) supplier memory for this organization, (b) supplier global default, (c) a TF-IDF plus logistic-regression classifier on the OCR text. The probabilities are calibrated.
8. **Consistency checks**: Σ bases + Σ VAT = total (±0.02), VAT = base × rate, date not in the future and not more than 10 years old, VAT number valid, currency consistent.
9. **Confidence scoring**: each field's score combines OCR confidence, ranking margin and check results. A document is **auto-validated** only when every required field passes its threshold. Thresholds are tuned on the evaluation set so auto-validated documents have under 1 % errors. Everything else goes to review.
10. **LLM fallback (after the MVP)**: for documents that still fail checks, send the OCR text (and optionally the image to Qwen-VL) to the LLM VM. Its answer must pass the same checks before it counts, and it is labelled `method=llm`.

## 6. Evaluation first

Before tuning anything, build a **gold dataset** and an evaluation harness:
- Start with **50+ real documents** (receipts and invoices, mostly Luxembourg) and label them with a small labelling tool (it can reuse the review UI).
- 50 documents is enough to choose an OCR engine and tune the rules, but not to measure accuracy precisely (±7–10 points) or to train ML models. So:
  - Keep the auto-validation thresholds **conservative**: in the MVP, almost everything goes through a quick review.
  - **Grow the set from use**: every document you review and fix becomes labelled data, so the set grows by itself as you use the app.
  - **Stress-test with augmented copies**: rotate, blur, darken and crop the 50 photos to check how robust the preprocessing and OCR are.
  - Leave out ML ranking and the text classifier until there are a few hundred corrected documents. Until then, rules and supplier memory do the work.
- Measure per-field exact-match accuracy, VAT-breakdown accuracy, account top-1 / top-3 accuracy, the auto-validated rate and the error rate among auto-validated documents.
- Use the harness to compare OCR engines and preprocessing options, and run it in CI on a small subset.

## 7. Phased roadmap

| Phase | Content | Exit criterion |
|---|---|---|
| **0. Foundations** ✅ done 2026-12-08 (Coolify deploy pending) | Monorepo (`backend/`, `frontend/`, `pipeline/`, `infra/`), Docker Compose (Postgres, SeaweedFS, API, worker, web), CI (ruff, mypy, pytest, oxlint, vitest), migrations, single-user auth, one organization; a first Coolify deployment | `docker compose up` gives a login page and an empty inbox |
| **1. Ingestion** 🟡 2026-12-08: photo/file upload, camera capture, thumbnails, exact-hash dedup done; PDF and multi-page pending | Upload and camera capture (PWA), multi-page documents, storage, thumbnails, deduplication, document list with statuses | A phone photo shows up in the inbox in under 3 s |
| **2. OCR + eval harness** 🟡 2026-12-08: RapidOCR PP-OCRv6 chosen (~1–2 s/photo CPU), `scripts/evaluate.py`; no formal engine benchmark | Preprocessing, PaddleOCR vs docTR vs Tesseract benchmark, gold dataset and labelling tool | OCR engine chosen with figures to back it; CPU timing known |
| **3. Field extraction** 🟡 2026-12-08 v1: total 98 % dev / 94 % test, date 98 / 75, VAT lines 100 / 94, no error above confidence 0.85; supplier name weak until supplier memory fills; VIES pending | LU rules, candidate ranking, VIES check, consistency checks, confidence v1 | ≥ 90 % accuracy on total and date; ≥ 80 % on supplier |
| **4. Review UI** 🟡 2026-12-08 v1: image + highlight, confidence pills, editable fields and VAT lines, corrections recorded, supplier memory; queue and shortcuts pending | Image next to fields, bounding-box highlights, low-confidence-first queue, keyboard shortcuts, edits recorded as corrections | A typical receipt is reviewed in under 10 s |
| **5. Categorization** (~1–2 wk) | LU PCN rule pack, supplier memory, text classifier, calibration, retraining job | ≥ 85 % top-1 accuracy on known suppliers |
| **6. Export** (~1 wk) | Period close, Excel export, Odoo vendor-bill import file, ZIP of originals | One month of documents exported in Excel and imported cleanly into a test Odoo instance |
| **MVP release** | Production deploy through Coolify, backups (Postgres dump plus storage volume copy, to a second location), monitoring | You use it for one full month of your own bookkeeping |

**After the MVP**
- **Bank reconciliation**: import CAMT.053 and CSV statements (Luxembourg banks support CAMT), match on amount, date window and supplier, and suggest matches.
- **Dashboards**: spending by account, VAT recoverable per period, missing receipts.
- **LLM fallback** on the LLM VM, for documents that fail the checks.
- **Accountant role** and multiple users per organization.
- **Direct Odoo sync**: push vendor bills and attachments through Odoo's XML-RPC/JSON-RPC API.
- **Rule packs**: Belgium (PCMN, VAT 21/12/6 %, BE number checksum), then France (PCG, 20/10/5.5/2.1 %, FR key).
- **Native mobile**: React Native/Expo if the PWA's camera quality falls short; offline capture queue.
- **Learned layout model** for invoices once enough data exists (check model licenses: LayoutLMv3 is non-commercial).

## 8. Compliance and security
- GDPR: EU hosting, data processing agreement with clients, account and data deletion, minimal data collection.
- 10-year retention of originals; immutable storage with hashes.
- Encryption at rest (encrypted disks, S3 server-side encryption); TLS everywhere.
- Strict tenant isolation (row-level security plus tests that check it).
- Audit log of every change and export.

## 9. Decisions (2026-12-08)
1. **Dataset**: 50+ real documents to start; grow the set from reviewed documents.
2. **Export**: Excel and Odoo.
3. **Hosting**: the `app` VM (specs similar to the dev VM), which runs Coolify and is reachable through Tailscale only. No domain yet.
4. **Users**: a single user (the founder) at first.
5. **LLM fallback**: not in the MVP.

## 10. Hosting: `app` VM on Tailscale, no domain
- The `app` VM has specs similar to the dev VM (6 vCPU, ~8 GB RAM, no GPU) and runs Coolify. It's reachable **only through Tailscale** for now.
- **Memory budget**: Coolify about 1–1.5 GB, PostgreSQL about 0.5 GB, SeaweedFS about 0.3 GB, API about 0.3 GB, OCR worker about 1–1.5 GB each. Start with **one OCR worker** (two at most). One user's volume is far below that capacity.
- **HTTPS without a domain**: turn on MagicDNS and HTTPS certificates in the Tailscale admin console. The app is then served at `https://app.<tailnet>.ts.net` with a valid certificate (from `tailscale cert`), loaded into Coolify's proxy as a custom certificate. Certificates last 90 days, so a small scheduled job renews them.
  - Fallback if that's awkward with Coolify's proxy: plain HTTP over Tailscale. The traffic is already encrypted by WireGuard, and camera upload still works. Only installing the app on the home screen needs HTTPS.
- Your phone needs the Tailscale app connected to use Justif.
- Keep the app's URL configurable (`PUBLIC_URL`), so switching to a real domain later is just a config change. Buy a domain before anyone other than you uses the app.

## 11. Open questions
1. Do you have an Odoo instance (version? Community or Enterprise? online or self-hosted?) to test the import against? *(you're checking)*
2. Can you share the Excel layout your accountant uses today, or should we propose one? *(you're checking)*
