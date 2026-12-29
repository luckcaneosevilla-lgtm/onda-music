"""Visitor-aware InnerTube audio with pooled TLS and bounded client retries."""
import http.client
import json
import re
import queue
import threading
import time
from urllib.parse import urlparse, parse_qs, urljoin

from audio_resolver import YtDlpResolver
from music_provider import secure_context, get_response
from streaming import metric
from youtube_provider import ProviderError

CLIENT={'clientName':'ANDROID_VR','clientVersion':'1.60.19','deviceMake':'Oculus',
        'deviceModel':'Quest 3','osName':'Android','osVersion':'12L','hl':'en','gl':'US'}
HEADERS={'Content-Type':'application/json','User-Agent':'com.google.android.apps.youtube.vr.oculus/1.60.19 (Linux; U; Android 12L; Quest 3) gzip',
         'X-YouTube-Client-Name':'28','X-YouTube-Client-Version':'1.60.19'}

# IOS_PRODUCER needs neither a PO token nor a JavaScript player (yt-dlp 2026.12).
PROFILES=[({'clientName':'IOS_PRODUCER','clientVersion':'0.147.945','deviceMake':'Apple','deviceModel':'iPhone16,2',
      'osName':'iPhone','osVersion':'18.3.2.22D82','hl':'en','gl':'US'},
     {'Content-Type':'application/json','User-Agent':'com.google.ios.youtubeproducer/0.147.945 (iPhone16,2; U; CPU iOS 18_3_2 like Mac OS X;)',
      'X-YouTube-Client-Name':'92','X-YouTube-Client-Version':'0.147.945'}),
    (CLIENT,HEADERS),
    ({'clientName':'VISIONOS','clientVersion':'1.02','deviceMake':'Apple','deviceModel':'RealityDevice17,1',
      'osName':'visionOS','osVersion':'26.5.23O471','hl':'en','gl':'US'},
     {'Content-Type':'application/json','User-Agent':'Mozilla/5.0 (Macintosh; Intel Mac OS X 15_7_3) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Safari/605.1.15',
      'X-YouTube-Client-Name':'101','X-YouTube-Client-Version':'1.02'}),
    ({'clientName':'TVHTML5','clientVersion':'7.20260707.07.00','hl':'en','gl':'US'},
     {'Content-Type':'application/json','User-Agent':'Mozilla/5.0 (ChromiumStylePlatform) Cobalt/25.lts.30.1034943-gold',
      'X-YouTube-Client-Name':'7','X-YouTube-Client-Version':'7.20260707.07.00'})]


# YouTube can serve a datacenter IP only the first MiB of a URL and refuse the rest.
FREE_BYTES=1024*1024


