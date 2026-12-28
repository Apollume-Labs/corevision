from fastapi import APIRouter

from app.api.deps import Models, ServicesDep
from app.schemas.common import Limit, Offset, PathId
from app.schemas.model import ModelCheck, ModelCheckResult, ModelCreate, ModelResponse

router = APIRouter(prefix="/api/v1/models", tags=["models"])


@router.post("", status_code=201)
def create_model(data: ModelCreate, models: Models) -> ModelResponse:
    """Register a model that Triton serves. 422 when the labels file belongs to another model."""
    return models.create(data)


@router.post("/check")
def check_model(data: ModelCheck, models: Models) -> ModelCheckResult:
    """Look at a model and its labels file without adding it. 503 when Triton does not answer."""
    return models.check(data)


@router.get("")
def list_models(models: Models, limit: Limit = 100, offset: Offset = 0) -> list[ModelResponse]:
    return models.list_all(limit, offset)


@router.get("/triton")
def list_triton_models(services: ServicesDep) -> list[str]:
    """Names in the Triton model repository. 503 when Triton does not answer."""
    return sorted({name for name, _ in services.triton.model_statuses()})


@router.get("/{model_id}")
def get_model(model_id: PathId, models: Models) -> ModelResponse:
    return models.get(model_id)


@router.delete("/{model_id}", status_code=204)
def delete_model(model_id: PathId, models: Models) -> None:
    """409 while an active pipeline uses the model."""
    models.delete(model_id)
