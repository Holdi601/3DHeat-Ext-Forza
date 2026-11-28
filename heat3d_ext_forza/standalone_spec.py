"""
The standalone app's description of this tool (app/spec.py): the Forza
install it reads, the recorded courses as its maps (a course is exported from
its laps alone, the ground around the driving cut out of the install; a new
course, new laps on one or a game update are found by app/manifest.py), and a
single lap, the cars and the catalogue as tasks.
`python -m heat3d_ext_forza.standalone_spec` runs the app from a checkout; the
release executables run the same.
"""

from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

from . import __version__
from .app import paths
from .app.spec import Check, GameSpec, Input, MapSource, Spec, Task

#: The lap files a course is read from (lapinput.read_folder); `course.json` is metadata.
LAP_SUFFIXES = (".json", ".npz", ".csv")


def _gamefiles() -> bool:
    from ._gamefiles import find

    return find()


def _game_of(p: Path) -> Path | None:
    """A Forza game folder (it holds `media/Tracks`) from it, its Store `Content` folder or what is above it."""
    for g in (p, p / "Content", p.parent, p.parent.parent):
        if (g / "media" / "Tracks").is_dir():
            return g
    return None


def _find(given: str | None) -> Path | None:
    if given:
        return _game_of(Path(given).expanduser())
    if not _gamefiles():
        return None
    from .forzainstall import game_folders, track_folders

    commons = tuple(lib / "steamapps" / "common" for lib in paths.steam_libraries())
    games = game_folders(commons)
    with_tracks = [g for g in games if track_folders((g.parent,), defaults=False)]
    return (with_tracks or games or [None])[0]


def library() -> Path | None:
    """The recorded lap library (FH Companion's), when there is one."""
    if not _gamefiles():
        return None
    from heat3d_gamefiles.lapinput import UnreadableLap, default_library

    try:
        lib = default_library()
    except UnreadableLap:
        return None
    return lib if lib.is_dir() else None


def _track_manifests(game: Path) -> list[Path]:
    """Each track's entry lists (`ChunkContentsMiniZip<n>.txt`): small, and changed by a game update."""
    tracks = game / "media" / "Tracks"
    try:
        return sorted(p for p in tracks.glob("*/ChunkContentsMiniZip*.txt") if p.is_file())
    except OSError:
        return []


def _route_cache() -> Path:
    return paths.data_dir() / "extractors" / "cache" / "heat3d-forza-routes.json"


def _cached_route_finder(game: Path):
    """
    The route an unnamed course was driven on (cli.route_finder), remembered
    per course folder so a status does not match the same laps again; the
    first answer sticks, so a course keeps its name when it gains laps.
    """
    from .cli import route_finder
    from .forzaroute import defined_routes

    f = _route_cache()
    try:
        known = json.loads(f.read_text(encoding="utf-8"))
        known = known if isinstance(known, dict) else {}
    except (OSError, ValueError):
        known = {}
    tracks = game / "media" / "Tracks"
    try:
        track = next((t for t in sorted(tracks.iterdir()) if t.is_dir() and defined_routes(t)), None)
    except OSError:
        track = None
    find = route_finder(track) if track is not None else (lambda course: None)

    def route_of(course: Path) -> int | None:
        if course.name not in known:
            known[course.name] = find(course)
            try:
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(json.dumps(known, indent=1, sort_keys=True), encoding="utf-8")
            except OSError:
                pass
        return known[course.name]

    return route_of


def _laps(course: Path) -> list[Path]:
    return sorted(p for p in course.rglob("*") if p.suffix.lower() in LAP_SUFFIXES
                  and p.name != "course.json" and p.is_file())


def _maps(game: Path) -> list[MapSource]:
    lib = library()
    if lib is None:
        return []
    from .courselib import courses_of, plausible, targets, title_of

    courses = [c for c in courses_of(lib) if plausible(c)]
    shared = _track_manifests(game)
    folder = paths.levels_dir() / "forza" / "courses"
    out = []
    for course, target in targets(courses, folder, _cached_route_finder(game)):
        laps = _laps(course)
        if laps:
            out.append(MapSource(target.stem, title_of(course, target), [*laps, *shared]))
    return out


def _extract(game: Path, m: MapSource, out: Path, log) -> list[Path]:
    from . import cli

    folder = m.sources[0]
    lib = library()
    # The course's own folder: the one under the library that holds its first lap.
    course = next((p for p in folder.parents if lib is not None and p.parent == lib), folder.parent)
    target = out / "courses" / f"{m.id}.glb"
    target.parent.mkdir(parents=True, exist_ok=True)
    # The `course` verb, as typed: a lap (here a course's laps) is all it needs.
    code = cli._run(cli._parser().parse_args(["course", str(course), "-o", str(target)]))
    if code != 0 or not target.is_file():
        raise RuntimeError(f"heat3d-forza-maps course exited {code}")
    return [target]


# ------------------------------------------------------------------ content (not maps)
#
# The cars file and the catalogue are made from the install's car archives
# (`media/Cars/*.zip`, one a car), the catalogue also from FH Companion's car
# list when this machine has it. As content entries (the kit's `contents`) a
# game update that adds or changes a car makes them changed, and
# `catalog_items` names the cars the install holds, so new ones are counted
# against catalog.json.

