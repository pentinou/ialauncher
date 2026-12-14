/* IA Launcher — onglet Vidéo, mode Expert : un projet de film étape par étape
   (histoire → personnages et lieux → découpage → vidéo des plans), chaque étape proposée
   par le LLM, modifiable à la main, corrigeable par une consigne, puis validée.
   Le mode Basique est la page de gen.js, inchangée. Côté serveur : studio.py et comfyui.py. */
'use strict';

const ST = {expert: LS.get('video.expert', false), info: null, p: null};
const ST_STAGES = [['histoire', 'Histoire'], ['personnages', 'Personnages et lieux'], ['plans', 'Découpage en plans']];
const ST_STATE = {vide: ['à faire', ''], propose: ['à valider', 'acc'], valide: ['✓ validé', 'ok'], a_revoir: ['⚠ à revoir : l’étape précédente a changé', 'warn']};

// coquille de l'onglet Vidéo : bascule Basique / Expert au-dessus des deux pages
function studioShell(basic) {
  return `<section class="card row-inline"><b>Mode :</b>
    <button class="btn small ${ST.expert ? '' : 'on'}" id="vm-basic" onclick="setVideoMode(false)">Basique</button>
    <button class="btn small ${ST.expert ? 'on' : ''}" id="vm-expert" onclick="setVideoMode(true)">Expert</button>
    <span class="muted small">${infoTip('<b>Basique</b> : un clip à partir d’un prompt (stable-diffusion.cpp). <b>Expert</b> : un projet de film. Vous donnez une idée (une phrase suffit) ou un scénario détaillé, et vos images de référence. L’IA propose l’histoire, les fiches des personnages et des lieux, puis le découpage en plans. À chaque étape, vous modifiez, demandez une correction ou validez. Les plans sont ensuite générés par ComfyUI.')}</span></section>
    <div id="video-basic" class="${ST.expert ? 'hidden' : ''}">${basic}</div><div id="video-expert" class="${ST.expert ? '' : 'hidden'}"></div>`;
}

function setVideoMode(expert) {
  ST.expert = expert; LS.set('video.expert', expert);
  $('video-basic').classList.toggle('hidden', expert); $('video-expert').classList.toggle('hidden', !expert);
  $('vm-basic').classList.toggle('on', !expert); $('vm-expert').classList.toggle('on', expert);
  loadVisual('video');
}

async function loadStudio() {
  try { ST.info = await api('/api/studio'); } catch (e) { toast(e.message); return; }
  const pid = ST.p ? ST.p.id : LS.get('studio.project', '');
  if (pid && ST.info.projects.some(x => x.id === pid)) return openProject(pid);
  ST.p = null; renderStudio();
}

