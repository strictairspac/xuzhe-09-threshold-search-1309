from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.constants import Action
from src.database import engine
from src.domain.inputs import DIMENSIONS
from src.domain.sheets import SheetError
from src.encoding import checksum, new_id, now_ms
from src.models import score_sheets, sheet_heads
from src.repositories.audit import record
from src.repositories.seed import insert_if_missing

HEADS = {dimension: getattr(sheet_heads.c, f"{dimension}_revision") for dimension in DIMENSIONS}


def _ensure_head(connection, recording_batch: str) -> None:
    insert_if_missing(connection, sheet_heads, {
        "recording_batch": recording_batch,
        **{f"{dimension}_revision": None for dimension in DIMENSIONS},
        "updated_at_ms": now_ms(),
    }, "recording_batch")


def _lock_head(connection, recording_batch: str) -> dict:
    """Lock the head row so concurrent submissions get consecutive revisions."""
    _ensure_head(connection, recording_batch)
    row = connection.execute(
        select(sheet_heads).where(sheet_heads.c.recording_batch == recording_batch).with_for_update()
    ).mappings().one()
    return dict(row)


def read_head_snapshot(connection, recording_batch: str) -> dict:
    """Read all three heads as one point-in-time snapshot.

    sheet_heads stores the three revisions in a single row, so one plain
    SELECT returns a coherent triple even while groups keep submitting. The
    statement takes no locks and writes nothing, so a seal never blocks or
    delays a group handing in a sheet. Revisions are immutable, so the three
    sheets fetched at these revisions are the exact same point in time.
    """
    row = connection.execute(
        select(sheet_heads).where(sheet_heads.c.recording_batch == recording_batch)
    ).mappings().first()
    if row is not None:
        return dict(row)
    return {"recording_batch": recording_batch,
            **{f"{dimension}_revision": None for dimension in DIMENSIONS},
            "updated_at_ms": None}


def submit_sheet(recording_batch: str, dimension: str, revision: int | None,
                 clips: list[dict], actor: str) -> dict:
    """Append an immutable revision for one group and advance its head.

    The head row is locked so concurrent submissions get consecutive revisions,
    and a revision that is not newer than the current head is refused instead
    of overwriting the correction that came in first.
    """
    if dimension not in HEADS:
        raise SheetError("unknown_dimension", dimension=dimension)
    ordered = sorted(({"code": clip["code"], "score": int(clip["score"])} for clip in clips),
                     key=lambda clip: clip["code"])
    with engine.begin() as connection:
        head = _lock_head(connection, recording_batch)[f"{dimension}_revision"] or 0
        stamp = checksum({"dimension": dimension, "clips": ordered})
        if revision is None:
            revision = head + 1
        elif revision <= head:
            previous = connection.execute(select(score_sheets).where(
                score_sheets.c.recording_batch == recording_batch,
                score_sheets.c.dimension == dimension,
                score_sheets.c.revision == revision,
            )).mappings().first()
            if previous is not None and previous["checksum"] == stamp:
                # Same content retried: return the stored revision unchanged.
                return {
                    "recording_batch": recording_batch, "dimension": dimension,
                    "revision": revision, "checksum": stamp,
                    "clip_count": len(previous["clips"]), "submitted_by": previous["submitted_by"],
                }
            raise SheetError("stale_sheet", dimension=dimension, revision=revision, current_revision=head)
        row = {
            "id": new_id(), "recording_batch": recording_batch, "dimension": dimension,
            "revision": revision, "checksum": stamp,
            "clips": ordered, "submitted_by": actor, "created_at_ms": now_ms(),
        }
        try:
            connection.execute(score_sheets.insert().values(**row))
        except IntegrityError as error:
            raise SheetError("duplicate_revision", dimension=dimension, revision=revision) from error
        connection.execute(sheet_heads.update().where(
            sheet_heads.c.recording_batch == recording_batch
        ).values(**{f"{dimension}_revision": revision, "updated_at_ms": now_ms()}))
        record(connection, actor, Action.SHEET, row["id"])
    return {
        "recording_batch": recording_batch, "dimension": dimension, "revision": revision,
        "checksum": row["checksum"], "clip_count": len(ordered), "submitted_by": actor,
    }


def read_heads(recording_batch: str) -> dict:
    with engine.connect() as connection:
        row = connection.execute(
            select(sheet_heads).where(sheet_heads.c.recording_batch == recording_batch)
        ).mappings().first()
    revisions = {} if row is None else {
        dimension: row[f"{dimension}_revision"] for dimension in DIMENSIONS
    }
    return {"recording_batch": recording_batch, "revisions": revisions,
            "complete": all(revisions.get(dimension) is not None for dimension in DIMENSIONS)}


def read_sheet(recording_batch: str, dimension: str, revision: int) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(select(score_sheets).where(
            score_sheets.c.recording_batch == recording_batch,
            score_sheets.c.dimension == dimension,
            score_sheets.c.revision == revision,
        )).mappings().first()
        return dict(row) if row else None
