"""Annotator for the case-name evaluation set.

    uv run uvicorn app:app --port 8215

Two review flows, one per field:

- `/review/full`   full captions whose Opus value is not confirmed by production
- `/review/short`  short names whose Opus value is not confirmed by the docket name

Each flow shows only the fields that still need a person. `/` lists every
record with the state of both fields. Saves go to the `field_labels` table in
../data/annotations.db. The store is backed up on every start.
"""

import json
from contextlib import asynccontextmanager
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

import doc_types
import store

HERE = Path(__file__).resolve().parent
CONTEXT_CHARS = 6000  # text shown after the model input, for the annotator only
FIELD_TITLES = {"full": "Full captions", "short": "Short names"}
OPINION_CHOICES = ("opinion", "not opinion")
# Heading-rule types that start as "opinion" until a person confirms.
STARTS_AS_OPINION = {"opinion", "report and recommendation"}
CHARS_PER_PAGE = 2500  # rough length of a typed court page
# Records on which the latest model votes on opinion or not are tied.
DISPUTED = (
    "r.cluster_id IN (SELECT cluster_id FROM opinion_votes WHERE source IN ("
    + ", ".join("?" * len(store.LATEST_VOTES))
    + ") GROUP BY cluster_id HAVING 2 * sum(is_opinion = 'opinion') = count(*))"
)
FIELD_FLAGS = {
    "full": list(store.FLAGS),
    "short": ["no_caption", "ocr_error", "unsure"],
}


@asynccontextmanager
async def lifespan(_: FastAPI):
    store.backup()
    yield


app = FastAPI(title="Case-name annotator", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=HERE / "ui" / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "ui" / "templates")


class Filters(BaseModel):
    split: str = ""
    stratum: str = ""
    doc_type: str = ""

    def clause(self) -> tuple[str, list]:
        parts, params = [], []
        if self.split:
            parts.append("r.split = ?")
            params.append(self.split)
        if self.stratum:
            parts.append("r.stratum = ?")
            params.append(self.stratum)
        if self.doc_type:
            parts.append("r.doc_type = ?")
            params.append(self.doc_type)
        return (" AND ".join(parts) or "1 = 1"), params

    def query(self) -> str:
        return urlencode({k: v for k, v in self.model_dump().items() if v})


class LabelIn(BaseModel):
    value: str = Field(max_length=5000)
    flags: list[str] = []
    notes: str = Field(default="", max_length=5000)
    status: str = "reviewed"
    check: bool = False  # saved from the "Gold to re-check" tab
    split: str = ""
    stratum: str = ""
    doc_type: str = ""


def read_filters(request: Request) -> Filters:
    q = request.query_params
    return Filters(
        split=q.get("split", ""),
        stratum=q.get("stratum", ""),
        doc_type=q.get("doc_type", ""),
    )


def check_field(field: str) -> None:
    if field not in store.FIELDS:
        raise HTTPException(404, "No such field")


def neighbour(
    conn,
    field: str,
    filters: Filters,
    position: int,
    step: int,
    pending_only: bool = True,
) -> int | None:
    """Next (step=1) or previous (step=-1) record in a field's review queue.

    The queue holds the records whose field was not auto-accepted. With
    pending_only, records already reviewed or skipped are left out too.
    """
    where, params = filters.clause()
    op, order = (">", "ASC") if step > 0 else ("<", "DESC")
    pending = (
        "l.cluster_id IS NULL" if pending_only else "coalesce(l.status, '') <> 'auto'"
    )
    row = conn.execute(
        f"""
        SELECT r.cluster_id FROM records r
        LEFT JOIN field_labels l ON l.cluster_id = r.cluster_id AND l.field = ?
        WHERE {where} AND {pending} AND r.position {op} ?
        ORDER BY r.position {order} LIMIT 1
        """,
        [field, *params, position],
    ).fetchone()
    return row["cluster_id"] if row else None


