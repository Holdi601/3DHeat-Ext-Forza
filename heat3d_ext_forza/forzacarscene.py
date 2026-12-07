"""
A Forza car as the game assembles it: the parts the car ships with, each at
every level of detail, placed where the car's scene puts them.

A car archive (`media/Cars/<KEY>.zip`) holds every part the car can be fitted
with - the stock bumper and its upgrades side by side - as `.modelbin` files
under `Scene/`, and three files that say how they go together:

- `Manifest.xml` lists, for each part slot (`PartEnum`: the car body, front and
  rear bumper, side skirts, rear wing ...), the models of each option
  (`PartId`), and the parts that never change (brakes, the wheel style). The
  car as it ships is the lowest `PartId` of each slot, plus the fixed parts.
- `<KEY>.carbin`, the car's scene, names every model again with a 4x4 matrix
  (row vectors, translation in the last row) and the skeleton bone it hangs
  from. The shared parts under `_library` (wheels, brake discs, calipers) are
  placed by that matrix - one wheel model, four times, the right-hand ones
  turned half round; the car's own parts sit at the identity.
- `Scene/<KEY>_skeleton.modelbin` is the skeleton (`Skel`): per bone a name, its
  parent and a 4x4 matrix relative to the parent. A part that moves - a door, a
  mirror, a wiper, the exhaust tips - is modelled about its bone, and each of
  its submeshes names that bone; placed by the bone's matrix it lands on the car.

Each model's `Mesh` chunks are its submeshes. A car part's record carries more
than a terrain tile's (a table of the vertices it uses sits in the middle), so
only the fields before that table are read, and they are checked the same way
`forzatech.read_submeshes` checks terrain: the material submeshes have to tile
the index buffer exactly. Offsets, bytes from the start of the record:

- 2: u16 material: the `Id` of a `MatI` chunk (`forzatech.material_order`),
  not its place in the file; 0xFFFF for a depth-only copy (the shadow caster),
  which is left out;
- 8: u16 the skeleton bone the submesh is modelled about;
- 10: u16 the levels of detail it belongs to, bit `n + 1` for level `n` (the
  finest also sets bit 0); levels 0 to 5;
- 34: u32 first index; 46: u32 triangle count.

The axes are the game's: x to the car's right, y up, z forward, metres.
"""

from __future__ import annotations

import re
import struct
import zipfile
from dataclasses import dataclass, field

from .forzatech import UnsupportedForza, _chunks_by_tag, material_names, material_order, material_paths, read_buffer, read_model, read_vertices

#: The levels of detail a car part has: bit `n + 1` of a submesh's mask is level n.
LEVELS = 6

MESH_BONE = 8
MESH_LOD_MASK = 10
MESH_FIRST_INDEX = 34
MESH_TRIANGLES = 46
NO_MATERIAL = 0xFFFF

MANIFEST = "manifest.xml"
MODEL = re.compile(r'<Model path="([^"]+)"', re.I)
PART = re.compile(r'<(Upgradeable|NonUpgradeable)Part PartEnum="(\w+)"(?: PartId="(\d+)")?\s*(/?)>', re.I)
CARBIN_PATH = re.compile(rb"game:[^\x00]{1,300}?\.modelbin", re.I)
#: Bones an animation poses (pedals, paddles, gauge needles, suspension links): their rest matrix is not
#: where the part is drawn, so what hangs on them is left out (small cockpit and running-gear details).
ANIMATED = re.compile(r"^(?:bone)?(?:brake|gas|clutch|paddle|shifter|fuel|oil|speed|tach|temp|needle|minute|hour|second|clock|pedal|piston|pushrod|steeringrod|throttle|gauge)|anchor|_ik|ik_", re.I)


@dataclass(frozen=True)
class CarSubmesh:
    material: int
    bone: int
    lods: int
    first: int
    triangles: int
    #: The box its vertices' shorts span (the record's last 32 bytes, as `forzatech.position_box`): a part
    #: modelled about two bones - a left and a right door - has one box for each.
    scale: tuple = (1.0, 1.0, 1.0)
    bias: tuple = (0.0, 0.0, 0.0)
    #: UV channel 0's box: offset and scale in u, offset and scale in v (`forzacarlook`).
    uv: tuple = (0.0, 1.0, 0.0, 1.0)

    def at_lod(self, level: int) -> bool:
        return bool(self.lods & (1 << (level + 1)))


