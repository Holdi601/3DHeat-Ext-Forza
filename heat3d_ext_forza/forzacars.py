"""
The cars of an installed Forza, as one small file the viewer can draw.

Each car is an ordinary ZIP under `media/Cars`. It holds every part the car
can wear, and the car's scene says how the stock car is put together
(`forzacarscene.py`): this file carries that car - its body at each of the
game's six levels of detail, the finest whole, and its four wheels as parts of
their own so they can turn - in its true size.

What else the viewer needs comes from the same archive:

- the car's number, the one the telemetry calls `carOrdinal`, from the name of
  `Scene/animations/Mojo/clip/carclips_<number>.clipd`. It matched the archive of
  all 253 cars in a lap library whose folders state number and name;
- the tail lights, from `Locators.xml`;
- the make and year, from the archive's name: `BMW_E36M3_97`.

The game's stand-in for the whole car seen from afar, `Scene/ProxyLOD.modelbin`
(a closed shell of about 900 triangles, the wheel arches cut out), is read too:
the wheels' size is measured off its arches (`wheel_radius`), and its box
bounds the car (parts the files leave at an animation's pose are left out).
The version 1 file held that shell alone; `read_car` and `write_pack_v1` still
make it.

The car axes are the game's: x to the car's right, y up, z forward.

The file (version 2)
--------------------
`H3DCARS2`, a little-endian u32 with the length of a UTF-8 JSON header, the
header, spaces to a multiple of 4, then one gzip member per car. The header's
`cars` say where each car's member is (`dataAt`, `dataBytes`, from the start of
the file; `rawBytes` unpacked) and what is in it: `materials` (name, kind,
colour), and `lods`, finest first, each a list of `parts` - the `body` and the
four `wheel`s (with the hub as `pivot`) - each in `pieces` of at most 65,000
vertices: int16 millimetre positions, int8 normals, uint16 triangles sorted by
material, `groups` saying which material each run of triangles has. Offsets in
a piece count from the start of the unpacked member.

The file (version 3)
--------------------
`H3DCARS3`, laid out as version 2, with the look of each car as the game draws
it (`forzacarlook.py`): materials add `texture`, `normalTexture`, `mrTexture`
(indices into the car's `images`), `alphaMode`, `alphaCutoff`, `doubleSided`,
`roughness` and `metallic`; pieces add `uvAt` (two float32 a vertex, 4-aligned,
-1 when none of the piece's materials has a picture) and `uv2At` (-1); cars add
`paint` and `images` (`at`, `bytes`, `mime`, `width`, `height`). The pictures
follow the last car's member, each stored once however many cars name it, and
`at` counts from the start of the file.

The result holds the game's own shapes. It is for the machine it was made on: it
is not something to pass around, and nothing in this package ships one.
"""

from __future__ import annotations

import gzip
import json
import re
import struct
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .forzatech import UnsupportedForza, read_geometry, read_model

MAGIC = b"H3DCARS1"
MAGIC_V2 = b"H3DCARS2"
MAGIC_V3 = b"H3DCARS3"
FORMAT_VERSION = 3
#: The most vertices one piece holds: its triangles index them with 16 bits.
PIECE_VERTICES = 65_000

PROXY = "scene/proxylod.modelbin"
LOCATORS = "locators.xml"

#: What the telemetry's `game` says for laps of this reader's games.
GAME = "forza-horizon"