class InnerTubeResolver:
    def __init__(self,timeout=.7,preferred='IOS_PRODUCER'):
        self.timeout=timeout;self.cache={};self.failures={};self.lock=threading.Lock();self.inflight={}
        self.connections=queue.LifoQueue(maxsize=4);self.visitor_lock=threading.Lock()
        self.visitor=None;self.visitor_expires=0;self.visitor_retry=0
        self.preferred=preferred if preferred in {p[0]['clientName'] for p in PROFILES} else 'IOS_PRODUCER'
        self.refreshes={};self.verified={};self.cut={}
        self.context=secure_context()

    def request(self,method,path,body=None,headers=None):
        # Connections are checked out exclusively; a new HTTP handler can reuse
        # the TLS session created for a previous visitor/player request.
        for attempt in range(2):
            try:connection=self.connections.get_nowait();reused=True
            except queue.Empty:
                connection=http.client.HTTPSConnection('www.youtube.com',timeout=self.timeout,context=self.context);reused=False
            try:
                connection.request(method,path,body,headers or HEADERS)
                response=connection.getresponse();raw=response.read(3*1024*1024+1)
                if len(raw)>3*1024*1024:raise ValueError('response_too_large')
                status=response.status
                try:self.connections.put_nowait(connection)
                except queue.Full:connection.close()
                return status,raw
            except (OSError,http.client.HTTPException,ValueError):
                connection.close()
                if not reused or attempt:raise

    @staticmethod
    def extract_visitor(raw):
        text=raw.decode('utf-8',errors='replace')
        match=re.search(r'"(?:visitorData|VISITOR_DATA)"\s*:\s*("(?:\\.|[^"\\])*")',text)
        if not match:return None
        token=json.loads(match[1])
        return token if isinstance(token,str) and 0<len(token)<=2048 and re.fullmatch(r'[A-Za-z0-9_%.=+/-]+',token) else None

    def visitor_data(self,video_id,rejected=None):
        # Only one request refreshes a rejected token; concurrent callers reuse it.
        with self.visitor_lock:
            now=time.monotonic()
            if self.visitor and self.visitor_expires>now and self.visitor!=rejected:return self.visitor
            if self.visitor_retry>now:return None
            started=time.perf_counter();token=None
            try:
                status,raw=self.request('POST','/youtubei/v1/visitor_id?prettyPrint=false',
                                        json.dumps({'context':{'client':CLIENT}}),HEADERS)
                if status==200:token=self.extract_visitor(raw)
                if not token:
                    status,raw=self.request('GET','/watch?v='+video_id,headers={'User-Agent':'Mozilla/5.0'})
                    if status==200:token=self.extract_visitor(raw)
            except (OSError,http.client.HTTPException,ValueError,TypeError):pass
            self.visitor=token;self.visitor_expires=now+1800 if token else 0
            self.visitor_retry=0 if token else now+10
            metric('innertube_visitor',success=bool(token),refreshed=rejected is not None,
                   visitor_ms=round((time.perf_counter()-started)*1000,2))
            return token

    def close(self):
        while True:
            try:self.connections.get_nowait().close()
            except queue.Empty:break

    @staticmethod
    def select(data,video_id):
        if data.get('playabilityStatus',{}).get('status')!='OK':return None
        if data.get('videoDetails',{}).get('videoId')!=video_id:return None
        candidates=[f for f in data.get('streamingData',{}).get('adaptiveFormats',[])
                    if isinstance(f,dict) and f.get('mimeType','').startswith('audio/mp4')
                    and (f.get('itag')==140 or 'mp4a.40.2' in f.get('mimeType',''))
                    and isinstance(f.get('url'),str) and len(f['url'])<=8192
                    and YtDlpResolver.allowed(f['url']) and f.get('itag')!=139]
        # Preserve AAC-LC for Safari; never choose HE-AAC's incorrect duration.
        candidates.sort(key=lambda f:(f.get('itag')!=140,not f['mimeType'].startswith('audio/mp4'),-int(f.get('bitrate') or 0)))
        for f in candidates:
            expires=time.time()+1800
            try:expires=min(expires,float(parse_qs(urlparse(f['url']).query).get('expire',[expires+60])[0])-60)
            except (ValueError,TypeError):continue
            if expires<=time.time():continue
            return {'url':f['url'],'mime':f['mimeType'].split(';')[0],'source':'innertube','expires':expires}
        return None

    @staticmethod
    def coverage(item):
        """Does YouTube serve this URL after the first MiB? 'full', 'cut' or 'unknown'.

        A cut URL starts playing and then dies seconds later, so the song was
        skipped. 'unknown' (a slow check, or a song that fits in the first MiB)
        is usable but proves nothing about the client.
        """
        try:total=int(parse_qs(urlparse(item['url']).query).get('clen',['0'])[0])
        except ValueError:return 'unknown'
        if total<=FREE_BYTES:return 'unknown'
        url=item['url'];connection=None
        try:
            for _ in range(3):
                if not YtDlpResolver.allowed(url):return 'cut'
                connection,response=get_response(url,{'Range':f'bytes={FREE_BYTES}-{FREE_BYTES+1}','User-Agent':item['user_agent']},timeout=1)
                if response.status in (301,302,303,307,308):
                    url=urljoin(url,response.getheader('Location',''));connection.close();connection=None;continue
                return 'full' if response.status==206 else 'cut'
        except TimeoutError:return 'unknown'
        except (OSError,http.client.HTTPException,ValueError,ProviderError):pass
        finally:
            if connection:connection.close()
        return 'cut'

    def resolve(self,video_id):
        """Coalesce Play, speculative warming and metadata preparation per song."""
        if not isinstance(video_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}',video_id):return None
        with self.lock:
            hit=self.cache.get(video_id)
            if hit and hit['expires']>time.time():return hit
            if self.failures.get(video_id,0)>time.monotonic():return None
            pending=self.inflight.get(video_id)
            owner=pending is None
            if owner:
                if len(self.inflight)>=8:return None
                pending=threading.Event();self.inflight[video_id]=pending
        if not owner:
            pending.wait(min(2,self.timeout*3))
            with self.lock:
                hit=self.cache.get(video_id)
                return hit if hit and hit['expires']>time.time() else None
        try:return self._resolve(video_id)
        finally:
            with self.lock:self.inflight.pop(video_id,None);pending.set()

    def _resolve(self,video_id):
        if not isinstance(video_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}',video_id):return None
        with self.lock:
            hit=self.cache.get(video_id)
            if hit and hit['expires']>time.time():return hit
            if self.failures.get(video_id,0)>time.monotonic():return None
        started=time.perf_counter();item=None;status='visitor_unavailable';client_name=None
        visitor=self.visitor_data(video_id);refreshed=False
        # Clients YouTube cut recently go last, but are never ruled out.
        profiles=sorted(PROFILES,key=lambda p:(self.cut.get(p[0]['clientName'],0)>time.monotonic(),p[0]['clientName']!=self.preferred))
        unproven=None
        for client,base_headers in profiles if visitor else []:
            client_name=client['clientName']
            for attempt in range(2):
                try:
                    headers=dict(base_headers,**{'X-Goog-Visitor-Id':visitor})
                    body=json.dumps({'context':{'client':dict(client,visitorData=visitor)},'videoId':video_id})
                    code,raw=self.request('POST','/youtubei/v1/player?prettyPrint=false',body,headers)
                    data=json.loads(raw) if code==200 else {}
                    status=data.get('playabilityStatus',{}).get('status','http_'+str(code))
                    item=self.select(data,video_id)
                    if item:
                        item.update(client=client_name,user_agent=base_headers['User-Agent'])
                        # The cut depends on the client and this server's IP, not on the song:
                        # one full check covers the next two minutes of songs.
                        if self.verified.get(client_name,0)<=time.monotonic():
                            coverage=self.coverage(item)
                            if coverage=='full':self.verified[client_name]=time.monotonic()+120
                            elif coverage=='cut':
                                self.cut[client_name]=time.monotonic()+600;item=None;status='truncated_stream'
                            elif 'clen=' in item['url'] and int(parse_qs(urlparse(item['url']).query).get('clen',['0'])[0])>FREE_BYTES:
                                # Slow check: look for a proven client first, keep this one in reserve.
                                unproven=unproven or item;item=None;status='unproven_stream'
                    metric('innertube_client',video_id=video_id,client=client_name,status=status,success=bool(item))
                    if item:
                        # The next song starts with the client that really works here.
                        self.preferred=client_name
                        break
                    if status=='LOGIN_REQUIRED' and not refreshed:
                        refreshed=True;visitor=self.visitor_data(video_id,rejected=visitor)
                        if visitor:continue
                except (OSError,http.client.HTTPException,ValueError,TypeError,AttributeError):status='network_error'
                break
            if item or not visitor:break
        if not item and unproven:item=unproven;client_name=item['client'];status='unproven_stream'
        with self.lock:
            self.cache={k:v for k,v in self.cache.items() if v['expires']>time.time()}
            self.failures={k:v for k,v in self.failures.items() if v>time.monotonic()}
            if item:
                if len(self.cache)>=500:self.cache.pop(next(iter(self.cache)))
                self.cache[video_id]=item
            else:
                if len(self.failures)>=500:self.failures.pop(next(iter(self.failures)))
                self.failures[video_id]=time.monotonic()+30
        metric('innertube_resolve',video_id=video_id,status=status,client=client_name,success=bool(item),resolve_ms=round((time.perf_counter()-started)*1000,2))
        return item

    def invalidate(self,video_id,ban=True):
        """Forget this URL. ban=False: it played and then broke, so the fast route may retry now."""
        with self.lock:
            self.cache.pop(video_id,None)
            if ban:self.failures[video_id]=time.monotonic()+30

    def refresh(self,video_id):
        """Explicit recovery may retry the fast route; coalesce parallel listeners."""
        with self.lock:
            stamp=time.monotonic()
            self.refreshes={k:v for k,v in self.refreshes.items() if v>stamp}
            if self.refreshes.get(video_id,0)>stamp:return False
            if len(self.refreshes)>=500:self.refreshes.pop(next(iter(self.refreshes)))
            self.refreshes[video_id]=stamp+30
            # A listener had to recover: check the clients again.
            self.verified.clear()
            self.cache.pop(video_id,None);self.failures.pop(video_id,None)
        return True

    def open(self,video_id,range_header=None):
        started=time.perf_counter();item=self.resolve(video_id)
        if not item:return None
        resolved=time.perf_counter();url=item['url'];connection=None
        try:
            for _ in range(4):
                if not YtDlpResolver.allowed(url):break
                headers={'User-Agent':item.get('user_agent',HEADERS['User-Agent'])}
                if range_header:headers['Range']=range_header
                connection,response=get_response(url,headers,timeout=1)
                if response.status in (301,302,303,307,308):
                    url=urljoin(url,response.getheader('Location',''));connection.close();connection=None;continue
                mime=response.getheader('Content-Type','').split(';')[0]
                if response.status==416 or (response.status in (200,206) and mime=='audio/mp4'):
                    response.ivox_timings={'source':'innertube','resolve_ms':round((resolved-started)*1000,2),
                                          'upstream_headers_ms':round((time.perf_counter()-resolved)*1000,2),'prefix_hit':False,'client':item.get('client','ANDROID_VR')}
                    self.preferred=item.get('client','ANDROID_VR')
                    agent=headers['User-Agent']
                    response.ivox_reopen=lambda start,end,url=url:get_response(url,{'User-Agent':agent,'Range':f'bytes={start}-{end}'},timeout=5)
                    return connection,response,mime if mime.startswith('audio/') else item['mime']
                break
        except (OSError,http.client.HTTPException,ValueError,ProviderError):pass
        if connection:connection.close()
        self.invalidate(video_id)
        return None


resolver=InnerTubeResolver()


def resolve_url(video_id):
    item=resolver.resolve(video_id)
    return item['url'] if item else None
