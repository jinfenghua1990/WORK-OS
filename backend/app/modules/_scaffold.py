from __future__ import annotations

from fastapi import APIRouter


def build_stage_router(*, prefix: str, tag: str, layer: str, stage: int, summary: str) -> APIRouter:
    """Create a uniform module router with a read-only stage status endpoint."""
    router = APIRouter(prefix=prefix, tags=[tag])

    @router.get("/status")
    def module_status() -> dict[str, object]:
        return {
            "module": tag,
            "layer": layer,
            "target_stage": stage,
            "status": "planned",
            "summary": summary,
        }

    return router
