"""Write seekable Matroska clips from a single stream-copy pass."""
import csv
import subprocess
import tempfile
from contextlib import ExitStack

def stream_parts(command, folder, cuts, log):
    import av
    # Give the demuxer a seekable file. Reading large MPEG pictures directly
    # from a Windows pipe can lose packets during stream probing. The spool is
    # NUT, not Matroska: Matroska drops decode times, and H.264 with B-frames
    # (MP4 captures) then cannot be written back out.
    args=command+['-f','nut','pipe:1']
    rows=[]
    start=0.
    end=0.
    with tempfile.TemporaryFile(dir=folder) as spool:
        subprocess.run(args,stdout=spool,stderr=log,check=True)
        spool.seek(0)
        with av.open(spool,format='nut') as source, ExitStack() as files:
            output=None
            for pkt in source.demux():
                if not pkt.size:continue
                if pkt.pts is None:raise ValueError('Missing timestamp during stream copy')
                t=float(pkt.pts*pkt.time_base)
                split=(len(rows)<len(cuts) and pkt.stream.type=='video' and
                       pkt.is_keyframe and t>=cuts[len(rows)])
                if output is None or split:
                    if output is not None:
                        files.close()
                        rows.append((name,start,t))
                        start=t
                    name=f'part{len(rows):05d}.mkv'
                    handle=files.enter_context((folder/name).open('xb'))
                    output=files.enter_context(av.open(handle,'w',format='matroska'))
                    streams={stream.index:output.add_stream_from_template(stream) for stream in source.streams}
                # Some streams give packets no duration; the part then ends at its last timestamp.
                end=max(end,t+float((pkt.duration or 0)*pkt.time_base))
                offset=round(start/pkt.time_base)
                pkt.pts-=offset
                if pkt.dts is not None:pkt.dts-=offset
                pkt.stream=streams[pkt.stream.index]
                output.mux(pkt)
            if output is not None:rows.append((name,start,end))
    with (folder/'segments.csv').open('w',newline='') as csvfile:
        csv.writer(csvfile).writerows(rows)
