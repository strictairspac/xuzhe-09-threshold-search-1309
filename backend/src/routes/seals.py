from fastapi import APIRouter, Depends, HTTPException, Query, Response

from src.domain.inputs import Code
from src.domain.sheets import SheetError
from src.repositories.seals import active, list_seals, seal
from src.schemas.sheets import SealCreate
from src.security.access import Actor, actor, can_write


router = APIRouter(prefix="/api/seals", tags=["scheduling batches"])
schedule = APIRouter(prefix="/api/schedule", tags=["scheduling batches"])

SEAL_STATUS = {
    "missing_score_sheets": 409,
    "clip_codes_mismatch": 409,
    "duplicate_clip_codes": 409,
    "top_k_exceeds_clips": 422,
    "invalid_selection": 422,
    "request_key_reused": 409,
}


def failure(error: SheetError) -> HTTPException:
    return HTTPException(SEAL_STATUS.get(error.reason, 409), {"reason": error.reason, **error.detail})


def perform(body: SealCreate, response: Response, current: Actor):
    try:
        value, created, scheduled = seal(
            body.recording_batch, body.label, body.weights.model_dump(),
            body.top_k, body.request_key, current.email,
        )
    except SheetError as error:
        raise failure(error) from error
    response.status_code = 201 if created else 200
    return {**value, "created": created, "scheduled": scheduled}


@router.post("", status_code=201)
def create(body: SealCreate, response: Response, current: Actor = Depends(can_write)):
    return perform(body, response, current)


@router.get("/{recording_batch}", dependencies=[Depends(actor)])
def history(recording_batch: Code, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return list_seals(recording_batch, limit, offset)


@schedule.get("/{recording_batch}", dependencies=[Depends(actor)])
def current(recording_batch: Code):
    return require_active(recording_batch)


@schedule.get("", dependencies=[Depends(actor)])
def current_query(recording_batch: Code = Query(...)):
    return require_active(recording_batch)


def require_active(recording_batch: str) -> dict:
    value = active(recording_batch)
    if value is None:
        raise HTTPException(404, "No sealed batch is scheduled for this recording batch")
    return value
