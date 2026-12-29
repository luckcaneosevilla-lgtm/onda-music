"""Bring a playlist from Spotify: read its public page, then find each song in the catalogue.

Only the public embed page of a playlist or album is read: no Spotify account, key or
audio is involved. Private and long lists come from a CSV the browser reads itself.
"""
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
import http.client
import json
import re

from audio_router import normalized
from music_provider import get_response
from youtube_provider import ProviderError

BATCH = 5
VARIANTS = ('live', 'en vivo', 'remix', 'karaoke', 'instrumental', 'cover', 'acoustic', 'acustico', 'sped up', 'slowed', 'nightcore', '8d')


def reference(url):
    """(kind, id) of a Spotify playlist/album link or URI, or None. The host is checked too."""
    match = re.fullmatch(r'(?:(?:https?://)?open\.spotify\.com/(?:intl-[a-z-]+/)?(?:embed/)?(?:user/[^/]+/)?(playlist|album)/|spotify:(playlist|album):)([A-Za-z0-9]{22})(?:[/?#].*)?', str(url).strip())
    return (match[1] or match[2], match[3]) if match else None


def parse_page(html):
    match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    try: entity = json.loads(match[1])['props']['pageProps']['state']['data']['entity']; rows = entity['trackList']
    except (TypeError, KeyError, ValueError): rows = None
    if not isinstance(rows, list): raise ProviderError(404, 'playlist_unavailable', 'Spotify no muestra esa lista. Comprueba que sea pública, o impórtala con un archivo CSV.')
    tracks = []
    for row in rows:
        if not isinstance(row, dict) or row.get('entityType', 'track') != 'track' or not row.get('title'): continue
        length = row.get('duration')
        tracks.append({'title': str(row['title'])[:200], 'artist': str(row.get('subtitle') or '').replace('\xa0', ' ')[:200],
                       'duration': round(length / 1000) if isinstance(length, (int, float)) and length > 0 else None})
    # The public page stops at a round number of songs and does not say how many are left.
    return {'name': str(entity.get('name') or entity.get('title') or 'Spotify')[:100], 'tracks': tracks, 'partial': len(rows) >= 50 and len(rows) % 50 == 0}


def read_link(url):
    found = reference(url)
    if not found: raise ProviderError(400, 'invalid_link', 'Pega el enlace de una playlist o un álbum de Spotify (open.spotify.com/playlist/…).')
    connection = None
    try:
        connection, response = get_response('https://open.spotify.com/embed/%s/%s' % found, {'User-Agent': 'Mozilla/5.0', 'Accept-Language': 'es'}, timeout=10)
        raw = response.read(4 * 1024 * 1024)
        if response.status == 404: raise ProviderError(404, 'playlist_unavailable', 'Spotify no encuentra esa lista. Comprueba que sea pública.')
        if response.status != 200: raise ProviderError(502, 'spotify_unavailable', 'Spotify no respondió. Prueba de nuevo o importa un archivo CSV.')
        return parse_page(raw.decode('utf-8', 'replace'))
    except (OSError, http.client.HTTPException):
        raise ProviderError(502, 'spotify_unavailable', 'Spotify no respondió. Prueba de nuevo o importa un archivo CSV.') from None
    finally:
        if connection: connection.close()


def core(title):
    """The song's name without '(feat. X)', '[Remastered]' or ' - 2011 Remaster'."""
    short = re.sub(r'\([^)]*\)|\[[^\]]*\]|\s-\s.*$', ' ', str(title))
    return normalized(short) or normalized(title)


def score(track, item):
    """How well a catalogue song matches, or 0 when it is a different one."""
    title = SequenceMatcher(None, core(track['title']), core(item['title'])).ratio()
    channel = ' ' + normalized(item['channel']) + ' '
    artists = [normalized(a) for a in re.split(r'[,;]', track.get('artist') or '')]
    artist = any(a and (f' {a} ' in channel or channel.strip() and channel in f' {a} ') for a in artists)
    gap = abs(track['duration'] - item['duration']) if track.get('duration') and item.get('duration') else None
    if title < .6 or not (artist or title > .9 and (gap is not None and gap <= 3 or not any(artists))): return 0
    wanted, offered = (' ' + normalized(v['title']) + ' ' for v in (track, item))
    changed = any((f' {v} ' in wanted) != (f' {v} ' in offered) for v in VARIANTS)
    return title + .5 * artist + (0 if gap is None else .4 if gap <= 3 else .1 if gap <= 10 else -.3) - .5 * changed


def find(music, track):
    query = ' '.join(filter(None, [track['title'], (track.get('artist') or '').split(',')[0].split(';')[0]]))[:120]
    items = [i for i in (music.normalize(e) for e in music.search(query, 'songs', 10)) if i]
    best = max(items, key=lambda i: score(track, i), default=None)
    return best if best and score(track, best) > .5 else None


def clean(tracks):
    if not isinstance(tracks, list) or not 0 < len(tracks) <= BATCH: raise ProviderError(400, 'invalid_import', 'Lista de canciones inválida.')
    result = []
    for t in tracks:
        if not isinstance(t, dict) or not isinstance(t.get('title'), str) or not t['title'].strip(): raise ProviderError(400, 'invalid_import', 'Lista de canciones inválida.')
        length = t.get('duration')
        result.append({'title': t['title'].strip()[:200], 'artist': str(t.get('artist') or '').strip()[:200], 'duration': length if type(length) in (int, float) and 0 < length < 86400 else None})
    return result


def match(music, tracks):
    """One catalogue song or None per track, in order. An outage raises: it is not 'not found'."""
    with ThreadPoolExecutor(BATCH) as pool: return list(pool.map(lambda t: find(music, t), tracks))
