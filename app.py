"""
CommerceStack — Full Python Backend (FastAPI + SQLAlchemy + Stripe)

STEP-BY-STEP SETUP & RUN INSTRUCTIONS:
1. Create a virtual environment and install dependencies:
     python -m venv .venv
     source .venv/bin/activate        # On Windows: .venv\Scripts\activate
     pip install fastapi uvicorn sqlalchemy pydantic stripe python-multipart

2. Set environment variables (optional for local testing):
     export STRIPE_SECRET_KEY="sk_test_your_key_here"
     export JWT_SECRET="change-this-in-production"

3. Run the server:
     uvicorn app:app --reload --port 8000

4. Open interactive API docs:
     http://127.0.0.1:8000/docs

FEATURES INCLUDED:
- Consumer & Admin login (HMAC-SHA256 signed bearer tokens + role checks)
- Admin Portal:
    * Create products with price, description, qty, availability, delivery carrier, and MULTIPLE images
      (supports multipart file upload to ./uploads/ AND/OR image URLs)
    * Edit existing product qty & availability
    * Dashboard KPIs (revenue, active products, orders)
    * Update order shipment status (Paid -> Packed -> In Transit -> Out for Delivery -> Delivered)
- Consumer Storefront:
    * View products with multi-image galleries
    * Checkout with Stripe PaymentIntent (gracefully falls back to simulated test intent if no key is set)
    * Delivery address + delivery company selection + automatic stock deduction
- My Account & Tracking:
    * View user orders with tracking codes, carrier, address, and status
    * Public/authenticated tracking lookup by tracking code
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import smtplib
from email.message import EmailMessage
import time
import uuid
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, Column, Float, ForeignKey, Integer, String, Text, create_engine, inspect, text
from sqlalchemy.orm import Session, object_session, declarative_base, relationship, sessionmaker

try:
    import stripe
except ImportError:  # pragma: no cover
    stripe = None

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'commerce.db'}")
JWT_SECRET = os.getenv("JWT_SECRET") or uuid.uuid4().hex + uuid.uuid4().hex
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "")

if stripe and STRIPE_SECRET_KEY:
    stripe.api_key = STRIPE_SECRET_KEY

STATUS_STEPS = ["Paid", "Packed", "In Transit", "Out for Delivery", "Delivered"]
ALLOWED_CARRIERS = ["DHL Express", "FedEx Priority", "UPS Ground"]


def generate_carrier_tracking_code(carrier: str) -> str:
    """
    Generate a carrier-formatted tracking number.
    In production, replace or wrap this with a real carrier/aggregator API
    (e.g., UPS Shipping API, EasyPost, or Shippo) when creating a label.
    """
    suffix = uuid.uuid4().hex.upper()
    if carrier == "UPS Ground":
        # Standard UPS parcel format starts with 1Z + 6-char shipper + 2-digit service + 8-char serial
        return f"1Z999AA1{suffix[:10]}"
    if carrier == "DHL Express":
        digits = "".join(str(int(ch, 16) % 10) for ch in suffix[:10])
        return f"DHL{digits}"
    if carrier == "FedEx Priority":
        digits = "".join(str(int(ch, 16) % 10) for ch in suffix[:12])
        return f"FX{digits}"
    return f"TRK-{suffix[:8]}"


engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


# ---------------------------------------------------------------------------
# Database Models
# ---------------------------------------------------------------------------
class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    password_hash = Column(String, nullable=False)
    role = Column(String, default="consumer", nullable=False)  # "consumer" | "admin"
    full_name = Column(String, default="", nullable=False)
    mobile_number = Column(String, default="", nullable=False)
    preferred_carrier = Column(String, default="DHL Express", nullable=False)
    address_type = Column(String, default="Home", nullable=False)  # "Home" | "Apartment" | "Business"
    street_address = Column(String, default="", nullable=False)
    building_name = Column(String, default="", nullable=False)
    unit_number = Column(String, default="", nullable=False)
    postal_code = Column(String, default="", nullable=False)


class Product(Base):
    __tablename__ = "products"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    description = Column(Text, default="", nullable=False)
    price = Column(Float, nullable=False)
    qty = Column(Integer, default=0, nullable=False)
    available = Column(Boolean, default=True, nullable=False)
    carrier = Column(String, default="DHL Express", nullable=False)
    images_json = Column(Text, default="[]", nullable=False)
    video_url = Column(String, default="", nullable=False)

    orders = relationship("Order", back_populates="product")

    def images(self) -> List[str]:
        try:
            data = json.loads(self.images_json or "[]")
            return [str(x) for x in data if x]
        except Exception:
            return []


class Order(Base):
    __tablename__ = "orders"

    id = Column(Integer, primary_key=True, index=True)
    order_number = Column(String, unique=True, index=True, nullable=False)
    user_email = Column(String, index=True, nullable=False)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False)
    qty = Column(Integer, nullable=False)
    total = Column(Float, nullable=False)
    address = Column(String, nullable=False)
    address_type = Column(String, default="Home", nullable=False)
    building_name = Column(String, default="", nullable=False)
    unit_number = Column(String, default="", nullable=False)
    postal_code = Column(String, default="", nullable=False)
    carrier = Column(String, nullable=False)
    tracking_code = Column(String, unique=True, index=True, nullable=False)
    tracking_note = Column(String, default="", nullable=False)
    tracking_updated_at = Column(String, default="", nullable=False)
    status = Column(String, default="Paid", nullable=False)
    stripe_payment_intent_id = Column(String, default="", nullable=False)

    product = relationship("Product", back_populates="orders")


class PendingSignup(Base):
    """A sign-up waiting for its emailed code. No account exists until it's verified."""
    __tablename__ = "pending_signups"

    email = Column(String, primary_key=True)
    password_hash = Column(String, nullable=False)
    code_hash = Column(String, nullable=False)
    sent_at = Column(Integer, nullable=False)
    attempts = Column(Integer, default=0, nullable=False)


