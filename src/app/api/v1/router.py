from fastapi import APIRouter

from app.api.v1 import assets, auth, frameworks, health, remix, tasks, users

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(assets.router)
api_router.include_router(frameworks.router)
api_router.include_router(tasks.router)
api_router.include_router(remix.router)
