from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError

from src.constants import Action
from src.database import engine
from src.domain.inputs import DIMENSIONS
from src.domain.sheets import SheetError, assemble_payload, require_all_groups
from src.encoding import checksum, new_id, now_ms
from src.models import inputs, schedule_state, score_sheets, sealed_batches
from src.repositories.audit import record
from src.repositories.seed import insert_if_missing
from src.repositories.sheets import read_head_snapshot


class SealConflict(Exception):
    """The insert lost a unique-key race; ``stamp`` identifies our request."""

    def __init__(self, stamp: str, error: Exception):
        super().__init__(str(error))
        self.stamp = stamp
        self.error = error


def public(row) -> dict:
    value = dict(row)
    return {
        "id": value["id"], "recording_batch": value["recording_batch"],
        "revisions": {dimension: value[f"{dimension}_revision"] for dimension in DIMENSIONS},
        "checksum": value["checksum"], "clip_count": value["clip_count"],
        "sources": value["sources"], "weights": value["weights"], "top_k": value["top_k"],
        "sealed_by": value["sealed_by"], "created_at_ms": value["created_at_ms"],
    }


def _result(connection, row) -> dict:
    """Sealed batch metadata plus the engine-ready payload."""
    payload = connection.execute(select(inputs.c.payload).where(inputs.c.id == row["id"])).scalar_one()
    return {**public(row), "input_id": row["id"], "payload": payload}


def _sheets_at(connection, recording_batch: str, revisions: dict) -> dict:
    sheets = {}
    for dimension in DIMENSIONS:
        row = connection.execute(select(score_sheets).where(
            score_sheets.c.recording_batch == recording_batch,
            score_sheets.c.dimension == dimension,
            score_sheets.c.revision == revisions[dimension],
        )).mappings().first()
        if row is None:
            raise SheetError("missing_score_sheets", missing=[dimension])
        sheets[dimension] = {"clips": row["clips"], "checksum": row["checksum"]}
    return sheets


def _sealed_by_stamp(connection, recording_batch: str, stamp: str):
    return connection.execute(select(sealed_batches).where(
        sealed_batches.c.recording_batch == recording_batch,
        sealed_batches.c.checksum == stamp,
    )).mappings().first()


def _sealed_by_request(connection, request_key: str, recording_batch: str):
    row = connection.execute(select(sealed_batches).where(
        sealed_batches.c.request_key == request_key,
    )).mappings().first()
    if row is not None and row["recording_batch"] != recording_batch:
        raise SheetError("request_key_reused", request_key=request_key,
                         recording_batch=row["recording_batch"])
    return row


def _claim_request(connection, row, request_key: str):
    """Attach a client retry key to the batch already sealed for this request.

    A retry may arrive after an identical seal was stored without a key.
    Recording the key on that batch pins later retries to it even if
    corrections arrive in the meantime; a batch that already carries a key is
    returned untouched.
    """
    if not request_key or row["request_key"] is not None:
        return row
    connection.execute(sealed_batches.update().where(
        sealed_batches.c.id == row["id"], sealed_batches.c.request_key.is_(None),
    ).values(request_key=request_key))
    return connection.execute(select(sealed_batches).where(
        sealed_batches.c.id == row["id"])).mappings().one()


def _switch(connection, recording_batch: str, sealed_id: str, revisions: dict) -> bool:
    """Move the scheduling pointer forward, never backward.

    Revisions only ever increase, so a newer snapshot dominates the previous
    pointer component by component. A seal that finished late with an older
    snapshot is therefore refused, and scheduling stays on the newer batch.
    An equal triple is the same point in time sealed again, so it may take
    over without going backwards.
    """
    insert_if_missing(connection, schedule_state, {
        "recording_batch": recording_batch, "sealed_batch_id": None,
        "timing_revision": None, "cleanliness_revision": None,
        "terminology_revision": None, "switched_at_ms": None,
    }, "recording_batch")
    current = connection.execute(select(schedule_state).where(
        schedule_state.c.recording_batch == recording_batch
    ).with_for_update()).mappings().one()
    if current["sealed_batch_id"] is not None:
        ahead = all(revisions[dimension] >= current[f"{dimension}_revision"] for dimension in DIMENSIONS)
        if not ahead:
            return False
    connection.execute(schedule_state.update().where(
        schedule_state.c.recording_batch == recording_batch
    ).values(
        sealed_batch_id=sealed_id,
        **{f"{dimension}_revision": revisions[dimension] for dimension in DIMENSIONS},
        switched_at_ms=now_ms(),
    ))
    return True


