from sqlalchemy import (
    JSON, BigInteger, Boolean, Column, ForeignKey, Index, Integer, MetaData, String, Table, Text,
    UniqueConstraint,
)


metadata = MetaData()
users = Table(
    "users", metadata,
    Column("email", String(160), primary_key=True),
    Column("role", String(16), nullable=False),
    Column("password_hash", String(256), nullable=False),
)
inputs = Table(
    "input_batches", metadata,
    Column("id", String(36), primary_key=True),
    Column("label", String(100), nullable=False),
    Column("owner", String(160), ForeignKey("users.email"), nullable=False),
    Column("checksum", String(64), nullable=False),
    Column("payload", JSON, nullable=False),
    Column("is_demo", Boolean, nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
)
runs = Table(
    "runs", metadata,
    Column("id", String(36), primary_key=True),
    Column("input_id", String(36), ForeignKey("input_batches.id"), nullable=False),
    Column("actor", String(160), ForeignKey("users.email"), nullable=False),
    Column("status", String(16), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    Column("finished_at_ms", BigInteger),
    Column("attempts", Integer, nullable=False),
    Column("claim", String(36)),
    Column("lease_at_ms", BigInteger),
    Column("error", Text),
    Index("runs_claim_order", "status", "created_at_ms"),
)
results = Table(
    "run_evidence", metadata,
    Column("run_id", String(36), ForeignKey("runs.id"), primary_key=True),
    Column("checksum", String(64), nullable=False),
    Column("evidence", JSON, nullable=False),
)
audits = Table(
    "audit_events", metadata,
    Column("id", String(36), primary_key=True),
    Column("actor", String(160), ForeignKey("users.email"), nullable=False),
    Column("action", String(24), nullable=False),
    Column("subject", String(36), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    Index("audit_created", "created_at_ms"),
)

# Per-group score sheets. Each (recording_batch, dimension, revision) is an
# immutable revision; sheet_heads keeps the three current revisions in one row
# so a seal reads a single consistent point in time with one plain SELECT.
score_sheets = Table(
    "score_sheets", metadata,
    Column("id", String(36), primary_key=True),
    Column("recording_batch", String(24), nullable=False),
    Column("dimension", String(16), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("checksum", String(64), nullable=False),
    Column("clips", JSON, nullable=False),
    Column("submitted_by", String(160), ForeignKey("users.email"), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    UniqueConstraint("recording_batch", "dimension", "revision", name="score_sheet_version"),
    Index("score_sheet_batch", "recording_batch", "dimension", "revision"),
)
sheet_heads = Table(
    "sheet_heads", metadata,
    Column("recording_batch", String(24), primary_key=True),
    Column("timing_revision", Integer),
    Column("cleanliness_revision", Integer),
    Column("terminology_revision", Integer),
    Column("updated_at_ms", BigInteger, nullable=False),
)
# A sealed batch is also a regular input batch (same id) so it can be handed
# straight to POST /api/runs. The checksum identifies the seal request and
# request_key carries an optional client idempotency key for retries.
sealed_batches = Table(
    "sealed_batches", metadata,
    Column("id", String(36), ForeignKey("input_batches.id"), primary_key=True),
    Column("request_key", String(64), unique=True),
    Column("recording_batch", String(24), nullable=False),
    Column("timing_revision", Integer, nullable=False),
    Column("cleanliness_revision", Integer, nullable=False),
    Column("terminology_revision", Integer, nullable=False),
    Column("checksum", String(64), nullable=False),
    Column("clip_count", Integer, nullable=False),
    Column("sources", JSON, nullable=False),
    Column("weights", JSON, nullable=False),
    Column("top_k", Integer, nullable=False),
    Column("sealed_by", String(160), ForeignKey("users.email"), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    # The checksum covers the clip scores, weights and top_k, so it identifies
    # a seal request: an identical retry maps to the same batch, while a
    # different shortlist at the same point is its own batch.
    UniqueConstraint("recording_batch", "checksum", name="sealed_batch_signature"),
    Index("sealed_batch_created", "recording_batch", "created_at_ms"),
)
# One scheduling pointer per recording batch. The row is created lazily with a
# NULL pointer so a seal always has a row to lock while comparing revisions.
# The pointer only moves forward component-wise, so a seal that finishes late
# cannot roll it back.
schedule_state = Table(
    "schedule_state", metadata,
    Column("recording_batch", String(24), primary_key=True),
    Column("sealed_batch_id", String(36), ForeignKey("sealed_batches.id")),
    Column("timing_revision", Integer),
    Column("cleanliness_revision", Integer),
    Column("terminology_revision", Integer),
    Column("switched_at_ms", BigInteger),
)
