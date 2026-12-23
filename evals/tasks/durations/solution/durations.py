import re

_PARTS = re.compile(
    r"\s*(?:(\d+)\s*d)?\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?\s*(?:(\d+)\s*s)?\s*", re.I
)


def parse_duration(text):
    """Turn a duration such as "1h 30m" into seconds.

    - Units are d, h, m and s, in that order, each at most once: "2d 4h", "90m", "1h30m5s".
    - Spaces around and between the parts are optional. Upper case is fine.
    - Amounts are whole numbers, and may be larger than the next unit: "90m" is 5400.
    - Anything else raises ValueError: "", "5", "h", "1.5h", "-1m", "5m 1h", "1h 2h", "1w".
    """
    match = _PARTS.fullmatch(text)
    if not match or not any(match.groups()):
        raise ValueError(f"not a duration: {text!r}")
    days, hours, minutes, seconds = (int(amount or 0) for amount in match.groups())
    return ((days * 24 + hours) * 60 + minutes) * 60 + seconds
