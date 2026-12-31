# TapeCut guide

How to use the event workspace: the tape library, events, metadata, highlights,
export and joining split captures. The README has the short version. Notes for
people changing the code are in [notes.md](notes.md), and the original design
sketches are in [design.md](design.md).

### Getting started

1. In **Tape library**, use **Add captures** to register files locally, then **Scan selected** to analyze them one at a time. Open another ready capture while scans run. Clear the waiting list to drop pending work. The active scan runs to completion. The library remembers paths, duration, event counts and scene counts across launches. The waiting list lasts for one run.
2. Double-click a capture. **Events** shows each event’s start, end and duration. **Edit event** keeps the selected event active as you scrub the tape. Fresh scans create event cuts only. Older shot cuts are inactive in the preview, including when you open an older session. To create a new scene manually, use **Cut list → Add cut** or select a suggestion and choose **Shot**. Only explicitly added scenes appear in the scene count. **Merge with previous** ignores the shared cut and uses the previous event’s metadata. **Find events** reviews possible additional boundaries one at a time. Choose **New event**, **Same event** or **Skip**. Skipping leaves the suggestion undecided.
3. **Export events** writes one full video per event plus any marked highlights. **Approve events** saves the same choices for the queue. **Cut list** still supports older shot edits. Unchecking **Export events only** there splits the full videos into shots.
4. Use **File → Save tape edits as** before experimenting to separate edits from local review data. Changes can still invalidate a queued approval. Keep the original session separately.

### Organize separate libraries

In **Tape library → Library**, choose **New library** for an empty collection, **Save selected as library** for the highlighted rows, or **Save library as** for a copy of the list. Choose a new .tapelibrary filename. **Open library** switches collections and **Return to Default** restores the original list. Each library remembers its own recent tapes, sort, export destination, queue and last saved edit file. **Open selected** loads multiple tapes into the dropdown. Use the **Export** column to approve tapes, then click **Export checked** to review the queue, choose a destination and start the batch.

### Batch export

**Scanned** means detection is complete. It does not authorize export. Click the box in **Export** or press Space on a focused row to check or uncheck it. **Check selected** approves multiple scanned tapes and skips completed exports. The currently open tape uses the edits on screen. Other recordings use the original grouping mode and local autosaved edits. Open a separate .tapecut edit file or tuned review first and click **Approve events** to queue that version.

Successful exports show **Exported** after restarting. Click a row for its output location. Editing an approved version changes its status to **Review**. To repeat a completed export, check it individually and confirm. Failed jobs stay out of the next batch until checked again. Completion reflects exports recorded by TapeCut in the current library. Earlier direct exports and files moved outside TapeCut are not tracked automatically.

The .tapelibrary file automatically stores the recording paths on this computer. Local edits belong to the recording, so including the exact same capture in two libraries shares its local review. For a separate version, **File → Save tape edits** creates a .tapecut file for the current recording, including highlights, metadata, trim and cut decisions. Open it with **File → Open tape edits**. Startup restores the latest library and its last saved edit file when available. A missing recording falls back to the library. No video data is copied by either save command.

### Watch while adding metadata

Dates and categories are optional. Enter dates as MM/DD/YY. TapeCut also accepts 7/4/1994 and saves it as 07/04/94. Leave uncertain dates blank for later research. Existing freeform dates stay intact until edited.

Separate categories with commas. Each library remembers the spelling of categories from applied edits. Type part of a name, then click a match or use the arrow keys and Enter. Escape hides suggestions. Keep typing to add a new category.

Open **Metadata** to play the selected event or shot. Use **Play**, **Pause**, **Restart** or the 10- and 30-second skip buttons. Drag **Full clip** to jump anywhere within the selection, then use the upper scrubber for fine adjustments. Space toggles playback when the list has focus. Selecting a different row keeps your draft fields. **Apply changes** saves the edits for all rows together.

### Save a highlight