class PendingCheckout(Base):
    __tablename__ = "pending_checkouts"

    id = Column(String, primary_key=True)
    user_email = Column(String, nullable=False)
    stripe_session_id = Column(String, unique=True, nullable=False)
    address = Column(String, nullable=False)
    address_type = Column(String, nullable=False)
    building_name = Column(String, default="", nullable=False)
    unit_number = Column(String, default="", nullable=False)
    postal_code = Column(String, nullable=False)
    carrier = Column(String, nullable=False)
    items_json = Column(Text, nullable=False)
    status = Column(String, default="pending", nullable=False)


TYPES = ["Electronics", "Audio", "Accessories", "Clothing", "Home", "Other"]
SUPPORT_EMAIL = os.getenv("SUPPORT_EMAIL", "support@example.com")


class ProductKind(Base):
    __tablename__ = "product_kinds"
    product_id = Column(Integer, primary_key=True)
    kind = Column(String, nullable=False)


class Refund(Base):
    __tablename__ = "refunds"
    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id"), unique=True, nullable=False)
    reason = Column(String, nullable=False)
    status = Column(String, default="Requested", nullable=False)
    order = relationship("Order")


class SupportMessage(Base):
    __tablename__ = "support_messages"
    id = Column(Integer, primary_key=True)
    email = Column(String, index=True, nullable=False)
    subject = Column(String, nullable=False)
    message = Column(Text, nullable=False)
    sent_at = Column(Integer, nullable=False)


class Attachment(Base):
    """Customer photos, kept in the database so only admins can see them."""
    __tablename__ = "attachments"
    key = Column(String, primary_key=True)  # e.g. "refund:3" or "support:5"
    data = Column(Text, nullable=False)


Base.metadata.create_all(bind=engine)


def migrate_product_media() -> None:
    columns = {column["name"] for column in inspect(engine).get_columns("products")}
    if "video_url" not in columns:
        with engine.begin() as connection:
            connection.execute(text(
                "ALTER TABLE products ADD COLUMN video_url VARCHAR DEFAULT '' NOT NULL"
            ))


migrate_product_media()


def photo_field():
    # optional PNG, JPG, WebP or GIF data URL, about 2 MB at most
    return Field(default="", max_length=2_800_000,
                 pattern=r"^(data:image/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/]+=*)?$")


def photo_of(row, key: str) -> str:
    found = object_session(row).get(Attachment, key)
    return found.data if found else ""


def send_code(email: str, code: str) -> None:
    send_mail(email, "Your CommerceStack verification code", f"Your code is {code}. It expires in 10 minutes.")


def send_mail(to: str, subject: str, body: str) -> None:
    host = os.getenv("SMTP_HOST")
    if not host:  # local testing: show the message in the server terminal
        print(f"Email to {to}: {body}", flush=True)
        return
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.environ["SMTP_USER"]
    msg["To"] = to
    msg.set_content(body)
    try:
        with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=15) as smtp:
            smtp.starttls()
            smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException) as exc:
        print(f"Email failed: {exc}", flush=True)
        raise HTTPException(status_code=502, detail="Couldn't send the email. Try again later.") from exc


# ---------------------------------------------------------------------------
# Auth & Password Helpers (stdlib only, no extra passlib/bcrypt issues)
# ---------------------------------------------------------------------------
def hash_password(password: str) -> str:
    salt = uuid.uuid4().hex
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()
    return f"{salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, digest = stored.split("$", 1)
    except ValueError:
        return False
    check = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()
    return hmac.compare_digest(check, digest)


