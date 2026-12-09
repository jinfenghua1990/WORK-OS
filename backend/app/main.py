from __future__ import annotations

from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import check_db_health, get_db
from app.core.errors import register_exception_handlers
from app.core.system_models import SystemMeta
from app.modules import analytics, coffee, evidence, foundation, ledger, projects, treasury
from app.modules.business_bridge.router import router as business_bridge_router

ROADMAP_STAGES = [
    {"stage": 0, "layer": "Core", "title": "全新工程及公共框架", "acceptance": "能稳定运行", "status": "done"},
    {"stage": 1, "layer": "L1", "title": "主数据、权限、原件中心", "acceptance": "数据隔离和审计通过", "status": "done"},
    {"stage": 2, "layer": "L2", "title": "财务核算引擎", "acceptance": "借贷平衡、核销正确", "status": "done"},
    {"stage": 3, "layer": "L3", "title": "银行、发票、报销", "acceptance": "实际文件导入正确", "status": "active"},
    {"stage": 4, "layer": "L4", "title": "咖啡采购与库存", "acceptance": "FIFO、耗材扣减正确", "status": "planned"},
    {"stage": 5, "layer": "L4", "title": "咖啡销售", "acceptance": "销售导入、防重、成本正确", "status": "planned"},
    {"stage": 6, "layer": "L5", "title": "展会项目", "acceptance": "预算、费用、利润正确", "status": "planned"},
    {"stage": 7, "layer": "L5", "title": "ALSVID 对接", "acceptance": "接口及财务关联正确", "status": "planned"},
    {"stage": 8, "layer": "L6", "title": "经营分析", "acceptance": "各模块数据汇总核平", "status": "planned"},
]


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Assemble the Work-OS 2.0 modular monolith FastAPI application."""
    settings = settings_override or get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    register_exception_handlers(app)

    @app.get("/api/v1/health", tags=["system"])
    def health(db: Session = Depends(get_db)) -> dict[str, object]:
        db_ok, revision = check_db_health(db)
        meta = db.execute(select(SystemMeta).limit(1)).scalar_one_or_none()
        return {
            "status": "ok" if db_ok else "degraded",
            "app_name": settings.app_name,
            "app_version": meta.app_version if meta else settings.app_version,
            "schema_epoch": meta.schema_epoch if meta else "unknown",
            "db_ok": db_ok,
            "alembic_revision": revision,
            "storage_backend": settings.storage_backend,
            "base_currency": meta.base_currency if meta else settings.base_currency,
            "app_port": settings.app_port,
            "stage": 3,
        }

    @app.get("/api/v1/meta/roadmap", tags=["system"])
    def roadmap() -> dict[str, object]:
        return {
            "current_stage": 3,
            "stages": ROADMAP_STAGES,
            "layers": ["L1 系统基础", "L2 财务引擎", "L3 财务业务", "L4 咖啡业务", "L5 项目及外部", "L6 经营分析"],
        }

    for module_router in (
        foundation.router,
        evidence.router,
        ledger.router,
        treasury.router,
        coffee.router,
        projects.router,
        analytics.router,
        business_bridge_router,
    ):
        app.include_router(module_router)

    frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    assets_dir = frontend_dist / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    if frontend_dist.exists():
        index_html = frontend_dist / "index.html"

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa_fallback(full_path: str) -> FileResponse:
            candidate = (frontend_dist / full_path).resolve()
            if full_path and frontend_dist.resolve() in candidate.parents and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(index_html)

    return app


app = create_app()
