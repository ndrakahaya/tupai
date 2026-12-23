from durations import parse_duration

good = {
    "1h 30m": 5400,
    "90m": 5400,
    "2d 4h": 187200,
    "1h30m5s": 5405,
    "  7S ": 7,
    "1D": 86400,
    "0s": 0,
    "1d 1s": 86401,
}
for text, seconds in good.items():
    assert parse_duration(text) == seconds, text
for text in ("", " ", "5", "h", "1.5h", "-1m", "5m 1h", "1h 2h", "1w", "1h x", "1h,5m"):
    try:
        result = parse_duration(text)
    except ValueError:
        continue
    raise AssertionError(f"{text!r} gave {result!r} instead of a ValueError")
