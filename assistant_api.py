import os
import json
from contextlib import asynccontextmanager
from hmac import compare_digest

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from interpretation import Context, Interpretation, interpret
from openai_provider import OpenAiInterpreter, request_usage


@asynccontextmanager
async def lifespan(app: FastAPI):
    secret = os.getenv("ASSISTANT_INTERNAL_SECRET", "")
    if len(secret.strip()) < 32:
        raise ValueError("ASSISTANT_INTERNAL_SECRET must contain at least 32 characters")
    app.state.internal_secret = secret
    base_url = os.getenv("ASSISTANT_BASE_URL", "").strip()
    key_name = "API_KEY" if base_url else "OPENAI_API_KEY"
    model_key = os.getenv(key_name, "").strip()
    model = os.getenv("ASSISTANT_MODEL", "").strip()
    app.state.provider = (
        OpenAiInterpreter(model_key, model, base_url or "https://api.openai.com/v1")
        if model_key and model else None
    )
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/health/ready")
async def readiness():
    return {"status": "ok"}


@app.post("/internal/v1/interpret", response_model=Interpretation, response_model_exclude_none=True)
async def interpret_turn(request: Request, response: Response = None):
    secret = request.app.state.internal_secret
    supplied = request.headers.get("x-assistant-service-key", "")
    if not compare_digest(supplied.encode("utf-8"), secret.encode("utf-8")):
        raise HTTPException(401, "Yêu cầu không được xác thực.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 16384:
            raise HTTPException(413, "Nội dung yêu cầu quá dài.")
        body.extend(chunk)
    try:
        context = Context.model_validate_json(body)
    except ValidationError:
        raise HTTPException(422, "Nội dung yêu cầu không hợp lệ.") from None
    usage = {"source": "unknown"}
    token = request_usage.set(usage)
    try:
        result = await run_in_threadpool(interpret, context, request.app.state.provider)
        if usage["source"] == "unknown" and result.status != "UNAVAILABLE":
            usage["source"] = "local"
        if response is not None:
            response.headers["x-assistant-usage"] = json.dumps(usage, ensure_ascii=True, separators=(",", ":"))
        return result
    finally:
        request_usage.reset(token)