// ------------------------------------------------------------------ moteurs et liste des projets
function studioEngines() {
  const c = ST.info.comfy, s = c.service;
  const lbl = {ready: 'prêt', starting: 'démarrage…', error: 'erreur', stopped: 'arrêté'}[s.state] || s.state;
  return `<section class="card"><h1>Moteurs ${infoTip('<b>ComfyUI</b> génère les plans (Wan 2.2), à partir des modèles déjà téléchargés par le launcher : rien n’est recopié. Il démarre tout seul au premier plan à générer, et laisse la carte graphique aux autres onglets quand il le faut. Le <b>modèle de texte</b> écrit l’histoire, les fiches et le découpage. Il doit tourner sur la même carte : il est chargé et déchargé à tour de rôle avec la vidéo. S’il sait lire les images (fichier mmproj, comme Qwen3.8), il voit aussi vos images de référence.')}</h1>
    <div class="grow"><label>ComfyUI</label><div>${c.installed
      ? `<span class="pill ${s.state === 'ready' ? 'ok' : s.state === 'error' ? 'err' : s.state === 'starting' ? 'busy' : ''}">${lbl}</span>
         ${s.state === 'ready' ? `<a class="link small" href="${esc(c.url)}" target="_blank">ouvrir l’interface de ComfyUI</a> <button class="btn small" onclick="stopComfy()">arrêter</button>` : ''}
         ${s.state === 'error' ? `<span class="small muted">${esc(s.error)}</span>` : ''}
         <button class="btn small" onclick="installComfy()">mettre à jour</button>
         ${c.torch_outdated ? `<div class="warn-item">PyTorch ${esc(c.torch)} : ComfyUI tourne bien plus lentement qu’avec CUDA 13, que votre pilote supporte.
           <button class="btn small primary" onclick="installComfy()">Passer à ${esc(c.torch_cuda)}</button></div>` : ''}`
      : `<span class="muted small">pas installé (≈ 6 Go : Python, PyTorch, ComfyUI et son nœud GGUF)</span> <button class="btn primary small" onclick="installComfy()">Installer ComfyUI</button>`}</div></div>
    <div id="st-comfy-job"></div>
    <div class="grow"><label>Images</label><div>${ST.info.image_model ? `<span class="pill ok">${esc(ST.info.image_model)}</span> <span class="small muted">images de référence des fiches et images de départ des plans (stable-diffusion.cpp)</span>`
      : '<span class="small muted">aucun modèle d’image : téléchargez FLUX.2 klein 9B dans l’onglet Image (il reprend vos images de référence)</span>'}</div></div>
    <div class="grow"><label>Vidéo</label><div>${[['wan2.2-t2v-a14b', 'Wan 2.2 T2V A14B', 'texte → vidéo'], ['wan2.2-i2v-a14b', 'Wan 2.2 I2V A14B', 'image de départ → vidéo']].map(([id, n, what]) =>
      ST.info.wan[id] ? `<span class="pill ok" title="${what}">${n}</span>` : `<button class="btn small" onclick="stDownload('${id}', '${n}', '≈ 19 Go')" title="${what}">télécharger ${n} (≈ 19 Go)</button>`).join(' ')}</div></div>
    <div class="grow"><label>Prises rapides ${infoTip('Les LoRA <b>Lightning</b> de Wan 2.2 (lightx2v) font une prise en 4 étapes au lieu de 10, sans prompt négatif : le calcul est environ 5 fois plus court. Le mouvement est parfois un peu moins riche. Décochez pour revenir aux 10 étapes, par exemple pour refaire la prise d’un plan important.')}</label><div>
      <label class="small"><input type="checkbox" ${ST.info.fast ? 'checked' : ''} onchange="stSetFast(this.checked)"> Lightning, 4 étapes</label>
      ${[['t2v', 'texte → vidéo', '≈ 1,2 Go'], ['i2v', 'image → vidéo', '≈ 1,4 Go']].map(([k, what, size]) =>
        ST.info.lightning[k] ? `<span class="pill ok">Lightning ${k.toUpperCase()}</span>` : `<button class="btn small" onclick="stDownload('wan2.2-${k}-lightning', 'Wan 2.2 ${k.toUpperCase()} Lightning', '${size}')" title="${what}">télécharger Lightning ${k.toUpperCase()} (${size})</button>`).join(' ')}</div></div>
    <div class="grow"><label>Voix ${infoTip('<b>Qwen3-TTS</b> (Qwen, Apache 2.0) : chaque personnage a sa voix, créée d’après la description de sa fiche ou clonée sur un extrait que vous fournissez, puis toutes ses répliques sont dites avec elle. Parle français et 9 autres langues.')}</label><div>${ST.info.sound.tts
      ? '<span class="pill ok">Qwen3-TTS</span>' : `<button class="btn small" onclick="stInstallSound('tts')">installer Qwen3-TTS (≈ 14 Go)</button>`}</div></div>
    <div class="grow"><label>Bruitages ${infoTip('<b>ThinkSound</b> (Alibaba, Apache 2.0) : il regarde les images de la prise, lit la description des sons du plan et génère les bruits et l’ambiance synchronisés (sans musique ni paroles). Son VAE vient de Stable Audio Open (licence communautaire de Stability AI).')}</label><div>${ST.info.sound.foley
      ? '<span class="pill ok">ThinkSound</span>' : `<button class="btn small" onclick="stInstallSound('foley')">installer ThinkSound (≈ 30 Go)</button>`}</div></div>
    <div class="grow"><label>Modèle de texte</label><div><select id="st-model" onchange="studioSetModel(this.value)"></select>
      <span class="small muted">${ST.info.llm ? `lancé : ${esc(ST.info.llm.name || ST.info.llm.id || '')}${ST.info.vision ? ' · lit les images' : ''}` : 'chargé à la première demande'}</span></div></div></section>`;
}

async function studioModels() {
  let d; try { d = await api('/api/models'); } catch (e) { return; }
  const cur = ST.info.model, sel = $('st-model'); if (!sel) return;
  sel.innerHTML = (cur ? '' : '<option value="">— à choisir —</option>') + d.models.filter(m => !m.draft).map(m =>
    `<option value="${esc(m.id)}" ${m.id === cur ? 'selected' : ''}>${esc(m.name)} (${fmtG(m.size)})</option>`).join('');
}
async function studioSetModel(id) {
  try { await api('/api/studio/model', {id}); toast('Modèle du mode Expert enregistré'); ST.info.model = id; } catch (e) { toast(e.message); }
}
async function installComfy() {
  if (!confirm('Installer ou mettre à jour ComfyUI et PyTorch ?\nTéléchargement de plusieurs Go (PyTorch CUDA), quelques minutes. ComfyUI est arrêté pendant la mise à jour.')) return;
  try { const r = await api('/api/comfyui/install', {}); watchJob(r.job.id, 'st-comfy-job', loadStudio); } catch (e) { toast(e.message); }
}
async function stDownload(id, name, size) {
  if (!confirm(`Télécharger ${name} (${size}) ?`)) return;
  try { const r = await api('/api/gen/download', {id}); watchJob(r.job.id, 'st-comfy-job', loadStudio); } catch (e) { toast(e.message); }
}
async function stSetFast(on) {
  try { ST.info.fast = (await api('/api/studio/fast', {on})).fast; } catch (e) { toast(e.message); }
}
async function stInstallSound(what) {
  if (!confirm(what === 'tts' ? 'Installer Qwen3-TTS (voix) ?\nPyTorch et deux modèles : ≈ 14 Go.' : 'Installer ThinkSound (bruitages) ?\nPyTorch, le modèle et ses encodeurs d’images et de texte : ≈ 30 Go.')) return;
  try { const r = await api('/api/sound/install', {what}); watchJob(r.job.id, 'st-comfy-job', loadStudio); } catch (e) { toast(e.message); }
}
async function stopComfy() { await api('/api/comfyui/stop', {}); loadStudio(); }