#: The first part of an archive's name, and the make it stands for.
MAKES = {
    "343": "AMG Transport Dynamics", "AC": "Alumicraft", "ACU": "Acura", "AH": "Austin-Healey",
    "ALF": "Alfa Romeo", "APO": "Apollo", "ARI": "Ariel", "AST": "Aston Martin", "AUD": "Audi",
    "AZM": "Autozam", "BAC": "BAC", "BEN": "Bentley", "BMW": "BMW", "BUI": "Buick", "CAD": "Cadillac",
    "CAN": "Can-Am", "CHE": "Chevrolet", "CHR": "Chrysler", "CIT": "Citroen", "DAT": "Datsun",
    "DEL": "DeLorean", "DET": "De Tomaso", "DOD": "Dodge", "EUN": "Eunos", "EXO": "Exomotive",
    "FER": "Ferrari", "FIA": "Fiat", "FOR": "Ford", "FUN": "Funco", "GIN": "Ginetta",
    "GMA": "Gordon Murray", "GMC": "GMC", "HEN": "Hennessey", "HOL": "Holden", "HON": "Honda",
    "HYU": "Hyundai", "JAG": "Jaguar", "JEE": "Jeep", "JIM": "Jimco", "KOE": "Koenigsegg", "KTM": "KTM",
    "LAM": "Lamborghini", "LAN": "Lancia", "LEX": "Lexus", "LIN": "Lincoln", "LOT": "Lotus",
    "LR": "Land Rover", "LUC": "Lucid", "MAS": "Maserati", "MAZ": "Mazda", "MCL": "McLaren",
    "MER": "Mercedes", "MEY": "Meyers", "MG": "MG", "MIN": "MINI", "MIT": "Mitsubishi", "NIS": "Nissan",
    "NOB": "Noble", "OPE": "Opel", "PAG": "Pagani", "PEE": "Peel", "PEN": "Penhall", "PEU": "Peugeot",
    "PLY": "Plymouth", "POL": "Polaris", "PON": "Pontiac", "POR": "Porsche", "RAD": "Radical", "RAM": "Ram",
    "REL": "Reliant", "REN": "Renault", "RIM": "Rimac", "RIV": "Rivian", "RJ": "RJ Anderson", "SAL": "Saleen",
    "SHE": "Shelby", "SIE": "SIERRA", "SUB": "Subaru", "SUN": "Sunbeam", "TOY": "Toyota", "TVR": "TVR",
    "ULT": "Ultima", "VAU": "Vauxhall", "VIP": "SRT", "VOL": "Volvo", "VW": "Volkswagen", "WUL": "Wuling",
    "ZEN": "Zenvo",
}

#: A car's wheels, in the order the viewer keeps them: FL, FR, RL, RR.
WHEELS = ("wheelLF", "wheelRF", "wheelLR", "wheelRR")
LIGHTS = ("taillightL", "taillightR")

#: The radius a wheel can have, as shares of the car's length.
WHEEL_OF_LENGTH = (0.07, 0.095)

CLIPS = re.compile(r"carclips_(\d+)", re.I)
LOCATOR = re.compile(
    r'<Name value="carLocator_(\w+)"/>.*?value\._41="(-?[\d.]+)" value\._42="(-?[\d.]+)" value\._43="(-?[\d.]+)"',
    re.S,
)


@dataclass
class Car:
    """One car, ready to write."""

    key: str
    ordinals: list[int]
    make: str
    model: str
    year: int | None
    positions: "object"
    faces: "object"
    #: x, y, z of the hub and the radius, for each of `WHEELS`, in metres.
    wheels: list[list[float]] = field(default_factory=list)
    #: x, y, z of each tail light the archive places.
    lights: list[list[float]] = field(default_factory=list)

    @property
    def ground(self) -> float:
        """The road's height in the car's axes, from the wheels."""
        return sum(w[1] - w[3] for w in self.wheels) / len(self.wheels)

    @property
    def height(self) -> float:
        """The roof over the road, metres."""
        return float(self.positions[:, 1].max()) - self.ground


def name_parts(stem: str, *, this_year: int = 2030) -> tuple[str, str, int | None]:
    """The make, the model tag and the year in an archive's name."""
    parts = stem.split("_")
    make = MAKES.get(parts[0].upper(), parts[0])
    year: int | None = None
    rest = parts[1:]
    if rest and re.fullmatch(r"\d{2}", rest[-1]):
        two = int(rest[-1])
        year = 2000 + two if 2000 + two <= this_year else 1900 + two
        rest = rest[:-1]
    return make, "_".join(rest), year


