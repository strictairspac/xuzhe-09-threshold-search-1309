from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.domain.inputs import Payload, Weights


class BatchOrSeal(BaseModel):
    """Body for POST /api/batches.

    With ``data`` it snapshots a plain input batch (the original contract);
    without it the call seals the three current score sheets of
    ``recording_batch`` into a scheduling batch.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str | None = Field(default=None, min_length=1, max_length=100)
    data: Payload | None = None
    recording_batch: str | None = Field(default=None, min_length=1, max_length=24,
                                        pattern=r"^[A-Z0-9][A-Z0-9-]*$")
    weights: Weights | None = None
    top_k: int | None = Field(default=None, ge=1, le=30)
    request_key: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def describe_target(self):
        if (self.data is None) == (self.recording_batch is None):
            raise ValueError("provide either data or recording_batch")
        if self.data is not None and (self.weights or self.top_k or self.request_key):
            raise ValueError("weights, top_k and request_key only apply to a seal")
        if self.data is not None and self.label is None:
            raise ValueError("label is required when data is provided")
        return self


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_id: UUID
