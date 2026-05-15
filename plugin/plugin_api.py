"""
Hermes Chat — Dashboard Plugin Backend

FastAPI router providing session management, LLM chat streaming,
file upload, and configuration endpoints for the hermes-chat plugin.

Architecture:
  - router = APIRouter() at module level
  - In-memory state dicts (SESSIONS, STREAMS, CANCEL_FLAGS) protected by threading.Lock
  - File-based session persistence in ~/.hermes/sessions/ (compatible with Hermes WebUI format)
  - StreamChannel bridges sync agent thread -> async SSE generator
  - _ENV_LOCK serializes os.environ access for AIAgent thread safety

Security:
  These routes are mounted at /api/plugins/hermes-chat/ and are subject to the
  Dashboard's global auth middleware — all /api/* routes require the
  X-Hermes-Session-Token header. The frontend bundle (dist/index.js) reads
  window.__HERMES_SESSION_TOKEN__ and includes it on every API call.
  SSE streaming passes the token as a ?token= query parameter since EventSource
  cannot set custom headers; the stream endpoint extracts it from the query string.
  Only use on localhost. Do not expose --host 0.0.0.0.
"""

import asyncio
import json
import os
import queue
import shutil
import threading
import time
import uuid
from typing import Any
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

router = APIRouter()

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_HERMES_HOME = Path(os.environ.get("HERMES_HOME", os.path.expanduser("~/.hermes"))).resolve()
_SESSION_DIR = _HERMES_HOME / "sessions"
_MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB
_SSE_HEARTBEAT = b": heartbeat\n\n"
_SSE_HEARTBEAT_SECONDS = 30

# ---------------------------------------------------------------------------
# In-memory state (thread-safe)
# ---------------------------------------------------------------------------

_SESSIONS: dict[str, dict] = {}       # session_id -> session dict (write-through to disk)
_STREAMS: dict[str, "StreamChannel"] = {}  # stream_id -> channel
_CANCEL_FLAGS: dict[str, bool] = {}       # stream_id -> cancel requested
_AGENT_THREADS: dict[str, threading.Thread] = {}  # stream_id -> thread

_state_lock = threading.Lock()
_ENV_LOCK = threading.Lock()  # serializes os.environ around AIAgent creation

# ---------------------------------------------------------------------------
# StreamChannel — Sync producer / Async consumer bridge
# ---------------------------------------------------------------------------


class StreamChannel:
    """Bidirectional bridge: sync agent thread -> async SSE generator.

    Uses two queues internally:
    - _sync_queue: always safe to put() from any thread (queue.Queue)
    - _async_queue: consumed by the FastAPI async generator (asyncio.Queue)

    The async_get() method lazily captures the running event loop on first
    call (from the SSE generator context). If the producer pushes events
    before async_get() is called, those events go to both queues via
    put_nowait on the async side.
    """

    def __init__(self):
        self._sync_queue: queue.Queue = queue.Queue()
        self._async_queue: asyncio.Queue = asyncio.Queue()
        self._loop: asyncio.AbstractEventLoop | None = None

    # -- producer (any thread) ------------------------------------------------

    def put(self, event: str, data: dict) -> None:
        """Push an SSE event. Thread-safe — call from any thread."""
        item = {"event": event, "data": data}
        self._sync_queue.put(item)
        # Best-effort async delivery if loop is already registered
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._async_queue.put_nowait, item)

    # -- consumer (async generator thread) ------------------------------------

    async def async_get(self) -> dict:
        """Pop the next event. Call from the SSE generator coroutine only."""
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        return await self._async_queue.get()

    async def async_get_nowait(self) -> dict | None:
        """Non-blocking read (for shutdown checks)."""
        try:
            return self._async_queue.get_nowait()
        except asyncio.QueueEmpty:
            return None


# ---------------------------------------------------------------------------
# Pydantic request / response models
# ---------------------------------------------------------------------------


class NewSessionRequest(BaseModel):
    title: str = "New Chat"


class RenameRequest(BaseModel):
    session_id: str
    title: str


