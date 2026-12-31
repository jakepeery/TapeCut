import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from join_queue import JoinQueue, SAVED, FAILED, CANCELED, SAVING, WAITING


class Process:
    def __init__(self):
        self.killed = threading.Event()
    def poll(self):
        return 1 if self.killed.is_set() else None
    def kill(self):
        self.killed.set()


def join():
    capture = SimpleNamespace(rate=30, frames=900)
    return SimpleNamespace(left=capture, right=capture, out_frame=600, in_frame=300)


def wait(queue, count, timeout=5):
    done = []
    end = threading.Event()
    for _ in range(int(timeout*100)):
        done += queue.finished()
        if len(done) >= count:
            return done
        end.wait(.01)
    raise AssertionError(f'Only {len(done)} of {count} jobs finished')


class JoinQueueTests(unittest.TestCase):
    def test_runs_in_order_and_reports_results(self):
        order = []
        def renderer(j, target, progress, started):
            progress('Saving 50%')
            order.append(target.name)
            if target.name == 'bad.mkv':
                raise ValueError('encoder broke')
        queue = JoinQueue(renderer)
        self.addCleanup(queue.shutdown)
        a = queue.add(join(), 'a.mkv')
        b = queue.add(join(), 'bad.mkv')
        wait(queue, 2)
        self.assertEqual(order, ['a.mkv', 'bad.mkv'])
        self.assertEqual((a.state, b.state), (SAVED, FAILED))
        self.assertIn('encoder broke', b.error)
        self.assertFalse(queue.busy())
        self.assertAlmostEqual(a.length, 40.0)

    def test_duplicate_target_is_refused_while_open(self):
        gate = threading.Event()
        queue = JoinQueue(lambda *a, **k: gate.wait(5))
        self.addCleanup(queue.shutdown)
        self.addCleanup(gate.set)
        queue.add(join(), 'Tape 2 joined.mkv')
        with self.assertRaises(ValueError):
            queue.add(join(), Path('TAPE 2 JOINED.mkv'))

    def test_cancel_waiting_and_running(self):
        running = threading.Event()
        def renderer(j, target, progress, started):
            process = Process()
            started(process)
            running.set()
            if not process.killed.wait(5):
                raise AssertionError('never killed')
            raise ValueError('FFmpeg stopped')
        queue = JoinQueue(renderer)
        self.addCleanup(queue.shutdown)
        first = queue.add(join(), 'one.mkv')
        second = queue.add(join(), 'two.mkv')
        self.assertTrue(running.wait(5))
        self.assertEqual((first.state, second.state), (SAVING, WAITING))
        queue.cancel(second)
        self.assertEqual(second.state, CANCELED)
        queue.cancel(first)
        done = wait(queue, 2)
        self.assertEqual({j.state for j in done}, {CANCELED})
        self.assertEqual(first.error, '')

    def test_shutdown_stops_everything(self):
        started_event = threading.Event()
        def renderer(j, target, progress, started):
            process = Process()
            started(process)
            started_event.set()
            process.killed.wait(5)
            raise ValueError('stopped')
        queue = JoinQueue(renderer)
        jobs = [queue.add(join(), f'{n}.mkv') for n in range(3)]
        self.assertTrue(started_event.wait(5))
        queue.shutdown()
        self.assertTrue(all(j.state == CANCELED for j in jobs))


if __name__ == '__main__':
    unittest.main()
