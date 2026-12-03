
# """
# FastAPI Payments Router
# Enforces:
# 1. Server-side price lookup from DB (client price never trusted)
# 2. Real Razorpay order creation via Orders API
# 3. Razorpay HMAC-SHA256 signature verification
# 4. Atomic Database Transactions (single session commit)
# 5. Idempotency against duplicate webhook / concurrent clicks
# 6. Database-level unique constraint on payment_id and (user_id, package_id)
# 7. Server-to-server webhook so payment isn't lost if the browser closes
# """

# import os
# import json
# import hmac
# import hashlib
# import logging
# import uuid
# import asyncio  # ADDED (used by the /verify order check)
# from datetime import datetime
# import razorpay
# from fastapi import APIRouter, Depends, HTTPException, Request, status
# from sqlalchemy.ext.asyncio import AsyncSession
# from sqlalchemy.future import select
# from sqlalchemy.exc import IntegrityError
# from database import get_db
# from models import User, Package, Payment, UserAccess
# from schemas import CreateOrderRequest, VerifyPaymentRequest
# from auth import get_current_user
# from referral_service import record_order_ref, try_record_conversion  # ADDED (creator referral)

# router = APIRouter(prefix="/api/payments", tags=["payments"])
# logger = logging.getLogger("payments")

# RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "rzp_test_mock_jobaccess")
# RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "mock_razorpay_secret_key")
# RAZORPAY_WEBHOOK_SECRET = os.getenv("RAZORPAY_WEBHOOK_SECRET")

# razorpay_client = razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET))
# razorpay_client.session.timeout = 10  # seconds — stop a slow Razorpay call from hanging a worker


# @router.post("/create-order")
# async def create_order(
#     req: CreateOrderRequest,
#     current_user: User = Depends(get_current_user),
#     db: AsyncSession = Depends(get_db),
# ):
#     """
#     Creates a REAL Razorpay order via their Orders API, with price fetched
#     directly from the DB (client price never trusted).
#     """
#     if not RAZORPAY_KEY_SECRET or RAZORPAY_KEY_SECRET == "mock_razorpay_secret_key":
#         raise HTTPException(
#             status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
#             detail="Payment gateway is not configured correctly.",
#         )

#     pkg_res = await db.execute(select(Package).where(Package.id == req.package_id))
#     package = pkg_res.scalars().first()
#     if not package or not package.is_active:
#         raise HTTPException(status_code=400, detail="Invalid or inactive package")

#     amount_paise = int(package.price * 100)

#     try:
#         razorpay_order = razorpay_client.order.create({
#             "amount": amount_paise,
#             "currency": "INR",
#             "receipt": f"receipt_{uuid.uuid4().hex[:10]}",
#             "notes": {
#                 "package_id": package.id,
#                 "user_id": current_user.id,
#             },
#         })
#     except Exception as e:
#         logger.error(f"Razorpay order creation failed for user={current_user.id} package={package.id}: {e}")
#         raise HTTPException(
#             status_code=status.HTTP_502_BAD_GATEWAY,
#             detail=f"Failed to create Razorpay order: {str(e)}",
#         )

#     # ADDED (creator referral): remember which creator link this order came from.
#     # Never raises; uses its own DB session.
#     await record_order_ref(current_user.id, razorpay_order["id"], req.ref_code)

#     return {
#         "order_id": razorpay_order["id"],
#         "amount": amount_paise,
#         "amount_in_rupees": float(package.price),
#         "currency": "INR",
#         "key_id": RAZORPAY_KEY_ID,
#         "package": {
#             "id": package.id,
#             "name": package.name,
#             "slug": package.slug,
#             "price": float(package.price),
#         },
#     }


# async def _grant_access_for_payment(
#     db: AsyncSession,
#     user_id: str,
#     package: Package,
#     razorpay_order_id: str,
#     razorpay_payment_id: str,
# ) -> dict:
#     """
#     Shared logic used by BOTH /verify (browser-triggered) and /webhook
#     (Razorpay server-triggered). Keeping this in one place means a fix
#     here fixes both paths — no risk of them drifting apart.

