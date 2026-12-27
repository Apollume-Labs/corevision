from fastapi import APIRouter
from sqlalchemy import text

from app import __version__
from app.api.deps import DbDep, ServicesDep

router = APIRouter(prefix="/health", tags=["health"])


# These two are async: they answer even when every worker thread is busy.
@router.get("")
async def health() -> dict[str, str]:
    return {"status": "healthy", "service": "nightglass-backend"}


@router.get("/live")
async def live() -> dict[str, str]:
    """The process answers."""
    return {"status": "alive"}


@router.get("/ready")
def ready(db: DbDep, services: ServicesDep) -> dict[str, str]:
    """The API can do its work: 503 without the database. The other two are only reported."""
    db.execute(text("SELECT 1"))
    db.rollback()
    triton = "available" if services.triton.is_live() else "unavailable"
    runtime = "available" if services.live.runtime_answers else "unavailable"
    return {
        "status": "ready",
        "version": __version__,
        "database": "available",
        "triton": triton,
        "runtime": runtime,
    }


@router.get("/triton")
def triton(services: ServicesDep) -> dict[str, str]:
    """503 when Triton does not answer."""
    return {"status": "healthy", **services.triton.server_info()}
