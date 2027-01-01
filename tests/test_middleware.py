"""Tests for global request signature authorization."""

import asyncio
import base64
import json
import logging
import stat
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import APIRouter, FastAPI, Request
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from httpx import Response
from starlette.types import Message, Scope

from roost.app import create_app
from roost.config import Settings
from roost.limits import RequestLimiter
from roost.pairing import create_pairing_code
from roost.security import (
    AuthenticationError,
    DEVICE_HEADER,
    KEY_HEADER,
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIME_HEADER,
    canonical_request,
)
from roost.store import Phone, consume_nonce, delete_phone, load_phone, load_pairing_state, save_phone


@dataclass(frozen=True)
class SigningKeys:
    """Private signing keys and their public Base64 representations for tests."""

    device_private: ec.EllipticCurvePrivateKey
    approval_private: ec.EllipticCurvePrivateKey
    device_public: str
    approval_public: str


@dataclass
class RequestFields:
    """Signed request values with defaults for ordinary device requests."""

    method: str = "GET"
    path: str = "/v1/test"
    body: bytes = b""
    key: str = "device"
    nonce: str = "abcdefghijklmnop"
    timestamp: int | None = None
    headers: dict[str, str] | None = None


def _public_key(private_key: ec.EllipticCurvePrivateKey) -> str:
    """Return a public P-256 key in the shared Base64 DER format."""
    der_key = private_key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(der_key).decode("ascii")


def _pair_payload(keys: SigningKeys, code: str) -> dict[str, str]:
    """Build a valid pairing JSON payload with distinct public keys."""
    return {
        "code": code,
        "name": "Test phone",
        "device_key": keys.device_public,
        "approval_key": keys.approval_public,
    }


def _post_pair(settings: Settings, payload: dict[str, str] | bytes) -> tuple[int, dict[str, str]]:
    """Send one pairing request and return its status and JSON body."""
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    with TestClient(create_app(settings)) as client:
        response = client.post("/v1/pair", content=body, headers={"Content-Type": "application/json"})
    return response.status_code, response.json()


@pytest.fixture(name="keys")
def keys_fixture() -> SigningKeys:
    """Create two distinct P-256 key pairs for request signing tests."""
    private_keys = [ec.generate_private_key(ec.SECP256R1()) for _ in range(2)]
    public_keys = [_public_key(key) for key in private_keys]
    return SigningKeys(private_keys[0], private_keys[1], public_keys[0], public_keys[1])


@pytest.fixture(name="settings")
def settings_fixture(tmp_path: Path) -> Settings:
    """Create isolated server settings for one test."""
    return Settings(host="127.0.0.1", port=8650, bots_dir=tmp_path / "bots", state_dir=tmp_path / "state")


@pytest.fixture(name="phone")
def phone_fixture(keys: SigningKeys, settings: Settings) -> Phone:
    """Build and persist a paired phone using the generated public keys."""
    phone = Phone("phone-123", keys.device_public, keys.approval_public, "Test phone")
    save_phone(settings.state_dir, phone)
    return phone


@pytest.fixture(name="client")
def client_fixture(settings: Settings) -> Iterator[TestClient]:
    """Yield a client for the standard application."""
    app = _app_with_route(settings, "/v1/test", "GET")
    with TestClient(app) as client:
        yield client


def _signed_headers(keys: SigningKeys, phone: Phone, fields: RequestFields) -> dict[str, str]:
    """Sign one request with the selected private key and exact canonical fields."""
    timestamp = int(time.time()) if fields.timestamp is None else fields.timestamp
    private_key = keys.device_private if fields.key == "device" else keys.approval_private
    signed_text = canonical_request(fields.method, fields.path, timestamp, fields.nonce, fields.body)
    signature = private_key.sign(signed_text, ec.ECDSA(hashes.SHA256()))
    return {
        DEVICE_HEADER: phone.device_id,
        KEY_HEADER: fields.key,
        TIME_HEADER: str(timestamp),
        NONCE_HEADER: fields.nonce,
        SIGNATURE_HEADER: base64.b64encode(signature).decode("ascii"),
    }


