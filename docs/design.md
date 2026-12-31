# TapeCut design sketches

The four mockups the event workspace was built from. The pictures, dates and
numbers in them are illustrations, not real tapes. The app has moved on in
places; the [guide](guide.md) describes what it does today.

Organize a collection of VHS and Hi8 tapes around events. A user can approve and export a complete event without opening the scene editor. Prefer surfacing extra candidates over missing recording changes, especially after fast motion. Preserve lower-confidence suggestions for review. Never change approved decisions silently.

### 1. [Tape library](mockups/library.png)

One row per physical tape, with thumbnail, sources, duration, event count, review progress and status. Expand to inspect linked files. A .5 suffix usually means a capture continued after a software limit. Suggest the pairing, allow manual ordering and confirmation, and distinguish repeated digitizations from continuations. Support search, status filters and resume. Run scene detection in the background while another tape is open.

### 2. [Event editor](mockups/event-editor.png)

Event thumbnails and durations on the left, playback and split/merge controls in the center, editable metadata and MobileCLIP suggestions on the right. A zoomable whole-tape timeline shows trim limits, events and file joins. A join can fall inside an event. Support events across different physical tapes too. Keep the scene list behind **Edit scenes**.

### 3. [Scene editor](mockups/scene-editor.png)

Scope the timeline to one event. Allow frame adjustment, loop, split, merge, add, multi-select and recovery of missed cuts. Show inherited metadata and per-field overrides. Let users mark a favorite and independently choose individual export. Editing the scene selection should preserve the complete parent event.

### 4. [Review join](mockups/file-join.png)

Compare the last retained frame on the left and the first retained frame on the right. Show suggested overlap and blue-screen trims with independent handles, frame steps and reset. Preview audio and video across the join, with adjustable loop length. Confirm whether to keep one event or start another. Preserve both originals. Flag uncertain matches and missing footage for manual review.
