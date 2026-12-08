from app.modules._scaffold import build_stage_router

router = build_stage_router(
    prefix="/api/v1/projects",
    tag="projects",
    layer="L5",
    stage=6,
    summary="展会项目预算、样品FIFO追踪，以及阶段7启用的ALSVID外部接口契约",
)
