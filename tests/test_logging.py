"""Offline logging contracts: no application startup, real settings, or sockets."""

import asyncio
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import textwrap
from types import ModuleType, SimpleNamespace
import uuid

import httpx
from fastapi import FastAPI, Request
from loguru import logger as loguru_logger
import pytest
from starlette.responses import Response, StreamingResponse


ROOT = Path(__file__).resolve().parents[1]
BODY_SECRET = "BODY_PASSWORD_OFFLINE_7ec08"
QUERY_SECRET = "QUERY_TOKEN_OFFLINE_481fd"
HEADER_SECRET = "BEARER_OFFLINE_193ab"
COOKIE_SECRET = "COOKIE_OFFLINE_19fa7"
ERROR_SECRET = "EXCEPTION_MESSAGE_OFFLINE_091ad"
LOCAL_SECRET = "EXCEPTION_LOCAL_OFFLINE_228cb"
SECRETS = (BODY_SECRET, QUERY_SECRET, HEADER_SECRET, COOKIE_SECRET,
           ERROR_SECRET, LOCAL_SECRET)
BODY = json.dumps({"password": BODY_SECRET, "text": "完整正文", "padding": "x" * 4096},
                  ensure_ascii=False).encode("utf-8")


def _load_module(name, path, monkeypatch):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def offline_logging(monkeypatch):
    # Create asyncio's Windows wakeup sockets before blocking application connections.
    runner = asyncio.Runner()
    runner.get_loop()

    def reject_network(*args, **kwargs):
        raise AssertionError("Network access is forbidden in offline logging tests")

    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, reject_network)
    for name in ("create_connection", "getaddrinfo"):
        monkeypatch.setattr(socket, name, reject_network)

    # Stub packages as well: never execute app/__init__.py or production config.
    for name, directory in (("app", ROOT / "app"), ("app.core", ROOT / "app/core")):
        package = ModuleType(name)
        package.__path__ = [str(directory)]
        monkeypatch.setitem(sys.modules, name, package)
    monkeypatch.setitem(sys.modules, "app.main", None)
    monkeypatch.setitem(sys.modules, "app.core.config", None)
    context = _load_module("app.core.context", ROOT / "app/core/context.py", monkeypatch)
    context_var = context.request_id_context_var
    records, rendered = [], []

    def patch_record(record):
        record["extra"]["request_id"] = context_var.get("")

    isolated_logger = loguru_logger.bind(_offline_logging_test=True).patch(patch_record)

    def capture(message):
        records.append(message.record)
        rendered.append(str(message))

    sink_id = loguru_logger.add(
        capture, level="DEBUG", diagnose=False, backtrace=False, catch=False,
        format="{level} | request_id={extra[request_id]} | {message}",
        filter=lambda record: record["extra"].get("_offline_logging_test", False),
    )
    stub = ModuleType("app.core.logging")
    stub.logger = isolated_logger
    monkeypatch.setitem(sys.modules, "app.core.logging", stub)
    try:
        middleware = _load_module("app.core.middleware", ROOT / "app/core/middleware.py",
                                  monkeypatch)
        yield SimpleNamespace(module=middleware, context=context_var, run=runner.run,
                              logger=isolated_logger, records=records, rendered=rendered)
    finally:
        runner.close()
        loguru_logger.remove(sink_id)


def _request(method="GET", supplied_id="offline.request-1", body=BODY):
    headers = [(b"authorization", f"Bearer {HEADER_SECRET}".encode()),
               (b"cookie", f"session={COOKIE_SECRET}".encode()),
               (b"x-private-header", HEADER_SECRET.encode()),
               (b"content-type", b"application/json")]
    if supplied_id is not None:
        headers.append((b"x-request-id", supplied_id.encode("latin-1")))
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": method, "scheme": "http", "path": "/offline/logging",
        "raw_path": b"/offline/logging", "query_string": f"token={QUERY_SECRET}".encode(),
        "headers": headers, "server": ("offline.invalid", 80),
        "client": ("127.0.0.1", 10000), "root_path": "",
    }
    chunks = [body[:9], body[9:51], body[51:]]
    probe = SimpleNamespace(reads=0)

    async def receive():
        index = probe.reads
        probe.reads += 1
        if index >= len(chunks):
            raise AssertionError("Request body was consumed more than once")
        return {"type": "http.request", "body": chunks[index],
                "more_body": index < len(chunks) - 1}

    return Request(scope, receive), probe