def _request_with_fields(
    settings: Settings,
    keys: SigningKeys,
    phone: Phone,
    fields: RequestFields,
    app: FastAPI | None = None,
) -> Response:
    """Send one signed request through a fresh application and client."""
    app = _app_with_route(settings, "/v1/test", "GET") if app is None else app
    request_headers = fields.headers if fields.headers is not None else _signed_headers(keys, phone, fields)
    with TestClient(app) as client:
        response = client.request(
            fields.method, fields.path, content=fields.body if fields.body else None, headers=request_headers
        )
    return response


def _app_with_route(settings: Settings, path: str, method: str) -> FastAPI:
    """Create an application with one explicitly configured test route."""
    app = create_app(settings)
    app.add_api_route(
        path,
        lambda: {"result": "ok" if method == "GET" else method},
        methods=[method],
    )
    return app


def _recording_route(route: Mock) -> Callable[[], dict[str, str]]:
    """Build a no-argument endpoint that records calls on a route double."""

    def endpoint() -> dict[str, str]:
        """Return the configured route result."""
        return route()

    return endpoint


async def _body_result(request: Request) -> dict[str, str]:
    """Return the exact request body delivered downstream."""
    body = await request.body()
    return {"result": body.decode("utf-8")}


def _http_scope(
    headers: dict[str, str],
    *,
    method: str = "GET",
    raw_path: bytes = b"/v1/test",
    query_string: bytes = b"",
) -> Scope:
    """Build a complete ASGI HTTP scope with optional raw byte fields."""
    header_items = [(name.lower().encode("ascii"), value.encode("ascii")) for name, value in headers.items()]
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": "/v1/test",
        "raw_path": raw_path,
        "query_string": query_string,
        "headers": header_items,
        "client": ("127.0.0.1", 12345),
        "server": ("127.0.0.1", 8650),
    }


async def _invoke_asgi(app: FastAPI, scope: Scope, body: bytes = b"") -> tuple[list[Message], int]:
    """Run an app with one request-body message and capture output."""
    receive = AsyncMock(side_effect=[{"type": "http.request", "body": body, "more_body": False}])
    sent: list[Message] = []
    send = AsyncMock(side_effect=sent.append)
    await app(scope, receive, send)
    return sent, receive.await_count


def test_pair_endpoint_accepts_valid_fields(keys: SigningKeys, settings: Settings) -> None:
    """A valid unsigned pairing request returns an id and saves only public keys."""
    code = create_pairing_code(settings.state_dir, now=int(time.time()))

    status, body = _post_pair(settings, _pair_payload(keys, code))

    assert status == 200
    assert set(body) == {"device_id"}
    device_id = body["device_id"]
    assert isinstance(device_id, str)
    assert load_phone(settings.state_dir, device_id) == Phone(
        device_id=device_id,
        device_key=keys.device_public,
        approval_key=keys.approval_public,
        name="Test phone",
    )
    assert load_pairing_state(settings.state_dir) is None


def test_pairing_failures_have_the_same_forbidden_response(keys: SigningKeys, settings: Settings) -> None:
    """Wrong, reused and expired codes all return the same 403 body."""
    create_pairing_code(settings.state_dir, now=100)
    with patch("roost.app.time.time", return_value=200):
        wrong = _post_pair(settings, _pair_payload(keys, "wrong-code"))
        valid_payload = _pair_payload(keys, create_pairing_code(settings.state_dir, now=200))
        valid = _post_pair(settings, valid_payload)
        reused = _post_pair(settings, valid_payload)
    expired_payload = _pair_payload(keys, create_pairing_code(settings.state_dir, now=100))
    with patch("roost.app.time.time", return_value=401):
        expired = _post_pair(settings, expired_payload)

    assert valid[0] == 200
    assert [wrong, reused, expired] == [(403, {"detail": "forbidden"})] * 3


