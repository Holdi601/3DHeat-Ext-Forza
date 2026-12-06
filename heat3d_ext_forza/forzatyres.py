"""
A car's tyre size from how it drove: the laps of a lap library.

The game's tyre data is not among its files a car archive holds, but every lap
recorded from the game's Data Out carries the car's speed (m/s) and each
wheel's spin (rad/s). Where the car runs straight and steady and no tyre
slips, a wheel's rolling radius is speed / spin. The median over many such
samples, front and rear apart, is the tyre's size to a few millimetres.

A lap is a `*.json.tele.gz` beside its `*.json`, in a folder named after the
car, "<name> (car<number>)", as FH Companion keeps them.
"""

from __future__ import annotations

import gzip
import json
import re
from dataclasses import dataclass
from pathlib import Path

#: The folder a car's laps sit under: "<name> (car<number>)".
_CAR_FOLDER = re.compile(r"\(car(\d+)\)$")
#: A sample counts when the car is this fast (m/s), this straight (steering of
#: -127..127, yaw rate rad/s), the wheel spins this fast (rad/s) and its tyre
#: slips this little (ratio, combined).
MIN_SPEED = 8.0
MAX_STEER = 8.0
MAX_YAW = 0.05
MIN_SPIN = 1.0
MAX_SLIP = 0.02
MAX_COMBINED = 0.05
#: An axle's size is measured when this many samples count, from at most this
#: many laps (the newest; fewer once both axles have `ENOUGH`), and taken as
#: plausible between these radii.
MIN_SAMPLES = 50
MAX_LAPS = 12
ENOUGH = 2000
RADIUS_RANGE = (0.2, 0.7)


@dataclass
class TyreSize:
    """Measured outer (rolling) radius, metres, front and rear; None where too few samples counted."""

    front: float | None
    rear: float | None
    laps: int
    samples: tuple[int, int]

    def of(self, front: bool) -> float | None:
        return self.front if front else self.rear


def lap_files(library: Path | None) -> dict[int, list[Path]]:
    """The recorded laps of a library by car number, newest first."""
    out: dict[int, list[Path]] = {}
    if library is None or not Path(library).is_dir():
        return out
    for lap in Path(library).rglob("*.tele.gz"):
        number = next((int(m.group(1)) for part in reversed(lap.parts) if (m := _CAR_FOLDER.search(part))), None)
        if number is not None:
            out.setdefault(number, []).append(lap)
    for laps in out.values():
        laps.sort(key=lambda p: p.name, reverse=True)
    return out


def _samples(path: Path, ordinals: set[int]) -> tuple[list[float], list[float]]:
    """The radius samples of one lap, front and rear; none for a lap of another car."""
    import numpy as np

    try:
        tele = json.loads(gzip.decompress(path.read_bytes()))
        columns = {k: i for i, k in enumerate(tele["columns"])}
        rows = np.asarray(tele["data"], dtype=np.float64)
    except (OSError, ValueError, KeyError, TypeError, EOFError):
        return [], []
    car = tele.get("car") or {}
    if isinstance(car.get("ordinal"), int) and car["ordinal"] not in ordinals:
        return [], []
    if rows.ndim != 2 or not len(rows) or "Speed" not in columns:
        return [], []

    def col(name: str, fill: float = 0.0):
        return rows[:, columns[name]] if name in columns else np.full(len(rows), fill)

    speed = col("Speed")
    steady = (speed > MIN_SPEED) & (np.abs(col("Steer")) < MAX_STEER) & (np.abs(col("AngularVelocityY")) < MAX_YAW)
    steady &= col("IsRaceOn", 1.0) > 0
    if "CarOrdinal" in columns:
        steady &= np.isin(col("CarOrdinal").astype(np.int64), list(ordinals))
    out: tuple[list[float], list[float]] = ([], [])
    for axle, side in ((0, "Front"), (1, "Rear")):
        for hand in ("Left", "Right"):
            name = f"WheelRotationSpeed{side}{hand}"
            if name not in columns:
                continue
            spin = np.abs(col(name))
            ok = steady & (spin > MIN_SPIN)
            ok &= np.abs(col(f"TireSlipRatio{side}{hand}", 1.0)) < MAX_SLIP
            ok &= np.abs(col(f"TireCombinedSlip{side}{hand}", 1.0)) < MAX_COMBINED
            out[axle].extend((speed[ok] / spin[ok]).tolist())
    return out


def tyre_size(laps: list[Path], ordinals) -> TyreSize | None:
    """The tyre size the laps of a car measure, or None when no axle got enough samples."""
    import numpy as np

    ordinals = {int(n) for n in ordinals}
    front: list[float] = []
    rear: list[float] = []
    used = 0
    for lap in laps[:MAX_LAPS]:
        f, r = _samples(lap, ordinals)
        if f or r:
            used += 1
            front += f
            rear += r
        if min(len(front), len(rear)) >= ENOUGH:
            break

    def median(x: list[float]) -> float | None:
        if len(x) < MIN_SAMPLES:
            return None
        m = float(np.median(x))
        return round(m, 4) if RADIUS_RANGE[0] <= m <= RADIUS_RANGE[1] else None

    size = TyreSize(median(front), median(rear), used, (len(front), len(rear)))
    return size if size.front is not None or size.rear is not None else None
