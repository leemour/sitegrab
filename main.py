from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from src.api.v1.router import api_router
from src.core.config import data_home, settings
from src.core.exception_handlers import (
    general_exception_handler,
    http_exception_handler,
    starlette_exception_handler,
    validation_exception_handler,
)
from src.core.logging import get_logger, setup_logging
from src.db import init_db
from src.middleware.correlation import CorrelationMiddleware
from src.middleware.request_logging import RequestLoggingMiddleware
from src.viewer.routes import router as viewer_router
from starlette.exceptions import HTTPException as StarletteHTTPException

setup_logging()
logger = get_logger()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    logger.info("Initializing database")
    await init_db()
    yield


app = FastAPI(
    title=settings.app_name,
    lifespan=lifespan,
    version="0.1.0",
    exception_handlers={
        HTTPException: http_exception_handler,
        StarletteHTTPException: starlette_exception_handler,
        RequestValidationError: validation_exception_handler,
        Exception: general_exception_handler,
    },
)


app.add_middleware(RequestLoggingMiddleware)
app.add_middleware(CorrelationMiddleware)

app.include_router(api_router, prefix="/v1")
app.include_router(viewer_router)
app.state.data_dir = data_home()


@app.get("/health")
async def health_check():
    logger.debug("Health check endpoint called")
    return {"status": "healthy"}