def locators(text: str) -> dict[str, list[float]]:
    """The named points of a `Locators.xml`, first of each name."""
    found: dict[str, list[float]] = {}
    for match in LOCATOR.finditer(text):
        found.setdefault(match.group(1), [float(match.group(k)) for k in (2, 3, 4)])
    return found


def wheel_radius(positions, hub) -> float:
    """
    A wheel's radius, from the arch cut round it in the shell.

    The arch's lip is the nearest point of the shell's outer skin above the hub,
    in the plane the wheel turns in. A road car's wheel fills it: within 2 cm of
    the real radius on the road cars this was checked against. An off-road car's
    arch has room for the travel as well, so the lip is held to what a wheel can
    be on a car of this length; that bound also stands in where the shell has no
    arch to measure. Checked against 14 cars of known tyre size, from a microcar
    to a six-wheeler: within 5 cm, and the two furthest are lifted trucks.
    """
    import numpy as np

    length = float(np.ptp(positions[:, 2]))
    least, most = WHEEL_OF_LENGTH[0] * length, WHEEL_OF_LENGTH[1] * length
    side = np.sign(hub[0]) or 1.0
    up = positions[:, 1] - hub[1]
    along = positions[:, 2] - hub[2]
    skin = (positions[:, 0] * side > abs(hub[0]) * 0.85) & (up > 0) & (np.abs(along) < up * 0.7)
    reach = np.hypot(up[skin], along[skin])
    reach = reach[reach > 0.1]
    return float(np.clip(reach.min(), least, most)) if len(reach) else least


def read_car(archive: str | Path) -> Car | None:
    """A car archive's stand-in, or None for an archive without one (traffic props)."""
    import numpy as np

    archive = Path(archive)
    with zipfile.ZipFile(archive) as z:
        names = {name.lower(): name for name in z.namelist()}
        if PROXY not in names:
            return None
        geometry = read_geometry(read_model("ProxyLOD.modelbin", z.read(names[PROXY])), lod=None)
        ordinals = sorted({int(m.group(1)) for m in (CLIPS.search(n) for n in names) if m})
        placed = locators(z.read(names[LOCATORS]).decode("utf-8", "replace")) if LOCATORS in names else {}
    positions = np.asarray(geometry.positions, dtype=np.float64)
    if not len(geometry.faces):
        return None
    if all(w in placed for w in WHEELS):
        wheels = [[*placed[w], wheel_radius(positions, placed[w])] for w in WHEELS]
    else:
        # No locators: the wheels where a car's would be, from the shell's size.
        lo, hi = positions.min(axis=0), positions.max(axis=0)
        length = hi[2] - lo[2]
        ahead, behind = hi[2] - 0.2 * length, lo[2] + 0.2 * length
        across = 0.42 * (hi[0] - lo[0])
        radius = WHEEL_OF_LENGTH[0] * length
        wheels = [
            [x, lo[1] + radius, z, radius]
            for z in (ahead, behind)
            for x in (-across, across)
        ]
    # Each shell has a lump hanging under its floor, through the road on most cars.
    road = sum(w[1] - w[3] for w in wheels) / 4
    faces = np.asarray(geometry.faces, dtype=np.int64)
    kept = faces[positions[faces, 1].max(axis=1) >= road]
    if len(kept):
        faces = kept
    if len(positions) > 0xFFFF + 1:
        raise UnsupportedForza(f"{archive.stem} has more vertices than the file's indices reach")
    make, model, year = name_parts(archive.stem)
    return Car(
        key=archive.stem,
        ordinals=ordinals,
        make=make,
        model=model,
        year=year,
        positions=positions,
        faces=faces,
        wheels=wheels,
        lights=[placed[light] for light in LIGHTS if light in placed],
    )


