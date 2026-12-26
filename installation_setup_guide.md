# CommerceStack — Installation & Run Guide

## 1. Prerequisites
- Python **3.10+**
- `pip` and `venv`
- Optional: a [Stripe](https://dashboard.stripe.com/test/apikeys) test secret key (`sk_test_...`)

## 2. Project Layout
```text
commercestack/
├── app.py
├── consumer.html
├── tracking.html
├── admin.html
├── index.html
└── INSTALL.md
```

## 3. Create Virtual Environment & Install Dependencies
```bash
python -m venv .venv

# macOS / Linux
source .venv/bin/activate

# Windows (PowerShell)
.venv\Scripts\Activate.ps1

pip install --upgrade pip
pip install fastapi uvicorn sqlalchemy pydantic stripe python-multipart
```

## 4. Environment Variables (Optional)
```bash
# macOS / Linux
export STRIPE_SECRET_KEY="sk_test_your_key_here"
export JWT_SECRET="replace-with-a-long-random-secret"

# Windows (PowerShell)
$env:STRIPE_SECRET_KEY="sk_test_your_key_here"
$env:JWT_SECRET="replace-with-a-long-random-secret"
```
If `STRIPE_SECRET_KEY` is omitted, `app.py` automatically uses simulated local `pi_sim_...` PaymentIntents so you can test checkout end-to-end.

## 5. Start the FastAPI Server
```bash
uvicorn app:app --reload --host 127.0.0.1 --port 8000
```

## 6. Open the App & API Docs
- **Consumer Storefront:** `http://127.0.0.1:8000/consumer.html`
- **Shipment Tracking:** `http://127.0.0.1:8000/tracking.html`
- **Admin Portal:** `http://127.0.0.1:8000/admin.html`
- **Swagger / OpenAPI Docs:** `http://127.0.0.1:8000/docs`

## 7. Demo Accounts (Seeded on Startup)
- **Admin:** `admin@commercestack.dev` / `admin123`
- **Consumer:** `alex@example.com` / `consumer123`

## 8. Database Reset Note
Because `app.py` uses `Base.metadata.create_all(...)` without Alembic migrations, if you already have an older `commerce.db` file from an earlier version, stop `uvicorn` and remove `commerce.db` before restarting so the new `users` and `orders` columns are created cleanly:
```bash
rm -f commerce.db
uvicorn app:app --reload --port 8000
```