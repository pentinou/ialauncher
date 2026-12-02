/* IA Launcher — onglet Hermes : l'agent Hermes (Nous Research) installé dans le dossier du launcher,
   joignable sur Discord, qui réfléchit avec un modèle local chargé à la demande par le launcher.
   Réutilise app.js et gen.js ($, api, esc, toast, watchJob, infoTip, fmtG). */
'use strict';

const H = {status: null, timer: null, sid: '', busy: false, chatReady: false};

async function loadHermes() {
  const root = $('mode-hermes');
  if (!root.dataset.ready) {
    root.innerHTML = `<section class="card"><h1>Hermes Agent ${infoTip(`<b>Hermes</b> est un agent (Nous Research) : il discute, se souvient de vous, utilise des outils et exécute des tâches programmées. Ici, il réfléchit avec <b>un modèle de votre bibliothèque</b> et vous répond sur <b>Discord</b>.<br><br>Ses requêtes passent par la <b>file des générations</b> du launcher : il attend la fin des images, vidéos et résumés en cours, puis le modèle est chargé s'il ne l'est pas. Il peut aussi se servir du launcher : <b>générer des images et des vidéos</b>, <b>résumer une vidéo YouTube ou un podcast</b>, voir ce qui tourne. Demandez-le-lui simplement sur Discord : les fichiers sont joints à sa réponse.<br><br>Il est installé dans le dossier du launcher, à part de toute autre installation de Hermes.`)}</h1>
        <div id="h-install"></div><div id="h-install-job"></div></section>
      <div id="h-chat"></div>
      <div id="h-rest"></div>`;
    root.dataset.ready = '1';
  }
  await hRefresh();
  clearInterval(H.timer);
  H.timer = setInterval(() => { if (G.mode === 'hermes') hRefresh(true); else clearInterval(H.timer); }, 10000);
}

async function hRefresh(quiet) {
  try { H.status = await api('/api/hermes'); } catch (e) { if (!quiet) toast(e.message); return; }
  const s = H.status;
  if (!s.supported) { $('h-install').innerHTML = '<p>Hermes s’installe sous Linux, macOS ou WSL : lancez le launcher depuis WSL.</p>'; return; }
  $('h-install').innerHTML = s.installed
    ? `<div class="row-inline"><span>Installé : <b>Hermes ${esc(s.version || '?')}</b> <span class="muted small mono">${esc(s.home)}</span></span>
        <button class="btn small" onclick="hInstall()" title="hermes update">Mettre à jour</button></div>`
    : `<div class="row-inline"><span>Le launcher installe Hermes avec son script officiel, dans son propre dossier (≈ 2,5 Go, 3 min environ).</span>
        <button class="btn primary" onclick="hInstall()">Installer Hermes</button></div>`;
  if (!s.installed) { $('h-rest').innerHTML = ''; $('h-chat').innerHTML = ''; H.chatReady = false; return; }
  if (!quiet || !$('h-model')) await hRender();
  else hRenderLive();
  if (!H.chatReady || (!quiet && !H.busy)) hChatInit();
}

