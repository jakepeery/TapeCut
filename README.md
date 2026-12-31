# TapeCut

TapeCut turns digitized home movies (VHS, Hi8 and other tapes) into one video
per event, with titles, dates and the people in each. It runs on your own
Windows PC: no video leaves it, and your original captures are never changed
or deleted.

Free for family, friends and any other noncommercial use. See
[LICENSE.md](LICENSE.md) and [THIRD-PARTY.md](THIRD-PARTY.md).

## Getting started

1. **Install.** Download the newest `TapeCut-…-windows-x64.msi` from
   [Releases](https://github.com/jakepeery/TapeCut/releases/latest) and run it.
   TapeCut opens when the install is done, and is in the Start menu afterwards.
   It installs just for you, with no administrator approval, and includes everything it needs. A newer installer
   replaces the old program and keeps your tapes' edits. Windows may warn that the installer is from an unknown publisher:
   choose **More info**, then **Run anyway**.
2. **Add your tapes.** In **Tape library**, add the video files from your capture
   device: MPEG (.mpg), MP4, MOV, MKV, AVI or TS. TapeCut scans each one, which
   takes a few minutes per tape.
3. **Check the events.** Open a tape. TapeCut suggests where each event starts,
   using a model trained on one family's tapes, and finds the real start and end
   of the recording. Drag the dividers, split or merge events, and press **Grid**
   to see the whole tape as pictures. Press **F1** for the illustrated guide.
4. **Add details.** **Metadata** (Ctrl+M) gives each event a title, date,
   place, people and categories. Set **Skip on export**, or title an event
   "Delete Me", to leave it out.
5. **Export.** Each event becomes its own video in a new folder, and TapeCut
   never deletes anything. If you added details, it also writes `metadata.csv`
   and a Kodi `.nfo` file beside each video.

### Optional AI features

**Help > Download AI models** adds:
- reading the date that camcorders burn into the picture (no download needed);
- finding faces and suggesting names once you have named someone a few times;
- title suggestions learned from your own titles, and better event suggestions.

The models download from the people who publish them, and you accept their
licences. The picture model (MobileCLIP) is under Apple's research licence, so
read it before ticking that box. Everything runs on your PC: a graphics card
makes it faster but is not needed.

To scan many tapes in one go, select them in the **Tape library** and choose
**Scans and preview**. They run one at a time while you keep working, and the
**Scans** column shows what each tape has. When naming people, click a face to see it in
the video with a yellow box round it.

### Large or high-definition videos

HD videos (from a phone or a newer camera) play and scrub slowly, because
TapeCut has to decode a lot of picture for every jump. For any such video you
can make a **preview copy**: select it in the **Tape library** and choose
**Scans and preview > Make preview copy**. TapeCut then plays the small copy
instead, which is quick. It takes about as long as scanning the tape and uses
about 290 MB per hour of video. Exports, faces and dates still use the
original, so nothing you save loses quality. TapeCut offers this once when it
sees a video is HD or notices that it loaded slowly. **Remove preview copy** in
the same menu deletes the copy, never the video.

### Good to know

- **Cut points:** export copies the video without re-encoding, so each clip starts on the
  nearest keyframe at or after the cut. For MPEG captures that is within half a second.
  Some MP4 capture devices space keyframes several seconds apart, so their cuts can land
  a few seconds late.
- **Speed:** a 2-hour tape scans in a few minutes. Faces and dates take
  several more minutes per tape, and less with a graphics card.
- **Exports:** keep about as much free space as the capture itself.

## Run from source

Install 64-bit Python 3.12 (with Tk, pip and the py launcher), then double-click
**TapeCut.cmd**. The first launch downloads the pinned libraries into `lib`,
including FFmpeg. For the AI features run
`py -3.12 src/ai_setup.py --packages faces pictures` (read the picture model's licence
first). Code changes take effect when you restart TapeCut. Reviews stay in the
ignored `reviews` folder.

`.\build_windows.ps1` (x64 Python
3.12) builds the MSI, runs a self-test and writes the installer to `dist`. Notes
for anyone changing the code are in [docs/notes.md](docs/notes.md), and the full guide to the
event workspace is in [docs/guide.md](docs/guide.md).

## Reference

The sections below describe each part in detail. Some describe the classic
review screen, which the event workspace has replaced; the ideas still apply.

## Open, save and share sessions

Local reviews autosave on this PC. **File → Save tape edits** (Ctrl+S) creates a separate .tapecut file for the selected tape and switches to editing that file. It contains trim limits, cut times, actions, pending checks, grouping mode and Events only. It excludes media, absolute paths, models and queue approvals. An asterisk marks unsaved changes. **Save tape edits as** (Ctrl+Shift+S) makes another version. **Return to local review** opens the regular autosaved review.

Send the .tapecut file and an exact copy of the original MPG or joined MKV. Sessions reveal the source filename and editing decisions. Choose **Open tape edits** (Ctrl+Shift+O). TapeCut looks beside the session and among previously opened tapes, or you can locate a renamed copy. It checks the recording using SHA-256. Verification and scanning may take time. Recipients can review and export without optional AI models. The grouping toggle stays locked to the saved mode while working in a session.

To compare an ordinary saved review against previously fitted models, run `py -3.12 tools/compare_review.py "path to recording.mpg"` in the development folder. It needs the optional vision dependencies and fitted models. It writes comparison reports under reviews without retraining. Any suggestion includes ignored and pending candidates. Event and shot counts include active cuts only. Matches allow three seconds in either direction.

## Review a tape

1. Choose **Open tapes**. Select multiple MPG files with Ctrl or Shift for a sequential batch. Switch between completed scans using the top menu. Copy network captures to a local drive first if desired.
2. Start with **Events only** in the list filter. Select a time to prepare up to five seconds on either side. Press **Play** or Space with the list focused. The orange line is the proposed cut. Drag the timeline to pause and scrub. Left and Right step through the 24 fps preview. Up and Down select adjacent suggestions.
   - **Replay** restarts the window. **Loop** repeats it. **Preview volume** sets playback loudness for the main player and both preview windows. **Mute** silences the local preview. Neither setting changes exported audio. **Compare** shows the frames one second before and after the boundary.
   - **To cut** jumps to the marker. **Set cut here** moves it to the current playhead and saves immediately. Preview frames are sampled. Export still uses the original MPEG keyframes.
3. Change the selected boundary using **Event** to start a new event, **Shot** to split within the current event, or **Ignore** to keep the footage continuous. Ignoring a boundary never deletes footage. Use **All suggestions** to revisit ignored cuts. Use the time buttons for 1/8-second adjustments or **Add cut** to enter a missed time.
4. Choose **Export tape** and select a destination with space for the entire capture plus a little overhead. The checkbox beside Export controls whether to omit shot splits. The list filter only changes the view. Exports run one capture at a time. Check index.csv for requested and actual split times and decoder.log for errors.

If Windows denies FFmpeg permission to create the segment list, TapeCut automatically retries with its in-app PyAV writer. This uses a temporary file on the destination drive and requires free space of about 2.1 times the original capture size. The temporary file closes automatically. The decoder log records both the first error and the retry result. No Windows administrator privileges are required for a writable output folder.

Each export creates one timestamped folder per tape. Videos sit side by side, named with the tape and event title or a fallback such as Event 001. Extra highlight MP4s and split shots have numbered suffixes. A .5 suffix marks a continuation. Selecting both parts orders the first before the continuation. They retain separate timelines and export folders, so check for overlap or gaps at the join. The app never stitches the files or assumes an event ends there.

## Storage and duplicates

After all copies have finished, choose **Find duplicates** and select the common parent folder or drive. The read-only search includes nested MPG and MPEG files. It groups equal-sized nonempty files by SHA-256. Use **Find visual overlaps** for repeat transfers and partial copies. Wait until copying is finished before relying on the results.

### Compare separate transfers

After copying is complete, select **Find visual overlaps** below the cut list and choose the common parent folder. The first pass reads each MPG or MPEG file recursively. Later runs reuse small fingerprints under reviews. This scan does not edit, delete or upload media. On a large collection it can take a while. Let it finish before closing the app.

Results show approximate start times in each capture, overlap length and how many one-second samples matched. Select a row and compare the beginning, middle and end. Check both ends of each source separately for unique footage. A match can cover only part of a file. The comparison can include exact duplicates.

The matcher averages six cropped brightness maps per second, normalizes contrast and votes for time offsets using similar frame patterns. It verifies sustained agreement and correlated picture changes. It targets changing sequences of at least 24 seconds. Static footage, large crops, speed drift and short clips can be missed. Repeated titles or similar scenes can produce false matches. Boundaries are approximate. Only use these suggestions for review.

Allow roughly the size of the source collection for a full export. TapeCut remembers the last destination on this computer and shows estimated output size and free space before each export. Sources and exports can be on separate drives.

## Detection and limits

FFmpeg decodes at reduced resolution. At eight samples per second the detector compares block colors, brightness, contrast, surrounding motion, signal gaps and audio levels. A strong change in both sound and picture can suggest a new event. Lesser changes suggest a shot or default to Ignore. Candidates within three seconds compete for a single marker. No timestamps, cloud model or GPU are required.

These are guesses. Fast pans, flashes and tape damage can trigger extra cuts. Similar-looking restarts can be missed. The detector cannot identify people or occasions. Check the estimated START and END points before exporting. Previews assume 4:3 and can be inaccurate on damaged recordings. The intended source is an MPEG-2 program stream with a continuous timeline.

Exports copy the first video and optional first audio stream to MKV without recompression. FFmpeg splits at available keyframes, so fine adjustments may produce the same cut. Check the resulting playback and timing before archiving. Incomplete exports may leave a partial folder. Keep the originals.

## Local data and development

The ignored reviews folder holds recent absolute paths, feature arrays and edits keyed by path, size and modification time. Moving a source triggers a new scan. Back up reviews separately to retain decisions. Preview frames are held in memory. The scan reads audio blocks directly from FFmpeg. Preview playback uses a short local WAV file removed on normal shutdown. Avoid sharing the working folder with private data. Share a clean clone or git archive instead.

Run tests with `py -3.12 -m unittest discover -s tests -t .` after setup. To pre-scan from a terminal, run py -3.12 src/engine.py followed by quoted MPG paths. Open the same paths in the app to review. The scan cache is reusable when tuning suggest() in engine.py. Saved decisions override new suggestions.

### Check against manual edits

Choose **Compare manual edits**. Select the source drive containing MPG captures, then the folder of edited MP4 references. The comparison is read-only. It reuses cached fingerprints and runs the shot detector for matching sources. The report at reviews/manual-comparison.csv is replaced on each run. It includes unmatched references with empty capture fields. Close the previous report before starting.

Times are in seconds. For a match within three seconds of an edited clip edge, the delta column gives the nearest active automatic cut minus the estimated manual boundary. Positive values mean later. A blank delta means there was no eligible edge or no proposed cut. The estimates have about one-second resolution. Check the images and span before interpreting the numbers. Multiple transfers may match the same reference. Manual edits can include titles, transitions and multi-shot sequences. This tool does not train a model or change your review choices.

## Event grouping

After scanning, turn on **Use tuned event grouping** to review a locally fitted model. Turning it on displays active shots and events. Export groups shots by their shared filename prefix. Only check Events only beside Export if you want to combine shots. Switching grouping modes leaves that checkbox unchanged. The two modes save independent edits. A tuned review starts from the original automatic candidates, so existing manual adjustments in the ordinary review do not carry across. A saved tuned review takes precedence over later retraining.

The model compares picture and audio statistics across 5, 25 and 60 seconds on each side of a candidate. It also considers abrupt changes, silence and spacing. A regularized linear model adjusts the score based on examples. The threshold favors recall. A burst of candidates within 20 seconds of a stronger event is grouped under that event. Unselected active cuts remain available as shots. A previously ignored change can be promoted. Review the result before exporting. This method cannot identify the subject of an event or determine whether a performance should stay intact.

### Fit a local model

The training data, fitted weights and comparison report stay under the ignored reviews directory. To train on another machine, first scan the local tapes, use the manual comparison report to verify their corresponding clip ranges, then create reviews/event-training.json with one entry per source. Example using two internal transitions in seconds

    {
      "Example": {
        "path": "F:/Captures/Example.mpg",
        "start": 5,
        "end": 3600,
        "edges": [[1800], [2700, 2702]]
      }
    }

Use start and end for the outer limits of the edited material. Each inner array is one transition. Give either a shared cut or the end of one clip and the start of its successor. Include all internal transitions over the labeled span. The remaining candidates in the span are treated as ordinary shots. Do not include a tape with large unknown gaps as if it were fully labeled.

Run py -3.12 src/grouping.py reviews/event-training.json in the project folder. This replaces reviews/events.json and reviews/event-comparison.csv. A hit requires an event within three seconds of either annotated endpoint. Only one prediction can match each transition. The first and last three seconds of the labeled span are excluded to avoid counting outer trims. Original compares the existing Event labels. Tuned uses all examples. Other tapes only refits the weights and threshold without the evaluated tape. Use an unseen recording to measure generalization after tuning.

### Highlight motion

Select the tape and grouping mode first, then press **Highlight motion**. The check looks at active scene changes and picture-plus-audio changes in the current review. It decodes up to three seconds on each side at 30 fps. It compares the peak change to surrounding movement and searches for image details that line up after a horizontal or vertical shift. It leaves gaps, low-detail frames, unreadable previews and manual cuts alone.

**Possible motion** in the list shows the flagged cuts in amber. This is advisory. The shot and event settings stay active and export normally. Choose Ignore to remove a false positive, or choose Shot or Event to confirm a cut. Either decision is saved and removes that item from the flagged list. The list advances to the next flag. **Hide highlights** removes the highlights without changing any decisions. Switching tapes, switching grouping modes or closing TapeCut clears the flags. Local measurements remain cached for the next check.

The check can miss severe motion blur or mistake a cut between similar views for continuous movement. It does not establish that two recordings belong to the same event.

## Export queue

1. Review a tape. Choose the grouping mode and set the Events only export checkbox. Choose **Approve for queue** to store a snapshot. Approval does not export anything.
2. Switch tapes in the top menu and repeat. Approving the same path again replaces its entry after confirmation. An edit to the approved review changes the pending item to Review. Approve it again to update its cuts. Changing the export checkbox alone does not update a queued snapshot.
3. Open **Queue** and check clip counts and settings. Select an entry for its source path and status. **Remove from queue** only removes the entry. Source files and exports are untouched.
4. Choose **Export ready tapes**, pick a destination and check the combined space estimate. Allow at least 5% headroom. Leave TapeCut running and the PC awake. **Pause after tape** finishes the current export and leaves the remaining items ready.
5. Ready items persist in reviews/queue.json across restarts. A source with changed size or modification time fails the check. A failed item does not block later tapes. Select it to see details. Inspect any partial output before reopening and approving a failed or interrupted tape. Completed jobs do not run again automatically.

Run a single instance of TapeCut. Review data, approvals and queue history are local to this installation.


### Cuts after fast movement

When loading a review, TapeCut looks for fast motion followed by a steadier picture with a persistent color, brightness or contrast change. It checks the original frames around each candidate for an abrupt break in image alignment. This second pass runs in both grouping modes and caches its results beside the scan. Use **After motion** in the list to inspect the new Event suggestions. **Possible motion** is a separate advisory check for continuous movement.

New suggestions respect existing markers within one second. Moving a recovered cut or setting it to Ignore is remembered. These are candidates, not proof of a recording change. A previously approved queue entry keeps its original snapshot. Approve again to include new suggestions.

### Change several cuts together

Ctrl-click individual rows, Shift-click a range, or press Ctrl+A with the list focused to select all visible rows. Choose **Event**, **Shot** or **Ignore** to update the selection in one save. Rows hidden by the current filter are left alone. The preview title shows the selection count. Select just one row to adjust timing. Ignoring a boundary joins the adjacent material and does not remove footage.


## START and END

Click the START / END range above the cut list. TapeCut automatically detects solid blue at the edges, including adjacent silent black padding. It checks individual frames near each boundary. Interior blue screens are retained. If no confident blue edge is found, the corresponding marker stays at the tape limit. Review automatic limits, particularly when a transfer includes intentional blue titles or sound over blue.

Choose Preview beside either marker and drag the timeline to the frame you want. Use Set marker here, the 0.125 second buttons, or enter a time in seconds or H:MM:SS.sss. Auto trim restores the detected limits. Full tape disables trimming. Save range applies to both review modes for this capture. Reapprove pending exports after changing a range. Older queue entries without saved limits still export the full tape until reapproved.

Cuts outside the range appear as Outside in All suggestions and remain editable. Automatic cuts within 0.2 seconds of either marker are treated as the same boundary. A range can be exported as a single clip. Exports copy the original streams, so the first decodable video frame depends on keyframe spacing and the last frame can vary with MPEG timing. The original file remains untouched.

## Review a missed transition

Select a cut and choose Review gap to see the interval up to the next visible cut, or select two rows to set both ends. The upper slider jumps through the entire interval. The player below provides precise scrubbing, arrow-key frame stepping and playback in short windows. Choose Add event here or Add shot here to insert a marker without moving adjacent cuts. Existing markers, including ignored ones, must remain one second apart. Use All suggestions to reclassify a marker already present at that time.

## Optional local MobileCLIP experiment

The comparison runs separately from review and export. It requires Python 3.12, the usual TapeCut dependencies and cached scans for at least two tapes in reviews/event-training.json. Each tape name maps to a path, start and end in seconds, and edges (one list of acceptable timestamps per manual transition).

Install the optional runtime with `py -3.12 -m pip install --target lib/inference --no-deps onnxruntime-directml==1.24.4 tokenizers==1.0.1 flatbuffers packaging protobuf sympy mpmath huggingface_hub pyyaml tqdm filelock fsspec httpx httpcore h11 anyio certifi idna typing_extensions colorama`. Get the [MobileCLIP-S0 ONNX files](https://huggingface.co/Xenova/mobileclip_s0/tree/757d59c9c6870a76a4b0306f05f5061bca15c39f) and review the license. Put LICENSE, tokenizer.json, onnx/vision_model.onnx and onnx/text_model.onnx directly in lib/mobileclip without subfolders.

Run `py -3.12 src/mobileclip.py` to compare the original grouping against seven additional visual features using DirectML. Each candidate uses samples 3, 10, 30 and 60 seconds away on each side, clipped to the available range. The comparison keeps the original candidate generator for consistency. Other tape excludes the evaluated tape from training. Both tapes measures fit on the training data. Each manual transition can match once within three seconds of either endpoint.

The local reviews folder contains cached vectors and regenerated mobileclip-*.csv reports. The shots report uses the combined fit and gives proposed times before keyframe rounding. Edit reviews/categories.json and rerun to rank different labels on the manual intervals. Samples cluster around cuts and labels are unverified. Save corrections in a separate copy. Use `py -3.12 benchmark_device.py` to run a separate GPU and CPU timing test on 96 frames. No uploads are performed.

## Learning from event edits

**Review → Find more events** checks the existing suggestions for possible events. The **Possible events** filter shows additional suggestions inside START and END, skipping confirmed decisions and existing events. Choose Event to accept a suggestion or Shot or Ignore to dismiss it. The check itself leaves exports unchanged. It keeps the primary suggestions and also considers lower scores and events as close as five seconds apart. **Find more cuts** separately checks for short signal gaps, subtle changes between steady images and bursts of motion.

The tuned checkbox uses the expanded standard model when available, falling back to the earlier model. Find more events uses the expanded MobileCLIP model when installed. The first visual scan takes longer and caches vectors. Models and reviews remain local. The source bundle needs a trained standard model for event checks.

In TapeCut, check START and END and review every event in that range. Use Review gap to add missing events. Select **Save event example…** when finished. This stores one confirmed example per capture under reviews/examples. Saving again replaces that example. Shot and Ignore decisions are unnecessary. You can confirm a continuous recording with zero internal events. No export is needed.

For an archive of clips cut by hand in an earlier edit, run `py -3.12 src/manual_events.py <folder>` to rebuild reviews/manual-events.json. This importer understands the observed uncompressed Premiere projects and compares the other MP4s to visual fingerprints of local captures. Review manual-alignment.csv for weak matches and contained previews. A preview entirely inside another event is excluded. Check these local files before training on a different archive. Each source filename must be unique.

Run `py -3.12 src/learn_events.py --vision` to retrain using the archive and confirmed examples. Omit --vision for standard grouping only. A confirmed example supersedes a matching archive filename. Revisit a changed source before training. The two optional models and reports stay in reviews/ and leave the current GUI model, saved reviews, and exports untouched.

- expanded-results.csv compares models. Held out excludes every file for the tape under test, including .5 and numbered parts. Pilot only trains on 13 and 16 using the new project references. Training fit reuses the reference examples and cannot estimate performance on new tapes.
- expanded-boundaries.csv identifies misses, unavailable candidates and extra event suggestions. Each transition can match once within three seconds of either edited endpoint. The five-second columns are a sensitivity check. File joins are excluded. The comparison uses the pilot candidate detector before separate post-motion recovery.
- expanded-categories.csv ranks the editable category list per reference event. The sampled frames cluster around possible cuts. Review labels before sharing. This workflow does not identify people or upload media.

## Looking for missed recording changes

Choose **Find more cuts** after opening a tape. This optional pass uses the current review and the existing scan, so no second video decode is needed. It checks quick changes in texture, color, brightness, sound and motion, including picture dropouts. The tool keeps existing decisions and looks at least two seconds from current or previously detected positions.

New proposals appear as **Check**. They stay out of exports until explicitly marked Event or Shot. Ignore dismisses a check. Use **Priority checks** for a shorter list, **All pending checks** for maximum coverage and **All extra cuts** to revisit decisions. Adjust timing before accepting a check. The pending filters advance when you make a decision. Run the check separately for each grouping mode.

Run `py -3.12 tools/check_recovery.py` to recreate reviews/cut-recovery.csv and reviews/cut-volume.csv from the manual archive. The comparison credits each reference once within three seconds of either endpoint. It checks availability of nearby proposals, independently of event classification. The detector was tuned on these captures. Other suggestions can include valid shots because the references cover events only.
