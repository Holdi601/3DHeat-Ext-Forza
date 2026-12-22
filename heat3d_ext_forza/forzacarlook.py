"""
How a Forza car's surfaces look: the colour, cut-out, shine and pictures each
material gives its triangles, for the car file's version 3.

Where it comes from
-------------------
A part's `MatI` chunk is itself a small chunk container: `MATI` names the
material it starts from (a `.materialbin` in `media/Cars/_library/Materials.zip`,
or in the car's own archive under `materials/`), and `MTPR` lists what this use
of it changes. The `.materialbin` has an `MTPR` of its own (its defaults) and a
`MATL` naming its shader. So a material is its file's properties with the
instance's laid over them.

`MTPR` is a count, then per property `03 04`, a u32 that names it (a hash: the
names are not in the files), `00`, or `01` and four bytes more, a type byte, a
16-byte id, and the value: types 0, 1 and 12 are four floats, 2 one float, 3
and 4 an integer, 11 two floats, 6 a texture path (a 7-bit length, the path,
then four bytes). A type not listed stops the reading there; what was read
before is kept.

What the properties mean was read off materials whose look is not in doubt,
across the shaders the car parts use:

- `85E937A9`: the colour texture (`..._basecoloralpha`) of the standard car
  shader and its emissive, fabric, label and badge kin; `98265A4C` a livery
  sticker's; `8B177D88` the coarse interior's.
- `F9E8078D`: its normal map; `8D9C56EF` its `rmao` map (R roughness, G
  metal, B ambient occlusion: chrome reads 0, 255, 255, plastic 129, 0, 255);
  `698CA64F` a one-channel cut-out (a badge's outline).
- `53A946B6` (standard shaders), `1F0BBA20` (livery and reflectors), `B0338A61`
  (carbon), `1925D9BF` (glass): a linear colour the texture is multiplied by.
  Black trim is a light grey 32-pixel texture times 0.007.
- Paint (`car_automotive_paint`, all linear): `C0CB2820` the base coat,
  `38B56360` the metallic flake's colour, `604BA06B` how much flake there is
  (0 for a solid paint, 0.9 for a silver). The colour written is the base coat
  mixed that far towards the flake: a solid yellow's flake is pink, a black's
  beige, and only the mix reads as the paint's name.
- `19A7D8F1`, `4A3D8375`: how many times a detail texture repeats across the
  part (2 for grained plastic, 32 for carbon weave).

The factory paint
-----------------
Every body panel names `CarPaint_Default/carPaint.materialbin`, a dark
placeholder the player's colour replaces. A car's `ManufacturerColors.bin` lists
the colours it is sold in, each a `CarPaint_Calibrated` material whose
`38B56360` is the colour; the first is the one it comes in. A race car with a
livery has `materials/carcolors/<car>_base_livery.materialbin` instead, the
colour under its stickers.

The file starts with how many colour choices it has, how many materials each
choice sets, and the names of the paint regions (`Body`, `Hood`, `Mirror`, ...);
the paths follow choice by choice. Where a choice sets more than one material,
the second is the second colour: `CarPaint_Default/carPaint_secondary` parts
(a stripe or a script along the doors, outlined by a `698CA64F` cut-out) take
it.

Which pictures go in the file
-----------------------------
Most car surfaces are a flat colour with a fine repeating grain (plastic,
leather, metal): those keep the colour alone. A picture is written where it is
the look - a livery's stickers, badges and labels, the coarse interior, the
tyres' tread and lettering - when its triangles lie inside the picture (it does
not repeat across the part). Its normal map and roughness/metal map go with it
when they are more than flat.

The UVs are channel 0, which each submesh stores as unsigned shorts in its own
box: the four floats 112 bytes from the end of its `Mesh` record are offset
and scale in u, then offset and scale in v (`u * scale + offset`), v already
running down the picture. Checked on a rally car's livery, whose sticker
outlines land on the logos they carry.
"""

from __future__ import annotations

import io
import re
import struct
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .forzatech import UnsupportedForza, read_model
from .forzatexture import resize_bands

# ------------------------------------------------------------------ properties

