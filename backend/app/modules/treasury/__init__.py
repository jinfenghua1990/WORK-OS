from app.modules._scaffold import build_stage_router

router = build_stage_router(
    prefix="/api/v1/treasury",
    tag="treasury",
    layer="L3",
    stage=3,
    summary="银行账户与六列流水、进销项发票、经营费用分摊、个人垫付报销与电商税务对账",
)
