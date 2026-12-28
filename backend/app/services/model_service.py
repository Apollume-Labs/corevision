from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Invalid, NotFound, Unavailable
from app.infrastructure.database import lock_configuration, violated_constraint
from app.infrastructure.triton_client import Triton
from app.models.model import Model, ModelStatus
from app.models.pipeline import Pipeline
from app.schemas.model import ModelCheck, ModelCheckResult, ModelCreate, ModelResponse
from app.services.class_names import ClassNames
from app.services.pipeline_state import refuse_if_in_use


class ModelService:
    def __init__(self, db: Session, triton: Triton, class_names: ClassNames) -> None:
        self.db = db
        self.triton = triton
        self.class_names = class_names

    def create(self, data: ModelCreate) -> ModelResponse:
        name, version = data.triton_model_name, data.triton_model_version
        found = self.check(
            ModelCheck(
                triton_model_name=name, triton_model_version=version, labels_file=data.labels_file
            )
        )
        status = found.status
        if status is ModelStatus.MISSING:
            raise NotFound(
                "triton_model_not_found", f"Triton has no model '{name}' with version {version}."
            )
        if status is ModelStatus.ERROR:
            raise Unavailable("triton_model_error", f"Triton could not load the model '{name}'.")
        if found.matches is False:
            raise Invalid(
                "classes_do_not_match",
                f"The model tells {found.model_classes} classes apart, but the labels file has "
                f"{len(found.classes or [])} names. Choose the labels file of this model.",
            )
        model = Model(**data.model_dump())
        self.db.add(model)
        try:
            self.db.flush()
        except IntegrityError as error:
            self.db.rollback()
            if violated_constraint(error) != "ix_models_name":
                raise
            raise Conflict("name_taken", f"A model named '{data.name}' already exists.") from None
        # Before the commit, as somebody could delete it right after.
        response = _response(model, status)
        self.db.commit()
        return self._with_classes([response])[0]

    def check(self, data: ModelCheck) -> ModelCheckResult:
        """Holds no database connection while others answer."""
        name, version = data.triton_model_name, data.triton_model_version
        status = self.triton.model_statuses().get((name, version), ModelStatus.MISSING)
        count = None
        if status is ModelStatus.AVAILABLE:
            count = self.triton.class_count(name, version)
        names = self.class_names.of([data.labels_file])[data.labels_file]
        return ModelCheckResult(
            status=status,
            model_classes=count,
            classes=names,
            matches=None if count is None or names is None else count == len(names),
        )

    def get(self, model_id: int) -> ModelResponse:
        return self._with_status([self._find(model_id)])[0]

    def list_all(self, limit: int, offset: int) -> list[ModelResponse]:
        query = select(Model).order_by(Model.id).limit(limit).offset(offset)
        return self._with_status([*self.db.scalars(query)])

    def delete(self, model_id: int) -> None:
        lock_configuration(self.db)
        model = self._find(model_id)
        refuse_if_in_use(self.db, "model", model.name, Pipeline.model_id == model_id)
        self.db.execute(
            update(Pipeline)
            .where(Pipeline.model_id == model_id)
            .values(model_id=None, missing_model=model.name)
        )
        self.db.delete(model)
        self.db.commit()

    def _find(self, model_id: int) -> Model:
        model = self.db.get(Model, model_id)
        if model is None:
            raise NotFound("model_not_found", f"Model {model_id} does not exist.")
        return model

    def _with_status(self, models: list[Model]) -> list[ModelResponse]:
        responses = [_response(model, ModelStatus.ERROR) for model in models]
        # Give the connection back: a slow Triton must not block the rest of the API.
        self.db.rollback()
        if not responses:
            return responses
        try:
            statuses = self.triton.model_statuses()
        except Unavailable:
            return self._with_classes(responses)
        for model in responses:
            key = (model.triton_model_name, model.triton_model_version)
            model.status = statuses.get(key, ModelStatus.MISSING)
        return self._with_classes(responses)

    def _with_classes(self, responses: list[ModelResponse]) -> list[ModelResponse]:
        names = self.class_names.of(model.labels_file for model in responses)
        for model in responses:
            model.classes = names[model.labels_file]
        return responses


def _response(model: Model, status: ModelStatus) -> ModelResponse:
    columns = {column.key: getattr(model, column.key) for column in Model.__table__.columns}
    return ModelResponse(**columns, status=status)
