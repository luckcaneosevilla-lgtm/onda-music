// Bring playlists from Spotify: a public link, an exported CSV or a pasted song list.
// CSV and text are read on this device; the server only receives titles and artists.
(()=>{
const MAX=1000,BATCH=5;
function parseCsv(text){
  const rows=[];let row=[],cell='',quoted=false;
  for(let i=0;i<text.length;i++){
    const c=text[i];
    if(quoted){if(c==='"'){if(text[i+1]==='"'){cell+='"';i++}else quoted=false}else cell+=c}
    else if(c==='"'&&!cell)quoted=true;
    else if(c===','){row.push(cell);cell=''}
    else if(c==='\n'){row.push(cell);rows.push(row);row=[];cell=''}
    else if(c!=='\r')cell+=c;
  }
  if(cell||row.length){row.push(cell);rows.push(row)}
  return rows;
}
// Exportify and similar tools: "Track Name", "Artist Name(s)", "Duration (ms)".
function readTracks(text){
  text=text.replace(/^\uFEFF/,'');
  const rows=parseCsv(text),head=(rows[0]||[]).map(h=>h.trim().toLowerCase()),at=(...names)=>head.findIndex(h=>names.includes(h));
  const title=at('track name','title','song','canción','nombre de la canción'),artist=at('artist name(s)','artist name','artist','artists','artista'),ms=at('duration (ms)','track duration (ms)','duration_ms');
  if(title>=0&&head.length>1)return rows.slice(1).filter(r=>r[title]?.trim()).map(r=>({title:r[title].trim(),artist:(r[artist]||'').trim(),duration:ms>=0&&Number(r[ms])>0?Math.round(Number(r[ms])/1000):null}));
  // Plain list: "Artist - Song", one per line.
  return text.split(/\r?\n/).map(l=>l.trim()).filter(Boolean).map(l=>{const m=/^(.+?)\s+[-–—]\s+(.+)$/.exec(l);return m?{artist:m[1],title:m[2],duration:null}:{title:l,artist:'',duration:null}});
}
const pause=ms=>new Promise(r=>setTimeout(r,ms));
async function addBatch(playlist,tracks){
  for(let attempt=0;;attempt++){
    try{return (await api('/api/online/import/add','POST',{playlist,tracks})).found}
    catch(e){if(attempt>=3||(e.status&&e.status!==429&&e.status<500))throw e;await pause(e.status===429?20000:1500*(attempt+1))}
  }
}
async function run(name,tracks,note=''){
  tracks=tracks.slice(0,MAX);if(!tracks.length)throw Error('No encontramos canciones en esa lista.');
  const playlist=await api('/api/playlists','POST',{name:(name||'Spotify').slice(0,100)});
  openDialog(`<h2>Importando «${esc(name)}»</h2><p id="import-status" role="status"></p><progress class="meter" id="import-progress" max="${tracks.length}" value="0" aria-label="Progreso de la importación"></progress><p class="muted">Puedes seguir escuchando música. Mantén Ivox-Astra abierto hasta terminar.</p>`);
  const box=$('#import-status').parentElement,missing=[];let done=0,failure=null;
  const show=()=>{const s=$('#import-status');if(s)s.textContent=`${done} de ${tracks.length} canciones revisadas`;const p=$('#import-progress');if(p)p.value=done};show();
  for(let i=0;i<tracks.length;i+=BATCH){
    const part=tracks.slice(i,i+BATCH);
    try{(await addBatch(playlist.id,part)).forEach((ok,j)=>{if(!ok)missing.push(part[j])})}
    catch(e){failure=e;break}
    done+=part.length;show();
  }
  const added=done-missing.length,visible=box.open&&$('#import-status');
  onlineData=await api('/api/online/library');onlineSection=playlist.id;
  if(location.pathname==='/library')drawOnlineLibrary();
  const summary=`${added} de ${tracks.length} canciones importadas a «${name}».`;
  if(!visible){notify(failure?summary+' La importación se detuvo: '+failure.message:summary);return}
  openDialog(`<h2>${failure?'Importación incompleta':'Playlist lista'}</h2><p>${esc(summary)}</p>${failure?`<p class="muted">Se detuvo: ${esc(failure.message)}</p>`:''}${note?`<p class="muted">${esc(note)}</p>`:''}${missing.length?`<details><summary>${missing.length} sin encontrar</summary><ul>${missing.map(t=>`<li>${esc([t.artist,t.title].filter(Boolean).join(' – '))}</li>`).join('')}</ul></details>`:''}<div class="tools"><button class="primary" id="import-open">Abrir playlist</button></div>`);
  $('#import-open').onclick=()=>{dialog.close();history.pushState({},'','/library');perform(()=>onlineLibrary(true))};
}
window.importPlaylist=()=>{
  openDialog(`<h2>Traer una playlist de Spotify</h2><form id="import-link"><label>Enlace de la playlist o el álbum<input name="url" type="url" inputmode="url" required maxlength="300" placeholder="https://open.spotify.com/playlist/…" autocomplete="off"></label><button class="primary">Importar</button></form><p class="muted">La playlist debe ser pública. En Spotify: Compartir → Copiar enlace.</p>
    <details id="import-more"><summary>Lista privada, larga o «Canciones que te gustan»</summary><p class="muted">Expórtala a CSV con <a class="text-link" href="https://exportify.net" target="_blank" rel="noopener">Exportify</a> (web externa) y elige el archivo, o pega tus canciones, una por línea: Artista - Canción.</p><form id="import-text"><label>Nombre de la playlist<input name="name" maxlength="100" placeholder="Mi lista de Spotify"></label><label>Archivo CSV o de texto<input name="file" type="file" accept=".csv,.txt,text/csv,text/plain"></label><label>O pega la lista<textarea name="text" rows="5" placeholder="Feid - Normal"></textarea></label><button class="primary">Importar lista</button></form></details>`);
  const busy=(form,task)=>{form.onsubmit=e=>{e.preventDefault();const b=form.querySelector('button');b.disabled=true;perform(task).finally(()=>{b.disabled=false})}};
  const link=$('#import-link'),text=$('#import-text');
  busy(link,async()=>{const r=await api('/api/online/import/read','POST',{url:link.elements.url.value.trim()});await run(r.name,r.tracks,r.partial?`Spotify solo muestra las primeras ${r.tracks.length} canciones por enlace. Si tu lista es más larga, impórtala con el archivo CSV.`:'')});
  busy(text,async()=>{const file=text.elements.file.files[0];if(file?.size>5e6)throw Error('El archivo es demasiado grande.');const all=readTracks(file?await file.text():text.elements.text.value);await run(text.elements.name.value.trim()||file?.name.replace(/\.\w+$/,'').replaceAll('_',' ')||'Mi lista de Spotify',all,all.length>MAX?`Se importan como máximo ${MAX} canciones por lista.`:'')});
};
window.importPlaylist.readTracks=readTracks;
})();