#     Idempotent: checking payment_id first means calling this twice with
#     the same payment_id is always safe.
#     """
#     existing_payment_res = await db.execute(
#         select(Payment).where(Payment.payment_id == razorpay_payment_id)
#     )
#     existing_payment = existing_payment_res.scalars().first()
#     if existing_payment:
#         # ADDED: retry crediting the creator if the first attempt failed (idempotent, never raises)
#         await try_record_conversion(
#             existing_payment.user_id, razorpay_order_id, razorpay_payment_id, existing_payment.amount
#         )
#         return {
#             "success": True,
#             "idempotent": True,
#             "message": "Payment was already verified and access is active.",
#             "payment_id": existing_payment.payment_id,
#         }

#     try:
#         now = datetime.utcnow()
#         payment_record = Payment(
#             id=f"pay_{uuid.uuid4().hex[:12]}",
#             user_id=user_id,
#             package_id=package.id,
#             order_id=razorpay_order_id,
#             payment_id=razorpay_payment_id,
#             amount=package.price,
#             currency="INR",
#             gateway="razorpay",
#             status="Successful",
#             created_at=now,
#         )
#         db.add(payment_record)

#         packages_to_grant = [package.id]
#         if package.access_type == "ALL":
#             # Only active packages — a retired package shouldn't be grantable
#             # via an "All Access" purchase.
#             all_pkgs_res = await db.execute(select(Package).where(Package.is_active == True))
#             all_pkgs = all_pkgs_res.scalars().all()
#             packages_to_grant = [p.id for p in all_pkgs]

#         for pkg_id in packages_to_grant:
#             existing_acc_res = await db.execute(
#                 select(UserAccess).where(
#                     UserAccess.user_id == user_id,
#                     UserAccess.package_id == pkg_id,
#                 )
#             )
#             existing_acc = existing_acc_res.scalars().first()
#             if existing_acc:
#                 existing_acc.status = "Active"
#                 existing_acc.payment_id = razorpay_payment_id
#                 existing_acc.start_date = now
#             else:
#                 new_acc = UserAccess(
#                     id=f"acc_{uuid.uuid4().hex[:12]}",
#                     user_id=user_id,
#                     package_id=pkg_id,
#                     payment_id=razorpay_payment_id,
#                     status="Active",
#                     start_date=now,
#                     expiry_date=None,
#                     created_at=now,
#                 )
#                 db.add(new_acc)

#         await db.commit()

#         logger.info(f"Access granted: user={user_id} package={package.id} payment={razorpay_payment_id}")

#         # ADDED (creator referral): credit the creator ONLY now that the payment is verified and saved.
#         # Never raises; uses its own DB session; idempotent via UNIQUE(payment_id).
#         await try_record_conversion(user_id, razorpay_order_id, razorpay_payment_id, package.price)

#         return {
#             "success": True,
#             "message": f"Payment verified successfully! Access to {package.name} unlocked.",
#             "payment_id": payment_record.payment_id,
#             "amount": float(payment_record.amount),
#         }

#     except IntegrityError:
#         await db.rollback()
#         existing_check = await db.execute(
#             select(Payment).where(Payment.payment_id == razorpay_payment_id)
#         )
#         if existing_check.scalars().first():
#             return {
#                 "success": True,
#                 "idempotent": True,
#                 "message": "Payment verified via concurrent execution.",
#             }
#         logger.error(f"Payment conflict with no resolving row: user={user_id} payment={razorpay_payment_id}")
#         raise HTTPException(
#             status_code=status.HTTP_409_CONFLICT,
#             detail="Concurrent payment transaction conflict. Please refresh.",
#         )
#     except Exception as e:
#         await db.rollback()
#         logger.error(f"Access grant failed: user={user_id} payment={razorpay_payment_id}: {e}")
#         raise HTTPException(
#             status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
#             detail=f"Transaction failed: {str(e)}",
#         )


