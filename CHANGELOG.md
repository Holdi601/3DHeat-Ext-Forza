# Changelog

## 1.8.0

- **Trees and bushes look like the game's.** They have their own pictures with cut-out leaves instead of plain
  colours. Extract your courses again to get this.
- **Courses stay smooth from far away.** **Level detail: Auto** now draws distant trees more simply.
- **Looking for new courses no longer slows the PC down.** Big game files are read again only when the game was
  updated.
- **Coming from 1.7.0 or older:** updating inside the old program does not work on Windows. Close it, click the file
  that ends in `windows-x64.zip` under **Assets** on this page, unpack it into a new folder and start it from there.
  Your settings stay. You do this only once: after that, updates install themselves. If you use the 3DHeat app, it
  updates its tools for you.

### Details

- Instanced trees and bushes are drawn in their own textures: each level of detail is one primitive per texture
  (`TEXCOORD_0` on a repeating sampler), cut-out surfaces (leaves, fronds) with their alpha as glTF MASK and double
  sided, as the placed parts are; the mean colour stays in `COLOR_0` as the fallback. Before, they were plain
  vertex colour.
- Every kind with more than one level carries `extras.lodDistances`, so **Level detail: Auto** switches levels by
  distance (before, Auto drew what Full draws). The game's files hold no switching distances (a model says only
  which levels it has, a placement file only where the copies stand), so they are estimated:
  a level is drawn until its triangles cover 8 square pixels each on a 1080-pixel, 60-degree view, from the finest
  level's size at the copies' median scale; `extras.lodDistanceSource` says `"estimated"`.
- Course format 4 and output version 1.8.0: courses made by an older version show as outdated.

- An extract that writes an empty or broken .glb (or any other empty file) is no longer recorded as
  installed: the map fails with "<file>: empty or broken glTF, not installed", and the status shows such a
  file already in the levels folder as `changed`, so the program offers to extract it again.
- Track textures, tile maps and car pictures keep their colour where alpha is 0 or low when shrunk: each
  channel is resized on its own (Pillow weights an RGBA picture's colour by its alpha, which turned masks and
  layer weights black).
- A check for new maps reads a game's item lists and hashes its big archives again only when the game or the tool changed,
  and no longer holds the PC up while it runs.

## 1.7.0

- `course`, `courses` and `terrain` place trees, bushes and smashables by default. Trees and bushes are instanced
  (glTF `EXT_mesh_gpu_instancing`): each model once as `plants:<model>` in every level of detail it has, every tree
  an instance, outside the triangle budget, so the viewer draws them by distance and **Level detail: Full** shows the
  game's finest everywhere. Measured on one free-roam course: 21,562 trees melted in would have been 25 million
  triangles and a 1.2 GB file even at their coarsest. `--trees-as soup` melts them in as before; `--no-trees` leaves
  them out, as the default did before.

## 1.6.0

- `cars` writes car file version 3 (`H3DCARS3`): each car in the paint it comes in (the first colour it
  is sold in, base coat and metallic flake mixed as the game mixes them) or, for a race car, its livery as
  a picture over the body; livery stickers, badges, labels and the second-colour stripes and scripts as
  cut-out pictures; the coarse interior and brake discs as pictures; one tyre picture with tread and
  sidewall lettering shared by every car; see-through glass and lamp lenses; roughness and metal from
  the game's materials, with normal and roughness/metal maps beside the pictures that have them. UVs are
  written per piece where a material has a picture. Pictures are JPEG, or PNG with a cut-out, at most
  1024 pixels, each stored once in the file; a car carries about 0.4-1.4 MB of them. A full install
  takes about 15 minutes and about 3 GB. `--format 2` still writes version 2 (no pictures).
- Texture swatches in BC4, BC5 and BC6H are read (car normal maps and masks), and a smaller mip level is
  decoded directly when only a small picture is needed.

## 1.5.0

- Courses (course format 3, older ones are re-exported): cut-out surfaces - chain-link fences, nets,
  leaves, impostor cards - are drawn as the game draws them, with their texture's alpha (PNG, glTF
  `alphaMode` MASK, cutoff 0.5, both sides), not left out when mostly holes.