def test_concurrent_pairing_has_one_winner(keys: SigningKeys, settings: Settings) -> None:
    """Two simultaneous requests cannot consume one pairing code twice."""
    code = create_pairing_code(settings.state_dir, now=100)
    payload = _pair_payload(keys, code)

    with (
        patch("roost.app.time.time", return_value=200),
        ThreadPoolExecutor(max_workers=2) as executor,
    ):
        responses = list(executor.map(_post_pair, [settings, settings], [payload, payload]))

    assert sorted(status for status, _body in responses) == [200, 403]
    assert [body for status, body in responses if status == 403] == [{"detail": "forbidden"}]
    assert len(list(settings.state_dir.glob("device-*.json"))) == 1


def test_http_pairing_uses_restrictive_state_permissions(keys: SigningKeys, settings: Settings) -> None:
    """Pairing through HTTP keeps the state directory and files private."""
    code = create_pairing_code(settings.state_dir, now=int(time.time()))

    status, _body = _post_pair(settings, _pair_payload(keys, code))

    assert status == 200
    assert stat.S_IMODE(settings.state_dir.stat().st_mode) == 0o700
    assert {stat.S_IMODE(path.stat().st_mode) for path in settings.state_dir.iterdir()} == {0o600}


def test_pairing_validation_errors_are_generic(keys: SigningKeys, settings: Settings) -> None:
    """Malformed JSON and invalid fields return one static response without input echo."""
    code = create_pairing_code(settings.state_dir, now=int(time.time()))
    valid = _pair_payload(keys, code)
    missing_code = dict(valid)
    del missing_code["code"]
    invalid_payloads: list[dict[str, str] | bytes] = [
        b'{"code":"secret",',
        missing_code,
        {**valid, "name": ""},
        {**valid, "name": "x" * 41},
        {**valid, "device_key": "not-a-public-key"},
        {**valid, "approval_key": valid["device_key"]},
    ]

    responses = [_post_pair(settings, payload) for payload in invalid_payloads]

    assert responses == [(422, {"detail": "invalid request"})] * len(invalid_payloads)


def test_global_middleware_requires_and_accepts_signature(keys: SigningKeys, phone: Phone, client: TestClient) -> None:
    """Every non-pair route rejects missing signatures and accepts a valid signature."""
    missing = client.get("/v1/test")
    fields = RequestFields(nonce="qrstuvwxyzABCDEF")
    signed = client.get(fields.path, headers=_signed_headers(keys, phone, fields))
    assert (missing.status_code, missing.json()) == (401, {"detail": "unauthorized"})
    assert (signed.status_code, signed.json()) == (200, {"result": "ok"})


def test_unknown_path_without_signature_is_unauthorized(client: TestClient) -> None:
    """An unknown path cannot bypass the global signature control."""
    response = client.get("/does-not-exist")
    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})


def test_every_application_route_except_pair_requires_signature(client: TestClient) -> None:
    """Every registered non-pair route rejects an unsigned request."""
    checked: list[tuple[str, str]] = []
    for route in client.app.routes:
        if not isinstance(route, APIRoute):
            continue
        if route.path == "/v1/pair" and route.methods == {"POST"}:
            continue
        for method in route.methods:
            response = client.request(method, route.path)
            assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})
            checked.append((method, route.path))
    assert checked == [("GET", "/v1/test")]


def test_signature_preserves_raw_query_order_and_escaping(keys: SigningKeys, settings: Settings, phone: Phone) -> None:
    """The middleware verifies the exact raw path and query string."""
    fields = RequestFields(method="GET", path="/v1/test?b=2&a=1%2F2", nonce="abcdefghijklmnop")
    response = _request_with_fields(settings, keys, phone, fields)
    assert (response.status_code, response.json()) == (200, {"result": "ok"})


def test_signature_covers_the_exact_request_body(keys: SigningKeys, settings: Settings, phone: Phone) -> None:
    """A signed POST verifies and replays the exact cached request body."""
    app = create_app(settings)
    app.add_api_route("/v1/test", _body_result, methods=["POST"])
    body = '{"message":"hello"}'.encode("utf-8")
    fields = RequestFields(method="POST", body=body)
    response = _request_with_fields(settings, keys, phone, fields, app)
    assert (response.status_code, response.json()) == (200, {"result": body.decode("utf-8")})


