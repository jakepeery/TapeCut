"""Export events from a virtual tape (see tapes.py).

Events that sit inside one piece are stream-copied straight from that piece's
source capture, exactly like an ordinary tape. Only an event that crosses a seam
is re-encoded, and it uses the same frame-exact filters as a joined-file render
(tape_join.render), including the piece's audio delay, so sound stays in sync
across the seam.

FFmpeg is never given an output path. On the owner's PC Windows will not let it
create files, so every output is opened here and handed over as a file handle.
"""
import subprocess
from pathlib import Path

import tapes
from engine import ff, copy_parts

AUDIO = 48000


def tape_parts(path, spans, folder, log):
    """Write one part file per (start, end) span in tape seconds, in order.

    Returns [(file, actual start, actual end)] in tape seconds. Consecutive spans
    inside the same piece are copied in a single pass.
    """
    tape = tapes.load(path)
    tape.check()
    offsets = tape.offsets()

    groups = []  # [kind, piece index or None, [(start, end), ...]]
    for start, end in spans:
        inside = tape.between(start, end)
        if len(inside) == 1:
            index = tape.pieces.index(inside[0][0])
            # Only spans that follow each other share one pass: skipped clips leave gaps.
            if groups and groups[-1][0] == 'copy' and groups[-1][1] == index and groups[-1][2][-1][1] == start:
                groups[-1][2].append((start, end))
            else:
                groups.append(['copy', index, [(start, end)]])
        else:
            groups.append(['encode', None, [(start, end)]])

    parts = []
    for number, (kind, index, members) in enumerate(groups):
        if kind == 'encode':
            start, end = members[0]
            target = folder / f'part{len(parts):05d}.mkv'
            with target.open('xb') as handle:
                encode_span(path, start, end, handle, log, target_name=target.name)
            parts.append((target, start, end))
            continue
        piece = tape.pieces[index]
        group_start, group_end = members[0][0], members[-1][1]
        local_start = piece.start + (group_start - offsets[index])
        local_end = piece.start + (group_end - offsets[index])
        times = [start - group_start for start, _ in members[1:]]
        work = folder / f'.piece{number}'
        work.mkdir()
        for file, a, b in copy_parts(piece.path, local_start, local_end, times, work, log):
            target = folder / f'part{len(parts):05d}.mkv'
            file.rename(target)
            parts.append((target, group_start + a, group_start + b))
        work.rmdir()
    return parts


def _span_filters(tape, start, end):
    """FFmpeg inputs and filters that rebuild [start, end) of the tape frame by frame."""
    rate = tape.rate
    args, filters, labels = [], [], []
    for i, (piece, local, seconds, _) in enumerate(tape.between(start, end)):
        first = round(local * rate)
        count = round(seconds * rate)
        # Seek two seconds early, then trim exactly on the video clock.
        seek = max(0, first - round(2 * rate))
        skip = first - seek
        args += ['-ss', float(seek / rate), '-t', float((first + count - seek) / rate) + .5, '-i', piece.path]
        # A positive delay plays this piece's sound later: read earlier samples.
        begin = max(0, round(skip * AUDIO / rate) - round(piece.audio_delay_ms * AUDIO / 1000))
        size = round(count * AUDIO / rate)
        filters += [
            f'[{i}:v:0]fps={rate}:start_time=0,trim=start_frame={skip}:end_frame={skip + count},setpts=PTS-STARTPTS[v{i}]',
            f'[{i}:a:0]aresample={AUDIO}:async=1:first_pts=0,aformat=channel_layouts=stereo,'
            f'atrim=start_sample={begin}:end_sample={begin + size},asetpts=PTS-STARTPTS,'
            f'apad=pad_len={AUDIO // 8},atrim=end_sample={size}[a{i}]',
        ]
        labels.append(f'[v{i}][a{i}]')
    filters.append(f'{"".join(labels)}concat=n={len(labels)}:v=1:a=1[v][a]')
    return args, filters


def _run(cmd, handle, log, name):
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    with Path(log).open('ab') as err:
        result = subprocess.run(cmd, stdout=handle, stderr=err, creationflags=flags)
    if result.returncode:
        raise ValueError(f'Could not encode {name} across the tape join. See {log}')


def encode_span(path, start, end, handle, log, target_name='event'):
    """Re-encode one event that crosses a seam into an MKV written to `handle`.

    Matches joined-file exports: H.264 (CRF 16) keeping the field order, FLAC audio.
    """
    from tape_join import probe
    tape = tapes.load(path)
    args, filters = _span_filters(tape, start, end)
    fields = probe(tape.pieces[0].path).fields
    field = {'top first': ['-x264-params', 'tff=1'], 'bottom first': ['-x264-params', 'bff=1']}.get(fields, [])
    from tape_join import FLAC_BLOCK
    # Even FLAC blocks: see tape_join.render (a seek can start on a 2-sample scrap).
    filters.append(f'[a]asetnsamples=n={FLAC_BLOCK}:p=0[flac]')
    cmd = ff('-v', 'error', *args, '-filter_complex', ';'.join(filters), '-map', '[v]', '-map', '[flac]',
             '-c:v', 'libx264', '-preset', 'veryfast', '-crf', 16, *field, '-c:a', 'flac',
             '-f', 'matroska', '-fd', 1, 'fd:')
    _run(cmd, handle, log, target_name)


def encode_highlight(path, dst, start, end, log):
    """Encode a highlight that crosses a seam, with the same settings as other highlights."""
    tape = tapes.load(path)
    args, filters = _span_filters(tape, start, end)
    filters[-1] = filters[-1].replace('[v][a]', '[joined][a]')
    filters.append('[joined]yadif=deint=interlaced,format=yuv420p[v]')
    cmd = ff('-v', 'error', *args, '-filter_complex', ';'.join(filters), '-map', '[v]', '-map', '[a]',
             '-c:v', 'libx264', '-preset', 'veryfast', '-crf', 18, '-c:a', 'aac', '-b:a', '160k',
             '-movflags', '+frag_keyframe+empty_moov+default_base_moof', '-f', 'mp4', 'pipe:1')
    tmp = Path(dst).with_suffix('.partial')
    with tmp.open('xb') as out:
        _run(cmd, out, log, Path(dst).name)
    import av
    with av.open(str(tmp)) as video:
        if next(video.decode(video=0), None) is None:
            raise ValueError(f'No picture in {Path(dst).name}. See {log}')
    tmp.rename(dst)
