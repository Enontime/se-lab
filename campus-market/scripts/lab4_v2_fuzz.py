"""Coverage-guided offline harness for three pure-function target groups."""
from datetime import datetime
from pathlib import Path
import sys


SEEDS = {
    "FZ-01": [b"0", b"-1", b"9223372036854775807", b"9223372036854775808",
              b"text", b"   ", b"\xe5\xad\x97", b"x" * 65],
    "FZ-02": [b"2024-02-29|2024-03-01", b"2023-02-29|", b"2024-03-01|2024-02-29",
              b"|", b"|2024-12-30", b"20240229|", b" 2024-02-29 |"],
    "FZ-03": [b"1|0", b"100|1", b"101|0", b"0|-1", b"50| 1", b"50|1e2", b"|0", b"16|\xc2\xb2"],
}


def check(error_type, function, should_accept, expected, *args, **kwargs):
    try:
        actual = function(*args, **kwargs)
    except error_type:
        assert not should_accept, (function.__name__, args, kwargs)
    else:
        assert should_accept and actual == expected, (function.__name__, args, actual, expected)


def calendar(text):
    if len(text) != 10 or not text.isascii():
        return None
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None
    return text if parsed.isoformat() == text else None


def make_target(mode, validation, filters, error_type):
    def test_one_input(data):
        raw = data[:128].decode("utf-8", errors="replace")
        first, _, second = raw.partition("|")
        if mode == "FZ-01":
            stripped = raw.strip()
            check(error_type, validation.string, 0 < len(stripped) <= 64,
                  stripped, raw, "value", limit=64)
            numeric = first.removeprefix("-")
            value = int(first) if len(numeric) <= 32 and numeric.isascii() and numeric.isdigit() else first
            is_int = type(value) is int
            check(error_type, validation.integer, is_int and value >= 0, value, value, "value", 0)
            check(error_type, validation.price, is_int and 0 <= value <= 2**63 - 1, value, value)
        elif mode == "FZ-02":
            for text in (first, second):
                canonical = calendar(text.strip())
                check(error_type, filters.iso_day, canonical is not None, canonical, text, "date")
            start, end = first or None, second or None
            start_date = calendar(start.strip()) if start is not None else None
            end_date = calendar(end.strip()) if end is not None else None
            valid = ((start is None or start_date is not None)
                     and (end is None or end_date is not None)
                     and (start_date is None or end_date is None or start_date <= end_date))
            check(error_type, filters.date_range, valid, (start_date, end_date), start, end)
        else:
            values = []
            for entry in (first, second):
                digits = entry.removeprefix("-")
                number = int(entry) if digits and digits.isdecimal() else None
                valid = number is not None and number >= 0
                check(error_type, filters.integer_query, valid, number, entry, "page")
                values.append(number)
            limit, offset = values
            valid = limit is not None and 1 <= limit <= 100 and offset is not None and offset >= 0
            check(error_type, filters.pagination, valid, (limit, offset), limit, offset)

    return test_one_input


def main():
    mode, *args = sys.argv[1:]
    seeds = SEEDS[mode]
    if args == ["--check-seeds"]:
        from app.core import filters, validation
        from app.core.errors import BusinessError

        target = make_target(mode, validation, filters, BusinessError)
        for seed in seeds:
            target(seed)
        print(f"{mode}: {len(seeds)} deterministic seed checks passed (no Atheris)")
        return

    import atheris

    corpus = Path(args.pop(0))
    corpus.mkdir(parents=True, exist_ok=True)
    for index, seed in enumerate(seeds):
        (corpus / f"seed-{index:02}").write_bytes(seed)
    with atheris.instrument_imports():
        from app.core import filters, validation
        from app.core.errors import BusinessError
    target = atheris.instrument_func(make_target(mode, validation, filters, BusinessError))
    atheris.Setup([sys.argv[0], str(corpus), *args], target)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