def progress(conn) -> dict:
    """Per-field counts: auto-accepted, reviewed, skipped and still to review."""
    total = conn.execute("SELECT count(*) FROM records").fetchone()[0]
    out = {"total": total, "fields": {}}
    for field in store.FIELDS:
        counts = dict(
            conn.execute(
                "SELECT status, count(*) FROM field_labels WHERE field = ? GROUP BY 1",
                (field,),
            ).fetchall()
        )
        auto, reviewed, skipped = (
            counts.get(k, 0) for k in ("auto", "reviewed", "skipped")
        )
        out["fields"][field] = {
            "title": FIELD_TITLES[field],
            "auto": auto,
            "reviewed": reviewed,
            "skipped": skipped,
            "todo": total - auto - reviewed - skipped,
        }
    confirmed = conn.execute("SELECT count(*) FROM doc_type_labels").fetchone()[0]
    out["types"] = {"confirmed": confirmed, "todo": total - confirmed}
    disputed, disputed_todo = conn.execute(
        f"""
        SELECT count(*), coalesce(sum(t.cluster_id IS NULL), 0) FROM records r
        LEFT JOIN doc_type_labels t USING (cluster_id) WHERE {DISPUTED}
        """,
        store.LATEST_VOTES,
    ).fetchone()
    out["disputed"] = {"total": disputed, "todo": disputed_todo}
    checks, checks_todo = conn.execute(
        "SELECT count(*), coalesce(sum(checked_at IS NULL), 0) FROM gold_checks"
    ).fetchone()
    out["checks"] = {"total": checks, "todo": checks_todo}
    out["complete"] = conn.execute(
        """
        SELECT count(*) FROM (
            SELECT cluster_id FROM field_labels
            WHERE status IN ('auto', 'reviewed')
            GROUP BY cluster_id HAVING count(*) = 2
        )
        """
    ).fetchone()[0]
    return out


def mark_differences(text: str, other: str) -> list[dict]:
    """Split `text` into words, marking those `other` does not have in the same place.

    Words are compared ignoring capitalization and punctuation.
    """
    words, other_words = text.split(), other.split()
    matcher = SequenceMatcher(
        a=[store.comparable(w) for w in words],
        b=[store.comparable(w) for w in other_words],
        autojunk=False,
    )
    same = set()
    for block in matcher.get_matching_blocks():
        same.update(range(block.a, block.a + block.size))
    return [{"word": w, "differs": i not in same} for i, w in enumerate(words)]


def default_flags(field: str, pre) -> list[str]:
    """Flags ticked on an unlabeled full caption that was read from the wider window."""
    if field != "full" or not pre or pre["window"] != store.WIDE_WINDOW_CHARS:
        return []
    if not pre["case_name_full"]:
        return []
    return [
        "caption_beyond_input" if pre["caption_at_2k"] == "none" else "caption_cut_off"
    ]


def candidates(field: str, record, pre, others, hold=None) -> list[dict]:
    """The values offered for one field, with words marked against the other source.

    For a field put back in the queue, the value saved before is offered too.
    """
    if field == "full":
        opus = pre["case_name_full"] if pre else ""
        second = record["prod_case_name_full"] or ""
        rows = [("Opus", opus, second), ("In production", second, opus)]
    else:
        opus = pre["case_name"] if pre else ""
        second = record["docket_case_name"] or ""
        rows = [("Opus", opus, second), ("Original docket name", second, opus)]
        prod = record["prod_case_name"] or ""
        if prod and store.comparable(prod) != store.comparable(second):
            rows.append(("In production", prod, opus))
    for other in others:
        value = other["case_name_full"] if field == "full" else other["case_name"]
        if value:
            rows.append((other["source"], value, opus))
    if hold and hold["previous_value"]:
        rows.append(("Your earlier value", hold["previous_value"], opus))
    return [
        {"source": source, "value": value, "words": mark_differences(value, against)}
        for source, value, against in rows
    ]


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    filters = read_filters(request)
    where, params = filters.clause()
    with store.session() as conn:
        rows = conn.execute(
            f"""
            SELECT r.cluster_id, r.position, r.split, r.stratum, r.court_id,
                   r.docket_case_name,
                   r.doc_type, t.doc_type AS opinion_label,
                   f.status AS full_status, s.status AS short_status,
                   coalesce(f.value, p.case_name_full, '') AS full_value,
                   coalesce(s.value, p.case_name, '') AS short_value
            FROM records r
            LEFT JOIN preannotations p USING (cluster_id)
            LEFT JOIN doc_type_labels t USING (cluster_id)
            LEFT JOIN field_labels f
                   ON f.cluster_id = r.cluster_id AND f.field = 'full'
            LEFT JOIN field_labels s
                   ON s.cluster_id = r.cluster_id AND s.field = 'short'
            WHERE {where}
            ORDER BY r.position
            """,
            params,
        ).fetchall()
        strata = [
            r[0]
            for r in conn.execute("SELECT DISTINCT stratum FROM records ORDER BY 1")
        ]
        doc_types = [
            (r[0], r[1])
            for r in conn.execute(
                "SELECT doc_type, count(*) FROM records "
                "WHERE doc_type IS NOT NULL GROUP BY 1 ORDER BY 2 DESC"
            )
        ]
        stats = progress(conn)
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "page": "list",
            "doc_types": doc_types,
            "rows": rows,
            "filters": filters,
            "strata": strata,
            "splits": store.SPLITS,
            "stats": stats,
            "query": filters.query(),
        },
    )