In **Events** or **Edit event**, scrub to the beginning of a memory and click **Mark start**. Scrub forward in the same event and click **Save end**. Repeat for more clips. The gold bars below the thumbnails show the saved ranges. **Highlights…** opens the selected event with a full event timeline. Drag the thumbnails to choose a moment, then fine-tune on the scrubber below the video, up to five seconds on either side. Use **Set start here**, **Set end here** and **Save highlight**. Type an optional **Title** to name the clip, such as *First steps*. Each title must be unique on the tape, ignoring capital letters and extra spaces, because it becomes the filename. Select an existing range to edit or remove it. Each range must fit inside one event. If a later edit crosses a highlight, fix the row marked **Check** before approving or exporting.

**Export events** and the queue put all videos directly in one timestamped folder per tape. For example, a tape named Tape 1 with an event titled Christmas Morning and an untitled second event could produce these files.

```text
Tape 1 - 20261224-183000/
    Tape 1_Christmas Morning.mkv
    Tape 1_Christmas Morning_Opening presents.mp4
    Tape 1_Christmas Morning_Highlight 002.mp4
    Tape 1_Event 002.mkv
```

A titled highlight is named after its title. An untitled highlight is numbered by its place in the event. Repeated titles get a numeric suffix such as (2). Windows filename restrictions affect only the filename. The metadata CSV retains the original title. Manual shot exports add a numbered Shot suffix for events split into multiple clips.

TapeCut stream-copies the event at nearby keyframes and encodes the selected ranges separately as H.264 with AAC when audio is present. Highlights inherit the event metadata in the CSV. A titled highlight uses its own title in the **Title** column, and **Event title** keeps the event's. They are saved with local metadata or the portable session and never become event training examples. Changes require a fresh queue approval.

### Adjusting an event boundary

Select an event to preview its opening, or click **Preview start** or **Preview end**. The orange line marks the boundary with up to five seconds of the source on each side. Scrub or use the arrow keys, then choose **Set start here** or **Set end here**. Moving a shared cut changes both adjacent events and keeps the metadata with the cut. For the very first start or final end, confirm the change in **Save range**.

The whole-tape timeline shows events above highlights. Manually added shot dividers appear along the lower edge. The thumbnail strip between them samples each visible event. Zoom in with the mouse wheel to see more frames from a shorter stretch or reveal very short events. Frames load in the background and stay in a limited memory cache.

Drag the thumbnails or time ruler to scrub without grabbing a cut. When zoomed in, hold the drag near either edge to scroll. Move closer to the edge to go faster, or back toward the middle to stop. Drag the horizontal scrollbar beneath the thumbnails, right-drag or Shift-scroll to pan while zoomed in. **Fit** shows the entire tape again. Drag a divider on either row to move the cut. Release to apply or press Esc during the drag to cancel. Shot dividers stay within their event and cannot cross other shots. The footage stays in chronological order.

In the main view, releasing the playhead selects the event at that time. To keep one event selected, double-click it or choose **Edit event**. Use **Back 5 s**, **Back 10 s** or **Back 30 s** to jump back. For example, scrub into the previous event, fine-tune with the arrow keys and choose **Set start here**. The previous event ends exactly where this one starts. **Set end here** adjusts the next event’s start. Leave at least one second in both events. **Split event here** creates another event inside the selected one. Divider edits take effect on release even if you later close the editor.

With the event list focused, use **↑ / ↓** to change events, **← / →** to step through the preview, and **Enter** to set the boundary. The preview stays in place after small adjustments. Scene cuts and ignored suggestions can be crossed. A scene stays at its original time and inherits from its new parent. An exact match becomes a single event opening. Other event boundaries cannot be crossed.

### Finding the real START and END

The export range window (**Set export range**) shows the whole tape as a strip above the player, drawn from the scan: blue is the capture card's no-signal screen, dark is black, teal is picture, and the white line is the sound level. Drag along the strip to see a frame anywhere in the tape; let go to load the player there. Drag the green START or red END marker on the strip to move it. Under the player, **Set START here** and **Set END here** use the frame on screen, and the ±0.125 s buttons and arrow keys fine-tune it. Code: `trim_ui.TapeOverview`.

### Sorting and selecting tapes

