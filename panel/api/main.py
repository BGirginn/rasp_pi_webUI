"""
Pi Control Panel - FastAPI Application

Main entry point for the Panel API server.
"""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from collections import defaultdict, deque
import ipaddress
import os
from time import monotonic

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from config import settings
from db import init_db, close_db
from db.migrations import run_migrations
from routers import auth, resources, telemetry, logs, jobs, alerts, network, devices, admin_console, terminal, system, files, iot, archive, backup, sse, audit, manifests, notifications, projects
from desktop_login import desktop_login
from services.agent_client import agent_client
from services.alert_manager import alert_manager
from services.telemetry_collector import telemetry_collector
from services.discovery import discovery_service
from services.gdrive_backup import backup_service
from services.job_scheduler import job_scheduler
from services.resource_event_bridge import resource_event_bridge
from services.notification_service import notification_service
from services.audit_chain import audit_chain_service

# ... existing code ...

# Include routers


# Configure structured logging
structlog.configure(
    processors=[
        structlog.stdlib.filter_by_level,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.JSONRenderer()
    ],
    wrapper_class=structlog.stdlib.BoundLogger,
    context_class=dict,
    logger_factory=structlog.stdlib.LoggerFactory(),
    cache_logger_on_first_use=True,
)

logger = structlog.get_logger(__name__)

# Rate limiter
limiter = Limiter(key_func=get_remote_address)
_rate_windows = defaultdict(deque)


def _client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    forwarded_for = request.headers.get("x-forwarded-for", "")
    if peer in {"127.0.0.1", "::1"} and forwarded_for:
        candidate = forwarded_for.rsplit(",", 1)[-1].strip()
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            pass
    return peer


def _check_rate_limit(key: str, limit: int, window_seconds: int = 60) -> bool:
    now = monotonic()
    hits = _rate_windows[key]
    while hits and now - hits[0] > window_seconds:
        hits.popleft()
    if len(hits) >= limit:
        return False
    hits.append(now)
    return True


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager."""
    # Startup
    logger.info("Starting Pi Control Panel API", version="1.0.0")
    
    # Refresh paths before migrations so test/reload environments cannot migrate
    # a stale import-time location.
    settings.database_path = os.getenv("DATABASE_PATH", settings.database_path)
    settings.telemetry_db_path = os.getenv("TELEMETRY_DB_PATH", settings.telemetry_db_path)

    # Run database migrations
    await run_migrations(settings.database_path)
    
    await init_db()
    
    # Start background services (agent is optional)
    try:
        await agent_client.connect()
    except Exception as e:
        logger.warning("Agent not available, running without it", error=str(e))
    
    await alert_manager.start()
    await telemetry_collector.start()
    await discovery_service.start()
    await backup_service.start_scheduler()
    await job_scheduler.start()
    await resource_event_bridge.start()
    await notification_service.start()
    await audit_chain_service.start()

    await desktop_login.start()
    try:
        yield
    finally:
        await desktop_login.stop()

    # Shutdown
    logger.info("Shutting down Pi Control Panel API")
    await audit_chain_service.stop()
    await notification_service.stop()
    await resource_event_bridge.stop()
    await job_scheduler.stop()
    await backup_service.stop_scheduler()
    await discovery_service.stop()
    await telemetry_collector.stop()
    await alert_manager.stop()
    await agent_client.disconnect()
    await close_db()


# Create FastAPI app
app = FastAPI(
    title="Pi Control Panel API",
    description="Control panel for Raspberry Pi management",
    version="1.0.0",
    docs_url="/api/docs" if settings.api_debug else None,
    redoc_url="/api/redoc" if settings.api_debug else None,
    lifespan=lifespan,
)

# Add rate limiter
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Add CORS middleware
if settings.cors_origins_list:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


# Request logging middleware
@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Log all incoming requests."""
    start_time = datetime.now(timezone.utc)
    path = request.url.path
    client_ip = _client_ip(request)

    if path.startswith("/api/") and path not in {"/api/health"}:
        if not _check_rate_limit(f"global:{client_ip}", settings.rate_limit_per_minute):
            return JSONResponse(status_code=429, content={"detail": "Rate limit exceeded"})

    if path == "/api/auth/login":
        if not _check_rate_limit(f"login:{client_ip}", 5):
            return JSONResponse(status_code=429, content={"detail": "Too many login attempts"})

    if path == "/api/admin/console":
        if not _check_rate_limit(f"admin-console:{client_ip}", settings.rate_limit_admin_console):
            return JSONResponse(status_code=429, content={"detail": "Admin console rate limit exceeded"})
    
    response = await call_next(request)

    # Cache strategy for static content when served directly by FastAPI.
    if request.url.path.startswith("/assets/"):
        response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    elif "text/html" in response.headers.get("content-type", "").lower():
        response.headers.setdefault("Cache-Control", "no-cache, no-store, must-revalidate")
    
    duration_ms = (datetime.now(timezone.utc) - start_time).total_seconds() * 1000
    
    logger.info(
        "Request completed",
        method=request.method,
        path=request.url.path,
        status=response.status_code,
        duration_ms=round(duration_ms, 2),
        client=request.client.host if request.client else "unknown",
    )
    
    return response


