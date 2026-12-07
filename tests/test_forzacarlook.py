"""
Car looks for the version 3 car file: material properties, the factory paint,
picked mip levels, and the pictures the file carries. Synthetic bytes only.
"""

from __future__ import annotations

import io
import struct
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from heat3d_ext_forza.forzacarlook import (
    CUTOUT_TEXTURE,
    PAINT_BASE,
    PAINT_COLOUR,
    PAINT_FLAKE,
    Encoded,
    _materials_per_choice,
    paint_colour,
    read_properties,
)
from heat3d_ext_forza.forzacars import MAGIC_V3, car_data, read_car_v2, read_pack, write_pack
from heat3d_ext_forza.forzatexture import read_texture

from .forza_fixtures import build_texture
from .test_forzacarscene import make_archive


def prop(name: int, kind: int, value: bytes, *, extra: bool = False) -> bytes:
    """One `MTPR` property: `03 04`, its hash, `00` (or `01` and four bytes), its type, a 16-byte id, the value."""
    return b"\x03\x04" + struct.pack("<I", name) + (b"\x01" + bytes(4) if extra else b"\x00") + bytes([kind]) + bytes(16) + value


def path_value(text: str) -> bytes:
    raw = text.encode()
    return bytes([len(raw)]) + raw + bytes(4)


class TestProperties:
    def test_each_type_is_read_at_its_size(self):
        raw = bytes([4]) + b"".join([
            prop(PAINT_COLOUR, 1, struct.pack("<4f", 0.5, 0.25, 0.125, 1.0)),
            prop(PAINT_FLAKE, 2, struct.pack("<f", 0.75), extra=True),
            prop(0x12345678, 3, struct.pack("<i", 7)),
            prop(CUTOUT_TEXTURE, 6, path_value("Game:\\Media\\cars\\x\\a_alpha.swatchbin")),
        ])
        props = read_properties(raw)
        assert props[PAINT_COLOUR][0] == 1 and props[PAINT_COLOUR][1][:3] == pytest.approx((0.5, 0.25, 0.125))
        assert props[PAINT_FLAKE] == (2, pytest.approx(0.75))
        assert props[0x12345678] == (3, 7)
        assert props[CUTOUT_TEXTURE] == (6, "Game:\\Media\\cars\\x\\a_alpha.swatchbin")

    def test_a_type_not_known_stops_the_reading_and_keeps_what_came_before(self):
        raw = bytes([3]) + prop(PAINT_FLAKE, 2, struct.pack("<f", 0.5)) + prop(1, 99, bytes(16)) + prop(2, 2, bytes(4))
        assert list(read_properties(raw)) == [PAINT_FLAKE]


class TestPaint:
    def test_the_colour_is_the_base_coat_mixed_towards_the_flake(self):
        props = {PAINT_BASE: (1, (1.0, 0.5, 0.0, 1.0)), PAINT_COLOUR: (1, (0.0, 0.5, 1.0, 1.0)), PAINT_FLAKE: (2, 0.25)}
        assert paint_colour(props) == pytest.approx((0.75, 0.5, 0.25))

    def test_a_solid_paint_is_its_base_coat_whatever_its_flake(self):
        props = {PAINT_BASE: (1, (0.9, 0.6, 0.1, 1.0)), PAINT_COLOUR: (1, (0.6, 0.0, 0.3, 1.0)), PAINT_FLAKE: (2, 0.0)}
        assert paint_colour(props) == pytest.approx((0.9, 0.6, 0.1))

    def test_without_a_base_coat_the_flake_colour_stands(self):
        assert paint_colour({PAINT_COLOUR: (1, (0.1, 0.2, 0.3, 1.0))}) == pytest.approx((0.1, 0.2, 0.3))
        assert paint_colour({}) is None

    def test_the_colour_list_says_how_many_materials_each_choice_sets(self):
        head = bytes(44) + bytes([20, 6]) + struct.pack("<I", 7) + b"\x04Body"
        assert _materials_per_choice(head, 120) == 6
        assert _materials_per_choice(head, 119) == 1  # the paths do not add up: one material a choice
        assert _materials_per_choice(b"no regions here", 3) == 1


