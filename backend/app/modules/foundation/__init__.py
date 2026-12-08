from app.modules._scaffold import build_stage_router

router = build_stage_router(
    prefix="/api/v1/foundation",
    tag="foundation",
    layer="L1",
    stage=1,
    summary="登录认证、RBAC权限、审计日志、主体、业务线、往来单位、币种、计量单位与税率字典",
)
