---
title: Forza cars
nav_order: 6
---

# Forza cars: `cars`

Writes every car of an installed Forza, in the game's own full detail and its
coarser levels of detail, into one file for the viewer's Race analysis tab (it
draws a car for each lap you drove), so each recorded car is drawn in its own
shape at its true size, in the paint or livery it comes in.

![cars --help](assets/img/cars-help.svg)

## Step by step

1. **Run it** with the game installed (it is found in the Steam libraries and
   `C:\XboxGames`):

   ```
   heat3d-forza-maps cars -o forza.h3dcars
   ```

   Or name the game's folder:

   ```
   heat3d-forza-maps cars --game "D:\Games\<Forza folder>" -o forza.h3dcars
   ```

2. **Load it in the viewer**: **Load car file...** in the view settings, or drop
   the file on the race tab; it stays in that browser. Laps whose car number is
   in the file are then drawn as that very car (see the viewer's
   [race replay docs](https://holdi601.github.io/3DHeat/race-replay-and-scene.html#the-cars)).

3. **Run it again** when the game gets new cars. Each car takes about a second
   and about 4.5 MB, so a full install (about 700 cars) takes about 15 minutes
   and writes about 3 GB. `--format 2` leaves the pictures out (about a third of
   a second and 2.5 MB a car), for a viewer that does not read version 3.

## Options

| Option | Default | Meaning |
|---|---|---|
| `-o`, `--out FILE` | `./forza.h3dcars`, or `$HEAT3D_LEVELS/forza/forza.h3dcars` when that is set | the file to write |
| `--game FOLDER` | the installed game found | the game's folder |
| `--format {2,3}` | `3` | `3`: with pictures (paint, liveries, badges, tyres) and the game's materials; `2`: shapes and plain colours only |

## What is in the file

For every car archive under `media/Cars`, the car as the game puts it together
in its stock form:

- **The body** from the car's own scene (`.carbin`): every stock part (the
  lowest-numbered part of each upgrade slot, and every part that cannot be
  upgraded), placed by the scene and the car's skeleton. Doors, hood and
  trunk are closed; parts that animate (pedals, gauges, paddles, suspension
  rods) are left out.
- **Every level of detail**, the finest first (on the order of 200,000
  triangles), down to a few thousand triangles.
- **The four wheels** as their own parts: rim and brake disc as the game
  places them, with a tyre built around the rim. The game sets tyre size at
  run time, so the tyre is measured from your laps where you have driven the
  car: the laps of a lap library (FH Companion's by default, `--library`)
  record the car's speed and each wheel's spin, and on straight, steady
  stretches where no tyre slips, speed / spin is the tyre's rolling radius.
  The median of many such samples, front and rear apart, sizes the tyre, and
  with it how high the car stands. A car you have not driven, or an axle
  that always slipped, gets an estimate from the brake disc and the wheel
  arch.
- **Materials**: each part's triangles grouped by material, each material with
  a kind (paint, glass, chrome, rubber, light, tail light, interior, decal, ...)
  and its colour as the game's material gives it, with how rough and how
  metallic it is.
- **The paint it comes in**: the first colour the car is sold in (the game
  mixes a base coat with a metallic flake; the file has the mix), or, for a
  race car, its livery as a picture over the whole body. Stripes and scripts
  in the car's second colour are cut out of their own picture.
- **Pictures** where they are the look: livery stickers, badges and labels
  (cut out of their picture), the coarse interior, the brake discs, and one
  picture shared by every tyre (tread and sidewall lettering). Glass and lamp
  lenses are see-through. A picture's normal map and roughness/metal map go
  with it where the game has one. Surfaces whose texture is a fine repeating
  grain (plastic, leather, carbon) keep its average colour instead. Pictures
  are JPEG, or PNG where they have a cut-out, at most 1024 pixels across, about
  half a megabyte to a megabyte and a half a car; a picture several cars use is
  stored once.
- The car's number as the telemetry states it, its make, model tag and year
  from the archive's name, its size, wheels and tail lights.

Everything is in metres, 1:1 with the car. An archive without a car scene or
low-detail model (a traffic prop) is named and left out.

The file is made for the 3DHeat viewer; its layout, for anyone reading it
elsewhere ([`forzacars.py`](https://github.com/Holdi601/3DHeat-Ext-Forza/blob/main/heat3d_ext_forza/forzacars.py)):

| Part | Layout |
|---|---|
| magic | the 8 bytes `H3DCARS3` (`H3DCARS2` with `--format 2`) |
| header length | little-endian u32 |
| header | UTF-8 JSON: `format` (`heat3d-cars`), `version` (3 or 2), `game`, `source`, `cars` |
| padding | spaces up to a multiple of 4 bytes |
| data | per car one gzip member, at `dataAt` (from the start of the file), `dataBytes` long, `rawBytes` unpacked |
| pictures | version 3: from the next multiple of 4 bytes, each picture once, each at a multiple of 4 bytes, outside any gzip |

Each `cars` entry: `key`, `ordinals` (the car's numbers as the telemetry
states them), `make`, `model`, `year`, `height` and `length` (m), `wheels`
(front left, front right, rear left, rear right, each `[x, y, z, radius]`, m),
`lights` (tail-light points `[x, y, z]`, m), `wheelSize` (`telemetry` when
the tyres were measured from laps, else `estimate`), `materials` (`name`, `kind`,
`colour` `[r, g, b]` 0-1 sRGB, optional `alpha`), and `lods`, the finest first.

Version 3 adds to each car `paint` (the name of the paint it comes in) and
`images`, each `{at, bytes, mime, width, height}`: `at` counts from the start
of the file, so a reader slices the bytes and decodes the JPEG or PNG directly;
cars that share a picture name the same `at`. A material may add `texture`
(its base colour picture, an index into the car's `images`), `normalTexture`
(OpenGL convention, +Y up), `mrTexture` (G roughness, B metal, as in glTF),
`alphaMode` (`MASK` or `BLEND`), `alphaCutoff`, `doubleSided`, `roughness` and
`metallic` (0-1). With a picture, `colour` is its average, for drawing from
afar. The paint material of a race car has the livery as its `texture`.

Each level of detail is `{parts}`; each part is `name`, `role` (`body` or
`wheel`), `wheel` (0-3, for a wheel), `pivot` (`[x, y, z]`: a wheel's hub, the
origin for the body), and `pieces`. A piece is at most 65,000 vertices, with byte offsets into the
car's unpacked data: `vertexAt` and `vertices` (three i16 each, millimetres;
x right, y up, z forward), `normalAt` (three i8 each, scaled by 127; -1 when
none), `faceAt` and `faces` (three u16 each), and `groups` (`[material,
triangles]`, in the order of the faces). Wheels are already in place.
Version 3 pieces add `uvAt`: two f32 each (u, v; v 0 at the top of the
picture), at a multiple of 4 bytes, or -1 where no material of the piece has a
picture; `uv2At` is always -1.

The file holds the game's content: it is for the machine it was made on, not
for passing around ([Terms and licence](terms.md)).
