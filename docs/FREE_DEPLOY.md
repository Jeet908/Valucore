# Free domain and hosting for Parvouch ($0)

Replace `<your-domain>` below with the name you register. The app is on Render at `valucore.onrender.com`, the address from its former name, ValuCore.

```
visitor → <your-domain> (free domain, DigitalPlat)
        → Cloudflare free (DNS, HTTPS, CDN, WAF, DDoS protection)
        → Render free web service (the Python app)
        → Neon free Postgres (user accounts and billing records)
GitHub Actions free cron → pings /api/v1/health every 10 min (no cold starts)
```

## Why not AWS, and what Cloudflare can and can't do
- **AWS:** new accounts get up to $200 in credits on the Free plan. The account then closes after 6 months, or sooner if the credits run out. After that the app either stops or starts billing. That is a time-limited trial, not free hosting.
- **Cloudflare Workers can't run this app.** The free plan allows 10 ms of CPU time per request and 128 MB of memory. A DCF/LBO/Monte Carlo run with pandas, openpyxl and reportlab needs seconds of CPU.
- **Cloudflare can't give you a domain.** It sells domains at cost and has no free ones.
- **Cloudflare is still used here**, for what its free plan does well: DNS, HTTPS, caching, the firewall and DDoS protection in front of the app.

## Free domain: DigitalPlat FreeDomain
- DigitalPlat is the largest free-domain project on GitHub, with about 210k stars and more than 500k domains registered (github.com/DigitalPlatDev/FreeDomain).
- Available endings: `.dpdns.org`, `.us.kg`, `.qzz.io`, `.xx.kg` and `.qd.je`.
- It lets you set custom nameservers, which is what lets Cloudflare manage the domain.
- Fallback if it's down: a name ending in `.is-a.dev`, from github.com/is-a-dev/register (12k stars). You claim it by opening a pull request with a small JSON file.

## Steps (you do these in the browser; Claude can't create accounts or enter secrets for you)
1. **Neon** (neon.tech): create a project (any name) and copy the connection string, which ends in `?sslmode=require`.
2. **Encryption key:** generate one locally:
   ```powershell
   py -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```
3. **Render:** sign up with GitHub, then New → Blueprint → `automated-financial-engine`.
   - Paste `DATABASE_URL`, `TOKEN_ENCRYPTION_KEY` and an `ADMIN_API_TOKEN` (any long random string).
   - Deploy, then check that `https://valucore.onrender.com/api/v1/health` returns 200.
4. **Free domain:** register `<your-domain>`, for example a name ending in `.dpdns.org`, at dash.domain.digitalplat.org.
5. **Cloudflare (free plan):**
   - Choose Add a site → `<your-domain>`.
   - Copy the two Cloudflare nameservers into the DigitalPlat dashboard.
6. **Connect the domain:**
   - In Cloudflare DNS, add a CNAME record: name `@`, target `valucore.onrender.com`, proxied.
   - In Render, under Settings → Custom Domains, add `<your-domain>`.
   - In Cloudflare, set SSL/TLS to **Full (strict)**.
7. **Switch the app to the domain** in Render's environment settings:
   - `PUBLIC_APP_URL=https://<your-domain>`
   - `ALLOWED_HOSTS=<your-domain>,valucore.onrender.com`
   - `TRUST_CLOUDFLARE=1`

   Canonical links, CORS, SEO tags, email links and SAML URLs all follow automatically.

   **Forward the old address (optional).** Once the new address works, add `OLD_APP_HOSTS=valucore.onrender.com`. Pages opened at the old address then forward to the same page at `PUBLIC_APP_URL`, so links in reports and emails already sent keep working. API calls and payment notifications are not forwarded; they keep working at the old address.

7a. **Lock the origin to Cloudflare.** Without this, anyone who finds `valucore.onrender.com` can skip Cloudflare and send a forged `CF-Connecting-IP`, which `TRUST_CLOUDFLARE=1` would believe.
   - Make a long random value yourself (for example `py -c "import secrets; print(secrets.token_urlsafe(48))"`). Keep it out of the repository.
   - In Cloudflare, go to Rules → Transform Rules → Modify Request Header, create a rule for all incoming requests, and **Set static** header `X-Origin-Auth` to that value.
   - In Render, add the environment variable `ORIGIN_AUTH_SECRET` with the same value, then redeploy.
   - Check: `https://<your-domain>` still loads, and `https://valucore.onrender.com` now answers 404 (or forwards pages, if `OLD_APP_HOSTS` names it). Render's health check (`/api/v1/health`) is exempt, so deploys keep working.
   - To change the value, update Cloudflare first, then Render. To turn the lock off, delete `ORIGIN_AUTH_SECRET`.
8. **Keep it warm:** in GitHub, go to Settings → Secrets and variables → Actions → Variables and add `PUBLIC_APP_URL=https://<your-domain>`. The `keep-warm` workflow then pings it every 10 minutes. One free service gets 750 hours a month, which covers running 24/7.

## Limits to know
- Free instances have no persistent disk, so generated files are lost on restart. Customer records are safe in Neon.
- Free instances have 512 MB of RAM, so the blueprint runs one worker.
- Free domains are sometimes blocked by corporate email filters. Buy a `.com` after the first revenue: changing `PUBLIC_APP_URL` is the only code-side change.
- Keep the Railway service until the new domain is healthy, then delete it.
