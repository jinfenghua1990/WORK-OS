from app.modules._scaffold import build_stage_router

router = build_stage_router(
    prefix="/api/v1/analytics",
    tag="analytics",
    layer="L6",
    stage=8,
    summary="公司总览、项目利润、试算平衡、资产负债表、直接法现金流与库存分析",
)