@pytest.mark.parametrize(
    ("path", "method"),
    [
        ("/v1/mode", "POST"),
        ("/v1/mode/job", "POST"),
        ("/v1/mode", "PATCH"),
        ("/v1/approvals", "PUT"),
        ("/v1/approvals/job", "DELETE"),
        ("/v1/approvals", "OPTIONS"),
    ],
)
def test_non_read_approval_paths_require_approval_key(
    keys: SigningKeys, settings: Settings, phone: Phone, path: str, method: str
) -> None:
    """Every non-read method below mode and approvals requires the approval key."""
    app = _app_with_route(settings, path, method)
    fields = RequestFields(method=method, path=path, key="device")
    response = _request_with_fields(settings, keys, phone, fields, app)
    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_read_methods_on_approval_paths_allow_device_key(
    keys: SigningKeys, settings: Settings, phone: Phone, method: str
) -> None:
    """GET and HEAD remain ordinary device-key requests below protected prefixes."""
    app = _app_with_route(settings, "/v1/mode", method)
    fields = RequestFields(method=method, path="/v1/mode")
    response = _request_with_fields(settings, keys, phone, fields, app)
    assert response.status_code == 200


def test_approval_key_accepts_protected_route(keys: SigningKeys, settings: Settings, phone: Phone) -> None:
    """The approval key can authorize a protected model-switching request."""
    app = _app_with_route(settings, "/v1/mode/probe", "POST")
    fields = RequestFields(method="POST", path="/v1/mode/probe", key="approval")
    response = _request_with_fields(settings, keys, phone, fields, app)
    assert (response.status_code, response.json()) == (200, {"result": "POST"})


def test_concurrent_nonce_has_one_winner(keys: SigningKeys, settings: Settings, phone: Phone) -> None:
    """Two simultaneous requests cannot consume the same nonce twice."""
    fields = RequestFields()
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(_request_with_fields, [settings] * 2, [keys] * 2, [phone] * 2, [fields] * 2))
    assert sorted(r.status_code for r in responses) == [200, 401]
    assert [r.json() for r in responses if r.status_code == 401] == [{"detail": "unauthorized"}]


def test_nonce_is_rejected_after_new_application(keys: SigningKeys, settings: Settings, phone: Phone) -> None:
    """A consumed nonce remains rejected when a new app uses the same state."""
    fields = RequestFields()
    first = _request_with_fields(settings, keys, phone, fields)
    second = _request_with_fields(settings, keys, phone, fields)
    assert (first.status_code, first.json()) == (200, {"result": "ok"})
    assert (second.status_code, second.json()) == (401, {"detail": "unauthorized"})


def test_successful_request_cleans_expired_nonces(keys: SigningKeys, settings: Settings, phone: Phone) -> None:
    """A valid request removes old nonce entries after consuming its own nonce."""
    old_nonce = "abcdefghijklmnop"
    fresh_nonce = "qrstuvwxyzABCDEF"
    assert consume_nonce(settings.state_dir, phone.device_id, old_nonce, 100) is True
    fields = RequestFields(method="GET", path="/v1/test", nonce=fresh_nonce, timestamp=1000)

    with patch("roost.security.time.time", return_value=1000):
        response = _request_with_fields(settings, keys, phone, fields)

    assert (response.status_code, response.json()) == (200, {"result": "ok"})
    device_path = next(settings.state_dir.glob("device-*.json"))
    device_data = json.loads(device_path.read_text(encoding="utf-8"))
    assert device_data["nonces"] == {fresh_nonce: 1000}