# @router.post("/verify")
# async def verify_payment(
#     req: VerifyPaymentRequest,
#     current_user: User = Depends(get_current_user),
#     db: AsyncSession = Depends(get_db),
# ):
#     """
#     Browser-triggered verification, called right after Razorpay's checkout
#     popup closes. Fast path for the common case. The /webhook endpoint below
#     is the safety net for when this call never happens (tab closed, network
#     drop, browser crash).
#     """
#     if not RAZORPAY_KEY_SECRET or RAZORPAY_KEY_SECRET == "mock_razorpay_secret_key":
#         raise HTTPException(
#             status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
#             detail="Payment gateway is not configured correctly.",
#         )

#     expected_sig = hmac.new(
#         RAZORPAY_KEY_SECRET.encode(),
#         f"{req.razorpay_order_id}|{req.razorpay_payment_id}".encode(),
#         hashlib.sha256,
#     ).hexdigest()

#     if not hmac.compare_digest(expected_sig, req.razorpay_signature):
#         logger.warning(f"Signature mismatch: user={current_user.id} payment={req.razorpay_payment_id}")
#         raise HTTPException(
#             status_code=status.HTTP_400_BAD_REQUEST,
#             detail="Razorpay signature validation failed. Access not granted.",
#         )

#     pkg_res = await db.execute(select(Package).where(Package.id == req.package_id))
#     package = pkg_res.scalars().first()
#     if not package:
#         raise HTTPException(status_code=404, detail="Package not found")

#     # ADDED (security fix): the signature only proves that this order+payment pair is real.
#     # The package_id comes from the browser, so confirm it is the package this order was
#     # created for (and that the order belongs to this user). Without this check, someone could
#     # pay for a cheap package and claim a more expensive one.
#     try:
#         rz_order = await asyncio.to_thread(razorpay_client.order.fetch, req.razorpay_order_id)
#     except Exception as e:
#         logger.error(f"Could not fetch Razorpay order {req.razorpay_order_id}: {e}")
#         raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Could not verify the order. Please try again.")
#     order_notes = rz_order.get("notes") or {}
#     if (str(order_notes.get("package_id")) != str(package.id)
#             or str(order_notes.get("user_id")) != str(current_user.id)):
#         logger.warning(
#             f"Order/package mismatch: user={current_user.id} order={req.razorpay_order_id} claimed_package={package.id}"
#         )
#         raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This payment does not match the selected package.")

#     return await _grant_access_for_payment(
#         db=db,
#         user_id=current_user.id,
#         package=package,
#         razorpay_order_id=req.razorpay_order_id,
#         razorpay_payment_id=req.razorpay_payment_id,
#     )


# @router.post("/webhook")
# async def razorpay_webhook(request: Request, db: AsyncSession = Depends(get_db)):
#     """
#     Called by RAZORPAY'S SERVERS directly — not the user's browser.
#     This is what saves you when a user pays but closes the tab before
#     /verify fires: Razorpay still tells you about it here.

#     Must be registered in the Razorpay Dashboard under
#     Settings → Webhooks, pointing at:
#         https://yourdomain.com/api/payments/webhook
#     Subscribe to the "payment.captured" event.
#     Uses a SEPARATE secret from your API key — generate it when you
#     create the webhook, and put it in .env as RAZORPAY_WEBHOOK_SECRET.
#     """
#     if not RAZORPAY_WEBHOOK_SECRET:
#         raise HTTPException(status_code=500, detail="Webhook is not configured")

#     body = await request.body()
#     signature = request.headers.get("X-Razorpay-Signature", "")

#     expected_sig = hmac.new(RAZORPAY_WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
#     if not hmac.compare_digest(expected_sig, signature):
#         logger.warning("Webhook signature mismatch — possible forged request")
#         raise HTTPException(status_code=400, detail="Invalid webhook signature")

#     payload = json.loads(body)

#     if payload.get("event") != "payment.captured":
#         return {"status": "ignored"}

#     payment_entity = payload["payload"]["payment"]["entity"]
#     razorpay_payment_id = payment_entity["id"]
#     razorpay_order_id = payment_entity["order_id"]
#     notes = payment_entity.get("notes", {})
#     package_id = notes.get("package_id")
#     user_id = notes.get("user_id")

