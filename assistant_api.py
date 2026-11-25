import json
import os
from contextlib import asynccontextmanager
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
from uuid import UUID, uuid4

import jwt
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, ValidationError
from redis import Redis
from redis.exceptions import RedisError
from starlette.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from dialogue import reply
from interpretation import Context, Interpretation, OpenAiInterpreter, interpret

IDLE_SECONDS = 1800
MAX_MESSAGES = 10
ADMIT = """
local current = redis.call('GET', KEYS[1])
if not current then return {-1} end
if current ~= ARGV[1] then return {-2} end
local now = redis.call('TIME')
local ms = now[1] * 1000 + math.floor(now[2] / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[2], '-inf', ms - 60000)
if redis.call('ZCARD', KEYS[2]) >= tonumber(ARGV[4]) then
    local oldest = redis.call('ZRANGE', KEYS[2], 0, 0, 'WITHSCORES')
    return {0, math.max(1, math.ceil((oldest[2] + 60000 - ms) / 1000))}
end
redis.call('ZADD', KEYS[2], ms, ARGV[3])
redis.call('EXPIRE', KEYS[2], 60)
redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[5])
redis.call('EXPIRE', KEYS[3], ARGV[5])
return {1}
"""


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.internal_secret = os.getenv("ASSISTANT_INTERNAL_SECRET", "")
    if app.state.internal_secret and len(app.state.internal_secret) < 32:
        raise ValueError("ASSISTANT_INTERNAL_SECRET must contain at least 32 characters")
    model_key = os.getenv("OPENAI_API_KEY")
    model = os.getenv("ASSISTANT_MODEL")
    app.state.provider = OpenAiInterpreter(model_key, model) if model_key and model else None
    # Keep the existing local client functional until its GraphQL cutover.
    legacy_public_key = os.getenv("ASSISTANT_PUBLIC_KEY_FILE")
    legacy_redis_url = os.getenv("ASSISTANT_REDIS_URL")
    app.state.redis = None
    if legacy_public_key and legacy_redis_url:
        app.state.public_key = Path(legacy_public_key).read_text(encoding="utf-8")
        app.state.redis = Redis.from_url(
            legacy_redis_url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2,
        )
    try:
        yield
    finally:
        if app.state.redis is not None:
            app.state.redis.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
bearer = HTTPBearer(auto_error=False)


@app.post("/internal/v1/interpret", response_model=Interpretation, response_model_exclude_none=True)
async def interpret_turn(request: Request):
    secret = request.app.state.internal_secret
    if not secret:
        raise HTTPException(503, "Trợ lý AI hiện chưa khả dụng.")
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
    return await run_in_threadpool(interpret, context, request.app.state.provider)


@app.exception_handler(RedisError)
async def redis_unavailable(_request: Request, _error: RedisError):
    return JSONResponse(status_code=503, content={"detail": "Trợ lý AI hiện chưa khả dụng."})


def actor(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    if getattr(request.app.state, "redis", None) is None and not hasattr(request.app.state, "public_key"):
        raise HTTPException(503, "Trợ lý AI hiện chưa khả dụng.")
    if credentials is None:
        raise HTTPException(401, "Phiên đăng nhập không hợp lệ.")
    try:
        claims = jwt.decode(
            credentials.credentials, request.app.state.public_key,
            algorithms=["RS256"], issuer="routeshare", audience="routeshare-assistant-chat",
            options={"require": ["sub", "iss", "aud", "exp", "iat"]},
        )
        if claims.get("scope") != "assistant:chat":
            raise ValueError
        return str(UUID(claims["sub"]))
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise HTTPException(401, "Phiên đăng nhập không hợp lệ.") from None


def prefix(owner: str) -> str:
    return f"assistant:{{{owner}}}"


def session_key(owner: str, conversation_id: UUID) -> str:
    return f"{prefix(owner)}:conversation:{conversation_id}"


class Turn(BaseModel):
    messageId: UUID
    text: str = Field(min_length=1, max_length=2000)


@app.post("/v1/conversations", status_code=201)
def open_conversation(request: Request, owner: str = Depends(actor)):
    conversation_id = uuid4()
    store = request.app.state.redis
    # Keep the number of live conversations bounded per account.
    active_key = f"{prefix(owner)}:active"
    store.eval(
        """
        local old = redis.call('GET', KEYS[1])
        if old then redis.call('DEL', old) end
        redis.call('SET', KEYS[1], KEYS[2], 'EX', ARGV[2])
        redis.call('SET', KEYS[2], ARGV[1], 'EX', ARGV[2])
        """,
        2, active_key, session_key(owner, conversation_id),
        json.dumps({"draft": {}, "messages": [], "processed": {}}), IDLE_SECONDS,
    )
    return {"conversationId": str(conversation_id), "messages": []}


@app.get("/v1/conversations/{conversation_id}")
def get_conversation(conversation_id: UUID, request: Request, owner: str = Depends(actor)):
    current = request.app.state.redis.get(session_key(owner, conversation_id))
    if current is None:
        raise HTTPException(404, "Phiên trò chuyện đã kết thúc.")
    return {"conversationId": str(conversation_id), "messages": json.loads(current)["messages"]}


@app.post("/v1/conversations/{conversation_id}/turns")
def send_turn(conversation_id: UUID, turn: Turn, request: Request, owner: str = Depends(actor)):
    store = request.app.state.redis
    key = session_key(owner, conversation_id)
    text = turn.text.strip()
    if not text:
        raise HTTPException(422, "Vui lòng nhập tin nhắn.")
    current = store.get(key)
    if current is None:
        raise HTTPException(404, "Phiên trò chuyện đã kết thúc.")
    session = json.loads(current)
    message_id = str(turn.messageId)
    fingerprint = sha256(text.encode("utf-8")).hexdigest()
    saved = session["processed"].get(message_id)
    if saved is not None:
        if saved != fingerprint:
            raise HTTPException(409, "Mã tin nhắn đã được dùng cho nội dung khác.")
        return {"messages": session["messages"]}

    answer = reply(text, session["draft"])
    session["messages"] = (session["messages"] + [
        {"id": message_id, "role": "user", "text": text},
        {"id": message_id + "-reply", "role": "assistant", "text": answer},
    ])[-12:]
    session["processed"][message_id] = fingerprint
    if len(session["processed"]) > 40:
        del session["processed"][next(iter(session["processed"]))]
    result = store.eval(
        ADMIT, 3, key, f"{prefix(owner)}:rate", f"{prefix(owner)}:active", current,
        json.dumps(session), f"{conversation_id}:{message_id}", MAX_MESSAGES, IDLE_SECONDS,
    )
    if result[0] == -1:
        raise HTTPException(404, "Phiên trò chuyện đã kết thúc.")
    if result[0] == -2:
        raise HTTPException(409, "Cuộc trò chuyện vừa thay đổi. Vui lòng thử lại.")
    if result[0] == 0:
        raise HTTPException(429, "Bạn gửi tin quá nhanh. Vui lòng thử lại sau.",
                            headers={"Retry-After": str(result[1])})
    return {"messages": session["messages"]}