function renderStudio() {
  const box = $('video-expert'); if (!box) return;
  if (ST.p) return renderProject();
  const list = ST.info.projects;
  box.innerHTML = studioEngines() + `<section class="card"><h1>Projets</h1>
    ${list.length ? `<div class="st-list">${list.map(x => `<div class="plan"><div><b>${esc(x.title)}</b><br><span class="small muted">${x.stage === 'terminé' ? 'toutes les étapes validées' : 'étape en cours : ' + esc((ST_STAGES.find(s => s[0] === x.stage) || [, x.stage])[1])} · ${new Date(x.updated * 1000).toLocaleString()}</span></div>
      <div><button class="btn small" onclick="openProject('${x.id}')">ouvrir</button></div></div>`).join('')}</div>` : '<p class="muted small">Aucun projet pour l’instant.</p>'}
    <h2 style="margin-top:14px">Nouveau projet</h2>
    <div class="grow"><label>Titre</label><div><input id="st-new-title" placeholder="facultatif : l’IA en proposera un" size="40"></div></div>
    <div class="grow"><label>Durée visée</label><div><input id="st-new-duree" type="number" min="5" step="5" value="60" style="width:80px"> secondes <span class="small muted">(un plan ≈ 4 s : une minute ≈ 15 plans)</span></div></div>
    <div class="grow"><label>Votre idée</label><div style="display:block"><textarea id="st-new-plot" rows="6" style="width:100%" placeholder="Une phrase suffit (« un renard perdu dans une ville sous la neige ») : l’IA vous proposera une histoire étoffée. Vous pouvez aussi coller un scénario détaillé : il sera gardé tel quel."></textarea></div></div>
    <div class="row-inline"><button class="btn primary" onclick="createProject()">Créer le projet</button><span class="small muted">Vos images de référence (personnage principal, décor…) s’ajoutent ensuite dans le projet.</span></div></section>`;
  studioModels();
}

async function createProject() {
  const plot = $('st-new-plot').value.trim();
  if (!plot) { toast('Écrivez votre idée, même en une phrase'); return; }
  try {
    const p = await api('/api/studio/create', {title: $('st-new-title').value, plot, duree: +$('st-new-duree').value || 60});
    ST.p = p; LS.set('studio.project', p.id); renderStudio();
  } catch (e) { toast(e.message); }
}

async function openProject(id) {
  try { ST.p = await api('/api/studio/project?id=' + id); } catch (e) { toast(e.message); ST.p = null; LS.set('studio.project', ''); renderStudio(); return; }
  LS.set('studio.project', id); renderStudio();
}
function closeProject() { ST.p = null; LS.set('studio.project', ''); loadStudio(); }
async function deleteProject() {
  if (!confirm(`Supprimer le projet « ${ST.p.title} », son histoire, ses fiches, son découpage et ses images de référence ?\n(Les vidéos déjà générées restent dans la galerie.)`)) return;
  await api('/api/studio/delete', {id: ST.p.id}); closeProject();
}

// ------------------------------------------------------------------ un projet
const stBadge = (st) => { const [t, c] = ST_STATE[st.state] || [st.state, '']; return `<span class="badge ${c}">${t}</span>`; };
const assetUrl = (f) => `/api/studio/asset?id=${ST.p.id}&f=${encodeURIComponent(f)}`;

function renderProject() {
  const p = ST.p, box = $('video-expert');
  const det = LS.get('studio.open', {});
  box.innerHTML = studioEngines() + `<section class="card"><div class="row-inline"><button class="btn small" onclick="closeProject()">← projets</button>
      <input value="${esc(p.title)}" size="36" onchange="stUpdate({title: this.value})" style="font-weight:600">
      <span class="small muted">durée visée</span><input type="number" min="5" step="5" value="${p.duree}" style="width:70px" onchange="stUpdate({duree: +this.value})"><span class="small muted">s</span>
      <span style="flex:1"></span><button class="btn small" onclick="deleteProject()">supprimer le projet</button></div>
    <div id="st-job"></div></section>
    ${stAssets(p)}
    ${ST_STAGES.map(([k, label], i) => `<section class="card"><h1><span class="num">${i + 1}</span> ${label} ${stBadge(p.stages[k])}</h1>${stStage(k)}</section>`).join('')}
    ${stSound(p)}
    ${stMontage(p)}`;
  studioModels();
}

