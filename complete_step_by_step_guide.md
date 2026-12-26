# CommerceStack — Complete Step-by-Step Guide

This guide walks you through setting up, running, testing, and extending **CommerceStack**—a selling platform with a Python FastAPI + SQLAlchemy + Stripe backend, a carrier tracking generator (`UPS Ground`, `DHL Express`, `FedEx Priority`), and separated HTML views (`consumer.html`, `tracking.html`, `admin.html`, plus `index.html` and `preview.html`).

---

## Step 1: Verify Your Project Structure

Place all files in a single project folder (for example, `commercestack/`):

```text
commercestack/
├── app.py                  # FastAPI backend, SQLAlchemy models, auth, Stripe & routes
├── carrier_tracking.py     # Carrier-formatted tracking generator & tracking URL builder
├── consumer.html           # Consumer storefront, Stripe checkout modal, My Orders & Profile
├── tracking.html           # Public/order shipment tracking & milestone progress view
├── admin.html              # Admin dashboard, multi-image upload, inline qty & tracking modal
├── preview.html            # Iframe launcher for switching between the 3 pages
├── index.html              # Standalone interactive live preview (hover Consumer dropdown)
└── INSTALL.md              # Quick setup notes
```

---

## Step 2: Set Up Python & Install Dependencies

1. Open a terminal inside `commercestack/`.
2. Create and activate a virtual environment:
   - **macOS / Linux:**
     ```bash
     python3 -m venv .venv
     source .venv/bin/activate
     ```
   - **Windows (PowerShell):**
     ```powershell
     python -m venv .venv
     .venv\Scripts\Activate.ps1
     ```
3. Install the required packages:
   ```bash
   pip install --upgrade pip
   pip install fastapi uvicorn sqlalchemy pydantic stripe python-multipart
   ```

---

## Step 3: Configure Environment Variables

You can run locally with zero external keys (Stripe falls back to simulated `pi_sim_...` PaymentIntents), or set real test keys:

- **macOS / Linux:**
  ```bash
  export STRIPE_SECRET_KEY="sk_test_your_key_here"
  export JWT_SECRET="replace-with-a-long-random-secret"
  # Optional carrier label API hook:
  export CARRIER_LABEL_API_URL=""
  ```
- **Windows (PowerShell):**
  ```powershell
  $env:STRIPE_SECRET_KEY="sk_test_your_key_here"
  $env:JWT_SECRET="replace-with-a-long-random-secret"
  ```

---

## Step 4: Initialize / Reset the Database

On startup, `app.py` creates SQLite tables via `Base.metadata.create_all(...)` and seeds demo users and products. If you are upgrading from an older `commerce.db` without migrations, delete the old file first:

```bash
rm -f commerce.db
```

---

## Step 5: Run the Backend Server

Start FastAPI with Uvicorn:

```bash
uvicorn app:app --reload --host 127.0.0.1 --port 8000
```

Verify the server is up:
- **Consumer Portal:** `http://127.0.0.1:8000/consumer.html`
- **Tracking Page:** `http://127.0.0.1:8000/tracking.html`
- **Admin Portal:** `http://127.0.0.1:8000/admin.html`
- **Interactive API Docs (Swagger):** `http://127.0.0.1:8000/docs`

---

## Step 6: Demo Credentials (Seeded by `app.py`)

- **Admin Account:** `admin@commercestack.dev` / `admin123`
- **Consumer Account:** `alex@example.com` / `consumer123`

---

## Step 7: End-to-End Walkthrough

### A. Admin Portal (`admin.html`)
1. Open `/admin.html`.
2. Review KPI cards (**Total Revenue**, **Products**, **Orders**).
3. **Add a product:** Enter name, price, quantity, delivery carrier (`DHL Express`, `FedEx Priority`, `UPS Ground`), description, availability, and upload multiple images (plus optional comma-separated URLs).
4. **Edit stock inline:** Change a product's quantity in the Inventory table; stock updates and availability automatically toggles to `Unavailable` at `0`.
5. **Update shipment tracking:** Click **Edit Tracking** on an order to change the carrier, auto-generate a carrier-formatted tracking code, advance the status (`Paid` $\rightarrow$ `Packed` $\rightarrow$ `In Transit` $\rightarrow$ `Out for Delivery` $\rightarrow$ `Delivered`), and save a checkpoint note.

### B. Consumer Portal (`consumer.html`)
1. Open `/consumer.html` (or hover **Consumer** in `index.html` to jump between **Storefront**, **My Orders**, **Tracking**, and **Profile**).
2. **Browse & switch images:** Click product thumbnails to preview multiple angles.
3. **Checkout with Stripe:** Click **Buy with Stripe**, confirm name, mobile number, quantity, address type (`Home`, `Apartment`, `Business`), street, optional building/unit fields, postal code, and carrier, then submit.
4. **My Orders:** View order status, progress bar, carrier + tracking code, and click **Reorder** to pre-fill checkout from a previous order.
5. **Profile:** Update full name, mobile number, email, preferred carrier, structured address, and postal code.

### C. Shipment Tracking (`tracking.html`)
1. Open `/tracking.html` or click a tracking link from **My Orders**.
2. Search by tracking code (for example, `DHL...`, `1Z999AA1...`, or `FX...`) to view the 5-step milestone bar, carrier, address, and latest checkpoint note.

---

## Step 8: How Carrier Tracking Generation Works (`carrier_tracking.py`)

`carrier_tracking.py` centralizes tracking code formatting and carrier URLs:
- **UPS Ground:** `1Z` + 6-char shipper prefix + `03` + 8-char serial (`https://www.ups.com/track?tracknum=...`)
- **DHL Express:** `DHL` + 10-digit waybill (`https://www.dhl.com/global-en/home/tracking.html?tracking-id=...`)
- **FedEx Priority:** `FX` + 12-digit tracking number (`https://www.fedex.com/fedextrack/?trknbr=...`)
- **Extension point:** `create_shipment_tracking(...)` checks `CARRIER_LABEL_API_URL` so you can later connect a live label/aggregator API (such as Shippo, EasyPost, or direct carrier APIs) without changing checkout or admin routes.

---

## Step 9: Smoke-Test the API with `curl`

```bash
# 1. Login as admin
ADMIN_TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"admin@commercestack.dev","password":"admin123"}' | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])")

# 2. Check dashboard KPIs
curl -s http://127.0.0.1:8000/api/admin/dashboard \
  -H "Authorization: Bearer $ADMIN_TOKEN"

# 3. List products
curl -s http://127.0.0.1:8000/api/products
```

---

## Step 10: Troubleshooting & Production Hardening

- **CORS / Origins:** `app.py` currently allows `allow_origins=["*"]` for local development; restrict this to your production domain before deploying.
- **File Uploads:** Uploaded product images are saved under `./uploads/` and served at `/uploads/<filename>`. For multi-instance deployments, move uploads to object storage (e.g., S3/GCS).
- **Stripe Webhooks:** In production, confirm orders and inventory transitions inside a verified Stripe webhook handler (`payment_intent.succeeded`) rather than trusting client-side confirmation alone.
- **Database Migrations:** Replace `Base.metadata.create_all` with Alembic once your schema stabilizes.