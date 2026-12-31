"""Download TapeCut's optional AI models from the people who publish them.

TapeCut works without these. With them it can read camcorder dates, find and name
faces, and suggest titles and events from what the pictures show. The models are
not shipped with TapeCut: each user downloads them from the original publisher,
so the publisher's licence is between them and that user. Every file is checked
against a known SHA-256 fingerprint, so a changed or broken download is refused.

  py -3.12 src/ai_setup.py                    show what is installed
  py -3.12 src/ai_setup.py --packages faces   install the AI packages (running from
                                          source) and the face models
  py -3.12 src/ai_setup.py pictures           the picture model, after reading its licence

In the app: Help > Download AI models.

Reading dates needs only the packages: RapidOCR carries its own text models.
"""
import argparse
import hashlib
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from engine import AI_DIR, ROOT

CHUNK = 1 << 20

# The packages the AI features import, pinned to versions known to work, listed
# in requirements-ai.txt (the installer build reads the same file). Installing
# them is only for running from source: the installer includes them.
PACKAGES = [line.strip() for line in (ROOT / 'requirements-ai.txt').read_text().splitlines()
            if line.strip() and not line.startswith('#')]

OPENCV_ZOO = 'https://github.com/opencv/opencv_zoo/raw/main/models/'
MOBILECLIP = 'https://huggingface.co/Xenova/mobileclip_s0/resolve/757d59c9c6870a76a4b0306f05f5061bca15c39f/'

GROUPS = {
    'faces': dict(
        title='Faces (find and name people)',
        licence='YuNet: MIT. SFace: Apache 2.0. From the OpenCV model zoo.',
        link='https://github.com/opencv/opencv_zoo',
        files=[
            (OPENCV_ZOO + 'face_detection_yunet/face_detection_yunet_2023mar.onnx',
             'faces/face_detection_yunet_2023mar.onnx', 232589,
             '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4'),
            (OPENCV_ZOO + 'face_recognition_sface/face_recognition_sface_2021dec.onnx',
             'faces/face_recognition_sface_2021dec.onnx', 38696353,
             '0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79'),
        ]),
    'pictures': dict(
        title='Picture model (title suggestions, places and clothes)',
        licence="Apple MobileCLIP-S0, under Apple's Machine Learning Research Model licence, "
                'which limits use to research. Read it before downloading.',
        link='https://huggingface.co/apple/MobileCLIP-S0',
        files=[
            (MOBILECLIP + 'LICENSE', 'mobileclip/LICENSE', 2671,
             '18e4e6b95d7272051fabdad125ba0467549c181ef20b7fa0eafbac3825471483'),
            (MOBILECLIP + 'tokenizer.json', 'mobileclip/tokenizer.json', 2224081,
             '72ed5c96db5729294468543e4bc75fce14ca63f58e37300290189ba1c1e52b85'),
            (MOBILECLIP + 'onnx/vision_model.onnx', 'mobileclip/vision_model.onnx', 45543630,
             '17d3c037b1d488c10c50e09f6009ea5a198caef4e0e8f4ea5617b7cb2d067ac0'),
            (MOBILECLIP + 'onnx/text_model.onnx', 'mobileclip/text_model.onnx', 169807789,
             'f6e9bd5742bfc515889e901634d8a2ff2a57fab8564e4ad3760e800b1a51b77c'),
        ]),
}


def missing(group, folder=None):
    """Files of a group that are not downloaded yet. A file of the right size counts as there."""
    folder = folder or AI_DIR
    return [entry for entry in GROUPS[group]['files']
            if not (folder / entry[1]).is_file() or (folder / entry[1]).stat().st_size != entry[2]]


def open_url(url, urlopen=urllib.request.urlopen):
    """Open a download, even on a computer that cannot check the site's certificate.

    A tester's download stopped with "certificate verify failed: certificate has
    expired" (2026-12-30). Python checks sites against the certificates Windows has
    stored, and an out-of-date one there, a wrong clock, or security software that
    re-signs traffic makes the check fail although the site is fine. In that case
    the download is tried again without the check. That is safe here because
    download() refuses any file that does not match its SHA-256 fingerprint, which
    is fixed in this file: a wrong or altered file is never kept, whoever sent it.
    """
    try:
        return urlopen(url)
    except urllib.error.URLError as exc:
        if not isinstance(exc.reason, ssl.SSLCertVerificationError):
            raise
    return urlopen(url, context=ssl._create_unverified_context())


def explain(exc):
    """A download error in words a family member can act on."""
    if isinstance(exc, urllib.error.HTTPError):
        return f'The download site answered with an error ({exc.code}). Try again later.'
    if isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError)):
        return f'Could not reach the download site. Check the internet connection and try again. ({getattr(exc, "reason", exc)})'
    if isinstance(exc, OSError):
        return f'Could not save the download. {exc}'
    return str(exc)


def download(group, progress=print, folder=None, opener=open_url):
    """Download the missing files of a group, checking each one's fingerprint.

    A file is written as <name>.part and renamed only after its fingerprint
    matches, so a broken download never looks finished.
    """
    folder = folder or AI_DIR
    todo = missing(group, folder)
    total = sum(entry[2] for entry in todo)
    done = 0
    for url, name, size, expected in todo:
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + '.part')
        digest = hashlib.sha256()
        with opener(url) as response, open(partial, 'wb') as out:
            while True:
                chunk = response.read(CHUNK)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                progress(f'{target.name}: {done * 100 // max(total, 1)}% of {total // CHUNK} MB')
        if digest.hexdigest() != expected:
            partial.unlink()
            raise ValueError(f'{target.name} did not match its fingerprint. Nothing was kept; try again later.')
        partial.replace(target)
    return len(todo)


