# Parvouch Subscription & Production Launch Checklist

The portal supports verified email/password accounts, Google sign-in, SAML 2.0 Enterprise SSO, private per-tenant jobs and reports, monthly plan limits, multi-currency billing (**Stripe** for USD/EUR/GBP and **Razorpay** for INR), and scoped VaaS API keys.

| Plan | Key | USD / mo | INR / mo | Valuations / mo |
| --- | --- | ---: | ---: | ---: |
| Free | `free` | \$0 | ₹0 | 1 |
| Pro | `pro` | \$59 | ₹4,999 | 15 |
| Firm | `business` | \$179 | ₹14,999 | 60 |
| Enterprise | `enterprise` | \$479 | ₹39,999 | 300 |

Limits and prices can be configured via environment variables. One live-company analysis or uploaded-file pack consumes one successful monthly valuation; failed jobs do not consume quota.

## Required Railway Setup

Do not accept public customer files or payments until these steps are complete:

1. **Storage & Database:**
   - Provision **Railway PostgreSQL** (`DATABASE_URL`) for multi-user production, and attach a persistent volume at `/data` with `MARKETLENS_DATA_DIR=/data` (required for SQLite fallback and temporary job workspaces).
   - Keep `WEB_CONCURRENCY=1` (single replica) if using SQLite/local disk without Redis + S3/R2.
2. **Core Security Secrets:**
   - Set `APP_ENV=production`, `PUBLIC_APP_URL=https://<your-domain>`, and `ALLOWED_HOSTS=<your-domain>`.
   - Set a strong `SESSION_SECRET` and a valid Fernet `TOKEN_ENCRYPTION_KEY` in Railway's secret-variable UI (a startup warning is logged in production if `TOKEN_ENCRYPTION_KEY` is omitted).
3. **Redis & Celery (Optional Horizontal Scale):**
   - Provision **Railway Redis** (`REDIS_URL`) to enable distributed API rate limiting across workers and Celery background queues (`valuation_heavy`, `scraper_daily`) when `USE_CELERY_WORKERS=1`.
4. **Transactional Email & Google OAuth:**
   - Configure `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, and SMTP credentials.
   - Configure Google OAuth redirect URI: `https://<your-domain>/api/v1/auth/google/callback` (`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`).
5. **Billing (Stripe & Razorpay):**
   - In Stripe, create a monthly price for each plan in `USD`, `EUR` and `GBP`, with the amounts in `src/portal/plans.py`. Set `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` and one `STRIPE_PRICE_ID_<PLAN>_<CURRENCY>` per price (`PRO`, `BUSINESS`, `ENTERPRISE`).
   - In Stripe, register the webhook `https://<your-domain>/api/v1/billing/stripe/webhook` with the events `checkout.session.completed`, `customer.subscription.updated`, `customer.subscription.deleted`, `invoice.payment_succeeded` and `invoice.payment_failed`. Without them the site does not learn of payments and renewals.
   - The site asks Stripe for the price before each checkout and plan change. If the amount, currency or billing period is not the one it shows, it refuses and writes both to the log.
   - In Razorpay, create monthly INR plans (`₹4,999` Pro, `₹14,999` Firm, `₹39,999` Enterprise), set `RAZORPAY_PLAN_ID_PRO` / `RAZORPAY_PLAN_ID_BUSINESS` / `RAZORPAY_PLAN_ID_ENTERPRISE`, and register `https://<your-domain>/api/v1/billing/webhook` with the events `subscription.activated`, `charged`, `pending`, `halted`, `cancelled`, `completed`, `paused` and `resumed`.
   - The site's pages sell in rupees only, so customers pay through Razorpay. A plan's payment button stays off until `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` and the plan's own `RAZORPAY_PLAN_ID_<PLAN>` are all set (`src/portal/payment_setup.py`). `/api/v1/billing/plans` lists the currencies each plan can be paid in.
   - After a failed renewal the customer keeps the plan for 4 days (`PAYMENT_GRACE_DAYS` in `src/portal/plans.py`), counted from the first failed charge. The account page names the day. Where email is set up, the site also writes to the customer once when the payment fails, once when the plan stops, and once in the last three days of a free trial (`src/workers/revenue_ops.py`, run every hour). Replies go to `PUBLIC_SUPPORT_EMAIL`, or to the address the site sends from if that is not set. While Pro cannot be paid online, the trial email asks for a reply instead of a payment.
6. **Legal & Compliance:**
   - Set `PUBLIC_LEGAL_NAME` and `PUBLIC_SUPPORT_EMAIL`, and review `/terms` and `/privacy` for your operator identity, governing law, tax/GST, and privacy disclosures.
   - Set `PUBLIC_PHONE` and `PUBLIC_ADDRESS` as well. `/contact` shows the details that are set. Razorpay reviews the website before it gives live keys and asks for links to `/about`, `/contact`, `/pricing`, `/terms`, `/privacy` and `/refunds`.
   - `/refunds` repeats the refund rule of `/terms`. Both are in `src/portal/text_pages.py`; change them together.
7. **Pilot & Quote Requests:**
   - Every "Book a pilot" and "Talk to us" request is saved in the `enquiries` table and emailed to `PUBLIC_SUPPORT_EMAIL`, or to the address the site sends from if that is not set. Replying to the email writes to the firm.
   - `emailed_at` stays empty until the email has gone out. A busy Brevo is asked three times within a few seconds, and `_hourly_chores()` tries the rest again every hour.
   - A request switches nothing on. The firm gets its 14 days by creating an account.

## Customer Data Retention & Disclaimers

- Uploads are limited to `25 MB` by default (`MAX_UPLOAD_BYTES`) and isolated under `DATA_DIR/accounts/<user_id>/jobs/<job_id>`.
- Job workspaces on disk are automatically purged after **24 hours** (`JOB_RETENTION_HOURS=24`) by `_hourly_chores()`, while SHA-256 certificate records remain verifiable in the database.
- Parvouch is an informational modeling tool, not investment, legal, tax, or accounting advice. Customers must independently review source data and assumptions.