COLOUR_TEXTURE = 0x85E937A9
LIVERY_TEXTURE = 0x98265A4C
INTERIOR_TEXTURE = 0x8B177D88
NORMAL_TEXTURE = 0xF9E8078D
RMAO_TEXTURE = 0x8D9C56EF
CUTOUT_TEXTURE = 0x698CA64F
PAINT_COLOUR = 0x38B56360  # the flake colour; see paint_colour
PAINT_BASE = 0xC0CB2820
PAINT_FLAKE = 0x604BA06B
GLASS_SHADERS = ("car_glass", "car_window", "car_glass_detailed", "car_lens")
TINTS = (0x53A946B6, 0x1F0BBA20, 0xB0338A61, 0x1925D9BF)
REPEAT_U, REPEAT_V = 0x19A7D8F1, 0x4A3D8375

_SIZES = {0: 16, 1: 16, 12: 16, 2: 4, 3: 4, 4: 4, 11: 8}
_PATH = re.compile(rb"Game:[^\x00]{1,300}?\.(?:materialbin|shaderbin)", re.I)


def read_properties(raw: bytes) -> dict[int, tuple[int, object]]:
    """An `MTPR` chunk's properties: hash -> (type, value). Stops at a type it does not know."""
    out: dict[int, tuple[int, object]] = {}
    if not raw:
        return out
    count, at = raw[0], 1
    for _ in range(count):
        if raw[at : at + 2] != b"\x03\x04" or at + 7 > len(raw):
            break
        (name,) = struct.unpack_from("<I", raw, at + 2)
        at += 6
        if raw[at] == 1:
            at += 5
        elif raw[at] == 0:
            at += 1
        else:
            break
        kind = raw[at]
        at += 17
        if kind == 6:
            length, shift = 0, 0
            while at < len(raw):
                byte = raw[at]
                at += 1
                length |= (byte & 0x7F) << shift
                shift += 7
                if not byte & 0x80:
                    break
            out[name] = (6, raw[at : at + length].decode("utf-8", "replace"))
            at += length + 4
        elif kind in _SIZES:
            size = _SIZES[kind]
            if at + size > len(raw):
                break
            if kind in (3, 4):
                value: object = struct.unpack_from("<i", raw, at)[0]
            else:
                value = struct.unpack_from(f"<{size // 4}f", raw, at)
                value = value[0] if size == 4 else value
            out[name] = (kind, value)
            at += size
        else:
            break
    return out


def paint_colour(props: dict) -> tuple | None:
    """A paint material's colour, linear rgb: the base coat mixed towards the flake by the flake amount."""
    flake = props.get(PAINT_COLOUR)
    if not flake or flake[0] not in (0, 1):
        return None
    base, amount = props.get(PAINT_BASE), props.get(PAINT_FLAKE)
    if not base or base[0] not in (0, 1) or not amount or amount[0] != 2:
        return tuple(float(c) for c in flake[1][:3])
    w = min(max(float(amount[1]), 0.0), 1.0)
    return tuple(float(b + (f - b) * w) for b, f in zip(base[1][:3], flake[1][:3]))


def _chunks(data: bytes) -> dict[str, bytes]:
    try:
        model = read_model("material", data)
    except UnsupportedForza:
        return {}
    return {c.tag: model.raw(c) for c in model.chunks}


def _norm(path: str) -> str:
    return path.replace("\\", "/").lower()


# ------------------------------------------------------------------ colour