- Models the game builds in place (bridges, motorways) whose box reached the corridor but whose geometry
  runs nowhere near the driving (more than 30 m above or below it everywhere inside the corridor) are left
  out: a motorway's tunnels under the hills and its viaducts in the valley floated below the terrain.

## 1.4.0

- `cars` writes the cars as the game builds them (car file version 2, `H3DCARS2`): the stock body
  from each car's own scene with every part in place, at the game's finest level of detail and each
  coarser one, the four wheels as their own parts (rim and brake disc from the game, tyre built to the
  wheel), and the triangles grouped by material with a kind and plain colour each. Each car is its
  own gzip member in the file, so the viewer unpacks only the cars it draws. Version 1 files are still
  read; `write_pack_v1` writes one. A full install takes about 5 minutes and about 1.7 GB.
- A car part's submesh names its material by the material's `Id` (a field the model file keeps beside
  each material), not by its place in the file; read by place, the Mustang's and E36's body panels
  came out as the black inner-panel material. Painted and powder-coated metal is drawn plain grey,
  not chrome, and the car file lists only the materials some face uses.
- Courses read materials the same way: terrain, kerbs, barriers and every placed model name a
  material by its `Id`, which is not its place in about half the models. Read by place, placed
  models wore another part's texture or none (concrete walls drawn blank white, a start gantry
  pink), a decal shader could hide a solid part or leave a decal sheet in, and a road strip could
  be named as the kerb beside it. Courses exported before this keep the old textures until exported again.
- A car's tyres are measured from the laps you drove it in (`--library`, FH Companion's by default):
  speed over wheel spin on straight, steady stretches where no tyre slips, the median front and rear
  apart. The wheels, and so the car's ride height, take that size; the car's `wheelSize` says
  `telemetry`. Cars never driven keep the estimate from brake disc and wheel arch.

## 1.3.0

- Courses FH Companion has not named (`course_<x>_<z>_to_<x>_<z>` folders) are courses too: matched to
  the game's own race routes and exported as `route_<id>_<start>.glb`, or `course_<start>.glb` when no
  route matches. A file exported earlier under another name that ends in the course's start is kept as
  its file. `status`, `extract`, `courses` and `races` all name them the same way. The route a course
  matched is remembered, so a status does not match the laps again and a course keeps its name.
- A recording whose driving is shorter than the straight line from its start to its finish (the car
  jumped across the map) is not offered as a course; FH Companion's `unfinished` folder is not one.
- `adopt` (and "Recognise earlier exports" in the window): courses exported before the program kept
  track of its exports are recorded without rewriting them, each with the laps and game files older than
  it, so only the courses with laps recorded since show as having new laps.