function stAssets(p) {
  return `<section class="card"><h1>Images de référence ${infoTip('Votre personnage principal, un autre personnage, un décor, un objet… Donnez à chaque image une légende (« Léa, l’héroïne »). La description sert à garder le personnage identique d’un plan à l’autre : écrivez-la, ou demandez-la à l’IA (si le modèle lit les images). Les fiches des personnages et des lieux s’y rattachent.')}</h1>
    <div class="row-inline"><input id="st-asset-name" placeholder="légende (ex. Léa, l’héroïne)" size="30"><input type="file" id="st-asset-file" accept="image/png,image/jpeg,image/webp" multiple onchange="stUpload(this)"></div>
    <div class="st-list">${p.assets.map(a => `<div class="st-asset"><img src="${assetUrl(a.file)}" alt="" onclick="window.open(this.src)">
      <div class="grow1"><input value="${esc(a.name)}" size="30" onchange="stAsset('${a.file}', {name: this.value})">
        <textarea rows="3" style="width:100%" placeholder="description (apparence, tenue, style…)" onchange="stAsset('${a.file}', {note: this.value})">${esc(a.note)}</textarea>
        <div class="row-inline"><button class="btn small" onclick="stAi('decrire', null, '${a.file}')">🔍 décrire par l’IA</button><button class="link small" onclick="stDelAsset('${a.file}')">supprimer</button></div></div></div>`).join('') || '<p class="small muted">Aucune image pour l’instant.</p>'}</div></section>`;
}

function stUpload(input) {
  const files = [...input.files]; input.value = '';
  files.forEach(file => {
    const r = new FileReader();
    r.onload = async () => {
      try { ST.p = await api('/api/studio/asset', {id: ST.p.id, name: $('st-asset-name').value || file.name.replace(/\.\w+$/, ''), data: r.result}); renderProject(); }
      catch (e) { toast(e.message); }
    };
    r.readAsDataURL(file);
  });
}
async function stAsset(file, b) { try { ST.p = await api('/api/studio/asset/update', {id: ST.p.id, file, ...b}); } catch (e) { toast(e.message); } }
async function stDelAsset(file) {
  if (!confirm('Supprimer cette image de référence ?')) return;
  try { ST.p = await api('/api/studio/asset/delete', {id: ST.p.id, file}); renderProject(); } catch (e) { toast(e.message); }
}

async function stUpdate(b, redraw) {
  const states = (p) => ST_STAGES.map(([k]) => p.stages[k].state).join();
  try {
    const before = states(ST.p);
    ST.p = await api('/api/studio/update', {id: ST.p.id, ...b});
    if (redraw || states(ST.p) !== before) renderProject();   // une étape modifiée redevient « à valider »
  } catch (e) { toast(e.message); renderProject(); }
}

// tâche du LLM (file « gen ») : suivie dans le bloc du projet, puis le projet est relu
async function stAi(action, stage, extra, index) {
  const b = {id: ST.p.id, action, stage};
  if (action === 'decrire') b.instruction = extra;
  else if (extra !== undefined && extra !== null) b.instruction = extra;
  if (index !== undefined && index !== null) b.index = index;
  if (action === 'corriger' && !(b.instruction || '').trim()) { toast('Écrivez d’abord la consigne de correction'); return; }
  delete b.id;
  return stJob('/api/studio/ai', b);
}
const stFix = (inputId, stage, index) => stAi('corriger', stage, $(inputId).value, index);

// boîte « consigne de correction » d'une étape ou d'un élément
const fixBox = (id, stage, index, ph) => `<div class="row-inline"><input id="${id}" placeholder="${esc(ph)}" style="flex:1;min-width:220px">
  <button class="btn small" onclick="stFix('${id}', '${stage}', ${index === undefined ? 'null' : JSON.stringify(index).replace(/"/g, '&quot;')})">✎ corriger avec l’IA</button></div>`;

function stValidate(k) {
  const s = ST.p.stages[k];
  if (s.state === 'vide') return '';
  return s.state === 'valide'
    ? `<div class="row-inline"><button class="btn small" onclick="stUpdate({stage: '${k}', state: 'propose'}, true)">rouvrir pour modifier</button></div>`
    : `<div class="row-inline"><button class="btn primary" onclick="stUpdate({stage: '${k}', state: 'valide'}, true)">✓ Valider cette étape</button><span class="small muted">L’étape suivante part de ce qui est validé ici.</span></div>`;
}
const stHistory = (s) => s.history.length ? `<details class="small muted"><summary>${s.history.length} correction${s.history.length > 1 ? 's' : ''} demandée${s.history.length > 1 ? 's' : ''}</summary>${s.history.map(h => `<div>· ${esc(h.instruction)}</div>`).join('')}</details>` : '';

