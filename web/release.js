// Release notice shared by existing accounts and first-time listeners.
(() => {
  // The release number comes from the server (RELEASE_VERSION) so the notice never drifts.
  const version=document.querySelector('meta[name="ivox-release"]')?.content||'6.0',seen=new Set();
  // From 5.0 Anubis comes alive: a full dance and glowing blue eyes.
  const era=parseFloat(version)>=5?' anubis-awake':'';
  // From 6.0 a night sky crosses the art panel: twinkling stars and shooting stars.
  const sky=parseFloat(version)>=6?`<div class="release-sky" aria-hidden="true">${[[12,18],[78,10],[30,62],[86,48],[55,30],[20,86],[70,80],[42,8],[92,72],[6,50]].map(([x,y],i)=>`<i class="sky-star" data-sky="${x} ${y} ${(i*.37)%2.4}"></i>`).join('')}<span class="shooting-star"></span><span class="shooting-star late"></span></div>`:'';
  const mascot=`<svg class="anubis${era}" viewBox="0 0 240 260" aria-hidden="true" fill="none">
    <defs><filter id="anubis-glow" x="-200%" y="-200%" width="500%" height="500%"><feGaussianBlur stdDeviation="3" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter></defs>
    <ellipse cx="120" cy="242" rx="66" ry="7" fill="#d4af37" opacity=".15"/>
    <g class="anubis-body" stroke="#d4af37" stroke-width="3" stroke-linejoin="round">
      <path d="M78 221 87 158h66l9 63-42 17Z" fill="#152858"/>
      <path d="m89 161 31 33 31-33M84 180l36 32 36-32M81 199l39 30 39-30"/>
      <path d="M108 143h25v28l-13 13-13-13Z" fill="#17171d"/>
      <g class="anubis-head">
        <path d="M79 100 72 20q0-9 6-1l35 65M133 82l29-67q5-9 6 1l-5 86" fill="#17171d"/>
        <path d="m81 39 7 49 15-3ZM159 39l-16 47 14 5Z" fill="#8f6f1d" stroke="none"/>
        <path d="m80 92 38-18 44 19 9 40-29 30-38-8-24-34Z" fill="#17171d"/>
        <path d="m145 110 48 14-7 14-46 4-23-14" fill="#17171d"/>
        <path d="m184 123 9 1-7 9-7-4Z" fill="#d4af37"/>
        <path class="anubis-eye" d="m136 102 16 5-14 5" fill="#f0d77c"/>
        <path d="m91 109 13 33M98 101l14 44M109 93l13 52" stroke="#8f6f1d" stroke-width="2"/>
        <path d="m145 136 21 1" stroke-width="2"/>
      </g>
      <path d="m85 174-15 31 10 10" stroke-width="10" stroke-linecap="round"/>
      <g class="anubis-arm"><path d="M155 174l20 24 12-14" stroke-width="10" stroke-linecap="round"/>
      <path d="M190 150v72m-8-68 8-9 8 9-8 10Z" fill="#d4af37"/></g>
    </g>
    <g class="anubis-notes" fill="#f0d77c"><path d="M42 105v24a6 6 0 1 1-4-6v-22l17-4v10Z"/><path d="M195 63v20a5 5 0 1 1-4-5V60l14 5v7Z"/></g>
  </svg>`;
  const modal=document.createElement('dialog');modal.className='release-dialog';
  modal.setAttribute('aria-labelledby','release-title');modal.setAttribute('aria-describedby','release-description');
  modal.innerHTML=`<button class="release-close" aria-label="Cerrar novedades">×</button>
    <div class="release-art">${sky}${mascot}<span class="release-version">Ivox-Astra ${version}</span></div>
    <div class="release-copy"><h1 id="release-title">Tu música. Una nueva era.</h1>
    <p id="release-description">Ivox-Astra ${version} ya está aquí. Tu música, con menos espera y más por descubrir.</p>
    <ul><li><strong>Tu música suena también en el ordenador.</strong><span>Ordenador, iPhone o iPad: todas las canciones llegan por el mismo camino rápido y estable.</span></li>
    <li><strong>Suena la que eliges.</strong><span>Pulsas una canción y empieza esa, al instante. Si algo falla, se queda contigo para reintentarlo.</span></li>
    <li><strong>Música sin cortes con el iPhone bloqueado.</strong><span>La cola sigue sonando de una canción a la siguiente aunque apagues la pantalla.</span></li>
    <li><strong>Un cielo nuevo.</strong><span>Anubis baila bajo estrellas fugaces, con sus ojos azules encendidos.</span></li></ul>
    <button class="primary release-start">Entrar a Ivox-Astra ${version}</button></div>`;
  // The page's security policy ignores style attributes in markup; set them from here.
  modal.querySelectorAll('[data-sky]').forEach(star=>{const [x,y,delay]=star.dataset.sky.split(' ');star.style.left=x+'%';star.style.top=y+'%';star.style.animationDelay=delay+'s'});
  document.body.append(modal);
  window.showRelease=()=>{if(!modal.open)modal.showModal()};
  let account=null;
  const key=id=>`ivox:release:${version}:${id}`;
  const dismiss=()=>{if(account!==null){seen.add(account);try{localStorage.setItem(key(account),'seen')}catch{}}modal.close()};
  modal.querySelector('.release-close').onclick=dismiss;modal.querySelector('.release-start').onclick=dismiss;
  modal.addEventListener('cancel',event=>{event.preventDefault();dismiss()});
  function sync(){
    if(typeof me==='undefined'||!me){if(modal.open)modal.close();account=null;return}
    const container=document.querySelector('.account');if(!container)return;
    account=String(me.id);
    if(!container.querySelector('.release-trigger')){
      const button=document.createElement('button');button.className='release-trigger';button.textContent=`Ivox-Astra ${version}`;button.setAttribute('aria-label',`Novedades de Ivox-Astra ${version}`);
      button.onclick=()=>{if(!modal.open)modal.showModal()};container.prepend(button);
    }
    let dismissed=seen.has(account);try{dismissed ||= localStorage.getItem(key(account))==='seen'}catch{}
    if(!dismissed&&!modal.open&&!document.querySelector('#dialog[open]'))modal.showModal();
  }
  new MutationObserver(sync).observe(document.querySelector('#app'),{childList:true,subtree:true});sync();
})();
