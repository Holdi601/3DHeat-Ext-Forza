# 3DHeat Forza: Forza courses, races and cars as 3D files

**What is it?** This tool builds a 3D model of a Forza race track from your own
Forza install (Forza Horizon or Forza Motorsport, the ForzaTech engine): give it
a lap you drove, and it writes the road, the verge and grass, the kerbs,
barriers, tyre walls, signs and buildings around it, plus what the game puts out
for that race alone, as one `.glb`. It also writes every car, in its paint or
livery, into one file.

**Why would I use it?** To see your laps in the
[3DHeat](https://github.com/Holdi601/3DHeat) viewer on the real track: speed,
braking and lines painted on the road, laps compared corner by corner in the
Race analysis tab, each car drawn in its own shape.

**Example:** `heat3d-forza-maps course "Example Circuit"` -> `example_circuit.glb`,
in the game's own coordinates, so a recorded lap lies on it with no placing.

**Documentation:** [holdi601.github.io/3DHeat-Ext-Forza](https://holdi601.github.io/3DHeat-Ext-Forza/), a page per
command with step-by-step use and example output, in the 3DHeat viewer's
languages. Part of [3DHeat](https://github.com/Holdi601/3DHeat)
([documentation](https://holdi601.github.io/3DHeat/)).

Each game reader is its own small project with its own licence file, releases
and issue tracker, so it can be installed, updated, maintained - or withdrawn
on a rights holder's request - on its own, without affecting the viewer or the
other tools.

What it writes stays on your machine.

## In 3DHeat

Install it from the Games page of 3DHeat: 3DHeat installs it and runs it for you. The manifest
[`plugin.json`](plugin.json) in this repository, also beside the program in every release, tells 3DHeat
what the tool does, which games it is for and how to call it.

## The standalone program

No Python needed: download the file for your system (Windows, Linux incl. Steam Deck) from the
[latest release](https://github.com/Holdi601/3DHeat-Ext-Forza/releases/latest), check it against `SHA256SUMS`,
unpack it and start `heat3d-forza`. Its window finds your Forza install, says what is missing, lists the
recorded courses that are new, have new laps or need exporting again after a game update, and exports the ones
you pick into the 3DHeat levels folder (`forza/courses/<course>.glb`), exports a single lap, writes the cars and
the catalogue, and asks before it updates itself. `heat3d-forza --help` lists its commands (every command below
runs through it too, e.g. `heat3d-forza course <lap>`). The 3DHeat app's Extractors panel can install and update
it for you. See the
[documentation](https://holdi601.github.io/3DHeat-Ext-Forza/#the-standalone-program-no-python-needed).

The window walks through four steps (find the game, choose, work, done) in the 3DHeat look, dark or light. On Windows the program opens only its window, with no console window; in a terminal it prints as usual, and `heat3d-forza-cli.cmd` in the same folder makes the terminal wait for it and pass on its exit code.

## Quick start for new users

You need: Windows, [Python](https://www.python.org/downloads/) 3.10 or later
("Add python.exe to PATH" ticked in its installer), a Forza Horizon or Forza
Motorsport installed through Steam or the Microsoft Store (found by itself),
and a lap you drove: one recorded with
[3DHeat GameCapture](https://github.com/Holdi601/3DHeat-GameCapture) (turn on
the game's Data Out to `127.0.0.1`, port `5300`, then
`python -m heat3d_capture telemetry -o laps`), or a course in the FH Companion
lap library (`%LOCALAPPDATA%\FHCompanion\laps`, found by itself). No Git is
needed.

1. Install the tool (one line, in PowerShell or a command prompt); it brings
   [3DHeat GameFiles](https://github.com/Holdi601/3DHeat-GameFiles), the
   library it reads with:

   ```bash
   python -m pip install https://github.com/Holdi601/3DHeat-Ext-Forza/archive/refs/tags/v1.0.0.zip
   ```

2. Export the track around your lap, and once every car:

   ```bash
   heat3d-forza-maps course laps\<lap>.lap.json -o my_course.glb
   heat3d-forza-maps course "<course name>"         # or a course of the FH Companion library, by name
   heat3d-forza-maps cars
   ```

3. `course` says which track and race it found and ends with
   `wrote my_course.glb (... bytes)`; without `-o` the file is named after the
   course (`"Example Circuit"` -> `example_circuit.glb`). `cars` writes
   `forza.h3dcars` (about 3 GB for a full install, in about 15 minutes). Both land in the folder you ran
   them in.
4. Open them in the [3DHeat viewer](https://github.com/Holdi601/3DHeat#quick-start):
   download the viewer (**Code -> Download ZIP**, unpack) and double-click
   `start.bat`; it offers to install [Node.js](https://nodejs.org/) when it is
   missing and opens Chrome or Edge at `http://127.0.0.1:5273`. There,
   **Background / level -> 3D model...** and pick the `.glb`; in the
   **Race analysis** tab, **Load lap files...** and pick your laps, and
   **Load car file...** (in the tab's view settings) and pick `forza.h3dcars`.

When a new release is out, the tool says so when it starts and offers to
update itself (`python -m heat3d_ext_forza.update` does the same).

## Install from a checkout

New to the command line? Read [Before you start](https://holdi601.github.io/3DHeat-Ext-Forza/before-you-start.html) first.

1. Install Python 3.10 or later, and a Forza through Steam or the Microsoft Store.
2. `git clone https://github.com/Holdi601/3DHeat-Ext-Forza` (or download the
   ZIP) and open a terminal in that folder.
3. Install the command; this also installs
   [3DHeat GameFiles](https://github.com/Holdi601/3DHeat-GameFiles), the library
   the readers build on, and numpy, lz4 and Pillow:

```bash
python -m pip install -e .        # installs the heat3d-forza-maps command
heat3d-forza-maps --help          # the commands
```

Running from a plain checkout without installing (`python -m heat3d_ext_forza`)
works too: GameFiles is then found through `HEAT3D_GAMEFILES`, the `gamefiles`
folder of a 3DHeat checkout, or a `3DHeat-GameFiles` folder beside this one.

## Commands

| Command | Does | Page |
|---|---|---|
| `course <lap> [-o file.glb]` | the track around a lap, working out the game, track, race and cut by itself | [Course export](https://holdi601.github.io/3DHeat-Ext-Forza/course-export.html) |
| `courses [-o folder]` | `course` for every course in a recorded lap library | [Commands](https://holdi601.github.io/3DHeat-Ext-Forza/commands.html#courses) |
| `races [--markdown file]` | every race the game defines, and whether your exports of it are current | [Commands](https://holdi601.github.io/3DHeat-Ext-Forza/commands.html#races) |
| `terrain <track folder> -o file.glb (--box ... \| --route ...)` | a piece of track by world coordinates | [Commands](https://holdi601.github.io/3DHeat-Ext-Forza/commands.html#terrain) |
| `cars [-o forza.h3dcars]` | every car with its paint, livery and pictures, for the viewer's Race analysis tab | [Forza cars](https://holdi601.github.io/3DHeat-Ext-Forza/forza-cars.html) |
| `identify <file>` | what a Forza file is (a `.minizip` archive or a ForzaTech model) | [Inspecting Forza files](https://holdi601.github.io/3DHeat-Ext-Forza/inspecting-files.html) |
| `list <.minizip>`, `extract <.minizip> <entry>` | what an archive holds, one entry out | [Inspecting Forza files](https://holdi601.github.io/3DHeat-Ext-Forza/inspecting-files.html) |

```bash
heat3d-forza-maps course "Example Circuit"                  # a course from the FH Companion library, by name
heat3d-forza-maps course lap.json -o example.glb --margin 40
heat3d-forza-maps courses -o courses                        # the whole library, one file per course
heat3d-forza-maps cars                                      # forza.h3dcars
```

Exit status: 0 done; 1 the work failed (an unreadable lap, no terrain under it,
an unreadable archive); 2 nothing to read (no Forza installed, no lap library,
not a Forza file or lap, a missing dependency), with a line saying what to do.
Every option, as the program prints it:
[Command reference](https://holdi601.github.io/3DHeat-Ext-Forza/cli-reference.html).

[3DHeat GameFiles](https://holdi601.github.io/3DHeat-GameFiles/) runs this
tool for its own `course`, `courses`, `races`, `cars` and `terrain` on a Forza
lap or track, with the same options.

## What comes out, and loading it

A course is one glTF binary: a node per part, named `ground:road x<X> z<Z>`,
`ground:verge ...`, `ground:terrain ...` (per 512 m terrain tile, each with its
baked ground texture), `ground:kerbs`, `ground:markings`, `water:water`,
`structure:<category>` for what stands on the ground, and
`structure:event_<category>` for the race's own layer. Load it in the viewer's
**Background / level** panel with **3D model…**. The car file loads with
**Load car file...** in the race tab's view settings.
[Course export](https://holdi601.github.io/3DHeat-Ext-Forza/course-export.html),
[Forza cars](https://holdi601.github.io/3DHeat-Ext-Forza/forza-cars.html).

## Terms

3DHeat Forza is not affiliated with or endorsed by Microsoft, Playground Games
or Turn 10 Studios. Forza and related names and trademarks belong to their
owners. Nothing of the games is in this repository or downloaded by it - no
game assets, no game code, no DLLs; the courses and cars come out of your own
install, and what the tool writes stays on your machine
([Terms and licence](https://holdi601.github.io/3DHeat-Ext-Forza/terms.html)).

Rights holders: open an issue at
[github.com/Holdi601/3DHeat-Ext-Forza/issues](https://github.com/Holdi601/3DHeat-Ext-Forza/issues)
- we respond quickly and remove anything on request.

## Tests

```bash
python -m pip install -e .[test]
python -m pytest
```

On made-up data: archives, models, textures and whole track folders are written
by the tests. A few also read an installed Forza when there is one, and skip
when there is not.

## Licence

MIT ([`LICENSE`](LICENSE)). Third-party software it uses: [`LICENSES.md`](LICENSES.md).
