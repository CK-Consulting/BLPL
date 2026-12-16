"""The numeric settings a deployment may tune, read so that a bad value is
never what stops the server.

Each of these used to be ``int(os.environ.get(NAME, "100"))`` where it was
used. That raises at import on a value that is not a number, which takes the
whole service down for a typo, and it accepts any number at all: an
attachment budget of 256, meant as megabytes and read as bytes, would have
started cleanly and refused every attachment. Here a value that is blank,
not a number or outside the range is replaced by the default, and the reason
is kept so the start-up report (``adminconfig.start_report``) can say so.

A leaf module on purpose: ``diaglog`` reads one of these before logging is
set up, so nothing here may import the app or log.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Mapping

MiB = 1024 * 1024


@dataclass(frozen=True)
class Knob:
    name: str
    default: float
    lowest: float
    highest: float
    whole: bool = True


@dataclass(frozen=True)
class Reading:
    value: float
    #: What the environment held, stripped; "" when unset or blank.
    raw: str
    #: Why ``raw`` was not used, or None when it was (or there was none).
    refused: str | None


KNOBS: dict[str, Knob] = {k.name: k for k in (
    # The two an administrator may also change while the server runs: the
    # same range as adminconfig's, so the two routes agree on what is sane.
    Knob("BLPL_UPLOAD_MAX_MB", 100, 1, 500),
    Knob("BLPL_ATTACHMENT_BUDGET_BYTES", 16 * MiB, MiB, 256 * MiB),
    Knob("BLPL_FETCH_MAX_MB", 50, 1, 2048),
    Knob("BLPL_FETCH_HELD_MAX_MB", 500, 1, 102400),
    Knob("BLPL_FETCH_MAX_PER_RUN", 2, 1, 64),
    Knob("BLPL_FETCH_MAX_CONCURRENT", 8, 1, 256),
    Knob("BLPL_FETCH_DEADLINE_S", 120, 1, 3600, whole=False),
    # A minute to a day. Below a minute a workspace is sealed between two
    # requests of the same page load.
    Knob("BLPL_SANDBOX_IDLE_S", 3600, 60, 86400, whole=False),
    Knob("BLPL_LOG_RETAIN_DAYS", 30, 1, 3650),
)}


def show(value: float) -> str:
    """A value as an operator would write it: 16777216, not 1.67772e+07."""
    return str(int(value)) if float(value).is_integer() else str(value)


def read(name: str, env: Mapping[str, str] | None = None) -> Reading:
    knob = KNOBS[name]
    raw = ((os.environ if env is None else env).get(name) or "").strip()
    default = int(knob.default) if knob.whole else float(knob.default)
    if not raw:
        return Reading(default, "", None)
    try:
        value = int(raw) if knob.whole else float(raw)
    except ValueError:
        kind = "a whole number" if knob.whole else "a number"
        return Reading(default, raw, f"not {kind}")
    if not math.isfinite(value):
        return Reading(default, raw, "not a number")
    if value < knob.lowest:
        return Reading(default, raw, f"below the lowest allowed, {show(knob.lowest)}")
    if value > knob.highest:
        return Reading(default, raw, f"above the highest allowed, {show(knob.highest)}")
    return Reading(value, raw, None)


def number(name: str, env: Mapping[str, str] | None = None):
    """The value in force for ``name``: the environment's when it is usable,
    else the default."""
    return read(name, env).value
