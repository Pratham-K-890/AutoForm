"""AutoForm – FastAPI application entry point."""

import io
import os
import zipfile
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from .config import settings
from .forms.extension_routes import router as extension_router
from .forms.web_routes import limiter, router as web_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not settings.APP_URL.startswith("http://localhost"):
        settings.validate_production()
    yield


# ── App ───────────────────────────────────────────────────────────────────────

app = FastAPI(
    title="AutoForm",
    description="Answer Google Forms with a council of LLMs. You review and submit.",
    version="2.0.0",
    lifespan=lifespan,
)

# The rate limiter (see forms/web_routes.py) protects the AI endpoints: there are no accounts
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# CORS — the web page is served from the same origin as the API. The extension is allowed
# through its host_permissions. In local development the extension's origin is also allowed.
_origins = [settings.APP_URL]
_origin_regex = None
if settings.APP_URL.startswith("http://localhost"):
    _origins.append("http://localhost:5173")  # Vite dev server
    _origin_regex = r"chrome-extension://.*"

app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_origin_regex=_origin_regex,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next) -> Response:
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    if not settings.APP_URL.startswith("http://localhost"):
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


# ── Routers ───────────────────────────────────────────────────────────────────

app.include_router(web_router)
app.include_router(extension_router)

# ── Health ────────────────────────────────────────────────────────────────────


@app.get("/health", include_in_schema=False)
def health():
    return {"status": "ok"}


# ── Static files / frontend ───────────────────────────────────────────────────

FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")

app.mount(
    "/static",
    StaticFiles(directory=os.path.join(FRONTEND_DIR, "static")),
    name="static",
)


@app.get("/", include_in_schema=False)
def serve_index():
    return FileResponse(os.path.join(FRONTEND_DIR, "index.html"))


@app.get("/details", include_in_schema=False)
def serve_details():
    return FileResponse(os.path.join(FRONTEND_DIR, "details.html"))


@app.get("/dashboard.html", include_in_schema=False)
def old_dashboard():
    # The dashboard no longer exists; keep old bookmarks working
    return RedirectResponse("/")


@app.get("/extension.zip", include_in_schema=False)
def download_extension():
    extension_dir = os.path.join(os.path.dirname(__file__), "..", "extension")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, _, files in os.walk(extension_dir):
            for fname in files:
                full_path = os.path.join(root, fname)
                arcname = os.path.relpath(full_path, extension_dir)
                zf.write(full_path, arcname)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": "attachment; filename=autoform-extension.zip"},
    )