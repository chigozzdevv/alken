"""HTTP boundary. Operator-only ingestion and credential provisioning have no network route."""

import json
import logging
from http import HTTPStatus
from importlib.resources import files
from urllib.parse import parse_qs

from . import replay as replay_api
from .replay import MISO, LoadReplay
from .service import APIError
from .store import encode


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _body(env):
    if env.get("CONTENT_TYPE", "").split(";", 1)[0].lower() != "application/json":
        raise APIError(415, "expected application/json")
    try:
        size = int(env.get("CONTENT_LENGTH") or "0")
    except ValueError as exc:
        raise APIError(400, "invalid content length") from exc
    if not 0 < size <= 512_000:
        raise APIError(413, "request body missing or too large")

    def invalid_number(_):
        raise ValueError("invalid numeric literal")

    try:
        data = json.loads(
            env["wsgi.input"].read(size), object_pairs_hook=_object, parse_constant=invalid_number
        )
    except (UnicodeError, RecursionError, ValueError) as exc:
        raise APIError(400, "invalid JSON") from exc
    if not isinstance(data, dict):
        raise APIError(422, "expected a JSON object")
    return data


def _replay_route(replay, env):
    if env["REQUEST_METHOD"] == "GET":
        return 200, {"day": replay_api.yesterday(), "locations": MISO.locations}
    if env["REQUEST_METHOD"] == "POST":
        return 200, replay.run(_body(env))
    raise APIError(405, "expected GET or POST")


def application(service, *, replay=None):
    def route(env):
        method = env["REQUEST_METHOD"]
        path = env["PATH_INFO"].split("/")
        if path[:2] != ["", "v1"]:
            raise APIError(404, "route not found")
        rest = path[2:]
        if method == "GET" and len(rest) == 2 and rest[0] == "leaderboard":
            return 200, service.window_evidence(rest[1])
        if method == "GET" and rest == ["leaderboard"]:
            return 200, service.leaderboard()
        if method == "GET" and len(rest) == 3 and rest[0] == "customers":
            return 200, service.public_assets("/".join(rest[1:]))
        token = env.get("HTTP_X_API_KEY")
        auth = env.get("HTTP_AUTHORIZATION", "")
        if auth.startswith("Bearer "):
            token = auth[7:]
        role, subject = service.authenticate(token)
        if role == "planner":
            if method == "PUT" and rest == ["planner", "availability"]:
                return 200, service.set_available(subject, _body(env).get("available"))
            if method == "GET" and rest == ["planner", "jobs"]:
                return 200, service.private_jobs(subject)
            if (
                method == "PUT"
                and len(rest) == 4
                and rest[:2] == ["planner", "jobs"]
                and rest[3] == "proposal"
            ):
                body = _body(env)
                return 200, service.submit_private(
                    subject, rest[2], body.get("input_revision"), body.get("proposal")
                )
            raise APIError(404, "route not found")
        if rest == ["replay"] and replay is not None:
            return _replay_route(replay, env)
        if method == "POST" and rest == ["assets"]:
            return 201, service.register_asset(subject, _body(env))
        if len(rest) == 2 and rest[0] == "assets":
            if method == "GET":
                return 200, service.asset(subject, rest[1])
            if method == "DELETE":
                return 200, service.stop_asset(subject, rest[1])
        if len(rest) == 5 and rest[0] == "assets":
            _, asset, endpoint, day, mechanism = rest
            if method == "PUT" and endpoint == "inputs":
                return 200, service.put_inputs(subject, asset, day, mechanism, _body(env))
            if method == "GET" and endpoint in ("schedules", "results"):
                read = service.schedule if endpoint == "schedules" else service.result
                return 200, read(subject, asset, day, mechanism)
        if method == "POST" and rest == ["webhooks"]:
            return 201, service.subscribe(subject, _body(env).get("url"))
        if method == "GET" and rest == ["events"]:
            after = int(parse_qs(env.get("QUERY_STRING", "")).get("after", ["0"])[0])
            return 200, service.events(subject, after)
        raise APIError(404, "route not found")

    return _json_app(route)


def _json_app(route):
    def dispatch(environ, start_response):
        try:
            status, out = route(environ)
        except APIError as exc:
            status, out = exc.status, {"error": str(exc)}
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            status, out = 422, {"error": str(exc) or "invalid value"}
        except Exception:
            logging.getLogger(__name__).exception("API request failed")
            status, out = 500, {"error": "internal service error"}
        raw = encode(out).encode()
        start_response(
            f"{status} {HTTPStatus(status).phrase}",
            [
                ("Content-Type", "application/json"),
                ("Content-Length", str(len(raw))),
                ("Cache-Control", "no-store"),
                ("X-Content-Type-Options", "nosniff"),
            ],
        )
        return [raw]

    return dispatch


def preview_application(archive):
    """Loopback-only customer trial. No account, live service or worker is opened."""
    replay = LoadReplay(archive, fetch_missing=True)
    resources = files("alken_api").joinpath("preview")
    pages = {
        "/": ("index.html", "text/html; charset=utf-8"),
        "/replay.js": ("replay.js", "text/javascript; charset=utf-8"),
        "/replay.css": ("replay.css", "text/css; charset=utf-8"),
        "/alken.svg": ("alken.svg", "image/svg+xml"),
        "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    }

    def route(env):
        if env["PATH_INFO"] == "/v1/replay":
            return _replay_route(replay, env)
        raise APIError(404, "route not found")

    api = _json_app(route)

    def dispatch(env, start_response):
        host = env.get("HTTP_HOST", "")
        port = env["SERVER_PORT"]
        if (
            host not in (f"127.0.0.1:{port}", f"localhost:{port}")
            or env.get("HTTP_ORIGIN", f"http://{host}") != f"http://{host}"
        ):
            start_response("403 Forbidden", [("Content-Length", "0")])
            return [b""]
        path = env["PATH_INFO"]
        if env["REQUEST_METHOD"] != "GET" or path not in pages:
            return api(env, start_response)
        name, content_type = pages[path]
        raw = resources.joinpath(name).read_bytes()
        start_response(
            "200 OK",
            [
                ("Content-Type", content_type),
                ("Content-Length", str(len(raw))),
                ("Cache-Control", "no-store"),
                ("X-Content-Type-Options", "nosniff"),
                (
                    "Content-Security-Policy",
                    "default-src 'self'; frame-ancestors 'none'; "
                    "object-src 'none'; base-uri 'none'; form-action 'none'",
                ),
            ],
        )
        return [raw]

    return dispatch
