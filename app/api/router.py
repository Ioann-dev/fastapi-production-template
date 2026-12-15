from fastapi import APIRouter

from app.api.routes import auth, health, tasks, users

api_router = APIRouter()
api_router.include_router(health.router)

v1_router = APIRouter(prefix="/api/v1")
v1_router.include_router(auth.router)
v1_router.include_router(users.router)
v1_router.include_router(tasks.router)
api_router.include_router(v1_router)