@app.get("/review/{field}")
def review_start(request: Request, field: str):
    """Jump to the first item still to review in this field's queue."""
    check_field(field)
    filters = read_filters(request)
    with store.session() as conn:
        cluster_id = neighbour(conn, field, filters, -1, 1)
    if cluster_id is None:
        return RedirectResponse(f"/?{filters.query()}")
    return RedirectResponse(f"/review/{field}/{cluster_id}?{filters.query()}")


def check_queue(conn) -> list[dict]:
    """The gold values put up for a second look, in sample order."""
    return [
        dict(r)
        for r in conn.execute(
            """
            SELECT c.* FROM gold_checks c JOIN records r USING (cluster_id)
            ORDER BY r.position, c.field
            """
        )
    ]


def check_url(item: dict | None) -> str | None:
    return f"/check/{item['field']}/{item['cluster_id']}" if item else None


def next_check(queue: list[dict], field: str, cluster_id: int) -> dict | None:
    """The next unchecked item after this one, wrapping to the start."""
    keys = [(c["field"], c["cluster_id"]) for c in queue]
    at = keys.index((field, cluster_id)) if (field, cluster_id) in keys else -1
    for item in queue[at + 1 :] + queue[: max(at, 0)]:
        if item["checked_at"] is None:
            return item
    return None


@app.get("/check")
def check_start():
    """Jump to the first gold value still to re-check."""
    with store.session() as conn:
        queue = check_queue(conn)
    first = next((c for c in queue if c["checked_at"] is None), queue[0] if queue else None)
    return RedirectResponse(check_url(first) or "/")


@app.get("/check/{field}/{cluster_id}", response_class=HTMLResponse)
def check_review(request: Request, field: str, cluster_id: int):
    return review_page(request, field, cluster_id, checking=True)


@app.get("/review/{field}/{cluster_id}", response_class=HTMLResponse)
def review(request: Request, field: str, cluster_id: int):
    return review_page(request, field, cluster_id, checking=False)


