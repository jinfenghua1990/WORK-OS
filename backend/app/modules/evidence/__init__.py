from app.modules._scaffold import build_stage_router

router = build_stage_router(
    prefix="/api/v1/evidence",
    tag="evidence",
    layer="L1",
    stage=1,
    summary="R2/本地SHA-256原件中心与六段式人工确认导入管道",
)
