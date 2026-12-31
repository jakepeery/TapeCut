# Notes for everyone working on TapeCut

Read this before changing the code and update it before you finish, so the next
person or AI session can continue without the chat history. The
[guide](guide.md) says what the program does for its user; this page says how it
is put together, which decisions still hold, and what is known to be wrong.

## Working rules

- **Never delete or change a user's files.** Originals are only read. Exports go
  into a new folder each time and existing files are never replaced. The only
  files TapeCut deletes are its own derived ones, after asking (a preview copy,
  an unfinished download or join).
- **Never pass FFmpeg an output path.** On some PCs Windows will not let the
  bundled FFmpeg create files (*permission denied* in any folder, probably
  Controlled Folder Access or antivirus). TapeCut opens every output file itself
  and gives FFmpeg the open file (`-fd 1 fd:`) or a pipe. Do the same in new code
  and in tests.
- **Nothing personal in the repository.** Recordings, review data, face data,
  names, trained weights from someone's tapes and API keys stay in the ignored
  `reviews/` and `lib/` folders. Use made-up names in tests and examples.
- **Nothing leaves the computer.** The AI features run locally. The only network
  use is downloading models from their publishers, and the ResourceSpace upload
  the user runs by hand.
- **Never change a decision the user made.** Reviewed cuts, titles and names are
  kept. Suggestions fill only empty fields and are marked as suggestions.
- **Tests:** `py -3.12 -m unittest discover -s tests -t .`. They use made-up video from FFmpeg's test
  sources and made-up face vectors, so they need no recordings or models.

## Code style

Write code a person can read and review: normal spacing, descriptive names, one
statement per line, and docstrings that say why, not just what. Much of the
older code (`app.py`, `engine.py`, `event_first.py`) is very compact. Leave it
alone unless you are already changing it, and then reformat the function you
touch. `join_queue.py`, `previews.py` and `library_scans.py` show the intended
style.

## How it is put together

A Windows desktop program in Python 3.12 and Tk. `TapeCut.cmd` runs it from
source; `src/event_first.py` is the entry point of the installed program.

| Folder | Holds |
|---|---|
| `src/` | the program. Plain modules that import each other by name, not a package |
| `tests/` | the tests. `tests/__init__.py` puts `src/` and `tools/` on the path |
| `tools/` | scripts run by hand; each adds `src/` to its path |
| `packaging/` | `build_msi.py`, used by `build_windows.ps1` |
| `models/` | the starter event models that ship with the program |
| `lib/`, `reviews/`, `dist/`, `.build/` | ignored by git: packages, the user's data, build output |

`engine.ROOT` is the repository folder from source and the bundled files when
installed; `models/`, `lib/` and `reviews/` are found from it.

The parts of the program, all in `src/`:

| Part | Files |
|---|---|
| Main window (events, cut list) | `event_first.py` (`Workspace`), on top of the older `app.py` (`App`) |
| Tape library and its background queue | `tape_library.py`, `library_scans.py`, `tape_progress.py` |
| Player and timeline | `player.py`, `tape_timeline.py`, `tape_grid.py`, `previews.py` |
| Scan and cut suggestions | `engine.py`, `transitions.py`, `grouping.py`, `motion.py`, `sensitive.py`, `look.py` |
| START and END | `trim.py`, `trim_ui.py` |
| Metadata and highlights | `metadata.py`, `metadata_ui.py`, `highlight_editor.py`, `kodi_nfo.py` |
| Export | `engine.py` (`export`, `copy_parts`), `stream_export.py`, `tape_export.py`, `batch.py`, `queue_ui.py` |
| Joined tapes | `tapes.py`, `tape_join.py`, `join_ui.py`, `join_queue.py`, `carry_edits.py` |
| Saved tape edits (.tapecut) | `sessions.py` |
| Faces, dates, titles | `face_finder.py`, `people_ui.py`, `date_reader.py`, `date_stamp.py`, `metadata_ai.py`, `mobileclip.py`, `ai_setup.py` |
| Training (also used by the program) | `learn_events.py`, `manual_events.py` |
| Tools run by hand (`tools/`) | `learn_titles.py`, `local_ai_batch.py`, `resourcespace.py`, `compare_review.py`, `check_recovery.py`, `benchmark_device.py` |
| Build | `build_windows.ps1`, `packaging/build_msi.py`, and the packaged self-test in `smoke_windows.py` |

