from fastapi import APIRouter

from app.api.v1 import (
    ads,
    analyses,
    assets,
    auth,
    banned_words,
    batches,
    bgm,
    digital_human,
    dispatches,
    editor_studio,
    frameworks,
    governance,
    health,
    media,
    products,
    prompts,
    remix,
    scripts,
    taboos,
    tasks,
    users,
    workflows,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(governance.router)
api_router.include_router(products.router)
api_router.include_router(dispatches.router)
api_router.include_router(editor_studio.router)
api_router.include_router(digital_human.router)
api_router.include_router(taboos.router)
api_router.include_router(assets.router)
api_router.include_router(analyses.router)
api_router.include_router(frameworks.router)
api_router.include_router(banned_words.router)
api_router.include_router(bgm.router)
api_router.include_router(scripts.router)
api_router.include_router(tasks.router)
api_router.include_router(remix.router)
api_router.include_router(batches.router)
api_router.include_router(ads.router)
api_router.include_router(media.router)
api_router.include_router(prompts.router)
api_router.include_router(workflows.router)
