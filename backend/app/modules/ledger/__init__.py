from app.modules._scaffold import build_stage_router

router = build_stage_router(
    prefix="/api/v1/ledger",
    tag="ledger",
    layer="L2",
    stage=2,
    summary="会计科目、双分录凭证引擎、AR/AP子账、核销汇兑、双人复核与期间关账",
)
