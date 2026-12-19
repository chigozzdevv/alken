"""HTTP boundary for public, planner and organization requests."""

import json
import logging
from http import HTTPStatus
from ipaddress import ip_address
from urllib.parse import parse_qs

from . import access, accounts, backtest, notifications, portfolio, recurrence, webhooks
from . import replay as replay_api
from .markets import calendar, catalog, latest_prices, price_history, prices_for_day
from .service import APIError
from .store import encode
from .validation import RISK_SETTINGS


def _client_address(env):
    peer = env.get("REMOTE_ADDR", "local")
    forwarded = env.get("HTTP_X_ALKEN_ADDRESS")
    if forwarded:
        try:
            if ip_address(peer).is_loopback:
                return str(ip_address(forwarded))
        except ValueError:
            pass
    return peer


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


def _check_planner_selection(scope, inputs):
    if scope == "schedule" and isinstance(inputs, dict) and inputs.get("authorized_planners"):
        raise APIError(403, "Use automatic selection or a baseline with this key.")


def _replay_route(replay, env):
    if env["REQUEST_METHOD"] == "GET":
        return 200, {"day": replay_api.yesterday(), "locations": replay_api.MISO.locations}
    if env["REQUEST_METHOD"] == "POST":
        return 200, replay.run(_body(env))
    raise APIError(405, "expected GET or POST")


def _market_route(path, replay, now, query):
    match path:
        case ["markets"]:
            return catalog()
        case ["markets", market, "calendar", day]:
            return calendar(market, day)
        case _ if replay is None:
            raise APIError(503, "market archive unavailable")
        case ["markets", market, "prices", day, mechanism]:
            return prices_for_day(replay.archive, market, day, mechanism, now)
        case ["markets", market, "latest", mechanism]:
            return latest_prices(replay.archive, market, mechanism, now)
        case ["markets", market, "history", mechanism]:
            options = parse_qs(query, strict_parsing=True, max_num_fields=2)
            if set(options) != {"from", "to"}:
                raise ValueError("from and to dates are required")
            return price_history(
                replay.archive, market, mechanism, options["from"][0], options["to"][0], now
            )
        case _:
            raise APIError(404, "route not found")