def car_submeshes(model) -> list[CarSubmesh]:
    """A car part's material submeshes; [] when their index ranges do not tile the buffer (not this layout)."""
    by = _chunks_by_tag(model)
    if "Mesh" not in by or "IndB" not in by:
        return []
    total = read_buffer(model.raw(by["IndB"][0])).count
    order = material_order(model)
    out = []
    for chunk in by["Mesh"]:
        raw = model.raw(chunk)
        if len(raw) < MESH_TRIANGLES + 4:
            return []
        (material,) = struct.unpack_from("<H", raw, 2)
        if material == NO_MATERIAL:
            continue
        material = order.get(material, material)
        (bone,) = struct.unpack_from("<H", raw, MESH_BONE)
        (lods,) = struct.unpack_from("<H", raw, MESH_LOD_MASK)
        (first,) = struct.unpack_from("<I", raw, MESH_FIRST_INDEX)
        (triangles,) = struct.unpack_from("<I", raw, MESH_TRIANGLES)
        box = struct.unpack_from("<8f", raw, len(raw) - 32)
        uv = struct.unpack_from("<4f", raw, len(raw) - 112) if len(raw) >= MESH_TRIANGLES + 4 + 112 else (0.0, 1.0, 0.0, 1.0)
        out.append(CarSubmesh(material, bone, lods, first, triangles, tuple(box[:3]), tuple(box[4:7]), tuple(uv)))
    spans = sorted((s.first, s.first + 3 * s.triangles) for s in out)
    at = 0
    for start, end in spans:
        if start != at:
            return []
        at = end
    return out if at == total else []


def skeleton(model) -> tuple[list[str], list["np.ndarray"]]:
    """Bone names and each bone's matrix in the car's frame (its own times its parents')."""
    import numpy as np

    by = _chunks_by_tag(model)
    if "Skel" not in by:
        return [], []
    raw = model.raw(by["Skel"][0])
    (count,) = struct.unpack_from("<H", raw, 0)
    at = 2
    names: list[str] = []
    world: list[np.ndarray] = []
    for _ in range(count):
        (length,) = struct.unpack_from("<I", raw, at)
        if length > 256 or at + 4 + length + 6 + 64 > len(raw):
            raise UnsupportedForza("a skeleton this reader does not follow")
        at += 4
        names.append(raw[at : at + length].decode("utf-8", "replace"))
        at += length
        (parent,) = struct.unpack_from("<h", raw, at)
        at += 6
        local = np.array(struct.unpack_from("<16f", raw, at), dtype=np.float64).reshape(4, 4)
        at += 64
        world.append(local @ world[parent] if 0 <= parent < len(world) else local)
    return names, world


@dataclass(frozen=True)
class Placement:
    path: str
    matrix: "object"
    bone: str


def carbin_placements(data: bytes) -> list[Placement]:
    """Every model the car's scene names, with its matrix and bone, in the order it names them."""
    import numpy as np

    out = []
    for m in CARBIN_PATH.finditer(data):
        start, end = m.span()
        if start < 4 or struct.unpack_from("<I", data, start - 4)[0] != end - start or end + 64 + 6 > len(data):
            continue
        matrix = np.array(struct.unpack_from("<16f", data, end), dtype=np.float64).reshape(4, 4)
        if not np.all(np.isfinite(matrix)) or abs(matrix[3, 3] - 1) > 1e-3 or np.abs(matrix).max() > 100:
            continue
        tail = data[end + 64 : end + 64 + 80]
        bone = ""
        if len(tail) >= 6:
            (length,) = struct.unpack_from("<I", tail, 2)
            if 0 < length < 64 and 6 + length <= len(tail):
                bone = tail[6 : 6 + length].decode("utf-8", "replace")
        out.append(Placement(_norm(m.group(0).decode("utf-8", "replace")), matrix, bone))
    return out


def _norm(path: str) -> str:
    """A model path as the archive names it: from `scene/`, lower case, forward slashes."""
    p = path.replace("\\", "/").lower()
    i = p.find("/scene/")
    return p[i + 1 :] if i >= 0 else p


def stock_models(manifest: str) -> list[str]:
    """
    The models of the car as it ships: for each part slot, the option with the
    lowest PartId, and every part that never changes. Paths as `_norm` gives them.
    """
    slots: dict[str, tuple[int, list[str]]] = {}
    fixed: list[str] = []
    blocks = list(PART.finditer(manifest))
    for i, b in enumerate(blocks):
        end = blocks[i + 1].start() if i + 1 < len(blocks) else len(manifest)
        models = [] if b.group(4) else [_norm(p) for p in MODEL.findall(manifest[b.end() : end])]
        if b.group(1).lower() == "nonupgradeable":
            fixed += models
            continue
        part_id = int(b.group(3) or 0)
        kept = slots.get(b.group(2).lower())
        if kept is None or part_id < kept[0]:
            slots[b.group(2).lower()] = (part_id, models)
    out: list[str] = []
    for path in fixed + [p for _, models in slots.values() for p in models]:
        if path not in out:
            out.append(path)
    return out


# ------------------------------------------------------------------ materials