def install_packages(progress=print):
    """Install the AI packages into lib/inference. Only possible when running from source."""
    if getattr(sys, 'frozen', False):
        raise RuntimeError('The installed TapeCut already includes the AI packages.')
    command = [sys.executable, '-m', 'pip', 'install', '--target', str(ROOT / 'lib' / 'inference'),
               '--no-deps', '--only-binary=:all:', *PACKAGES]
    progress('Installing AI packages…')
    subprocess.run(command, check=True)


def status():
    lines = []
    for group, info in GROUPS.items():
        left = missing(group)
        lines.append(f"{info['title']}: {'installed' if not left else f'{len(left)} files to download'}")
    return lines


class SetupWindow:
    """Help > Download AI models: pick what to download, read the licences, watch progress."""

    def __init__(self, parent):
        import threading
        import tkinter as tk
        import webbrowser
        from tkinter import ttk
        self.window = window = tk.Toplevel(parent)
        window.title('TapeCut   /   Download AI models')
        window.transient(parent)
        window.resizable(False, False)
        frame = ttk.Frame(window, padding=16)
        frame.pack(fill='both')
        ttk.Label(frame, wraplength=520, justify='left',
                  text='These are optional. They are downloaded from the people who publish them and '
                       'stay on this computer; no video ever leaves it. Reading camcorder dates needs no download.'
                  ).pack(anchor='w', pady=(0, 12))
        self.choices = {}
        self.boxes = {}
        for group, info in GROUPS.items():
            left = missing(group)
            size = sum(entry[2] for entry in left) // CHUNK
            var = tk.BooleanVar(window, value=False)
            self.choices[group] = var
            box = ttk.Checkbutton(frame, variable=var,
                                  text=info['title'] + (f'   ({size} MB)' if left else '   (installed)'))
            box.pack(anchor='w')
            self.boxes[group] = box
            if not left:
                box.state(['disabled'])
            ttk.Label(frame, text=info['licence'], wraplength=500, foreground='#555').pack(anchor='w', padx=(24, 0))
            link = ttk.Label(frame, text=info['link'], foreground='#0a66c2', cursor='hand2')
            link.pack(anchor='w', padx=(24, 0), pady=(0, 10))
            link.bind('<Button-1>', lambda _, url=info['link']: webbrowser.open(url))
        self.status = ttk.Label(frame, text='Tick what you want, then choose Download.', wraplength=520, justify='left')
        self.status.pack(anchor='w', pady=(4, 8))
        buttons = ttk.Frame(frame)
        buttons.pack(fill='x')
        self.start = ttk.Button(buttons, text='Download', command=lambda: threading.Thread(
            target=self.run, daemon=True).start())
        self.start.pack(side='right')
        ttk.Button(buttons, text='Close', command=window.destroy).pack(side='right', padx=6)

    def show(self, text):
        self.window.after(0, lambda: self.status.configure(text=text) if self.window.winfo_exists() else None)

    def run(self):
        chosen = [group for group, var in self.choices.items() if var.get()]
        if not chosen:
            return self.show('Tick what to download first.')
        self.window.after(0, lambda: self.start.state(['disabled']))
        try:
            for group in chosen:
                download(group, self.show)
                self.window.after(0, lambda g=group: self.installed(g))
        except Exception as exc:
            self.show(f'Download stopped. {explain(exc)}')
        else:
            self.window.after(0, self.finished)
        self.window.after(0, lambda: self.start.state(['!disabled']))

    def installed(self, group):
        """Mark a group as installed in the list, so it is plain what is done."""
        if not self.window.winfo_exists():
            return
        self.choices[group].set(False)
        self.boxes[group].configure(text=GROUPS[group]['title'] + '   (installed)')
        self.boxes[group].state(['disabled'])

    def finished(self):
        """Tell the user plainly that the download is complete (asked for by testers).

        The models are looked for each time a window that uses them opens, so
        TapeCut does not need restarting.
        """
        if not self.window.winfo_exists():
            return
        from tkinter import messagebox
        self.status.configure(text='Download complete. The models are ready to use.')
        messagebox.showinfo('Download complete', 'The AI models are downloaded and ready to use.\n\n'
                            'Open Metadata on a tape to find faces or suggest titles, or select tapes in '
                            'the Tape library and choose Scans and preview.', parent=self.window)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('groups', nargs='*', help='model groups to download: ' + ', '.join(GROUPS))
    parser.add_argument('--packages', action='store_true', help='install the AI packages (source only)')
    args = parser.parse_args()
    unknown = set(args.groups) - set(GROUPS)
    if unknown:
        parser.error('unknown group: ' + ', '.join(sorted(unknown)))
    if args.packages:
        install_packages()
    for group in args.groups:
        if group == 'pictures':
            print(GROUPS[group]['licence'], GROUPS[group]['link'])
        download(group)
    print('\n'.join(status()))
