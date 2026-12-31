"""Build a Windows source bundle from an explicit allowlist, excluding private data."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ROOT=Path(__file__).resolve().parent
# Every module the app imports, including ones imported inside functions.
# Every program file, so a new module is never left out of the ZIP. Tests,
# scratch scripts and build tools stay out.
LEAVE_OUT={'share_build.py','build_msi.py','benchmark_device.py'}
FILES=(['TapeCut.cmd','TapeCut-guide.png','requirements.txt','requirements-ai.txt','LICENSE.md','THIRD-PARTY.md','README.md']
       +sorted(p.name for p in ROOT.glob('*.py') if not p.name.startswith('test_') and p.name not in LEAVE_OUT)
       +sorted('models/'+p.name for p in (ROOT/'models').glob('*.json')))

START="""TapeCut for Windows  |  Quick start

1. Extract this entire ZIP to a writable folder on your PC.
2. Install 64-bit Python 3.12 with Tk, pip and the Windows Python launcher.
3. Double-click TapeCut.cmd. The first launch needs internet to install
   the video and interface libraries. Keep the console open while using TapeCut.
4. Use File > Open tapes for an MPG recording, or File > Open session for
   a .tapecut edit file. Place the original recording beside the session
   or locate an exact copy when prompted. The first scan may take a while.
5. Press F1 for the illustrated guide. File > Save session as lets you
   send an edited copy back without changing the original recording.

This package has no recordings or saved reviews. It includes a starter event
model trained on one family's tapes, so suggested events work from the start. Imported sessions retain the saved cut decisions.
Use a folder with space for at least two copies of your tape for exports.
"""

def build():
    file=ROOT/'reviews'/'TapeCut-Windows-source.zip'
    file.parent.mkdir(parents=True,exist_ok=True)
    with ZipFile(file,'w',compression=ZIP_DEFLATED) as z:
        z.writestr('TapeCut/START HERE.txt',START)
        for name in FILES:z.write(ROOT/name,'TapeCut/'+name)
    return file

if __name__=='__main__':print(build())
