from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.business.tracing import tracing_draft
from src.config.settings import Session
from src.constants.workflow import Decision, Stage
from src.models.dataset import Dataset
from src.models.tracing import Tracing
from src.schemas.resources import tracing_view
from src.services import reviews, runs
from src.services.audit import record


def lookup(db, run_id):
    return db.scalar(select(Tracing).where(Tracing.run_id == run_id))


def _samples(body):
    return list(dict.fromkeys(body.samples))


def inscription(body):
    """The inscription written on the sheet.

    The tracing route names it explicitly; signing through the family-sheet
    review carries it in ``note`` and defaults to 「描图」 when left blank.
    """
    explicit = getattr(body, "signature", None)
    if explicit:
        return explicit
    return getattr(body, "note", None) or "描图"


def _matching(item, samples):
    return set(item.samples) == set(samples)


def _conflict(existing):
    raise HTTPException(409, f"此分族单已签下描图底稿，标样为 {'、'.join(existing.samples)}。请下载原底稿。")


def issue(run_id, body, tracer, require_handoff=True):
    """Issue the one tracing master sheet for a signed family-sorting run.

    The first signature wins.  A retry with the same two samples hands back the
    very first sheet without minting another signature record; a different pair
    is refused because a run only ever has one sheet.  ``require_handoff`` is
    true on the dedicated route, where the tracing is downloaded from an already
    approved handoff; signing through the family-sheet review itself may create
    the sheet before the handoff exists.
    """
    samples = _samples(body)
    with Session() as db:
        run = runs.require(db, run_id)
        if run.status != Stage.SUCCEEDED.value or run.result is None:
            raise HTTPException(409, "计算成功后才能签署描图底稿。")
        review = reviews.lookup(db, run_id)
        if require_handoff and (review is None or review.decision != Decision.APPROVE.value):
            raise HTTPException(409, "复核员签发交接单后才能签署描图底稿。")
        existing = lookup(db, run_id)
        if existing is not None:
            if not _matching(existing, samples):
                _conflict(existing)
            return {**tracing_view(existing), "created": False}
        valid = {row["sample_id"] for row in run.result["rows"]}
        unknown = set(samples) - valid
        if unknown:
            raise HTTPException(422, f"标样 {', '.join(sorted(unknown))} 不属于这次分族单。")
        dataset = db.get(Dataset, run.dataset_id)
        try:
            rows = tracing_draft(dataset.rows, run.result["rows"], samples)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    try:
        with Session.begin() as db:
            item = Tracing(run_id=run_id, samples=samples, rows=rows, note=inscription(body), tracer=tracer)
            db.add(item)
            db.flush()
            record(db, tracer, Decision.TRACE.value, run_id)
        return {**tracing_view(item), "created": True}
    except IntegrityError:
        # Another shift signed first. Hand back that first sheet, not a new one.
        with Session() as db:
            existing = lookup(db, run_id)
            if existing is None:
                raise
            if not _matching(existing, samples):
                _conflict(existing)
            return {**tracing_view(existing), "created": False}


def sheet(run_id):
    with Session() as db:
        item = lookup(db, run_id)
        if item is None:
            raise HTTPException(409, "尚未签署描图底稿，无法下载。")
        return tracing_view(item)
