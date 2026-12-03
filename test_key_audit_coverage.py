"""Key audit must cover ODDSAPIIO_KEY, RAPIDAPI_KEY and SPORTAPI_AI_KEY in code AND workflow env."""
import ast
import re

KEYS_REQUIRED = {"ODDSAPIIO_KEY", "RAPIDAPI_KEY", "SPORTAPI_AI_KEY"}


def _audit_keys():
    tree = ast.parse(open("netrattler_key_audit.py", encoding="utf-8").read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "KEYS" for t in node.targets):
            return set(ast.literal_eval(node.value))
    raise AssertionError("KEYS list missing")


def test_keys_listed():
    assert KEYS_REQUIRED <= _audit_keys()


def test_every_listed_key_is_passed_from_secrets():
    wf = open(".github/workflows/netrattler_key_audit.yml", encoding="utf-8").read()
    passed = set(re.findall(r"^\s+([A-Z0-9_]+):\s+\$\{\{\s*secrets\.\1\s*\}\}", wf, re.M))
    assert _audit_keys() <= passed, sorted(_audit_keys() - passed)