async function hRender() {
  const s = H.status, st = s.settings;
  let models = [];
  try { models = (await api('/api/models')).models.filter(m => !m.draft); } catch (e) { /* liste vide */ }
  const ctxs = [65536, 98304, 131072];
  $('h-rest').innerHTML = `<section class="card"><h1>Modèle ${infoTip(`Le modèle avec lequel Hermes réfléchit. Il lui faut un modèle <b>qui appelle bien les outils</b> (Qwen, par exemple) et <b>au moins 64k de contexte</b> : ses instructions et ses outils prennent déjà une bonne partie du contexte. Il est chargé avec le réglage « agent » du launcher, à la première demande ; le déchargement automatique le libère ensuite.`)}</h1>
      <div class="row-inline"><select id="h-model" onchange="hSet({model: this.value})">
        ${st.model ? '' : '<option value="">— à choisir —</option>'}${models.map(m => `<option value="${esc(m.id)}" ${m.id === st.model ? 'selected' : ''}>${esc(m.name)} (${fmtG(m.size)})</option>`).join('')}</select>
        <label>contexte <select onchange="hSet({ctx: +this.value})">${ctxs.map(c => `<option value="${c}" ${c === st.ctx ? 'selected' : ''}>${c / 1024}k</option>`).join('')}</select></label></div></section>
    <section class="card"><h1>Discord ${infoTip(`Le bot ne répond qu’à <b>votre identifiant Discord</b>. En message privé, il répond à tout ; dans un salon, seulement quand on le mentionne (@nom du bot).`)}</h1>
      <details ${s.has_token ? '' : 'open'}><summary>Créer le bot (une seule fois)</summary><ol class="small">
        <li>Sur le <a href="https://discord.com/developers/applications" target="_blank" rel="noopener">portail développeur de Discord</a> : <b>New Application</b>, donnez-lui un nom (ex. Hermes).</li>
        <li>Onglet <b>Bot</b> : activez <b>Message Content Intent</b> et <b>Server Members Intent</b>, enregistrez, puis <b>Reset Token</b> et copiez le jeton ci-dessous.</li>
        <li>Votre identifiant : dans Discord, Paramètres → Avancés → <b>Mode développeur</b>, puis clic droit sur votre nom → <b>Copier l’identifiant</b>.</li>
        <li>Enregistrez : un lien apparaît pour <b>inviter le bot</b> sur votre serveur.</li></ol></details>
      <div class="row-inline"><label>Jeton du bot <input id="h-token" type="password" size="34" autocomplete="off" placeholder="${s.has_token ? 'enregistré (laisser vide pour le garder)' : 'collez le jeton'}"></label>
        <label>Votre identifiant Discord <input id="h-user" size="20" inputmode="numeric" value="${esc(st.discord_user)}"></label>
        <button class="btn" onclick="hSaveDiscord()">Enregistrer</button></div>
      <div id="h-invite"></div>
      <div class="row-inline" style="margin-top:10px"><label class="switch"><input type="checkbox" id="h-on" ${st.enabled ? 'checked' : ''} onchange="hEnable(this)"> Hermes actif <span class="muted small">(Discord et discussion ci-dessus)</span></label>
        <span id="h-state"></span></div></section>
    <section class="card"><h1>Journal du bot</h1><pre id="h-log" class="logview" style="max-height:340px;min-height:80px"></pre></section>`;
  hRenderLive();
}

function hRenderLive() {
  const s = H.status;
  $('h-invite').innerHTML = s.invite ? `<p class="small"><a href="${esc(s.invite)}" target="_blank" rel="noopener">Inviter le bot sur un serveur Discord</a> <span class="muted">(choisissez votre serveur dans la liste)</span></p>` : '';
  $('h-on').checked = s.settings.enabled;
  $('h-state').innerHTML = s.running ? `<span class="badge ok">en ligne</span> <span class="muted small">pid ${s.pid}</span>`
    : s.missing.length ? `<span class="muted small">${s.missing.map(esc).join(' · ')}</span>` : '<span class="badge">arrêté</span>';
  const log = $('h-log'), bottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 20;
  log.textContent = s.log.join('\n') || '(rien pour l’instant)';
  if (bottom) log.scrollTop = log.scrollHeight;
}

async function hInstall() {
  try { const j = await api('/api/hermes/install', {}); watchJob(j.id, 'h-install-job', () => hRefresh()); }
  catch (e) { toast(e.message); }
}

async function hSet(b) {
  try { H.status = await api('/api/hermes/settings', b); toast('Enregistré'); } catch (e) { toast(e.message, 6000); }
  hRefresh();
}

async function hSaveDiscord() {
  const b = {discord_user: $('h-user').value.trim()};
  if ($('h-token').value.trim()) b.token = $('h-token').value.trim();
  try { H.status = await api('/api/hermes/settings', b); $('h-token').value = ''; toast('Discord enregistré'); }
  catch (e) { toast(e.message, 6000); }
  hRender();
}

