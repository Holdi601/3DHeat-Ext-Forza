"""
The courses of a recorded lap library and the file each one is exported to.

A recorder names a course folder `<Name> (course_<x>_<z>_to_<x>_<z>)` when it
knows the race, and `course_<x>_<z>_to_<x>_<z>` (start and finish, in the
game's metres, rounded) when it does not. Both are courses. A named course is
written as its name (`Example Circuit` -> `example_circuit.glb`; a second
course of the same name also carries where it starts). An unnamed one is
written as the game's route it was driven on and where it starts
(`route_1234_m120_m340.glb`, `m` for minus), or, when no route of the game's
matches it, as `course_<start>.glb`. A file exported earlier under another
name with the same start (renamed by hand after the race it turned out to be)
is kept as that course's file, so it is recognised rather than exported again.

Other folders in the library (a recorder's `unfinished` laps) are not courses.
"""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Callable

#: A course's own part of a folder name: start and finish.
_COURSE = re.compile(r"course_(-?\d+)_(-?\d+)_to_(-?\d+)_(-?\d+)$")


def _coords(course: Path) -> tuple[str, str, str, str] | None:
    name = course.name
    if " (course_" in name and name.endswith(")"):
        name = "course_" + name.rsplit(" (course_", 1)[1][:-1]
    m = _COURSE.fullmatch(name)
    return m.groups() if m else None


def is_course(folder: Path) -> bool:
    """A recorded course's folder (named or not); anything else in a library is not one."""
    return folder.is_dir() and _coords(folder) is not None


def is_named(course: Path) -> bool:
    return " (course_" in course.name


def name_of(course: Path) -> str:
    """The race's name for a named course, the folder's name for an unnamed one."""
    return course.name.split(" (course_")[0] if is_named(course) else course.name


def slug(name: str) -> str:
    """A name as a file name: `Example Circuit` -> `example_circuit`."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "course"


def start_of(course: Path) -> str:
    """Where a course starts, as a file name's end: `course_-120_-340_to_...` -> `m120_m340`."""
    c = _coords(course)
    return slug(f"{c[0]}_{c[1]}".replace("-", "m")) if c else slug(course.name)


def _finish_of(course: Path) -> str:
    c = _coords(course)
    return slug(f"{c[2]}_{c[3]}".replace("-", "m")) if c else ""


def courses_of(library: Path) -> list[Path]:
    """Every course folder of a lap library, named and unnamed, by name."""
    try:
        return sorted(p for p in Path(library).iterdir() if is_course(p))
    except OSError:
        return []


def plausible(course: Path) -> bool:
    """
    False for a recording that cannot be a course: its driving is shorter than
    the straight line from its start to its finish, so the car jumped (a
    teleport, a fast travel, a rewind across the map) and the "course" is a
    line through the hills. A course without the recorder's `course.json`
    counts as plausible.
    """
    try:
        info = json.loads((course / "course.json").read_text(encoding="utf-8-sig"))
        straight = math.hypot(float(info["FinishX"]) - float(info["StartX"]),
                              float(info["FinishZ"]) - float(info["StartZ"]))
        driven = float(info.get("LongestMetres") or info["ShortestMetres"])
    except (OSError, ValueError, KeyError, TypeError):
        return True
    return driven >= 0.9 * straight


def _created(course: Path) -> float:
    try:
        found = os.stat(course)
    except OSError:
        return float("inf")
    return getattr(found, "st_birthtime", found.st_ctime)


def targets(
    courses: list[Path], folder: Path, route_of: Callable[[Path], int | None] | None = None
) -> list[tuple[Path, Path]]:
    """
    Each course and the file it is written to, in `folder`.

    `route_of` gives the game's route an unnamed course was driven on (None:
    none matches); it is asked only for an unnamed course without a file yet.
    """
    folder = Path(folder)
    target_of: dict[Path, Path] = {}

    named: dict[str, list[Path]] = {}
    for course in courses:
        if is_named(course):
            named.setdefault(slug(name_of(course)), []).append(course)
    for name, group in named.items():
        for rank, course in enumerate(sorted(group, key=lambda c: (_created(c), c.name))):
            target_of[course] = folder / (f"{name}_{start_of(course)}.glb" if rank else f"{name}.glb")
    claimed = {t.stem for t in target_of.values()}

    unnamed: dict[str, list[Path]] = {}
    for course in courses:
        if not is_named(course):
            unnamed.setdefault(start_of(course), []).append(course)
    try:
        existing = sorted(p.stem for p in folder.glob("*.glb"))
    except OSError:
        existing = []
    for start, group in unnamed.items():
        for rank, course in enumerate(sorted(group, key=lambda c: (_created(c), c.name))):
            # Two unnamed courses from one start: the later one also says where it ends.
            end = start if not rank else f"{start}_to_{_finish_of(course)}"
            earlier = [s for s in existing if s.endswith("_" + end) and s not in claimed
                       and not s[: -len(end)].endswith("_to_")]
            if len(earlier) == 1:
                stem = earlier[0]
            else:
                route = route_of(course) if route_of is not None else None
                stem = f"route_{route}_{end}" if route is not None else f"course_{end}"
            claimed.add(stem)
            target_of[course] = folder / f"{stem}.glb"
    return [(course, target_of[course]) for course in courses]


def title_of(course: Path, target: Path) -> str:
    """What a window shows for a course: its race's name, else its route and where it starts."""
    if is_named(course):
        return name_of(course)
    c = _coords(course)
    where = f"starting at {c[0]}, {c[1]}" if c else course.name
    stem = target.stem
    m = re.match(r"route_(\d+)_", stem)
    if m:
        return f"Route {m.group(1)}, {where}"
    if stem.startswith("course_"):
        return f"Course {where}"
    name = stem[: -len(start_of(course)) - 1] if stem.endswith("_" + start_of(course)) else stem
    return f"{name.replace('_', ' ').title()}, {where}"