async def _invoke(harness, request, call_next, outer_id="enclosing-context"):
    original = harness.context.get()
    token = harness.context.set(outer_id)
    try:
        try:
            return await harness.module.request_logging_middleware(request, call_next)
        finally:
            # Check inside the SAME task, not only after offline_logging.run() restores it.
            assert harness.context.get() == outer_id
    finally:
        harness.context.reset(token)
        assert harness.context.get() == original


def _assert_private(harness):
    text = "\n".join(harness.rendered) + repr(harness.records)
    for secret in SECRETS:
        assert secret not in text
    for field in ("authorization", "x-private-header", "session=", "?token=", "password"):
        assert field not in text.lower()
    assert all(record["exception"] is None for record in harness.records)


def _one_record(harness, event):
    matches = [record for record in harness.records if event in record["message"]]
    assert len(matches) == 1, f"Expected one {event!r} record, got {len(matches)}"
    return matches[0]


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_start_is_info_and_body_is_untouched(offline_logging, method):
    harness = offline_logging
    request, probe = _request(method=method)
    expected_response = Response(BODY, media_type="application/json")

    async def call_next(received):
        assert received is request
        assert probe.reads == 0, "Middleware must not read even part of the request body"
        started = _one_record(harness, "Request started")
        assert started["level"].name == "INFO"
        assert method in started["message"] and "/offline/logging" in started["message"]
        assert harness.context.get() == request.state.request_id == "offline.request-1"
        assert await received.body() == BODY
        assert await received.json() == json.loads(BODY)
        return expected_response

    response = offline_logging.run(_invoke(harness, request, call_next))
    assert response is expected_response
    assert response.body == BODY
    assert probe.reads == 3
    assert response.headers["X-Request-ID"] == "offline.request-1"
    assert float(response.headers["X-Response-Time"].removesuffix("s")) >= 0
    assert len(harness.records) == 2
    assert _one_record(harness, "Request finished")["level"].name == "INFO"
    assert all(record["extra"]["request_id"] == "offline.request-1" for record in harness.records)
    _assert_private(harness)


@pytest.mark.parametrize("supplied_id", ["x", "Aa09._-", "R" * 64])
def test_valid_request_id_is_preserved(offline_logging, supplied_id):
    request, probe = _request(supplied_id=supplied_id)

    async def call_next(received):
        assert received.state.request_id == offline_logging.context.get() == supplied_id
        return Response(status_code=204)

    response = offline_logging.run(_invoke(offline_logging, request, call_next))
    assert response.headers["X-Request-ID"] == supplied_id
    assert probe.reads == 0
    assert all(record["extra"]["request_id"] == supplied_id for record in offline_logging.records)
    _assert_private(offline_logging)


@pytest.mark.parametrize("supplied_id", [
    None, "", "R" * 65, "R" * 4096, "leading space", " trailing", "trailing ",
    "bad\r\nFORGED", "bad\n", "bad\x00id", "bad\tid", "bad\x7fid", "caf\xe9", "bad/id",
])
def test_invalid_request_id_is_replaced_with_uuid(offline_logging, supplied_id):
    request, probe = _request(supplied_id=supplied_id)

    async def call_next(received):
        assert offline_logging.context.get() == received.state.request_id
        return Response()

    response = offline_logging.run(_invoke(offline_logging, request, call_next))
    generated = response.headers["X-Request-ID"]
    assert generated != supplied_id
    parsed = uuid.UUID(generated)
    assert parsed.version == 4 and str(parsed) == generated
    assert re.fullmatch(r"[A-Za-z0-9._-]{1,64}", generated)
    assert request.state.request_id == generated
    assert probe.reads == 0
    assert all(record["extra"]["request_id"] == generated for record in offline_logging.records)
    assert all(not any(char in record["message"] for char in "\r\n\x00\t\x7f")
               for record in offline_logging.records)
    _assert_private(offline_logging)


