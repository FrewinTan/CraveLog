import logging
from datetime import datetime, timezone
from uuid import uuid4
from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .logging_config import application_logging
from .extraction import extract_caption
from .forum import router as forum_router
from .models import SubmitRequest, ConfirmRequest, EditFoodRequest, FavoriteFoodRequest
from .repository import Repository
from .scraper import RetrievalError, canonicalize_url, retrieve_caption
from .supabase.auth import current_user, router as auth_router
from .supabase.supabase_client import Settings, Supabase

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    with application_logging():
        app.state.supabase = Supabase(Settings.from_env())
        logger.info("Backend started")
        try:
            yield
        finally:
            app.state.supabase.http.close()
            logger.info("Backend stopped")


app = FastAPI(title="CraveLog caption pipeline", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(forum_router)


@app.middleware("http")
async def protect_requests(request: Request, call_next):
    # Cross-origin forms cannot set this header. No cross-origin API access is enabled.
    if request.url.path.startswith("/api/") and request.method not in {
        "GET",
        "HEAD",
        "OPTIONS",
    }:
        if (
            request.headers.get("X-CraveLog-Request") != "1"
            or request.headers.get("Sec-Fetch-Site") == "cross-site"
        ):
            return JSONResponse(
                {"detail": "Refresh CraveLog and try again."}, status_code=403
            )
    response = await call_next(request)
    for header in getattr(request.state, "refreshed_cookies", []):
        if header not in response.raw_headers:
            response.raw_headers.append(header)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Pydantic's default errors include rejected input, which can contain passwords.
    errors = [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]
    return JSONResponse(
        {"detail": {"message": errors[0]["msg"], "errors": errors}}, status_code=422
    )


def repo(request: Request):
    return Repository(request.app.state.supabase, request.state.access_token)


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "extractor": "caption-rules-v1",
        "storage": "supabase-postgres",
    }


@app.post("/api/submissions")
async def submit(
    body: SubmitRequest,
    request: Request,
    response: Response,
    user=Depends(current_user),
):
    try:
        url = canonicalize_url(body.url)
    except RetrievalError as exc:
        raise HTTPException(422, detail={"code": exc.code, "message": exc.message})

    store = repo(request)
    try:
        item, _ = await run_in_threadpool(
            store.begin, url, body.retry, retry_of=body.retry_of
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    # Publication and extraction run in independent workers after this commit.
    response.status_code = 202 if item['status'] == 'fetching' else 200
    return item


@app.post("/api/guest/submissions")
async def guest_submit(body: SubmitRequest):
    """Process a public caption without storing guest records on the server."""
    try:
        url = canonicalize_url(body.url)
    except RetrievalError as exc:
        raise HTTPException(422, detail={"code": exc.code, "message": exc.message})
    item = {
        "id": str(uuid4()),
        "source_url": url,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "failed",
        "caption": None,
        "candidates": [],
        "error": None,
        "retrieval_method": None,
        "retry_of": str(body.retry_of) if body.retry_of is not None else None,
    }
    try:
        result = await retrieve_caption(url)
        return {
            **item,
            "status": "review",
            "caption": result.caption,
            "candidates": [c.model_dump(mode="json") for c in extract_caption(result.caption)],
            "retrieval_method": result.method,
        }
    except RetrievalError as exc:
        return {**item, "error": exc.message}
    except Exception:
        logger.exception("Guest caption processing failed")
        return {**item, "error": "Caption processing failed. Please retry this post."}


@app.get("/api/submissions")
def submissions(request: Request, user=Depends(current_user)):
    return repo(request).list_submissions()


@app.get("/api/submissions/{sid}")
def submission(sid: str, request: Request, user=Depends(current_user)):
    item = repo(request).get(sid)
    if item is None:
        raise HTTPException(404, "Post not found.")
    return item


@app.post("/api/submissions/{sid}/confirm")
def confirm(
    sid: str, body: ConfirmRequest, request: Request, user=Depends(current_user)
):
    try:
        return repo(request).confirm(sid, body.candidates)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@app.get("/api/foods")
def foods(request: Request, user=Depends(current_user)):
    return repo(request).foods()


@app.get('/api/analytics')
def analytics(request: Request, user=Depends(current_user)):
    return repo(request).rpc('analytics')


@app.post("/api/foods/{food_id}/edit")
def edit_food(food_id: str, body: EditFoodRequest, request: Request, user=Depends(current_user)):
    try:
        return repo(request).edit_food(food_id, body.candidate)
    except LookupError as exc:
        raise HTTPException(404, "Food not found.") from exc
    except ValueError as exc:
        raise HTTPException(409, "The food details could not be saved. Check the fields and try again.") from exc


@app.post("/api/foods/{food_id}/favorite")
def favorite_food(food_id: str, body: FavoriteFoodRequest, request: Request, user=Depends(current_user)):
    try:
        return repo(request).favorite_food(food_id, body.favorite)
    except LookupError as exc:
        raise HTTPException(404, "Food not found.") from exc
    except ValueError as exc:
        raise HTTPException(409, "The favourite could not be updated. Please try again.") from exc