The library stores a small local `.summary.json` file alongside each scan. Duration covers the entire capture. Counts reflect the original local review inside START and END. Tuned reviews and separate sessions keep their own decisions. Older scans and changed cuts or trim limits refresh in the background from cached analysis. A changed recording requires a new scan.

Click any library column heading to sort. Click again to reverse the order. The column and direction are saved locally across restarts. Missing values stay at the bottom. The sort stays active as scans finish. With the table focused, **Ctrl+A** selects all visible tapes, including rows below the scroll area. In the search box it selects the search text.

### Seeing what you have edited, and notes for later

The **Edits** column shows how far each tape has got, read from its saved review: **—** (not started), **2013 cuts** (only hand-cut sections imported from an older edit, see `manual_events.py`), **Cuts edited** (cuts or START/END changed in TapeCut, no titles), **Titled 12/15** (events with a title), and **✓ Looks done** (START/END set and every event titled). Sort by it to put the least-done tapes first. The details line under the list says the same in words.

Select one or more tapes and click **Notes…** (or double-click the **Plan / notes** cell) to give them a plan and a note. Plans are **Edit now**, **Later** (long plays and concerts to come back to), **Upload whole** (no cutting needed) and **Finished**. The note shows in the list and in full on the details line. Notes follow the tape into every library (`tape-notes.json` in the cache). The filter has **To edit** (not done and not set aside as Later, Upload whole or Finished), **Started**, **Looks done** and one entry per plan.

### Removing tapes from the library

Select one or more rows in **Tape library** and click **Remove from library** or press **Delete**. They stay removed after a restart; each library keeps its own list in `library-hidden.json` in its cache folder. **Restore removed** brings them all back, or use **Add captures** to bring back one. Removal cancels waiting scans for those rows. A running scan finishes. Original files, saved edits, the open review and export approvals stay intact.

### Joining split captures

Select either half in **Tape library → Join tapes**. With one selected, TapeCut finds the other by name: `Tape 2.mpg` then `Tape 2.5.mpg`, and `Tape 46.5.mpg` then `Tape 46.6.mpg` (parts .5 to .9), and `Tape 28.mpg` then `Tape 28_1.mpg` (a later capture of the rest of the tape, _1 to _4; `tape_join.part_of`). Or select any two captures from one folder; they are joined in name order, and the join check still compares the overlap before anything is saved. No library scan is required. For a confident match TapeCut prepares the preview automatically. Press **Play** to watch the looping ten-second preview. Use **Save joined tape** to save the join as a virtual tape. It is instant: nothing is re-encoded, and the new tape is scanned and opened. **Save as one video file** still makes a full re-encoded MKV in the background, for when one shareable file is wanted. The orange marker shows the seam. **Compare** shows a second on each side. Close to leave both files separate.

To adjust the join, enter times as H:MM:SS.mmm or use the frame buttons. **Stop before** is the first excluded frame in part 1. **Start at** is the first included frame in part 2. The stills show the last and first retained frames. The linked buttons move both points by the same frame count. Uncheck **Move both frame points together** to change one side. Typed times always change just that field.

**Audio delay** moves part 2 sound by up to 250 ms in either direction. Positive plays it later. **Reset to initial points** restores the suggestion. A correction larger than one frame requires explicit review. Use **Preview and check sync** after each adjustment. Failed previews can be played for diagnosis. Export is disabled until the current settings pass. If automatic detection fails, set both times yourself. The check still requires enough shared picture and sound to establish continuity. True gaps cannot be exported through this workflow. Adjustments last until the window closes.

**Save joined video** makes a new full-length MKV using H.264 video and FLAC stereo audio at 48 kHz. This re-encodes the video. Choose a destination with ample free space. The join removes only the repeated interval, keeping the outside ends intact.

#### Virtual tapes

A joined tape is saved as a small `.tapejoin` file that lists its pieces: each source capture, the frames used from it and the audio delay the join check found. `tapes.py` explains the format. TapeCut treats the `.tapejoin` path like any recording, so reviews, trims, metadata, highlights, sessions and approvals all work on it. Moving or replacing a source capture makes the tape show as Missing. If the drive letter changes, TapeCut looks for the captures beside the `.tapejoin` file.