class DeleteRequest(BaseModel):
    session_id: str


class DuplicateRequest(BaseModel):
    session_id: str
    title: str | None = None


class ChatStartRequest(BaseModel):
    session_id: str
    message: str
    model: str = ""
    attachments: list[str] = Field(default_factory=list)


class SteerRequest(BaseModel):
    stream_id: str


class SessionResponse(BaseModel):
    session_id: str
    title: str
    model: str
    session_start: float
    last_updated: float
    message_count: int
    preview: str = ""


class SessionListResponse(BaseModel):
    sessions: list[SessionResponse]
    total: int


class NewSessionResponse(BaseModel):
    session_id: str
    title: str


class ChatStartResponse(BaseModel):
    stream_id: str
    session_id: str


class StreamStatusResponse(BaseModel):
    active: bool


class ConfigResponse(BaseModel):
    default_model: str
    default_provider: str
    available_models: list[str] = Field(default_factory=list)


class UploadResponse(BaseModel):
    file_name: str
    size: int
    path: str


# ---------------------------------------------------------------------------
# Session helpers (file-based)
# ---------------------------------------------------------------------------


def _get_session_dir() -> Path:
    """Ensure the sessions directory exists and return it."""
    _SESSION_DIR.mkdir(parents=True, exist_ok=True)
    return _SESSION_DIR


def _session_path(session_id: str) -> Path:
    """Return the path to a session file. Supports .json and .jsonl with or without session_ prefix."""
    d = _get_session_dir()
    # Try patterns: {id}.json, session_{id}.json, {id}.jsonl, session_{id}.jsonl
    candidates = [
        d / f"{session_id}.json",
        d / f"session_{session_id}.json",
        d / f"{session_id}.jsonl",
        d / f"session_{session_id}.jsonl",
    ]
    for p in candidates:
        if p.exists():
            return p
    return candidates[0]  # Will fail later with a clear 404


