# RouteShare AI Assistant

A private FastAPI service that converts Vietnamese messages into typed intents and draft updates. A small deterministic parser handles predictable input. An optional language model handles less structured turns. The [NestJS conversation service](https://github.com/RouteShare-SEP392/Backend/blob/main/src/modules/assistant/services/assistant-conversation.service.ts) decides which actions the authenticated user can take.

[Local setup](#try-it-locally) · [Inference](#routing-and-validation) · [Concurrency](#backpressure-and-timeouts) · [Redis](#redis-turn-coordination) · [Transactions](#idempotent-publication) · [HTTP](#http-contract) · [Tests](#testing-and-operations)

## Engineering decisions

| Failure mode | Mechanism | Trade-off |
| --- | --- | --- |
| Simple answers incur model latency | Context-aware rules before inference | Narrow rules intentionally leave complex edits to the provider. |
| A blocking provider call stalls unrelated requests | Starlette thread pool and a nonblocking semaphore | Saturated workers can return an unavailable outcome. |
| Valid JSON contains an invalid action | Strict Pydantic models, cross-field validation and a second check in NestJS | Both runtimes must evolve together. |
| Two turns edit the same draft | Redis Lua claim and conditional finish | One owner can have only one live claim for the session. |
| A late model response overwrites a newer reply | Redis time, claim deadline and ownership token | A late result can be discarded after consuming provider time. |
| A confirmation is retried after the database commits | Stable trip identity and a PostgreSQL transaction-scoped advisory lock | Deduplication applies to the same preview. A new preview has a new identity. |

## Request path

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

## Routing and validation

**Fast path.** [The parser](interpretation.py) recognizes a limited set of full expressions and contextual answers. For example, “hai” means two seats only when a search is waiting for a seat count. A simple destination can be extracted locally. A sentence containing extra time or pickup criteria must not be silently reduced to a destination.

**Provider path.** A local miss can invoke the [provider adapter](openai_provider.py). An active publication draft skips the search parser so that a correction stays in the right workflow. Without a configured provider, a turn that needs inference returns `UNAVAILABLE`. The adapter makes one application-level attempt per invocation. It has no automatic retry loop.

**Validation boundary.** JSON mode helps with serialization. It cannot establish that an interpretation is valid or authorized.

| Layer | Example of a rejected or constrained input |
| --- | --- |
| [FastAPI handler](assistant_api.py) | Authenticates the service before consuming the body and enforces a byte limit while streaming. |
| [Pydantic context](interpretation.py) | Rejects extra fields and timestamps without the required Vietnam offset. |
| Provider adapter | Reads up to 32 KiB and requires a complete response with finish reason `stop`. |
| Interpretation validator | A search patch must fit the draft schema. Publication details require a publication intent. A result question must accompany the correct intent. |
| [NestJS interpretation client](https://github.com/RouteShare-SEP392/Backend/blob/main/src/modules/assistant/services/assistant-interpretation.client.ts) | Checks the returned structure again before the conversation service uses it. |
| Backend domain services | Resolve actual places, enforce ownership, require consent for personal reads and obtain explicit confirmation before durable actions. |

A model can still choose the wrong valid intent. Sensitive reads and writes therefore need independent application checks. For publication, the driver reviews a complete single-trip preview before confirming.

## Backpressure and timeouts

The HTTP handler awaits `run_in_threadpool` because the provider uses blocking `urllib` I/O. Moving the call off the event loop keeps it available for other requests. The thread pool alone would still let slow calls consume shared capacity.

The provider adapter uses `BoundedSemaphore(4)` with a nonblocking acquire. When four calls are in progress, a fifth provider-bound turn that reaches the gate immediately returns through the unavailable path. A `finally` block releases the slot on success or failure. Rule-only turns bypass the semaphore but still share the thread pool.

| Budget | Scope | What happens at the boundary |
| --- | --- | --- |
| 4 concurrent calls | One provider instance per Python process | Excess provider work is shed. Additional processes multiply potential concurrency. |
| 600 completion tokens | One model request | Incomplete responses fail the finish-reason check. |
| 20 seconds | Provider socket timeout | A blocking I/O timeout can produce `UNAVAILABLE`. This is not a total wall-clock deadline. |
| 24 seconds | NestJS HTTP abort timer | Backend stops waiting for interpretation. The Python thread may continue until its call returns. |
| 45 seconds | Redis turn claim | A late attempt to finish the turn fails the ownership or deadline check. |

**Capacity example.** At a hypothetical mean provider time of two seconds, four continuously occupied slots would complete roughly two provider calls per second per process. This estimate excludes scheduling overhead, local parses, errors and upstream quotas. Measure actual slot occupancy and provider latency before adding workers.

## Redis turn coordination

A mobile retry and a slow response can reach different NestJS instances. A process-local mutex would protect only one instance. [AssistantSessionService](https://github.com/RouteShare-SEP392/Backend/blob/main/src/modules/assistant/services/assistant-session.service.ts) coordinates them through two short Redis Lua scripts. Inference runs between the scripts, outside a database transaction.

1. **Claim.** Check the owner session and conversation ID. A completed message ID with the same fingerprint can replay the previous reply. Conflicting reuse returns `CONFLICT`. An active claim can return `PROCESSING`.
2. **Rate limit.** Use Redis time and a sorted set to remove expired entries and count distinct turns in a rolling 60-second window. At ten entries, a new turn can receive `LIMITED` with a retry delay. The owner-specific keys share a Redis hash tag.
3. **Execute.** Record the message ID, fingerprint, claim token and deadline. Then call the interpreter or a Backend handler. Other requests can observe the claim while that work runs.
4. **Finish.** Replace the session only when the session ID and token still match and the deadline has not passed. A failed conditional write yields `STALE` in the conversation service.

The session TTL is 30 minutes. The conversation service bounds the processed-message map to 40 entries. This replay window is useful for network retries, but an expired session or evicted reply cannot establish whether a database write succeeded.

## Idempotent publication

**Failure case.** A driver confirms a preview, PostgreSQL commits the trip and the response is lost. The same confirmation arrives again after the ten-minute Redis preview has expired.

The [publication coordinator](https://github.com/RouteShare-SEP392/Backend/blob/main/src/modules/assistant/services/assistant-publication.service.ts) derives a stable trip ID from the owner-scoped preview key and checks for a persisted trip first. If the preview is missing, it checks the database again to cover a concurrent commit. If neither record exists, the driver must review a new preview.

```text
Confirmation with a prepared preview
  BEGIN
    Acquire pg_advisory_xact_lock for the derived trip ID
    Read the trip again by ID and driver
    If present, return it as an existing trip
    Otherwise, write the trip and itinerary through the same manager
  COMMIT
  Schedule lifecycle jobs only for a newly created trip
```

The [transaction owner](https://github.com/RouteShare-SEP392/Backend/blob/main/src/modules/trips/services/trips.service.ts) takes the advisory lock before the second lookup because two requests can both miss the first read. The [publication writer](https://github.com/RouteShare-SEP392/Backend/blob/main/src/modules/trips/services/publication/trip-publication.service.ts) participates in that transaction. A write failure rolls back the dependent records. A queue failure after commit cannot undo the trip. Check lifecycle scheduling separately before initiating another publication.

**Scope of the guarantee.** The Redis token protects the conversation draft. The PostgreSQL lock and stable ID protect creation of a specific trip. Neither mechanism guarantees that an external model will be called exactly once.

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

### Data exposure

The adapter serializes the bounded context into the provider request. This can include user text, recent turns, places and result references. It requests `store: false`. Review provider retention separately and keep raw prompts, account data, model responses and credentials out of diagnostic logs.

## Diagnosing bottlenecks

These are suggested measurements for an investigation. Several errors share the same UNAVAILABLE status. Use the failure class and request timing to narrow the cause without recording raw message content.

| Symptom | Compare first | Likely next step |
| --- | --- | --- |
| Provider spend rises | Provider calls per turn versus local parser hits, grouped by intent | Check for a regression in common phrases before widening parser rules. |
| Fast failures under load | Slot saturation versus provider errors and response validation failures | Separate local admission failures from upstream outages. |
| Slow replies followed by duplicate sends | Provider duration, HTTP aborts, replay hits and stale finishes | Preserve message IDs and inspect the deadline that fired first. |
| Health check passes but free text fails | A deterministic probe and a provider-dependent synthetic probe | Check endpoint, key selection and JSON compatibility. Readiness covers startup only. |
| A preview disappears after confirmation | Owner-scoped persisted trip and lifecycle state | Reconcile the existing identity before asking for a new preview. |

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

## Extending the interpreter

For a new phrase that maps to an existing intent, start with one positive example and one near miss. A destination containing a number, for example, must not become a seat count simply because the parser found a digit.

For a new intent, make the caller and interpreter changes together. Define the allowed fields and invalid combinations in the Pydantic models, update the provider instructions, and add the corresponding checks in the NestJS client. Define who may execute the action and what confirmation it needs before exposing a new Mobile control. Test invalid JSON, a well-formed response with the wrong fields, and a replayed message separately.

## Testing and operations

```sh
python -m unittest discover -s tests
```

[Interpretation tests](tests/test_interpretation.py) cover parsing and outcome validation. [Internal API tests](tests/test_internal_api.py) exercise the service boundary. A deterministic smoke test can succeed while provider configuration is broken. For provider acceptance, use a synthetic free-form turn outside the local parser and inspect the structured status.

Production uses a non-root [image](Dockerfile) on the private Backend Compose network. Deploy by digest and follow the [Backend deployment guide](https://github.com/RouteShare-SEP392/Backend/blob/main/deploy/SETUP.md) for SSM, runtime parameters, readiness and rollback. A service key belongs on a private service boundary. Keep port 8100 off the public client path.