#: Content entry -> (title, the file it writes under the levels folder's forza folder, its verb).
CONTENT = {
    "catalog": ("Car catalogue", "catalog.json", "catalog"),
    "cars": ("Cars (one file for the viewer)", "forza.h3dcars", "cars"),
}


def _car_archives(game: Path) -> list[Path]:
    from .forzacars import cars_of_game

    return cars_of_game(game)


def _car_list() -> Path | None:
    from .forzacatalog import companion_home

    p = companion_home() / "cars" / "fh6_car_availability.json"
    return p if p.is_file() else None


def _content_source(cid: str, sources: list[Path]) -> MapSource:
    m = MapSource(cid, CONTENT[cid][0], sources)
    m.kind = cid  # MapSource.kind (the content contract); set so it works with an older kit too
    return m


def _contents(game: Path) -> list[MapSource]:
    archives = _car_archives(game)
    if not archives:
        return []
    car_list = _car_list()
    return [
        _content_source("catalog", [*archives, *([car_list] if car_list else [])]),
        _content_source("cars", archives),
    ]


def _extract_content(game: Path, m: MapSource, out: Path, log) -> list[Path]:
    from . import cli

    _title, name, verb = CONTENT[m.id.split(":", 1)[-1]]
    target = out / name
    target.parent.mkdir(parents=True, exist_ok=True)
    code = cli._run(cli._parser().parse_args([verb, "--game", str(game), "-o", str(target)]))
    if code != 0 or not target.is_file():
        raise RuntimeError(f"heat3d-forza-maps {verb} exited {code}")
    return [target]


def _catalog_items(game: Path) -> dict[str, list[str]]:
    """The cars the install holds, by catalog.json's id (the archive's name) and kind."""
    return {"vehicle": sorted(p.stem for p in _car_archives(game))}


def _extracted_items(out: Path) -> dict[str, list[str]]:
    """The cars catalog.json lists (the kit's default reads the same; spelled out for an older kit)."""
    try:
        doc = json.loads((out / "catalog.json").read_text(encoding="utf-8"))
        items = doc.get("items", []) if isinstance(doc, dict) else []
    except (OSError, ValueError):
        return {}
    kinds: dict[str, list[str]] = {}
    for item in items:
        if isinstance(item, dict) and item.get("id"):
            kind = str(item.get("kind") or item.get("category") or "vehicle")
            kinds.setdefault(kind, []).append(str(item["id"]))
    return {k: sorted(v) for k, v in kinds.items()}


# ------------------------------------------------------------------ adopting earlier exports


def _rel(path: Path, game: Path) -> str:
    """A source's key in the manifest, as app/manifest.py writes it."""
    try:
        return path.relative_to(game).as_posix()
    except ValueError:
        return path.name


def adopt(levels: Path | None = None, game: Path | None = None, log=print) -> dict[str, list[str]]:
    """
    Record courses (and the cars file and catalogue) exported before the
    manifest existed, so only what really changed is offered again. Writes the
    manifest only; no exported file is touched.

    An output is taken when it exists and, for a course, is of the current
    course format. Its sources are recorded as they are now, leaving out every
    file written after the output (laps recorded since, a track or car archive
    a game update touched): those make it `changed`, everything else `current`.
    """
    from .app.manifest import Manifest
    from .cli import COURSE_FORMAT, course_format

    levels = Path(levels) if levels else paths.levels_dir()
    game = game or _find(None)
    done: dict[str, list[str]] = {"current": [], "changed": [], "skipped": []}
    if game is None:
        log("no Forza install found")
        return done
    out = levels / "forza"
    man = Manifest(out, SPEC.id)
    build = _build(game)
    hashed: dict[Path, dict] = {}  # a car archive is hashed once for both the cars file and the catalogue

    def take(key: str, m: MapSource, target: Path) -> None:
        made = target.stat().st_mtime_ns
        before = [s for s in m.sources if s.is_file() and s.stat().st_mtime_ns <= made]
        man.record(game, MapSource(" adopting", m.title, [s for s in before if s not in hashed]), [target],
                   SPEC.version, build, levels)
        entry = man.entries.pop(" adopting")
        for s in before:
            if s in hashed:
                entry["sources"][_rel(s, game)] = hashed[s]
            else:
                hashed[s] = entry["sources"][_rel(s, game)]
        entry["adopted"] = True
        if getattr(m, "kind", "map") != "map":
            entry["kind"] = m.kind
        man.entries[key] = entry
        state = "current" if len(before) == len(m.sources) else "changed"
        done[state].append(key)
        newer = len(m.sources) - len(before)
        log(f"{state:8} {key}" + (f" ({newer} files newer than it)" if newer else ""))

    for m in _maps(game):
        target = out / "courses" / f"{m.id}.glb"
        if m.id in man.entries or not target.is_file():
            continue
        if course_format(target) < COURSE_FORMAT:
            done["skipped"].append(m.id)
            log(f"skipped  {m.id} (an older course format: export it again)")
            continue
        take(m.id, m, target)
    # Content entries only for a kit that reads them (an older one would call them missing maps).
    for m in _contents(game) if "contents" in _content_hooks() else []:
        key = f"content:{m.id}"
        target = out / CONTENT[m.id][1]
        if key in man.entries or not target.is_file():
            continue
        take(key, m, target)
    man.save()
    return done


