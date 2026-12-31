"""Model downloads are checked by fingerprint and never leave a broken file behind."""
import hashlib
import io
import tempfile
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import patch

import ai_setup

GOOD = b'model bytes' * 1000


def opener(data):
    return lambda url: io.BytesIO(data)


class DownloadTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        entry = ('https://example.invalid/m.onnx', 'test/m.onnx', len(GOOD), hashlib.sha256(GOOD).hexdigest())
        groups = patch.dict(ai_setup.GROUPS, {'test': dict(title='', licence='', link='', files=[entry])})
        groups.start()
        self.addCleanup(groups.stop)

    def test_a_matching_download_is_kept_and_not_fetched_again(self):
        self.assertEqual(ai_setup.missing('test', self.folder), ai_setup.GROUPS['test']['files'])
        self.assertEqual(ai_setup.download('test', lambda m: None, self.folder, opener(GOOD)), 1)
        self.assertEqual((self.folder / 'test/m.onnx').read_bytes(), GOOD)
        self.assertEqual(ai_setup.download('test', lambda m: None, self.folder, opener(b'')), 0)

    def test_a_changed_download_is_refused_and_removed(self):
        bad = GOOD[:-1] + b'X'
        with self.assertRaises(ValueError):
            ai_setup.download('test', lambda m: None, self.folder, opener(bad))
        self.assertEqual(list((self.folder / 'test').iterdir()), [])

    def test_every_published_file_has_a_fingerprint(self):
        for group in ('faces', 'pictures'):
            for url, name, size, digest in ai_setup.GROUPS[group]['files']:
                self.assertTrue(url.startswith('https://'))
                self.assertEqual(len(digest), 64)
                self.assertGreater(size, 0)


class CertificateTests(TestCase):
    """A computer that cannot check the site's certificate still downloads (2026-12-30)."""

    def test_certificate_failure_is_retried_without_the_check(self):
        import ssl
        import urllib.error
        calls = []

        def urlopen(url, context=None):
            calls.append(context)
            if context is None:
                raise urllib.error.URLError(ssl.SSLCertVerificationError('certificate has expired'))
            return io.BytesIO(GOOD)

        self.assertEqual(ai_setup.open_url('https://example.invalid/m.onnx', urlopen).read(), GOOD)
        self.assertIsNone(calls[0])
        self.assertEqual(calls[1].verify_mode, ssl.CERT_NONE)

    def test_other_failures_are_not_retried(self):
        import urllib.error

        def urlopen(url, context=None):
            raise urllib.error.URLError(OSError('no route'))

        with self.assertRaises(urllib.error.URLError) as raised:
            ai_setup.open_url('https://example.invalid/m.onnx', urlopen)
        self.assertIn('Check the internet connection', ai_setup.explain(raised.exception))


if __name__ == '__main__':
    main()
