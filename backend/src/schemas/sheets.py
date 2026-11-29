from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.domain.inputs import Code, Score, Weights

Dimension = Literal["timing", "cleanliness", "terminology"]


class SheetClip(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    code: Code
    score: Score


class SheetSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    recording_batch: Code
    dimension: Dimension
    revision: Annotated[int, Field(ge=1, le=2_147_483_647)] | None = None
    clips: Annotated[list[SheetClip], Field(min_length=1, max_length=120)] | dict[Code, Score]

    @model_validator(mode="before")
    @classmethod
    def accept_scores_alias(cls, value):
        if isinstance(value, dict) and "clips" not in value and "scores" in value:
            value = dict(value)
            value["clips"] = value.pop("scores")
        return value

    @model_validator(mode="after")
    def normalize(self):
        if isinstance(self.clips, dict):
            self.clips = [SheetClip(code=code, score=score) for code, score in self.clips.items()]
        if len({clip.code for clip in self.clips}) != len(self.clips):
            raise ValueError("clip codes must be unique")
        return self


class SealCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    recording_batch: Code
    label: str | None = Field(default=None, min_length=1, max_length=100)
    weights: Weights = Field(default_factory=lambda: Weights(timing=1, cleanliness=1, terminology=1))
    top_k: Annotated[int, Field(ge=1, le=30)] | None = None
    request_key: str | None = Field(default=None, min_length=1, max_length=64)
