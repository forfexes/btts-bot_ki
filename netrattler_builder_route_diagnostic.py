"""Read-only route diagnostic for one configured Builder destination.

Never emits a chat ID, bot token, Telegram body, title or exception text.
There is one getChat per distinct explicitly configured destination, at most
two; no send/edit/delete, fallback, guesses or retry.
"""
from __future__ import annotations

import os
import re
import unicodedata

BUILDER = "TELEGRAM_GROUP_BUILDER"
STATS = "TELEGRAM_GROUP_STATS"
EXPECTED = "NETRATTLER_BUILDER_EXPECTED_CHAT_ID"
TITLE = "PROP BUILDER"
CHAT_ID = re.compile(r"^-[1-9][0-9]{5,19}$")


def owner_context(env):
    return (env.get("GITHUB_REF") == "refs/heads/main"
            and env.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and env.get("GITHUB_RUN_ATTEMPT") == "1"
            and env.get("GITHUB_REPOSITORY_OWNER", "").casefold() == "forfexes"
            and env.get("GITHUB_ACTOR", "").casefold() == "forfexes"
            and env.get("GITHUB_TRIGGERING_ACTOR", "").casefold() == "forfexes")


def route(env, key):
    raw = (env.get(key) or "").strip()
    if not raw:
        return "missing", None
    if not CHAT_ID.fullmatch(raw):
        return "invalid", None
    return "valid", int(raw)


def compare(a, b):
    if a is None or b is None:
        return "not_checked"
    return "equal" if a == b else "different"


def equality(a, b):
    return {"equal": "true", "different": "false", "not_checked": "not_checked"}[compare(a, b)]


def classify_http(status):
    if type(status) is not int:
        return "invalid"
    if 200 <= status < 300:
        return "2xx"
    if status in {400, 401, 403, 404, 429}:
        return "http_" + str(status)
    if 300 <= status < 400:
        return "redirect_blocked"
    if 500 <= status < 600:
        return "5xx"
    return "other_non_2xx"


def classify_reply(reply, configured, expected):
    http = classify_http(reply.status_code)
    fields = {
        "http": http,
        "telegram_ok": "not_checked",
        "has_migrate_to": "not_checked",
        "result": "not_checked",
        "configured_id": "not_checked",
        "expected_id": "not_checked",
        "type": "not_checked",
        "title": "not_checked",
        "title_normalized_equal": "not_checked",
        "title_len_equal": "not_checked",
        "outcome": "getchat_http_unconfirmed",
    }
    try:
        payload = reply.json()
    except Exception:
        if http == "2xx":
            fields["outcome"] = "response_json_invalid"
        return fields
    if type(payload) is not dict:
        if http == "2xx":
            fields["outcome"] = "response_shape_invalid"
        return fields
    ok = payload.get("ok")
    fields["telegram_ok"] = ("true" if ok is True else
                             "false" if ok is False else "invalid")
    parameters = payload.get("parameters")
    migrated = parameters.get("migrate_to_chat_id") if type(parameters) is dict else None
    # Never output or follow the returned migration destination.
    fields["has_migrate_to"] = "true" if type(migrated) is int and migrated < 0 else "false"
    if http != "2xx" or reply.ok is not True:
        return fields
    if ok is not True:
        fields["outcome"] = "telegram_ok_unconfirmed"
        return fields
    result = payload.get("result")
    fields["result"] = "object" if type(result) is dict else "invalid"
    if type(result) is not dict:
        fields["outcome"] = "result_shape_invalid"
        return fields

    value = result.get("id")
    if type(value) is int:
        fields["configured_id"] = compare(value, configured)
        fields["expected_id"] = compare(value, expected)
    else:
        fields["configured_id"] = "missing" if value is None else "invalid_type"
    typ = result.get("type")
    fields["type"] = (typ if type(typ) is str and typ in
                      {"group", "supergroup", "channel", "private"}
                      else "missing" if typ is None else "other")
    title = result.get("title")
    fields["title"] = ("match" if title == TITLE else
                       "missing" if title is None else "mismatch")
    if type(title) is str:
        def diagnostic_title(value):
            return " ".join(unicodedata.normalize("NFKC", value).casefold().split())
        fields["title_normalized_equal"] = (
            "true" if diagnostic_title(title) == diagnostic_title(TITLE) else "false")
        fields["title_len_equal"] = "true" if len(title) == len(TITLE) else "false"

    if fields["configured_id"] != "equal":
        fields["outcome"] = "configured_id_unconfirmed"
    elif fields["type"] not in {"group", "supergroup"}:
        fields["outcome"] = "group_type_unconfirmed"
    elif fields["title"] != "match":
        fields["outcome"] = "exact_title_unconfirmed"
    elif expected is not None and fields["expected_id"] != "equal":
        fields["outcome"] = "owner_expected_id_mismatch"
    else:
        fields["outcome"] = "builder_group_preflight_confirmed"
    return fields


