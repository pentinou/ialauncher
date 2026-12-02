/* IA Launcher — onglet Hermes : l'agent Hermes (Nous Research) installé dans le dossier du launcher,
   joignable sur Discord, qui réfléchit avec un modèle local chargé à la demande par le launcher.
   Réutilise app.js et gen.js ($, api, esc, toast, watchJob, infoTip, fmtG). */
'use strict';

const H = {status: null, timer: null};

async function loadHermes() {
  const root = $('mode-hermes');
  if (!root.dataset.ready) {
    root.innerHTML = `<section class="card"><h1>Hermes Agent ${infoTip(`<b>Hermes</b> est un agent (Nous Research) : il discute, se souvient de vous, utilise des outils et exécute des tâches programmées. Ici, il réfléchit avec <b>un modèle de votre bibliothèque</b> et vous répond sur <b>Discord</b>.<br><br>Ses requêtes passent par la <b>file des générations</b> du launcher : il attend la fin des images, vidéos et résumés en cours, puis le modèle est chargé s'il ne l'est pas. Il peut aussi se servir du launcher : <b>générer des images et des vidéos</b>, <b>résumer une vidéo YouTube ou un podcast</b>, voir ce qui tourne. Demandez-le-lui simplement sur Discord : les fichiers sont joints à sa réponse.<br><br>Il est installé dans le dossier du launcher, à part de toute autre installation de Hermes.`)}</h1>
        <div id="h-install"></div><div id="h-install-job"></div></section>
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
  if (!s.installed) { $('h-rest').innerHTML = ''; return; }
  if (!quiet || !$('h-model')) await hRender();
  else hRenderLive();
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
      <div class="row-inline" style="margin-top:10px"><label class="switch"><input type="checkbox" id="h-on" ${st.enabled ? 'checked' : ''} onchange="hEnable(this)"> bot actif</label>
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
  try { H.status = await api('/api/hermes/enable', {on: el.checked}); toast(el.checked ? 'Bot lancé' : 'Bot arrêté'); }
  catch (e) { el.checked = false; toast(e.message, 8000); }
  hRefresh(true);
}