#     if not package_id or not user_id:
#         logger.warning(f"Webhook payment.captured missing notes: payment={razorpay_payment_id}")
#         return {"status": "ignored", "reason": "missing notes"}

#     pkg_res = await db.execute(select(Package).where(Package.id == package_id))
#     package = pkg_res.scalars().first()
#     if not package:
#         logger.error(f"Webhook: package not found: package={package_id} payment={razorpay_payment_id}")
#         return {"status": "ignored", "reason": "package not found"}

#     result = await _grant_access_for_payment(
#         db=db,
#         user_id=user_id,
#         package=package,
#         razorpay_order_id=razorpay_order_id,
#         razorpay_payment_id=razorpay_payment_id,
#     )
#     return {"status": "processed", **result}


# @router.get("/history")
# async def payment_history(
#     current_user: User = Depends(get_current_user),
#     db: AsyncSession = Depends(get_db),
# ):
#     result = await db.execute(
#         select(Payment).where(Payment.user_id == current_user.id).order_by(Payment.created_at.desc())
#     )
#     payments = result.scalars().all()
#     return payments





















"""
FastAPI Payments Router  -  SMEPay version (replaces the Razorpay version).
Put this file at backend/routers/payments.py (replace the old one).

Flow (SMEPay External API v2):
  /create-order  -> SMEPay create + initiate  -> browser shows a UPI QR / UPI app buttons
  /status/{ref}  -> browser polls; the SERVER asks SMEPay for the real status
  /webhook       -> SMEPay posts the result to us; only used as a "go check" hint
  /restart/{ref} -> new QR for an expired / failed attempt of the SAME order
  /recheck       -> safety net: re-verifies the user's recent unfinished orders

Guarantees (same spirit as the Razorpay version):
1. Server-side price lookup from DB (client price never trusted)
2. The order is created by the SERVER; the browser never sees the Client Secret
3. SMEPay has no signature we can verify, so EVERY success is confirmed by asking SMEPay's
   status API server-to-server, and the paid amount must match our DB price
4. Atomic, idempotent access grant (reuses the existing grant logic, guarded by
   UNIQUE(payments.payment_id) and UNIQUE(user_access.user_id, package_id))
5. Creator-referral tracking keeps working (record_order_ref / try_record_conversion)

Concurrency notes (DB pool is 5 + 10 overflow, so this matters):
  * NO database connection is held while we wait for SMEPay. Every handler does:
    DB work -> commit/rollback (connection released) -> call SMEPay -> DB work again.
  * Each order is checked with SMEPay at most once every 2 seconds, however often it is polled.
  * Limits are per-user in the DB (not per-IP), so users behind one proxy IP are never blocked.
"""

import json
import logging
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Optional
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

import smepay_client
from auth import get_current_user
from database import get_db
from models import Package, Payment, SmepayOrder, User, UserAccess
from referral_service import record_order_ref, try_record_conversion
from schemas import CreateOrderRequest

router = APIRouter(prefix="/api/payments", tags=["payments"])
logger = logging.getLogger("payments")

REF_RE = re.compile(r"^FMJ-[A-Za-z0-9_-]{16}$")   # exactly what secrets.token_urlsafe(12) produces
VALIDATE_THROTTLE_SECONDS = 2        # max one SMEPay status call per order per 2 seconds
REUSE_WINDOW_SECONDS = 120           # double-click / refresh protection on "Pay"
MAX_ORDERS_PER_10_MIN = 10           # per user
RECHECK_WINDOW_HOURS = 24            # /recheck and /restart look at orders from the last 24 hours


