"""Guard against duplicating approved production strict QA or bypassing it before delivery."""
from itertools import product
from pathlib import Path
import ast
import re

import yaml


ROOT = Path(__file__).resolve().parent
TIPS = yaml.load((ROOT / ".github/workflows/btts_tips.yml").read_text(), Loader=yaml.BaseLoader)
JOBS = TIPS["jobs"]
PREFLIGHT = JOBS["owner-card-preflight"]
RUNTIME = JOBS["run-bot"]


def named(job, name):
    return next(step for step in job["steps"] if step.get("name") == name)


UPSTREAM_TEST = named(PREFLIGHT, "Strict stadium and team-form offline QA on non-production paths")
PROBE = named(PREFLIGHT, "Check exact owner stadium PNG (no credentials)")
RUNTIME_TEST = named(RUNTIME, "Validate strict stadium production route (offline)")
SANDBOX = named(RUNTIME, "Mandatory offline premium-card sandbox hardtest before Telegram")
SEND = named(RUNTIME, "Run Tips Bot 🤖")

FIELDS = {
    "github.event_name": "event",
    "github.ref": "ref",
    "steps.stadium-master.outputs.ready": "ready",
    "needs.owner-card-preflight.outputs.stadium_ready": "ready",
    "vars.NETRATTLER_TG_PRODUCTION_APPROVED": "override",
    "steps.owner-release.outputs.approved": "approved",
    "needs.owner-card-preflight.outputs.repository_approved": "approved",
    "needs.owner-card-preflight.result": "result",
    "needs.owner-card-preflight.outputs.explicit_send": "explicit",
    "inputs.publish_telegram": "publish",
    "vars.NETRATTLER_PRIVATE_REPAIR_WINDOW": "repair_window",
    "inputs.mode": "mode",
}


def evaluate(expression, values):
    """Evaluate only the restricted, known Actions boolean grammar of these gates."""
    assert expression.startswith("${{ ") and expression.endswith(" }}")
    source = expression[4:-3]
    for key, name in sorted(FIELDS.items(), key=lambda item: -len(item[0])):
        source = source.replace(key, name)
    source = source.replace("&&", " and ").replace("||", " or ")
    source = re.sub(r"!(?!=)", "not ", source)
    source = re.sub(r"\btrue\b(?=\s*\))", "True", source)  # true boolean, not quoted outputs
    tree = ast.parse(source.strip(), mode="eval")
    allowed = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not,
               ast.Compare, ast.Eq, ast.NotEq, ast.Name, ast.Load, ast.Constant)
    assert all(isinstance(node, allowed) for node in ast.walk(tree))
    assert {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} <= set(values)
    return eval(compile(tree, "<workflow gate>", "eval"), {"__builtins__": {}}, values)


def test_every_event_and_owner_gate_combination():
    for event, ref, ready, override, approved, result, publish, explicit, repair_window in product(
        ("schedule", "push", "workflow_dispatch", "pull_request"),
        ("refs/heads/main", "refs/heads/topic"),
        ("true", "false", ""),
        ("true", "false", "", "garbage"),
        ("true", "false", ""),
        ("success", "failure", "cancelled", "skipped"),
        (False, True),
        ("true", "false", ""),
        ("", "false"),
    ):
        values = dict(event=event, ref=ref, ready=ready, override=override, approved=approved,
                      result=result, publish=publish, explicit=explicit, repair_window=repair_window, mode="settlement")
        owner_allows = override == "true" or (override == "" and approved == "true")
        common = ref == "refs/heads/main" and ready == "true" and owner_allows
        upstream = evaluate(UPSTREAM_TEST["if"], values)
        runtime = evaluate(RUNTIME["if"], values)
        production_path = event == "schedule" or (event == "workflow_dispatch" and publish)
        assert upstream == (not (production_path and common)), values
        assert runtime == (common and result == "success" and (
            event == "schedule" or (event == "workflow_dispatch" and publish)
            or (event == "push" and explicit == "true"))), values
        if not upstream and result == "success":
            assert runtime, values
        if result != "success":
            assert not runtime, values