def review_page(request: Request, field: str, cluster_id: int, checking: bool):
    check_field(field)
    filters = read_filters(request)
    with store.session() as conn:
        record = conn.execute(
            "SELECT * FROM records WHERE cluster_id = ?", (cluster_id,)
        ).fetchone()
        if record is None:
            raise HTTPException(404, "No such record")
        pre = conn.execute(
            "SELECT * FROM preannotations WHERE cluster_id = ?", (cluster_id,)
        ).fetchone()
        others = conn.execute(
            "SELECT * FROM suggestions WHERE cluster_id = ? ORDER BY source",
            (cluster_id,),
        ).fetchall()
        labels = {
            r["field"]: r
            for r in conn.execute(
                "SELECT * FROM field_labels WHERE cluster_id = ?", (cluster_id,)
            )
        }
        hold = conn.execute(
            "SELECT reason, previous_value FROM review_holds "
            "WHERE cluster_id = ? AND field = ?",
            (cluster_id, field),
        ).fetchone()
        position = record["position"]
        check = None
        if checking:
            queue = check_queue(conn)
            keys = [(c["field"], c["cluster_id"]) for c in queue]
            if (field, cluster_id) not in keys:
                raise HTTPException(404, "This field is not in the re-check list")
            at = keys.index((field, cluster_id))
            check = {**queue[at], "number": at + 1, "of": len(queue)}
            prev_url = check_url(queue[at - 1]) if at else None
            next_url = check_url(queue[at + 1]) if at + 1 < len(queue) else None
        else:
            prev_id = neighbour(conn, field, filters, position, -1, pending_only=False)
            next_id = neighbour(conn, field, filters, position, 1, pending_only=False)
            base = f"/review/{field}/"
            prev_url = f"{base}{prev_id}?{filters.query()}" if prev_id else None
            next_url = f"{base}{next_id}?{filters.query()}" if next_id else None
        stats = progress(conn)

    label = labels.get(field)
    column = "case_name_full" if field == "full" else "case_name"
    full_label = labels.get("full")
    limit = store.MODEL_INPUT_CHARS
    offered = candidates(field, record, pre, others, hold)
    if check:
        gold = label["value"] if label else ""
        offered.append(
            {
                "source": check["model_source"],
                "value": check["model_value"],
                "words": mark_differences(check["model_value"], gold),
            }
        )
    return templates.TemplateResponse(
        request,
        "review.html",
        {
            "page": "check" if check else field,
            "check": check,
            "field": field,
            "title": FIELD_TITLES[field],
            "r": record,
            "pre": pre,
            "label": label,
            "label_flags": json.loads(label["flags"])
            if label
            else default_flags(field, pre),
            "start": label["value"] if label else (pre[column] if pre else ""),
            "candidates": offered,
            "hold": hold,
            # The short-name flow shows which full caption the short name belongs to.
            "full_value": full_label["value"]
            if full_label
            else (pre["case_name_full"] if pre else ""),
            "full_status": full_label["status"] if full_label else "todo",
            "text_input": record["plain_text"][:limit],
            "text_after": record["plain_text"][limit : limit + CONTEXT_CHARS],
            "text_more": max(0, record["plain_text_length"] - limit - CONTEXT_CHARS),
            "flags": {k: store.FLAGS[k] for k in FIELD_FLAGS[field]},
            "filters": filters,
            "query": filters.query(),
            "prev_url": prev_url,
            "next_url": next_url,
            "stats": stats,
        },
    )