function stStage(k) {
  const p = ST.p, s = p.stages[k], prev = ST_STAGES.findIndex(x => x[0] === k) - 1;
  const ready = prev < 0 || p.stages[ST_STAGES[prev][0]].state === 'valide';
  if (k === 'histoire') return stStory(p, s);
  if (!ready && s.state === 'vide') return `<p class="small muted">Validez d’abord l’étape « ${ST_STAGES[prev][1]} ».</p>`;
  const gen = `<div class="row-inline"><button class="btn ${s.state === 'vide' ? 'primary' : 'small'}" ${ready ? '' : 'disabled'} onclick="${s.state === 'vide' ? '' : 'if (!confirm(\'Tout regénérer ? Vos modifications de cette étape seront remplacées.\')) return; '}stAi('generer', '${k}')">${s.state === 'vide' ? '✨ Proposer' : '↻ tout regénérer'} ${k === 'plans' ? 'le découpage' : 'les fiches'}</button></div>`;
  if (k === 'personnages') return gen + stFiches(s) + (s.state !== 'vide' ? fixBox('st-fix-personnages', 'personnages', undefined, 'consigne pour toutes les fiches (ex. « ajoute le chat de Léa », « l’action se passe en 1920 »)') : '') + stHistory(s) + stValidate(k);
  return gen + stPlans(s) + (s.state !== 'vide' ? fixBox('st-fix-plans', 'plans', undefined, 'consigne pour tout le découpage (ex. « plus de gros plans », « coupe la scène du marché »)') : '') + stHistory(s) + stValidate(k);
}

function stStory(p, s) {
  let h = `<div class="grow"><label>Votre idée</label><div style="display:block"><textarea rows="4" style="width:100%" onchange="stUpdate({plot: this.value})">${esc(p.plot)}</textarea>
    <div class="row-inline"><button class="btn ${s.state === 'vide' ? 'primary' : 'small'}" onclick="stAi('analyse')">${s.state === 'vide' ? '✨ Analyser mon idée' : '↻ réanalyser'}</button>
    <button class="btn small" onclick="stAi('etoffer')" title="même si votre texte est déjà détaillé">étoffer quand même</button>
    <span class="small muted">Idée simple : l’IA propose une version étoffée. Scénario détaillé : il est gardé tel quel.</span></div></div></div>`;
  if (s.state === 'vide') return h;
  h += `${s.remarque ? `<div class="warn-item info"><b>${s.simple ? 'Version étoffée proposée' : 'Votre texte est assez détaillé : il est gardé tel quel'}</b> — ${esc(s.remarque)}</div>` : ''}
    <div class="grow"><label>Histoire retenue</label><div style="display:block"><textarea rows="${Math.min(24, 4 + (s.text || '').split('\n').length)}" style="width:100%" onchange="stUpdate({stage: 'histoire', text: this.value}, true)">${esc(s.text)}</textarea>
    ${s.text !== p.plot ? `<button class="link small" onclick="stUpdate({stage: 'histoire', text: ST.p.plot}, true)">reprendre mon texte tel quel</button>` : ''}</div></div>
    ${fixBox('st-fix-histoire', 'histoire', undefined, 'consigne de correction (ex. « la fin doit être heureuse », « ajoute un chien », « plus sombre »)')}
    ${stHistory(s)}${stValidate('histoire')}`;
  return h;
}

// ---- fiches des personnages et des lieux
function stFiches(s) {
  if (s.state === 'vide') return '';
  const opts = (cur) => `<option value="">— aucune —</option>` + ST.p.assets.map(a => `<option value="${a.file}" ${a.file === cur ? 'selected' : ''}>${esc(a.name)}</option>`).join('');
  const field = (key, i, f, label, rows) => `<div class="grow"><label>${label}</label><div style="display:block">${rows
    ? `<textarea rows="${rows}" style="width:100%" onchange="stItem('${key}', ${i}, '${f}', this.value)">${esc(s[key][i][f])}</textarea>`
    : `<input style="width:100%" value="${esc(s[key][i][f])}" onchange="stItem('${key}', ${i}, '${f}', this.value)">`}</div></div>`;
  const card = (key, i, x) => `<div class="st-item">${x.image ? `<img class="st-ref" src="${assetUrl(x.image)}" alt="">` : ''}
    ${field(key, i, 'nom', 'Nom')}${key === 'personnages' ? field(key, i, 'role', 'Rôle') + field(key, i, 'apparence', 'Apparence', 3) + field(key, i, 'tenue', 'Tenue', 2) + stVoice(x, 'personnages', i) : field(key, i, 'description', 'Description', 3)}
    <div class="grow"><label>Image de réf.</label><div><select onchange="stItem('${key}', ${i}, 'image', this.value, true)">${opts(x.image)}</select>
      <button class="btn small" onclick="stJob('/api/studio/fiche-image', {key: '${key}', index: ${i}})" title="à partir du prompt de la fiche ; l’image rejoint vos images de référence">🖼 ${x.image ? 'en générer une autre' : 'générer'}</button></div></div>
    ${field(key, i, 'prompt', 'Prompt (anglais)', 2)}
    ${fixBox(`st-fix-${key}-${i}`, 'personnages', (key === 'personnages' ? 'p' : 'l') + i, `consigne pour « ${x.nom} » seulement`)}
    <div class="row-inline"><button class="link small" onclick="stDelItem('${key}', ${i})">retirer</button></div></div>`;
  return `<h2>Personnages</h2>${s.personnages.map((x, i) => card('personnages', i, x)).join('') || '<p class="small muted">aucun</p>'}
    <h2>Lieux</h2>${s.lieux.map((x, i) => card('lieux', i, x)).join('') || '<p class="small muted">aucun</p>'}`;
}

