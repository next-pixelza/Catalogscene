# MarketForge (Phase 1-4 core)
Run: `pip install -r requirements.txt`, copy `.env.example` to `.env` and fill in keys/model ids, then
`set -a; . ./.env; set +a; uvicorn app.main:app --port 8000` and open http://localhost:8000
Flow: register, add product + photos, Write listing (Claude), generate images (Gemini), Check, Approve, Export (zip).
Takealot rules live in `app/rules/takealot.json` and are marked unverified until replaced with official values.
Swap AI providers by adding a class in `app/main.py` and changing LLM_PROVIDER / IMAGE_PROVIDER.

## Added in v2
Image providers: `gemini` and `openai` (OpenAI GPT Image edits); pick per image in the UI or set the default in Admin.
Bulk: CSV/Excel plus a ZIP of photos named by SKU; runs in a background thread with a progress bar.
Marketplaces: rules files in `app/rules/` (takealot, makro, amazon, bobshop, shopify, woocommerce, ebay). All are unverified until filled from official documentation.
Admin: first registered account is the admin. Manage plans, credits, users, providers and models, jobs and usage.
Payments: plan assignment is manual in Admin; add a payment gateway where `admin_user` grants a plan.
Password reset: emails via SMTP if configured, otherwise the link prints in the server log.

## Payments (Yoco)
Set YOCO_SECRET_KEY, APP_URL (public https address) in .env. Log in as admin, set plan prices and the credit pack in Admin, then
POST /api/admin/yoco/register-webhook once (secret is shown once), put it in YOCO_WEBHOOK_SECRET and restart.
Yoco checkouts are one-off: a plan lasts 30 days and the customer buys again to renew. Docker: `docker build -t marketforge .`

## Desktop app (standalone)
`launcher.py` runs the server locally, opens your browser and shows a small control window; closing it stops the app.
Data (database, photos, `config.env` with API keys, `secret.key`) lives in your user folder: `%APPDATA%\MarketForge` (Windows), `~/Library/Application Support/MarketForge` (macOS), `~/.local/share/marketforge` (Linux).
API keys: register (first account is admin) > Admin > API keys. No `.env` needed.
Build: Windows `build.bat` (makes `release\MarketForge-Setup.exe`), macOS/Linux `./build.sh`, or push to GitHub and run the "Build installers" workflow to get all three.

## Hosting + phones (Android / iPhone / iPad)
1. Get a small VPS (Ubuntu) and a domain with an A record pointing at it. Copy this folder there and run `sh deploy/deploy.sh yourdomain.com` (Docker + automatic HTTPS; data persists in a Docker volume).
2. Open https://yourdomain.com on the phone. Android Chrome: menu > Install app. iPhone Safari: Share > Add to Home Screen.
3. Optional store apps: see `mobile/README.md`.
Mac app: run the GitHub "Build installers" workflow and download `MarketForge-macOS` (unsigned; right-click > Open the first time).
