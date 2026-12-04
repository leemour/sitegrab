from fastapi import APIRouter

from src.api.v1 import api_logs, health

api_router = APIRouter()
api_router.include_router(health.router, tags=["health"])
api_router.include_router(api_logs.router)