// voix d'un personnage ou du narrateur : description (Qwen3-TTS la suit), extrait créé ou fourni
function stVoice(x, key, i) {
  const desc = key === 'narrateur'
    ? `<textarea rows="2" style="width:100%" onchange="stUpdate({narrateur: this.value})">${esc(x.voix || '')}</textarea>`
    : `<textarea rows="2" style="width:100%" placeholder="sexe, âge, timbre, ton, débit… (ex. jeune femme, voix claire et vive, un peu moqueuse)" onchange="stItem('personnages', ${i}, 'voix', this.value)">${esc(x.voix || '')}</textarea>`;
  return `<div class="grow"><label>Voix ${infoTip('Décrivez la voix, puis « créer la voix » : Qwen3-TTS en fait un court extrait (sa première réplique du film). Écoutez-le ; s’il ne convient pas, changez la description et recommencez. Vous pouvez aussi donner un extrait de quelques secondes d’une vraie voix (la vôtre, avec son accord pour une autre) : écrire ce qu’elle dit rend le clonage plus fidèle. Toutes les répliques du personnage sont dites avec cette voix.')}</label><div style="display:block">${desc}
    <div class="row-inline">${x.voix_ref ? `<audio src="${assetUrl(x.voix_ref)}" controls preload="none"></audio>` : '<span class="small muted">pas encore de voix</span>'}
      <button class="btn small" onclick="stJob('/api/studio/voice', {key: '${key}', index: ${i}})">🎙 ${x.voix_ref ? 'recréer' : 'créer'} la voix</button>
      <label class="btn small">📂 mon extrait<input type="file" accept="audio/*" hidden onchange="stVoiceUpload(this, '${key}', ${i})"></label></div>
    ${x.voix_ref ? `<div class="small muted">extrait : « ${esc(x.voix_texte || 'sans transcription')} »</div>` : ''}</div></div>`;
}
function stVoiceUpload(input, key, index) {
  const file = input.files[0]; input.value = ''; if (!file) return;
  const texte = prompt('Que dit-on dans cet extrait ? (facultatif : la transcription rend la voix plus fidèle)', '');
  if (texte === null) return;
  const r = new FileReader();
  r.onload = async () => {
    try { ST.p = await api('/api/studio/voice/upload', {id: ST.p.id, key, index, data: r.result, texte}); renderProject(); }
    catch (e) { toast(e.message); }
  };
  r.readAsDataURL(file);
}

function stItem(key, i, f, v, redraw) {
  const stage = key === 'items' ? 'plans' : 'personnages', list = ST.p.stages[stage][key].map(x => ({...x}));
  list[i][f] = f === 'duree' ? +v : f === 'personnages' ? v.split(',').map(t => t.trim()).filter(Boolean) : v;
  stUpdate({stage, [key]: list}, redraw);
}
function stDelItem(key, i) {
  const stage = key === 'items' ? 'plans' : 'personnages', list = ST.p.stages[stage][key].filter((_, j) => j !== i);
  stUpdate({stage, [key]: list}, true);
}

// ---- découpage
function stPlans(s) {
  if (s.state === 'vide') return '';
  const total = s.items.reduce((a, x) => a + (+x.duree || 0), 0);
  const f = (i, k, label, rows) => `<div class="grow"><label>${label}</label><div style="display:block">${rows
    ? `<textarea rows="${rows}" style="width:100%" onchange="stItem('items', ${i}, '${k}', this.value)">${esc(s.items[i][k])}</textarea>`
    : `<input style="width:100%" value="${esc(k === 'personnages' ? (s.items[i][k] || []).join(', ') : s.items[i][k])}" onchange="stItem('items', ${i}, '${k}', this.value)">`}</div></div>`;
  return `<p class="small muted">${s.items.length} plans · ${Math.round(total)} s au total</p>
    <div class="row-inline"><button class="btn small" onclick="stAll('image')">🖼 images de départ manquantes</button><button class="btn small" onclick="stAll('video')">🎬 une prise pour chaque plan qui n’en a pas</button>
      <span class="small muted">${infoTip('Chaque plan devient une tâche de la file « gen » : elles s’enchaînent seules, dans l’ordre. Une prise prend plusieurs minutes.')}</span></div>` + s.items.map((x, i) => `<details class="st-item" ${i < 3 ? 'open' : ''}>
    <summary><b>Plan ${i + 1}</b> · ${esc(x.duree)} s · ${esc(x.lieu)} — <span class="muted">${esc(x.action)}</span>${(x.videos || []).length ? ` · 🎬 ${x.videos.length}` : ''}</summary>
    <div class="grow"><label>Durée</label><div><input type="number" min="1" max="5" step="0.5" value="${esc(x.duree)}" style="width:70px" onchange="stItem('items', ${i}, 'duree', this.value)"> s</div></div>
    ${f(i, 'lieu', 'Lieu')}${f(i, 'personnages', 'Personnages')}${f(i, 'action', 'Action', 2)}${f(i, 'camera', 'Caméra')}${f(i, 'dialogue', 'Dialogue', 2)}${f(i, 'sons', 'Sons (anglais)', 2)}${f(i, 'prompt', 'Prompt (anglais)', 4)}
    ${fixBox(`st-fix-plan-${i}`, 'plans', i, `consigne pour le plan ${i + 1} seulement`)}
    ${stFrame(x, i)}
    <div class="row-inline"><button class="btn small" onclick="stShot(${i})">🎬 ${x.image ? 'animer l’image de départ (Wan 2.2 I2V)' : 'générer à partir du texte (Wan 2.2 T2V)'}</button><span class="small muted">chaque essai est une nouvelle prise</span>
      <span style="flex:1"></span><button class="link small" onclick="stDelItem('items', ${i})">retirer ce plan</button></div>
    ${(x.videos || []).length ? `<div class="gallery">${x.videos.map(u => `<div class="gthumb st-take ${x.retenue === u ? 'st-kept' : ''}"><video src="${esc(u)}" controls muted preload="metadata"></video>
      <div class="row-inline">${x.retenue === u ? '<b class="small">★ retenue</b>' : `<button class="btn small" onclick="stTake(${i}, '${esc(u)}', 'retenir')">☆ retenir</button>`}
      <button class="link small" onclick="stTake(${i}, '${esc(u)}', 'retirer')">retirer</button></div></div>`).join('')}</div>` : ''}
    ${stShotSound(x, i)}</details>`).join('');
}