def write_pack_v1(cars: list[Car], path: str | Path, *, game: str = GAME, source: str = "") -> int:
    """Write a version 1 file (each car's stand-in shell alone); returns its size in bytes."""
    import numpy as np

    entries = []
    chunks: list[bytes] = []
    at = 0
    for car in cars:
        vertices = np.clip(np.rint(car.positions * 1000.0), -32768, 32767).astype("<i2").tobytes()
        if car.faces.max() > 0xFFFF:
            raise UnsupportedForza(f"{car.key} has more vertices than the file's indices reach")
        faces = car.faces.astype("<u2").tobytes()
        entries.append(
            {
                "key": car.key,
                "ordinals": car.ordinals,
                "make": car.make,
                "model": car.model,
                "year": car.year,
                "height": round(car.height, 3),
                "length": round(float(np.ptp(car.positions[:, 2])), 3),
                "wheels": [[round(float(v), 4) for v in w] for w in car.wheels],
                "lights": [[round(float(v), 4) for v in p] for p in car.lights],
                "vertexAt": at,
                "vertices": len(car.positions),
                "faceAt": at + len(vertices),
                "faces": len(car.faces),
            }
        )
        chunks += [vertices, faces]
        at += len(vertices) + len(faces)
    header = json.dumps(
        {"format": "heat3d-cars", "version": 1, "game": game, "source": source, "cars": entries},
        separators=(",", ":"),
    ).encode("utf-8")
    prefix = MAGIC + struct.pack("<I", len(header)) + header
    prefix += b" " * (-len(prefix) % 4)
    packed = gzip.compress(prefix + b"".join(chunks), 6)
    Path(path).write_bytes(packed)
    return len(packed)


def read_pack(path: str | Path) -> tuple[dict, bytes]:
    """
    The header and data of a written file. For version 1, the data after the
    header; for version 2, the whole file (its `dataAt` count from its start):
    `car_data` unpacks one car of it.
    """
    raw = Path(path).read_bytes()
    if raw[:8] in (MAGIC_V2, MAGIC_V3):
        (length,) = struct.unpack_from("<I", raw, 8)
        return json.loads(raw[12 : 12 + length]), raw
    raw = gzip.decompress(raw)
    if raw[:8] != MAGIC:
        raise UnsupportedForza(f"{path} is not a car file")
    (length,) = struct.unpack_from("<I", raw, 8)
    start = 12 + length
    header = json.loads(raw[12:start])
    return header, raw[start + (-start % 4) :]


def car_data(data: bytes, car: dict) -> bytes:
    """One car's buffers out of a version 2 file's bytes."""
    out = gzip.decompress(data[car["dataAt"] : car["dataAt"] + car["dataBytes"]])
    if len(out) != car["rawBytes"]:
        raise UnsupportedForza(f"{car['key']}: {len(out)} bytes unpacked, the header says {car['rawBytes']}")
    return out


# ------------------------------------------------------------------ version 2


@dataclass
class CarV2:
    """One car as the version 2 file holds it."""

    key: str
    ordinals: list[int]
    make: str
    model: str
    year: int | None
    #: x, y, z of the hub and the outer radius, FL, FR, RL, RR, metres.
    wheels: list[list[float]]
    lights: list[list[float]]
    materials: list[dict]
    #: Per level, finest first: [(name, role, wheel or None, pivot, [Piece])].
    lods: list[list[tuple]]
    #: Where the wheels' size comes from: "telemetry" (measured from laps) or "estimate".
    wheel_size: str = "estimate"
    #: The pictures its materials name (`forzacarlook.Encoded`), version 3.
    images: list = field(default_factory=list)
    #: The paint it comes in, by its material's name ("" when not known).
    paint: str = ""

    @property
    def ground(self) -> float:
        return sum(w[1] - w[3] for w in self.wheels) / len(self.wheels)