def diagnose(env, *, session_factory, output=print):
    """Return static result categories. No configured identifier is output."""
    if not owner_context(env):
        output("BUILDER_ROUTE_CHECK outcome=owner_context_required")
        return False

    configured_format, configured = route(env, BUILDER)
    stats_format, stats = route(env, STATS)
    expected_format, expected = route(env, EXPECTED)
    token = (env.get("TELEGRAM_TOKEN") or "").strip()

    categories = {
        "builder_format": configured_format,
        "stats_format": stats_format,
        "expected_format": expected_format,
        "builder_vs_stats": compare(configured, stats),
        "builder_equals_expected": equality(configured, expected),
        "stats_equals_expected": equality(stats, expected),
        "credentials": "present" if token else "missing",
    }
    output("BUILDER_ROUTE_CHECK " + " ".join(f"{k}={v}" for k, v in categories.items()))
    if not token or (configured is None and expected is None):
        output("BUILDER_ROUTE_CHECK outcome=configured_route_or_credentials_unusable")
        return False

    def probe(session, target_label, target, expected_value):
        try:
            reply = session.post(
                "https://api.telegram.org/bot" + token + "/getChat",
                json={"chat_id": target},
                timeout=(5, 15),
                allow_redirects=False,
            )
            fields = classify_reply(reply, target, expected_value)
        except Exception:
            fields = {"outcome": "transport_or_response_exception"}
        if target_label == "owner_expected":
            # The requested ID is the expected target, not the old Builder secret.
            if "configured_id" in fields:
                fields["requested_id"] = fields.pop("configured_id")
        output("BUILDER_ROUTE_CHECK target=" + target_label + " " +
               " ".join(f"{k}={v}" for k, v in fields.items()))
        return fields

    # The Stats secret is *only* a local comparison, never implicitly probed.
    # The independently owner-verified EXPECTED secret can authorize a second
    # read-only check, never a retry or fallback. Equal IDs reuse the first ACK.
    try:
        with session_factory() as session:
            if configured is None:
                output("BUILDER_ROUTE_CHECK target=configured outcome=configured_route_unusable")
                fields = {"outcome": "configured_route_unusable"}
            else:
                fields = probe(session, "configured", configured, expected)
            if expected is None:
                if expected_format == "invalid":
                    output("BUILDER_ROUTE_CHECK target=owner_expected outcome=owner_expected_id_invalid")
                else:
                    output("BUILDER_ROUTE_CHECK target=owner_expected outcome=not_configured")
            elif configured == expected:
                output("BUILDER_ROUTE_CHECK target=owner_expected reused_configured=" +
                       ("confirmed" if fields["outcome"] == "builder_group_preflight_confirmed"
                        else "unconfirmed"))
            else:
                probe(session, "owner_expected", expected, expected)
    except Exception:
        output("BUILDER_ROUTE_CHECK outcome=transport_or_response_exception")
        return False
    return (fields["outcome"] == "builder_group_preflight_confirmed"
            and expected_format != "invalid")


def main():
    # No credentials or transport creation on PR / non-owner / rerun.
    if not owner_context(os.environ):
        print("BUILDER_ROUTE_CHECK outcome=owner_context_required")
        raise SystemExit(1)

    try:
        import requests

        def session_factory():
            session = requests.Session()
            session.trust_env = False
            session.mount("https://", requests.adapters.HTTPAdapter(max_retries=0))
            return session

        ok = diagnose(os.environ, session_factory=session_factory)
    except Exception:
        print("BUILDER_ROUTE_CHECK outcome=diagnostic_unavailable")
        raise SystemExit(1) from None
    # A successful getChat says nothing about sendPhoto permissions or a
    # specific owner's approval to send. Never invoke a Telegram write here.
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()