// image de départ d'un plan : générée (avec les images de référence de ses personnages et de son lieu) ou choisie
function stFrame(x, i) {
  const opts = `<option value="">— choisir une de vos images —</option>` + ST.p.assets.map(a => `<option value="${a.file}">${esc(a.name)}</option>`).join('');
  return `<div class="grow"><label>Image de départ ${infoTip('L’image que la vidéo anime : elle fixe le personnage, le décor et le cadrage, le prompt décrit le mouvement. Générée, elle reprend les images de référence des personnages et du lieu du plan (d’après leurs fiches). Sans image, le plan est généré à partir du texte seul.')}</label>
    <div>${x.image ? `<img class="st-frame" src="${assetUrl(x.image)}" alt="" onclick="window.open(this.src)">` : '<span class="small muted">aucune : texte seul</span>'}
    <button class="btn small" onclick="stJob('/api/studio/shot-image', {index: ${i}})">🖼 ${x.image ? 'en générer une autre' : 'générer'}</button>
    <select onchange="stSetFrame(${i}, this.value)">${opts}</select>
    ${x.image ? `<button class="link small" onclick="stSetFrame(${i}, '')">retirer</button>` : ''}</div></div>`;
}
async function stSetFrame(i, file) {
  try { ST.p = await api('/api/studio/shot-image/set', {id: ST.p.id, index: i, file}); renderProject(); } catch (e) { toast(e.message); }
}
async function stTake(i, url, action) {
  try { ST.p = await api('/api/studio/take', {id: ST.p.id, index: i, url, action}); renderProject(); } catch (e) { toast(e.message); }
}

// une tâche du projet (file « gen ») suivie dans le bloc du projet ; le projet est relu à la fin.
// quiet : tâche d'un lot, suivie seulement dans la barre des tâches (le bloc montre la première)
async function stJob(url, b, quiet) {
  try {
    const r = await api(url, {id: ST.p.id, ...b}), pid = ST.p.id;
    if (r.ahead && !quiet) toast(`En file d’attente : ${r.ahead} tâche${r.ahead > 1 ? 's' : ''} avant celle-ci`);
    watchJob(r.job.id, quiet ? '' : 'st-job', () => { if (ST.p && ST.p.id === pid) openProject(pid); });
    $('st-job').scrollIntoView({block: 'nearest'});
    return r;
  } catch (e) { toast(e.message); }
}
const stShot = (i) => stJob('/api/studio/shot', {index: i});

async function stAll(what) {
  const items = ST.p.stages.plans.items;
  const todo = items.map((x, i) => i).filter(i => what === 'image' ? !items[i].image : !(items[i].videos || []).length);
  if (!todo.length) { toast(what === 'image' ? 'Tous les plans ont leur image de départ' : 'Tous les plans ont au moins une prise'); return; }
  if (!confirm(`${todo.length} plan${todo.length > 1 ? 's' : ''} : ${todo.map(i => i + 1).join(', ')}.\n${what === 'image' ? 'Générer leur image de départ ?' : 'Générer une prise de chacun ? Plusieurs minutes par plan.'}`)) return;
  for (const [n, i] of todo.entries()) await stJob(what === 'image' ? '/api/studio/shot-image' : '/api/studio/shot', {index: i}, n > 0);
  toast(`${todo.length} tâche${todo.length > 1 ? 's' : ''} en file d’attente`);
}

