import io
import json
import time
import threading
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import Mock,patch
from innertube_resolver import InnerTubeResolver,CLIENT
from audio_router import AudioRouter

VID='dQw4w9WgXcQ'
URL='https://r1.googlevideo.com/audio?mime=audio%2Fmp4'
def payload(**changes):
    result={'playabilityStatus':{'status':'OK'},'videoDetails':{'videoId':VID},
            'streamingData':{'adaptiveFormats':[{'url':URL,'mimeType':'audio/mp4; codecs="mp4a.40.2"','itag':140}]}}
    result.update(changes);return result

class InnerTubeTests(unittest.TestCase):
    def test_concurrent_play_and_preparation_share_one_player_request(self):
        resolver=InnerTubeResolver();started=threading.Event();release=threading.Event()
        item={'url':URL,'mime':'audio/mp4','expires':time.time()+60}
        def resolve(vid):
            started.set();release.wait(1)
            with resolver.lock:resolver.cache[vid]=item
            return item
        with patch.object(resolver,'_resolve',side_effect=resolve) as request,ThreadPoolExecutor(2) as pool:
            first=pool.submit(resolver.resolve,VID);self.assertTrue(started.wait(1))
            second=pool.submit(resolver.resolve,VID);release.set()
            self.assertEqual(first.result(),item);self.assertEqual(second.result(),item)
        request.assert_called_once_with(VID)

    def test_post_context_and_cache_without_subprocess(self):
        response=Mock(status=200);response.read.return_value=json.dumps(payload()).encode()
        connection=Mock();connection.getresponse.return_value=response
        resolver=InnerTubeResolver(preferred='ANDROID_VR')
        resolver.visitor='test-visitor';resolver.visitor_expires=time.monotonic()+1800
        with patch('innertube_resolver.http.client.HTTPSConnection',return_value=connection):
            self.assertEqual(resolver.resolve(VID)['url'],URL)
            self.assertEqual(resolver.resolve(VID)['url'],URL)
        self.assertEqual(connection.request.call_count,1)
        args=connection.request.call_args.args
        self.assertEqual(args[0],'POST');self.assertEqual(json.loads(args[2])['context']['client'],dict(CLIENT,visitorData='test-visitor'))
        self.assertEqual(args[3]['X-Goog-Visitor-Id'],'test-visitor')
        self.assertAlmostEqual(resolver.cache[VID]['expires']-time.time(),1800,delta=2)

    def test_invalid_restricted_ciphered_and_wrong_destination(self):
        for data in [payload(playabilityStatus={'status':'LOGIN_REQUIRED'}),payload(videoDetails={'videoId':'wrong'}),
                     payload(streamingData={'adaptiveFormats':[{'mimeType':'audio/mp4','signatureCipher':'secret'}]}),
                     payload(streamingData={'adaptiveFormats':[{'mimeType':'audio/mp4','url':'https://127.0.0.1/secret'}]})]:
            self.assertIsNone(InnerTubeResolver.select(data,VID))
        self.assertIsNone(InnerTubeResolver().resolve('--exec'))

    def test_rejected_media_falls_back_and_invalidates_url(self):
        fallback=Mock();fallback_response=Mock();fallback_response.ivox_timings={}
        fallback.open.return_value=(Mock(),fallback_response,'audio/mp4')
        router=AudioRouter(fallback);router.inner.cache[VID]=dict(InnerTubeResolver.select(payload(),VID))
        connection=Mock();response=Mock(status=403);response.getheader.return_value='text/plain'
        with patch('innertube_resolver.get_response',return_value=(connection,response)):
            self.assertEqual(router.open(VID,'bytes=0-')[2],'audio/mp4')
        fallback.open.assert_called_once_with(VID,'bytes=0-',retry=False);connection.close.assert_called_once()
        self.assertNotIn(VID,router.inner.cache)

    def test_webm_and_he_aac_are_not_selected_as_mp4(self):
        for mime,itag in [('audio/webm; codecs="opus"',251),('audio/mp4; codecs="mp4a.40.5"',139)]:
            data=payload(streamingData={'adaptiveFormats':[{'url':URL,'mimeType':mime,'itag':itag}]})
            self.assertIsNone(InnerTubeResolver.select(data,VID))

    def test_timeout_returns_none_and_does_not_repeat_request(self):
        resolver=InnerTubeResolver();connection=Mock();connection.request.side_effect=TimeoutError()
        with patch('innertube_resolver.http.client.HTTPSConnection',return_value=connection):
            self.assertIsNone(resolver.resolve(VID));self.assertIsNone(resolver.resolve(VID))
        connection.request.assert_called_once();connection.close.assert_called_once()

    def test_direct_audio_keeps_range_and_never_calls_ytdlp(self):
        fallback=Mock();router=AudioRouter(fallback)
        router.inner.cache[VID]=InnerTubeResolver.select(payload(),VID)
        response=Mock(status=206);response.getheader.return_value='audio/mp4'
        with patch('innertube_resolver.get_response',return_value=(Mock(),response)) as get:
            self.assertEqual(router.open(VID,'bytes=100-200')[2],'audio/mp4')
            self.assertEqual(get.call_args.args[1]['Range'],'bytes=100-200')
        fallback.open.assert_not_called()
        self.assertEqual(response.ivox_timings['source'],'innertube')

    def test_visitor_post_and_html_backup_are_cached(self):
        resolver=InnerTubeResolver()
        with patch.object(resolver,'request',side_effect=[(405,b''),(200,b'<script>{"VISITOR_DATA":"from-html"}</script>')]) as request:
            self.assertEqual(resolver.visitor_data(VID),'from-html')
            self.assertEqual(resolver.visitor_data(VID),'from-html')
            self.assertEqual(request.call_count,2)
        resolver.close()

    def test_login_refreshes_once_and_attaches_new_token(self):
        resolver=InnerTubeResolver(preferred='ANDROID_VR');resolver.visitor='old';resolver.visitor_expires=time.monotonic()+1800
        responses=[(200,json.dumps(payload(playabilityStatus={'status':'LOGIN_REQUIRED'})).encode()),
                   (200,b'{"responseContext":{"visitorData":"new"}}'),(200,json.dumps(payload()).encode())]
        with patch.object(resolver,'request',side_effect=responses) as request:
            self.assertTrue(resolver.resolve(VID))
            self.assertEqual(request.call_count,3)
            self.assertEqual(json.loads(request.call_args.args[2])['context']['client']['visitorData'],'new')
        self.assertEqual(resolver.visitor,'new')

    def test_alternative_client_when_android_stays_blocked(self):
        resolver=InnerTubeResolver(preferred='ANDROID_VR');resolver.visitor='old';resolver.visitor_expires=time.monotonic()+1800
        blocked=(200,json.dumps(payload(playabilityStatus={'status':'LOGIN_REQUIRED'})).encode())
        with patch.object(resolver,'request',side_effect=[blocked,(200,b'{"visitorData":"new"}'),blocked,
                                                         (200,json.dumps(payload()).encode())]):
            self.assertEqual(resolver.resolve(VID)['client'],'IOS_PRODUCER')

    def test_stream_cut_after_first_mebibyte_uses_the_next_client(self):
        resolver=InnerTubeResolver(preferred='VISIONOS');resolver.visitor='v';resolver.visitor_expires=time.monotonic()+1800
        data=payload();data['streamingData']['adaptiveFormats'][0]['url']=URL+'&clen=4000000'
        refused=(Mock(),Mock(status=403));complete=(Mock(),Mock(status=206))
        with patch.object(resolver,'request',return_value=(200,json.dumps(data).encode())),\
             patch('innertube_resolver.get_response',side_effect=[refused,complete]) as get:
            self.assertEqual(resolver.resolve(VID)['client'],'IOS_PRODUCER')
        self.assertEqual(get.call_args.args[1]['Range'],'bytes=3999998-3999999')
        self.assertEqual(resolver.preferred,'IOS_PRODUCER')
        refused[0].close.assert_called_once();complete[0].close.assert_called_once()

    def test_stream_refused_by_every_client_is_never_returned(self):
        resolver=InnerTubeResolver();resolver.visitor='v';resolver.visitor_expires=time.monotonic()+1800
        data=payload();data['streamingData']['adaptiveFormats'][0]['url']=URL+'&clen=4000000'
        with patch.object(resolver,'request',return_value=(200,json.dumps(data).encode())),\
             patch('innertube_resolver.get_response',side_effect=lambda *a,**k:(Mock(),Mock(status=403))):
            self.assertIsNone(resolver.resolve(VID))

    def test_short_song_or_slow_check_keeps_the_stream(self):
        item={'url':URL+'&clen=900000','user_agent':'x'}
        with patch('innertube_resolver.get_response',side_effect=TimeoutError()) as get:
            self.assertEqual(InnerTubeResolver.coverage(item),'unknown');get.assert_not_called()
            self.assertEqual(InnerTubeResolver.coverage(dict(item,url=URL+'&clen=4000000')),'unknown');get.assert_called_once()

    def long_song(self):
        data=payload();data['streamingData']['adaptiveFormats'][0]['url']=URL+'&clen=4000000'
        return (200,json.dumps(data).encode())

    def test_slow_check_prefers_a_proven_client_and_is_not_remembered(self):
        resolver=InnerTubeResolver(preferred='VISIONOS');resolver.visitor='v';resolver.visitor_expires=time.monotonic()+1800
        with patch.object(resolver,'request',return_value=self.long_song()),\
             patch.object(resolver,'coverage',side_effect=['unknown','full']):
            self.assertEqual(resolver.resolve(VID)['client'],'IOS_PRODUCER')
        self.assertEqual(resolver.preferred,'IOS_PRODUCER')

    def test_unproven_stream_is_the_last_resort(self):
        resolver=InnerTubeResolver();resolver.visitor='v';resolver.visitor_expires=time.monotonic()+1800
        with patch.object(resolver,'request',return_value=self.long_song()),patch.object(resolver,'coverage',side_effect=['unknown','cut','cut','cut']):
            self.assertEqual(resolver.resolve(VID)['client'],'IOS_PRODUCER')

    def test_every_new_url_is_checked_even_after_the_client_served_a_whole_song(self):
        resolver=InnerTubeResolver();resolver.visitor='v';resolver.visitor_expires=time.monotonic()+1800
        with patch.object(resolver,'request',return_value=self.long_song()),patch.object(resolver,'coverage',side_effect=['full','cut','full']) as check:
            self.assertEqual(resolver.resolve(VID)['client'],'IOS_PRODUCER')
            resolver.resolve(VID);check.assert_called_once()
            resolver.cache.clear();self.assertEqual(resolver.resolve(VID)['client'],'ANDROID_VR')
            self.assertEqual(check.call_count,3)

    def test_visitor_expiry_and_rejected_token_single_refresh(self):
        resolver=InnerTubeResolver();resolver.visitor='expired';resolver.visitor_expires=0
        with patch.object(resolver,'request',return_value=(200,b'{"visitorData":"fresh"}')) as request:
            self.assertEqual(resolver.visitor_data(VID),'fresh')
            self.assertEqual(resolver.visitor_data(VID,rejected='expired'),'fresh')
            request.assert_called_once()

    def test_explicit_refresh_retries_fast_route_after_a_transient_failure(self):
        resolver=InnerTubeResolver()
        resolver.invalidate(VID)
        self.assertIsNone(resolver.resolve(VID))
        self.assertTrue(resolver.refresh(VID))
        resolver.visitor='valid';resolver.visitor_expires=time.monotonic()+1800
        with patch.object(resolver,'request',return_value=(200,json.dumps(payload()).encode())) as request:
            recovered=resolver.resolve(VID)
            self.assertEqual(recovered['url'],URL)
            self.assertFalse(resolver.refresh(VID))
            self.assertIs(resolver.resolve(VID),recovered)
        request.assert_called_once()

if __name__=='__main__':unittest.main()