@pytest.mark.parametrize("status,duration,level", [
    (200, 0.125, "INFO"), (201, 0.0, "INFO"), (302, 4.9999, "INFO"),
    (400, 0.25, "INFO"), (499, 1.0, "INFO"), (200, 5.0, "WARNING"),
    (404, 5.5, "WARNING"), (500, 0.25, "ERROR"), (503, 5.5, "ERROR"),
])
def test_completion_status_duration_and_severity(offline_logging, monkeypatch, status, duration, level):
    ticks = iter((100.0, 100.0 + duration))

    def clock():
        return next(ticks)

    # Replace only the middleware's time reference, never asyncio's real clock.
    monkeypatch.setattr(offline_logging.module, "time", SimpleNamespace(perf_counter=clock))
    request, probe = _request()

    async def call_next(received):
        return Response(status_code=status)

    response = offline_logging.run(_invoke(offline_logging, request, call_next))
    started = _one_record(offline_logging, "Request started")
    finished = _one_record(offline_logging, "Request finished")
    assert started["level"].name == "INFO"
    assert finished["level"].name == level
    assert f"status={status}" in finished["message"]
    logged_duration = re.search(r"duration=([0-9.]+)s", finished["message"])
    assert logged_duration is not None
    assert float(logged_duration.group(1)) == pytest.approx(duration, abs=0.0001)
    assert float(response.headers["X-Response-Time"].removesuffix("s")) == pytest.approx(duration)
    assert response.status_code == status and probe.reads == 0
    _assert_private(offline_logging)


@pytest.mark.parametrize("chained", [False, True])
def test_exception_is_sanitized_reraised_and_context_restored(offline_logging, chained):
    request, probe = _request()
    failure = RuntimeError(ERROR_SECRET)

    async def failing_handler(received):
        secret_local = LOCAL_SECRET
        assert secret_local and offline_logging.context.get() == received.state.request_id
        if chained:
            try:
                raise ValueError(BODY_SECRET)
            except ValueError as cause:
                raise failure from cause
        raise failure

    async def scenario():
        with pytest.raises(RuntimeError) as caught:
            await _invoke(offline_logging, request, failing_handler)
        assert caught.value is failure

    offline_logging.run(scenario())
    failed = _one_record(offline_logging, "Request failed")
    assert failed["level"].name == "ERROR"
    assert "error_type=RuntimeError" in failed["message"]
    assert "duration=" in failed["message"]
    assert re.search(re.escape(Path(__file__).name) + r":\d+:failing_handler", failed["message"])
    assert re.search(r"middleware\.py:\d+:request_logging_middleware", failed["message"])
    assert failed["extra"]["request_id"] == "offline.request-1"
    assert len(offline_logging.records) == 2 and probe.reads == 0
    _assert_private(offline_logging)


def test_cancelled_error_is_logged_reraised_and_context_restored(offline_logging):
    request, probe = _request()
    cancellation = asyncio.CancelledError(ERROR_SECRET)

    async def cancelled_handler(received):
        assert offline_logging.context.get() == received.state.request_id
        raise cancellation

    async def scenario():
        with pytest.raises(asyncio.CancelledError) as caught:
            await _invoke(offline_logging, request, cancelled_handler)
        assert caught.value is cancellation

    offline_logging.run(scenario())
    cancelled = _one_record(offline_logging, "Request cancelled")
    assert cancelled["extra"]["request_id"] == "offline.request-1"
    assert not any("Request finished" in record["message"] for record in offline_logging.records)
    assert len(offline_logging.records) == 2 and probe.reads == 0
    _assert_private(offline_logging)


def test_concurrent_request_contexts_do_not_leak(offline_logging):
    ids = ("parallel.first", "parallel.second", "parallel.third")

    async def scenario():
        entered = {request_id: asyncio.Event() for request_id in ids}

        async def worker(request_id):
            request, probe = _request(supplied_id=request_id)

            async def call_next(received):
                assert offline_logging.context.get() == request_id
                entered[request_id].set()
                await asyncio.gather(*(event.wait() for event in entered.values()))
                assert offline_logging.context.get() == received.state.request_id == request_id
                offline_logging.logger.info("Handler resumed | request_id={}", request_id)
                return Response()

            response = await _invoke(offline_logging, request, call_next, f"outer-{request_id}")
            assert response.headers["X-Request-ID"] == request_id and probe.reads == 0

        await asyncio.wait_for(asyncio.gather(*(worker(request_id) for request_id in ids)), 3)

    offline_logging.run(scenario())
    assert len(offline_logging.records) == 9
    for request_id in ids:
        records = [record for record in offline_logging.records
                   if record["extra"]["request_id"] == request_id]
        assert len(records) == 3
        assert all(f"request_id={request_id}" in record["message"] for record in records)
    _assert_private(offline_logging)


