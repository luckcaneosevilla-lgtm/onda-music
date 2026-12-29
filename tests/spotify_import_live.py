"""Real Spotify page + real YouTube Music catalogue through the app, on an isolated local account."""
import json,sys,threading,time
from pathlib import Path
from playwright.sync_api import sync_playwright
sys.path.insert(0,str(Path(__file__).parent))
from test_security import onda
assert onda.TURSO is None or not setattr(onda,'TURSO',None)
onda.init();out=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[1]/'test-results'
server=onda.OndaHTTPServer(('127.0.0.1',0),onda.Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
base=f'http://127.0.0.1:{server.server_port}'
CSV='\ufeff"Track URI","Track Name","Artist Name(s)","Duration (ms)"\n"x","Hey, ""Ya!""","Outkast","235213"\n"x","Normal","Feid","172000"\n"x","zzqx no existe 9917","Nadie Qwzx","100000"\n'
with sync_playwright() as p:
    browser=p.chromium.launch();context=browser.new_context(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
    context.request.post(base+'/api/register',data={'name':'Import','email':'import@example.test','password':'isolated-import-test'})
    page=context.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
    page.add_init_script("new MutationObserver(()=>document.querySelectorAll('dialog.release-dialog[open]').forEach(d=>d.close())).observe(document,{subtree:true,attributes:true,childList:true})")
    page.goto(base+'/library');page.locator('#import-playlist').click();page.screenshot(path=str(out/'import-dialog.png'))
    page.locator('#import-link input').fill('https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=x');started=time.monotonic();page.locator('#import-link button').click()
    page.locator('#import-progress').wait_for(timeout=20000);page.locator('#import-open').wait_for(timeout=90000)
    print('link',round(time.monotonic()-started,1),'s:',page.locator('dialog').first.inner_text().encode('ascii','replace').decode()[:900])
    page.screenshot(path=str(out/'import-done.png'));page.locator('#import-open').click();page.locator('#library-videos .video-row').first.wait_for();page.screenshot(path=str(out/'import-list.png'))
    page.locator('#import-playlist').click();page.locator('#import-more summary').click();page.locator('#import-text textarea').scroll_into_view_if_needed();page.screenshot(path=str(out/'import-csv.png'))
    page.locator('#import-text [name=file]').set_input_files({'name':'Mis_favoritas.csv','mimeType':'text/csv','buffer':CSV.encode()});page.locator('#import-text button').click()
    page.locator('#import-open').wait_for(timeout=40000);print('csv',page.locator('dialog').first.inner_text().encode('ascii','replace').decode())
    lists=context.request.get(base+'/api/online/library').json()
    for l in lists['playlists']:print(l['name'].encode('ascii','replace').decode(),len(l['tracks']),[(lists['items'][t]['title']+' / '+lists['items'][t]['channel']).encode('ascii','replace').decode() for t in l['tracks'][:12]])
    print('page errors',errors);assert not errors;browser.close()
server.shutdown()