def test_revoked_phone_is_rejected_by_running_app(keys: SigningKeys, settings: Settings, phone: Phone) -> None:
    """Deleting a phone takes effect without recreating the application."""
    app = _app_with_route(settings, "/v1/test", "GET")
    with TestClient(app) as client:
        first_fields = RequestFields()
        first = client.get(first_fields.path, headers=_signed_headers(keys, phone, first_fields))
        delete_phone(settings.state_dir, phone.device_id)
        second_fields = RequestFields(nonce="qrstuvwxyzABCDEF")
        second = client.get(second_fields.path, headers=_signed_headers(keys, phone, second_fields))
    assert (first.status_code, first.json()) == (200, {"result": "ok"})
    assert (second.status_code, second.json()) == (401, {"detail": "unauthorized"})


def test_state_io_error_returns_generic_500(keys: SigningKeys, settings: Settings, phone: Phone) -> None:
    """A state I/O failure never admits the request or exposes the error."""
    app = create_app(settings)
    route = Mock(return_value={"result": "ok"})
    app.add_api_route("/v1/test", lambda: route.return_value, methods=["GET"])
    fields = RequestFields()
    with patch("roost.store._atomic_write_json", side_effect=OSError("private disk detail")):
        response = _request_with_fields(settings, keys, phone, fields, app)
    route.assert_not_called()
    assert (response.status_code, response.json()) == (500, {"detail": "internal error"})


@pytest.mark.parametrize(
    ("raw_path", "query_string"),
    [(b"/v1/test\xff", b""), (b"/v1/test", b"a=\xff")],
)
def test_invalid_utf8_in_raw_path_or_query_is_unauthorized(
    keys: SigningKeys, settings: Settings, phone: Phone, raw_path: bytes, query_string: bytes
) -> None:
    """Invalid UTF-8 in signed raw fields is rejected before signature verification."""
    app = _app_with_route(settings, "/v1/test", "GET")
    fields = RequestFields()
    headers = _signed_headers(keys, phone, fields)
    scope = _http_scope(headers, raw_path=raw_path, query_string=query_string)
    with patch("roost.security.verify_signature") as verify_mock:
        sent, calls = asyncio.run(_invoke_asgi(app, scope))
    assert sent[0]["status"] == 401
    assert sent[1]["body"] == b'{"detail":"unauthorized"}'
    assert calls == 1
    verify_mock.assert_not_called()


def test_host_header_cannot_bypass_signature(client: TestClient) -> None:
    """A Host value resembling the pairing route does not exempt another path."""
    response = client.get("/v1/test", headers={"Host": "x/v1/pair?"})
    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})


def test_pair_exemption_requires_post_and_scope_path(client: TestClient) -> None:
    """Only POST /v1/pair is exempt; GET /v1/pair still requires a signature."""
    get_response = client.get("/v1/pair")
    post_response = client.post("/v1/pair")
    assert get_response.status_code == 401
    assert (post_response.status_code, post_response.json()) == (422, {"detail": "invalid request"})


def test_unknown_phone_has_the_same_unauthorized_response(keys: SigningKeys, settings: Settings, phone: Phone) -> None:
    """An unknown device ID cannot be distinguished from other authentication failures."""
    unknown_phone = replace(phone, device_id="unknown-phone")
    fields = RequestFields()
    response = _request_with_fields(settings, keys, unknown_phone, fields)
    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})


def test_invalid_signature_does_not_consume_nonce(keys: SigningKeys, settings: Settings, phone: Phone) -> None:
    """The nonce store is not touched until signature verification succeeds."""
    fields = RequestFields()
    fields.headers = _signed_headers(keys, phone, fields)
    fields.headers[SIGNATURE_HEADER] = "not-base64!"
    with patch("roost.store.consume_nonce") as consume_mock:
        response = _request_with_fields(settings, keys, phone, fields)
    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})
    consume_mock.assert_not_called()


def test_authentication_does_not_reread_original_body(keys: SigningKeys, settings: Settings, phone: Phone) -> None:
    """The original ASGI receive is consumed once, while the route gets the body."""
    app = create_app(settings)
    app.add_api_route("/v1/test", _body_result, methods=["POST"])
    body = b"abc"
    fields = RequestFields(method="POST", body=body)
    scope = _http_scope(_signed_headers(keys, phone, fields), method="POST")
    sent, calls = asyncio.run(_invoke_asgi(app, scope, body))
    assert calls == 1
    assert sent[0]["status"] == 200
    assert sent[1]["body"] == b'{"result":"abc"}'