Reading media goes through two helpers in `tapes.py`. `seek_input` opens the right source at the right time for short reads such as previews, thumbnails and boundary checks. `spans` splits longer reads, such as scans, playback and export, by piece. Export (`tape_export.py`) stream-copies every event that sits inside one piece straight from its original capture. An event or highlight that crosses a seam is re-encoded with the same frame-exact filters and audio delay as a joined-file render. That takes seconds instead of the 15 to 20 minutes a full joined file needs, and uses no extra disk space.

Known limits: previews, scans and stream-copied events use each capture's own sound timing, so audio after a seam can be up to the join's delay (tens of milliseconds) away from the re-encoded result. Each piece of a re-encoded event is rounded to whole frames, so it can be one frame shorter than requested. Tested on synthetic captures and on a real seam.

In **Tape library** a joined tape's captures are nested under it, collapsed behind an arrow. Click the arrow to see their file details. Hiding the joined tape for the session shows its captures as normal rows again.

#### Saving joined video files in the background

Saved joins wait in a queue and encode one at a time. Each one appears at the top of **Tape library** with its progress, such as *Saving 42%* and then *Checking seam*. Keep reviewing, scanning or setting up more joins while they run. When a join passes validation, its row becomes the new tape and a background scan starts. When the whole batch is saved and scanned, TapeCut opens the new tapes, the first one in view and the rest in the tape dropdown. It never closes the tape library to do this. While the library is open, the new tapes are selected with a note, and they open once the library is closed. It also waits while another window is open, a scan or export is running in the main window, or a saved tape edit file has unsaved changes. Opening a different tape yourself cancels the automatic open.

A failed join stays in the list. Select it to read the reason. To stop a waiting or saving join, or to clear a failed row, select it and press **Delete**. TapeCut asks before closing while joins are waiting or saving. Closing stops them and keeps no partial file. The queue lasts for one run, so queue the joins again after a restart. Switching libraries waits until the queue is empty. Edits on the separate captures are carried over to the joined tape (`carry_edits.py`), for both a saved tape and a full video file: cuts (or the automatic suggestions of a scanned but unedited capture), the trim (START from part 1, END from the last part), event and shot metadata, and highlights with titles (a repeated title gets " (2)"). Anything inside the removed overlap is left out, and a highlight that runs into it keeps the part that remains. If part 2's first event began in the overlap and has its own details, it gets an event cut at the join point; matching details stay one event. Existing files for the joined tape are never replaced, the originals' edits are untouched, and a problem only adds a note to the status line. Not carried: approvals, sessions, date readings and faces. Originals remain unchanged.

Finding the overlap runs searches in order. The first compares sound in the last four minutes of part 1 and the first four minutes of part 2. If that fails, the second compares the one-per-second picture fingerprints of both whole files, the same cached fingerprints **Find visual overlaps** uses. It finds overlaps of any length and overlaps broken up by skips. Each matching stretch, latest first, is then checked with sound and frames exactly like the first search. Latest first keeps as much of part 1 as possible. If pictures line up but the sound disagrees with them (one capture's sound drifted from its picture, usually after dropouts), the frames are lined up exactly and each part keeps its own sound; the window explains this, and the join is saved after the user watches it. If even the pictures cannot be lined up, manual review starts inside the latest picture match instead of at the end of part 1. **Try another spot** moves the join 30 s earlier in the overlap and previews again. A tape whose fingerprints are not cached yet adds a few minutes to the first search.

`tape_join.py` searches four minutes on each side, retries 60 and 24 seconds for short overlaps, checks alignment in multiple audio windows and independently matches changing frames. It refines a coarse sound match at 48 kHz near the seam. Both the preview and final export must match continuous footage from the first source across the seam with no detected frame shift and at most 2 ms of measured audio offset per side. This measures local continuity. Absolute lip sync and drift across the full tape require separate checks. A failed check can mean silence, a static shot, a different capture, missing footage or a longer overlap. No automatic fallback removes footage. `join_ui.py` hosts the review window and `join_queue.py` runs saved joins on their own worker thread so encodes never block previews or scans. Multi-source sessions remain future work.
