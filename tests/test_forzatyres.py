"""
A car's tyre size from its laps: speed over wheel spin where the car runs
straight and no tyre slips. The laps are made here, so these run with no game.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import numpy as np

from heat3d_ext_forza.forzatyres import MIN_SAMPLES, lap_files, tyre_size

COLUMNS = [
    "IsRaceOn", "CarOrdinal", "Speed", "Steer", "AngularVelocityY",
    *(f"WheelRotationSpeed{s}{h}" for s in ("Front", "Rear") for h in ("Left", "Right")),
    *(f"TireSlipRatio{s}{h}" for s in ("Front", "Rear") for h in ("Left", "Right")),
    *(f"TireCombinedSlip{s}{h}" for s in ("Front", "Rear") for h in ("Left", "Right")),
]


def make_lap(path: Path, ordinal: int, front: float, rear: float, rows: int = 400, *, rear_slips: bool = False) -> Path:
    """A lap: half of it straight and steady, half turning or sliding, which must not count."""
    rng = np.random.default_rng(ordinal)
    data = []
    for i in range(rows):
        speed = 20 + 10 * rng.random()
        straight = i % 2 == 0
        steer = 0 if straight else 60
        yaw = 0.0 if straight else 0.4
        # Turning, the wheels spin as if 10 % bigger: a wrong size if they counted.
        k = 1.0 if straight else 1.1
        spins = [speed / (front * k)] * 2 + [speed / (rear * k)] * 2
        slip = [0.0, 0.0] + ([0.3, 0.3] if rear_slips else [0.0, 0.0])
        data.append([1, ordinal, speed, steer, yaw, *spins, *slip, *slip])
    tele = {"version": 1, "rows": rows, "car": {"ordinal": ordinal, "name": "Test"}, "columns": COLUMNS, "data": data}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(json.dumps(tele).encode()))
    return path


def test_measures_each_axle_from_straight_steady_running(tmp_path):
    folder = tmp_path / "Some Course" / "A" / "Test Car '20 (car42)" / "42-700" / "untagged"
    make_lap(folder / "2026-01-01_lap.json.tele.gz", 42, 0.31, 0.335)
    make_lap(folder / "2026-01-02_lap.json.tele.gz", 42, 0.31, 0.335)
    laps = lap_files(tmp_path)
    assert list(laps) == [42] and len(laps[42]) == 2
    assert laps[42][0].name.startswith("2026-01-02")  # newest first
    size = tyre_size(laps[42], [42])
    assert size.front == 0.31 and size.rear == 0.335
    assert size.laps == 2 and size.samples == (800, 800)  # two laps, two wheels an axle, half the rows straight


def test_an_axle_that_always_slips_keeps_its_estimate(tmp_path):
    folder = tmp_path / "Course" / "A" / "Drift Car (car7)" / "t" / "untagged"
    make_lap(folder / "lap.json.tele.gz", 7, 0.3, 0.32, rear_slips=True)
    size = tyre_size(lap_files(tmp_path)[7], [7])
    assert size.front == 0.3 and size.rear is None


def test_too_few_samples_or_another_car_measure_nothing(tmp_path):
    short = make_lap(tmp_path / "Short (car5)" / "lap.json.tele.gz", 5, 0.3, 0.3, rows=MIN_SAMPLES // 2)
    assert tyre_size([short], [5]) is None
    other = make_lap(tmp_path / "Other (car6)" / "lap.json.tele.gz", 6, 0.3, 0.3)
    assert tyre_size([other], [5]) is None
    broken = tmp_path / "Broken (car5)" / "lap.json.tele.gz"
    broken.parent.mkdir()
    broken.write_bytes(b"not gzip")
    assert tyre_size([broken], [5]) is None
    assert lap_files(tmp_path / "nowhere") == {}