# =====================================================================
# Access grant (same logic as the Razorpay version; only `gateway` and
# `amount` became parameters)
# =====================================================================
async def _grant_access_for_payment(
    db: AsyncSession,
    user_id: str,
    package: Package,
    order_ref: str,
    payment_ref: str,
    amount,
    gateway: str = "smepay",
) -> dict:
    """
    Shared by /status, /recheck and /webhook. Idempotent: calling it twice with the
    same payment_ref is always safe (checked first, and enforced by the DB unique key).
    """
    existing_payment_res = await db.execute(
        select(Payment).where(Payment.payment_id == payment_ref)
    )
    existing_payment = existing_payment_res.scalars().first()
    if existing_payment:
        # retry crediting the creator if the first attempt failed (idempotent, never raises)
        await try_record_conversion(
            existing_payment.user_id, order_ref, payment_ref, existing_payment.amount
        )
        return {"success": True, "idempotent": True, "payment_id": existing_payment.payment_id}

    try:
        now = datetime.utcnow()
        payment_record = Payment(
            id=f"pay_{uuid.uuid4().hex[:12]}",
            user_id=user_id,
            package_id=package.id,
            order_id=order_ref,
            payment_id=payment_ref,
            amount=amount,
            currency="INR",
            gateway=gateway,
            status="Successful",
            created_at=now,
        )
        db.add(payment_record)

        packages_to_grant = [package.id]
        if package.access_type == "ALL":
            # Only active packages: a retired package must not be grantable via "All Access".
            all_pkgs_res = await db.execute(select(Package).where(Package.is_active == True))  # noqa: E712
            packages_to_grant = [p.id for p in all_pkgs_res.scalars().all()]

        for pkg_id in packages_to_grant:
            existing_acc_res = await db.execute(
                select(UserAccess).where(
                    UserAccess.user_id == user_id,
                    UserAccess.package_id == pkg_id,
                )
            )
            existing_acc = existing_acc_res.scalars().first()
            if existing_acc:
                existing_acc.status = "Active"
                existing_acc.payment_id = payment_ref
                existing_acc.start_date = now
            else:
                db.add(UserAccess(
                    id=f"acc_{uuid.uuid4().hex[:12]}",
                    user_id=user_id,
                    package_id=pkg_id,
                    payment_id=payment_ref,
                    status="Active",
                    start_date=now,
                    expiry_date=None,
                    created_at=now,
                ))

        await db.commit()
        logger.info("Access granted: user=%s package=%s payment=%s", user_id, package.id, payment_ref)

        # Credit the creator ONLY now that the payment is verified and saved.
        await try_record_conversion(user_id, order_ref, payment_ref, amount)
        return {"success": True, "payment_id": payment_record.payment_id}

    except IntegrityError:
        await db.rollback()
        check = await db.execute(select(Payment).where(Payment.payment_id == payment_ref))
        if check.scalars().first():
            return {"success": True, "idempotent": True}
        logger.error("Payment conflict with no resolving row: user=%s payment=%s", user_id, payment_ref)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Please refresh and try again.")
    except Exception:
        await db.rollback()
        logger.exception("Access grant failed: user=%s payment=%s", user_id, payment_ref)
        raise HTTPException(status_code=500, detail="Could not complete the transaction. Please try again.")


