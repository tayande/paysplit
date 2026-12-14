# PaySplit

PaySplit splits a salary automatically. Each user gets a dedicated salary account (a virtual bank account). When their salary arrives, PaySplit pays it out by the rules they set: into savings **Wallets** inside PaySplit, and to **Beneficiaries** at any Nigerian bank. Staff get an admin area for users, salary payments, alerts and the audit log.

Built as a full-stack Django app for the Talent Nation Full Stack assessment.

- **Live site:** https://paysplit-fv4p.onrender.com 
- **Staff area:** https://paysplit-fv4p.onrender.com/staff/login/
- **Demo video:** [Watch the 3–5 minute walkthrough](https://docs.google.com/videos/d/1eztxARB7I2lbEIH0aAvnZXBp8tsUA3lZPiObZ5DhkVM/play?usp=sharing)
- **API documentation (OpenAPI):** https://paysplit-fv4p.onrender.com/api/docs/
- Everything runs in **sandbox / test mode**: no real money moves.

## Contents

1. [What it does](#what-it-does)
2. [Run it locally](#run-it-locally)
3. [Configuration](#configuration)
4. [Tests](#tests)
5. [Architecture](#architecture)
6. [How the money logic stays correct](#how-the-money-logic-stays-correct)
7. [Security and privacy](#security-and-privacy)
8. [Observability and operations](#observability-and-operations)
9. [Deployment](#deployment)
10. [API documentation](#api-documentation)
11. [Tool choices and why](#tool-choices-and-why)
12. [Sandbox limits and trade-offs](#sandbox-limits-and-trade-offs)

## What it does

**For customers**
- **Sign up and verify email**, then complete a short profile (country, phone, expected salary and payday).
- **Identity verification (KYC)** with Dojah: BVN or NIN check, then a selfie for liveness and face match. Money features stay locked until KYC is approved.
- **Salary account:** a dedicated HePaid virtual account number, opened once KYC is approved, that the employer pays the salary into.
- **Wallets:** savings pots inside PaySplit (savings, rent, travel and more) with optional targets. Money can be moved back to the salary account. An empty wallet can be removed while its history is kept.
- **Beneficiaries:** bank accounts that receive payouts. The account name is checked with the bank before saving.
- **Split rules:** a fixed amount or a percentage of the salary, sent to one wallet or beneficiary, with a priority. Rules are saved as drafts or activated after a review step.
- **Automatic split:** when a salary arrives, the rules run in priority order. A rule that does not fit in what is left is skipped, never part-paid. **Run Now** starts a split by hand.
- **Transactions:** every movement, with filters (status, direction, date, type, wallet or beneficiary), a receipt for each one, and **CSV and PDF statements**.
- **Notifications:** in-app and email, for verification results, completed or partial splits, failed payouts, insufficient funds, upcoming splits, new sign-ins and password changes, plus a monthly summary. Users choose which optional emails they get.
- **Profile and settings:** a profile photo (optional), personal details, salary details, notification preferences, password change, **data export (JSON)** and account closing.

**For staff**
- Overview totals, success metrics, users and their details (with KYC status), salary transactions, a sandbox "pay salary" tool, reconciliation alerts ("Needs Attention") and the audit log.

## Run it locally

You need Python 3.13 or newer and Git.

```bash
git clone https://github.com/tayande/paysplit.git
cd paysplit
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                  # then fill in the values, see Configuration
python manage.py migrate
python manage.py createcachetable
python manage.py createsuperuser      # your staff account
python manage.py runserver
```

Open http://127.0.0.1:8000 for the customer site and http://127.0.0.1:8000/staff/login/ for the staff area.

Without any keys, the site still starts. Emails print in the terminal and the database is a local SQLite file. Salary accounts, KYC and payouts need the HePaid and Dojah sandbox keys.

**Trying the money flow locally:**
1. Sign up and verify your email (the link prints in the terminal).
2. Complete KYC with the Dojah sandbox test numbers: BVN `22222222222` or NIN `70123456789`. No real personal data is needed.
3. Your salary account opens. Add wallets and beneficiaries, then create and activate split rules.
4. Sign in to the staff area, open the user and use **Pay salary** to send a sandbox test salary. The split runs straight away.

## Configuration

All settings come from environment variables: a `.env` file locally, the **Environment** tab on Render. `.env.example` lists every name. Secrets are never in the code or the repository.

| Variable | What it is |
|---|---|
| `DJANGO_SECRET_KEY` | Django's signing key (required) |
| `DJANGO_DEBUG` | `True` locally, `False` in production |
| `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS` | Extra host names (Render's own name is added automatically) |
| `DATABASE_URL` | PostgreSQL address (Neon in production); empty means local SQLite |
| `SITE_URL` | The site's address, used for links in emails |
| `HEPAID_SECRET_KEY`, `HEPAID_BASE_URL` | Payment gateway; a `hp_test_` key turns on sandbox mode |
| `HEPAID_WEBHOOK_SECRET` | Verifies HePaid webhooks (see [Sandbox limits](#sandbox-limits-and-trade-offs)) |
| `DOJAH_APP_ID`, `DOJAH_SECRET_KEY`, `DOJAH_BASE_URL` | KYC provider (sandbox) |
| `EMAIL_BACKEND` | Email backend; leave empty locally to print emails in the terminal, or set to `config.email_backend.BrevoEmailBackend` on Render |
| `BREVO_API_KEY` | Brevo API key used by the HTTPS email backend; keep it secret |
| `DEFAULT_FROM_EMAIL` | Sender address shown on emails; on Render, use an address verified in Brevo |
| `JOBS_SECRET` | Shared secret for the hourly jobs endpoint |
| `CLOUDINARY_URL` | Profile photo storage (`cloudinary://<key>:<secret>@<cloud name>`); empty switches photo uploads off |
| `SENTRY_DSN`, `SENTRY_ENVIRONMENT` | Error tracking (optional locally) |
| `LOG_LEVEL` | Logging level, default `INFO` |

## Tests

```bash
python manage.py test
```

There are over 300 tests. They cover:
- the ledger;
- the split engine (priority order, full-or-skip, percentage rounding, never splitting twice);
- payouts and retries;
- reconciliation and alerts;
- KYC;
- notifications and emails;
- receipts, CSV and PDF statements;
- staff access and the audit log;
- rate limits, profile and data export, and wallet removal.

GitHub Actions runs the whole suite and checks for missing migrations on every pull request (`.github/workflows/tests.yml`). The tests use fake payment and KYC providers, so they never call a real sandbox.

## Architecture

PaySplit is one Django project, a "modular monolith". Server-rendered templates come with a little plain JavaScript. Each area of the product is its own Django app:

| App | Responsibility |
|---|---|
| `accounts` | Sign-up, email verification, sign-in, password reset, profile setup |
| `kyc` | Identity verification through a `VerificationProvider` (Dojah) |
| `payments` | Salary accounts and salary credits through a `PaymentProvider` (HePaid); webhook endpoint |
| `ledger` | Double-entry ledger: accounts, transactions, entries; balances |
| `destinations` | Wallets and Beneficiaries, moving money back from a wallet |
| `splits` | Split rules, the split engine, payouts, split history |
| `transactions` | Transaction list, filters, receipts, CSV and PDF statements |
| `notifications` | In-app notifications, emails, preferences, the hourly jobs |
| `reconciliation` | Checks against the provider and the ledger; alerts for staff |
| `dashboard`, `profiles` | Customer dashboard; profile, settings, data export, closing an account |
| `staff` | The staff admin area |
| `audit` | Audit log of sensitive actions |
| `health` | `/health/` check for Render and uptime monitors |
| `config` | Settings, URLs, logging, Sentry, rate limiting, error pages |

**Providers are behind interfaces (ports and adapters).** The rest of the code never talks to HePaid or Dojah directly. It calls a small interface:
- `payments/provider.py`: open an account, list credits, send and check transfers, read webhooks.
- `kyc/provider.py`: check an ID number, check a selfie.

`payments/hepaid.py` and `kyc/dojah.py` implement those interfaces. The tests swap in fakes, and another gateway could be added without touching the split engine.

**How a salary flows through the system:**

```
Employer pays the salary account (HePaid)
        │  found by the hourly reconciliation, "Check for new payments", or a webhook
        ▼
record_credit: ledger  External → Salary account   (once per provider credit id)
        ▼
split_salary: rules in priority order (one SplitExecution per salary, never two)
   ├─ Wallet rule       → ledger  Salary → Wallet               (instant)
   └─ Beneficiary rule  → ledger  Salary → Payouts in transit
                          → HePaid transfer with a fixed reference
                          → success: In transit → External
                          → failure: money returned to the Salary account
        ▼
Notifications, receipts, emails, audit log
```

**Scheduled work:** GitHub Actions calls `POST /notifications/jobs/run/` every hour (`.github/workflows/scheduled-jobs.yml`), authenticated with `JOBS_SECRET`. That one endpoint:
1. reconciles every salary account with HePaid;
2. checks payouts still waiting for the bank;
3. runs the reconciliation checks;
4. sends upcoming-split reminders and monthly summaries.

Every step is safe to repeat.

## How the money logic stays correct

- **Whole kobo only.** Every amount is an integer number of kobo. Floats are never used, and percentages round down to whole kobo.
- **Double-entry ledger.** Every money movement is one ledger transaction whose entries add up to zero. Balances are always worked out from the entries, never stored separately. A reconciliation check confirms the whole ledger balances.
- **Idempotent by design, guarded by unique references:**
  - Each salary credit is recorded once (`SAL-<provider id>`).
  - Each salary is split once (`SplitExecution` is one-to-one with the salary credit).
  - Each payout has a fixed reference (`SPL-<run>-<rule>`). Before sending, PaySplit asks HePaid whether that transfer already exists, so a retry can never pay a beneficiary twice.
  - Moving money back from a wallet uses a reference created before the confirm step, so a double click moves the money once.
- **Full-or-skip.** A rule is paid in full or skipped with the reason "Skipped — Insufficient Funds: requested X, only Y available", and later smaller rules still run.
- **Failed payouts come back.** The money waits in a "payouts in transit" account until HePaid confirms. If the transfer fails, it returns to the salary account and the user is told why.

## Security and privacy

- **Authentication:** Django's password hashing and validators. The password rules are shown on sign-up. Email verification is required, and so is KYC before any money feature.
- **Authorisation:** every query is scoped to the signed-in user, so another user's ids give 404. Staff and customers are kept apart: staff accounts cannot use customer pages, and customers cannot open the staff area.
- **Abuse protection:** sign-in is locked for a while after repeated failed attempts, and sign-up, password reset, KYC checks and account-name lookups are rate limited (shared database cache).
- **Secrets** live only in environment variables, never in the repository or the browser.
- **Personal data:** ID numbers and account numbers are masked on screen and in logs. Logs mask emails, tokens and keys. Sentry is set not to collect personal data.
- **Audit log** of sign-ins, verification, rule changes, payouts, staff actions, password changes, data exports and account closing.
- **Security alerts** by email for new sign-ins and password changes.
- **Data export:** users can download their data as JSON. Closing an account is blocked while money remains.
- **Webhooks:** the HePaid webhook is accepted only with a valid signature, and is safe to receive twice.
- **CSV injection:** spreadsheet cells that could run as formulas are neutralised.

## Observability and operations

- **Structured JSON logs** (one line per event) with a request id on every line and in the `X-Request-ID` response header. Error pages show the request id, so a problem can be traced.
- **Sentry** for error tracking: `python manage.py sentry_test` sends a test event.
- **`/health/`** checks the database. Render uses it as the health check path.
- **Reconciliation alerts:** payouts waiting too long, or a ledger that does not balance, raise an alert. Staff see it on the "Needs Attention" page and on the bell in the staff top bar.

## Deployment

- **Render** (free web service) runs `build.sh` on every deploy: install, `collectstatic`, `migrate`, `createcachetable`. Then Gunicorn serves the app. WhiteNoise serves the static files.
- **Neon** provides the PostgreSQL database (`DATABASE_URL`).
- **Environment variables** are set in Render's Environment tab. Health check path: `/health/`.
- **GitHub repository secrets** `PAYSPLIT_URL` and `JOBS_SECRET` let the hourly workflow reach the site.
- `main` is protected. Every change arrives through a pull request that closes its issue, with the test workflow passing.

## API documentation

PaySplit's screens are server-rendered pages. Its machine-readable endpoints are described in an
**OpenAPI 3.1** document, [`docs/openapi.yaml`](docs/openapi.yaml):

- **Downloads:** CSV and PDF statements, PDF receipts, and the JSON data export.
- **Account-name lookup:** used by the Add beneficiary form.
- **Integrations:** the HePaid webhook, the hourly scheduled-jobs endpoint and the health check.

For each endpoint the document gives its authentication, parameters, responses and errors.

The app serves the document as-is at `/api/openapi.yaml`, for tools such as Postman. It also shows it as a readable page at `/api/docs/` (Swagger UI, read-only). A test checks that every path in the document exists in the app.

## Tool choices and why

| Area | Choice | Why |
|---|---|---|
| Language and framework | **Python 3.13, Django 6** | Batteries included: authentication, password hashing, CSRF protection, forms and validation, the ORM with transactions and row locks, migrations, admin and a test runner. For a one-week build where money correctness and security matter most, that leaves time for the hard parts instead of plumbing. |
| Frontend | **Django templates, plain CSS and a little JavaScript** | One codebase and one deploy. Pages work without a build step and load fast, and server-side forms keep validation in one place. Accessibility (WCAG 2.2 AA) was checked with axe. |
| Payments | **HePaid sandbox** | The gateway named in the assessment brief. It provides virtual accounts for salaries, transfers to Nigerian banks, account-name lookup and transaction history. |
| Identity verification | **Dojah sandbox** | Nigerian KYC (BVN and NIN lookup, plus selfie liveness and face match), with test numbers so no real personal data is used. |
| Database | **PostgreSQL on Neon** (SQLite locally) | A real relational database with transactions and unique constraints, which the ledger and the idempotency rules depend on. Neon's free tier suits a demo and runs separately from the web host. |
| Hosting | **Render** (free plan) | Deploys straight from GitHub, with HTTPS, environment variables and a health check. |
| Scheduled jobs | **GitHub Actions** (hourly) | Render's free plan has no cron jobs or background workers. One authenticated endpoint called hourly keeps reconciliation and reminders running at no cost. |
| Email | **Brevo** (transactional email API) | Emails use Brevo's HTTPS API, so Render's free service does not need SMTP access. |
| Error tracking | **Sentry** (free tier) | Error alerts with stack traces, set to collect no personal data. |
| Profile photos | **Cloudinary** (free tier) | Render's free disk is wiped on every deploy, so uploads cannot be kept on the server. Cloudinary stores each photo already cropped to a square around the face and serves it resized. PaySplit checks the file is a real image before sending it, and gives each photo a random id. |
| PDFs | **ReportLab** | Pure Python, so it needs no system libraries on Render. Receipts and statements are built on the server from the same data as the web pages. |
| Static files | **WhiteNoise** | Serves CSS, JavaScript and images from the app itself, with no separate file host. |
| Tests and CI | **Django's test runner, GitHub Actions** | Tests run on every pull request, using fake providers so they are fast and never depend on a sandbox being up. |

## Sandbox limits and trade-offs

- **Email on Render's free plan:** Render blocks outbound SMTP traffic on ports 25, 465 and 587. PaySplit sends email through Brevo's HTTPS API on port 443 instead. Set `EMAIL_BACKEND=config.email_backend.BrevoEmailBackend`, `BREVO_API_KEY` and a Brevo-verified `DEFAULT_FROM_EMAIL` in Render's Environment tab. Locally, leave `EMAIL_BACKEND` empty to print emails in the terminal. See [Render's SMTP guidance](https://render.com/articles/can-i-send-email-over-smtp-from-render).
- **No test way to pay into a salary account.** HePaid's sandbox cannot simulate an employer paying a virtual account. Staff therefore have a **Pay salary** tool. It records a clearly labelled sandbox salary, only works with test keys, and is refused with live keys. Sandbox payments are shown separately in the staff totals, so they are never mistaken for real salaries.
- **Webhooks are built but not registered.** The HePaid webhook endpoint (`/payments/webhooks/hepaid/`) verifies signatures and is idempotent. However, webhook URLs can only be registered in HePaid's console by the account owner. PaySplit therefore does not depend on webhooks: it reconciles by asking HePaid directly, every hour, and whenever the user clicks **Check for new payments** (salary account page) or **Check payouts** (split run page).
- **One virtual account per email in the sandbox.** Each test customer needs a different email address.
- **Render's free plan sleeps** after inactivity, so the first request can be slow. The hourly job allows for that.
- **Transfer fees:** HePaid's transfer reply does not report a fee, so beneficiary payout receipts show no fee line. Fees on salary payments are recorded when HePaid reports them.
- **Not measured yet:** user retention and support contact rate need months of usage data or a support channel. The staff Success Metrics table says so instead of showing a made-up number.