def to_linear(srgb):
    import numpy as np

    c = np.clip(np.asarray(srgb, dtype=np.float64), 0.0, 1.0)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def to_srgb(linear):
    import numpy as np

    c = np.clip(np.asarray(linear, dtype=np.float64), 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


# ------------------------------------------------------------------ the look


@dataclass(frozen=True)
class Picture:
    """An image to write: what it is made of, so the same one is made once."""

    role: str  # "base", "normal", "mr", "tyre"
    texture: str = ""  # the game path of the main texture
    cutout: str = ""  # a separate one-channel cut-out, for "base"
    tint: tuple = ()  # linear rgb the base is multiplied by
    largest: int = 512
    alpha: str = ""  # "", "own" (the texture's alpha), "cutout", "shape" (tint colour, outlined by the texture)


@dataclass
class Look:
    kind: str | None = None  # overrides the kind found from the names
    colour: tuple | None = None  # sRGB 0-1
    alpha: float | None = None  # opacity, for BLEND
    alpha_mode: str = "OPAQUE"
    cutoff: float | None = None
    double_sided: bool = False
    roughness: float | None = None
    metallic: float | None = None
    base: Picture | None = None
    normal: Picture | None = None
    mr: Picture | None = None
    #: The base picture repeats across its part (a detail grain): drawn as its colour alone.
    repeats: bool = False

    @property
    def key(self) -> tuple:
        return (self.kind, self.colour, self.alpha, self.alpha_mode, self.base, self.normal, self.mr)


@dataclass
class Encoded:
    """One image as the file stores it."""

    key: object
    data: bytes
    mime: str
    width: int
    height: int


class CarLook:
    """
    The game's shared car materials and textures (`media/Cars/_library`), opened
    once and kept: a run reads hundreds of cars that share them.
    """

    def __init__(self, library: str | Path | None):
        self.library = Path(library) if library else None
        self._zips: dict[str, tuple[zipfile.ZipFile, dict[str, str]] | None] = {}
        self._materials: dict[str, tuple[str, dict]] = {}
        self._means: dict[str, object] = {}
        self._encoded: dict[object, Encoded] = {}
        self.failed: list[str] = []

    @classmethod
    def for_archive(cls, archive: str | Path) -> "CarLook":
        """The look of the install a car archive belongs to (one per install, kept for the run)."""
        library = Path(archive).parent / "_library"
        key = str(library).lower()
        if key not in _LOOKS:
            _LOOKS[key] = cls(library if library.is_dir() else None)
        return _LOOKS[key]

    # -------------------------------------------------------------- files

    def _zip(self, name: str):
        if name not in self._zips:
            path = self.library / name if self.library else None
            if path is not None and path.is_file():
                z = zipfile.ZipFile(path)
                self._zips[name] = (z, {n.lower(): n for n in z.namelist()})
            else:
                self._zips[name] = None
        return self._zips[name]

    def read(self, path: str, car: "CarFiles | None") -> bytes | None:
        """A game path's bytes, from the shared library or the car's own archive; None when not there."""
        p = _norm(path)
        for folder, archive in (("_library/textures/", "Textures.zip"), ("_library/materials/", "Materials.zip")):
            i = p.find(folder)
            if i >= 0:
                found = self._zip(archive)
                if found is None:
                    return None
                z, names = found
                name = names.get(p[i + len(folder) :])
                return z.read(name) if name else None
        if car is not None:
            return car.read(p)
        return None

    def material(self, path: str, car: "CarFiles | None") -> tuple[str, dict]:
        """A `.materialbin`'s shader (its file name) and its properties; ("", {}) when not found."""
        p = _norm(path)
        shared = "/_library/" in p
        if shared and p in self._materials:
            return self._materials[p]
        data = self.read(path, car)
        found = ("", {})
        if data is not None:
            chunks = _chunks(data)
            shader = _PATH.search(chunks.get("MATL", b""))
            name = _norm(shader.group(0).decode("utf-8", "replace")).rsplit("/", 1)[-1] if shader else ""
            found = (name.removesuffix(".shaderbin"), read_properties(chunks.get("MTPR", b"")))
        if shared:
            self._materials[p] = found
        return found

    def texture(self, path: str, car: "CarFiles | None", largest: int):
        """A texture decoded at the first level no larger than `largest`; None when missing or unreadable."""
        from .forzatexture import read_texture

        data = self.read(path, car)
        if data is None:
            return None
        try:
            return read_texture(data, largest=largest)
        except Exception as error:  # an unidentified format, a truncated file: the colour stands in
            self.failed.append(f"{path.rsplit(chr(92), 1)[-1]}: {error}")
            return None

    def mean(self, path: str, car: "CarFiles | None"):
        """A texture's average colour (linear rgb) and how much it varies (0-255), or None."""
        import numpy as np

        p = _norm(path)
        if p in self._means:
            return self._means[p]
        image = self.texture(path, car, 32)
        found = None
        if image is not None:
            rgb = image[..., :3].reshape(-1, 3).astype(np.float64)
            found = (to_linear(rgb.mean(axis=0) / 255.0), float(rgb.std(axis=0).max()), image)
        if "/_library/" in p:
            self._means[p] = found
        return found

    # -------------------------------------------------------------- materials

    def look(self, mati: bytes, car: "CarFiles", kind: str) -> Look:
        """
        The look of one `MatI` (a part's use of a material), given the kind the
        names say it is. Whatever cannot be read leaves the kind's plain colour.
        """
        import numpy as np

        chunks = _chunks(mati)
        found = _PATH.search(chunks.get("MATI", b"")) if chunks else _PATH.search(mati)
        path = found.group(0).decode("utf-8", "replace") if found else ""
        shader, props = self.material(path, car) if path else ("", {})
        props = {**props, **read_properties(chunks.get("MTPR", b""))}
        leaf = _norm(path).rsplit("/", 1)[-1]
        look = Look()

        def tex(h):
            v = props.get(h)
            return v[1] if v and v[0] == 6 and "flat_texture" not in v[1].lower() else ""

        tint = next((props[h][1] for h in TINTS if h in props and props[h][0] in (0, 1)), None)
        repeat = max(abs(float(props[h][1])) if h in props and props[h][0] == 2 else 1.0 for h in (REPEAT_U, REPEAT_V))

        if "paint" in shader and "carpaint_default/carpaint.materialbin" in _norm(path):
            look.kind = "paint"
            look.colour = tuple(float(c) for c in to_srgb(car.paint))
            if car.paint_texture:
                # A race car's livery is its paint: the picture is the colour, the average its far colour.
                m = self.mean(car.paint_texture, car)
                if m is not None:
                    look.colour = tuple(float(c) for c in to_srgb(m[0]))
                look.base = Picture("base", car.paint_texture, "", (), 1024, "")
                if car.paint_rmao:
                    look.mr = Picture("mr", car.paint_rmao, largest=512)
        elif "paint" in shader and "carpaint_default/carpaint_secondary" in _norm(path) and car.secondary:
            look.colour = tuple(float(c) for c in to_srgb(car.secondary))
        elif "paint" in shader and paint_colour(props) is not None:
            look.colour = tuple(float(c) for c in to_srgb(paint_colour(props)))
        if "paint" in shader:
            metal = "_met" in leaf or "metallic" in leaf or kind == "rim"
            look.roughness, look.metallic = 0.3, (0.6 if metal else 0.0)
            shape = tex(CUTOUT_TEXTURE)
            if shape and look.base is None and look.colour is not None:
                # A stripe or script in a paint colour: the colour, outlined by the cut-out.
                look.kind = "decal"
                colour = tuple(round(float(c), 4) for c in to_linear(np.asarray(look.colour)))
                look.base = Picture("base", shape, "", colour, 1024, "shape")
                look.alpha_mode, look.cutoff = "MASK", 0.5
                return look

        if shader in GLASS_SHADERS:
            look.alpha_mode = "BLEND"
            look.roughness, look.metallic = 0.05, 0.0
            if kind in ("light", "taillight"):
                # A lamp's lens: the lamp's own colour, seen through.
                look.alpha = 0.4 if kind == "light" else 0.8
                return look
            look.kind = "glass"
            colour = np.asarray(tint[:3] if tint else (0.4, 0.45, 0.45))
            if shader == "car_window":
                look.colour = tuple(float(c) for c in to_srgb(colour * 0.12))
                look.alpha = 0.7
            else:
                look.colour = tuple(float(c) for c in to_srgb(colour * 0.8))
                look.alpha = 0.25
            return look

        base = tex(LIVERY_TEXTURE) or tex(COLOUR_TEXTURE) or tex(INTERIOR_TEXTURE)
        cutout = tex(CUTOUT_TEXTURE)
        sticker = shader == "car_livery"
        if base and look.colour is None:
            m = self.mean(base, car)
            if m is not None:
                colour = m[0] * (np.asarray(tint[:3]) if tint else 1.0)
                look.colour = tuple(float(c) for c in to_srgb(colour))
                flat = m[1] < 3.0 and max(m[2].shape[:2]) <= 64
                look.repeats = repeat > 1.01 or flat
        elif tint is not None and look.colour is None:
            look.colour = tuple(float(c) for c in to_srgb(tint[:3]))
        rmao = tex(RMAO_TEXTURE)
        if rmao and look.roughness is None:
            m = self.mean(rmao, car)
            if m is not None:
                # The rmao map is data, not colour: its average back in 0-1 as stored.
                stored = to_srgb(m[0])
                look.roughness, look.metallic = float(stored[0]), float(stored[1])
        if look.base is not None:
            look.roughness, look.metallic = 0.3, 0.0
            return look
        if base and not look.repeats and "paint" not in shader:
            label = sticker or shader in ("car_label",) or "badge" in leaf or "label" in leaf
            if sticker:
                look.kind = "decal"
                look.base = Picture("base", base, "", tuple(round(float(c), 4) for c in tint[:3]) if tint else (), 1024, "own")
            elif cutout and label:
                look.kind = "decal"
                look.base = Picture("base", base, cutout, tuple(round(float(c), 4) for c in tint[:3]) if tint else (), 512, "cutout")
            elif label:
                look.kind = "decal"
                look.base = Picture("base", base, "", tuple(round(float(c), 4) for c in tint[:3]) if tint else (), 512, "own")
            else:
                look.base = Picture("base", base, "", tuple(round(float(c), 4) for c in tint[:3]) if tint else (), 512, "")
            if look.base.alpha:
                look.alpha_mode, look.cutoff = "MASK", 0.5
            normal = tex(NORMAL_TEXTURE)
            if normal:
                look.normal = Picture("normal", normal, largest=256 if look.base.largest < 1024 else 512)
            if rmao:
                look.mr = Picture("mr", rmao, largest=256)
        return look

    # -------------------------------------------------------------- pictures

    def encode(self, picture: Picture, car: "CarFiles") -> Encoded | None:
        """A picture as JPEG (opaque) or PNG (with a cut-out); None when its texture is not there."""
        import numpy as np
        from PIL import Image

        shared = picture.role == "tyre" or (
            "/_library/" in _norm(picture.texture) and (not picture.cutout or "/_library/" in _norm(picture.cutout))
        )
        if shared and picture in self._encoded:
            return self._encoded[picture]
        if picture.role == "tyre":
            rgba = self.tyre_atlas()
        else:
            image = self.texture(picture.texture, car, picture.largest)
            if image is None:
                return None
            rgba = image.copy()
            if picture.role == "base":
                if picture.tint and picture.alpha != "shape":
                    lin = to_linear(rgba[..., :3] / 255.0) * np.asarray(picture.tint)
                    rgba[..., :3] = np.round(to_srgb(lin) * 255.0).astype(np.uint8)
                if picture.alpha == "shape":
                    # A plain colour (the tint), outlined by the texture's first channel.
                    rgba[..., 3] = rgba[..., 0]
                    rgba[..., :3] = np.round(to_srgb(np.asarray(picture.tint)) * 255.0).astype(np.uint8)
                elif picture.alpha == "cutout":
                    cut = self.texture(picture.cutout, car, picture.largest)
                    if cut is None:
                        return None
                    if cut.shape[:2] != rgba.shape[:2]:
                        cut = np.asarray(resize_bands(Image.fromarray(cut), rgba.shape[1::-1], Image.BILINEAR))
                    rgba[..., 3] = cut[..., 0]
                elif not picture.alpha:
                    rgba[..., 3] = 255
            elif picture.role == "normal":
                rgba = _normal_map(rgba, picture.texture, self, car)
            elif picture.role == "mr":
                # glTF: G roughness, B metal (R is left white). The game's rmao is R roughness, G metal.
                out = np.full_like(rgba, 255)
                out[..., 1] = rgba[..., 0]
                out[..., 2] = rgba[..., 1]
                rgba = out
        h, w = rgba.shape[:2]
        if max(h, w) > picture.largest:
            scale = picture.largest / max(h, w)
            rgba = np.asarray(resize_bands(Image.fromarray(rgba), (max(4, round(w * scale)), max(4, round(h * scale))), Image.LANCZOS))
            h, w = rgba.shape[:2]
        alpha = picture.role == "base" and picture.alpha and int(rgba[..., 3].min()) < 250
        buf = io.BytesIO()
        if alpha:
            Image.fromarray(rgba, "RGBA").save(buf, "PNG", optimize=True)
            mime = "image/png"
        else:
            Image.fromarray(np.ascontiguousarray(rgba[..., :3]), "RGB").save(
                buf, "JPEG", quality=85 if picture.role in ("base", "tyre") else 90)
            mime = "image/jpeg"
        out = Encoded(picture, buf.getvalue(), mime, w, h)
        if shared:
            self._encoded[picture] = out
        return out

    def tyre_atlas(self):
        """
        One picture for every tyre: the tread round the top half (8 repeats of
        the game's tread block across 1024 pixels), the sidewall lettering round
        the bottom half, outer edge up. Rubber is dark grey; tread blocks and
        letters a little lighter, as the game's lit rubber reads.
        """
        import numpy as np
        from PIL import Image

        rubber = 22.0
        out = np.full((256, 1024, 4), 255, dtype=np.uint8)
        out[..., :3] = rubber
        tread = self._first_texture("tires/swatches/tire_a_higt_", 256)
        if tread is not None:
            height = tread[..., 1].astype(np.float32).T  # across the tread -> rows, along the tyre -> columns
            tile = np.asarray(Image.fromarray(height.astype(np.uint8)).resize((128, 128), Image.BILINEAR)).astype(np.float32)
            band = np.tile(tile, (1, 8)) / 255.0
            out[:128, :, :3] = np.clip(rubber * (0.45 + 0.75 * band), 0, 255)[..., None].astype(np.uint8)
        letters = self._first_texture("tires/swatches/tire_letters_", 2048)
        if letters is not None:
            strip = np.asarray(Image.fromarray(letters[..., 0]).resize((1024, 64), Image.LANCZOS)).astype(np.float32) / 255.0
            out[160:224, :, :3] = np.clip(rubber + 70.0 * strip, 0, 255)[..., None].astype(np.uint8)
        return out

    def _first_texture(self, prefix: str, largest: int):
        found = self._zip("Textures.zip")
        if found is None:
            return None
        z, names = found
        name = next((n for k, n in names.items() if k.startswith(prefix)), None)
        if name is None:
            return None
        from .forzatexture import read_texture

        try:
            return read_texture(z.read(name), largest=largest)
        except Exception:
            return None


def _normal_map(rgba, path: str, look: CarLook, car):
    """A normal map in glTF's convention: the game's are already +Y up; two-channel ones get their z back."""
    import numpy as np

    from .forzatexture import read_info

    data = look.read(path, car)
    two = False
    try:
        two = read_info(data).code in (5, 6) if data is not None else False
    except UnsupportedForza:
        pass
    out = rgba.copy()
    if two:
        x = out[..., 0] / 127.5 - 1.0
        y = out[..., 1] / 127.5 - 1.0
        z = np.sqrt(np.clip(1.0 - x * x - y * y, 0.0, 1.0))
        out[..., 2] = np.round((z + 1.0) * 127.5).astype(np.uint8)
    out[..., 3] = 255
    return out


_LOOKS: dict[str, CarLook] = {}


# ------------------------------------------------------------------ one car


@dataclass
class CarFiles:
    """A car archive's own files, by lower-case path from inside its folder, and its factory paint."""

    zip: zipfile.ZipFile
    names: dict[str, str]
    key: str
    paint: tuple = (0.6, 0.6, 0.6)
    paint_name: str = ""
    #: A race car's livery painted on its body (its base livery material's colour texture), and its rmao map.
    paint_texture: str = ""
    paint_rmao: str = ""
    #: The second colour of the first choice (stripes and scripts), linear rgb; None when there is none.
    secondary: tuple | None = None

    def read(self, path: str) -> bytes | None:
        p = _norm(path)
        marker = f"/cars/{self.key.lower()}/"
        i = p.find(marker)
        if i >= 0:
            p = p[i + len(marker) :]
        name = self.names.get(p)
        return self.zip.read(name) if name else None


def car_files(z: zipfile.ZipFile, key: str, look: CarLook) -> CarFiles:
    """The car's files and the paint it comes in (see the module docstring), linear rgb."""
    names = {n.lower().replace("\\", "/"): n for n in z.namelist()}
    car = CarFiles(z, names, key)
    livery = next((n for n in names if n.startswith("materials/carcolors/") and n.endswith(".materialbin")), None)
    candidates: list[str] = []
    if livery:
        candidates.append(livery)
    if "manufacturercolors.bin" in names:
        data = z.read(names["manufacturercolors.bin"])
        paths = [m.group(0).decode("utf-8", "replace") for m in _PATH.finditer(data)]
        candidates += paths
        if _materials_per_choice(data, len(paths)) >= 2:
            car.secondary = paint_colour(look.material(paths[1], car)[1])
    for path in candidates:
        _, props = look.material(path, car)
        value = paint_colour(props)
        texture = props.get(COLOUR_TEXTURE)
        if texture and texture[0] == 6 and "flat_texture" not in texture[1].lower():
            car.paint_texture = texture[1]
            rmao = props.get(RMAO_TEXTURE)
            car.paint_rmao = rmao[1] if rmao and rmao[0] == 6 and "flat_texture" not in rmao[1].lower() else ""
        if value is not None:
            car.paint = value
        if car.paint_texture or value is not None:
            car.paint_name = _norm(path).rsplit("/", 1)[-1].removesuffix(".materialbin")
            break
    return car


def _materials_per_choice(data: bytes, paths: int) -> int:
    """How many materials each colour choice of a `ManufacturerColors.bin` sets (1 when the header does not say)."""
    i = data.find(b"\x04Body")
    if i < 6:
        return 1
    choices, per = data[i - 6], data[i - 5]
    return per if choices and per and choices * per == paths else 1
