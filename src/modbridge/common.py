"""Small shared helpers: duration parsing and readable validation errors."""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import BeforeValidator, ValidationError

_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(ms|s|m|h)?\s*$")
_DURATION_FACTORS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0, None: 1.0}


def parse_duration(value: object) -> float:
    """Parse '2s', '500ms', '1.5m', '1h' or a plain number (seconds) into seconds."""
    if isinstance(value, bool):
        raise ValueError("Dauer erwartet, z. B. '2s' oder '500ms'")
    if isinstance(value, int | float):
        seconds = float(value)
    elif isinstance(value, str):
        match = _DURATION_RE.match(value)
        if not match:
            raise ValueError(f"Ungültige Dauer {value!r}, erwartet z. B. '2s', '500ms', '1m'")
        seconds = float(match.group(1)) * _DURATION_FACTORS[match.group(2)]
    else:
        raise ValueError(f"Ungültige Dauer {value!r}")
    if seconds < 0:
        raise ValueError("Dauer darf nicht negativ sein")
    return seconds


# Duration in seconds; accepts "2s", "500ms", "1m", "1h" or a number.
Duration = Annotated[float, BeforeValidator(parse_duration)]


def format_validation_error(err: ValidationError) -> str:
    """Render a pydantic error as one line per problem: 'path.to.field: message'."""
    lines = []
    for e in err.errors():
        loc = ".".join(str(p) for p in e["loc"]) or "(root)"
        lines.append(f"  - {loc}: {e['msg']}")
    return "\n".join(lines)