def read_car_v2(archive: str | Path, laps: dict[int, list[Path]] | None = None, *, textures: bool = False) -> CarV2 | None:
    """
    A car archive's stock car, every level, or None for an archive with no car
    scene or stand-in (traffic props). Its numbers and wheels as `read_car`;
    the tyres measured from `laps` (car number -> lap files, `lap_files`)
    where the car was driven, each axle without enough samples estimated.
    With `textures`, its materials as the game draws them, its UVs and its
    pictures (`forzacarlook`), for the version 3 file.
    """
    import numpy as np

    from .forzacarscene import read_scene
    from .forzatyres import tyre_size

    shell = read_car(archive)
    if shell is None:
        return None
    archive = Path(archive)
    box = (shell.positions.min(axis=0), shell.positions.max(axis=0))
    driven = [lap for n in shell.ordinals for lap in (laps or {}).get(n, [])]
    tyres = tyre_size(driven, shell.ordinals) if driven else None
    look = None
    if textures:
        from .forzacarlook import CarLook

        look = CarLook.for_archive(archive)
    scene = read_scene(archive, wheel_radius=lambda hub: wheel_radius(shell.positions, hub), box=box, tyres=tyres, look=look)
    if scene is None:
        return None
    wheels = [
        [*map(float, w.hub), float(w.radius)] if w is not None else [float(v) for v in shell.wheels[i]]
        for i, w in enumerate(scene.wheels)
    ]
    lods = []
    for level in range(len(scene.body)):
        if not scene.body[level]:
            continue
        parts = [("body", "body", None, [0.0, 0.0, 0.0], scene.body[level])]
        for i, w in enumerate(scene.wheels):
            if w is not None and w.pieces[level]:
                parts.append((("wheelFL", "wheelFR", "wheelRL", "wheelRR")[i], "wheel", i, list(w.hub), w.pieces[level]))
        lods.append(parts)
    if not lods:
        return None
    return CarV2(
        key=shell.key,
        ordinals=shell.ordinals,
        make=shell.make,
        model=shell.model,
        year=shell.year,
        wheels=wheels,
        lights=[[float(v) for v in p] for p in shell.lights],
        materials=scene.materials,
        lods=lods,
        wheel_size="telemetry" if tyres is not None else "estimate",
        images=scene.images,
        paint=scene.paint,
    )


def _vertex_normals(positions, faces):
    """Area-weighted normals for a piece that carries none."""
    import numpy as np

    p = positions[faces]
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    out = np.zeros_like(positions)
    for k in range(3):
        np.add.at(out, faces[:, k], n)
    length = np.linalg.norm(out, axis=1, keepdims=True)
    return np.where(length > 1e-12, out / np.maximum(length, 1e-12), 0.0)


def split_pieces(pieces, limit: int = PIECE_VERTICES) -> list[tuple]:
    """
    A part's pieces as file pieces of at most `limit` vertices: whole source
    pieces packed together while they fit, one too big for it cut into runs of
    triangles that do. Each: (positions, normals, faces, materials, uvs or None), faces sorted by material.
    """
    import numpy as np

    runs = []
    for p in pieces:
        normals = p.normals if p.normals is not None else _vertex_normals(p.positions, p.faces)
        uvs = getattr(p, "uvs", None)
        if len(p.positions) <= limit:
            runs.append((p.positions, normals, p.faces, p.materials, uvs))
            continue
        start = 0
        while start < len(p.faces):
            # The longest run of triangles from `start` that touches at most `limit` vertices.
            lo, hi = start + 1, len(p.faces)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if len(np.unique(p.faces[start:mid])) <= limit:
                    lo = mid
                else:
                    hi = mid - 1
            f = p.faces[start:lo]
            used, inverse = np.unique(f, return_inverse=True)
            runs.append((p.positions[used], normals[used], inverse.reshape(-1, 3), p.materials[start:lo],
                         None if uvs is None else uvs[used]))
            start = lo
    out = []
    batch: list = []
    count = 0
    for run in runs + [None]:
        if run is None or (batch and count + len(run[0]) > limit):
            if batch:
                base = np.cumsum([0] + [len(r[0]) for r in batch[:-1]])
                pos = np.concatenate([r[0] for r in batch])
                nor = np.concatenate([r[1] for r in batch])
                faces = np.concatenate([r[2] + b for r, b in zip(batch, base)])
                mats = np.concatenate([r[3] for r in batch])
                order = np.argsort(mats, kind="stable")
                uvs = None
                if any(r[4] is not None for r in batch):
                    uvs = np.concatenate([r[4] if r[4] is not None else np.zeros((len(r[0]), 2), np.float32) for r in batch])
                out.append((pos, nor, faces[order], mats[order], uvs))
            batch, count = [], 0
        if run is not None:
            batch.append(run)
            count += len(run[0])
    return out