#: What a material is, from words in its name or path, first match wins.
KIND_WORDS = (
    ("blur", ("wheelblur", "blur_lip", "blur")),
    ("glass", ("glass", "window", "windscreen", "windshield", "headlightlens", "lens")),
    ("taillight", ("taillight", "tail_light", "brakelight", "tl_", "reverselight")),
    ("light", ("headlight", "bulb", "light", "lamp", "reflector", "emissive", "emitter")),
    ("tyre", ("rubber", "tire", "tyre", "sidewall")),
    ("rim", ("wheelpaint", "rim", "wheel", "aluminum", "alloy")),
    ("chrome", ("chrome", "mirror", "steel", "metal", "exhaust")),
    ("paint", ("carpaint", "paint", "livery", "body")),
    ("interior", ("leather", "fabric", "alcantara", "cloth", "seat", "dash", "gauge", "carpet", "interior")),
    ("trim", ("plastic", "blackframe", "blackhole", "undercarriage", "trim", "carbon", "grille", "black", "badge", "frame")),
)

#: Painted and powder-coated metal (a frame, a bumper, a skid plate): not shiny, and not the body's colour
#: either, so the plain grey of `other` rather than `chrome` for the "metal" in the name.
PLAIN_METAL = ("paintedmetal", "metalpainted", "painted_metal", "metal_painted", "metalpowder", "powdercoat")

#: The colour a kind is drawn in when nothing better is known (sRGB, 0-1). Paint takes the lap's colour.
KIND_COLOURS = {
    "paint": (0.8, 0.8, 0.8),
    "glass": (0.08, 0.1, 0.12),
    "light": (0.92, 0.92, 0.88),
    "taillight": (0.55, 0.05, 0.05),
    "tyre": (0.09, 0.09, 0.1),
    "rim": (0.62, 0.63, 0.66),
    "chrome": (0.72, 0.73, 0.76),
    "trim": (0.1, 0.1, 0.11),
    "interior": (0.16, 0.15, 0.15),
    "other": (0.35, 0.35, 0.37),
    "blur": (0.1, 0.1, 0.1),
}


def material_kind(name: str, path: str = "", part: str = "") -> str:
    """
    The kind of surface a material is: from its name, then its file, then the
    part it is on (`part` is the model's path in the archive). A lamp on a tail
    light is a tail light; anything but glass and paint in the cabin is interior.
    """
    kind = "other"
    if any(w in text for text in (name.lower(), path.lower()) for w in PLAIN_METAL):
        return "interior" if "/interior/" in part.lower() else "other"
    for text in (name.lower(), path.lower().replace("\\", "/").rsplit("/", 1)[-1], part.lower().rsplit("/", 1)[-1]):
        kind = next((k for k, words in KIND_WORDS if any(w in text for w in words)), "other")
        if kind != "other":
            break
    where = part.lower()
    if kind in ("light", "other", "trim") and ("taillight" in where or "secondarylights" in where):
        return "taillight"
    if "/interior/" in where and kind not in ("glass", "paint", "light"):
        return "interior"
    return kind


# ------------------------------------------------------------------ assembly


@dataclass
class Piece:
    """One model's triangles at one level, placed on the car."""

    positions: "object"  # (n, 3) float64, car metres
    normals: "object | None"
    faces: "object"  # (m, 3) int
    materials: "object"  # (m,) int: index into the car's material list
    source: str = ""
    uvs: "object | None" = None  # (n, 2) float32, glTF v (0 = top of the picture)


@dataclass
class Wheel:
    """One wheel as the car wears it: hub, size, and its pieces per level (rim and disc), placed."""

    hub: list  # x, y, z, metres
    radius: float
    width: float
    pieces: list  # per level: [Piece]


@dataclass
class CarScene:
    key: str
    materials: list[dict] = field(default_factory=list)
    #: Per level: the body pieces.
    body: list[list[Piece]] = field(default_factory=list)
    #: FL, FR, RL, RR; None where the scene places no wheel there.
    wheels: list = field(default_factory=list)
    #: The models the stock car names that were not read, with why.
    skipped: dict = field(default_factory=dict)
    #: The pictures the materials name (`forzacarlook.Encoded`), when read with a look.
    images: list = field(default_factory=list)
    #: The paint the car comes in, by its material's name ("" when not known).
    paint: str = ""


#: The viewer's wheel order and the bone suffix each has.
WHEEL_SLOTS = ("lf", "rf", "lr", "rr")
#: The radius a wheel model is built to (its rim's lip), and the share of the wheel's
#: outer radius the sidewall takes when the files give no tyre size.
WHEEL_MODEL_RADIUS = 0.14
SIDEWALL = 0.32
#: A rim lies this far outside its brake disc, metres.
DISC_CLEARANCE = 0.05


def _material_index(scene: CarScene, name: str, path: str, part: str, kind: str | None = None, look=None) -> int:
    kind = kind or material_kind(name, path, part)
    key = f"{name}|{kind}" if look is None else (name, kind, look.key)
    for i, m in enumerate(scene.materials):
        if m["_key"] == key:
            return i
    material = {"_key": key, "name": name or kind, "kind": kind, "colour": list(KIND_COLOURS[kind])}
    if look is not None:
        if look.kind:
            material["kind"] = look.kind
        if look.colour is not None:
            material["colour"] = [round(float(c), 4) for c in look.colour]
        if look.alpha is not None:
            material["alpha"] = round(float(look.alpha), 3)
        if look.alpha_mode != "OPAQUE":
            material["alphaMode"] = look.alpha_mode
        if look.cutoff is not None:
            material["alphaCutoff"] = look.cutoff
        for k, v in (("roughness", look.roughness), ("metallic", look.metallic)):
            if v is not None:
                material[k] = round(float(min(max(v, 0.0), 1.0)), 3)
        material["_look"] = look
    scene.materials.append(material)
    return len(scene.materials) - 1