# =====================================================================
# Core: settle ONE order by asking SMEPay (never trusting the caller)
# Returns 'SUCCESS' | 'FAILED' | 'CREATED' (still pending) | None (not found / not yours)
# =====================================================================
async def settle(our_ref: str, db: AsyncSession, user_id: Optional[str] = None) -> Optional[str]:
    # ---- phase 1: read + claim the right to check (short DB work) ----
    res = await db.execute(select(SmepayOrder).where(SmepayOrder.our_ref == our_ref))
    order = res.scalars().first()
    if order is None or (user_id is not None and order.user_id != user_id):
        await db.commit()  # releases the connection (read-only transaction)
        return None
    # Copy plain values first: after the connection is released we must not touch ORM objects.
    order_status = order.status
    order_pk, pay_user_id, package_id = order.id, order.user_id, order.package_id
    order_created = order.created_at
    amount = Decimal(order.amount).quantize(Decimal("0.01"))
    if order_status != "CREATED":
        await db.commit()
        return order_status

    now = datetime.utcnow()
    claim = await db.execute(
        update(SmepayOrder)
        .where(
            SmepayOrder.id == order_pk,
            SmepayOrder.status == "CREATED",
            or_(
                SmepayOrder.last_checked_at.is_(None),
                SmepayOrder.last_checked_at < now - timedelta(seconds=VALIDATE_THROTTLE_SECONDS),
            ),
        )
        .values(last_checked_at=now)
    )
    await db.commit()  # connection released here
    if claim.rowcount != 1:
        return "CREATED"  # checked very recently; the caller will poll again shortly

    # ---- phase 2: ask SMEPay (NO database connection is held) ----
    started = time.perf_counter()
    try:
        data = await smepay_client.get_status(our_ref)
    except Exception as e:
        # 404 right after creation / transient errors: just try again on the next poll
        logger.warning("SMEPay status check failed for %s after %.1fs: %s",
                       our_ref, time.perf_counter() - started, e)
        return "CREATED"
    verdict = smepay_client.interpret(data, amount, our_ref)
    # Timeline log: shows exactly when SMEPay starts reporting the payment as paid
    age = int((datetime.utcnow() - order_created).total_seconds())
    logger.info("SMEPay status order=%s age=%ds payment_status=%s amount=%s verdict=%s took=%.2fs keys=%s",
                our_ref, age, data.get("payment_status"), data.get("amount"), verdict,
                time.perf_counter() - started, sorted(data.keys()))

    # ---- phase 3: act on the verdict ----
    if verdict == "SUCCESS":
        package = await db.get(Package, package_id)
        if package is None:
            await db.rollback()
            logger.error("Paid order %s has missing package %s", our_ref, package_id)
            return "CREATED"
        try:
            await _grant_access_for_payment(
                db=db, user_id=pay_user_id, package=package,
                order_ref=our_ref, payment_ref=our_ref, amount=amount,
            )
        except Exception:
            logger.exception("Grant failed for paid order %s (will retry on next check)", our_ref)
            return "CREATED"
        await db.execute(
            update(SmepayOrder)
            .where(SmepayOrder.id == order_pk, SmepayOrder.status == "CREATED")
            .values(status="SUCCESS", paid_at=datetime.utcnow())
        )
        await db.commit()
        logger.info("Order %s PAID and unlocked, %ds after the order was created (utr=%s)",
                    our_ref, age, data.get("utr"))
        return "SUCCESS"

    if verdict == "MISMATCH":
        await db.execute(
            update(SmepayOrder)
            .where(SmepayOrder.id == order_pk, SmepayOrder.status == "CREATED")
            .values(status="FAILED")
        )
        await db.commit()
        return "FAILED"

    if verdict == "FAILED":
        # Not stored as final on purpose: the user can generate a new QR for the SAME order
        # (/restart). If it later succeeds, the webhook or /recheck will still unlock it.
        return "FAILED"

    return "CREATED"  # PENDING


# =====================================================================
# Routes
# =====================================================================
def _order_payload(our_ref: str, amount: Decimal, package: Package, init: dict, payment_url: Optional[str]) -> dict:
    return {
        "order_id": our_ref,
        "amount_in_rupees": float(amount),
        "currency": "INR",
        "package": {
            "id": package.id,
            "name": package.name,
            "slug": package.slug,
            "price": float(package.price),
        },
        "payment": _payment_payload(init, payment_url),
    }


def _payment_payload(init: dict, payment_url: Optional[str] = None) -> dict:
    intents = init.get("intents")
    return {
        "qr_code": init.get("qr_code"),            # base64 PNG
        "payment_link": init.get("payment_link"),  # generic upi:// link
        "intents": intents if isinstance(intents, dict) else {},  # UPI app -> deep link
        "expires_at": init.get("expires_at"),      # unix seconds
        "payment_url": payment_url,                # SMEPay hosted page (fallback)
    }


