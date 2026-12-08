"""Small helpers for HTML forms."""


def text_or_none(value: str | None) -> str | None:
    """An empty or blank form field means "no value"."""
    if value is None:
        return None
    value = value.strip()
    return value or None


def parse_pairs(text: str, *, max_key: int = 40, max_value: int = 200) -> dict[str, str]:
    """``key: value`` lines (e.g. file numbers) to a dict. Raises ValueError on a bad line."""
    result: dict[str, str] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        key, sep, value = line.partition(":")
        key, value = key.strip().casefold(), value.strip()
        if not sep or not key or not value or len(key) > max_key or len(value) > max_value:
            raise ValueError(str(number))
        result[key] = value
    return result


def format_pairs(pairs: dict[str, str]) -> str:
    return "\n".join(f"{k}: {v}" for k, v in pairs.items())


def safe_back(back: str | None, default: str) -> str:
    """Only same-site paths: never redirect to another site."""
    if back and back.startswith("/") and not back.startswith("//") and "\\" not in back:
        return back
    return default
