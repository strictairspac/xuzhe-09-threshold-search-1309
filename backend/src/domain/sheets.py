from pydantic import ValidationError

from .inputs import DIMENSIONS, Payload


class SheetError(Exception):
    """A score-sheet problem that should be returned to the caller as a conflict."""

    def __init__(self, reason: str, **detail):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def require_all_groups(revisions: dict) -> None:
    missing = [dimension for dimension in DIMENSIONS if revisions.get(dimension) is None]
    if missing:
        raise SheetError("missing_score_sheets", missing=missing)


def assemble_payload(recording_batch: str, sheets: dict, weights: dict, top_k: int | None) -> Payload:
    """Merge three sealed sheet revisions into one engine-ready payload.

    The three groups must cover exactly the same clip codes. Every sheet is
    ordered by code so the resulting payload (and therefore its checksum) is
    independent of submission order.
    """
    codes = {}
    for dimension in DIMENSIONS:
        if dimension not in sheets:
            raise SheetError("missing_score_sheets", missing=[dimension])
        codes[dimension] = [clip["code"] for clip in sheets[dimension]["clips"]]
        if len(codes[dimension]) != len(set(codes[dimension])):
            raise SheetError("duplicate_clip_codes", dimension=dimension)

    reference = DIMENSIONS[0]
    baseline = set(codes[reference])
    for dimension in DIMENSIONS[1:]:
        current = set(codes[dimension])
        if current != baseline:
            raise SheetError(
                "clip_codes_mismatch",
                reference_dimension=reference,
                dimension=dimension,
                missing=sorted(baseline - current),
                unexpected=sorted(current - baseline),
            )

    scores = {
        dimension: {clip["code"]: int(clip["score"]) for clip in sheets[dimension]["clips"]}
        for dimension in DIMENSIONS
    }
    clips = [
        {"code": code, **{dimension: scores[dimension][code] for dimension in DIMENSIONS}}
        for code in sorted(baseline)
    ]
    limit = top_k if top_k is not None else min(len(clips), 30)
    if limit > len(clips):
        raise SheetError("top_k_exceeds_clips", top_k=limit, clip_count=len(clips))
    try:
        return Payload.model_validate({
            "recording_batch": recording_batch,
            "clips": clips,
            "weights": weights,
            "top_k": limit,
        })
    except ValidationError as error:
        raise SheetError(
            "invalid_selection",
            errors=[item["msg"] for item in error.errors(include_url=False, include_input=False, include_context=False)],
        ) from error