def test_sha_and_fail_closed_dependency():
    assert RUNTIME["needs"] == ["owner-card-preflight"]
    for job in (PREFLIGHT, RUNTIME):
        checkout = next(step for step in job["steps"] if step.get("uses") == "actions/checkout@v4")
        assert checkout["with"]["ref"] == "${{ github.sha }}"
        assert job.get("continue-on-error", "false") == "false"
    assert PREFLIGHT["outputs"]["stadium_ready"] == "${{ steps.stadium-master.outputs.ready }}"
    assert PREFLIGHT["outputs"]["repository_approved"] == "${{ steps.owner-release.outputs.approved }}"
    assert PROBE["id"] == "stadium-master"
    assert "ready=master_ready()" in PROBE["run"]
    assert "GITHUB_OUTPUT" in PROBE["run"]
    assert "pytest" not in PROBE["run"]
    assert PREFLIGHT["steps"].index(PROBE) < PREFLIGHT["steps"].index(UPSTREAM_TEST)


def test_both_runtime_test_suites_are_mandatory_before_any_send():
    assert UPSTREAM_TEST["run"].strip() == (
        "python -m pytest -q -rs test_netrattler_stadium_portrait.py test_netrattler_card_team_form.py")
    assert RUNTIME_TEST["run"].strip().splitlines() == [
        "python -m pytest -q test_netrattler_stadium_portrait.py test_netrattler_card_team_form.py",
        'python -c "from netrattler_stadium_portrait import load_master; load_master()"',
    ]
    assert RUNTIME_TEST["env"]["NETRATTLER_BLOCK_OVERPAINTED_MASTERS"] == "1"
    assert SANDBOX["env"]["NETRATTLER_BLOCK_OVERPAINTED_MASTERS"] == "0"
    assert SANDBOX["run"].split()[-6:] == [
        "test_netrattler_premium_verified_cards.py", "test_netrattler_premium_dispatch_gate.py",
        "test_netrattler_btts_owner_original.py", "test_netrattler_combo_owner_original.py",
        "test_netrattler_combo_dynamic_cards.py", "test_netrattler_original_templates.py",
    ]
    assert RUNTIME["steps"].index(SANDBOX) < RUNTIME["steps"].index(RUNTIME_TEST) < RUNTIME["steps"].index(SEND)
    for mandatory in (PROBE, RUNTIME_TEST, SANDBOX, SEND):
        assert mandatory.get("continue-on-error", "false") == "false"
        assert "if" not in mandatory  # implicit success(), never always()
    for step in RUNTIME["steps"]:
        if step is not SEND:
            assert "${{ secrets.TELEGRAM_TOKEN }}" not in str(step)
    for env_name in ("TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID", "SUPABASE_URL", "SUPABASE_KEY"):
        assert PREFLIGHT["env"][env_name] == ""
        assert RUNTIME_TEST["env"][env_name] == ""
        assert SANDBOX["env"][env_name] == ""


def test_only_eligible_production_job_owns_delivery_queue():
    # An offline push or non-publishing dispatch must never occupy or replace
    # the single pending slot in the production concurrency group.
    assert "concurrency" not in TIPS
    assert "concurrency" not in PREFLIGHT
    assert {name for name, job in JOBS.items() if "concurrency" in job} == {"run-bot"}
    assert RUNTIME["concurrency"] == {
        "group": "netrattler-ai-tips-${{ github.ref }}",
        "cancel-in-progress": "false",
    }
    # The event-independent key preserves serialization of all eligible paths.
    assert RUNTIME["needs"] == ["owner-card-preflight"]
    gate = RUNTIME["if"]
    common = dict(ref="refs/heads/main", ready="true", override="",
                  approved="true", result="success")
    for event, publish, explicit, expected in (
        ("schedule", False, "false", True),
        ("workflow_dispatch", True, "false", True),
        ("workflow_dispatch", False, "false", False),
        ("push", False, "true", True),
        ("push", False, "false", False),
        ("pull_request", False, "true", False),
    ):
        for window, mode in product(("", "false", "true"), ("", "tips", "settlement", "both")):
            frozen_legacy_write = window == "true" and event == "workflow_dispatch" and mode in ("settlement", "both")
            values = dict(common, event=event, publish=publish, explicit=explicit,
                          repair_window=window, mode=mode)
            assert evaluate(gate, values) == (expected and not frozen_legacy_write), values
