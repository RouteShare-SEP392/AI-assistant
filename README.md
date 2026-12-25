# RouteShare AI Assistant

A passenger writes **“Tìm hai ghế đi Thủ Đức”** (“Find two seats to Thủ Đức”). That sentence contains a destination and a seat count. It says nothing about a pickup, a verified place, available seats or consent to spend money.

This private FastAPI service turns Vietnamese messages into structured interpretations. The [RouteShare Backend](https://github.com/RouteShare-SEP392/Backend/tree/main/src/modules/assistant) owns the conversation, resolves places, checks permissions and executes confirmed actions. A useful engineering boundary is that a valid interpretation can still lead to an empty search, a clarification or a rejected command.

[Try it locally](#try-it-locally) · [HTTP contract](#http-contract) · [Decision path](#how-a-turn-is-interpreted) · [Redis coordination](#two-messages-one-conversation) · [Operations](#testing-and-operations)

## System design

```mermaid
sequenceDiagram
  participant U as Mobile
  participant B as NestJS
  participant R as Redis
  participant I as FastAPI
  participant M as Optional model
  U->>B: Authenticated message and message ID
  B->>R: Claim turn for this owner
  R-->>B: Session and claim token
  B->>I: Bounded context and service credential
  alt Deterministic match
    I->>I: Parse Vietnamese text
  else Provider configured
    I->>M: Request structured JSON
    M-->>I: Candidate interpretation
  end
  I-->>B: Validated outcome
  B->>B: Check intent, consent and domain rules
  B->>R: Finish only if claim is current
  B-->>U: Clarification, result or review card
```

This is the interpretation path for a newly claimed turn. Replays and backend-handled actions can avoid the interpreter entirely. The Python process has no RouteShare database connection, end-user JWT validation or Redis dependency. The same interpreter can be exercised locally with just a service secret.

## Try it locally

Use a Python environment compatible with the pinned [requirements](requirements.txt). The [container](Dockerfile) uses Python 3.14. From the repository root, create a virtual environment and a private configuration file.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

On Windows PowerShell, activate with `.\.venv\Scripts\Activate.ps1` and use `Copy-Item .env.example .env` on first setup. Generate a development-only secret with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Store it as `ASSISTANT_INTERNAL_SECRET` in the local environment file. The service requires at least 32 characters after trimming.

Choose a provider mode. Leave any unused example values blank.

| Mode | Interpreter configuration | Expected behavior |
| --- | --- | --- |
| Local rules only | Set the secret and leave `ASSISTANT_MODEL` blank | Recognized phrases work offline. Unsupported free text can yield `UNAVAILABLE`. |
| OpenAI | Set `OPENAI_API_KEY` and `ASSISTANT_MODEL`. Leave `ASSISTANT_BASE_URL` blank. | Uses the default OpenAI API base. |
| Compatible endpoint | Set `ASSISTANT_BASE_URL`, `API_KEY` and `ASSISTANT_MODEL`. | The adapter appends `/chat/completions` to the base URL. Include any required version prefix once. |

```sh
python -m uvicorn assistant_api:app --env-file .env --host 127.0.0.1 --port 8100
```

On Windows, [start.ps1](start.ps1) launches the repository's virtual environment with these settings. Check readiness in a second terminal with `curl -fsS http://127.0.0.1:8100/health/ready`.

### First request without a model

Run this Python snippet in the activated environment from the repository root. It reads the development secret without printing it and sends a synthetic message to the loopback server.

```python
import json
from urllib.request import Request, urlopen
from dotenv import dotenv_values

payload = {"text": "Tìm hai ghế đi Thủ Đức", "vietnamNow": "2026-12-25T07:00:00+07:00"}
request = Request(
    "http://127.0.0.1:8100/internal/v1/interpret",
    data=json.dumps(payload).encode(),
    headers={
        "Content-Type": "application/json",
        "x-assistant-service-key": dotenv_values(".env")["ASSISTANT_INTERNAL_SECRET"],
    },
)
with urlopen(request, timeout=25) as response:
    print(json.load(response))
```

Expected interpretation, with JSON field order ignored:

```json
{
  "status": "INTERPRETED",
  "intent": "SEARCH_TRIPS",
  "patch": {"destinationText": "Thủ Đức", "seatsNeeded": 2}
}
```

To connect the application, set `ASSISTANT_CHAT_ENABLED=true` in Backend, set `ASSISTANT_INTERPRETER_URL=http://127.0.0.1:8100` when both processes run on the same host, and supply the same internal secret. Keep the secret out of Mobile and browser bundles. Container deployments need an address reachable from the Backend container.

## HTTP contract

[assistant_api.py](assistant_api.py) defines two endpoints. Interactive docs and the OpenAPI endpoint are disabled.

| Endpoint | Contract |
| --- | --- |
| `GET /health/ready` | Returns `{"status":"ok"}` after startup. It does not probe a model or Backend. |
| `POST /internal/v1/interpret` | Requires `x-assistant-service-key`. Streams a maximum of 16,384 bytes and validates the JSON as [Context](interpretation.py). |

The service distinguishes **request errors** from **interpretation outcomes**. A 401 indicates a missing or incorrect service key. A 413 means the encoded body exceeded the byte limit. A 422 indicates invalid context, such as a clock missing the required `+07:00` offset. A well-formed request can still return HTTP 200 with any of these outcomes.

| Status | Meaning | Caller behavior |
| --- | --- | --- |
| `INTERPRETED` | A recognized intent with validated fields | Apply only the permitted fields and run domain checks. |
| `AMBIGUOUS` | The interpretation needs clarification | Ask for the unresolved field. An ambiguous intent cannot update search criteria. |
| `OUT_OF_SCOPE` | The message falls outside supported assistance | Keep the conversation within product scope. |
| `UNAVAILABLE` | No usable interpretation was obtained | Offer a retry or normal application flow. Never report a successful action. |

Context limits include 2,000 characters of current text, three recent user turns of up to 250 characters each, and ten result references. UTF-8 bytes and character counts differ. A request can satisfy every field limit and still exceed the total byte budget.

## How a turn is interpreted

1. **Parse known expressions.** [interpretation.py](interpretation.py) handles common Vietnamese commands, searches and short answers. The reply “hai” can supply two seats when an active search is waiting for `SEATS`. The same word in isolation is insufficient.
2. **Respect the draft.** An active `PUBLISH_TRIP` turn bypasses the local search parser. A driver's correction should stay attached to their publication draft.
3. **Call the provider when needed.** [openai_provider.py](openai_provider.py) adapts an OpenAI-compatible JSON response. It requests JSON mode, limits completion tokens to 600, reads up to 32 KiB and requires a complete response with finish reason `stop`.
4. **Validate relationships across fields.** Pydantic checks the shape and intent-specific rules. A result question must accompany `RESULT_DETAILS`. A publication patch requires `PUBLISH_TRIP`. A help response needs a supported help topic.
5. **Return control to Backend.** The [NestJS client](https://github.com/RouteShare-SEP392/Backend/blob/main/src/modules/assistant/services/assistant-interpretation.client.ts) validates the integration outcome. A place name still needs resolution and a trip reference still needs authorization.

### Resource limits and privacy

Blocking work runs in a thread pool. A bounded semaphore admits four concurrent provider calls per Python process. A fifth overlapping call fails fast when no slot is available. This is local backpressure. Multiple workers each have their own limit.

The provider adapter supplies a 20-second socket timeout. Backend sets a 24-second abort timer on its HTTP request. These measure different scopes. A caller timing out does not prove all downstream work stopped.

The provider receives the serialized context, which may include user text and location descriptions. The request sets `store: false`. Treat provider selection, retention policy and data minimization as deployment decisions. Avoid logging raw turns, service keys and provider responses.

## Two messages, one conversation

Redis coordination lives in [AssistantSessionService](https://github.com/RouteShare-SEP392/Backend/blob/main/src/modules/assistant/services/assistant-session.service.ts). Consider the user retrying a message while the first provider request is still running.

| Event | Backend behavior |
| --- | --- |
| A new turn claims the session | A Lua script checks the session and records a token with a 45-second deadline. |
| A second request arrives during the claim | A live claim can yield `PROCESSING`. Conflicting reuse of a message ID is rejected. |
| A completed message is repeated | The same ID and fingerprint can replay the stored reply. |
| An old worker finishes late | The finish script checks session ID, claim token and deadline before replacing state. |

The session TTL is 30 minutes. A Redis sorted set tracks a rolling limit of ten distinct turns per minute per owner. The claim and finish scripts use Redis time so competing API instances share a clock for those decisions.

A short-lived replay record handles conversation retries. Booking and publication still require durable reconciliation in Backend. Losing a chat session cannot be used as evidence that an earlier write failed.

### Action boundaries

- **Search and result questions** use live Backend data. A result number refers to the current result set.
- **Upcoming trips and history** require explicit consent and owner-scoped reads. When a role is specified, keep that role's scope.
- **Booking** passes through Backend review, authorization, availability and price checks.
- **Driver publication** supports a single trip in chat. The owner must explicitly confirm a complete route preview. Recurring publication stays in the application workflow.

## Extending the interpreter

For a new phrase that maps to an existing intent, start with one positive example and one near miss. A destination containing a number, for example, must not become a seat count simply because the parser found a digit.

For a new intent, make the caller and interpreter changes together. Define the allowed fields and invalid combinations in the Pydantic models, update the provider instructions, and add the corresponding checks in the NestJS client. Define who may execute the action and what confirmation it needs before exposing a new Mobile control. Test invalid JSON, a well-formed response with the wrong fields, and a replayed message separately.

## Testing and operations

```sh
python -m unittest discover -s tests
```

[Interpretation tests](tests/test_interpretation.py) cover parsing and outcome validation. [Internal API tests](tests/test_internal_api.py) exercise the service boundary. A deterministic smoke test can succeed while provider configuration is broken. For provider acceptance, use a synthetic free-form turn outside the local parser and inspect the structured status.

| Symptom | First check |
| --- | --- |
| Readiness succeeds, free text fails | Check the selected key name, model, base URL, provider compatibility and concurrent call limit. |
| A request returns 422 | Check `vietnamNow`, extra fields, draft types and context length. |
| A reply is correct but no trip appears | Inspect Backend place resolution, search constraints and current availability. |
| Repeated messages remain in progress | Inspect Backend claim lifetime and Redis health. Preserve the original request identity. |

Production uses a non-root [image](Dockerfile) on the private Backend Compose network. Deploy by digest and follow the [Backend deployment guide](https://github.com/RouteShare-SEP392/Backend/blob/main/deploy/SETUP.md) for SSM, runtime parameters, readiness and rollback. A service key belongs on a private service boundary. Keep port 8100 off the public client path.
