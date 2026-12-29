"""Read the exact PostgREST daily count without downloading all combo rows."""
import re


def daily_count(http, url, key, day):
    try:
        response = http.get(
            f"{url}/rest/v1/tips",
            headers={"apikey": key, "Authorization": f"Bearer {key}", "Prefer": "count=exact"},
            params={"select": "id", "market": "eq.combo_multi", "date": f"eq.{day}", "limit": "1"},
            timeout=15,
        )
        if response.status_code not in (200, 206):
            return None
        span = response.headers.get("Content-Range", "")
        rows = response.json()
        if span == "*/0" and rows == []:
            return 0
        if (re.fullmatch(r"0-0/[1-9][0-9]*", span) and isinstance(rows, list)
                and len(rows) == 1 and isinstance(rows[0], dict) and rows[0].get("id") is not None):
            return int(span.split("/")[1])
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return None
