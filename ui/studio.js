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
         <button class="btn small" onclick="installComfy()">mettre à jour</button>`
      : `<span class="muted small">pas installé (≈ 6 Go : Python, PyTorch, ComfyUI et son nœud GGUF)</span> <button class="btn primary small" onclick="installComfy()">Installer ComfyUI</button>`}</div></div>
    <div id="st-comfy-job"></div>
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
  if (!confirm('Installer ou mettre à jour ComfyUI ?\nTéléchargement de plusieurs Go (PyTorch CUDA), quelques minutes.')) return;
  try { const r = await api('/api/comfyui/install', {}); watchJob(r.job.id, 'st-comfy-job', loadStudio); } catch (e) { toast(e.message); }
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
    <section class="card muted"><h1><span class="num">4</span> Son, puis <span class="num">5</span> Montage</h1><p class="small">À venir : voix et bruitages des plans, puis assemblage du film (ffmpeg) et export d’un projet Kdenlive pour retoucher à la main.</p></section>`;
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
  try {
    const r = await api('/api/studio/ai', b), pid = ST.p.id;
    if (r.ahead) toast(`En file d’attente : ${r.ahead} tâche${r.ahead > 1 ? 's' : ''} avant celle-ci`);
    watchJob(r.job.id, 'st-job', (j) => { if (ST.p && ST.p.id === pid) openProject(pid); });
    $('st-job').scrollIntoView({block: 'nearest'});
  } catch (e) { toast(e.message); }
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
    ${field(key, i, 'nom', 'Nom')}${key === 'personnages' ? field(key, i, 'role', 'Rôle') + field(key, i, 'apparence', 'Apparence', 3) + field(key, i, 'tenue', 'Tenue', 2) : field(key, i, 'description', 'Description', 3)}
    <div class="grow"><label>Image de réf.</label><div><select onchange="stItem('${key}', ${i}, 'image', this.value, true)">${opts(x.image)}</select></div></div>
    ${field(key, i, 'prompt', 'Prompt (anglais)', 2)}
    ${fixBox(`st-fix-${key}-${i}`, 'personnages', (key === 'personnages' ? 'p' : 'l') + i, `consigne pour « ${x.nom} » seulement`)}
    <div class="row-inline"><button class="link small" onclick="stDelItem('${key}', ${i})">retirer</button></div></div>`;
  return `<h2>Personnages</h2>${s.personnages.map((x, i) => card('personnages', i, x)).join('') || '<p class="small muted">aucun</p>'}
    <h2>Lieux</h2>${s.lieux.map((x, i) => card('lieux', i, x)).join('') || '<p class="small muted">aucun</p>'}`;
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
  return `<p class="small muted">${s.items.length} plans · ${Math.round(total)} s au total</p>` + s.items.map((x, i) => `<details class="st-item" ${i < 3 ? 'open' : ''}>
    <summary><b>Plan ${i + 1}</b> · ${esc(x.duree)} s · ${esc(x.lieu)} — <span class="muted">${esc(x.action)}</span>${(x.videos || []).length ? ` · 🎬 ${x.videos.length}` : ''}</summary>
    <div class="grow"><label>Durée</label><div><input type="number" min="1" max="5" step="0.5" value="${esc(x.duree)}" style="width:70px" onchange="stItem('items', ${i}, 'duree', this.value)"> s</div></div>
    ${f(i, 'lieu', 'Lieu')}${f(i, 'personnages', 'Personnages')}${f(i, 'action', 'Action', 2)}${f(i, 'camera', 'Caméra')}${f(i, 'dialogue', 'Dialogue')}${f(i, 'prompt', 'Prompt (anglais)', 4)}
    ${fixBox(`st-fix-plan-${i}`, 'plans', i, `consigne pour le plan ${i + 1} seulement`)}
    <div class="row-inline"><button class="btn small" onclick="stShot(${i})">🎬 générer un essai (Wan 2.2 A14B, ComfyUI)</button><button class="link small" onclick="stDelItem('items', ${i})">retirer ce plan</button></div>
    ${(x.videos || []).length ? `<div class="gallery">${x.videos.map(u => `<div class="gthumb"><video src="${esc(u)}" controls muted preload="metadata"></video></div>`).join('')}</div>` : ''}</details>`).join('');
}

async function stShot(i) {
  try {
    const r = await api('/api/studio/shot', {id: ST.p.id, index: i}), pid = ST.p.id;
    if (r.ahead) toast(`En file d’attente : ${r.ahead} tâche${r.ahead > 1 ? 's' : ''} avant celle-ci`);
    watchJob(r.job.id, 'st-job', () => { if (ST.p && ST.p.id === pid) openProject(pid); });
    $('st-job').scrollIntoView({block: 'nearest'});
  } catch (e) { toast(e.message); }
}
