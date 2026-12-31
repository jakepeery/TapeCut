"""Background queue for full-length joins. One encode runs at a time, off the UI pool."""
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from batch import key
from tape_join import render

WAITING, SAVING, SAVED, FAILED, CANCELED = 'Waiting', 'Saving', 'Saved', 'Failed', 'Canceled'


class JoinJob:
    def __init__(self, number, join, target):
        self.number = number
        self.join = join
        self.target = Path(target)
        self.state = WAITING
        self.note = 'Waiting to save'
        self.error = ''
        self.process = None
        self.canceled = False
        self.future = None

    @property
    def length(self):
        j = self.join
        return float((j.out_frame+j.right.frames-j.in_frame)/j.left.rate)

    @property
    def open(self):
        return self.state in (WAITING, SAVING)


class JoinQueue:
    """Tk-free so it can be tested. The library polls finished() from the UI thread."""

    def __init__(self, renderer=render):
        self.renderer = renderer
        self.pool = ThreadPoolExecutor(1, thread_name_prefix='join')
        self.jobs = []
        self.lock = threading.Lock()
        self.count = 0
        self.done = []

    def add(self, join, target):
        target = Path(target)
        if any(j.open and key(j.target) == key(target) for j in self.jobs):
            raise ValueError('That file is already waiting to be saved. Choose another name.')
        self.count += 1
        job = JoinJob(self.count, join, target)
        self.jobs.append(job)
        job.future = self.pool.submit(self._run, job)
        return job

    def _run(self, job):
        with self.lock:
            if job.canceled:
                return
            job.state, job.note = SAVING, 'Saving 0%'

        def progress(text):
            job.note = text

        def started(process):
            with self.lock:
                job.process = process
                if job.canceled:
                    process.kill()
        try:
            self.renderer(job.join, job.target, progress=progress, started=started)
            job.state, job.note = SAVED, 'Saved'
        except Exception as exc:
            if job.canceled:
                job.state, job.note = CANCELED, 'Canceled'
            else:
                job.state, job.note, job.error = FAILED, 'Failed', str(exc)[-450:]
        finally:
            job.process = None
            with self.lock:
                self.done.append(job)

    def cancel(self, job):
        with self.lock:
            if not job.open:
                return
            job.canceled = True
            if job.state == WAITING:
                job.future.cancel()
                job.state, job.note = CANCELED, 'Canceled'
                self.done.append(job)
            elif job.process and job.process.poll() is None:
                job.note = 'Stopping…'
                job.process.kill()

    def cancel_all(self):
        for job in list(self.jobs):
            self.cancel(job)

    def finished(self):
        """Jobs that ended since the last call."""
        with self.lock:
            done, self.done = self.done, []
        return done

    def dismiss(self, job):
        if not job.open and job in self.jobs:
            self.jobs.remove(job)

    def pending(self):
        return [j for j in self.jobs if j.open]

    def busy(self):
        return bool(self.pending())

    def shutdown(self):
        """Stop everything and wait for the worker so no partial file is left behind."""
        self.cancel_all()
        self.pool.shutdown(wait=True, cancel_futures=True)
