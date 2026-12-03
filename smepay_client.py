"""
smepay_client.py  (NEW file -> put in backend/ next to main.py)

Async client for the SMEPay External API (v2), written from the field names and paths of
SMEPay's OFFICIAL SDK (pypi.org/project/smepay, github.com/Typof-Technologies-Pvt-Ltd):

    POST /api/external/auth            {client_id, client_secret}      -> {access_token, expires_in}
    POST /api/external/order/create    {client_id, amount, order_id, callback_url, customer_details}
                                       -> {order_slug, order_id, ref_id, payment_url, payment_status, ...}
    POST /api/external/order/initiate  {client_id, slug}
                                       -> {payment_link, qr_code (base64 PNG), intents, expires_at, ...}
    POST /api/external/order/status    {client_id, external_reference_id}
                                       -> {payment_status, amount, utr, external_reference_id, ...}

Built for many simultaneous users:
  * ONE shared httpx.AsyncClient (connection pooling).
  * Access token cached and refreshed under a lock (no "token stampede").
  * A semaphore caps in-flight calls to SMEPay, so bursts wait in line instead of failing.
  * Network errors / 429 / 5xx are retried for the READ-ONLY status call (and once for initiate).
    create_order is never retried automatically (it could create duplicate orders).
  * asyncio primitives are created lazily inside the running loop (safe on every Python version).
"""
import asyncio
import logging
import os
import re
import time
from decimal import Decimal
from typing import Optional

import httpx

log = logging.getLogger("smepay")

_state = {"client": None, "sem": None, "lock": None}
_token = {"value": None, "exp": 0.0}


class SMEPayError(Exception):
    def __init__(self, code: str, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code

    def __str__(self) -> str:
        if self.status_code is not None:
            return f"{self.code} (HTTP {self.status_code}): {self.message}"
        return f"{self.code}: {self.message}"


def _cfg(name: str) -> str:
    return (os.getenv(name) or "").strip()


def is_configured() -> bool:
    return all(
        _cfg(n)
        for n in ("SMEPAY_CLIENT_ID", "SMEPAY_CLIENT_SECRET", "SMEPAY_BASE_URL", "SMEPAY_CALLBACK_URL")
    )


def _base() -> str:
    return _cfg("SMEPAY_BASE_URL").rstrip("/")


def is_staging() -> bool:
    """True only for SMEPay's TEST host. Test-mode statuses are accepted ONLY here."""
    return "staging.smepay.in" in _base()


def _get_client() -> httpx.AsyncClient:
    if _state["client"] is None:
        kwargs = {}
        proxy = _cfg("SMEPAY_PROXY_URL")
        if proxy:
            # SMEPay only accepts calls from whitelisted IPs. If your host has no fixed outbound IP,
            # set SMEPAY_PROXY_URL to a static-IP proxy (e.g. http://user:pass@host:port).
            # ONLY SMEPay traffic uses it; your database and everything else are unaffected.
            kwargs["proxy"] = proxy
        _state["client"] = httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=5.0),
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=50),
            **kwargs,
        )
    return _state["client"]


def _get_sem() -> asyncio.Semaphore:
    if _state["sem"] is None:
        _state["sem"] = asyncio.Semaphore(int(_cfg("SMEPAY_MAX_INFLIGHT") or "40"))
    return _state["sem"]


def _get_lock() -> asyncio.Lock:
    if _state["lock"] is None:
        _state["lock"] = asyncio.Lock()
    return _state["lock"]


async def close_client() -> None:
    if _state["client"] is not None:
        await _state["client"].aclose()
        _state["client"] = None


# ---------------------------------------------------------------- response handling
def _parse(resp: httpx.Response, path: str) -> dict:
    try:
        data = resp.json()
    except ValueError:
        raise SMEPayError("invalid_response", f"non-JSON reply for {path}", resp.status_code)
    if resp.status_code < 200 or resp.status_code >= 300:
        body = data if isinstance(data, dict) else {}
        code = body.get("error") if isinstance(body.get("error"), str) and body.get("error") else "api_error"
        msg = body.get("message") if isinstance(body.get("message"), str) and body.get("message") else f"HTTP {resp.status_code}"
        if code == "ip_not_whitelisted":
            log.error("SMEPay blocked this server's public IP (%s). Add the IP to the whitelist in the "
                      "SMEPay dashboard (API Integrations), or route SMEPay calls through a static-IP "
                      "proxy with SMEPAY_PROXY_URL.", msg[:100])
        raise SMEPayError(code, msg[:200], resp.status_code)
    if not isinstance(data, dict):
        raise SMEPayError("invalid_response", f"reply for {path} was not a JSON object", resp.status_code)
    return data


# ---------------------------------------------------------------- auth
async def _get_token(force: bool = False) -> str:
    if not force and _token["value"] and time.time() < _token["exp"] - 60:
        return _token["value"]
    async with _get_lock():
        # another request may have refreshed it while we waited for the lock
        if not force and _token["value"] and time.time() < _token["exp"] - 60:
            return _token["value"]
        started = time.time()
        resp = await _get_client().post(
            f"{_base()}/api/external/auth",
            json={"client_id": _cfg("SMEPAY_CLIENT_ID"), "client_secret": _cfg("SMEPAY_CLIENT_SECRET")},
        )
        data = _parse(resp, "/api/external/auth")
        tok = data.get("access_token")
        expires_in = data.get("expires_in")
        if not isinstance(tok, str) or not tok or not isinstance(expires_in, (int, float)) or expires_in <= 0:
            raise SMEPayError("invalid_response", "auth reply had no access token", resp.status_code)
        _token["value"] = tok
        _token["exp"] = started + float(expires_in)
        return tok