def _load_session_data(path: Path) -> dict | None:
    """Load a session file, supporting both .json (single dict) and .jsonl (JSON Lines) formats.

    .jsonl format: first line is session_meta, subsequent lines are messages.
    .json format: single JSON dict with messages key.
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    if path.suffix == ".jsonl":
        # JSON Lines format used by Hermes WebUI.
        lines = [l.strip() for l in raw.split("\n") if l.strip()]
        if not lines:
            return None
        session: dict = {}
        messages: list[dict] = []
        for line in lines:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if obj.get("role") == "session_meta":
                session["session_id"] = obj.get("session_id", path.stem)
                session["title"] = obj.get("title", "Untitled")
                session["model"] = obj.get("model", "")
                session["created_at"] = obj.get("created_at", 0)
                session["updated_at"] = obj.get("updated_at", 0)
                session["session_start"] = obj.get("session_start", obj.get("created_at", 0))
                session["last_updated"] = obj.get("last_updated", obj.get("updated_at", 0))
            else:
                messages.append(obj)
        session["messages"] = messages
        return session
    # Standard .json format
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _load_session(session_id: str) -> dict | None:
    """Load a session from disk. Returns None if not found."""
    path = _session_path(session_id)
    if not path.exists():
        return None
    return _load_session_data(path)


def _save_session(session: dict) -> None:
    """Persist a session dict to disk (atomic write). Uses .json extension."""
    sid = session["session_id"]
    d = _get_session_dir()
    path = d / f"{sid}.json"
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        with open(tmp, "w") as f:
            json.dump(session, f, indent=2, ensure_ascii=False)
        tmp.replace(path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _delete_session_file(session_id: str) -> None:
    """Remove a session file from disk (checks all known patterns)."""
    d = _get_session_dir()
    for fname in (
        f"{session_id}.json",
        f"session_{session_id}.json",
        f"{session_id}.jsonl",
        f"session_{session_id}.jsonl",
    ):
        (d / fname).unlink(missing_ok=True)


def _safe_timestamp(val: Any) -> float:
    """Normalise a ``last_updated`` value to a float for sorting.

    Session files written by different versions of the hermes agent may
    store the timestamp as a Unix float (``1234567890.0``) or as a string
    (``\"2026-05-09T22:55:52.671597\"``).  Both are common.  This helper
    normalises to float so the sort doesn't crash with
    ``TypeError: '<' not supported between instances of 'float' and 'str'``.
    """
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        import datetime
        # Try ISO format: "2026-05-09T22:55:52.671597"
        try:
            dt = datetime.datetime.fromisoformat(val)
            return dt.timestamp()
        except ValueError:
            pass
        # Try parsing with dateutil (installed as dep of hermes-agent)
        try:
            from dateutil.parser import parse as dt_parse
            return dt_parse(val).timestamp()
        except Exception:
            pass
    return 0.0


def _list_sessions(limit: int = 50, offset: int = 0) -> tuple[list[dict], int]:
    """List REAL user sessions via SessionDB (excludes cron, gateway, children).

    Returns (sessions, total_count) sorted by last_active descending.
    """
    try:
        import sys as _sys
        _root = __import__("pathlib").Path("/home/julio/.hermes/hermes-agent")
        if str(_root) not in _sys.path:
            _sys.path.insert(0, str(_root))
        import hermes_state as _hs
        db = _hs.SessionDB()
        raw = db.list_sessions_rich(
            limit=limit,
            offset=offset,
            exclude_sources=["cron", "gateway", "webhook", "api_server"],
            include_children=False,
        )
    except Exception as _exc:
        import logging as _log
        _log.getLogger("hermes-chat").warning("SessionDB list error: %s", _exc, exc_info=True)
        raw = []
    sessions = []
    for s in raw:
        sid = s.get("id") or ""
        sessions.append({
            "session_id": sid,
            "title": s.get("title") or "Untitled",
            "model": s.get("model") or "",
            "session_start": _safe_timestamp(s.get("started_at", 0)),
            "last_updated": _safe_timestamp(s.get("last_active", s.get("ended_at", 0))),
            "message_count": s.get("message_count", 0),
            "preview": (s.get("preview") or "")[:120],
            "platform": s.get("source") or "",
            "source": s.get("source") or "",
        })
    total = len(sessions)
    if not sessions:
        return _list_sessions_fs(limit, offset)
    return sessions, total


def _list_sessions_fs(limit: int = 50, offset: int = 0) -> tuple[list[dict], int]:
    """Fallback: scan filesystem for session files."""
    sdir = _get_session_dir()
    all_sessions: list[dict] = []
    for fpath in sdir.iterdir():
        if fpath.suffix not in (".json", ".jsonl"):
            continue
        try:
            data = _load_session_data(fpath)
        except OSError:
            continue
        if data is None:
            continue
        preview = ""
        messages = data.get("messages", []) or []
        for m in messages:
            if m.get("role") == "user" and m.get("content"):
                preview = str(m["content"])[:120]
                break
        all_sessions.append({
            "session_id": data.get("session_id", fpath.stem),
            "title": data.get("title", "Untitled"),
            "model": data.get("model", ""),
            "session_start": _safe_timestamp(data.get("session_start", 0.0)),
            "last_updated": _safe_timestamp(data.get("last_updated", 0.0)),
            "message_count": len(messages),
            "preview": preview or "",
        })
    all_sessions.sort(key=lambda s: s["last_updated"], reverse=True)
    total = len(all_sessions)
    return all_sessions[offset:offset + limit], total
    return all_sessions[offset : offset + limit], total


def _new_session_id() -> str:
    return uuid.uuid4().hex[:12]


def _create_session(title: str = "New Chat", model: str = "") -> dict:
    session_id = _new_session_id()
    now = time.time()
    session = {
        "session_id": session_id,
        "title": title,
        "model": model,
        "messages": [],
        "session_start": now,
        "last_updated": now,
    }
    with _state_lock:
        _SESSIONS[session_id] = session
    _save_session(session)
    return session


# ---------------------------------------------------------------------------
# Model / provider resolution
# ---------------------------------------------------------------------------


def _resolve_model_provider(model: str) -> tuple[str, str, str, str]:
    """Resolve model + provider + api_key + base_url from config.

    Args:
        model: User-specified model string, or "" for default.

    Returns:
        (resolved_model, provider_name, api_key, base_url)
    """
    from hermes_cli.config import load_config

    cfg = load_config()
    model_cfg = cfg.get("model", {})
    providers_cfg = cfg.get("providers", {})

    # Defaults
    default_model = model_cfg.get("default", "deepseek-v4-flash")
    default_provider = model_cfg.get("provider", "opencode-go")
    default_base_url = model_cfg.get("base_url", "")

    # Resolve aliases: user types "flash" -> actual model name
    ALIASES = {
        "flash": "deepseek-v4-flash",
        "pro": "deepseek-v4-pro",
        "opus": "claude-sonnet-4",
        "sonnet": "claude-sonnet-4",
        "haiku": "claude-haiku-3-5",
        "gpt4o": "gpt-4o",
        "mini": "minimax-m2.5-free",
        "zen": "opencode-zen",
        "go": "opencode-go",
    }

    resolved_model = ALIASES.get(model.lower().strip(), model) if model else default_model
    provider = default_provider
    base_url = default_base_url

    # Find provider for resolved model
    # Check if the resolved model has a known provider prefix
    for prov_name, prov_cfg in providers_cfg.items():
        if not isinstance(prov_cfg, dict):
            continue
        # Some providers list models they support
        prov_models = prov_cfg.get("models") or []
        if resolved_model in prov_models or resolved_model.startswith(prov_name.replace("_", "-")):
            provider = prov_name
            break

    # Resolve API key and base URL for the chosen provider
    api_key = ""
    resolved_base_url = base_url

    if provider in providers_cfg:
        prov = providers_cfg[provider]
        if isinstance(prov, dict):
            # API key from env var name stored in config, or direct value
            key_ref = prov.get("api_key", "")
            if key_ref.startswith("$"):
                api_key = os.environ.get(key_ref[1:], "")
            else:
                api_key = os.environ.get(key_ref, "") if key_ref else ""
            resolved_base_url = prov.get("base_url", "") or base_url

    # Fallback: try env vars
    if not api_key:
        for var in ["OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "HERMES_API_KEY"]:
            if os.environ.get(var):
                api_key = os.environ[var]
                break

    return resolved_model, provider, api_key, resolved_base_url or default_base_url


# ---------------------------------------------------------------------------
# Agent thread helpers
# ---------------------------------------------------------------------------


def _build_agent_env(session_id: str) -> dict:
    """Build the per-thread environment block for AIAgent.

    The AIAgent reads os.environ for HERMES_HOME, API keys, session
    context, etc. This dict is applied under _ENV_LOCK before agent
    creation to prevent cross-thread corruption.
    """
    return {
        "HERMES_HOME": str(_HERMES_HOME),
        "HERMES_SESSION_KEY": session_id,
        "TERMINAL_CWD": str(_HERMES_HOME),
    }


def _cleanup_stream(stream_id: str) -> None:
    """Idempotent stream cleanup — safe to call multiple times."""
    with _state_lock:
        _STREAMS.pop(stream_id, None)
        _CANCEL_FLAGS.pop(stream_id, None)
        _AGENT_THREADS.pop(stream_id, None)


def _run_agent(
    session_id: str,
    message: str,
    model: str,
    stream_id: str,
    attachments: list[str] | None = None,
    model_provider: str | None = None,
) -> None:
    """Background thread: runs AIAgent and pushes SSE events to the stream.

    Designed to run in a daemon threading.Thread. Pushes events via the
    shared StreamChannel for consumption by the SSE StreamingResponse.
    """
    import sys

    # Ensure hermes-agent is importable
    agent_path = str(_HERMES_HOME / "hermes-agent")
    if agent_path not in sys.path:
        sys.path.insert(0, agent_path)

    channel = _STREAMS.get(stream_id)
    if channel is None:
        return  # cancelled before we started

    try:
        # Resolve model / provider
        resolved_model, provider, api_key, base_url = _resolve_model_provider(model or "")

        # Signal start
        channel.put("stream_start", {"session_id": session_id, "stream_id": stream_id})

        # Load session messages
        session = _load_session(session_id) or {"session_id": session_id, "messages": [], "model": resolved_model}
        conv_history = session.get("messages", []) or []

        # Build thread-safe env context
        env_patch = _build_agent_env(session_id)

        # Create AIAgent under _ENV_LOCK to prevent os.environ corruption
        with _ENV_LOCK:
            saved_environ = os.environ.copy()
            os.environ.update(env_patch)
            try:
                # Callbacks bridge agent events -> SSE stream
                stream_callback = lambda chunk, **kw: channel.put("text_delta", {"delta": chunk})
                thinking_callback = lambda chunk, **kw: channel.put("reasoning_delta", {"delta": chunk})
                tool_start_cb = lambda name, args, **kw: channel.put("tool_call", {"id": str(uuid.uuid4())[:8], "name": name, "arguments": args})
                tool_complete_cb = lambda name, result, **kw: channel.put("tool_result", {"name": name, "result": str(result)[:2000]})

                from run_agent import AIAgent
                agent = AIAgent(
                    model=resolved_model,
                    provider=provider,
                    api_key=api_key,
                    base_url=base_url,
                    session_id=session_id,
                    stream_delta_callback=stream_callback,
                    reasoning_callback=thinking_callback,
                    tool_start_callback=tool_start_cb,
                    tool_complete_callback=tool_complete_cb,
                    quiet_mode=True,
                )
            finally:
                os.environ.clear()
                os.environ.update(saved_environ)

        # Run the conversation
        result = agent.run_conversation(
            user_message=message,
            conversation_history=conv_history,
        )

        # Check for cancellation during the run
        if _CANCEL_FLAGS.get(stream_id):
            channel.put("cancel", {"reason": "user_interrupt"})
            _cleanup_stream(stream_id)
            return

        # Update session with new messages
        updated_messages = result.get("messages", conv_history)
        session["messages"] = updated_messages
        session["last_updated"] = time.time()

        # Auto-title from first exchange
        if session.get("title", "New Chat") == "New Chat" and updated_messages:
            for m in updated_messages:
                if m.get("role") == "assistant" and m.get("content"):
                    title = str(m["content"]).strip()[:60]
                    if title:
                        session["title"] = title
                        channel.put("title", {"title": title})
                    break

        _save_session(session)

        # Final state
        final_response = result.get("final_response", "") or ""
        if final_response:
            channel.put("text_delta", {"delta": final_response})  # may have more content
        channel.put("stream_end", {"session_id": session_id, "stream_id": stream_id})

    except Exception as exc:
        try:
            channel.put("error", {
                "message": str(exc),
                "type": type(exc).__name__,
            })
        except Exception:
            pass  # channel may be closed
    finally:
        _cleanup_stream(stream_id)


# ---------------------------------------------------------------------------
# SSE generator
# ---------------------------------------------------------------------------


async def _sse_generator(stream_id: str, channel: StreamChannel):
    """Async generator yielding SSE-formatted bytes.

    Consumes from StreamChannel with a heartbeat every 30 s to keep
    the connection alive through proxies.
    """
    try:
        while True:
            try:
                event = await asyncio.wait_for(
                    channel.async_get(),
                    timeout=_SSE_HEARTBEAT_SECONDS,
                )
            except asyncio.TimeoutError:
                yield _SSE_HEARTBEAT
                continue

            event_name = event.get("event", "")
            event_data = event.get("data", {})

            # Serialise payload
            payload = json.dumps(event_data, ensure_ascii=False, default=str)
            sse_bytes = f"event: {event_name}\ndata: {payload}\n\n".encode("utf-8")
            yield sse_bytes

            if event_name in ("stream_end", "error", "cancel"):
                break
    finally:
        # Cleanup if generator is cancelled (client disconnect)
        _cleanup_stream(stream_id)


# ===========================================================================
# Endpoints
# ===========================================================================


@router.get("/_dbcheck")
async def _db_check():
    import sys as _sys
    import traceback as _tb
    _root = "/home/julio/.hermes/hermes-agent"
    result = {"path": _root, "in_path": _root in _sys.path, "sys_path": _sys.path[:3]}
    try:
        if _root not in _sys.path:
            _sys.path.insert(0, _root)
        import hermes_state as _hs
        db = _hs.SessionDB()
        raw = db.list_sessions_rich(limit=3, exclude_sources=["cron","gateway"], include_children=False)
        result["ok"] = True
        result["count"] = len(raw)
        if raw:
            result["sample"] = {"id": raw[0].get("id"), "source": raw[0].get("source")}
    except Exception as e:
        result["ok"] = False
        result["error"] = str(e)
        result["traceback"] = _tb.format_exc()
    return result


# -- Sessions ----------------------------------------------------------------


@router.post("/session/new", response_model=NewSessionResponse)
async def create_session(body: NewSessionRequest):
    """Create a new chat session."""
    session = _create_session(title=body.title)
    return NewSessionResponse(session_id=session["session_id"], title=session["title"])


@router.get("/sessions", response_model=SessionListResponse)
async def list_sessions(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    """List sessions sorted by last_updated descending."""
    sessions, total = _list_sessions(limit=limit, offset=offset)
    return SessionListResponse(
        sessions=[SessionResponse(**s) for s in sessions],
        total=total,
    )


@router.get("/sessions/debug")
async def debug_sessions():
    """Debug: see raw session data including source."""
    import sys as _sys, traceback as _tb
    _root = "/home/julio/.hermes/hermes-agent"
    if _root not in _sys.path: _sys.path.insert(0, _root)
    try:
        import hermes_state as _hs
        db = _hs.SessionDB()
        raw = db.list_sessions_rich(limit=5, exclude_sources=["cron","gateway"], include_children=False)
        return {"ok": True, "count": len(raw), "samples": [{"id": s.get("id"), "source": s.get("source"), "title": s.get("title")} for s in raw]}
    except Exception as e:
        return {"ok": False, "error": str(e), "traceback": _tb.format_exc()}


@router.get("/session/{session_id}")
async def get_session(session_id: str):
    """Get a single session with full message history."""
    session = _load_session(session_id)
    if session is None:
        raise HTTPException(404, f"Session {session_id} not found")
    return session


@router.post("/session/rename")
async def rename_session(body: RenameRequest):
    """Rename a session."""
    session = _load_session(body.session_id)
    if session is None:
        raise HTTPException(404, f"Session {body.session_id} not found")
    session["title"] = body.title
    session["last_updated"] = time.time()
    _save_session(session)
    return {"ok": True, "session_id": body.session_id, "title": body.title}


@router.post("/session/delete")
async def delete_session(body: DeleteRequest):
    """Delete a session."""
    with _state_lock:
        _SESSIONS.pop(body.session_id, None)
    _delete_session_file(body.session_id)
    return {"ok": True, "session_id": body.session_id}


@router.post("/session/duplicate")
async def duplicate_session(body: DuplicateRequest):
    """Duplicate a session."""
    session = _load_session(body.session_id)
    if session is None:
        raise HTTPException(404, f"Session {body.session_id} not found")
    new_id = _new_session_id()
    now = time.time()
    new_session = dict(session)
    new_session["session_id"] = new_id
    new_session["title"] = body.title or f"{session.get('title', 'Copy')} (copy)"
    new_session["session_start"] = now
    new_session["last_updated"] = now
    _save_session(new_session)
    with _state_lock:
        _SESSIONS[new_id] = new_session
    return NewSessionResponse(session_id=new_id, title=new_session["title"])


# -- Chat / Streaming --------------------------------------------------------


@router.post("/chat/start", response_model=ChatStartResponse)
async def chat_start(body: ChatStartRequest):
    """Start an agent turn — spawns a background thread and returns a stream_id.

    The caller then connects to GET /chat/stream?stream_id=... for SSE events.
    """
    stream_id = uuid.uuid4().hex
    channel = StreamChannel()
    with _state_lock:
        _STREAMS[stream_id] = channel

    thread = threading.Thread(
        target=_run_agent,
        args=(body.session_id, body.message, body.model, stream_id),
        kwargs={
            "attachments": body.attachments or [],
            "model_provider": None,
        },
        daemon=True,
    )
    with _state_lock:
        _AGENT_THREADS[stream_id] = thread
    thread.start()

    return ChatStartResponse(stream_id=stream_id, session_id=body.session_id)


@router.get("/chat/stream")
async def chat_stream(stream_id: str = Query(...)):
    """SSE streaming endpoint — consumes from StreamChannel and returns events.

    Connect after POST /chat/start. Events:
      stream_start, text_delta, reasoning_delta, tool_call,
      tool_result, stream_end, error, cancel, title
    """
    channel = _STREAMS.get(stream_id)
    if channel is None:
        raise HTTPException(404, f"Stream {stream_id} not found or already ended")

    return StreamingResponse(
        _sse_generator(stream_id, channel),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/chat/steer")
async def chat_steer(body: SteerRequest):
    """Interrupt / cancel a running stream."""
    stream_id = body.stream_id
    with _state_lock:
        if stream_id in _STREAMS:
            _CANCEL_FLAGS[stream_id] = True
            channel = _STREAMS.get(stream_id)
            if channel:
                channel.put("cancel", {"reason": "user_interrupt"})
            return {"ok": True, "stream_id": stream_id}
    raise HTTPException(404, f"Stream {stream_id} not found")


@router.get("/chat/stream/status", response_model=StreamStatusResponse)
async def stream_status(stream_id: str = Query(...)):
    """Check whether a stream is still active."""
    with _state_lock:
        active = stream_id in _STREAMS and not _CANCEL_FLAGS.get(stream_id, False)
    return StreamStatusResponse(active=active)


# -- Config ------------------------------------------------------------------


@router.get("/config", response_model=ConfigResponse)
async def get_config():
    """Return plugin-relevant configuration (model defaults, available models)."""
    from hermes_cli.config import load_config

    cfg = load_config()
    model_cfg = cfg.get("model", {})
    providers_cfg = cfg.get("providers", {})

    default_model = model_cfg.get("default", "deepseek-v4-flash")
    default_provider = model_cfg.get("provider", "opencode-go")

    # Collect known models across providers
    known_models = set()
    for prov in providers_cfg.values():
        if isinstance(prov, dict):
            prov_models = prov.get("models") or []
            known_models.update(prov_models)
    known_models.add(default_model)

    return ConfigResponse(
        default_model=default_model,
        default_provider=default_provider,
        available_models=sorted(known_models),
    )


# -- File Upload -------------------------------------------------------------


@router.post("/file/upload", response_model=UploadResponse)
async def upload_file(file: UploadFile):
    """Upload a file (max 20 MB) to the plugin's working directory."""
    content = await file.read()
    if len(content) > _MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"File exceeds max size of {_MAX_UPLOAD_BYTES // 1024 ** 2} MB")

    upload_dir = _HERMES_HOME / "plugins" / "hermes-chat" / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)

    # Sanitize filename
    safe_name = Path(file.filename or "upload").name
    dest = upload_dir / f"{int(time.time())}_{safe_name}"
    dest.write_bytes(content)

    return UploadResponse(
        file_name=safe_name,
        size=len(content),
        path=str(dest),
    )


@router.post("/session/{session_id}/messages")
async def add_messages(session_id: str, body: dict):
    """Append messages to a session (used by frontend for local state sync)."""
    session = _load_session(session_id)
    if session is None:
        raise HTTPException(404, f"Session {session_id} not found")
    new_messages = body.get("messages", [])
    if not isinstance(new_messages, list):
        raise HTTPException(400, "messages must be a list")
    session.setdefault("messages", []).extend(new_messages)
    session["last_updated"] = time.time()
    _save_session(session)
    return {"ok": True, "session_id": session_id, "message_count": len(session["messages"])}
