"""Exhibition project domain router."""

from fastapi import APIRouter

from .router import router as exhibition_router

router = APIRouter()


@router.get("/api/v1/projects/status")
def module_status() -> dict[str, object]:
    return {
        "module": "projects",
        "layer": "L5",
        "target_stage": 6,
        "status": "active",
        "summary": "展会 / 会务项目档案、合同、预算、资金、费用、发票领取与项目结算",
    }


router.include_router(exhibition_router)

__all__ = ["router"]