#: What a material keeps in the file, by version.
MATERIAL_FIELDS = {
    2: ("name", "kind", "colour", "alpha"),
    3: ("name", "kind", "colour", "alpha", "texture", "normalTexture", "mrTexture", "alphaMode", "alphaCutoff",
        "doubleSided", "roughness", "metallic", "uvSet"),
}
PICTURE_FIELDS = ("texture", "normalTexture", "mrTexture")


def _car_blob(car: CarV2, version: int = 2) -> tuple[bytes, list[dict], list[dict], list]:
    """
    A car's buffers, its levels as the header describes them, the materials
    their faces use, and (version 3) the pictures those materials name.
    """
    import numpy as np

    buf = bytearray()
    pictured = {
        i for i, m in enumerate(car.materials) if version >= 3 and any(f in m for f in PICTURE_FIELDS)
    }

    def put(raw: bytes, align: int = 2) -> int:
        while len(buf) % align:
            buf.append(0)
        at = len(buf)
        buf.extend(raw)
        return at

    lods = []
    for parts in car.lods:
        out_parts = []
        for name, role, wheel, pivot, pieces in parts:
            file_pieces = []
            for pos, nor, faces, mats, uvs in split_pieces(pieces):
                if faces.size and faces.max() > 0xFFFF:
                    raise UnsupportedForza(f"{car.key}: a piece's indices past 16 bits")
                mm = np.clip(np.rint(np.asarray(pos) * 1000.0), -32768, 32767).astype("<i2")
                vertex_at = put(mm.tobytes())
                normal_at = put(np.clip(np.rint(np.nan_to_num(nor) * 127), -127, 127).astype("i1").tobytes())
                face_at = put(np.asarray(faces, dtype="<u2").tobytes())
                change = np.flatnonzero(np.diff(mats)) + 1
                starts = np.r_[0, change]
                counts = np.diff(np.r_[starts, len(mats)])
                piece = {
                    "vertexAt": vertex_at, "vertices": int(len(pos)), "normalAt": normal_at,
                    "faceAt": face_at, "faces": int(len(faces)),
                    "groups": [[int(mats[s]), int(c)] for s, c in zip(starts, counts)],
                }
                if version >= 3:
                    textured = uvs is not None and any(int(mats[s]) in pictured for s in starts)
                    piece["uvAt"] = put(np.asarray(uvs, dtype="<f4").tobytes(), 4) if textured else -1
                    piece["uv2At"] = -1
                file_pieces.append(piece)
            part = {"name": name, "role": role, "pivot": [round(float(v), 4) for v in pivot], "pieces": file_pieces}
            if wheel is not None:
                part["wheel"] = wheel
            out_parts.append(part)
        lods.append({"parts": out_parts})
    # Only the materials some face uses, renumbered in their order.
    used = sorted({g[0] for lod in lods for part in lod["parts"] for piece in part["pieces"] for g in piece["groups"]})
    number = {old: new for new, old in enumerate(used)}
    for lod in lods:
        for part in lod["parts"]:
            for piece in part["pieces"]:
                piece["groups"] = [[number[m], c] for m, c in piece["groups"]]
    keep = MATERIAL_FIELDS[3 if version >= 3 else 2]
    materials = [{k: v for k, v in car.materials[i].items() if k in keep} for i in used]
    # Only the pictures a kept material names, renumbered in their order.
    images: list = []
    if version >= 3:
        at: dict[int, int] = {}
        for m in materials:
            for f in PICTURE_FIELDS:
                if f in m:
                    if m[f] not in at:
                        at[m[f]] = len(images)
                        images.append(car.images[m[f]])
                    m[f] = at[m[f]]
    else:
        for m in materials:
            for f in PICTURE_FIELDS:
                m.pop(f, None)
    return bytes(buf), lods, materials, images


