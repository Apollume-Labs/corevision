from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.api.deps import ServicesDep
from app.extensions.manager import SCRIPT, State

router = APIRouter(prefix="/api/v1/extensions", tags=["extensions"])


class ExtensionResponse(BaseModel):
    name: str
    version: str | None = Field(description="null: it could not be loaded")
    state: State
    problem: str | None = Field(description="Why it is not used")
    script: str | None = Field(description="Its part of the dashboard, relative to the dashboard")


@router.get("")
async def list_extensions(services: ServicesDep) -> list[ExtensionResponse]:
    """The installed extensions, also those that could not be loaded. The API cannot add any."""
    return [
        ExtensionResponse(
            name=each.name,
            version=each.version,
            state=each.state,
            problem=each.problem,
            script=f"extensions/{each.name}/{SCRIPT}"
            if each.files and each.state is State.ACTIVE
            else None,
        )
        for each in services.extensions.all
    ]