@app.post("/api/label/{field}/{cluster_id}")
def save(field: str, cluster_id: int, body: LabelIn):
    check_field(field)
    if body.status not in ("reviewed", "skipped"):
        raise HTTPException(422, "status must be 'reviewed' or 'skipped'")
    unknown = [f for f in body.flags if f not in FIELD_FLAGS[field]]
    if unknown:
        raise HTTPException(422, f"Unknown flags: {unknown}")
    value = " ".join(body.value.split())
    filters = Filters(split=body.split, stratum=body.stratum, doc_type=body.doc_type)
    with store.session() as conn:
        record = conn.execute(
            "SELECT position FROM records WHERE cluster_id = ?", (cluster_id,)
        ).fetchone()
        if record is None:
            raise HTTPException(404, "No such record")
        no_caption = "no_caption" in body.flags
        if body.status == "reviewed" and no_caption and value:
            raise HTTPException(
                422,
                "'No case name in the document' is ticked but a name is filled in. "
                "Clear the name or untick the flag.",
            )
        if body.status == "reviewed" and not value and not no_caption:
            if field == "full" and "caption_beyond_input" not in body.flags:
                raise HTTPException(
                    422,
                    "The caption is empty. Use 'No case name in document', tick "
                    "'Caption is not in the first 2,000 characters', or skip it.",
                )
            if field == "short":
                full = conn.execute(
                    "SELECT value FROM field_labels "
                    "WHERE cluster_id = ? AND field = 'full'",
                    (cluster_id,),
                ).fetchone()
                if full is None or full["value"]:
                    raise HTTPException(
                        422,
                        "The short name is empty. Use 'No case name in document', "
                        "or skip it.",
                    )
        conn.execute(
            """
            INSERT INTO field_labels VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(cluster_id, field) DO UPDATE SET
                value = excluded.value, status = excluded.status,
                flags = excluded.flags, notes = excluded.notes,
                updated_at = excluded.updated_at
            """,
            (
                cluster_id,
                field,
                value,
                body.status,
                json.dumps(sorted(body.flags)),
                body.notes.strip(),
                store.now(),
            ),
        )
        if field == "full" and body.status == "reviewed" and no_caption:
            # A document with no case name has no short name either. Record that
            # too, unless a person already saved a short name for it.
            conn.execute(
                """
                INSERT INTO field_labels VALUES (?, 'short', '', 'reviewed', ?, '', ?)
                ON CONFLICT(cluster_id, field) DO UPDATE SET
                    value = '', status = 'reviewed', flags = excluded.flags,
                    notes = '', updated_at = excluded.updated_at
                WHERE field_labels.status <> 'reviewed' OR field_labels.value = ''
                """,
                (cluster_id, json.dumps(["no_caption"]), store.now()),
            )
        if body.status == "reviewed":
            conn.execute(
                "DELETE FROM review_holds WHERE cluster_id = ? AND field = ?",
                (cluster_id, field),
            )
        if body.check and body.status == "reviewed":
            conn.execute(
                "UPDATE gold_checks SET checked_at = ? WHERE cluster_id = ? AND field = ?",
                (store.now(), cluster_id, field),
            )
        conn.commit()
        if body.check:
            upcoming = next_check(check_queue(conn), field, cluster_id)
            return {"ok": True, "next_url": check_url(upcoming) or "/"}
        next_id = neighbour(conn, field, filters, record["position"], 1)
        if next_id is None:
            next_id = neighbour(conn, field, filters, -1, 1)
    return {"ok": True, "next_id": next_id}


# ---------- opinion or not opinion


class TypeIn(BaseModel):
    doc_type: str
    notes: str = Field(default="", max_length=2000)
    split: str = ""
    stratum: str = ""
    filter_doc_type: str = ""
    disputed: bool = False


def type_neighbour(
    conn,
    filters: Filters,
    position: int,
    step: int,
    pending_only: bool = True,
    disputed: bool = False,
) -> int | None:
    """Next or previous record in the opinion-or-not queue.

    With pending_only, records already confirmed are left out. With disputed,
    the queue holds only the records on which the models' votes are tied.
    """
    where, params = filters.clause()
    if disputed:
        where += f" AND {DISPUTED}"
        params += store.LATEST_VOTES
    op, order = (">", "ASC") if step > 0 else ("<", "DESC")
    pending = "AND t.cluster_id IS NULL" if pending_only else ""
    row = conn.execute(
        f"""
        SELECT r.cluster_id FROM records r
        LEFT JOIN doc_type_labels t USING (cluster_id)
        WHERE {where} {pending} AND r.position {op} ?
        ORDER BY r.position {order} LIMIT 1
        """,
        [*params, position],
    ).fetchone()
    return row["cluster_id"] if row else None


def type_start(request: Request, disputed: bool):
    """Jump to the first record of the queue not yet confirmed."""
    filters = read_filters(request)
    base = "/disputed" if disputed else "/types"
    with store.session() as conn:
        cluster_id = type_neighbour(conn, filters, -1, 1, disputed=disputed)
        if cluster_id is None and disputed:  # all confirmed: open the first one
            cluster_id = type_neighbour(
                conn, filters, -1, 1, pending_only=False, disputed=True
            )
    if cluster_id is None:
        return RedirectResponse(f"/?{filters.query()}")
    return RedirectResponse(f"{base}/{cluster_id}?{filters.query()}")


@app.get("/types")
def types_start(request: Request):
    return type_start(request, disputed=False)


@app.get("/disputed")
def disputed_start(request: Request):
    return type_start(request, disputed=True)