@pytest.mark.parametrize("header", [DEVICE_HEADER, KEY_HEADER, TIME_HEADER, NONCE_HEADER, SIGNATURE_HEADER])
def test_each_required_signature_header_is_enforced(
    keys: SigningKeys, settings: Settings, phone: Phone, header: str
) -> None:
    """Each signature header is required independently."""
    fields = RequestFields()
    fields.headers = _signed_headers(keys, phone, fields)
    del fields.headers[header]
    response = _request_with_fields(settings, keys, phone, fields)
    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})


@pytest.mark.parametrize(
    ("fields", "mutation"),
    [
        (RequestFields(), {KEY_HEADER: "other"}),
        (RequestFields(), {TIME_HEADER: "not-a-time"}),
        (RequestFields(), {SIGNATURE_HEADER: "not-base64!"}),
        (RequestFields(nonce="qrstuvwxyzABCDEF", timestamp=int(time.time()) - 61), {}),
        (RequestFields(nonce="short"), {}),
    ],
)
def test_invalid_authentication_fields_have_one_response(
    keys: SigningKeys, settings: Settings, phone: Phone, fields: RequestFields, mutation: dict[str, str]
) -> None:
    """Malformed selectors, times, signatures and nonces never reveal a reason."""
    fields.headers = _signed_headers(keys, phone, fields)
    fields.headers.update(mutation)
    with patch("roost.store.consume_nonce") as consume_mock:
        response = _request_with_fields(settings, keys, phone, fields)
    assert (response.status_code, response.json()) == (401, {"detail": "unauthorized"})
    consume_mock.assert_not_called()


def test_request_limit_returns_429_before_route(settings: Settings) -> None:
    """The third request from one phone gets an exact 429 without a route call."""
    clock = Mock(return_value=0.0)
    limiter = RequestLimiter(limit=2, clock=clock)
    route = Mock(return_value={"result": "ok"})
    app = create_app(settings, request_limit=2)
    app.add_api_route("/v1/test", _recording_route(route), methods=["GET"])

    with (
        patch("roost.app.verify_request"),
        patch("roost.app.RequestLimiter", return_value=limiter),
        TestClient(app) as client,
    ):
        responses = [client.get("/v1/test", headers={DEVICE_HEADER: "phone-a"}) for _ in range(3)]

    assert [response.status_code for response in responses] == [200, 200, 429]
    assert responses[2].json() == {"detail": "too many requests"}
    assert responses[2].headers["retry-after"] == "60"
    assert route.call_count == 2