async def _send(path: str, body: dict, timeout: Optional[float] = None) -> httpx.Response:
    full = {**body, "client_id": _cfg("SMEPAY_CLIENT_ID")}
    extra = {"timeout": timeout} if timeout else {}
    async with _get_sem():
        resp: Optional[httpx.Response] = None
        for attempt in range(2):
            token = await _get_token(force=(attempt == 1))
            resp = await _get_client().post(
                f"{_base()}{path}", json=full, headers={"Authorization": f"Bearer {token}"}, **extra
            )
            if resp.status_code != 401:  # 401 once -> log in again and retry the call once
                return resp
        return resp  # type: ignore[return-value]


async def _post(path: str, body: dict, retries: int, timeout: Optional[float] = None) -> dict:
    last: Exception = SMEPayError("network_error", f"request to {path} failed")
    for attempt in range(retries + 1):
        try:
            resp = await _send(path, body, timeout)
        except httpx.TransportError as e:
            last = SMEPayError("network_error", f"could not reach SMEPay ({path}): {type(e).__name__}")
        else:
            if resp.status_code == 429 or resp.status_code >= 500:
                last = SMEPayError("upstream_busy", f"SMEPay busy ({path})", resp.status_code)
            else:
                return _parse(resp, path)  # success, or a 4xx we must NOT retry (raises)
        if attempt < retries:
            await asyncio.sleep(0.4 * (2 ** attempt))
    raise last


# ---------------------------------------------------------------- public API
def _mobile_digits(phone: Optional[str]) -> Optional[str]:
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 10 else None


async def create_order(our_ref: str, amount: Decimal, name: str, email: str, phone: Optional[str]) -> dict:
    """Creates the order at SMEPay. `amount` comes from OUR database. Returns the reply (has order_slug)."""
    customer = {"name": name or "Customer"}
    if email:
        customer["email"] = email
    mobile = _mobile_digits(phone)
    if mobile:
        customer["mobile"] = mobile
    body = {
        "amount": f"{amount:.2f}",          # string, in rupees (per the SDK)
        "order_id": our_ref,                # our reference; unique per order
        "callback_url": _cfg("SMEPAY_CALLBACK_URL"),
        "customer_details": customer,       # email or mobile is required
    }
    data = await _post("/api/external/order/create", body, retries=0)
    if not data.get("order_slug"):
        raise SMEPayError("invalid_response", "create-order reply had no order_slug")
    return data


async def initiate_payment(slug: str) -> dict:
    """Starts the payment: returns payment_link, qr_code (base64 PNG), intents, expires_at."""
    data = await _post("/api/external/order/initiate", {"slug": slug}, retries=1)
    if not (data.get("qr_code") or data.get("payment_link") or data.get("intents")):
        raise SMEPayError("invalid_response", "initiate reply had no QR / payment link")
    return data


async def get_status(our_ref: str) -> dict:
    """Server-to-server payment status for our order reference (read-only, safe to retry)."""
    # Short timeout + one retry: a slow SMEPay reply must never block a payment check for a minute.
    # (The browser asks again every 2 seconds anyway.)
    return await _post("/api/external/order/status", {"external_reference_id": our_ref}, retries=1, timeout=8.0)


_SUCCESS = {"SUCCESS", "SETTLED"}
_FAILED = {"FAILED", "EXPIRED", "REFUNDED", "REFUND_PENDING"}


def interpret(data: dict, expected_amount: Decimal, our_ref: str) -> str:
    """
    Turns SMEPay's status reply into: 'SUCCESS' | 'FAILED' | 'PENDING' | 'MISMATCH'.
    Conservative on purpose: anything not clearly recognised is PENDING, never SUCCESS.
    """
    if data.get("status") is False:
        return "PENDING"

    ext = data.get("external_reference_id")
    if ext is not None and str(ext) != our_ref:
        log.critical("status reply is for a different order: got=%s expected=%s", ext, our_ref)
        return "PENDING"

    status = str(data.get("payment_status") or "").strip().upper()
    if status.startswith("TEST_"):
        # Test-mode statuses (TEST_SUCCESS ...) are only honoured on SMEPay's staging host,
        # so a test-mode account can never unlock anything on production.
        if not is_staging():
            return "PENDING"
        status = status[5:]

    if status in _SUCCESS:
        paid = data.get("amount")
        if paid is None:
            log.warning("status reply for %s says paid but has no amount; cannot verify yet", our_ref)
            return "PENDING"  # never unlock without confirming the amount; the next check retries
        try:
            if abs(Decimal(str(paid)) - Decimal(expected_amount)) > Decimal("0.01"):
                log.critical("AMOUNT MISMATCH order=%s paid=%s expected=%s", our_ref, paid, expected_amount)
                return "MISMATCH"
        except Exception:
            return "PENDING"
        return "SUCCESS"
    if status in _FAILED:
        return "FAILED"
    return "PENDING"