class TestMips:
    def test_the_first_level_no_larger_than_asked_is_decoded(self):
        red, white = struct.pack("<HHI", 0xF800, 0xF800, 0), struct.pack("<HHI", 0xFFFF, 0xFFFF, 0)
        pixels = red * 16 + white * 4 + white  # 16x16, 8x8, 4x4 of BC1
        data = build_texture(pixels, width=16, height=16, format_code=0, mips=3)
        assert read_texture(data).shape[:2] == (16, 16)
        small = read_texture(data, largest=8)
        assert small.shape[:2] == (8, 8) and tuple(small[0, 0, :3]) == (255, 255, 255)
        assert read_texture(data, largest=1).shape[:2] == (4, 4)  # never past the smallest level


def png(colour, size=8) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (size, size), colour).save(buf, "PNG")
    return buf.getvalue()


class TestTheVersion3File:
    def textured(self, tmp_path: Path, picture: bytes, key: str):
        tmp_path.mkdir(parents=True, exist_ok=True)
        car = read_car_v2(make_archive(tmp_path))
        car.images = [Encoded(key, picture, "image/png", 8, 8)]
        car.materials[0]["texture"] = 0
        car.materials[0]["alphaMode"] = "MASK"
        for parts in car.lods:
            for *_, pieces in parts:
                for piece in pieces:
                    piece.uvs = (piece.positions[:, [0, 2]] * 0.1 + 0.5).astype(np.float32)
        return car

    def test_pictures_follow_the_data_once_each_at_their_place_in_the_file(self, tmp_path: Path):
        shared = png((255, 0, 0, 255))
        a = self.textured(tmp_path / "a", shared, "shared")
        b = self.textured(tmp_path / "b", shared, "shared")
        c = self.textured(tmp_path / "c", png((0, 255, 0, 128)), "own")
        out = tmp_path / "cars.h3dcars"
        size = write_pack(iter([a, b, c]), out, source="test")
        raw = out.read_bytes()
        assert size == len(raw) and raw[:8] == MAGIC_V3
        header, data = read_pack(out)
        assert header["version"] == 3
        first, second, third = header["cars"]
        assert first["images"] == second["images"]  # the same picture, stored once
        assert third["images"][0]["at"] != first["images"][0]["at"]
        end = max(car["dataAt"] + car["dataBytes"] for car in header["cars"])
        for car, picture in ((first, shared), (third, png((0, 255, 0, 128)))):
            (image,) = car["images"]
            assert image["at"] % 4 == 0 and image["at"] >= end
            assert raw[image["at"] : image["at"] + image["bytes"]] == picture
            assert (image["mime"], image["width"], image["height"]) == ("image/png", 8, 8)
        assert len(raw) == third["images"][0]["at"] + third["images"][0]["bytes"]
        buf = car_data(data, first)
        textured = [m for m, mat in enumerate(first["materials"]) if "texture" in mat]
        for lod in first["lods"]:
            for part in lod["parts"]:
                for piece in part["pieces"]:
                    assert piece["uv2At"] == -1
                    if any(g[0] in textured for g in piece["groups"]):
                        assert piece["uvAt"] % 4 == 0
                        uv = np.frombuffer(buf, "<f4", piece["vertices"] * 2, piece["uvAt"])
                        assert np.isfinite(uv).all()
                    else:
                        assert piece["uvAt"] == -1

    def test_version_2_is_still_written_on_request_without_pictures(self, tmp_path: Path):
        car = self.textured(tmp_path, png((255, 0, 0, 255)), "p")
        out = tmp_path / "cars.h3dcars"
        write_pack(iter([car]), out, version=2)
        header, _ = read_pack(out)
        (entry,) = header["cars"]
        assert header["version"] == 2 and "images" not in entry
        assert all("texture" not in m and "alphaMode" not in m for m in entry["materials"])
        assert all("uvAt" not in p for l in entry["lods"] for part in l["parts"] for p in part["pieces"])

    def test_a_car_read_with_textures_maps_its_tyres(self, tmp_path: Path):
        """No game library beside the fixture: the materials keep their colours, the tyres still get their picture."""
        car = read_car_v2(make_archive(tmp_path), textures=True)
        assert car is not None
        tyres = [i for i, m in enumerate(car.materials) if m["kind"] == "tyre"]
        assert tyres and all("texture" in car.materials[i] for i in tyres)
        (image,) = car.images
        assert (image.width, image.height, image.mime) == (1024, 256, "image/jpeg")
        assert Image.open(io.BytesIO(image.data)).size == (1024, 256)