def test_request_limit_is_per_phone_and_verification_failures_are_free(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """Each phone has its own window and verification failures consume no slot."""
    clock = Mock(return_value=0.0)
    limiter = RequestLimiter(limit=2, clock=clock)
    route = Mock(return_value={"result": "ok"})
    app = create_app(settings, request_limit=2)
    app.add_api_route("/v1/test", _recording_route(route), methods=["GET"])

    with (
        patch("roost.app.RequestLimiter", return_value=limiter),
        TestClient(app) as client,
        caplog.at_level(logging.WARNING, logger="roost.app"),
    ):
        with patch("roost.app.verify_request", side_effect=AuthenticationError("bad signature")):
            bad = client.get("/v1/test", headers={DEVICE_HEADER: "phone-a"})
        with patch("roost.app.verify_request", side_effect=OSError("disk error")):
            io_error = client.get("/v1/test", headers={DEVICE_HEADER: "phone-a"})
        with patch("roost.app.verify_request"):
            responses = [
                client.get("/v1/test", headers={DEVICE_HEADER: "phone-a"}),
                client.get("/v1/test", headers={DEVICE_HEADER: "phone-a"}),
                client.get("/v1/test", headers={DEVICE_HEADER: "phone-a"}),
                client.get("/v1/test", headers={DEVICE_HEADER: "phone-b"}),
                client.get("/v1/test", headers={DEVICE_HEADER: "phone-b"}),
                client.get("/v1/test", headers={DEVICE_HEADER: "phone-b"}),
            ]

    assert (bad.status_code, bad.json()) == (401, {"detail": "unauthorized"})
    assert (io_error.status_code, io_error.json()) == (500, {"detail": "internal error"})
    assert [response.status_code for response in responses] == [200, 200, 429, 200, 200, 429]
    assert route.call_count == 4
    rate_warnings = [record for record in caplog.records if record.message == "Request rate limit exceeded"]
    assert len(rate_warnings) == 2
    assert "phone-a" not in caplog.text
    assert "phone-b" not in caplog.text


def test_pair_requests_do_not_consume_request_limit(settings: Settings) -> None:
    """The signature-exempt pairing branch leaves the authenticated limit untouched."""
    limiter = RequestLimiter(limit=1, clock=Mock(return_value=0.0))
    app = create_app(settings, request_limit=1)
    app.add_api_route("/v1/test", lambda: {"result": "ok"}, methods=["GET"])

    with (
        patch("roost.app.verify_request") as verify_mock,
        patch("roost.app.RequestLimiter", return_value=limiter),
        TestClient(app) as client,
    ):
        pair_responses = [client.post("/v1/pair", json={}) for _ in range(2)]
        authenticated = client.get("/v1/test", headers={DEVICE_HEADER: "phone-a"})

    assert [response.status_code for response in pair_responses] == [422, 422]
    assert authenticated.status_code == 200
    assert verify_mock.call_count == 1


def test_rate_limit_warning_series_reset_after_acceptance(settings: Settings, caplog: pytest.LogCaptureFixture) -> None:
    """A new denial series is logged only after an accepted request."""
    clock = Mock(return_value=0.0)
    limiter = RequestLimiter(limit=1, clock=clock)
    app = create_app(settings, request_limit=1)
    app.add_api_route("/v1/test", lambda: {"result": "ok"}, methods=["GET"])

    with (
        patch("roost.app.verify_request"),
        patch("roost.app.RequestLimiter", return_value=limiter),
        TestClient(app) as client,
        caplog.at_level(logging.WARNING, logger="roost.app"),
    ):
        responses = [client.get("/v1/test", headers={DEVICE_HEADER: "phone-a"}) for _ in range(3)]
        clock.return_value = 60.0
        responses.extend(
            [
                client.get("/v1/test", headers={DEVICE_HEADER: "phone-a"}),
                client.get("/v1/test", headers={DEVICE_HEADER: "phone-a"}),
            ]
        )

    assert [response.status_code for response in responses] == [200, 429, 429, 200, 429]
    rate_warnings = [record for record in caplog.records if record.message == "Request rate limit exceeded"]
    assert len(rate_warnings) == 2
    assert "phone-a" not in caplog.text


def test_long_poll_does_not_delay_the_next_rate_check(settings: Settings) -> None:
    """The next request is limited from its arrival, not from a long route's end."""
    clock = Mock(return_value=0.0)
    limiter = RequestLimiter(limit=1, clock=clock)
    router = APIRouter()

    @router.post("/v1/notices")
    async def post_notices() -> dict[str, str]:
        """Advance the fake clock while the downstream route waits."""
        clock.return_value = 110.0
        return {"result": "ok"}

    with (
        patch("roost.app.create_notices_router", return_value=router),
        patch("roost.app.RequestLimiter", return_value=limiter),
        patch("roost.app.verify_request"),
    ):
        app = create_app(settings, request_limit=1)
        app.add_api_route("/v1/test", lambda: {"result": "ok"}, methods=["GET"])
        with TestClient(app) as client:
            responses = [
                client.post("/v1/notices", headers={DEVICE_HEADER: "phone-a"}),
                client.get("/v1/test", headers={DEVICE_HEADER: "phone-a"}),
                client.get("/v1/test", headers={DEVICE_HEADER: "phone-a"}),
            ]

    assert [response.status_code for response in responses] == [200, 200, 429]
    assert responses[2].headers["retry-after"] == "60"