@app.get("/types/{cluster_id}", response_class=HTMLResponse)
def types_review(request: Request, cluster_id: int):
    return type_review(request, cluster_id, disputed=False)


@app.get("/disputed/{cluster_id}", response_class=HTMLResponse)
def disputed_review(request: Request, cluster_id: int):
    return type_review(request, cluster_id, disputed=True)


def type_review(request: Request, cluster_id: int, disputed: bool):
    filters = read_filters(request)
    with store.session() as conn:
        record = conn.execute(
            "SELECT * FROM records WHERE cluster_id = ?", (cluster_id,)
        ).fetchone()
        if record is None:
            raise HTTPException(404, "No such record")
        label = conn.execute(
            "SELECT * FROM doc_type_labels WHERE cluster_id = ?", (cluster_id,)
        ).fetchone()
        full = conn.execute(
            "SELECT value FROM field_labels WHERE cluster_id = ? AND field = 'full'",
            (cluster_id,),
        ).fetchone()
        position = record["position"]
        prev_id = type_neighbour(
            conn, filters, position, -1, pending_only=False, disputed=disputed
        )
        next_id = type_neighbour(
            conn, filters, position, 1, pending_only=False, disputed=disputed
        )
        by_source = {
            row["source"]: row
            for row in conn.execute(
                "SELECT * FROM opinion_votes WHERE cluster_id = ?", (cluster_id,)
            )
        }
        stats = progress(conn)
    votes = [
        {"chars": chars, **dict(by_source[source])}
        for source, chars in store.VOTE_SOURCES.items()
        if source in by_source
    ]
    rule_type, evidence = doc_types.classify(record["plain_text"])
    # The models are tied on a disputed record, so nothing is picked for the person.
    starting = (
        "" if disputed else OPINION_CHOICES[0 if rule_type in STARTS_AS_OPINION else 1]
    )
    limit, wide = store.MODEL_INPUT_CHARS, store.WIDE_WINDOW_CHARS
    return templates.TemplateResponse(
        request,
        "types.html",
        {
            "page": "disputed" if disputed else "types",
            "base": "/disputed" if disputed else "/types",
            "disputed": disputed,
            "votes": votes,
            "r": record,
            "label": label,
            "selected": label["doc_type"] if label else starting,
            "rule_type": rule_type,
            "evidence": evidence,
            "types": OPINION_CHOICES,
            "pages": max(1, round(record["plain_text_length"] / CHARS_PER_PAGE)),
            "full_value": full["value"] if full else "",
            "text_input": record["plain_text"][:limit],
            "text_wide": record["plain_text"][limit:wide],
            "text_after": record["plain_text"][wide : wide + CONTEXT_CHARS],
            "text_more": max(0, record["plain_text_length"] - wide - CONTEXT_CHARS),
            "filters": filters,
            "query": filters.query(),
            "prev_id": prev_id,
            "next_id": next_id,
            "stats": stats,
        },
    )


@app.post("/api/type/{cluster_id}")
def save_type(cluster_id: int, body: TypeIn):
    if body.doc_type not in OPINION_CHOICES:
        raise HTTPException(422, f"Choose one of {list(OPINION_CHOICES)}")
    filters = Filters(
        split=body.split, stratum=body.stratum, doc_type=body.filter_doc_type
    )
    with store.session() as conn:
        record = conn.execute(
            "SELECT position FROM records WHERE cluster_id = ?", (cluster_id,)
        ).fetchone()
        if record is None:
            raise HTTPException(404, "No such record")
        conn.execute(
            """
            INSERT INTO doc_type_labels VALUES (?, ?, ?, ?)
            ON CONFLICT(cluster_id) DO UPDATE SET
                doc_type = excluded.doc_type, notes = excluded.notes,
                updated_at = excluded.updated_at
            """,
            (cluster_id, body.doc_type, body.notes.strip(), store.now()),
        )
        conn.commit()
        next_id = type_neighbour(
            conn, filters, record["position"], 1, disputed=body.disputed
        )
        if next_id is None:
            next_id = type_neighbour(conn, filters, -1, 1, disputed=body.disputed)
    return {"ok": True, "next_id": next_id}