// ---- son d'un plan : ses répliques et les bruitages de sa prise (celle du film)
function stShotSound(x, i) {
  const take = x.retenue || (x.videos || []).slice(-1)[0], fol = take && (x.bruitages || {})[take];
  const stale = x.voix && x.voix_texte !== x.dialogue;
  return `<div class="grow"><label>Son</label><div style="display:block">
    <div class="row-inline">${x.voix ? `<audio src="${assetUrl(x.voix)}" controls preload="none"></audio>` : ''}
      <button class="btn small" ${(x.dialogue || '').trim() ? '' : 'disabled title="pas de dialogue dans ce plan"'} onclick="stJob('/api/studio/shot-voice', {index: ${i}})">🎙 ${x.voix ? 'redire' : 'dire'} les répliques</button>
      ${stale ? '<span class="small" style="color:var(--warn)">le dialogue a changé depuis : à redire</span>' : ''}</div>
    <div class="row-inline">${fol ? `<audio src="${assetUrl(fol)}" controls preload="none"></audio>` : ''}
      <button class="btn small" ${take ? '' : 'disabled title="pas encore de prise"'} onclick="stJob('/api/studio/shot-foley', {index: ${i}})">🔊 ${fol ? 'refaire les' : ''} bruitages de la prise${x.retenue ? ' retenue' : ''}</button></div></div></div>`;
}

// ---- son du film : narrateur et lots
function stSound(p) {
  const items = p.stages.plans.items;
  const talk = items.filter(x => (x.dialogue || '').trim()).length, said = items.filter(x => x.voix && x.voix_texte === x.dialogue).length;
  const took = items.filter(x => x.retenue || (x.videos || []).length).length, fol = items.filter(x => (x.bruitages || {})[x.retenue || (x.videos || []).slice(-1)[0]]).length;
  return `<section class="card"><h1><span class="num">4</span> Son ${infoTip('Chaque plan a ses répliques (champ Dialogue, une ligne « Nom : réplique » par personnage ; « Narrateur : … » pour une voix off) et les bruitages de sa prise (champ Sons). Tout s’écoute et se refait plan par plan dans le découpage ; ces boutons lancent les plans qui n’en ont pas encore.')}</h1>
    ${items.length ? `<p class="small muted">Répliques dites : ${said} plan${said > 1 ? 's' : ''} sur ${talk} avec dialogue · bruitages : ${fol} sur ${took} plan${took > 1 ? 's' : ''} avec une prise.</p>
    <div class="row-inline"><button class="btn small" onclick="stAllSound('voice')">🎙 dire les répliques manquantes</button><button class="btn small" onclick="stAllSound('foley')">🔊 bruitages manquants</button></div>` : '<p class="small muted">Pas encore de découpage.</p>'}
    <h2>Narrateur</h2>${stVoice(p.narrateur || {nom: 'Narrateur', voix: ''}, 'narrateur', 0)}</section>`;
}
async function stAllSound(what) {
  const items = ST.p.stages.plans.items, take = (x) => x.retenue || (x.videos || []).slice(-1)[0];
  const todo = items.map((x, i) => i).filter(i => what === 'voice' ? (items[i].dialogue || '').trim() && !(items[i].voix && items[i].voix_texte === items[i].dialogue)
                                                                   : take(items[i]) && !(items[i].bruitages || {})[take(items[i])]);
  if (!todo.length) { toast(what === 'voice' ? 'Toutes les répliques sont dites' : 'Toutes les prises ont leurs bruitages'); return; }
  if (!confirm(`${todo.length} plan${todo.length > 1 ? 's' : ''} : ${todo.map(i => i + 1).join(', ')}.\n${what === 'voice' ? 'Dire leurs répliques ?' : 'Générer leurs bruitages ? Une à deux minutes par plan.'}`)) return;
  for (const [n, i] of todo.entries()) await stJob(what === 'voice' ? '/api/studio/shot-voice' : '/api/studio/shot-foley', {index: i}, n > 0);
  toast(`${todo.length} tâche${todo.length > 1 ? 's' : ''} en file d’attente`);
}

// ---- montage
function stMontage(p) {
  const items = p.stages.plans.items, m = p.montage;
  const ok = items.filter(x => (x.videos || []).length).length;
  return `<section class="card"><h1><span class="num">5</span> Montage ${infoTip('Les plans sont mis bout à bout dans l’ordre du découpage : la prise retenue (★) de chaque plan, sinon sa dernière prise, avec ses bruitages et ses répliques (étape 4). Une réplique plus longue que la prise prolonge sa dernière image. Le film (MP4) rejoint la galerie vidéo. Un plan sans prise est sauté.')}</h1>
    ${items.length ? `<p class="small muted">${ok} plan${ok > 1 ? 's' : ''} sur ${items.length} ont une prise${ok < items.length ? ' : les autres seront absents du film' : ''}.</p>` : '<p class="small muted">Pas encore de découpage.</p>'}
    <div class="row-inline"><button class="btn ${ok ? 'primary' : ''}" ${ok ? '' : 'disabled'} onclick="stJob('/api/studio/montage', {})">🎞 ${m ? 'réassembler' : 'assembler'} le film</button></div>
    ${m ? `<div class="gallery"><div class="gthumb st-take st-film"><video src="${esc(m.url)}" controls preload="metadata"></video>
      <div class="small muted">${m.plans} plans · ${new Date(m.at * 1000).toLocaleString()}${(m.manquants || []).length ? ` · sans prise : ${m.manquants.join(', ')}` : ''}</div></div></div>` : ''}</section>`;
}
