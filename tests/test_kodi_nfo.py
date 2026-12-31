from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET

import kodi_nfo
import metadata as md


class KodiNfoTests(unittest.TestCase):
    def test_fields_map_to_nfo(self):
        values = {'Title': 'Halloween', 'Date': '10/30/94', 'Description': 'Carving pumpkins',
                  'People': 'Peter, Oliver,  ', 'Categories': 'Holidays, Halloween', 'Place': 'Home', 'Favorite': 'Yes'}
        movie = ET.fromstring(kodi_nfo.movie_nfo(values, 'Tape 18', 'Tape 18_Halloween.mkv'))
        self.assertEqual(movie.findtext('title'), 'Halloween')
        self.assertEqual(movie.findtext('premiered'), '1994-10-30')
        self.assertEqual(movie.findtext('year'), '1994')
        self.assertEqual(movie.findtext('plot'), 'Carving pumpkins')
        self.assertEqual([a.findtext('name') for a in movie.findall('actor')], ['Peter', 'Oliver'])
        self.assertEqual([g.text for g in movie.findall('genre')], ['Holidays', 'Halloween'])
        self.assertEqual([t.text for t in movie.findall('tag')], ['Place: Home', 'Favorite'])
        self.assertEqual(movie.find('set').findtext('name'), 'Tape 18')

    def test_untitled_and_dates(self):
        movie = ET.fromstring(kodi_nfo.movie_nfo({}, 'Tape 1', 'Tape 1_Event 002.mkv'))
        self.assertEqual(movie.findtext('title'), 'Tape 1_Event 002')
        self.assertIsNone(movie.find('premiered'))
        self.assertEqual(kodi_nfo.iso_date('01/02/05'), '2005-01-02')
        self.assertEqual(kodi_nfo.iso_date('12/25/1988'), '1988-12-25')

    def test_one_nfo_per_exported_file(self):
        rows = [dict(t=t, mode=m, why='Manual') for t, m in [(1, 'Event'), (3, 'Shot'), (6, 'Event')]]
        bounds = (0, 9)
        data = {'start': {'event': {'Title': 'Show', 'People': 'Alex'}}, 'highlights': [[2, 3, 'Best bit']]}
        with TemporaryDirectory() as tmp:
            plan = md.export_names('Tape 1', [r for r in rows if r['mode'] == 'Event'], data)
            written = kodi_nfo.write_all(tmp, 'Tape 1', rows, bounds, data, True, plan)
            names = sorted(p.name for p in written)
            self.assertEqual(len(names), 4)   # three events (0-1, 1-6, 6-9) and one highlight
            highlight = next(p for p in written if 'Best bit' in p.name)
            self.assertEqual(ET.parse(highlight).getroot().findtext('title'), 'Best bit')
            self.assertEqual([p.suffix for p in written], [".nfo"] * 4)


    def test_poster_tries_the_busiest_moments_first(self):
        import numpy
        faces = dict(t=numpy.array([10, 12, 12, 12, 30], numpy.float32))
        self.assertEqual(kodi_nfo.poster_times(0, 20, faces)[:2], [12.0, 10.0])
        self.assertEqual(kodi_nfo.poster_times(60, 90, faces)[0], 70.0)    # no faces: a third in
        self.assertEqual(len(kodi_nfo.poster_times(0, 9, None)), 5)

    def test_blank_and_blue_frames_are_not_pictures(self):
        import numpy
        rng = numpy.random.default_rng(1)
        picture = rng.integers(0, 255, (480, 720, 3), dtype=numpy.uint8)
        black = numpy.zeros((480, 720, 3), numpy.uint8)
        blue = numpy.zeros((480, 720, 3), numpy.uint8)
        blue[:, :, 2] = 200
        self.assertTrue(kodi_nfo.is_picture(picture))
        self.assertFalse(kodi_nfo.is_picture(black))
        self.assertFalse(kodi_nfo.is_picture(blue))

    def test_posters_skip_blank_frames(self):
        from unittest.mock import patch
        import numpy
        rows = [dict(t=t, mode='Event', why='Manual') for t in (1, 6)]
        picture = numpy.random.default_rng(2).integers(0, 255, (480, 720, 3), dtype=numpy.uint8)
        blank = numpy.zeros((480, 720, 3), numpy.uint8)
        # The first clip (0-1 s) is blank throughout; the others have pictures.
        frame = lambda source, t: blank if t < 1 else picture
        with TemporaryDirectory() as tmp, patch('date_reader.frame', side_effect=frame):
            plan = md.export_names('Tape 1', rows, {})
            written = kodi_nfo.write_posters(tmp, 'Tape 1.mpg', rows, (0, 9), {}, True, plan)
            self.assertEqual([p.name for p in written], ['Tape 1_Event 002-poster.jpg', 'Tape 1_Event 003-poster.jpg'])

if __name__ == '__main__':
    unittest.main()