@pytest.mark.parametrize("streaming", [False, True])
def test_asgi_post_and_streaming_preserve_payload(offline_logging, streaming):
    local_app = FastAPI()
    local_app.middleware("http")(offline_logging.module.request_logging_middleware)

    @local_app.post("/offline/logging")
    async def echo_payload(request: Request):
        assert await request.body() == BODY
        assert await request.json() == json.loads(BODY)
        assert request.state.request_id == offline_logging.context.get() == "asgi.request"
        if not streaming:
            return Response(BODY, media_type="application/json")

        async def chunks():
            for chunk in (BODY[:7], BODY[7:101], BODY[101:]):
                offline_logging.logger.info("Streaming response chunk")
                yield chunk

        return StreamingResponse(chunks(), media_type="application/json")

    async def scenario():
        token = offline_logging.context.set("asgi-outer")
        try:
            transport = httpx.ASGITransport(app=local_app)
            async with httpx.AsyncClient(transport=transport, base_url="http://offline.invalid") as client:
                response = await client.post(
                    f"/offline/logging?token={QUERY_SECRET}", content=BODY,
                    headers={"content-type": "application/json", "X-Request-ID": "asgi.request",
                             "authorization": f"Bearer {HEADER_SECRET}",
                             "cookie": f"session={COOKIE_SECRET}"},
                )
            assert offline_logging.context.get() == "asgi-outer"
            assert response.status_code == 200 and response.content == BODY
            assert response.json() == json.loads(BODY)
            assert response.headers["X-Request-ID"] == "asgi.request"
            assert float(response.headers["X-Response-Time"].removesuffix("s")) >= 0
        finally:
            offline_logging.context.reset(token)

    offline_logging.run(scenario())
    assert _one_record(offline_logging, "Request started")["level"].name == "INFO"
    assert _one_record(offline_logging, "Request finished")["level"].name == "INFO"
    assert all(record["extra"]["request_id"] == "asgi.request" for record in offline_logging.records)
    _assert_private(offline_logging)


