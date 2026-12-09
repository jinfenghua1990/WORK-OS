from app.modules.treasury import service as _service  # noqa: F401 - registers L3 dual-approval hooks
from app.modules.treasury.router import router

__all__ = ["router"]