@router.post("/create-order")
async def create_order(
    req: CreateOrderRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Creates + initiates an order at SMEPay. Price comes from the DB; the browser sends only package_id."""
    if not smepay_client.is_configured():
        raise HTTPException(status_code=500, detail="Payment gateway is not configured correctly.")

    pkg_res = await db.execute(select(Package).where(Package.id == req.package_id))
    package = pkg_res.scalars().first()
    if not package or not package.is_active:
        await db.rollback()
        raise HTTPException(status_code=400, detail="Invalid or inactive package")

    # Copy plain values NOW. db.rollback() expires every loaded ORM object (current_user and
    # package live in this same session), and touching an expired object in async code crashes.
    now = datetime.utcnow()
    user_id, user_name, user_email, user_phone = (
        current_user.id, current_user.name, current_user.email, current_user.phone,
    )
    package = SimpleNamespace(id=package.id, name=package.name, slug=package.slug, price=package.price)

    # Already owns this package -> do not charge twice
    owned = await db.execute(
        select(UserAccess.id).where(
            UserAccess.user_id == user_id,
            UserAccess.package_id == package.id,
            UserAccess.status == "Active",
            or_(UserAccess.expiry_date.is_(None), UserAccess.expiry_date > now),
        ).limit(1)
    )
    if owned.first():
        await db.rollback()
        raise HTTPException(status_code=409, detail="You already have access to this package.")

    # Per-user abuse limit
    recent = await db.scalar(
        select(func.count(SmepayOrder.id)).where(
            SmepayOrder.user_id == user_id,
            SmepayOrder.created_at > now - timedelta(minutes=10),
        )
    )
    if (recent or 0) >= MAX_ORDERS_PER_10_MIN:
        await db.rollback()
        raise HTTPException(status_code=429, detail="Too many payment attempts. Please wait a few minutes.")

    amount = Decimal(package.price).quantize(Decimal("0.01"))

    # Double-click / refresh protection: reuse a brand-new, never-checked order
    reuse_res = await db.execute(
        select(SmepayOrder).where(
            SmepayOrder.user_id == user_id,
            SmepayOrder.package_id == package.id,
            SmepayOrder.status == "CREATED",
            SmepayOrder.smepay_slug.is_not(None),
            SmepayOrder.last_checked_at.is_(None),
            SmepayOrder.created_at > now - timedelta(seconds=REUSE_WINDOW_SECONDS),
        ).order_by(SmepayOrder.created_at.desc()).limit(1)
    )
    open_order = reuse_res.scalars().first()
    if open_order:
        reuse_ref, reuse_slug = open_order.our_ref, open_order.smepay_slug
        await db.rollback()  # release the connection before calling SMEPay
        try:
            init = await smepay_client.initiate_payment(reuse_slug)
        except Exception:
            logger.exception("SMEPay initiate (reuse) failed: user=%s", user_id)
            raise HTTPException(status_code=502, detail="Payment service is busy. Please try again in a moment.")
        return _order_payload(reuse_ref, amount, package, init, None)

    # New order row first (so a paid-but-unlinked order can always be traced)
    our_ref = "FMJ-" + secrets.token_urlsafe(12)
    order = SmepayOrder(our_ref=our_ref, user_id=user_id, package_id=package.id, amount=amount)
    db.add(order)
    await db.commit()  # connection released BEFORE we call SMEPay
    order_pk = order.id

    try:
        created = await smepay_client.create_order(our_ref, amount, user_name, user_email, user_phone)
    except Exception:
        logger.exception("SMEPay create_order failed: user=%s package=%s", user_id, package.id)
        await db.execute(
            update(SmepayOrder).where(SmepayOrder.id == order_pk, SmepayOrder.status == "CREATED")
            .values(status="FAILED")
        )
        await db.commit()
        raise HTTPException(status_code=502, detail="Payment service is busy. Please try again in a moment.")

    slug = str(created["order_slug"])
    await db.execute(update(SmepayOrder).where(SmepayOrder.id == order_pk).values(smepay_slug=slug))
    await db.commit()

    # Remember which creator link this order came from. Never raises; uses its own DB session.
    await record_order_ref(user_id, our_ref, req.ref_code)

    try:
        init = await smepay_client.initiate_payment(slug)
    except Exception:
        logger.exception("SMEPay initiate failed: order=%s", our_ref)
        raise HTTPException(status_code=502, detail="Could not start the payment. Please try again.")

    return _order_payload(our_ref, amount, package, init, created.get("payment_url"))


@router.get("/status/{ref}")
async def payment_status(
    ref: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The browser polls this. The server verifies with SMEPay; the browser is never trusted."""
    if not REF_RE.match(ref):
        raise HTTPException(status_code=404, detail="Not found")
    uid = current_user.id
    result = await settle(ref, db, user_id=uid)
    if result is None:
        raise HTTPException(status_code=404, detail="Not found")
    return {"status": result}


@router.post("/restart/{ref}")
async def restart_payment(
    ref: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """New QR / UPI links for an expired or failed attempt of the SAME order (SMEPay allows re-initiate)."""
    if not REF_RE.match(ref) or not smepay_client.is_configured():
        raise HTTPException(status_code=404, detail="Not found")

    uid = current_user.id  # plain copy: the session is released/rolled back below
    res = await db.execute(
        select(SmepayOrder.user_id, SmepayOrder.smepay_slug, SmepayOrder.status, SmepayOrder.created_at)
        .where(SmepayOrder.our_ref == ref)
    )
    row = res.first()
    await db.rollback()
    if (row is None or row.user_id != uid or row.status != "CREATED"
            or not row.smepay_slug
            or row.created_at < datetime.utcnow() - timedelta(hours=RECHECK_WINDOW_HOURS)):
        raise HTTPException(status_code=404, detail="This payment can no longer be restarted.")

    # If it was actually paid, finish it instead of showing a new QR
    if await settle(ref, db, user_id=uid) == "SUCCESS":
        return {"status": "SUCCESS"}

    try:
        init = await smepay_client.initiate_payment(row.smepay_slug)
    except Exception:
        logger.exception("SMEPay re-initiate failed: order=%s", ref)
        raise HTTPException(status_code=502, detail="Payment service is busy. Please try again in a moment.")
    return {"order_id": ref, "payment": _payment_payload(init)}


@router.post("/recheck")
async def recheck_pending(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Safety net: re-verifies this user's recent unfinished orders. The 'My Access' page calls it,
    so a payment made just before a tab closed / network dropped still unlocks.
    """
    uid = current_user.id  # plain copy: the session is rolled back below
    cutoff = datetime.utcnow() - timedelta(hours=RECHECK_WINDOW_HOURS)
    res = await db.execute(
        select(SmepayOrder.our_ref).where(
            SmepayOrder.user_id == uid,
            SmepayOrder.status == "CREATED",
            SmepayOrder.created_at > cutoff,
        ).order_by(SmepayOrder.created_at.desc()).limit(3)
    )
    refs = list(res.scalars().all())
    await db.rollback()

    unlocked = False
    for ref in refs:
        if await settle(ref, db, user_id=uid) == "SUCCESS":
            unlocked = True
    return {"checked": len(refs), "unlocked": unlocked}


@router.post("/webhook")
async def smepay_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    """
    SMEPay POSTs JSON here when an order reaches a final result:
    {ref_id (our order reference), status, transaction_id, amount, created_at, processed_at, utr}.
    It is NOT trusted: it only tells us which order to re-check. The real decision always
    comes from SMEPay's status API inside settle(). Always answers 200 with no details.
    """
    try:
        raw = await request.body()
        if 0 < len(raw) <= 10_000:
            payload = None
            try:
                payload = json.loads(raw)
            except Exception:
                try:  # form-encoded fallback
                    payload = {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "ignore")).items() if v}
                except Exception:
                    payload = None

            refs = []
            if isinstance(payload, dict):
                for key in ("ref_id", "external_reference_id", "order_id"):
                    val = payload.get(key)
                    if isinstance(val, str) and REF_RE.match(val) and val not in refs:
                        refs.append(val)
            if refs:
                res = await db.execute(
                    select(SmepayOrder.our_ref).where(SmepayOrder.our_ref.in_(refs[:3]))
                )
                found_refs = list(res.scalars().all())
                await db.rollback()
                logger.info("webhook received: refs=%s matched=%s status=%s",
                            refs, found_refs, payload.get("status") if isinstance(payload, dict) else None)
                for ref in found_refs:
                    await settle(ref, db)
    except Exception:
        logger.exception("webhook handling error")
    return {"ok": True}


@router.get("/history")
async def payment_history(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Payment).where(Payment.user_id == current_user.id).order_by(Payment.created_at.desc())
    )
    return result.scalars().all()