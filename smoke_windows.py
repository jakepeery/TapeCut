"""Offline check of the packaged UI and media tools, using only a test pattern."""
from pathlib import Path
import subprocess
import tempfile
import tkinter as tk
import sys
import traceback

def check_ai_packages():
    """The AI features need these packages in the build, the starter event model and
    the licence files; the models themselves are downloaded later by each user."""
    import engine
    import onnxruntime  # noqa: F401
    import cv2  # noqa: F401
    import rapidocr_onnxruntime  # noqa: F401
    import tokenizers  # noqa: F401
    for name in ('models/expanded-Standard.json','LICENSE.md','THIRD-PARTY.md','requirements-ai.txt'):
        if not (engine.ROOT/name).is_file():raise RuntimeError('Missing '+name)


def run(app_class, **options):
    """Build the app with options, close it, then check FFmpeg, scanning and export."""
    import engine
    from batch import Batch
    from stream_export import stream_parts
    import av
    report=Path.cwd()/'TapeCut-self-test.txt'
    try:
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            module=sys.modules[app_class.__module__]
            engine.CACHE=module.CACHE=folder
            # Keep the library and classic review data out of the user's real reviews folder.
            for name in ('app','tape_library','batch'):
                if name in sys.modules:sys.modules[name].CACHE=folder
            module.Batch=lambda:Batch(folder/'queue.json')
            root=tk.Tk()
            root.withdraw()
            app=app_class(root,**options)
            root.update()
            app.close()
            if not (engine.ROOT/'TapeCut-guide.png').is_file():raise RuntimeError('Missing guide')
            clip=folder/'sample.mpg'
            with clip.open('wb') as out:
                subprocess.run(engine.ff('-v','error','-f','lavfi','-i','testsrc2=size=320x240:rate=25:d=5',
                                         '-c:v','mpeg2video','-g',1,'-f','mpeg','pipe:1'),stdout=out,check=True)
            engine.scan(clip,lambda _:None)
            rows=[dict(t=2.5,mode='Shot',why='Manual')]
            target=engine.export(clip,rows,folder,False,(0,4.5))
            clips=list(target.rglob('*.mkv'))
            if len(clips)!=2:raise RuntimeError('Incomplete test export')
            with (folder/'log').open('wb') as err:
                stream_parts(engine.ff('-v','error','-i',clip,'-c','copy'),folder,[2.5],err)
            for item in clips+list(folder.glob('part*.mkv')):
                with av.open(str(item)) as container:next(container.decode(video=0))
            check_ai_packages()
        report.write_text('PASS: UI, guide, FFmpeg, scan, split, PyAV, playback, AI packages and starter model')
    except Exception:
        report.write_text(traceback.format_exc())
        raise SystemExit(1)
