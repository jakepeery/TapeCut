"""Write a Kodi .nfo file beside each exported video.

Experimental (branch experiment/local-ai). Media centres such as Kodi read a
movie .nfo file with the same name as the video (Tape 1_Christmas.mkv ->
Tape 1_Christmas.nfo) and show its title, date, description, people and
categories instead of a bare file name. The video files themselves are not
touched. metadata.csv is still written as before.

Field mapping (TapeCut -> .nfo):
    Title       -> <title>
    Date        -> <premiered> (YYYY-MM-DD) and <year>
    Description -> <plot>
    Place       -> <tag>Place: ...</tag>
    People      -> one <actor><name>...</name></actor> each
    Categories  -> one <genre> each
    Favorite    -> <tag>Favorite</tag>
    the tape    -> <set><name>Tape 1</name></set>, so each tape is a collection

write_posters also saves <video>-poster.jpg, which Kodi shows as the clip's
picture. In Kodi, set the folder's content to Movies with the "Local
information only" scraper so it reads these files instead of searching online.
"""
from pathlib import Path
import xml.etree.ElementTree as ET

from engine import np
import metadata as md


def iso_date(text):
    """'06/21/92' -> '1992-06-21'. Two-digit years from 50 on are 1900s (home video)."""
    month, day, year = (int(part) for part in text.split('/'))
    if year < 100:
        year += 1900 if year >= 50 else 2000
    return f'{year:04}-{month:02}-{day:02}'


def split_list(text):
    return [part.strip() for part in text.split(',') if part.strip()]


def movie_nfo(values, tape, file_name):
    """The .nfo XML text for one exported video."""
    movie = ET.Element('movie')
    ET.SubElement(movie, 'title').text = values.get('Title') or Path(file_name).stem
    date = values.get('Date', '')
    if date:
        try:
            iso = iso_date(date)
            ET.SubElement(movie, 'premiered').text = iso
            ET.SubElement(movie, 'year').text = iso[:4]
        except ValueError:
            pass
    if values.get('Description'):
        ET.SubElement(movie, 'plot').text = values['Description']
    for name in split_list(values.get('People', '')):
        ET.SubElement(ET.SubElement(movie, 'actor'), 'name').text = name
    for genre in split_list(values.get('Categories', '')):
        ET.SubElement(movie, 'genre').text = genre
    if values.get('Place'):
        ET.SubElement(movie, 'tag').text = 'Place: ' + values['Place']
    if values.get('Favorite') == 'Yes':
        ET.SubElement(movie, 'tag').text = 'Favorite'
    ET.SubElement(ET.SubElement(movie, 'set'), 'name').text = tape
    ET.indent(movie)
    return '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + ET.tostring(movie, encoding='unicode') + '\n'


def write_all(folder, tape, rows, bounds, data, only, plan=None):
    """Write one .nfo per exported video in folder. Returns the files written."""
    written = []
    for name, _start, _end, _event_title, values in md.exported_files(rows, bounds, data, only, plan):
        target = Path(folder) / Path(name).with_suffix('.nfo')
        target.write_text(movie_nfo(values, tape, name), encoding='utf-8')
        written.append(target)
    return written


POSTER_SIZE = (640, 480)


def poster_times(start, end, faces=None):
    """Moments to try for a clip's picture, best first.

    Frames with the most faces come first (faces is the tape's saved faces from
    face_finder.load, or None), then a spread of moments through the clip.
    """
    times = []
    if faces is not None and len(faces['t']):
        inside = faces['t'][(faces['t'] >= start) & (faces['t'] < end)]
        if len(inside):
            found, counts = np.unique(inside, return_counts=True)
            times += [float(t) for t in found[np.argsort(-counts, kind='stable')][:3]]
    times += [start + (end - start) * f for f in (1 / 3, 1 / 2, 2 / 3, 1 / 6, 5 / 6)]
    return times


def is_picture(image):
    """False for blank, blue-screen or nearly flat frames (no signal on the tape)."""
    middle = image[24:-24, 24:-24].astype(np.float32)
    if middle.mean(axis=2).std() < 18:
        return False
    red, green, blue = (middle[:, :, i].mean() for i in range(3))
    return not (blue > 120 and blue > 2 * max(red, green))


def write_posters(folder, source, rows, bounds, data, only, plan=None, faces=None):
    """Save <video>-poster.jpg beside each exported video. Returns the files written.

    Clips with no usable frame get no poster; Kodi then shows its own thumbnail.
    """
    from PIL import Image
    import date_reader
    written = []
    for name, start, end, _event_title, _values in md.exported_files(rows, bounds, data, only, plan):
        image = None
        for t in poster_times(start, end, faces):
            candidate = date_reader.frame(source, t)
            if candidate is not None and is_picture(candidate):
                image = candidate
                break
        if image is None:
            continue
        target = Path(folder) / (Path(name).stem + '-poster.jpg')
        Image.fromarray(image).resize(POSTER_SIZE).save(target, quality=88)
        written.append(target)
    return written