async function hEnable(el) {
  try { H.status = await api('/api/hermes/enable', {on: el.checked}); toast(el.checked ? 'Hermes lancé' : 'Hermes arrêté'); }
  catch (e) { el.checked = false; toast(e.message, 8000); }
  await hRefresh(true);
  setTimeout(hChatInit, el.checked ? 8000 : 0);   // son serveur d'API met quelques secondes à ouvrir
}

// ------------------------------------------------------------------ discussion
const H_SRC = {discord: '💬 Discord', api_server: '🖥 ici', oneshot: '⌨ terminal', cli: '⌨ terminal', cron: '⏰ tâche', tui: '⌨ terminal'};

async function hChatInit() {
  const box = $('h-chat');
  if (!box) return;
  if (!$('h-msgs')) {
    box.innerHTML = `<section class="card"><h1>Discuter avec Hermes ${infoTip(`La même mémoire et les mêmes outils que sur Discord (terminal, web, images et résumés du launcher). La liste contient aussi les conversations de Discord et du terminal : vous pouvez les relire et les poursuivre ici. Les images et vidéos que Hermes produit s’affichent dans la conversation.`)}</h1>
      <div class="row-inline"><select id="h-sess" onchange="hOpen(this.value)" style="max-width:100%"></select>
        <button class="btn small" onclick="hNew()">+ nouvelle conversation</button>
        <button class="link small" onclick="hDelSess()">supprimer</button></div>
      <div id="h-msgs" class="chat" style="max-height:560px;margin-top:10px"></div>
      <div class="composer"><textarea id="h-input" rows="2" placeholder="Votre message… (Entrée pour envoyer, Maj+Entrée = nouvelle ligne)" onkeydown="if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); hSend(); }"></textarea>
        <button class="btn primary" id="h-send" onclick="hSend()">Envoyer</button></div>
      <div id="h-note" class="muted small"></div></section>`;
    H.sid = LS.get('hermes.sid', '');
  }
  H.chatReady = true;
  if (!H.status.running) {
    $('h-sess').innerHTML = ''; $('h-msgs').innerHTML = '';
    $('h-note').textContent = 'Activez Hermes (interrupteur « Hermes actif » plus bas) pour discuter.';
    $('h-send').disabled = true;
    return;
  }
  $('h-send').disabled = H.busy; $('h-note').textContent = '';
  await hSessions();
}