def create_token(email: str, role: str, ttl_seconds: int = 86_400) -> str:
    payload = {"sub": email, "role": role, "exp": int(time.time()) + ttl_seconds}
    body = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8").rstrip("=")
    sig = hmac.new(JWT_SECRET.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def decode_token(token: str) -> dict:
    try:
        body, sig = token.split(".", 1)
        expected = hmac.new(JWT_SECRET.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            raise ValueError("Invalid signature")
        padded = body + "=" * (-len(body) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("utf-8")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            raise ValueError("Token expired")
        return payload
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired token") from exc


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_current_user(authorization: Optional[str] = Header(default=None), db: Session = Depends(get_db)) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_token(token)
    user = db.query(User).filter(User.email == payload["sub"]).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required")
    return user


# ---------------------------------------------------------------------------
# Seed Demo Data
# ---------------------------------------------------------------------------
def seed_database() -> None:
    db = SessionLocal()
    try:
        if not db.query(User).filter(User.email == "admin@commercestack.dev").first():
            db.add(
                User(
                    email="admin@commercestack.dev",
                    password_hash=hash_password("admin123"),
                    role="admin",
                )
            )
        if not db.query(User).filter(User.email == "alex@example.com").first():
            db.add(
                User(
                    email="alex@example.com",
                    password_hash=hash_password("consumer123"),
                    role="consumer",
                )
            )

        if db.query(Product).count() == 0:
            demo_products = [
                Product(
                    name="Mechanical Keychron Keyboard",
                    description="Hot-swappable wireless mechanical keyboard with aluminum frame.",
                    price=129.0,
                    qty=12,
                    available=True,
                    carrier="DHL Express",
                    images_json=json.dumps([
                        "https://placehold.co/600x400/eef2ff/3730a3?text=Keyboard+Front",
                        "https://placehold.co/600x400/dbeafe/1e40af?text=Keyboard+Angle",
                    ]),
                ),
                Product(
                    name="Noise-Cancelling Studio Headphones",
                    description="Low-latency over-ear headphones with 40-hour battery life.",
                    price=249.0,
                    qty=7,
                    available=True,
                    carrier="FedEx Priority",
                    images_json=json.dumps([
                        "https://placehold.co/600x400/ecfeff/0e7490?text=Headphones+Side",
                        "https://placehold.co/600x400/cffafe/155e75?text=Ear+Cushions",
                    ]),
                ),
            ]
            db.add_all(demo_products)
            db.flush()

            first_product = demo_products[0]
            if db.query(Order).count() == 0:
                db.add(
                    Order(
                        order_number="ORD-1001",
                        user_email="alex@example.com",
                        product_id=first_product.id,
                        qty=1,
                        total=129.0,
                        address="742 Evergreen Terrace, Saanich, BC",
                        carrier="DHL Express",
                        tracking_code="TRK-90412",
                        status="In Transit",
                        stripe_payment_intent_id="pi_sim_demo_1001",
                    )
                )
        db.commit()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------
class AuthRequest(BaseModel):
    email: str
    password: str
    role: Optional[str] = "consumer"


class ProfileUpdateRequest(BaseModel):
    full_name: str = Field(min_length=1)
    mobile_number: str = Field(min_length=4)
    preferred_carrier: str = "DHL Express"
    address_type: str = "Home"
    street_address: str = Field(min_length=3)
    building_name: str = ""
    unit_number: str = ""
    postal_code: str = Field(min_length=3)
    sync_latest_order_carrier: bool = False


class AddressUpdateRequest(BaseModel):
    address_type: str = "Home"
    street_address: str = Field(min_length=3)
    building_name: str = ""
    unit_number: str = ""
    postal_code: str = Field(min_length=3)


class ProductOut(BaseModel):
    id: int
    name: str
    description: str
    price: float
    qty: int
    available: bool
    carrier: str
    images: List[str]
    video_url: str = ""
    kind: str = "Other"


class ProductInventoryUpdate(BaseModel):
    qty: int = Field(ge=0)
    available: Optional[bool] = None
    carrier: Optional[str] = None
    price: Optional[float] = Field(default=None, gt=0)


class CheckoutRequest(BaseModel):
    product_id: int
    qty: int = Field(gt=0)
    address: str = Field(min_length=5)
    address_type: str = "Home"
    building_name: str = ""
    unit_number: str = ""
    postal_code: str = ""
    carrier: str


class CartCheckoutItem(BaseModel):
    product_id: int
    qty: int = Field(gt=0)


class CartCheckoutRequest(BaseModel):
    items: List[CartCheckoutItem] = Field(min_length=1)
    address: str = Field(min_length=5)
    address_type: str = "Home"
    building_name: str = ""
    unit_number: str = ""
    postal_code: str = Field(min_length=3)
    carrier: str
    return_url: str


class ConfirmCheckoutRequest(BaseModel):
    session_id: str


class OrderStatusUpdate(BaseModel):
    status: str
    carrier: Optional[str] = None
    tracking_code: Optional[str] = None
    tracking_note: Optional[str] = None


class OrderOut(BaseModel):
    id: int
    order_number: str
    user_email: str
    product_id: int
    product_name: str
    product_images: List[str]
    qty: int
    total: float
    address: str
    address_type: str
    building_name: str
    unit_number: str
    postal_code: str
    carrier: str
    tracking_code: str
    tracking_note: str
    tracking_updated_at: str
    status: str
    stripe_payment_intent_id: str


def serialize_product(p: Product) -> ProductOut:
    return ProductOut(
        id=p.id,
        name=p.name,
        description=p.description,
        price=p.price,
        qty=p.qty,
        available=p.available and p.qty > 0,
        carrier=p.carrier,
        images=p.images(),
        video_url=p.video_url or "",
        kind=getattr(object_session(p).get(ProductKind, p.id), "kind", "Other"),
    )


def serialize_order(o: Order) -> OrderOut:
    imgs = o.product.images() if o.product else []
    name = o.product.name if o.product else "Product"
    return OrderOut(
        id=o.id,
        order_number=o.order_number,
        user_email=o.user_email,
        product_id=o.product_id,
        product_name=name,
        product_images=imgs,
        qty=o.qty,
        total=o.total,
        address=o.address,
        address_type=o.address_type,
        building_name=o.building_name,
        unit_number=o.unit_number,
        postal_code=o.postal_code,
        carrier=o.carrier,
        tracking_code=o.tracking_code,
        tracking_note=o.tracking_note,
        tracking_updated_at=o.tracking_updated_at,
        status=o.status,
        stripe_payment_intent_id=o.stripe_payment_intent_id,
    )


# ---------------------------------------------------------------------------
# FastAPI App
# ---------------------------------------------------------------------------
app = FastAPI(title="CommerceStack API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")


@app.get("/consumer.html")
def serve_consumer_page():
    return FileResponse(BASE_DIR / "consumer.html")


@app.get("/tracking.html")
def serve_tracking_page():
    return FileResponse(BASE_DIR / "tracking.html")


@app.get("/admin.html")
def serve_admin_page():
    return FileResponse(BASE_DIR / "admin.html")


@app.on_event("startup")
def on_startup() -> None:
    seed_database()


# ---------------------------------------------------------------------------
# Auth Endpoints
# ---------------------------------------------------------------------------
class VerifyRequest(BaseModel):
    email: str
    password: str
    code: str


@app.post("/api/auth/register")
def register(req: AuthRequest, db: Session = Depends(get_db)):
    email = req.email.strip().lower()
    if not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", email):
        raise HTTPException(status_code=400, detail="Enter a valid email address")
    if len(req.password) < 8:
        raise HTTPException(status_code=400, detail="Password needs at least 8 characters")
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    pending = db.get(PendingSignup, email)
    if pending and time.time() - pending.sent_at < 60:
        raise HTTPException(status_code=429, detail="Wait a minute before asking for another code")
    code = f"{secrets.randbelow(1_000_000):06d}"
    send_code(email, code)
    db.merge(PendingSignup(email=email, password_hash=hash_password(req.password),
                           code_hash=hash_password(code), sent_at=int(time.time()), attempts=0))
    db.commit()
    return {"verify": True}


@app.post("/api/auth/verify")
def verify_signup(req: VerifyRequest, db: Session = Depends(get_db)):
    email = req.email.strip().lower()
    pending = db.get(PendingSignup, email)
    if not pending or time.time() - pending.sent_at > 600 or pending.attempts >= 5:
        raise HTTPException(status_code=400, detail="Code expired. Create the account again to get a new one.")
    pending.attempts += 1
    db.commit()
    if not (verify_password(req.code.strip(), pending.code_hash) and verify_password(req.password, pending.password_hash)):
        raise HTTPException(status_code=400, detail="That code isn't right")
    db.add(User(email=email, password_hash=pending.password_hash, role="consumer"))
    db.delete(pending)
    db.commit()
    return {"access_token": create_token(email, "consumer"), "email": email, "role": "consumer"}


@app.post("/api/auth/login")
def login(req: AuthRequest, db: Session = Depends(get_db)):
    email = req.email.strip().lower()
    user = db.query(User).filter(User.email == email).first()
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    return {"access_token": create_token(user.email, user.role), "email": user.email, "role": user.role}


@app.get("/api/me/profile")
def get_my_profile(user: User = Depends(get_current_user)):
    return {
        "email": user.email,
        "role": user.role,
        "full_name": user.full_name,
        "mobile_number": user.mobile_number,
        "preferred_carrier": user.preferred_carrier,
        "address_type": user.address_type,
        "street_address": user.street_address,
        "building_name": user.building_name,
        "unit_number": user.unit_number,
        "postal_code": user.postal_code,
    }


@app.put("/api/me/profile")
def update_my_profile(
    req: ProfileUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if req.preferred_carrier not in ALLOWED_CARRIERS:
        raise HTTPException(status_code=400, detail=f"Carrier must be one of {ALLOWED_CARRIERS}")
    addr_type = req.address_type if req.address_type in ("Home", "Apartment", "Business") else "Home"

    user.full_name = req.full_name.strip()
    user.mobile_number = req.mobile_number.strip()
    user.preferred_carrier = req.preferred_carrier
    user.address_type = addr_type
    user.street_address = req.street_address.strip()
    user.building_name = "" if addr_type == "Home" else req.building_name.strip()
    user.unit_number = "" if addr_type == "Home" else req.unit_number.strip()
    user.postal_code = req.postal_code.strip().upper()

    synced_order = None
    if req.sync_latest_order_carrier:
        latest = db.query(Order).filter(Order.user_email == user.email).order_by(Order.id.desc()).first()
        if latest and latest.carrier != req.preferred_carrier:
            latest.carrier = req.preferred_carrier
            latest.tracking_code = generate_carrier_tracking_code(req.preferred_carrier)
            latest.tracking_note = f"Carrier updated to {req.preferred_carrier}"
            latest.tracking_updated_at = time.strftime("%Y-%m-%d %H:%M:%S")
            synced_order = latest.order_number

    db.commit()
    db.refresh(user)
    return {"profile": get_my_profile(user), "synced_order": synced_order}


@app.put("/api/me/address")
def update_my_address(
    req: AddressUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    addr_type = req.address_type if req.address_type in ("Home", "Apartment", "Business") else "Home"
    user.address_type = addr_type
    user.street_address = req.street_address.strip()
    user.building_name = "" if addr_type == "Home" else req.building_name.strip()
    user.unit_number = "" if addr_type == "Home" else req.unit_number.strip()
    user.postal_code = req.postal_code.strip().upper()
    db.commit()
    db.refresh(user)
    return {"profile": get_my_profile(user)}


# ---------------------------------------------------------------------------
# Product & Admin Portal Endpoints
# ---------------------------------------------------------------------------
@app.get("/api/products", response_model=List[ProductOut])
def list_products(db: Session = Depends(get_db)):
    products = db.query(Product).order_by(Product.id.desc()).all()
    return [serialize_product(p) for p in products]


@app.post("/api/admin/products", response_model=ProductOut)
async def create_product(
    name: str = Form(...),
    description: str = Form(""),
    price: float = Form(...),
    qty: int = Form(...),
    available: bool = Form(True),
    carrier: str = Form("DHL Express"),
    image_urls: str = Form(""),
    kind: str = Form("Other"),
    files: List[UploadFile] = File(default=[]),
    video: UploadFile = File(default=None),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if price <= 0:
        raise HTTPException(status_code=400, detail="Price must be greater than 0")
    if qty < 0:
        raise HTTPException(status_code=400, detail="Quantity cannot be negative")
    if carrier not in ALLOWED_CARRIERS:
        raise HTTPException(status_code=400, detail=f"Carrier must be one of {ALLOWED_CARRIERS}")

    saved_images: List[str] = []
    for upload in files or []:
        if not upload.filename:
            continue
        ext = Path(upload.filename).suffix.lower()
        if ext not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
            raise HTTPException(status_code=400, detail="Images must be PNG, JPG, WebP or GIF")
        safe_name = f"{uuid.uuid4().hex}{ext}"
        dest = UPLOAD_DIR / safe_name
        content = await upload.read()
        dest.write_bytes(content)
        saved_images.append(f"/uploads/{safe_name}")

    for raw_url in (image_urls or "").split(","):
        cleaned = raw_url.strip()
        if cleaned:
            saved_images.append(cleaned)

    saved_video = ""
    if video and video.filename:
        ext = Path(video.filename).suffix.lower()
        if ext not in {".mp4", ".webm", ".ogg", ".ogv", ".mov", ".m4v"}:
            raise HTTPException(status_code=400, detail="Video must be MP4, WebM, Ogg or MOV")
        safe_name = f"{uuid.uuid4().hex}{ext}"
        dest = UPLOAD_DIR / safe_name
        dest.write_bytes(await video.read())
        saved_video = f"/uploads/{safe_name}"

    if not saved_images:
        saved_images.append(f"https://placehold.co/600x400/eef2ff/3730a3?text={name.replace(' ', '+')}")

    product = Product(
        name=name.strip(),
        description=description.strip(),
        price=round(price, 2),
        qty=qty,
        available=bool(available) and qty > 0,
        carrier=carrier,
        images_json=json.dumps(saved_images),
        video_url=saved_video,
    )
    db.add(product)
    db.flush()
    db.add(ProductKind(product_id=product.id, kind=kind if kind in TYPES else "Other"))
    db.commit()
    db.refresh(product)
    return serialize_product(product)


@app.patch("/api/admin/products/{product_id}", response_model=ProductOut)
def update_product_inventory(
    product_id: int,
    payload: ProductInventoryUpdate,
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    product.qty = payload.qty
    if payload.price is not None:
        product.price = round(payload.price, 2)
    if payload.carrier is not None:
        if payload.carrier not in ALLOWED_CARRIERS:
            raise HTTPException(status_code=400, detail=f"Carrier must be one of {ALLOWED_CARRIERS}")
        product.carrier = payload.carrier
    product.available = (payload.available if payload.available is not None else True) and payload.qty > 0

    db.commit()
    db.refresh(product)
    return serialize_product(product)


@app.get("/api/admin/dashboard")
def admin_dashboard(_admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    products = db.query(Product).all()
    orders = db.query(Order).all()
    refunded = sum(r.order.total for r in db.query(Refund).filter(Refund.status == "Approved"))
    revenue = round(sum(o.total for o in orders) - refunded, 2)
    active_products = sum(1 for p in products if p.available and p.qty > 0)
    return {
        "total_revenue": revenue,
        "active_products": active_products,
        "total_products": len(products),
        "total_orders": len(orders),
    }


# ---------------------------------------------------------------------------
# Checkout, Account & Tracking Endpoints
# ---------------------------------------------------------------------------
@app.post("/api/orders/checkout")
def checkout_order(
    req: CheckoutRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if req.carrier not in ALLOWED_CARRIERS:
        raise HTTPException(status_code=400, detail=f"Carrier must be one of {ALLOWED_CARRIERS}")

    product = db.query(Product).filter(Product.id == req.product_id).first()
    if not product or not product.available or product.qty < req.qty:
        raise HTTPException(status_code=400, detail="Product is unavailable or insufficient stock")

    if STRIPE_SECRET_KEY.startswith("sk_live_"):
        raise HTTPException(status_code=501, detail="Live payments need card confirmation, which isn't built yet")

    # Reserve stock in one statement so two buyers can't take the same unit
    reserved = db.query(Product).filter(Product.id == product.id, Product.qty >= req.qty).update(
        {Product.qty: Product.qty - req.qty}
    )
    if not reserved:
        raise HTTPException(status_code=400, detail="Not enough stock")

    total = round(product.price * req.qty, 2)
    amount_cents = int(round(total * 100))

    if stripe and STRIPE_SECRET_KEY:
        intent = stripe.PaymentIntent.create(
            amount=amount_cents,
            currency="usd",
            metadata={"user_email": user.email, "product_id": str(product.id), "qty": str(req.qty)},
        )
        intent_id = intent.id
        client_secret = intent.client_secret
    else:
        intent_id = f"pi_sim_{uuid.uuid4().hex[:12]}"
        client_secret = f"{intent_id}_secret_local_test"


    order_count = db.query(Order).count() + 1
    addr_type = req.address_type if req.address_type in ("Home", "Apartment", "Business") else "Home"
    order = Order(
        order_number=f"ORD-{1000 + order_count}",
        user_email=user.email,
        product_id=product.id,
        qty=req.qty,
        total=total,
        address=req.address.strip(),
        address_type=addr_type,
        building_name="" if addr_type == "Home" else req.building_name.strip(),
        unit_number="" if addr_type == "Home" else req.unit_number.strip(),
        postal_code=req.postal_code.strip().upper(),
        carrier=req.carrier,
        tracking_code=generate_carrier_tracking_code(req.carrier),
        tracking_note="Payment confirmed via Stripe",
        tracking_updated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        status="Paid",
        stripe_payment_intent_id=intent_id,
    )
    db.add(order)
    db.commit()
    db.refresh(order)

    return {
        "order": serialize_order(order),
        "stripe_client_secret": client_secret,
    }


def checkout_return_url(raw_url: str) -> str:
    parsed = urlparse(raw_url)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {
        "oliver1627.github.io", "127.0.0.1", "localhost"
    }:
        raise HTTPException(status_code=400, detail="Invalid checkout return URL")
    return raw_url.split("?", 1)[0]


@app.post("/api/orders/checkout-session")
def create_checkout_session(
    req: CartCheckoutRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not stripe or not STRIPE_SECRET_KEY:
        raise HTTPException(status_code=503, detail="Stripe is not configured")
    if req.carrier not in ALLOWED_CARRIERS:
        raise HTTPException(status_code=400, detail=f"Carrier must be one of {ALLOWED_CARRIERS}")

    line_items = []
    items = []
    for item in req.items:
        product = db.query(Product).filter(Product.id == item.product_id).first()
        if not product or not product.available or product.qty < item.qty:
            raise HTTPException(status_code=400, detail="Product is unavailable or insufficient stock")
        line_items.append({
            "price_data": {
                "currency": "usd",
                "unit_amount": int(round(product.price * 100)),
                "product_data": {"name": product.name},
            },
            "quantity": item.qty,
        })
        items.append({"product_id": product.id, "qty": item.qty})

    pending_id = uuid.uuid4().hex
    pending = PendingCheckout(
        id=pending_id,
        user_email=user.email,
        stripe_session_id=pending_id,
        address=req.address.strip(),
        address_type=req.address_type if req.address_type in ("Home", "Apartment", "Business") else "Home",
        building_name="" if req.address_type == "Home" else req.building_name.strip(),
        unit_number="" if req.address_type == "Home" else req.unit_number.strip(),
        postal_code=req.postal_code.strip().upper(),
        carrier=req.carrier,
        items_json=json.dumps(items),
    )
    db.add(pending)
    db.flush()

    base_url = checkout_return_url(req.return_url)
    try:
        session = stripe.checkout.Session.create(
            mode="payment",
            payment_method_types=["card"],
            line_items=line_items,
            success_url=f"{base_url}?checkout=success&session_id={{CHECKOUT_SESSION_ID}}",
            cancel_url=f"{base_url}?checkout=cancel",
            client_reference_id=pending_id,
            metadata={"pending_id": pending_id},
        )
    except stripe.error.StripeError as exc:
        db.rollback()
        raise HTTPException(status_code=502, detail="Could not start Stripe checkout") from exc

    pending.stripe_session_id = session.id
    db.commit()
    return {"checkout_url": session.url}


@app.post("/api/orders/confirm")
def confirm_checkout(
    req: ConfirmCheckoutRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not stripe or not STRIPE_SECRET_KEY:
        raise HTTPException(status_code=503, detail="Stripe is not configured")
    try:
        session = stripe.checkout.Session.retrieve(req.session_id)
    except stripe.error.StripeError as exc:
        raise HTTPException(status_code=502, detail="Could not verify Stripe payment") from exc
    if session.payment_status != "paid":
        raise HTTPException(status_code=400, detail="Payment is not complete")

    pending = db.query(PendingCheckout).filter(
        PendingCheckout.id == session.client_reference_id,
        PendingCheckout.user_email == user.email,
        PendingCheckout.stripe_session_id == req.session_id,
    ).first()
    if not pending:
        raise HTTPException(status_code=404, detail="Checkout not found")

    if pending.status == "confirmed":
        orders = db.query(Order).filter(Order.stripe_payment_intent_id == req.session_id).all()
        return {"orders": [serialize_order(order) for order in orders]}

    try:
        items = json.loads(pending.items_json)
        created = []
        for item in items:
            product = db.query(Product).filter(Product.id == item["product_id"]).first()
            qty = item["qty"]
            if not product or product.qty < qty:
                raise HTTPException(status_code=400, detail="Product stock changed during checkout")
            reserved = db.query(Product).filter(Product.id == product.id, Product.qty >= qty).update(
                {Product.qty: Product.qty - qty}
            )
            if not reserved:
                raise HTTPException(status_code=400, detail="Not enough stock")
            order_count = db.query(Order).count() + 1
            order = Order(
                order_number=f"ORD-{1000 + order_count}",
                user_email=user.email,
                product_id=product.id,
                qty=qty,
                total=round(product.price * qty, 2),
                address=pending.address,
                address_type=pending.address_type,
                building_name=pending.building_name,
                unit_number=pending.unit_number,
                postal_code=pending.postal_code,
                carrier=pending.carrier,
                tracking_code=generate_carrier_tracking_code(pending.carrier),
                tracking_note="Payment confirmed via Stripe",
                tracking_updated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                status="Paid",
                stripe_payment_intent_id=req.session_id,
            )
            db.add(order)
            db.flush()
            created.append(order)
        pending.status = "confirmed"
        db.commit()
        for order in created:
            db.refresh(order)
        return {"orders": [serialize_order(order) for order in created]}
    except Exception:
        db.rollback()
        raise


@app.get("/api/me/orders", response_model=List[OrderOut])
def my_orders(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    orders = db.query(Order).filter(Order.user_email == user.email).order_by(Order.id.desc()).all()
    return [serialize_order(o) for o in orders]


@app.get("/api/admin/orders", response_model=List[OrderOut])
def admin_orders(_admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    orders = db.query(Order).order_by(Order.id.desc()).all()
    return [serialize_order(o) for o in orders]


@app.patch("/api/admin/orders/{order_id}/status", response_model=OrderOut)
def update_order_status(
    order_id: int,
    payload: OrderStatusUpdate,
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if payload.status not in STATUS_STEPS:
        raise HTTPException(status_code=400, detail=f"Status must be one of {STATUS_STEPS}")
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    order.status = payload.status
    if payload.carrier is not None:
        if payload.carrier not in ALLOWED_CARRIERS:
            raise HTTPException(status_code=400, detail=f"Carrier must be one of {ALLOWED_CARRIERS}")
        order.carrier = payload.carrier
    if payload.tracking_code is not None and payload.tracking_code.strip():
        order.tracking_code = payload.tracking_code.strip().upper()
    if payload.tracking_note is not None:
        order.tracking_note = payload.tracking_note.strip()
    order.tracking_updated_at = time.strftime("%Y-%m-%d %H:%M:%S")
    db.commit()
    db.refresh(order)
    return serialize_order(order)


@app.get("/api/track/{tracking_code}")
def track_order(tracking_code: str, db: Session = Depends(get_db)):
    code = tracking_code.strip().upper()
    order = db.query(Order).filter(Order.tracking_code == code).first()
    if not order:
        raise HTTPException(status_code=404, detail="Tracking code not found")
    # Public lookup: no email, address or payment ID
    return serialize_order(order).model_dump(include={
        "order_number", "product_name", "carrier", "tracking_code",
        "status", "tracking_note", "tracking_updated_at",
    })


class KindUpdate(BaseModel):
    kind: str


class RefundRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=500)
    image: str = photo_field()


class RefundDecision(BaseModel):
    status: str


def refund_out(r: Refund) -> dict:
    return {"id": r.id, "order_id": r.order_id, "order_number": r.order.order_number,
            "email": r.order.user_email, "total": r.order.total, "reason": r.reason, "status": r.status,
            "image": photo_of(r, f"refund:{r.id}")}


def notify(to: str, subject: str, body: str) -> None:
    try:
        send_mail(to, subject, body)
    except HTTPException:
        pass  # the refund is saved even if the notice can't be sent


@app.get("/api/config")
def config():
    return {"support_email": SUPPORT_EMAIL, "types": TYPES}


@app.put("/api/admin/products/{product_id}/kind")
def set_kind(product_id: int, req: KindUpdate, _admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    if req.kind not in TYPES or not db.get(Product, product_id):
        raise HTTPException(status_code=400, detail="Unknown product or type")
    db.merge(ProductKind(product_id=product_id, kind=req.kind))
    db.commit()
    return {"kind": req.kind}


@app.post("/api/orders/{order_id}/refund")
def request_refund(order_id: int, req: RefundRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    order = db.get(Order, order_id)
    if not order or order.user_email != user.email:
        raise HTTPException(status_code=404, detail="Order not found")
    if db.query(Refund).filter(Refund.order_id == order_id).first():
        raise HTTPException(status_code=400, detail="A refund was already requested for this order")
    refund = Refund(order_id=order_id, reason=req.reason.strip())
    db.add(refund)
    db.flush()
    if req.image:
        db.merge(Attachment(key=f"refund:{refund.id}", data=req.image))
    db.commit()
    notify(SUPPORT_EMAIL, f"Refund request {order.order_number}", f"{user.email} asked for a refund: {refund.reason}")
    return refund_out(refund)


@app.get("/api/me/refunds")
def my_refunds(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return [refund_out(r) for r in db.query(Refund).all() if r.order.user_email == user.email]


@app.get("/api/admin/refunds")
def all_refunds(_admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    return [refund_out(r) for r in db.query(Refund).order_by(Refund.id.desc())]


@app.patch("/api/admin/refunds/{refund_id}")
def decide_refund(refund_id: int, req: RefundDecision, _admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    refund = db.get(Refund, refund_id)
    if not refund or refund.status != "Requested" or req.status not in ("Approved", "Rejected"):
        raise HTTPException(status_code=400, detail="This refund can't be changed")
    refund.status = req.status
    db.commit()
    notify(refund.order.user_email, f"Refund for {refund.order.order_number}", f"Your refund request was {req.status.lower()}.")
    return refund_out(refund)


class SupportRequest(BaseModel):
    subject: str = Field(min_length=3, max_length=150)
    message: str = Field(min_length=10, max_length=2000)
    image: str = photo_field()


@app.post("/api/support")
def contact_support(req: SupportRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    recent = db.query(SupportMessage).filter(SupportMessage.email == user.email,
                                            SupportMessage.sent_at > int(time.time()) - 3600).count()
    if recent >= 5:
        raise HTTPException(status_code=429, detail="Too many messages. Try again in an hour.")
    subject = " ".join(req.subject.split())  # no line breaks in email headers
    note = SupportMessage(email=user.email, subject=subject, message=req.message.strip(), sent_at=int(time.time()))
    db.add(note)
    db.flush()
    if req.image:
        db.merge(Attachment(key=f"support:{note.id}", data=req.image))
    db.commit()
    notify(SUPPORT_EMAIL, f"Support: {subject}", f"From {user.email}\n\n{req.message.strip()}")
    return {"sent": True}


@app.get("/api/admin/support")
def support_inbox(_admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    return [{"email": m.email, "subject": m.subject, "message": m.message, "image": photo_of(m, f"support:{m.id}")}
            for m in db.query(SupportMessage).order_by(SupportMessage.id.desc())]


@app.get("/")
@app.get("/index.html")
def serve_home_page():
    return RedirectResponse("/consumer.html", status_code=302)


# Files that let phones install the store as an app
@app.get("/manifest.json")
def manifest():
    return FileResponse(BASE_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/icon-{size}.png")
def app_icon(size: int):
    if size not in (180, 192, 512):
        raise HTTPException(status_code=404, detail="No such icon")
    return FileResponse(BASE_DIR / f"icon-{size}.png")
