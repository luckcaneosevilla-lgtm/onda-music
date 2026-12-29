import json
import unittest
from unittest.mock import Mock, patch

import playlist_import as pi
from test_online import OnlineTests as Base, onda
from youtube_provider import ProviderError

ID = '37i9dQZF1DXcBWIGoYBM5M'


def page(rows, name='Mi lista'):
    return '<script id="__NEXT_DATA__" type="application/json">' + json.dumps({'props': {'pageProps': {'state': {'data': {'entity': {'name': name, 'trackList': rows}}}}}}) + '</script>'


def entry(video, title, artist, seconds): return {'videoId': video, 'title': title, 'artists': [{'name': artist}], 'duration_seconds': seconds}


class ReadTests(unittest.TestCase):
    def test_only_spotify_playlist_and_album_links(self):
        for url in (f'https://open.spotify.com/playlist/{ID}?si=abc', f'https://open.spotify.com/intl-es/playlist/{ID}', f'spotify:playlist:{ID}'):
            self.assertEqual(pi.reference(url), ('playlist', ID))
        for url in (f'https://evil.test/open.spotify.com/playlist/{ID}', f'https://open.spotify.com.evil.test/playlist/{ID}', 'https://open.spotify.com/track/' + ID, None, ''):
            self.assertIsNone(pi.reference(url))

    def test_page_and_partial_notice(self):
        row = {'title': 'BbY WOW', 'subtitle': 'KAROL G,\xa0Judeline', 'duration': 225834, 'entityType': 'track'}
        result = pi.parse_page(page([row]))
        self.assertEqual(result, {'name': 'Mi lista', 'tracks': [{'title': 'BbY WOW', 'artist': 'KAROL G, Judeline', 'duration': 226}], 'partial': False})
        self.assertTrue(pi.parse_page(page([row] * 100))['partial'])
        with self.assertRaises(ProviderError): pi.parse_page('<html>changed</html>')


class MatchTests(unittest.TestCase):
    def pick(self, track, *entries):
        music = Mock(); music.search.return_value = list(entries); music.normalize = onda.provider.music.normalize
        found = pi.find(music, track); return found and found['provider_id']

    def test_original_is_preferred_over_live_and_other_artists(self):
        track = {'title': "Don't Stop Me Now - Remastered 2011", 'artist': 'Queen', 'duration': 209}
        self.assertEqual(self.pick(track, entry('liveliveliv', "Don't Stop Me Now (Live)", 'Queen', 268), entry('coverscover', "Don't Stop Me Now", 'Tribute Band', 240), entry('originalori', "Don't Stop Me Now", 'Queen', 210)), 'originalori')

    def test_a_different_song_is_reported_missing(self):
        self.assertIsNone(self.pick({'title': 'Normal', 'artist': 'Feid', 'duration': 172}, entry('otherothero', 'Paradixe', 'Feid', 343), entry('samenamesam', 'Normal', 'Otra Persona', 260)))

    def test_text_line_without_artist(self):
        self.assertEqual(self.pick({'title': 'Counting Stars', 'artist': '', 'duration': None}, entry('originalori', 'Counting Stars', 'OneRepublic', 258)), 'originalori')


class ImportApiTests(Base):
    def test_batch_is_added_in_order_to_own_playlist_only(self):
        playlist = self.client.request('/api/playlists', 'POST', {'name': 'Spotify'})[1]['id']
        tracks = [{'title': t, 'artist': 'Feid', 'duration': 100} for t in ('Uno', 'Nada', 'Tres')]
        answers = {'Uno Feid': [entry('aaaaaaaaaaa', 'Uno', 'Feid', 100)], 'Nada Feid': [], 'Tres Feid': [entry('bbbbbbbbbbb', 'Tres', 'Feid', 100)]}
        with patch.object(onda.provider.music, 'search', side_effect=lambda q, *a: answers[q]):
            body = {'playlist': playlist, 'tracks': tracks}
            self.assertEqual(self.client.request('/api/online/import/add', 'POST', body), (200, {'found': [True, False, True]}))
            self.assertEqual(self.other.request('/api/online/import/add', 'POST', body)[0], 404)
            self.assertEqual(self.client.request('/api/online/import/add', 'POST', dict(body, tracks=tracks * 2))[0], 400)
        library = self.client.request('/api/online/library')[1]
        self.assertEqual(library['playlists'][0]['tracks'], ['piped:aaaaaaaaaaa', 'piped:bbbbbbbbbbb'])
        self.assertEqual(library['items']['piped:aaaaaaaaaaa']['title'], 'Uno')


# Only this file's own case; the inherited ones already run in test_online.
for name in dir(Base):
    if name.startswith('test_'): setattr(ImportApiTests, name, None)
del Base
if __name__ == '__main__': unittest.main()