# Exception handler
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Handle uncaught exceptions."""
    logger.exception("Unhandled exception", path=request.url.path, error=str(exc))
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"}
    )


# Include routers
app.include_router(auth.router, prefix="/api/auth", tags=["Authentication"])
app.include_router(resources.router, prefix="/api/resources", tags=["Resources"])
app.include_router(telemetry.router, prefix="/api/telemetry", tags=["Telemetry"])
app.include_router(logs.router, prefix="/api/logs", tags=["Logs"])
app.include_router(jobs.router, prefix="/api/jobs", tags=["Jobs"])
app.include_router(alerts.router, prefix="/api/alerts", tags=["Alerts"])
app.include_router(network.router, prefix="/api/network", tags=["Network"])
app.include_router(devices.router, prefix="/api/devices", tags=["Devices"])
app.include_router(admin_console.router, prefix="/api/admin", tags=["Admin Console"])
app.include_router(terminal.router, prefix="/api/terminal", tags=["Terminal"])
app.include_router(system.router, prefix="/api/system", tags=["System"])
app.include_router(files.router, prefix="/api/files", tags=["Files"])
app.include_router(sse.router, prefix="/api/sse", tags=["SSE"])
app.include_router(audit.router, prefix="/api/audit", tags=["Audit"])
app.include_router(manifests.router, prefix="/api/manifests", tags=["Manifests"])
app.include_router(iot.router, prefix="/api/iot", tags=["IoT"])
app.include_router(archive.router, prefix="/api/archive", tags=["Archive"])
app.include_router(backup.router, prefix="/api/backup", tags=["Backup"])
app.include_router(notifications.router, prefix="/api/notifications", tags=["Notifications"])
app.include_router(projects.router, prefix="/api/projects", tags=["Projects"])


# Health check endpoint
@app.get("/api/health")
async def health_check():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "version": "1.0.0"
    }


# Root redirect
@app.get("/api")
async def api_root():
    """API root - version info."""
    return {
        "name": "Pi Control Panel API",
        "version": "1.0.0",
        "docs": "/api/docs" if settings.api_debug else None
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.api_debug
    )


# === Static file serving for production ===
from pathlib import Path
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

# Path to UI dist folder
UI_DIST_PATH = Path(__file__).parent.parent / "ui" / "dist"

if UI_DIST_PATH.exists():
    # Serve static assets
    app.mount("/assets", StaticFiles(directory=UI_DIST_PATH / "assets"), name="assets")
    
    # Catch-all route for SPA - must be after all API routes
    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        """Serve the SPA for all non-API routes."""
        # Don't serve SPA for API routes
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        
        # Check if file exists in dist
        dist_root = UI_DIST_PATH.resolve()
        file_path = (dist_root / full_path).resolve()
        if file_path.is_relative_to(dist_root) and file_path.is_file():
            return FileResponse(file_path)
        
        # Fallback to index.html for SPA routing
        return FileResponse(UI_DIST_PATH / "index.html")