def write_pack(cars: list[CarV2], path: str | Path, *, game: str = GAME, source: str = "", version: int = FORMAT_VERSION) -> int:
    """
    Write the file described above, version 3 (pictures) or 2 (without);
    returns its size in bytes.

    Version 3 puts every picture after the cars' data, each stored once however
    many cars name it (the tyres, a shared badge), and gives each car's
    `images` with `at` from the start of the file, outside any gzip, so a
    reader slices and decodes one directly.
    """
    import numpy as np
    import tempfile

    entries = []
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stored: dict = {}  # picture key -> (offset in the picture area, bytes, mime, width, height)
    with tempfile.TemporaryFile(dir=path.parent) as blobs, tempfile.TemporaryFile(dir=path.parent) as pictures:
        at = 0
        picture_at = 0
        for car in cars:
            raw, lods, materials, images = _car_blob(car, version)
            packed = gzip.compress(raw, 6)
            blobs.write(packed)
            refs = []
            for image in images:
                if image.key not in stored:
                    pad = -picture_at % 4
                    pictures.write(b"\x00" * pad)
                    picture_at += pad
                    pictures.write(image.data)
                    stored[image.key] = (picture_at, len(image.data), image.mime, image.width, image.height)
                    picture_at += len(image.data)
                refs.append(stored[image.key])
            body = np.concatenate([p.positions for _, role, _, _, pieces in car.lods[0] if role == "body" for p in pieces])
            ground = car.ground
            entries.append({
                "key": car.key, "ordinals": car.ordinals, "make": car.make, "model": car.model, "year": car.year,
                "height": round(float(body[:, 1].max()) - ground, 3),
                "length": round(float(np.ptp(body[:, 2])), 3),
                "wheels": [[round(float(v), 4) for v in w] for w in car.wheels],
                "lights": [[round(float(v), 4) for v in p] for p in car.lights],
                "wheelSize": car.wheel_size,
                "materials": materials,
                "lods": lods,
                "dataAt": at, "dataBytes": len(packed), "rawBytes": len(raw),
                **({"paint": car.paint, "_images": refs} if version >= 3 else {}),
            })
            at += len(packed)
        blob_bytes = at
        # The header says where each car is from the start of the file, so its own length is settled first.
        base = 0
        for _ in range(8):
            for e, rel in zip(entries, _relative(entries, base)):
                e["dataAt"] = rel
                if version >= 3:
                    pictures_start = base + blob_bytes + (-(base + blob_bytes) % 4)
                    e["images"] = [{"at": pictures_start + o, "bytes": n, "mime": mime, "width": w, "height": h}
                                   for o, n, mime, w, h in e["_images"]]
            header = json.dumps(
                {"format": "heat3d-cars", "version": version, "game": game, "source": source,
                 "cars": [{k: v for k, v in e.items() if k != "_images"} for e in entries]},
                separators=(",", ":"),
            ).encode("utf-8")
            start = 12 + len(header)
            start += -start % 4
            if start == base:
                break
            base = start
        blobs.seek(0)
        pictures.seek(0)
        with open(path, "wb") as out:
            out.write((MAGIC_V3 if version >= 3 else MAGIC_V2) + struct.pack("<I", len(header)) + header)
            out.write(b" " * (-(12 + len(header)) % 4))
            while chunk := blobs.read(1 << 20):
                out.write(chunk)
            if version >= 3:
                out.write(b"\x00" * (-out.tell() % 4))
                while chunk := pictures.read(1 << 20):
                    out.write(chunk)
    return path.stat().st_size


def _relative(entries: list[dict], base: int) -> list[int]:
    out = []
    at = base
    for e in entries:
        out.append(at)
        at += e["dataBytes"]
    return out


def cars_of_game(game: str | Path) -> list[Path]:
    """Every car archive of an installed game."""
    for folder in ("media/Cars", "media/cars"):
        base = Path(game) / folder
        if base.is_dir():
            return sorted(p for p in base.iterdir() if p.suffix.lower() == ".zip")
    return []