def _place(points, matrix):
    import numpy as np

    return np.c_[points, np.ones(len(points))] @ matrix


def _rigid(matrix) -> bool:
    """A matrix that only turns and moves (what a resting part's bone is)."""
    import numpy as np

    r = matrix[:3, :3]
    return bool(np.allclose(r @ r.T, np.eye(3), atol=0.02))


def read_scene(archive, *, wheel_radius=None, box=None, tyres=None, look=None) -> CarScene | None:
    """
    The stock car of an archive, every level, or None for an archive with no car
    scene. `wheel_radius(hub)` gives a wheel's outer radius where it is known
    (the files carry no tyre size: see `_wheel`); `box` is the car's (low, high) corners, for `_drop_strays`.
    With `look` (a `forzacarlook.CarLook`), each material gets the game's colour,
    cut-out and shine, the pieces their UVs, and the scene the pictures they name.
    """
    import numpy as np
    from pathlib import Path

    archive = Path(archive)
    with zipfile.ZipFile(archive) as z:
        names = {n.lower(): n for n in z.namelist()}
        carbin = next((n for n in names if n.endswith(".carbin") and "/" not in n), None)
        if MANIFEST not in names or carbin is None:
            return None
        stock = stock_models(z.read(names[MANIFEST]).decode("utf-8", "replace"))
        placements = carbin_placements(z.read(names[carbin]))
        skel_name = next((n for n in names if n.endswith("_skeleton.modelbin")), None)
        bones, bone_world = skeleton(read_model("skeleton.modelbin", z.read(names[skel_name]))) if skel_name else ([], [])
        bone_at = {b: i for i, b in enumerate(bones)}
        scene = CarScene(key=archive.stem)
        files = None
        if look is not None:
            from .forzacarlook import car_files

            files = car_files(z, archive.stem, look)
            scene.paint = files.paint_name
        scene.body = [[] for _ in range(LEVELS)]
        wheel_model: list = [[] for _ in range(LEVELS)]  # (piece in the model's frame, x reach)
        wheel_places: dict[str, "np.ndarray"] = {}
        discs: dict[str, list] = {slot: [[] for _ in range(LEVELS)] for slot in WHEEL_SLOTS}
        by_path: dict[str, list[Placement]] = {}
        for p in placements:
            by_path.setdefault(p.path, []).append(p)
        for path in stock:
            entry = names.get(path)
            if entry is None:
                scene.skipped[path] = "not in the archive"
                continue
            try:
                model = read_model(path.rsplit("/", 1)[-1], z.read(entry))
                subs = car_submeshes(model)
                if not subs:
                    scene.skipped[path] = "no submesh table this reader follows"
                    continue
                verts = read_vertices(model)
            except UnsupportedForza as e:
                scene.skipped[path] = str(e)
                continue
            by = _chunks_by_tag(model)
            _own_boxes(model, verts, subs, by)
            ib = read_buffer(model.raw(by["IndB"][0]))
            dtype = "<u4" if ib.stride == 4 else "<u2"
            faces_all = np.frombuffer(ib.data, dtype=dtype)[: ib.count].reshape(-1, 3).astype(np.int64)
            if faces_all.size and faces_all.max() >= len(verts.positions):
                scene.skipped[path] = "indices past the vertices"
                continue
            mnames = material_names(model)
            mpaths = material_paths(model)
            mchunks = [c for c in model.chunks if c.tag == "MatI"]
            part = path.rsplit("/", 1)[-1]
            mat_of = {}
            for s in subs:
                if s.material not in mat_of:
                    nm = mnames[s.material] if s.material < len(mnames) else ""
                    mp = mpaths[s.material] if s.material < len(mpaths) else ""
                    seen = None
                    if look is not None and s.material < len(mchunks):
                        seen = look.look(model.raw(mchunks[s.material]), files, material_kind(nm.rsplit("/", 1)[-1], mp, path))
                    mat_of[s.material] = _material_index(scene, nm.rsplit("/", 1)[-1], mp, path, look=seen)
            kinds = {m: scene.materials[i]["kind"] for m, i in mat_of.items()}
            uvs = _model_uvs(verts, subs, faces_all) if look is not None else None

            if "/wheels/" in path:
                # One wheel model, placed four times: kept in its own frame and sized in `_wheel`.
                for place in by_path.get(path, []):
                    slot = _wheel_slot(place.bone)
                    if slot and slot not in wheel_places:
                        wheel_places[slot] = place.matrix
                for level in range(LEVELS):
                    solid = [s for s in subs if s.at_lod(level) and kinds[s.material] not in ("blur", "tyre")]
                    if not solid:
                        # The far levels have only the disc the game shows for a spinning wheel: there it
                        # is the wheel, drawn as its rim.
                        solid = [s for s in subs if s.at_lod(level) and kinds[s.material] == "blur"]
                    for s in solid:
                        f = faces_all[s.first // 3 : s.first // 3 + s.triangles]
                        material = mat_of[s.material]
                        if kinds[s.material] == "blur":
                            material = _material_index(scene, scene.materials[material]["name"], "", path, kind="rim")
                        piece = _piece(verts, [(f, material)], np.eye(4), uvs)
                        piece.source = part
                        wheel_model[level].append(piece)
                continue

            places = by_path.get(path) or [Placement(path, np.eye(4), "")]
            if "/_library/" not in path:
                places = places[:1]
            for place in places:
                matrix_of_place = place.matrix
                # A shared part hung on a bone at no offset of its own (a control arm) sits where the bone is.
                if np.allclose(place.matrix, np.eye(4)) and place.bone in bone_at and bone_at[place.bone] > 1:
                    matrix_of_place = bone_world[bone_at[place.bone]]
                slot = _wheel_slot(place.bone)
                for level in range(LEVELS):
                    chosen = [s for s in subs if s.at_lod(level) and kinds[s.material] != "blur"]
                    if not chosen:
                        continue
                    groups: dict[int, list] = {}
                    for s in chosen:
                        f = faces_all[s.first // 3 : s.first // 3 + s.triangles]
                        groups.setdefault(s.bone, []).append((f, mat_of[s.material]))
                    moving = [b for b in groups if b > 1]
                    for b, items in groups.items():
                        bone = bone_world[b] if 0 < b < len(bone_world) else np.eye(4)
                        if b > 1 and (not _rigid(bone) or ANIMATED.search(bones[b] if b < len(bones) else "")):
                            continue  # a gauge needle, a pedal, a pushrod: posed by an animation the files do not hold
                        piece = _piece(verts, items, bone @ matrix_of_place, uvs)
                        piece.source = f"{part}@{bones[b] if b < len(bones) else b}"
                        if b <= 1 and moving and _at_origin(piece):
                            # Modelled about a moving part's bone but marked as the car's: it is that bone's (the
                            # one bone there is, or the one on the part's own side), else it is left out.
                            owner = _owner(part, sorted(set(moving)), bones)
                            if owner is None or not _rigid(bone_world[owner]):
                                continue
                            piece = _piece(verts, items, bone_world[owner] @ matrix_of_place, uvs)
                            piece.source = f"{part}@{bones[owner]}"
                        if "/rotors/" in path and slot is not None:
                            discs[slot][level].append(piece)
                        else:
                            scene.body[level].append(piece)
    _drop_strays(scene, box)
    radius_of = wheel_radius or (lambda hub: None)
    sizes = {slot: _disc(wheel_places[slot], discs[slot][0]) for slot in WHEEL_SLOTS if slot in wheel_places}
    scene.wheels = []
    for slot in WHEEL_SLOTS:
        if slot not in wheel_places:
            scene.wheels.append(None)
            continue
        # Both wheels of an axle are the same size: their measures are averaged.
        axle = [sizes[s] for s in WHEEL_SLOTS if s[1] == slot[1] and s in sizes and sizes[s][0] > 0]
        disc_r = float(np.mean([a[0] for a in axle])) if axle else 0.0
        offset = float(np.mean([a[1] for a in axle])) if axle else 0.0
        measured = tyres.of(slot[1] == "f") if tyres is not None else None
        scene.wheels.append(_wheel(scene, wheel_model, wheel_places[slot], discs[slot], radius_of, disc_r, offset, measured,
                                   textured=look is not None))
    if not any(scene.body):
        return None
    if look is not None:
        with zipfile.ZipFile(archive) as z:
            from .forzacarlook import car_files

            _pictures(scene, look, car_files(z, archive.stem, look))
    for m in scene.materials:
        m.pop("_key", None)
        m.pop("_look", None)
    return scene


def _model_uvs(verts, subs: list[CarSubmesh], faces_all):
    """
    Every vertex's channel-0 UV in its submesh's box, or None when the model has
    none. A vertex no submesh uses stays at 0, 0.
    """
    import numpy as np

    raw = verts.uvs.get(0) if getattr(verts, "uvs", None) else None
    if raw is None:
        return None
    out = np.zeros((len(raw), 2), dtype=np.float32)
    clean = np.nan_to_num(raw)
    for s in subs:
        used = np.unique(faces_all[s.first // 3 : s.first // 3 + s.triangles])
        used = used[used < len(out)]
        ou, su, ov, sv = s.uv
        out[used, 0] = clean[used, 0] * su + ou
        out[used, 1] = clean[used, 1] * sv + ov
    return out


def _pictures(scene: CarScene, look, files) -> None:
    """
    The pictures of the materials some face uses, encoded once each; a picture
    whose triangles reach outside it (a grain that repeats across the part) is
    left out and its material drawn in its colour.
    """
    import numpy as np

    used = {}
    for level in scene.body + [w.pieces[k] for w in scene.wheels if w is not None for k in range(LEVELS)]:
        for p in level:
            if p.uvs is None:
                continue
            for m in np.unique(p.materials):
                faces = p.faces[p.materials == m]
                uv = p.uvs[faces.reshape(-1)]
                lo, hi = uv.min(axis=0), uv.max(axis=0)
                if m in used:
                    lo, hi = np.minimum(lo, used[m][0]), np.maximum(hi, used[m][1])
                used[int(m)] = (lo, hi)
    made: dict = {}
    for i, material in enumerate(scene.materials):
        seen = material.get("_look")
        if seen is None or i not in used:
            continue
        lo, hi = used[i]
        inside = bool((lo >= -0.05).all() and (hi <= 1.05).all())
        for field_name, picture in (("texture", seen.base), ("normalTexture", seen.normal), ("mrTexture", seen.mr)):
            if picture is None or (picture.role != "tyre" and not inside):
                continue
            if field_name != "texture" and "texture" not in material:
                continue
            if picture not in made:
                encoded = look.encode(picture, files)
                made[picture] = None if encoded is None else len(scene.images)
                if encoded is not None:
                    scene.images.append(encoded)
            if made[picture] is not None:
                material[field_name] = made[picture]
        if "texture" not in material and material.get("alphaMode") == "MASK":
            # The cut-out was in the picture: without it the material is drawn whole.
            material.pop("alphaMode", None)
            material.pop("alphaCutoff", None)


def _own_boxes(model, verts, subs: list[CarSubmesh], by) -> None:
    """
    Puts each submesh's vertices in its own box: `read_vertices` decodes every
    vertex in the first record's, which is right for a part on one bone and
    off by centimetres for the second door of a pair.
    """
    import numpy as np

    from .forzatech import position_box

    scale0, bias0 = position_box(model.raw(by["Mesh"][0]))
    if not (np.abs(scale0) > 1e-9).all():
        return
    ib = read_buffer(model.raw(by["IndB"][0]))
    dtype = "<u4" if ib.stride == 4 else "<u2"
    indices = np.frombuffer(ib.data, dtype=dtype)[: ib.count]
    original = verts.positions.copy()
    for s in subs:
        scale, bias = np.asarray(s.scale, dtype=np.float64), np.asarray(s.bias, dtype=np.float64)
        if np.allclose(scale, scale0) and np.allclose(bias, bias0):
            continue
        if not (np.isfinite(scale).all() and np.isfinite(bias).all() and (np.abs(scale) < 100).all()):
            continue
        used = np.unique(indices[s.first : s.first + 3 * s.triangles])
        used = used[used < len(original)]
        verts.positions[used] = (original[used] - bias0) / scale0 * scale + bias


def _at_origin(piece: Piece) -> bool:
    """Whether a piece lies about the car's origin, as a part modelled about its own bone does."""
    import numpy as np

    lo, hi = piece.positions.min(axis=0), piece.positions.max(axis=0)
    return bool(np.linalg.norm((lo + hi) / 2) < 0.8 and np.linalg.norm(hi - lo) < 1.6)


def _owner(part: str, moving: list[int], bones: list[str]) -> int | None:
    if len(moving) == 1:
        return moving[0]
    side = re.search(r"(lf|rf|lr|rr)(?:_|\.|$)", part.lower())
    if side:
        mine = [b for b in moving if bones[b].lower().endswith(side.group(1)) or side.group(1) in bones[b].lower()]
        if len(mine) == 1:
            return mine[0]
    return None


def _drop_strays(scene: CarScene, box=None) -> None:
    """
    Pieces outside the car (posed by an animation the files do not hold: a pushrod, a pedal) are left out. The
    car's box is the game's own stand-in's (`ProxyLOD`) when given, else that of the pieces on the car's root.
    """
    import numpy as np

    if box is None:
        fixed = [p for level in scene.body for p in level if p.source.endswith("@root") or p.source.endswith("@<root>")]
        if not fixed:
            return
        box = (np.min([p.positions.min(axis=0) for p in fixed], axis=0), np.max([p.positions.max(axis=0) for p in fixed], axis=0))
    lo = np.asarray(box[0]) - 0.12
    hi = np.asarray(box[1]) + 0.12
    # A part at a coarser level stays about where it is at the finest: one that moved was posed by a bone
    # the coarse record names differently.
    finest: dict[str, tuple] = {}
    for p in scene.body[0]:
        part = p.source.split("@")[0]
        a, b = p.positions.min(axis=0), p.positions.max(axis=0)
        finest[part] = (np.minimum(finest[part][0], a), np.maximum(finest[part][1], b)) if part in finest else (a, b)
    for level in scene.body[1:]:
        level[:] = [
            p for p in level
            if (part := p.source.split("@")[0]) not in finest
            or ((p.positions.min(axis=0) >= finest[part][0] - 0.15).all() and (p.positions.max(axis=0) <= finest[part][1] + 0.15).all())
        ]
    for level in scene.body:
        level[:] = [p for p in level if (p.positions.min(axis=0) >= lo).all() and (p.positions.max(axis=0) <= hi).all()]


def _disc(place, pieces: list) -> tuple[float, float]:
    """A brake disc's radius and how far its centre lies in from the rim's face; 0, 0 without one."""
    import numpy as np

    if not pieces:
        return 0.0, 0.0
    face = place[3, :3]
    inward = place[0, :3] / (np.linalg.norm(place[0, :3]) or 1.0)
    pts = np.concatenate([p.positions for p in pieces])
    centre = (pts.max(axis=0) + pts.min(axis=0)) / 2
    return float(max(np.ptp(pts[:, 1]), np.ptp(pts[:, 2])) / 2), float(abs(np.dot(centre - face, inward)))


def _wheel(scene: CarScene, model: list, place, discs: list, radius_of, disc_r: float, offset: float,
           measured: float | None = None, textured: bool = False) -> Wheel:
    """
    One wheel: the game's rim, sized, and a tyre round it.

    The wheel model is built to one size - the rim's lip at 0.14 from its axle,
    the rim's face at x = 0 and its barrel stretched over x 0 to 1 - and the
    game sizes it from the car's tyre data, which is not among these files. So
    the size is taken from what is: the rim clears the brake disc by
    `DISC_CLEARANCE`, the tyre is as wide as twice the disc's centre lies in
    from the rim's face (the disc sits mid-wheel), and its outer radius is the
    one `radius_of` measures (the arch over it), at most a deep sidewall more
    than the rim's, else the rim's plus a sidewall. A `measured` radius (from
    the laps driven in the car) is the tyre's outer radius as it is, the rim
    kept inside it. The scene puts the rim's
    face where the carbin places the model; the tyre is the game's shape for
    one, rebuilt at this size: a rounded band of 48 steps at the finest level.
    """
    import numpy as np

    face = place[3, :3]
    inward = place[0, :3] / (np.linalg.norm(place[0, :3]) or 1.0)
    rim_r = disc_r + DISC_CLEARANCE if disc_r > 0.05 else None
    if measured:
        outer = float(measured)
        if rim_r is None or rim_r > outer - 0.04:
            rim_r = outer * (1 - SIDEWALL)
    else:
        outer = radius_of(face.copy())
        if rim_r is None:
            rim_r = (outer or 0.33) * (1 - SIDEWALL)
        if outer is None or outer < rim_r + 0.04:
            outer = rim_r / (1 - SIDEWALL)
        outer = min(outer, rim_r + 0.13 + max(0.0, rim_r - 0.25))
    tyre_width = float(np.clip(2 * offset + 0.04, 0.12, 0.42)) if offset > 0.03 else float(np.clip(0.7 * outer, 0.12, 0.42))
    rim_width = tyre_width / 1.12
    hub = face + inward * rim_width / 2
    k = rim_r / WHEEL_MODEL_RADIUS
    tyre = _material_index(scene, "tyre", "", "tyre", look=_tyre_look() if textured else None)
    pieces = []
    for level in range(LEVELS):
        out = []
        for p in model[level]:
            q = p.positions.copy()
            barrel = q[:, 0].max() > 0.5
            q[:, 0] *= rim_width if barrel else k
            q[:, 1:] *= k
            normals = None
            if p.normals is not None:
                normals = p.normals.copy()
                normals[:, 0] /= rim_width if barrel else k
                normals[:, 1:] /= k
                normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
                normals = normals @ place[:3, :3]
            out.append(Piece(_place(q, place)[:, :3], normals, p.faces, p.materials, p.source, p.uvs))
        if model[level] or level == 0:
            steps = (48, 40, 32, 24, 16, 12)[level]
            out.append(_tyre(hub, inward, outer, rim_r, tyre_width, steps, tyre, uvs=textured))
        out += discs[level]
        pieces.append(out)
    return Wheel(hub=[float(v) for v in hub], radius=float(outer), width=tyre_width, pieces=pieces)


def _tyre_look():
    from .forzacarlook import Look, Picture

    return Look(colour=KIND_COLOURS["tyre"], roughness=0.9, metallic=0.0, base=Picture("tyre", largest=1024))


def _tyre(hub, inward, outer: float, inner: float, width: float, steps: int, material: int, *, uvs: bool = False) -> Piece:
    """
    A tyre: a band round the axle, its shoulders rounded, open at the rim.
    With `uvs`, laid onto `CarLook.tyre_atlas`: tread and shoulders over the
    top half, each sidewall over the bottom half (outer edge up), once round.
    """
    if uvs:
        return _tyre_mapped(hub, inward, outer, inner, width, steps, material)
    import numpy as np

    # The cross-section from the outer bead round the tread to the inner bead: (along the axle, from it).
    shoulder = min(0.35 * (outer - inner), 0.3 * width)
    half = width / 2
    profile = [(-half * 0.92, inner)]
    for a in np.linspace(np.pi, np.pi / 2, 5):
        profile.append((-half + shoulder + shoulder * np.cos(a), outer - shoulder + shoulder * np.sin(a)))
    for a in np.linspace(np.pi / 2, 0, 5):
        profile.append((half - shoulder + shoulder * np.cos(a), outer - shoulder + shoulder * np.sin(a)))
    profile.append((half * 0.92, inner))
    prof = np.array(profile)
    axis = np.asarray(inward, dtype=np.float64)
    up = np.array([0.0, 1.0, 0.0])
    fwd = np.cross(axis, up)
    fwd /= np.linalg.norm(fwd) or 1.0
    angles = np.linspace(0, 2 * np.pi, steps, endpoint=False)
    ring = np.cos(angles)[:, None] * up + np.sin(angles)[:, None] * fwd
    pts = hub + prof[None, :, 0, None] * axis + prof[None, :, 1, None] * ring[:, None, :]
    pos = pts.reshape(-1, 3)
    n = len(prof)
    faces = []
    for i in range(steps):
        j = (i + 1) % steps
        for k in range(n - 1):
            a, b, c, d = i * n + k, j * n + k, j * n + k + 1, i * n + k + 1
            faces += [(a, b, c), (a, c, d)]
    return Piece(pos, None, np.array(faces, dtype=np.int64), np.full(len(faces), material, dtype=np.int32), "tyre")


def _wheel_slot(bone: str) -> str | None:
    b = bone.lower()
    for slot in WHEEL_SLOTS:
        if b.endswith(slot) and ("spindle" in b or "hub" in b or "wheel" in b):
            return slot
    return None


def _piece(verts, items, matrix, uvs=None) -> Piece:
    import numpy as np

    faces = np.concatenate([f for f, _ in items])
    mats = np.concatenate([np.full(len(f), m, dtype=np.int32) for f, m in items])
    used, inverse = np.unique(faces, return_inverse=True)
    pos = _place(verts.positions[used].astype(np.float64), matrix)[:, :3]
    normals = None
    if verts.normals is not None:
        n = np.asarray(verts.normals[used], dtype=np.float64) @ matrix[:3, :3]
        length = np.linalg.norm(n, axis=1, keepdims=True)
        normals = np.where(length > 1e-9, n / np.maximum(length, 1e-9), 0.0)
        normals = np.nan_to_num(normals)
    faces = inverse.reshape(-1, 3)
    if np.linalg.det(matrix[:3, :3]) < 0:
        faces = faces[:, ::-1]
    return Piece(pos, normals, faces, mats, uvs=None if uvs is None else uvs[used])


def _tyre_mapped(hub, inward, outer: float, inner: float, width: float, steps: int, material: int) -> Piece:
    """`_tyre` with UVs: the same profile, its sidewalls and its tread as bands of their own, a seam column doubled."""
    import numpy as np

    shoulder = min(0.35 * (outer - inner), 0.3 * width)
    half = width / 2
    arc_a = [(-half + shoulder + shoulder * np.cos(a), outer - shoulder + shoulder * np.sin(a)) for a in np.linspace(np.pi, np.pi / 2, 5)]
    arc_b = [(half - shoulder + shoulder * np.cos(a), outer - shoulder + shoulder * np.sin(a)) for a in np.linspace(np.pi / 2, 0, 5)]
    tread = np.array(arc_a + arc_b)
    length = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(tread, axis=0), axis=1))]
    bands = [
        (np.array([(-half * 0.92, inner), arc_a[0]]), np.array([0.98, 0.52])),  # outer sidewall: bead low, rim of the tread high
        (tread, 0.03 + 0.44 * length / max(length[-1], 1e-9)),
        (np.array([arc_b[-1], (half * 0.92, inner)]), np.array([0.52, 0.98])),
    ]
    axis = np.asarray(inward, dtype=np.float64)
    up = np.array([0.0, 1.0, 0.0])
    fwd = np.cross(axis, up)
    fwd /= np.linalg.norm(fwd) or 1.0
    angles = np.linspace(0, 2 * np.pi, steps + 1)
    ring = np.cos(angles)[:, None] * up + np.sin(angles)[:, None] * fwd
    positions, uvs, faces = [], [], []
    base = 0
    for prof, v in bands:
        n = len(prof)
        pts = hub + prof[None, :, 0, None] * axis + prof[None, :, 1, None] * ring[:, None, :]
        positions.append(pts.reshape(-1, 3))
        u = np.repeat(angles / (2 * np.pi), n)
        uvs.append(np.c_[u, np.tile(v, steps + 1)])
        for i in range(steps):
            for k in range(n - 1):
                a, b = base + i * n + k, base + (i + 1) * n + k
                faces += [(a, b, b + 1), (a, b + 1, a + 1)]
        base += (steps + 1) * n
    faces = np.array(faces, dtype=np.int64)
    return Piece(np.concatenate(positions), None, faces, np.full(len(faces), material, dtype=np.int32), "tyre",
                 np.concatenate(uvs).astype(np.float32))