def test_real_logging_initialization_isolated_in_subprocess(tmp_path):
    # Synthetic settings keep production sink initialization inside tmp_path.
    script = textwrap.dedent(r'''
        import importlib.util
        import io
        import linecache
        import os
        from pathlib import Path
        import sys
        from contextlib import redirect_stdout
        from types import ModuleType, SimpleNamespace

        root, temporary = map(Path, sys.argv[1:])

        def audit(event, args):
            if event in ("socket.connect", "socket.getaddrinfo", "socket.bind"):
                raise AssertionError("Network access is forbidden")
            if event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
                path = Path(os.fsdecode(args[0]))
                parts = {part.lower() for part in path.parts}
                if (path.name.lower().startswith(".env") or "keys" in parts
                        or path.suffix.lower() in (".pem", ".key")):
                    raise AssertionError("Real secrets must not be opened")
                mode, flags = args[1:3]
                writing = (isinstance(mode, str) and any(c in mode for c in "wax+"))
                writing = writing or bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
                if writing and not path.resolve().is_relative_to(temporary.resolve()):
                    raise AssertionError("File writes must stay in tmp_path")
        sys.addaudithook(audit)

        for name, directory in (("app", root / "app"), ("app.core", root / "app/core")):
            package = ModuleType(name)
            package.__path__ = [str(directory)]
            sys.modules[name] = package
        sys.modules["app.main"] = None
        config = ModuleType("app.core.config")
        config.settings = SimpleNamespace(
            LOG_LEVEL="DEBUG", LOG_SAVE_DAYS=1,
            LOG_INFO_FILE_PATH=str(temporary / "info"),
            LOG_ERROR_FILE_PATH=str(temporary / "error"),
        )
        sys.modules["app.core.config"] = config

        def load(name, path):
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
            return module

        context = load("app.core.context", root / "app/core/context.py").request_id_context_var
        from loguru import logger
        console = io.StringIO()
        additions = []
        logger_type = type(logger)
        original_add = logger_type.add

        def track_add(self, sink, **kwargs):
            additions.append((sink, kwargs.copy()))
            return original_add(self, sink, **kwargs)

        logger_type.add = track_add
        try:
            with redirect_stdout(console):
                logging_module = load("app.core.logging", root / "app/core/logging.py")
        finally:
            logger_type.add = original_add
        assert logging_module.logger is logger
        assert len(additions) == 3, "Expected console, INFO file and ERROR file sinks"
        assert all(options.get("diagnose") is False for _, options in additions), \
            "Every production sink must explicitly set diagnose=False"
        console_sinks = [(sink, options) for sink, options in additions if sink is console]
        assert len(console_sinks) == 1 and console_sinks[0][1].get("enqueue") is True
        files = [(sink, options) for sink, options in additions if sink is not console]
        assert sorted(options["level"] for _, options in files) == ["ERROR", "INFO"]
        for sink, options in files:
            assert Path(sink).is_relative_to(temporary)
            assert "pid={process.id}" in options["format"]
            assert "request_id={extra[request_id]}" in options["format"]
            assert options.get("enqueue") is True

        # A positive control verifies the synthetic traceback can expose local values.
        diagnostic_control = io.StringIO()
        logger.add(diagnostic_control, format="{message}", diagnose=True, backtrace=False)
        logger.info("UNSCOPED_FILE_MARKER")
        token = context.set("isolated.request-42")
        try:
            logger.debug("DEBUG_FILE_MARKER")
            logger.info("INFO_FILE_MARKER")
            source = (
                "def trigger_failure(secret_local):\n"
                "    expected_value = 'public-expected'\n"
                "    assert secret_local == expected_value\n"
                "try:\n"
                "    trigger_failure(secret_value)\n"
                "except AssertionError:\n"
                "    logger.exception('ERROR_FILE_MARKER')\n"
            )
            filename = str(temporary / "virtual_exception_case.py")
            linecache.cache[filename] = (len(source), None, source.splitlines(True), filename)
            exec(compile(source, filename, "exec"), {
                "logger": logger, "secret_value": "LOCAL_VARIABLE_MUST_NOT_LEAK_91cf",
            })
        finally:
            context.reset(token)
            logger.complete()
            logger.remove()
        assert context.get() == ""
        info_files = list((temporary / "info").glob("*.log"))
        error_files = list((temporary / "error").glob("*.log"))
        assert info_files and error_files
        info_text = "\n".join(path.read_text(encoding="utf-8") for path in info_files)
        error_text = "\n".join(path.read_text(encoding="utf-8") for path in error_files)
        assert "INFO_FILE_MARKER" in info_text and "ERROR_FILE_MARKER" in info_text
        assert "DEBUG_FILE_MARKER" not in info_text + error_text
        assert "ERROR_FILE_MARKER" in error_text and "INFO_FILE_MARKER" not in error_text
        assert "UNSCOPED_FILE_MARKER" in info_text
        for text in (info_text, error_text):
            for line in text.splitlines():
                if "INFO_FILE_MARKER" in line or "ERROR_FILE_MARKER" in line:
                    # Traceback source lines are not standalone formatted log entries.
                    if " | " in line:
                        assert f"pid={os.getpid()}" in line
                        assert "request_id=isolated.request-42" in line
            assert "trigger_failure" in text and "AssertionError" in text
        secret = "LOCAL_VARIABLE_MUST_NOT_LEAK_91cf"
        assert secret in diagnostic_control.getvalue(), "Local-variable control was ineffective"
        assert secret not in info_text + error_text + console.getvalue()
        assert "DEBUG_FILE_MARKER" in console.getvalue()
        assert sys.modules["app.core.config"] is config and sys.modules["app.main"] is None
        print("isolated logging checks passed")
    ''')
    result = subprocess.run(
        [sys.executable, "-B", "-c", script, str(ROOT), str(tmp_path)],
        cwd=str(tmp_path), env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, "Isolated logging check failed:\n" + result.stderr[-1600:]
    assert result.stdout.strip() == "isolated logging checks passed"