### Where data lives

From source, everything is in `reviews/` beside the code and models are in
`lib/`. Installed, the program is in `%LOCALAPPDATA%\Programs\TapeCut` and the
data is in `%LOCALAPPDATA%\TapeCut\reviews` and `...\models`, so an update or
uninstall never touches it (`engine.CACHE`, `engine.AI_DIR`).

Each capture's files share a name made from its path, size and modification
time (`engine.base`), so a changed capture simply has none:

| File | Holds |
|---|---|
| `.npz` | the scan: 8 measurements a second and the sound level |
| `.json`, `.tuned.json` | the cut rows: time, Event / Shot / Ignore, why, reviewed |
| `.trim.json` | START and END |
| `.metadata.json` | titles, dates, people and so on per event and shot, and highlights |
| `.faces.npz`, `.look.npz`, `.dates.json` | faces; places and clothes; date readings |
| `.event-vectors.npz`, `.suggestions.json` | picture fingerprints and title suggestions |
| `.grid.npz`, `.summary.json`, `.preview.mkv` | picture grid, library counts, preview copy |

Also in the cache: `library.json` and `.tapelibrary` files (lists of paths),
`people.json` (names per tape), `queue.json` (export approvals),
`tape-notes.json`, and `resourcespace.json` (server settings and API key, never
in git).

## Decisions that still hold

- **Events first.** A tape is cut into events; shots inside an event are
  optional. Fresh scans suggest event cuts only.
- **Classic TapeCut is retired**, but `Workspace` still inherits from the
  classic `App` in `app.py`. Classic-only code there can go as it is touched.
- **Export copies the video without re-encoding.** Cuts land on the next
  keyframe: within half a second for MPEG captures, later for MP4 devices that
  space keyframes seconds apart. A clip that has no keyframe to start on is
  re-encoded exactly (`engine._copy_then_encode`). Highlights are always
  re-encoded (H.264, AAC) so they play on phones.
- **Virtual tapes instead of joined files.** A joined tape is a small
  `.tapejoin` file listing its pieces (`tapes.py`). Nothing is re-encoded except
  an event that crosses a join. A tape is an ordered list of pieces, not a pair.
- **Background work runs one job at a time** on the library's worker: event
  scans first, then face, date, places and preview-copy jobs
  (`Catalog.pending`, `Catalog.tasks`). Full-file joins have their own worker.
- **A date keeps a two-digit year** (MM/DD/YY). `kodi_nfo.iso_date` reads 50 and
  up as 19xx.
- **Licence:** PolyForm Noncommercial 1.0.0. InsightFace was left out on purpose
  because its models are non-commercial only; YuNet and SFace may be
  redistributed. The picture model (MobileCLIP-S0) is under Apple's research
  licence, so it is never shipped: each user downloads it and accepts the
  licence. `THIRD-PARTY.md` lists what the installer bundles.

## The AI features

All optional. Each stays disabled when its packages or models are missing.

- **Faces** (`face_finder.py`): YuNet finds faces in one frame every 2 seconds;
  SFace turns each into a 128-number vector. Faces under 36 px are skipped.
  Faces are grouped per tape; two faces in the same frame are never the same
  person. A name is suggested only when one named person clearly leads
  (`SAME_NAME` 0.45, `CLEAR_LEAD` 0.05), and never for a group under 4 faces.
  A face's saved time is 1 second before the frame it was found in
  (`FRAME_DELAY`): FFmpeg's `fps=1/2` gives the middle frame of each 2-second
  slot. Saved times keep that meaning so old scans stay valid.
- **Dates** (`date_reader.py`, `date_stamp.py`): RapidOCR reads the date a
  camcorder burned into the picture, just after each event and shot starts and
  every 10 seconds. An event's date needs two agreeing frames. Many tapes have
  no stamps.
- **Places and clothes** (`look.py`): for telling events apart the way a person
  does. The same clothes on both sides of a cut means the same day, and a
  background that comes back means the same event. It needs the face scan.
