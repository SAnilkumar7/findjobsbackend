

# import os
# import asyncio
# from contextlib import asynccontextmanager
# from pathlib import Path
# from dotenv import load_dotenv

# # Must run BEFORE the imports below, because database.py and auth.py read env vars on import
# load_dotenv(Path(__file__).resolve().parent / ".env")

# from fastapi import FastAPI
# from fastapi.middleware.cors import CORSMiddleware
# from fastapi.middleware.gzip import GZipMiddleware
# from slowapi import _rate_limit_exceeded_handler
# from slowapi.errors import RateLimitExceeded
# from database import init_db, delete_expired_jobs
# # Top-level auth.py (JWT module). Only the name "limiter" is imported,
# # so it does not clash with "from routers import auth" below.
# from auth import limiter
# from routers import auth, packages, jobs, payments, access, admin, otp, password_reset, referrals  # ADDED referrals


# async def _expiry_loop():
#     """Deletes jobs whose deadline has passed, once every hour."""
#     while True:
#         try:
#             deleted = await delete_expired_jobs()
#             if deleted:
#                 print(f"Deleted {deleted} expired job(s)")
#         except Exception as e:
#             print("Expired-job cleanup failed:", e)
#         await asyncio.sleep(3600)


# @asynccontextmanager
# async def lifespan(app: FastAPI):
#     # Startup (replaces the old @app.on_event("startup") handler)
#     await init_db()
#     task = asyncio.create_task(_expiry_loop())
#     yield
#     task.cancel()


# app = FastAPI(
#     title="Paid Job-Access Platform API",
#     description="High-performance async FastAPI backend with PostgreSQL and Razorpay integration",
#     version="1.0.0",
#     lifespan=lifespan,
# )

# # Rate limiting (limits are applied per endpoint with @limiter.limit(...) in the routers)
# app.state.limiter = limiter
# app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# # Compress large responses (job lists with poster images)
# app.add_middleware(GZipMiddleware, minimum_size=1000)

# origins = [
#     "https://findmyjobs.in",
#     "http://localhost:3000",
#     "http://127.0.0.1:3000",
# ]
# app_url = os.getenv("APP_URL")
# if app_url:
#     origins.append(app_url.rstrip("/"))

# app.add_middleware(
#     CORSMiddleware,
#     allow_origins=origins,
#     allow_credentials=True,
#     allow_methods=["*"],
#     allow_headers=["*"],
# )

# app.include_router(auth.router)
# app.include_router(packages.router)
# app.include_router(jobs.router)
# app.include_router(payments.router)
# app.include_router(access.router)
# app.include_router(admin.router)
# app.include_router(otp.router)
# app.include_router(password_reset.router)
# app.include_router(referrals.public_router)   # ADDED
# app.include_router(referrals.admin_router)    # ADDED


# # GET and HEAD both allowed: UptimeRobot's free plan checks with HEAD.
# # No DB query here on purpose, so pings never wake Neon.
# @app.api_route("/api/health", methods=["GET", "HEAD"])
# async def health_check():
#     return {"status": "ok", "service": "jobaccess-fastapi"}






import os
import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from dotenv import load_dotenv

# Must run BEFORE the imports below, because database.py and auth.py read env vars on import
load_dotenv(Path(__file__).resolve().parent / ".env")

from fastapi import FastAPI, Request  # CHANGED: added Request
from fastapi.responses import JSONResponse  # ADDED
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from database import init_db, delete_expired_jobs
# Top-level auth.py (JWT module). Only the name "limiter" is imported,
# so it does not clash with "from routers import auth" below.
from auth import limiter
import smepay_client  # ADDED (SMEPay payments): closed cleanly on shutdown
from routers import auth, packages, jobs, payments, access, admin, otp, password_reset, referrals  # ADDED referrals

logger = logging.getLogger(__name__)  # ADDED


async def _expiry_loop():
    """Deletes jobs whose deadline has passed, once every hour."""
    while True:
        try:
            deleted = await delete_expired_jobs()
            if deleted:
                print(f"Deleted {deleted} expired job(s)")
        except Exception as e:
            print("Expired-job cleanup failed:", e)
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup (replaces the old @app.on_event("startup") handler)
    await init_db()
    task = asyncio.create_task(_expiry_loop())
    yield
    task.cancel()
    await smepay_client.close_client()  # ADDED (SMEPay payments)


# Show INFO lines from the payment code (status timeline, webhook arrivals); everything else stays quiet.
logging.basicConfig(level=logging.WARNING)
for _name in ("payments", "smepay", "referrals"):
    logging.getLogger(_name).setLevel(logging.INFO)

app = FastAPI(
    title="Paid Job-Access Platform API",
    description="High-performance async FastAPI backend with PostgreSQL and SMEPay integration",
    version="1.0.0",
    lifespan=lifespan,
)

# Rate limiting (limits are applied per endpoint with @limiter.limit(...) in the routers)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


# ADDED: turns unexpected crashes into a JSON 500 INSIDE the CORS layer, so the browser
# sees the real 500 instead of a misleading CORS error. Must be added BEFORE GZip and CORS.
@app.middleware("http")
async def catch_unhandled(request: Request, call_next):
    try:
        return await call_next(request)
    except Exception:
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse({"detail": "Internal server error"}, status_code=500)


# Compress large responses (job lists with poster images)
app.add_middleware(GZipMiddleware, minimum_size=1000)

origins = [
    "https://findmyjobs.in",
    "https://www.findmyjobs.in",  # ADDED: remove if you don't serve the site on www
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]
app_url = os.getenv("APP_URL")
if app_url:
    origins.append(app_url.rstrip("/"))

# Added LAST so it is the outermost layer and every response (including errors) gets CORS headers
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(packages.router)
app.include_router(jobs.router)
app.include_router(payments.router)
app.include_router(access.router)
app.include_router(admin.router)
app.include_router(otp.router)
app.include_router(password_reset.router)
app.include_router(referrals.public_router)   # ADDED
app.include_router(referrals.admin_router)    # ADDED


# GET and HEAD both allowed: UptimeRobot's free plan checks with HEAD.
# No DB query here on purpose, so pings never wake Neon.
@app.api_route("/api/health", methods=["GET", "HEAD"])
async def health_check():
    return {"status": "ok", "service": "jobaccess-fastapi"}