- The cars file and the catalogue as content for the extractor kit's new-content check: the install's
  car archives (and FH Companion's car list) are their sources, so a game update that adds or changes a
  car is noticed, and the cars the install holds are counted against `catalog.json` (`contents`,
  `extract_content`, `catalog_items`, `extracted_items`).
- The window and command line from the extractor kit with new-content detection: `status --json`
  also lists the cars file and catalogue and the cars the install has that `catalog.json` lacks,
  `extract --content`, and `check-new [--json] [--auto-extract]` for an unattended check (skipped while
  the game runs or updates; extracts only what does not exist yet).
- The catalogue's `gameBuild` is Steam's build id for a Steam install (the game's own manifest says the
  same version across updates there).
- Courses, the cars file and the catalogue exported before the extract record existed are judged by
  `status` itself as `adopt` judges them (the kit's `adopt` hook): current ones are recorded, one with a
  lap or archive newer than it is changed, a course of an older course format is outdated. A game file
  rewritten within the same second as its record is compared by its content.
- `plugin.json`: the manifest 3DHeat's Games page reads to know what this tool does, which games it is
  for and how to call it. The release archive carries it and the tool's icon (`icon-64.png`) beside the
  program.

## 1.2.0

- Its own icon: the 3DHeat cube with a text badge for its game (letters in 3DHeat's colours), as the
  program, window, taskbar and docs icon.
- A new window: the 3DHeat look in dark and light (follows the system, switchable), the logo and
  icon, sharp at any display scaling. Four steps: find the game (each requirement with its fix),
  choose (maps ticked when there is something to do, filters, search; jobs with their fields
  inline), work (progress, time left, cancel), done (open in 3DHeat, open the output folder, and
  for a failure what went wrong and what to do, copy details, report a problem).
- No console window on Windows: the program is a window program. From a terminal it still prints
  as before; `heat3d-forza-cli.cmd` beside it waits for it in a terminal and passes its exit code.
- The update offer in the same look: Update now / Later / Skip this version, and "Update
  automatically" from the dialog.
- CI draws every page and dialog of the window (on Linux under a virtual display) and checks the
  Windows build is a window program.

## 1.1.0

- A standalone program for Windows and Linux (no Python needed), built by CI with a `SHA256SUMS` file. Without
  arguments it opens a window: what is found and what is missing (install, recorded laps, disk space), the levels
  folder, the recorded courses as new / with new laps or a game update / exported by an older version / up to
  date, export of the picked ones one at a time (`forza/courses/<course>.glb`, each from its laps alone), a single
  lap's export, the cars, the catalogue, and updates.
- Each exported course is recorded in `<levels>/forza/.heat3d-extract.json` (extractor version, game build, size
  and SHA-256 of its laps and of the tracks' entry lists), so new courses, new laps and game updates are found
  and only those exported: `status --json`, `extract --new` / `--changed` / `--outdated` / `<course>...`,
  `--progress-json`.
- Updates ask first (update now / later / skip this version) unless automatic updates were chosen
  (`--auto-update`, the window's checkbox, or `HEAT3D_AUTO_UPDATE=1`).
- The install is also found in Steam libraries on Linux (native, flatpak, Steam Deck).
- `catalog`: the car catalogue for the viewer (`catalog.json`, format
  `3dheat-catalog`): every car archive's number, make, model and year, joined
  with FH Companion's car list (name, stock class and index, type, country) and
  the lap headers (drivetrain, cylinders, power and class as driven).

## 1.0.0

- First version of its own, moved out of 3DHeat GameFiles with its history
  (GameFiles' `course`, `courses`, `races`, `cars` and `terrain` now run this
  tool for a Forza lap or track): the ForzaTech readers (`.minizip`,
  `.modelbin`, swatches, placement files, materials, routes, cars), the course
  export and the Forza commands, with the same options and output files as in
  GameFiles. The glTF writer, lap readers, corridor, ground kinds and detail
  budget come from GameFiles as a library.
- `course` refuses a BeamNG.drive or Assetto Corsa Rally lap with the tool that
  exports it (exit code 2), and takes GameFiles' `--level` and `--install`
  without using them.
- `identify` exits 2 with `not a Forza file` for anything that is neither a
  `.minizip` nor a ForzaTech model; `list` and `extract` take a `.minizip` (and
  accept GameFiles' `--key`).
- No installed Forza, no lap library, a missing dependency: exit code 2 and one
  line saying what to do.
- A Microsoft Store install is named by its game folder, not `Content`.
- Installs with one pip line from the release zip, no Git needed (GameFiles comes from its own release zip); a pip install knows its version and updates itself with pip when a newer release is out.
- README: a quick start for new users.

## Docs

Where each feature is documented
([holdi601.github.io/3DHeat-Ext-Forza](https://holdi601.github.io/3DHeat-Ext-Forza/)):

| Feature | Page |
|---|---|
| Installing, GameFiles, a first course | [Before you start](docs/before-you-start.md) |
| Every command, its options and exit codes; `courses`, `races`, `terrain` | [Commands](docs/commands.md) |
| `course` step by step: the corridor, the ground, what stands on it | [Course export](docs/course-export.md) |
| Finding the game, the track and the race; terrain, ground texture, placed models, the race's own layer, venues | [How a Forza course is made](docs/course-forza-horizon.md) |
| `cars` and the car file's layout | [Forza cars](docs/forza-cars.md) |
| `identify`, `list`, `extract` | [Inspecting Forza files](docs/inspecting-files.md) |
| The file formats | [ForzaTech](docs/reader-forzatech.md) |
| Microsoft's games, what the output may be used for | [Terms and licence](docs/terms.md) |
| Every option and part name, generated | [Command reference](docs/cli-reference.md) |
| Tests and the release checklist | [Maintaining these docs](docs/maintaining.md) |