def _seal_once(recording_batch, label, weights, top_k, request_key, actor):
    """Read one point in time, validate, write and switch in one transaction.

    Heads live in a single row, so one plain SELECT yields a coherent revision
    triple even while all three groups keep submitting. No lock is taken on the
    heads and nothing is written before validation, so a group is never blocked
    and a rejected seal leaves the pointer on the previous batch. Revisions are
    immutable, so the three sheets read at those numbers are exactly the scores
    that were current at that single point in time.
    """
    with engine.begin() as connection:
        if request_key:
            existing = _sealed_by_request(connection, request_key, recording_batch)
            if existing is not None:
                return _result(connection, existing), False
        head = read_head_snapshot(connection, recording_batch)
        revisions = {dimension: head[f"{dimension}_revision"] for dimension in DIMENSIONS}
        require_all_groups(revisions)
        sheets = _sheets_at(connection, recording_batch, revisions)
        payload = assemble_payload(recording_batch, sheets, weights, top_k)
        body = payload.model_dump(mode="json")
        stamp = checksum(body)
        existing = _sealed_by_stamp(connection, recording_batch, stamp)
        if existing is not None:
            return _result(connection, _claim_request(connection, existing, request_key)), False

        sealed_id = new_id()
        now = now_ms()
        connection.execute(inputs.insert().values(
            id=sealed_id, label=label or f"{recording_batch} 排班封批", owner=actor,
            checksum=stamp, payload=body, is_demo=False, created_at_ms=now,
        ))
        try:
            connection.execute(sealed_batches.insert().values(
                id=sealed_id, request_key=request_key, recording_batch=recording_batch,
                **{f"{dimension}_revision": revisions[dimension] for dimension in DIMENSIONS},
                checksum=stamp, clip_count=len(body["clips"]),
                sources={
                    dimension: {"revision": revisions[dimension], "checksum": sheets[dimension]["checksum"]}
                    for dimension in DIMENSIONS
                },
                weights=weights, top_k=body["top_k"], sealed_by=actor, created_at_ms=now,
            ))
        except IntegrityError as error:
            raise SealConflict(stamp, error) from error
        switched = _switch(connection, recording_batch, sealed_id, revisions)
        if switched:
            record(connection, actor, Action.SWITCH, sealed_id)
        record(connection, actor, Action.SEAL, sealed_id)
        row = connection.execute(select(sealed_batches).where(
            sealed_batches.c.id == sealed_id)).mappings().one()
        return _result(connection, row), True


def seal(recording_batch, label, weights, top_k, request_key, actor):
    """Seal the current three sheet revisions into one scheduling batch.

    Returns ``(batch, created, scheduled)`` where ``scheduled`` says whether
    this batch is the one the scheduling endpoint currently serves.

    Validation happens before any write, so a rejected seal (missing group or
    mismatched clip codes) leaves both the input table and the scheduling
    pointer on the previous batch. A retry of a successful seal returns the
    original batch instead of adding another one, whether it is identified by
    the seal request checksum or by the client supplied request key.
    """
    for attempt in range(4):
        try:
            row, created = _seal_once(recording_batch, label, weights, top_k, request_key, actor)
        except SealConflict as conflict:
            # A competing seal stored this exact request first. The row is
            # committed by now, so a fresh transaction can return it unchanged
            # instead of creating another batch.
            with engine.begin() as connection:
                existing = None
                if request_key:
                    existing = _sealed_by_request(connection, request_key, recording_batch)
                if existing is None:
                    existing = _sealed_by_stamp(connection, recording_batch, conflict.stamp)
                if existing is not None:
                    existing = _claim_request(connection, existing, request_key)
                    current = connection.execute(select(schedule_state.c.sealed_batch_id).where(
                        schedule_state.c.recording_batch == recording_batch)).scalar()
                    return _result(connection, existing), False, current == existing["id"]
            continue
        except OperationalError as error:
            # Seals switching the same recording batch may deadlock on the
            # pointer row; the loser retries and then sees the winner.
            if getattr(error.orig, "args", [None])[0] not in (1213, 1205) or attempt == 3:
                raise
            continue
        with engine.connect() as connection:
            current = connection.execute(select(schedule_state.c.sealed_batch_id).where(
                schedule_state.c.recording_batch == recording_batch)).scalar()
        return row, created, current == row["id"]
    raise RuntimeError("seal retries exhausted")


def active(recording_batch: str):
    point = select(schedule_state.c.sealed_batch_id).where(
        schedule_state.c.recording_batch == recording_batch,
    ).scalar_subquery()
    with engine.connect() as connection:
        row = connection.execute(select(sealed_batches).where(
            sealed_batches.c.id == point)).mappings().first()
        if row is None:
            return None
        return {"recording_batch": recording_batch, "sealed_batch": public(row),
                "input_id": row["id"],
                "payload": connection.execute(select(inputs.c.payload).where(
                    inputs.c.id == row["id"])).scalar_one()}


def list_seals(recording_batch: str, limit: int, offset: int) -> dict:
    query = select(sealed_batches).where(
        sealed_batches.c.recording_batch == recording_batch,
    ).order_by(sealed_batches.c.created_at_ms.desc(), sealed_batches.c.id.desc())
    with engine.connect() as connection:
        rows = [public(row) for row in connection.execute(query.limit(limit).offset(offset)).mappings()]
        current = connection.execute(select(schedule_state.c.sealed_batch_id).where(
            schedule_state.c.recording_batch == recording_batch)).scalar()
    return {"items": rows, "active_sealed_batch_id": current,
            "limit": limit, "offset": offset}
