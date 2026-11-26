"""ALPHA Main FastAPI Application"""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse

from app.core.config import settings
from app.core.logging import setup_logging, get_logger
from app.core import (
    db_manager,
    vector_store,
    ws_manager,
)
from app.services import (
    stt_service,
    tts_service,
    llm_service,
    desktop_service,
    ha_service,
    metrics_service,
    memory_service,
    agent_service,
)
from app.api import api_router, ws_router

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager."""
    # Startup
    logger.info("alpha_starting", version=settings.system.version)
    
    # Setup logging
    setup_logging()
    
    # Initialize core services
    await db_manager.initialize()
    await vector_store.initialize()
    await memory_service.initialize()
    
    # Initialize AI services
    await stt_service.initialize()
    await tts_service.initialize()
    await llm_service.initialize()
    
    # Initialize platform services
    await desktop_service.initialize()
    await ha_service.initialize()
    await metrics_service.initialize()
    
    # Start background tasks
    await ws_manager.start_broadcast_loop()
    await metrics_service.start()
    await memory_service.start()
    
    logger.info("alpha_started")
    
    yield
    
    # Shutdown
    logger.info("alpha_shutting_down")
    
    await memory_service.stop()
    await metrics_service.stop()
    await ws_manager.stop_broadcast_loop()
    
    await ha_service.shutdown()
    await llm_service.shutdown()
    await tts_service.shutdown()
    await stt_service.shutdown()
    
    await db_manager.close()
    
    logger.info("alpha_stopped")


# Create FastAPI app
app = FastAPI(
    title="ALPHA Neural Interface API",
    description="Personal AI Assistant Backend - Voice, Desktop Control, Home Automation",
    version=settings.system.version,
    docs_url="/docs" if settings.system.debug else None,
    redoc_url="/redoc" if settings.system.debug else None,
    lifespan=lifespan,
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.api.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Request logging middleware
@app.middleware("http")
async def log_requests(request: Request, call_next):
    start_time = asyncio.get_event_loop().time()
    response = await call_next(request)
    process_time = asyncio.get_event_loop().time() - start_time
    
    logger.info(
        "http_request",
        method=request.method,
        path=request.url.path,
        status_code=response.status_code,
        duration_ms=round(process_time * 1000, 2),
    )
    
    response.headers["X-Process-Time"] = str(process_time)
    return response


# Include API routes
app.include_router(api_router, prefix="/api/v1")
app.include_router(ws_router)


# Health check at root
@app.get("/healthz")
async def healthz():
    return {"status": "ok", "service": "ALPHA"}


# Serve frontend
possible_frontend_dirs = [
    Path(settings.frontend.directory),
    Path(__file__).resolve().parent.parent.parent / "frontend" / "public",
    Path.cwd() / "frontend" / "public",
    Path.cwd() / "public",
]
frontend_dir = next((p for p in possible_frontend_dirs if p.exists() and (p / "index.html").exists()), None)

if frontend_dir:
    app.mount("/assets", StaticFiles(directory=frontend_dir), name="assets")
    
    @app.get("/", response_class=HTMLResponse)
    async def serve_frontend():
        index_file = frontend_dir / "index.html"
        return FileResponse(index_file)
    
    @app.get("/{path:path}")
    async def serve_spa(path: str):
        """SPA fallback - serve index.html for all non-API routes."""
        if path == "healthz" or path.startswith("api/") or path.startswith("ws"):
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="Not found")
        
        index_file = frontend_dir / "index.html"
        return FileResponse(index_file)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host=settings.api.host,
        port=settings.api.port,
        reload=settings.system.debug,
        log_level=settings.logging.level.lower(),
    )