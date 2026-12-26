# CommerceStack

## Run
    python -m pip install -r requirements.txt
    python -m uvicorn app:app --reload

Open http://127.0.0.1:8000

## Pages
- `/consumer.html`: shop, sign up, orders, profile
- `/tracking.html`: track a shipment (sample: TRK-90412)
- `/admin.html`: products, stock, order status

Demo accounts: `admin@commercestack.dev` / `admin123` and `alex@example.com` / `consumer123`.
Change these before going online.

## Email verification
Without `SMTP_HOST`, codes print in the server terminal. To send real email, set
`SMTP_HOST`, `SMTP_PORT` (default 587), `SMTP_USER` and `SMTP_PASSWORD`.

## Database
SQLite file `commerce.db`, created on first run. View it with `python view_db.py`.

## Not included
Real card payments. Only simulated or Stripe test mode; live keys are refused.

## Support and refunds
Set `SUPPORT_EMAIL` to your address. Approving a refund records it and emails the customer; it does not move money.