_BUILD = re.compile(r'"buildid"\s*"(\d+)"')


def _build(game: Path) -> str | None:
    """Steam's build id of the install, from its own app manifest; None for other stores."""
    library_root = game.parent.parent.parent  # <lib>/steamapps/common/<game>
    appid = paths.steam_app_id(library_root, game.name)
    if not appid:
        return None
    try:
        text = (library_root / "steamapps" / f"appmanifest_{appid}.acf").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = _BUILD.search(text)
    return m.group(1) if m else None


def _checks(found: dict, levels: Path) -> list[Check]:
    from ._gamefiles import MISSING

    ok = _gamefiles()
    checks = [Check("gamefiles", "3DHeat GameFiles (the library the readers are built on)", ok,
                    "found" if ok else MISSING)]
    lib = library()
    checks.append(Check(
        "laps", "Recorded laps (a course is exported from its laps)", lib is not None,
        str(lib) if lib else "no lap library found; courses come from laps recorded with FH Companion. "
                            "A single lap file can be exported with Export a lap.",
    ))
    return checks


def _existing_outputs(out: Path, m: MapSource) -> list[Path]:
    """What an entry wrote before the manifest existed: a course's .glb, the cars file, the catalogue."""
    if getattr(m, "kind", "map") != "map" and m.id in CONTENT:
        return [out / CONTENT[m.id][1]]
    return [out / "courses" / f"{m.id}.glb"]


def _adopt_one(game: Path, m: MapSource, out: Path) -> tuple[str, str] | None:
    """
    The kit's `adopt` hook, for an entry exported before the manifest: judged as `adopt` judges it. A game
    file (a lap, a track or car archive) written after the output makes it `changed`; otherwise it is
    current and the kit records it. A course of an older course format is recorded as made by version 0,
    so it shows as outdated.
    """
    from .cli import COURSE_FORMAT, course_format

    found = [p for p in _existing_outputs(out, m) if p.is_file()]
    if not found:
        return None
    target = found[0]
    if getattr(m, "kind", "map") == "map" and course_format(target) < COURSE_FORMAT:
        return "0", "current"
    made = target.stat().st_mtime_ns
    newer = any(not s.is_file() or s.stat().st_mtime_ns > made for s in m.sources)
    return SPEC.version, ("changed" if newer else "current")


def _content_hooks() -> dict:
    """The content contract's hooks, for a kit that has them (an older one is given none)."""
    hooks = {"contents": _contents, "extract_content": _extract_content,
             "catalog_items": _catalog_items, "extracted_items": _extracted_items, "adopt": _adopt_one}
    have = {f.name for f in dataclasses.fields(GameSpec)}
    return {k: v for k, v in hooks.items() if k in have}


SPEC = Spec(
    id="heat3d-forza",
    name="3DHeat Forza",
    repo="Holdi601/3DHeat-Ext-Forza",
    version=__version__,
    tools={"heat3d-forza-maps": "heat3d_ext_forza.cli:main"},
    default_tool="heat3d-forza-maps",
    description="Forza courses, races and cars for the 3DHeat viewer",
    module="heat3d_ext_forza.standalone_spec",
    games=[GameSpec(
        key="forza", label="Forza", find=_find, subdir="forza", build=_build,
        maps=_maps, extract=_extract,
        existing_outputs=_existing_outputs,
        output_version="1.0.0",
        platforms=("windows-x64", "linux-x64"),
        **_content_hooks(),
    )],
    checks=_checks,
    tasks=[
        Task(
            "course", "Export a lap",
            [Input("lap", "A lap or course file", "file")],
            lambda v, levels: ["heat3d-forza-maps", "course", v["lap"]],
            help="the ground around one lap, into the levels folder's forza/courses",
        ),
        Task(
            "cars", "Cars (one file for the viewer)", [],
            lambda v, levels: ["heat3d-forza-maps", "cars"],
            help="forza.h3dcars in the levels folder's forza folder, from your install; it stays on this machine",
        ),
        Task(
            "adopt", "Recognise earlier exports", [],
            lambda v, levels: ["heat3d-forza-maps", "adopt"],
            help="courses, cars and catalogue exported before this version kept track: "
                 "only the ones with newer laps or a game update are offered again; no file is rewritten",
        ),
        Task(
            "catalog", "Car catalogue", [],
            lambda v, levels: ["heat3d-forza-maps", "catalog"],
            help="catalog.json in the levels folder's forza folder",
        ),
    ],
    min_free_gb=5.0,
    notice="Not affiliated with or endorsed by Microsoft.",
)

if __name__ == "__main__":
    from . import update
    from .app.entry import main

    raise SystemExit(main(SPEC, apply_source=update.apply))
