from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from src.domain.sheets import SheetError
from src.repositories.batches import create_batch, list_batches, read_batch
from src.repositories.seals import seal
from src.routes.seals import failure
from src.schemas.jobs import BatchOrSeal
from src.security.access import Actor, actor, can_write


router = APIRouter(prefix="/api/batches", tags=["inputs"])


@router.get("", dependencies=[Depends(actor)])
def batches(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return {"items": list_batches(limit, offset), "limit": limit, "offset": offset}


@router.get("/{batch_id}", dependencies=[Depends(actor)])
def batch(batch_id: UUID):
    value = read_batch(str(batch_id))
    if value is None:
        raise HTTPException(404, "Input batch not found")
    return value


@router.post("", status_code=201)
def create(body: BatchOrSeal, response: Response, current: Actor = Depends(can_write)):
    if body.data is not None:
        response.status_code = 201
        return create_batch(body.label, body.data.model_dump(mode="json"), current.email)
    try:
        value, created, scheduled = seal(
            body.recording_batch, body.label,
            body.weights.model_dump() if body.weights else {"timing": 1, "cleanliness": 1, "terminology": 1},
            body.top_k, body.request_key, current.email,
        )
    except SheetError as error:
        raise failure(error) from error
    response.status_code = 201 if created else 200
    return {**value, "created": created, "scheduled": scheduled}