- **Titles** (`metadata_ai.py`): MobileCLIP ranks built-in captions and offers
  titles from the user's own similar-looking events, with no training step.
- **Event model** (`grouping.py`, `learn_events.py`): a small linear model
  chooses which detected changes are events. A starter model ships in
  `models/`; a user's own trained model in the cache is preferred.
- **Models** are downloaded by `ai_setup.py` from their publishers and checked
  against SHA-256 fingerprints fixed in the code. If the site's certificate
  cannot be checked, the download is retried without that check; the
  fingerprint still has to match.

## Preview copies

Large or high-definition captures are slow to play because every jump decodes
ten seconds from the keyframe before it. A preview copy (`previews.py`) is the
same video at the size the player shows (400x300, 24 fps, a keyframe every half
second), made per capture from the library and only when the user chooses.
Only the player and the small still pictures read it. Export, the event scan,
faces, dates and titles always read the original. TapeCut suggests a copy once
per capture, when a capture taller than 576 lines is scanned or a jump took 2.5
seconds or more. `.mpg` and `.mpeg` files are never checked, so people with only
VHS captures never see the suggestion.

Measured on a 4-minute 1080p file: the copy took about 14 seconds to make and
is 20 MB; a jump took 0.7 s from the original and 0.35 s from the copy.

## Building and releasing

`.\build_windows.ps1` (x64 Python 3.12) builds the program with PyInstaller,
runs the packaged self-test, and writes the MSI to `dist/` with `packaging/build_msi.py`.
Run it from a PowerShell window or with `powershell -File`: redirecting its
output inside PowerShell 5.1 turns PyInstaller's progress messages into errors.
Set the version in `packaging/build_msi.py`.

The MSI is marked as needing no administrator approval (the word count in
its summary, set in `build_msi.py`), because it installs only into the user's
own folders. Through 0.2.5 it lacked the mark and Windows asked every time.
Updating from one of those versions asks once more, to remove the old copy;
that prompt names a file under `C:\WINDOWS\Installer`, not TapeCut.

Three things in `build_msi.py` belong together, and each was learned from a
broken update (0.2.6 and 0.2.7, never released to users). Test an installer
change as an update from both an old and a current version before releasing:

- The old version is removed before any file is written
  (`RemoveExistingProducts` at 1450). Written first, the new files could not
  replace ones installed with administrator rights, and `TapeCut.exe` was left
  at 0 bytes.
- Every file that carries a version is listed with it (`file_version`).
  Listed without one, a DLL loses to the copy on disk, Windows skips it, and
  the removal of the old version then deletes that copy.
- `REINSTALLMODE=amus` writes every file on an update, as a second guard.

A newer MSI replaces an older one. The installer has no pages of its own, so it
starts TapeCut when it finishes and TapeCut says it is installed
(`event_first.installed_message`).

## Known problems and limits

- The installer is unsigned, so Windows warns about an unknown publisher.
- Two cuts between the same two keyframes export, but the second clip starts at
  the next keyframe.
- Joining is for MPEG captures only (`tape_join.CAPTURE_SUFFIXES`) and assumes
  both captures have sound.
- After a join, previews and copied events use each capture's own sound timing,
  so sound after a seam can be tens of milliseconds from the re-encoded result.
- The export queue and the join queue last for one run of the program.
- `trim.detect` can miss flat grey tails and long blue VCR screens, and its END
  can cut real picture after a blank stretch.
- Face matching puts present-day names on much older footage of look-alike
  relatives. Treat names on tapes far from the named ones as suggestions.
- The preview copy and the event scan each read the whole capture. Making the
  copy in the same FFmpeg run as the scan would save one read.
- The People, Metadata and join windows use a preview copy that exists but do
  not suggest one.
- Not yet tried on a real PC: the certificate retry in the model download, and
  the slow-playback suggestion on a genuinely slow file.

## Ideas for later

- A birth year per person, to rule out matches before birth and prefer
  references of the right age.
- "Patch from another capture": find dropouts in one capture, find the same
  stretch in a second capture of the tape, and join on shot cuts.
- A phone-friendly copy of whole events (event files keep the original MPEG-2,
  which phones cannot play).