def application(service, *, replay=None, reset_enabled=False):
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
        if method == "POST" and len(rest) == 2 and rest[0] == "auth":
            address = _client_address(env)
            if rest[1] in ("signup", "login"):
                response = accounts.authenticate(service, rest[1], _body(env), address)
                return (201 if rest[1] == "signup" else 200), response
            if rest[1] == "invitation":
                return 200, accounts.invitation(service, _body(env), address)
            if rest[1] == "forgot-password":
                return 202, accounts.request_reset(
                    service, _body(env), address, enabled=reset_enabled
                )
            if rest[1] == "reset-password":
                return 200, accounts.reset_password(service, _body(env), address)
        if rest == ["notifications", "email"] and method in ("GET", "PUT"):
            if method == "GET":
                return 200, notifications.state(service, token, reset_enabled)
            return 200, notifications.configure(
                service, token, _body(env), _client_address(env), reset_enabled
            )
        if rest == ["notifications", "confirm"] and method == "POST":
            return 200, notifications.confirm(service, _body(env), _client_address(env))
        if rest == ["team", "invitations"] and method == "POST":
            return 201, accounts.request_invite(
                service, token, _body(env), _client_address(env), enabled=reset_enabled
            )
        if rest and rest[0] in ("team", "auth", "organization", "keys"):
            data = _body(env) if method in ("PUT", "POST") and rest != ["auth", "logout"] else {}
            return accounts.manage(service, token, method, rest, data)
        actor = None
        scope = None
        if token and token.startswith("session_"):
            with service.store.connection() as db:
                actor = accounts.session(db, token, service.now())
            role, subject = "customer", actor["org"]
            viewer = actor["role"] == "viewer"
            can_publish = actor["role"] == "owner"
        else:
            role, subject, scope = service.authenticate(token, include_scope=True)
            viewer = scope == "read"
            can_publish = False
            if scope == "schedule" and (method != "GET" or rest[:1] == ["webhooks"]):
                scheduling = (
                    len(rest) == 5
                    and rest[0] == "assets"
                    and rest[2] == "inputs"
                    and method == "PUT"
                ) or (
                    len(rest) == 4
                    and rest[0] == "assets"
                    and rest[2] == "recurrences"
                    and method in ("PUT", "DELETE")
                )
                if not scheduling:
                    raise APIError(403, "This key only permits scheduling.")
        if viewer and (
            method != "GET"
            or rest[:1] in (["planners"], ["webhooks"])
            or (
                len(rest) >= 3
                and rest[0] == "assets"
                and rest[2] in ("planner-access", "planner-performance", "inputs")
            )
        ):
            raise APIError(403, "Read-only access.")
        if role == "planner":
            if method == "PUT" and rest == ["planner", "availability"]:
                body = _body(env)
                return 200, service.set_available(
                    subject, body.get("available"), body.get("lease_seconds")
                )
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
        if (
            method == "GET"
            and len(rest) == 4
            and rest[0] == "assets"
            and rest[2] == "planner-performance"
        ):
            return 200, access.performance(service, subject, rest[1], rest[3])
        if len(rest) == 4 and rest[0] == "assets" and rest[2] == "planner-access":
            if method == "GET":
                return 200, access.current(service, subject, rest[1], rest[3])
            if method in ("PUT", "DELETE"):
                body = _body(env) if method == "PUT" else {"planners": []}
                return 200, access.configure(service, subject, rest[1], rest[3], body)
        if (
            len(rest) == 4
            and rest[0] == "assets"
            and rest[2] == "recurrences"
            and method in ("PUT", "DELETE")
        ):
            rule = _body(env) if method == "PUT" else None
            if rule:
                _check_planner_selection(scope, rule.get("inputs"))
            return 200, recurrence.configure(
                service,
                subject,
                rest[1],
                rest[3],
                rule,
                expected_revision=portfolio._query(env.get("QUERY_STRING", ""), {"revision"}).get(
                    "revision"
                ),
            )
        query = env.get("QUERY_STRING", "")
        if method == "GET":
            if rest == ["recurrences"]:
                return 200, recurrence.rules(service, subject, include_inputs=not viewer)
            if rest == ["assets"]:
                return 200, portfolio.assets(service, subject, query)
            if rest == ["assets", "options"]:
                return 200, portfolio.asset_options(service, subject)
            if rest == ["jobs", "next"]:
                return 200, {"schedule": portfolio.next_schedule(service, subject)}
            if rest == ["jobs", "summary"]:
                return 200, portfolio.summary(service, subject, query)
            if rest == ["jobs"]:
                return 200, portfolio.history(service, subject, query)
            if len(rest) == 2 and rest[0] == "jobs":
                view = portfolio._query(query, {"view"}).get("view")
                if view not in (None, "summary"):
                    raise ValueError("unsupported job view")
                return 200, portfolio.job(
                    service, subject, rest[1], include_inputs=not viewer and not view
                )
            if len(rest) == 3 and rest[0] == "assets" and rest[2] == "jobs":
                return 200, portfolio.history(service, subject, query, asset=rest[1])
            if rest == ["billing", "usage"]:
                return 200, portfolio.usage(service, subject)
            if rest == ["planners"]:
                return 200, service.available_planners(
                    owner=subject, **portfolio._query(query, RISK_SETTINGS)
                )
        if method == "GET" and rest and rest[0] == "markets":
            return 200, _market_route(rest, replay, service.clock(), query)
        if method == "POST" and rest == ["replay", "assets"]:
            if replay is None:
                raise APIError(503, "market archive unavailable")
            return 200, backtest.replay_asset(replay.archive, _body(env), service.clock())
        if rest == ["replay"] and replay is not None:
            return _replay_route(replay, env)
        if method == "POST" and rest == ["assets"]:
            return 201, service.register_asset(subject, _body(env))
        if method == "GET" and len(rest) == 4 and rest[0] == "assets" and rest[2] == "replay-day":
            if replay is None:
                raise APIError(503, "market archive unavailable")
            return 200, backtest.latest_replay_day(
                service, subject, rest[1], rest[3], replay.archive
            )
        if method == "POST" and len(rest) == 3 and rest[0] == "assets" and rest[2] == "resume":
            return 200, service.resume_asset(subject, rest[1], _body(env))
        if len(rest) == 2 and rest[0] == "assets":
            if method == "PUT":
                return 200, service.update_asset(
                    subject, rest[1], _body(env), can_publish=can_publish
                )
            if method == "GET":
                return 200, service.asset(subject, rest[1])
            if method == "DELETE":
                return 200, service.stop_asset(
                    subject,
                    rest[1],
                    revision=portfolio._query(query, {"revision"}).get("revision"),
                    can_publish=can_publish,
                )
        if len(rest) == 5 and rest[0] == "assets":
            _, asset, endpoint, day, mechanism = rest
            if method == "GET" and endpoint == "inputs":
                if viewer:
                    raise APIError(403, "Schedule editing permission required.")
                return 200, service.input_preview(subject, asset, day, mechanism)
            if method == "PUT" and endpoint == "inputs":
                body = _body(env)
                _check_planner_selection(scope, body)
                if body.get("visibility") == "public" and not can_publish:
                    raise APIError(403, "Only an organization owner can publish a schedule.")
                return 200, service.put_inputs(
                    subject,
                    asset,
                    day,
                    mechanism,
                    body,
                    check_revision=True,
                    can_publish=can_publish,
                )
            if method == "GET" and endpoint in ("schedules", "results"):
                read = service.schedule if endpoint == "schedules" else service.result
                response = read(subject, asset, day, mechanism)
                return 200, portfolio.viewer_plan(response) if viewer else response
        if method == "GET" and rest == ["notifications", "recent"]:
            cursor = portfolio._query(query, {"before"}).get("before")
            if cursor is not None and not cursor.isdecimal():
                raise APIError(400, "invalid event cursor")
            page = service.recent_events(subject, int(cursor) if cursor else None)
            if actor:
                notifications.annotate(service, actor, page["items"])
            return 200, page
        if rest == ["webhooks", "approval"]:
            if not actor or viewer:
                raise APIError(403, "A workspace editor or owner must request approval.")
            return webhooks.approval(
                service, subject, method, _body(env) if method == "POST" else {}
            )
        if method == "GET" and rest == ["webhooks"]:
            return 200, service.list_webhooks(subject)
        if method == "DELETE" and len(rest) == 2 and rest[0] == "webhooks":
            return 200, service.unsubscribe(subject, rest[1])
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