async function hSessions() {
  let d; try { d = await api('/api/hermes/sessions'); } catch (e) { $('h-note').textContent = e.message; return; }
  const day = (t) => t ? new Date(t * 1000).toLocaleString('fr-FR', {day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'}) : '';
  if (H.sid && !d.sessions.some(x => x.id === H.sid)) H.sid = '';
  $('h-sess').innerHTML = (H.sid ? '' : '<option value="">— nouvelle conversation —</option>') + d.sessions.map(x =>
    `<option value="${esc(x.id)}" ${x.id === H.sid ? 'selected' : ''}>${H_SRC[x.source] || esc(x.source)} · ${esc((x.title || x.preview || '(vide)').slice(0, 70))} · ${day(x.last_active || x.started_at)}</option>`).join('');
  if (H.sid && !H.busy) hOpen(H.sid);
  else if (!H.sid) $('h-msgs').innerHTML = '<div class="muted small">Écrivez un message pour commencer une conversation.</div>';
}

function hRich(text) {
  // texte échappé ; **gras** ; fichiers du launcher (images, vidéos) affichés
  let h = esc(text).replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>');
  const root = (H.status.outputs || '').replace(/\/$/, '');
  if (root) {
    const rx = new RegExp(esc(root).replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '/([^\\s`\'"<>]+\\.(png|jpe?g|webp|gif|mp4|webm))', 'gi');
    const media = [];
    h = h.replace(rx, (all, rel, ext) => { media.push([rel, ext.toLowerCase()]); return `<span class="mono small">${all}</span>`; });
    h += media.map(([rel, ext]) => /mp4|webm/.test(ext)
      ? `<video src="/outputs/${rel}" controls class="h-media"></video>` : `<a href="/outputs/${rel}" target="_blank"><img src="/outputs/${rel}" class="h-media"></a>`).join('');
  }
  return h;
}

function hMsg(m) {
  if (m.role === 'tool') return `<div class="msg tool">🔧 ${esc(m.name)} <span class="mono">${esc((m.preview || '').slice(0, 140))}</span></div>`;
  return `<div class="msg ${m.role}">${m.role === 'user' ? esc(m.content) : hRich(m.content)}</div>`;
}

async function hOpen(id) {
  H.sid = id; LS.set('hermes.sid', id);
  if (!id) { $('h-msgs').innerHTML = ''; return; }
  let d; try { d = await api('/api/hermes/messages?id=' + encodeURIComponent(id)); } catch (e) { toast(e.message); return; }
  $('h-msgs').innerHTML = d.messages.map(hMsg).join('') || '<div class="muted small">(conversation vide)</div>';
  $('h-msgs').scrollTop = 1e9;
}

async function hNew() {
  if (H.busy) return;
  try { const s = await api('/api/hermes/sessions/new', {}); H.sid = s.id; LS.set('hermes.sid', s.id); } catch (e) { toast(e.message); return; }
  await hSessions();
}

async function hDelSess() {
  if (!H.sid || H.busy || !confirm('Supprimer cette conversation de la mémoire de Hermes ?')) return;
  try { await api('/api/hermes/sessions/delete', {id: H.sid}); H.sid = ''; LS.set('hermes.sid', ''); } catch (e) { toast(e.message); }
  await hSessions();
}

async function hSend() {
  const inp = $('h-input'), text = inp.value.trim();
  if (!text || H.busy) return;
  if (!H.sid) { await hNew(); if (!H.sid) return; }
  inp.value = ''; H.busy = true; $('h-send').disabled = true;
  const box = $('h-msgs');
  if (box.querySelector('.muted.small')) box.innerHTML = '';
  box.insertAdjacentHTML('beforeend', hMsg({role: 'user', content: text}));
  box.insertAdjacentHTML('beforeend', '<div class="msg assistant"><span class="muted">… (la file du launcher passe d’abord, puis le modèle se charge si besoin)</span></div>');
  let el = box.lastElementChild, content = '', ev = '';
  box.scrollTop = 1e9;
  const paint = () => { el.innerHTML = hRich(content) || '<span class="muted">…</span>'; box.scrollTop = 1e9; };
  try {
    const r = await fetch('/api/hermes/chat', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id: H.sid, input: text})});
    if (!r.ok) throw new Error((await r.json()).error || 'HTTP ' + r.status);
    const reader = r.body.getReader(), dec = new TextDecoder(); let buf = '';
    while (true) {
      const {done, value} = await reader.read(); if (done) break;
      buf += dec.decode(value, {stream: true});
      let i;
      while ((i = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, i).replace(/\r$/, ''); buf = buf.slice(i + 1);
        if (line.startsWith('event:')) { ev = line.slice(6).trim(); continue; }
        if (!line.startsWith('data:')) continue;
        let d; try { d = JSON.parse(line.slice(5)); } catch (e) { continue; }
        if (ev === 'assistant.delta') { content += d.delta || ''; paint(); }
        else if (ev === 'tool.started') {
          // l'outil s'affiche avant la suite de la réponse : nouvelle bulle après lui
          if (content) { paint(); } else el.remove();
          box.insertAdjacentHTML('beforeend', hMsg({role: 'tool', name: d.tool_name, preview: d.preview || ''}));
          box.insertAdjacentHTML('beforeend', '<div class="msg assistant"><span class="muted">…</span></div>');
          el = box.lastElementChild; content = '';
        }
        else if (ev === 'assistant.completed' && d.content) { content = d.content; paint(); }
        else if (ev === 'run.failed') { el.innerHTML = `<span style="color:var(--err)">${esc(d.error || d.message || 'échec du tour')}</span>`; }
      }
    }
    if (!content && el.textContent === '…') el.remove();
  } catch (e) { el.innerHTML = `<span style="color:var(--err)">${esc(e.message)}</span>`; }
  H.busy = false; $('h-send').disabled = false;
  hSessions();
}
