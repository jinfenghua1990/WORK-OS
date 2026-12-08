from app.modules._scaffold import build_stage_router

router = build_stage_router(
    prefix="/api/v1/coffee",
    tag="coffee",
    layer="L4",
    stage=4,
    summary="咖啡纯V2：货品耗材主档、采购到货、不可变FIFO、盘点与31列销售明细账",
)
