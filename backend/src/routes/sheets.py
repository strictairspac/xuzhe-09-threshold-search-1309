from fastapi import APIRouter, Depends, HTTPException

from src.domain.inputs import Code
from src.domain.sheets import SheetError
from src.repositories.sheets import read_heads, read_sheet, submit_sheet
from src.schemas.sheets import SheetSubmit
from src.security.access import Actor, actor, can_write


router = APIRouter(prefix="/api/sheets", tags=["score sheets"])

STATUS = {
    "stale_sheet": 409,
    "duplicate_revision": 409,
    "unknown_dimension": 400,
}


def accept(recording_batch: str, dimension: str, body: SheetSubmit, current: Actor):
    try:
        return submit_sheet(recording_batch, dimension, body.revision,
                            [clip.model_dump() for clip in body.clips], current.email)
    except SheetError as error:
        raise HTTPException(STATUS.get(error.reason, 409), {"reason": error.reason, **error.detail}) from error


@router.post("", status_code=201)
def submit_body(body: SheetSubmit, current: Actor = Depends(can_write)):
    return accept(body.recording_batch, body.dimension, body, current)


@router.put("/{recording_batch}/{dimension}", status_code=201)
def submit(recording_batch: Code, dimension: str, body: SheetSubmit,
           current: Actor = Depends(can_write)):
    if body.recording_batch != recording_batch or body.dimension != dimension:
        raise HTTPException(422, "Path and body must describe the same sheet")
    return accept(recording_batch, dimension, body, current)


@router.get("/{recording_batch}", dependencies=[Depends(actor)])
def heads(recording_batch: Code):
    return read_heads(recording_batch)


@router.get("/{recording_batch}/{dimension}/{revision}", dependencies=[Depends(actor)])
def sheet(recording_batch: Code, dimension: str, revision: int):
    row = read_sheet(recording_batch, dimension, revision)
    if row is None:
        raise HTTPException(404, "Score sheet revision not found")
    return row
