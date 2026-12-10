// ── API token (shared secret required by every /api/* call) ───────────────────
// See web/auth.py. The token pairs this browser with the noted server; it's
// requested once (via an in-page modal — NOT window.prompt(), which mobile
// browsers/installed PWAs frequently block) and cached in localStorage. On
// another device (e.g. a phone on the same LAN) the first API call triggers
// the same modal — copy the token from Impostazioni → 🔑 Accesso on a device
// already paired, or from `noted token` in the server machine's terminal.
const NOTED_TOKEN_KEY = 'noted-api-token';
let _notedTokenModalOpen = false;
let _notedTokenResolvers = [];

function notedShowTokenModal() {
  return new Promise((resolve) => {
    _notedTokenResolvers.push(resolve);
    if (_notedTokenModalOpen) return;
    _notedTokenModalOpen = true;
    const modal = document.getElementById('token-modal');
    const input = document.getElementById('token-modal-input');
    if (input) input.value = '';
    if (modal) modal.classList.add('show');
    setTimeout(() => input && input.focus(), 50);
  });
}

function notedSubmitToken() {
  const input = document.getElementById('token-modal-input');
  const val = (input && input.value || '').trim();
  if (!val) return;
  localStorage.setItem(NOTED_TOKEN_KEY, val);
  const modal = document.getElementById('token-modal');
  if (modal) modal.classList.remove('show');
  _notedTokenModalOpen = false;
  const resolvers = _notedTokenResolvers.splice(0);
  resolvers.forEach((r) => r(val));
}

async function notedGetToken() {
  const stored = localStorage.getItem(NOTED_TOKEN_KEY);
  if (stored) return stored;
  return notedShowTokenModal();
}

const _notedNativeFetch = window.fetch.bind(window);
window.fetch = async function notedFetch(input, init) {
  const url = typeof input === 'string' ? input : (input && input.url) || '';
  if (url.startsWith('/api/')) {
    init = init ? { ...init } : {};
    const headers = new Headers(init.headers || {});
    headers.set('X-Noted-Token', await notedGetToken());
    init.headers = headers;
  }
  const res = await _notedNativeFetch(input, init);
  if (res.status === 401 && url.startsWith('/api/')) {
    // token mancante/non valido: dimentica e ri-chiedi al prossimo tentativo
    localStorage.removeItem(NOTED_TOKEN_KEY);
  }
  return res;
};

// ── State ─────────────────────────────────────────────────────────────────────
let llmActive = false;
let currentDate = window.NOTED_BOOT.today;
let refreshTimer = null;
let activeTab = 'notes';
const REFRESH_INTERVAL = 30000;
let activeCtx = localStorage.getItem('noted-ctx') || window.NOTED_BOOT.activeCtx;
let hideDone = localStorage.getItem('noted-hide-done') === '1';
let pendingHighlightNoteId = null;

// ── Per-note hide (localStorage, no DB) ───────────────────────────────────────
function _hiddenKey() { return `noted-hidden-${activeCtx}`; }
function _loadHidden() {
  try { return new Set(JSON.parse(localStorage.getItem(_hiddenKey()) || '[]')); }
  catch { return new Set(); }
}
function _saveHidden(set) {
  localStorage.setItem(_hiddenKey(), JSON.stringify([...set]));
}
function hideNote(id) {
  const s = _loadHidden(); s.add(id); _saveHidden(s);
  if (activeTab === 'notes') loadNotes(); else if (activeTab === 'board') loadBoard();
}
function unhideNote(id) {
  const s = _loadHidden(); s.delete(id); _saveHidden(s);
  if (activeTab === 'notes') loadNotes(); else loadBoard();
}
function clearAllHidden() {
  localStorage.removeItem(_hiddenKey());
  if (activeTab === 'notes') loadNotes(); else loadBoard();
}
let _showHiddenTemp = false;
function toggleShowHidden() {
  _showHiddenTemp = !_showHiddenTemp;
  if (activeTab === 'notes') loadNotes(); else loadBoard();
}
function _syncHiddenCounters() {
  const n = _loadHidden().size;
  document.querySelectorAll('.hidden-note-counter').forEach(el => {
    el.textContent = n > 0 ? `🙈 ${n}` : '';
    el.style.display = n > 0 ? '' : 'none';
  });
}

// ── API wrapper ───────────────────────────────────────────────────────────────
let _pendingRequests = 0;
function _setLoading(delta) {
  _pendingRequests = Math.max(0, _pendingRequests + delta);
  document.getElementById('saving-dot')?.classList.toggle('active', _pendingRequests > 0);
}

// ── Assignee helpers ──────────────────────────────────────────────────────────
function _parseAssignees(str) {
  // Accepts "mario, luigi", "@mario @luigi", "mario luigi" → ["mario","luigi"]
  if (!str) return [];
  return str
    .split(/[\s,]+/)
    .map(a => a.replace(/^@/, '').trim().toLowerCase())
    .filter(Boolean);
}
function _extractMentions(content) {
  // Extract all @word from note content
  return [...new Set((content.match(/@([\w.àèìòùÀÈÌÒÙáéíóú]+)/g) || []).map(m => m.slice(1).toLowerCase()))];
}
function _mergeAssignees(existing, fromContent) {
  const all = [...new Set([..._parseAssignees(existing), ...fromContent])];
  return all.join(',');
}
function _renderAssigneeBadges(assignee, noteId) {
  const names = _parseAssignees(assignee);
  if (!names.length) {
    return `<span class="assignee-badge assignee-empty" onclick="editAssignee(this,${noteId},'')" title="Assegna a qualcuno">+@</span>`;
  }
  const encoded = escHtml(assignee);
  return names.map(a =>
    `<span class="assignee-badge" onclick="editAssignee(this,${noteId},'${encoded}')" title="Modifica assegnatari">@${escHtml(a)}</span>`
  ).join('');
}

function apiFetch(url, opts = {}) {
  const sep = url.includes('?') ? '&' : '?';
  const isMutating = opts.method && opts.method !== 'GET';
  if (isMutating) _setLoading(+1);
  return fetch(`${url}${sep}ctx=${encodeURIComponent(activeCtx)}`, opts)
    .finally(() => { if (isMutating) _setLoading(-1); });
}

// ── Context switcher ──────────────────────────────────────────────────────────
async function downloadBackup(format) {
  document.getElementById('backup-menu').style.display = 'none';
  try {
    // Un <a href="/api/..."> cliccato direttamente è una navigazione del
    // browser, non una fetch() — bypassa il wrapper che inietta il token di
    // autenticazione (v. window.fetch sopra), quindi il server rispondeva
    // 401 e il browser mostrava "Needs authorization" nonostante il toast di
    // successo. Si scarica invece via fetch (autenticata) + blob.
    const res = await fetch(`/api/backup/${format}?ctx=${encodeURIComponent(activeCtx)}`);
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `Errore ${res.status}`);
    }
    const blob = await res.blob();
    const disposition = res.headers.get('content-disposition') || '';
    const nameMatch = disposition.match(/filename="?([^"]+)"?/);
    const filename = nameMatch ? nameMatch[1] : `noted_backup_${new Date().toLocaleDateString('sv')}.${format}`;
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(a.href);
    toast(`Backup ${format.toUpperCase()} scaricato`, 'success');
  } catch(e) { toast(e.message, 'error'); }
}

function triggerImport(format) {
  document.getElementById('backup-menu').style.display = 'none';
  document.getElementById(`import-${format}-input`).value = '';
  document.getElementById(`import-${format}-input`).click();
}

async function handleImport(input, format) {
  const file = input.files[0];
  if (!file) return;

  const ok = await showConfirm(
    'Importa backup',
    `Stai per sostituire <strong>tutti i dati attuali</strong> con il backup:<br>
     <code style="font-size:0.8rem;background:var(--surface2);padding:2px 6px;border-radius:4px">${escHtml(file.name)}</code><br><br>
     Questa operazione è <strong>irreversibile</strong>. Esegui prima un export se vuoi conservare i dati attuali.`,
    'Importa e sostituisci'
  );
  if (!ok) return;

  const loading = showImportLoading();
  try {
    loading.progress(20, 'Lettura file…');
    let body, contentType;
    if (format === 'db') {
      body = await file.arrayBuffer();
      contentType = 'application/octet-stream';
    } else {
      body = await file.text();
      contentType = 'application/json';
    }

    loading.progress(55, 'Invio al server…');
    const res = await fetch(`/api/restore/${format}`, {
      method: 'POST',
      headers: { 'Content-Type': contentType },
      body,
    });

    loading.progress(90, 'Finalizzazione…');
    if (!res.ok) {
      let msg = 'Errore server';
      try { msg = (await res.json()).detail || msg; } catch(_) {}
      throw new Error(msg);
    }

    loading.progress(100);
    await new Promise(r => setTimeout(r, 300));
    loading.success();
    setTimeout(() => { window.location.href = `/?ctx=${encodeURIComponent(activeCtx)}`; }, 2000);
  } catch(e) {
    loading.close();
    toast(e.message, 'error');
  }
}

function toggleBackupMenu() {
  const menu = document.getElementById('backup-menu');
  menu.style.display = menu.style.display === 'none' ? 'block' : 'none';
  if (menu.style.display === 'block') loadAutoBackupStatus();
}

function _backupAgeDays(ts) { return ts ? (Date.now() - new Date(ts).getTime()) / 86400000 : Infinity; }

function _renderAutoBackupStatus(info) {
  const el = document.getElementById('auto-backup-status');
  if (!el) return;
  const last = info.last;
  const count = info.backups.filter(b => b.kind === 'auto').length;
  if (!info.enabled) { el.innerHTML = '⚠️ Disattivato'; return; }
  if (!last) { el.textContent = 'Nessuna copia ancora.'; return; }
  const when = new Date(last.ts).toLocaleString('it-IT', {day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'});
  el.innerHTML = last.ok
    ? `✅ Ultima copia: ${when}<br>${count} copie conservate (ultime ${info.keep})`
    : `❌ Ultimo tentativo fallito (${when}):<br>${escHtml(last.error || '')}`;
}

async function loadAutoBackupStatus() {
  try {
    const res = await apiFetch('/api/backup/auto');
    if (res.ok) _renderAutoBackupStatus(await res.json());
  } catch { /* silenzioso */ }
}

async function runAutoBackupNow() {
  const el = document.getElementById('auto-backup-status');
  if (el) el.textContent = '⏳ Copia in corso…';
  try {
    const res = await apiFetch('/api/backup/auto/run', {method: 'POST'});
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Errore');
    _renderAutoBackupStatus(data);
    toast('Backup creato', 'success');
  } catch (e) {
    toast(e.message || 'Backup non riuscito', 'error');
    loadAutoBackupStatus();
  }
}

// All'apertura: avvisa (una volta) se i backup non funzionano o sono fermi da oltre 2 giorni
setTimeout(async function warnIfBackupStale() {
  try {
    const res = await apiFetch('/api/backup/auto');
    if (!res.ok) return;
    const info = await res.json();
    if (!info.enabled) return;
    const last = info.last;
    if (last && !last.ok) toast('⚠️ Ultimo backup automatico fallito: apri il menu ⬇ per i dettagli', 'error');
    else if (!last || _backupAgeDays(last.ts) > 2) toast('⚠️ Nessun backup recente: apri il menu ⬇ ed esegui un backup', 'error');
  } catch { /* silenzioso */ }
}, 3000);

document.addEventListener('click', e => {
  const wrapper = document.getElementById('backup-wrapper');
  if (wrapper && !wrapper.contains(e.target)) {
    document.getElementById('backup-menu').style.display = 'none';
  }
});

function toggleCtxMenu() {
  document.getElementById('ctx-menu').classList.toggle('open');
}

document.addEventListener('click', e => {
  const switcher = document.getElementById('ctx-switcher');
  if (switcher && !switcher.contains(e.target)) {
    document.getElementById('ctx-menu').classList.remove('open');
  }
});

function switchContext(name) {
  activeCtx = name;
  localStorage.setItem('noted-ctx', name);
  document.getElementById('ctx-menu').classList.remove('open');
  // reload page so server renders correct recap/contexts state
  window.location.href = `/?ctx=${encodeURIComponent(name)}`;
}

async function createContext() {
  const input = document.getElementById('ctx-new-input');
  const name = input.value.trim().toLowerCase();
  if (!name) return;
  try {
    const res = await fetch('/api/contexts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    });
    if (!res.ok) throw new Error((await res.json()).detail || 'Errore');
    input.value = '';
    switchContext(name);
  } catch(e) { toast(e.message, 'error'); }
}

function toggleFavorite(e, name) {
  e.stopPropagation();
  const current = localStorage.getItem('noted-favorite-ctx');
  const newFav = current === name ? 'default' : name;
  localStorage.setItem('noted-favorite-ctx', newFav);
  _refreshStars();
  toast(newFav === name ? `⭐ ${name.toUpperCase()} impostato come preferito` : 'Preferito rimosso');
  // Persisti lato server (usato dal tray e da altri client)
  fetch('/api/settings/favorite-ctx', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: newFav }),
  }).catch(() => {});
}

function _refreshStars() {
  const fav = localStorage.getItem('noted-favorite-ctx') || 'default';
  document.querySelectorAll('.ctx-star-btn').forEach(btn => {
    const id = btn.id.replace('ctx-star-', '');
    const item = document.getElementById(`ctx-item-${id}`);
    if (!item) return;
    const name = item.querySelector('.ctx-item-name')?.textContent.trim().toLowerCase();
    const isFav = name === fav;
    btn.textContent = isFav ? '★' : '☆';
    btn.classList.toggle('favorite', isFav);
    btn.title = isFav ? 'Preferito attivo' : 'Imposta come preferito';
  });
}

function startRename(e, ctxId, currentName) {
  e.stopPropagation();
  const item = document.getElementById(`ctx-item-${ctxId}`);
  const nameSpan = item.querySelector('.ctx-item-name');
  const actions = item.querySelector('.ctx-item-actions');

  const input = document.createElement('input');
  input.className = 'ctx-rename-input';
  input.value = currentName;
  nameSpan.replaceWith(input);
  actions.style.opacity = '1';
  input.focus();
  input.select();

  async function save() {
    const newName = input.value.trim().toLowerCase();
    if (!newName || newName === currentName) { window.location.reload(); return; }
    try {
      const res = await fetch(`/api/contexts/${ctxId}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: newName }),
      });
      if (!res.ok) throw new Error((await res.json()).detail || 'Errore');
      // update favorite/active if needed
      if (localStorage.getItem('noted-favorite-ctx') === currentName)
        localStorage.setItem('noted-favorite-ctx', newName);
      const targetCtx = activeCtx === currentName ? newName : activeCtx;
      window.location.href = `/?ctx=${encodeURIComponent(targetCtx)}`;
    } catch(err) { toast(err.message, 'error'); window.location.reload(); }
  }

  input.onblur = save;
  input.onkeydown = e => {
    if (e.key === 'Enter') { e.preventDefault(); input.blur(); }
    if (e.key === 'Escape') { window.location.reload(); }
  };
}

async function deleteContext(e, ctxId, name) {
  e.stopPropagation();
  document.getElementById('ctx-menu').classList.remove('open');
  const ok = await showConfirm(
    `Elimina contesto`,
    `Stai per eliminare <strong>${name.toUpperCase()}</strong>.<br>Tutte le note, recap e progetti Gantt associati andranno persi definitivamente.`
  );
  if (!ok) return;
  try {
    const res = await fetch(`/api/contexts/${ctxId}`, { method: 'DELETE' });
    if (!res.ok) throw new Error();
    if (localStorage.getItem('noted-favorite-ctx') === name)
      localStorage.removeItem('noted-favorite-ctx');
    const target = activeCtx === name ? 'default' : activeCtx;
    window.location.href = `/?ctx=${encodeURIComponent(target)}`;
  } catch { toast('Errore eliminazione contesto', 'error'); }
}

// Init: apply stars and auto-redirect to favorite if no ctx in URL
(function initCtx() {
  _refreshStars();
  const urlCtx = new URLSearchParams(window.location.search).get('ctx');
  if (!urlCtx) {
    const fav = localStorage.getItem('noted-favorite-ctx') || activeCtx;
    if (fav && fav !== 'default') {
      window.location.href = `/?ctx=${encodeURIComponent(fav)}`;
    }
  }
})();

// ── Theme ─────────────────────────────────────────────────────────────────────
(function() {
  const saved = localStorage.getItem('noted-theme') || 'dark';
  if (saved === 'light') {
    document.documentElement.setAttribute('data-theme', 'light');
    document.getElementById('theme-toggle').textContent = '☀️';
  }
})();

document.getElementById('theme-toggle').addEventListener('click', () => {
  const isLight = document.documentElement.getAttribute('data-theme') === 'light';
  const next = isLight ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', next === 'dark' ? '' : 'light');
  document.getElementById('theme-toggle').textContent = next === 'light' ? '☀️' : '🌙';
  localStorage.setItem('noted-theme', next);
});

// ── Tabs ──────────────────────────────────────────────────────────────────────
function switchTab(tab) {
  if (tab === 'focus' || tab === 'due') tab = 'board';
  activeTab = tab;
  const isMobile = window.innerWidth <= 768;

  ['notes', 'activity', 'hub', 'board', 'links', 'team', 'gantt', 'docs', 'editor'].forEach(t => {
    const tabBtn = document.getElementById(`tab-${t}`);
    if (tabBtn) tabBtn.classList.toggle('active', t === tab);
    const mb = document.getElementById(`mnav-${t}`);
    if (mb) mb.classList.toggle('active', t === tab);
  });

  document.getElementById('view-notes').style.display = tab === 'notes' ? 'block' : 'none';
  document.getElementById('view-activity').style.display = tab === 'activity' ? 'block' : 'none';
  document.getElementById('view-board').style.display = tab === 'board' ? 'block' : 'none';
  document.getElementById('view-links').style.display = tab === 'links' ? 'block' : 'none';
  document.getElementById('view-hub').style.display = tab === 'hub' ? 'block' : 'none';
  document.getElementById('view-team').style.display = tab === 'team' ? 'block' : 'none';
  document.getElementById('view-gantt').style.display = tab === 'gantt' ? 'block' : 'none';
  document.getElementById('view-docs').style.display = tab === 'docs' ? 'block' : 'none';
  document.getElementById('view-editor').style.display = tab === 'editor' ? 'flex' : 'none';
  document.getElementById('date-nav').style.display = tab === 'notes' ? '' : 'none';
  document.getElementById('filter-bar').style.display = 'none';

  if (isMobile) {
    const showFab = tab === 'notes' && isToday(currentDate);
    const fab = document.getElementById('mobile-fab');
    if (fab) fab.style.display = showFab ? 'flex' : 'none';
    if (!showFab) closeNoteSheet();
  } else {
    document.getElementById('add-form').style.display = (tab === 'notes' && isToday(currentDate)) ? '' : 'none';
  }

  if (tab === 'gantt' || tab === 'docs' || tab === 'editor') {
    if (!isMobile) {
      document.querySelector('.sidebar').style.display = 'none';
      document.querySelector('.layout').style.gridTemplateColumns = '1fr';
    }
    if (tab === 'gantt') loadGantt();
    if (tab === 'docs') loadDocList();
    if (tab === 'editor') initEditor();
  } else {
    if (!isMobile) {
      document.querySelector('.sidebar').style.display = '';
      document.querySelector('.layout').style.gridTemplateColumns = '1fr 22.5rem';
    }
  }
  if (tab === 'board') loadBoard();
  if (tab === 'activity') loadActivity();
  if (tab === 'links') { loadLinks(); loadClientProjectsDatalist(); }
  if (tab === 'hub') loadHub();
  if (tab === 'team') loadTeam();
}

// ── Note bottom sheet (mobile) ────────────────────────────────────────────────
function openNoteSheet() {
  document.getElementById('add-form').classList.add('mobile-open');
  document.getElementById('sheet-backdrop').classList.add('show');
  document.getElementById('mobile-fab').classList.add('open');
  setTimeout(() => document.getElementById('note-input')?.focus(), 320);
}

function closeNoteSheet() {
  document.getElementById('add-form').classList.remove('mobile-open');
  document.getElementById('sheet-backdrop').classList.remove('show');
  const fab = document.getElementById('mobile-fab');
  if (fab) fab.classList.remove('open');
}

function toggleNoteSheet() {
  if (document.getElementById('add-form').classList.contains('mobile-open')) {
    closeNoteSheet();
  } else {
    openNoteSheet();
  }
}

// ── Markdown recap init ───────────────────────────────────────────────────────
(function() {
  const box = document.getElementById('recap-box');
  if (box && window.NOTED_BOOT.recapSummary) {
    box.innerHTML = renderRecap(window.NOTED_BOOT.recapSummary);
  }
})();

// ── Toast ─────────────────────────────────────────────────────────────────────
function toast(msg, type = '') {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.className = type ? `show ${type}` : 'show';
  clearTimeout(el._t);
  el._t = setTimeout(() => el.className = '', 2500);
}

// ── Due notes ─────────────────────────────────────────────────────────────────
const STATUS_LABEL = { todo: '⬜ todo', wip: '🔄 wip', waiting: '⏳ waiting', blocked: '🚫 blocked', done: '✅ done' };
const STATUS_EMOJI = { todo: '⬜', wip: '🔄', waiting: '⏳', blocked: '🚫', done: '✅' };

async function loadDueNotes() {
  try {
    const res = await apiFetch('/api/notes/due');
    const notes = await res.json();
    renderDueNotes(notes);
  } catch(e) { console.error(e); }
}

function renderDueNotes(notes) {
  const list = document.getElementById('due-list');
  document.getElementById('due-count').textContent = notes.length;
  const today = window.NOTED_BOOT.today;
  const tomorrow = new Date(Date.now() + 86400000).toISOString().slice(0,10);

  if (!notes.length) {
    list.innerHTML = `<div class="empty">Nessuna scadenza aperta. 🎉</div>`;
    return;
  }

  // group: scadute | oggi | prossimi 7gg | dopo
  const groups = { overdue: [], today: [], soon: [], future: [] };
  notes.forEach(n => {
    if (n.due_date < today)        groups.overdue.push(n);
    else if (n.due_date === today) groups.today.push(n);
    else if (n.due_date <= new Date(Date.now() + 7*86400000).toISOString().slice(0,10))
                                   groups.soon.push(n);
    else                           groups.future.push(n);
  });

  const labels = { overdue: '⚠️ Scadute', today: '🔴 Oggi', soon: '🟡 Prossimi 7 giorni', future: '📆 Dopo' };
  let html = '';
  for (const [key, items] of Object.entries(groups)) {
    if (!items.length) continue;
    html += `<div class="due-group-label">${labels[key]}</div>`;
    html += items.map(n => {
      const dateCls = key === 'overdue' ? 'overdue' : key === 'today' ? 'today' : 'future';
      const statusHtml = n.status ? `<span class="status status-${n.status}" onclick="cycleStatus(${n.id},'${n.status||''}')" title="Cambia stato">${STATUS_LABEL[n.status]}</span>` : `<span class="status status-empty" onclick="cycleStatus(${n.id},'')" title="Aggiungi stato">+ stato</span>`;
      const priorityHtml = `<span class="priority priority-${n.priority}" onclick="cyclePriority(${n.id},'${n.priority}')" title="Cambia priorità">${n.priority}</span>`;
      const projHtml = n.project
        ? `<span class="project-badge" onclick="editProject(this,${n.id},'${escHtml(n.project)}','${escHtml(n.cliente||'')}')" title="Modifica progetto">${escHtml(n.project)}</span>`
        : `<span class="project-badge project-empty" onclick="editProject(this,${n.id},'','${escHtml(n.cliente||'')}')" title="Aggiungi progetto">+progetto</span>`;
      const assigneeHtml = _renderAssigneeBadges(n.assignee, n.id);
      const tagsGroup = `<span class="tags-group" onclick="editTags(this,${n.id},'${escHtml(n.tags.join(','))}')" title="Modifica tag">${
        n.tags.length
          ? n.tags.map(t => `<span class="tag">#${escHtml(t)}</span>`).join('')
          : `<span class="tag tag-empty">+tag</span>`
      }</span>`;
      return `
      <div class="due-item ${dateCls}" data-id="${n.id}">
        <div class="due-item-date ${dateCls}">📅 ${n.due_date}</div>
        <div class="due-item-body">
          <div class="due-item-content" onclick="startEdit(this,${n.id})" title="Clicca per modificare">${escHtml(n.content)}</div>
          <div class="due-item-meta">
            ${statusHtml}${priorityHtml}${projHtml}${assigneeHtml}${tagsGroup}
          </div>
        </div>
        <button class="delete-btn" style="opacity:0.4" onclick="deleteNote(${n.id})" title="Elimina">✕</button>
      </div>`;
    }).join('');
  }
  list.innerHTML = html;
}

async function reloadActiveView() {
  if (activeTab === 'team') return loadTeam();
  if (activeTab === 'hub') return loadHub();
  if (activeTab === 'board') return loadBoard();
  if (activeTab === 'activity') return loadActivity();
  if (activeTab === 'due') return loadDueNotes();
  if (activeTab === 'focus') return loadFocus();
  return loadNotes();
}

// ── Focus mode ───────────────────────────────────────────────────────────────
async function loadFocus() {
  try {
    const today = window.NOTED_BOOT.today;
    const [dueRes, boardRes, notesRes] = await Promise.all([
      apiFetch('/api/notes/due'),
      apiFetch('/api/board'),
      apiFetch('/api/notes?' + new URLSearchParams({ day: today })),
    ]);
    const due = await dueRes.json();
    const board = await boardRes.json();
    const notes = await notesRes.json();
    renderFocus({ due, board, notes });
  } catch(e) {
    console.error(e);
    toast('Errore caricamento focus', 'error');
  }
}

function _uniqueNotes(notes) {
  const seen = new Set();
  return notes.filter(n => {
    if (seen.has(n.id)) return false;
    seen.add(n.id);
    return true;
  });
}

function renderFocus({ due, board, notes }) {
  const today = window.NOTED_BOOT.today;
  const overdue = due.filter(n => n.due_date < today);
  const dueToday = due.filter(n => n.due_date === today);
  const wip = board.wip || [];
  const inbox = _uniqueNotes([
    ...(board.inbox || []),
    ...notes.filter(n => n.status !== 'done' && (!n.project || !n.status || !n.due_date)),
  ]).slice(0, 8);
  const total = _uniqueNotes([...overdue, ...dueToday, ...wip, ...inbox]).length;

  document.getElementById('focus-count').textContent = total;
  document.getElementById('focus-summary').innerHTML = [
    { n: overdue.length, label: 'scadute' },
    { n: dueToday.length, label: 'da fare oggi' },
    { n: wip.length, label: 'in corso' },
    { n: inbox.length, label: 'da triagiare' },
  ].map(s => `
    <div class="focus-stat">
      <div class="focus-stat-num">${s.n}</div>
      <div class="focus-stat-label">${s.label}</div>
    </div>
  `).join('');

  const groups = [
    { key: 'overdue', title: 'Scadute', notes: overdue, empty: 'Nessuna scadenza arretrata.' },
    { key: 'today', title: 'Oggi', notes: dueToday, empty: 'Nessuna scadenza per oggi.' },
    { key: 'wip', title: 'In corso', notes: wip, empty: 'Niente in corso.' },
    { key: 'inbox', title: 'Da triagiare', notes: inbox, empty: 'Inbox pulita.' },
  ];

  document.getElementById('focus-grid').innerHTML = groups.map(g => `
    <section class="focus-panel">
      <div class="focus-panel-header">
        <span class="focus-panel-title">${g.title}</span>
        <span class="count-badge">${g.notes.length}</span>
      </div>
      <div class="focus-panel-body">
        ${g.notes.length ? g.notes.map(n => focusCard(n, g.key)).join('') : `<div class="empty" style="padding:10px">${g.empty}</div>`}
      </div>
    </section>
  `).join('');
}

function focusCard(n, kind) {
  const projHtml = n.project ? `<span class="project-badge">${escHtml(n.project)}</span>` : '';
  const dueHtml = n.due_date ? `<span class="due-date ${n.due_date < window.NOTED_BOOT.today ? 'overdue' : 'soon'}">📅 ${n.due_date}</span>` : '';
  const statusHtml = n.status ? `<span class="status status-${n.status}">${STATUS_LABEL[n.status] || n.status}</span>` : `<span class="status status-empty">inbox</span>`;
  const nextAction = kind === 'inbox'
    ? `<button class="focus-action" onclick="event.stopPropagation();quickPatchFocus(${n.id},{status:'todo'})">todo</button>`
    : `<button class="focus-action" onclick="event.stopPropagation();quickPatchFocus(${n.id},{status:'done'})">done</button>`;
  return `
    <article class="focus-card ${kind}" data-id="${n.id}" onclick="openNoteFromCard(event,${n.id},'${n.created_at}')">
      <div class="focus-card-title" onclick="event.stopPropagation();startEdit(this,${n.id})">${escHtml(n.content)}</div>
      <div class="focus-card-meta">
        ${projHtml}${statusHtml}<span class="priority priority-${n.priority}">${n.priority}</span>${dueHtml}
        <button class="focus-action" onclick="event.stopPropagation();cycleStatus(${n.id},'${n.status || ''}')">stato</button>
        ${nextAction}
      </div>
    </article>
  `;
}

async function quickPatchFocus(noteId, patch) {
  try {
    await patchNote(noteId, patch);
    await loadFocus();
    toast('Focus aggiornato', 'success');
  } catch {
    toast('Errore aggiornamento focus', 'error');
  }
}

// ── Date navigation ───────────────────────────────────────────────────────────
function formatDateLabel(isoDate) {
  const d = new Date(isoDate + 'T12:00:00');
  return d.toLocaleDateString('it-IT', { day: '2-digit', month: 'short', year: 'numeric' });
}

function isToday(isoDate) {
  return isoDate === window.NOTED_BOOT.today;
}

function navigateToDate(isoDate) {
  currentDate = isoDate;
  document.getElementById('current-date-label').textContent = formatDateLabel(isoDate);
  document.getElementById('notes-section-label').textContent =
    isToday(isoDate) ? 'Note di oggi' : `Note del ${formatDateLabel(isoDate)}`;
  const isMobile = window.innerWidth <= 768;
  if (isMobile) {
    const showFab = isToday(isoDate);
    const fab = document.getElementById('mobile-fab');
    if (fab) fab.style.display = showFab ? 'flex' : 'none';
    if (!showFab) closeNoteSheet();
  } else {
    document.getElementById('add-form').style.display = isToday(isoDate) ? '' : 'none';
  }
  loadNotes();
  resetRefresh();
}

document.getElementById('prev-day').addEventListener('click', () => {
  const d = new Date(currentDate + 'T12:00:00');
  d.setDate(d.getDate() - 1);
  navigateToDate(d.toISOString().slice(0, 10));
});

document.getElementById('next-day').addEventListener('click', () => {
  const d = new Date(currentDate + 'T12:00:00');
  d.setDate(d.getDate() + 1);
  navigateToDate(d.toISOString().slice(0, 10));
});

document.getElementById('today-btn').addEventListener('click', () => {
  navigateToDate(window.NOTED_BOOT.today);
});

// ── Load notes ────────────────────────────────────────────────────────────────
let activeTag = null, activeProject = null;

let _loadingNotes = false;
async function loadNotes() {
  if (_loadingNotes) return;
  _loadingNotes = true;

  const dot = document.getElementById('refresh-dot');
  dot.classList.add('active');
  setTimeout(() => dot.classList.remove('active'), 600);

  const params = new URLSearchParams({ day: currentDate });
  if (activeTag) params.set('tag', activeTag);
  if (activeProject) params.set('project', activeProject);

  try {
    const res = await apiFetch('/api/notes?' + params);
    const notes = await res.json();
    renderNotes(notes);
    renderFilterBar();
  } catch(e) {
    console.error(e);
  } finally {
    _loadingNotes = false;
  }
}

function toggleHideDone() {
  hideDone = !hideDone;
  localStorage.setItem('noted-hide-done', hideDone ? '1' : '0');
  _syncHideDoneBtn();
  loadNotes();
}

function _syncHideDoneBtn() {
  const btn = document.getElementById('hide-done-btn');
  if (!btn) return;
  btn.style.borderColor = hideDone ? 'var(--accent)' : 'var(--border)';
  btn.style.color       = hideDone ? 'var(--accent)' : 'var(--text-muted)';
  btn.style.background  = hideDone ? 'var(--accent-dim)' : '';
  btn.title = hideDone ? 'Mostra task completati' : 'Nascondi task completati';
  btn.textContent = hideDone ? '🙈 done' : '👁 done';
}

// Template della singola card nota — condiviso tra la tab "Note" (per giorno)
// e la tab "Attività" (trasversale, per scadenza/inizio/senza data).
function _noteCardHtml(n, today) {
  const tagsGroup = `<span class="tags-group" onclick="editTags(this,${n.id},'${escHtml(n.tags.join(','))}')" title="Modifica tag">${
    n.tags.length
      ? n.tags.map(t => `<span class="tag">#${escHtml(t)}</span>`).join('')
      : `<span class="tag tag-empty">+tag</span>`
  }</span>`;
  const clienteHtml = n.cliente
    ? `<span class="project-badge" style="background:var(--accent-dim);color:var(--accent);" onclick="editCliente(this,${n.id},'${escHtml(n.cliente)}')" title="Modifica cliente">🏢 ${escHtml(n.cliente)}</span>`
    : `<span class="project-badge project-empty" onclick="editCliente(this,${n.id},'')" title="Aggiungi cliente">+cliente</span>`;
  const projHtml = n.project
    ? `<span class="project-badge" onclick="editProject(this,${n.id},'${escHtml(n.project)}','${escHtml(n.cliente||'')}')" title="Modifica progetto">${escHtml(n.project)}</span>`
    : `<span class="project-badge project-empty" onclick="editProject(this,${n.id},'','${escHtml(n.cliente||'')}')" title="Aggiungi progetto">+progetto</span>`;
  // Una nota si aggancia o a una Fase (milestone_id) o direttamente a uno
  // Stream (stream_id, per lavoro semplice che non merita una scomposizione
  // in fasi) — mai entrambi, v. edit_note lato backend.
  const currentLinkKey = n.milestone_id ? `phase:${n.milestone_id}` : (n.stream_id ? `stream:${n.stream_id}` : '');
  const msHtml = currentLinkKey
    ? `<span class="milestone-badge" onclick="editNoteStream(event,${n.id},'${currentLinkKey}','${escHtml(n.project||'')}')">🏁 ${n.milestone_id ? 'fase#'+n.milestone_id : 'stream#'+n.stream_id}</span>`
    : (n.project
       ? `<span class="milestone-badge milestone-empty" onclick="editNoteStream(event,${n.id},'','${escHtml(n.project||'')}')">+ fase</span>`
       : '');
  const assigneeHtml = _renderAssigneeBadges(n.assignee, n.id);
  return `
  <div class="note-item" data-id="${n.id}">
    <div class="note-meta">
      <span class="note-id">#${n.id}</span>
      <span class="note-time">${n.created_at.slice(11, 16)}</span>
      ${clienteHtml}
      ${projHtml}
      ${msHtml}
      ${tagsGroup}
      ${assigneeHtml}
      <span class="status ${n.status ? 'status-'+n.status : 'status-empty'}" onclick="cycleStatus(${n.id},'${n.status||''}')" title="Clicca per cambiare stato">${n.status ? STATUS_LABEL[n.status] : '+ stato'}</span>
      <span class="priority priority-${n.priority}" onclick="cyclePriority(${n.id},'${n.priority}')" title="Clicca per cambiare priorità">${n.priority}</span>
      <span class="due-date${n.start_date ? '' : ' due-empty'}" onclick="editStart(this,${n.id},'${n.start_date||''}')" title="Clicca per impostare data inizio">${n.start_date ? '🚀 '+n.start_date : '+ inizio'}</span>
      <span class="due-date${n.due_date ? (n.due_date < today ? ' overdue' : (n.due_date <= new Date(Date.now()+2*86400000).toISOString().slice(0,10) ? ' soon' : '')) : ' due-empty'}" onclick="editDue(this,${n.id},'${n.due_date||''}')" title="Clicca per impostare scadenza">${n.due_date ? '📅 '+n.due_date : '+ scadenza'}</span>
      ${(n.status === 'waiting' || n.status === 'blocked' || n.followup_date) ? `<span class="due-date${n.followup_date ? (n.followup_date <= today ? ' overdue' : '') : ' due-empty'}" onclick="editFollowup(this,${n.id},'${n.followup_date||''}')" title="Quando sollecitare: da quel giorno il task risale in Oggi">${n.followup_date ? '🔔 sollecita '+n.followup_date : '+ sollecito'}</span>` : ''}
      ${n.recurrence ? `<span class="due-date" style="color:var(--accent);" onclick="editRecurrence(${n.id},'${n.recurrence}')" title="Task ricorrente: completandolo ne nasce uno nuovo. Clicca per modificare">🔁 ${escHtml(n.recurrence_label)}</span>` : ''}
      <span class="note-actions">
        ${n.docs && n.docs.length ? '' : `<button class="hide-btn" onclick="attachToNote(${n.id})" title="Allega file">📎</button>`}
        <button class="hide-btn" onclick="openUpdates(${n.id})" title="Aggiornamenti del task${n.update_count ? ' (' + n.update_count + ')' : ''}">💬${n.update_count ? ' ' + n.update_count : ''}</button>
        <button class="hide-btn" onclick="editRecurrence(${n.id},'${n.recurrence||''}')" title="${n.recurrence ? 'Modifica ricorrenza' : 'Rendi ricorrente'}">🔁</button>
        <button class="hide-btn email-draft-btn" data-note-id="${n.id}" data-email-subject="${escHtml(n.email_subject||'')}" data-email-body="${escHtml(n.email_body||'')}" onclick="generateEmailDraft(this)" title="${n.email_subject||n.email_body ? 'Vedi bozza email salvata' : 'Genera bozza email con AI'}">${n.email_subject||n.email_body ? '📩' : '✉️'}</button>
        <button class="hide-btn" onclick="extractTasks(${n.id}, this)" title="Estrai attività da questa nota (AI locale)">🧩</button>
        <button class="hide-btn" onclick="hideNote(${n.id})" title="Nascondi nota">🙈</button>
        <button class="delete-btn" onclick="deleteNote(${n.id})" title="Elimina">✕</button>
      </span>
    </div>
    ${n.meeting ? `
    <div class="note-content" onclick="openMeeting(${n.id})" style="cursor:pointer;" title="Apri il meeting">
      📝 <strong>${escHtml(n.meeting.title)}</strong>
      <span class="count-badge" style="margin-left:6px;">${n.meeting.decision_count} decision${n.meeting.decision_count === 1 ? 'e' : 'i'}</span>
      <span class="count-badge">${n.meeting.action_count} azion${n.meeting.action_count === 1 ? 'e' : 'i'}</span>
      ${n.meeting.participants.length ? `<div style="font-size:0.74rem;color:var(--text-muted);margin-top:2px;">👥 ${escHtml(n.meeting.participants.join(', '))}</div>` : ''}
      ${n.meeting.decisions.map(d => `<div style="font-size:0.78rem;color:var(--text-muted);margin-top:2px;">📌 ${escHtml(d.length > 110 ? d.slice(0, 109) + '…' : d)}</div>`).join('')}
    </div>` : `
    <div class="note-content" onclick="startEdit(this,${n.id})" title="Clicca per modificare">${escHtml(n.content)}</div>`}
    ${n.last_update ? `<div onclick="openUpdates(${n.id})" style="cursor:pointer;margin:3px 0 0 2px;font-size:0.74rem;color:var(--text-muted);line-height:1.4;" title="Apri il diario degli aggiornamenti">
      💬 ${escHtml(n.last_update)} <span style="color:var(--text-dim);font-size:0.68rem;">· ${escHtml((n.last_update_at||'').slice(5,10).split('-').reverse().join('/'))}${n.update_count > 1 ? ' · +' + (n.update_count - 1) : ''}</span></div>` : ''}
    <div class="note-deps-row" id="deps-chips-${n.id}" style="display:flex;gap:4px;flex-wrap:wrap;margin-top:${(n.blockers.length||n.blocking.length)?'5px':'0'};min-height:0;">
      ${n.blockers.length ? `<span class="dep-chip blocker" onclick="toggleDepsPanel(${n.id})" title="Bloccata da ${n.blockers.length} nota/e">🚫 ${n.blockers.length} blocker${n.blockers.length>1?'s':''}</span>` : ''}
      ${n.blocking.length ? `<span class="dep-chip blocking" onclick="toggleDepsPanel(${n.id})" title="Blocca ${n.blocking.length} nota/e">▶ blocca ${n.blocking.length}</span>` : ''}
      <span class="dep-chip add-dep" onclick="toggleDepsPanel(${n.id})" title="Gestisci dipendenze">+ dipendenza</span>
    </div>
    <div class="deps-panel" id="deps-panel-${n.id}"></div>
    <div class="note-deps-row" id="link-chips-${n.id}" style="display:flex;gap:4px;flex-wrap:wrap;margin-top:${(n.links||[]).length?'5px':'0'};">${_linkChipsHtml(n.id, n.links || [])}</div>
    <div class="deps-panel" id="link-panel-${n.id}"></div>
    ${n.docs && n.docs.length ? `
      <div class="note-docs">
        ${n.docs.map(d => `
          <button class="doc-chip" onclick="openDoc(${d.id})" title="${escHtml(d.orig_name)}${d.analysis ? '\n\n' + escHtml(d.analysis) : ''}">
            ${_fileIcon(d.mime_type, d.orig_name)}
            <span>${escHtml(d.orig_name)}</span>
            ${d.analysis ? '<span class="doc-chip-ai" title="Analisi AI disponibile">🔍</span>' : ''}
            <span class="doc-chip-size">${_fmtSize(d.size_bytes)}</span>
          </button>
        `).join('')}
        <button class="doc-chip doc-chip-add" onclick="attachToNote(${n.id})" title="Allega file">📎</button>
      </div>
    ` : ''}
  </div>`;
}

// ── Bozza email via AI locale (Ollama) a partire dal contenuto di una nota ────────
// Generata una volta, resta salvata sulla nota: un secondo clic mostra quella
// esistente senza richiamare l'AI. La si può far riscrivere indicando una
// modifica nel box dedicato dentro il modal.
function generateEmailDraft(btn) {
  const noteId = btn.dataset.noteId;
  const savedSubject = btn.dataset.emailSubject || '';
  const savedBody = btn.dataset.emailBody || '';
  if (savedSubject || savedBody) {
    _showEmailDraftModal(noteId, savedSubject, savedBody);
    return;
  }
  _requestEmailDraft(noteId, btn, null);
}

async function _requestEmailDraft(noteId, triggerBtn, instruction) {
  const original = triggerBtn.textContent;
  triggerBtn.textContent = '⏳';
  triggerBtn.disabled = true;
  try {
    const res = await apiFetch(`/api/notes/${noteId}/email-draft`, {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({instruction: instruction || null}),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Errore generazione email');
    }
    const draft = await res.json();
    _updateEmailDraftButtonCache(noteId, draft.subject, draft.body);
    _showEmailDraftModal(noteId, draft.subject, draft.body);
  } catch (e) {
    toast(e.message || 'Errore generazione email', 'error');
  } finally {
    triggerBtn.textContent = original;
    triggerBtn.disabled = false;
  }
}

function _updateEmailDraftButtonCache(noteId, subject, body) {
  const btn = document.querySelector(`.email-draft-btn[data-note-id="${noteId}"]`);
  if (!btn) return;
  btn.dataset.emailSubject = subject;
  btn.dataset.emailBody = body;
  btn.textContent = '📩';
  btn.title = 'Vedi bozza email salvata';
}

async function _refineEmailDraft(noteId) {
  const instrEl = document.getElementById('email-draft-instruction');
  const instruction = instrEl.value.trim();
  if (!instruction) { toast('Scrivi una richiesta di modifica', 'error'); return; }
  const btn = document.getElementById('email-draft-refine-btn');
  await _requestEmailDraft(noteId, btn, instruction);
}

function _showEmailDraftModal(noteId, subject, body) {
  document.getElementById('email-draft-modal')?.remove();
  const overlay = document.createElement('div');
  overlay.id = 'email-draft-modal';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.55);display:flex;align-items:center;justify-content:center;z-index:2000;';
  overlay.onclick = (e) => { if (e.target === overlay) overlay.remove(); };
  overlay.innerHTML = `
    <div style="background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:20px;max-width:520px;width:90%;max-height:85vh;overflow-y:auto;box-shadow:0 8px 40px rgba(0,0,0,0.4);">
      <div style="display:flex;align-items:center;margin-bottom:14px;">
        <span style="font-size:0.95rem;font-weight:700;color:var(--text);">✉️ Bozza email</span>
        <button onclick="document.getElementById('email-draft-modal').remove()" style="margin-left:auto;background:none;border:none;color:var(--text-muted);font-size:1.1rem;cursor:pointer;">✕</button>
      </div>
      <label style="font-size:0.7rem;color:var(--text-dim);text-transform:uppercase;letter-spacing:0.04em;">Oggetto</label>
      <input id="email-draft-subject" class="gantt-input" value="${escHtml(subject)}" style="width:100%;margin:4px 0 12px;box-sizing:border-box;">
      <label style="font-size:0.7rem;color:var(--text-dim);text-transform:uppercase;letter-spacing:0.04em;">Corpo</label>
      <textarea id="email-draft-body" class="gantt-input" style="width:100%;min-height:200px;margin-top:4px;font-family:inherit;resize:vertical;box-sizing:border-box;">${escHtml(body)}</textarea>
      <label style="font-size:0.7rem;color:var(--text-dim);text-transform:uppercase;letter-spacing:0.04em;margin-top:12px;display:block;">Richiedi una modifica</label>
      <textarea id="email-draft-instruction" class="gantt-input" placeholder="Es: rendila più breve, aggiungi il dettaglio X, tono più informale..." style="width:100%;min-height:50px;margin-top:4px;font-family:inherit;resize:vertical;box-sizing:border-box;"></textarea>
      <div style="display:flex;gap:8px;margin-top:10px;">
        <button id="email-draft-refine-btn" class="gantt-btn-sm" onclick="_refineEmailDraft(${noteId})">🔄 Rigenera con questa modifica</button>
      </div>
      <div style="display:flex;gap:8px;margin-top:14px;">
        <button class="gantt-btn" onclick="_copyEmailDraft()">📋 Copia</button>
        <button class="gantt-btn" onclick="_openEmailDraftInMailClient()">✉️ Apri in client mail</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);
}

function _copyEmailDraft() {
  const subject = document.getElementById('email-draft-subject').value;
  const body = document.getElementById('email-draft-body').value;
  navigator.clipboard.writeText(`Oggetto: ${subject}\n\n${body}`)
    .then(() => toast('Copiato negli appunti', 'success'))
    .catch(() => toast('Errore copia', 'error'));
}

function _openEmailDraftInMailClient() {
  const subject = encodeURIComponent(document.getElementById('email-draft-subject').value);
  const body = encodeURIComponent(document.getElementById('email-draft-body').value);
  window.open(`mailto:?subject=${subject}&body=${body}`, '_blank');
}

function renderNotes(notes) {
  const list = document.getElementById('notes-list');
  _syncHideDoneBtn();

  const hidden    = _loadHidden();
  const doneNotes = notes.filter(n => n.status === 'done');
  const visible   = (hideDone ? notes.filter(n => n.status !== 'done') : notes)
                    .filter(n => !hidden.has(n.id));
  const shownHidden = _showHiddenTemp ? notes.filter(n => hidden.has(n.id)) : [];
  document.getElementById('notes-count').textContent = visible.length;

  if (!visible.length && !notes.length) {
    list.innerHTML = `<div class="empty">
      Nessuna nota${activeTag || activeProject ? ' con questi filtri' : ' per questo giorno'}.<br>
      ${isToday(currentDate) ? 'Aggiungine una qui sopra oppure con: <code>noted add "..."</code>' : ''}
    </div>`;
    return;
  }

  const hiddenDoneCount = hideDone ? doneNotes.length : 0;

  const today = window.NOTED_BOOT.today;
  const noteCards = visible.map(n => _noteCardHtml(n, today)).join('');

  // Shown-hidden notes (dimmed, with unhide button)
  const shownHiddenCards = shownHidden.map(n => `
    <div class="note-item shown-hidden" data-id="${n.id}">
      <div class="note-meta">
        <span class="note-time">${n.created_at.slice(11, 16)}</span>
        ${n.project ? `<span class="project-badge">${escHtml(n.project)}</span>` : ''}
        <span style="font-size:0.72rem;color:var(--text-muted);flex:1;">${escHtml(n.content.slice(0,60))}${n.content.length>60?'…':''}</span>
        <button class="hide-btn" style="opacity:1;color:var(--accent);" onclick="unhideNote(${n.id})" title="Mostra nota">👁</button>
      </div>
    </div>`).join('');

  const doneChip = hiddenDoneCount > 0
    ? `<div style="text-align:center;padding:6px 0;">
        <button onclick="toggleHideDone()" style="background:none;border:1px dashed var(--border);border-radius:6px;padding:5px 14px;font-size:0.72rem;color:var(--text-muted);cursor:pointer;">
          ✓ ${hiddenDoneCount} completat${hiddenDoneCount === 1 ? 'a' : 'e'} nascost${hiddenDoneCount === 1 ? 'a' : 'e'} — clicca per mostrare
        </button>
      </div>`
    : '';

  const hiddenCount = hidden.size;
  const hiddenChip = hiddenCount > 0 && !_showHiddenTemp
    ? `<div style="text-align:center;padding:6px 0;">
        <button onclick="toggleShowHidden()" style="background:none;border:1px dashed var(--border);border-radius:6px;padding:5px 14px;font-size:0.72rem;color:var(--text-muted);cursor:pointer;">
          🙈 ${hiddenCount} nascost${hiddenCount === 1 ? 'a' : 'e'} — clicca per gestire
        </button>
      </div>`
    : _showHiddenTemp
      ? `<div style="text-align:center;padding:4px 0;">
          <button onclick="toggleShowHidden()" style="background:none;border:none;font-size:0.7rem;color:var(--accent);cursor:pointer;">▲ nascondi gestione</button>
          <button onclick="clearAllHidden()" style="background:none;border:none;font-size:0.7rem;color:var(--red);cursor:pointer;margin-left:8px;">✕ sblocca tutte</button>
        </div>`
      : '';

  list.innerHTML = noteCards + shownHiddenCards + doneChip + hiddenChip;
  highlightPendingNote();

  if (!visible.length && hiddenDoneCount === 0 && hiddenCount === 0) {
    list.innerHTML = `<div class="empty">
      Nessuna nota${activeTag || activeProject ? ' con questi filtri' : ' per questo giorno'}.<br>
      ${isToday(currentDate) ? 'Aggiungine una qui sopra oppure con: <code>noted add "..."</code>' : ''}
    </div>`;
  }
}

// ── Attività (trasversale a clienti/progetti) ─────────────────────────────────
let activityShowDone = localStorage.getItem('noted-activity-show-done') === '1';

function toggleActivityShowDone() {
  activityShowDone = !activityShowDone;
  localStorage.setItem('noted-activity-show-done', activityShowDone ? '1' : '0');
  loadActivity();
}

async function loadActivity() {
  const btn = document.getElementById('activity-done-btn');
  if (btn) {
    btn.style.borderColor = activityShowDone ? 'var(--accent)' : 'var(--border)';
    btn.style.color = activityShowDone ? 'var(--accent)' : 'var(--text-muted)';
    btn.style.background = activityShowDone ? 'var(--accent-dim)' : '';
    btn.textContent = activityShowDone ? '🙈 done' : '👁 done';
  }
  try {
    const [res, ov] = await Promise.all([
      apiFetch('/api/notes/today-activity?include_done=' + activityShowDone),
      apiFetch('/api/overview'),
    ]);
    const activity = await res.json();
    const overview = await ov.json();
    // una nota mostrata nella panoramica (in corso/attesa/ferma) non va ripetuta sotto
    const shown = new Set(['followups', 'wip', 'waiting', 'stale'].flatMap(k => (overview[k] || []).map(n => n.id)));
    Object.keys(activity).forEach(k => { activity[k] = activity[k].filter(n => !shown.has(n.id)); });
    renderActivity(activity);
    renderOverview(overview);
  } catch (e) { console.error(e); }
}

// ── Team: persone, progetti e assenze ──────────────────────────────────────────
let teamData = {people: [], projects: [], palette: []};
let _teamColorOpen = null;      // persona con il selettore colore aperto

async function loadTeam() {
  try {
    const res = await apiFetch('/api/team');
    teamData = await res.json();
    renderTeam();
    fillTeamDatalist();
  } catch (e) { console.error(e); }
}

function fillTeamDatalist() {
  const dl = document.getElementById('team-datalist');
  if (dl) dl.innerHTML = teamData.people.map(p => `<option value="${escHtml(p.name.toLowerCase())}"></option>`).join('');
}

(async () => {          // nomi del Team per i suggerimenti sugli assegnatari (@persona)
  try { const r = await apiFetch('/api/team'); if (r.ok) { teamData = await r.json(); fillTeamDatalist(); } } catch { /* silenzioso */ }
})();

function toggleAddPerson() {
  const f = document.getElementById('team-add-form');
  f.style.display = f.style.display === 'none' ? 'flex' : 'none';
  if (f.style.display === 'flex') document.getElementById('team-new-name').focus();
}

async function _teamCall(url, method, body, okMsg) {
  const res = await apiFetch(url, {method, headers: {'Content-Type': 'application/json'}, body: body ? JSON.stringify(body) : undefined});
  if (!res.ok && res.status !== 204) {
    toast((await res.json().catch(() => ({}))).detail || 'Errore', 'error');
    return false;
  }
  if (okMsg) toast(okMsg, 'success');
  await loadTeam();
  return true;
}

async function addPerson(e) {
  e.preventDefault();
  const name = document.getElementById('team-new-name').value.trim();
  const all = document.getElementById('team-new-all').checked;
  if (await _teamCall('/api/team/people', 'POST', {name, all_projects: all}, `${name} aggiunto/a`)) {
    document.getElementById('team-new-name').value = '';
    document.getElementById('team-new-all').checked = false;
    toggleAddPerson();
  }
}

function renamePerson(id, current) {
  const name = prompt('Nome della persona:', current);
  if (name && name.trim() && name.trim() !== current) _teamCall(`/api/team/people/${id}`, 'PATCH', {name: name.trim()});
}

async function deletePerson(id, name, absences) {
  const extra = absences ? ` Verranno eliminate anche le sue ${absences} assenze.` : '';
  if (!await showConfirm('Eliminare la persona?', `<strong>${escHtml(name)}</strong>.${extra}<br>I task a lei assegnati non cambiano.`)) return;
  _teamCall(`/api/team/people/${id}`, 'DELETE', null, 'Persona eliminata');
}

function toggleTeamColor(id) { _teamColorOpen = _teamColorOpen === id ? null : id; renderTeam(); }
function setPersonColor(id, color) { _teamColorOpen = null; _teamCall(`/api/team/people/${id}`, 'PATCH', {color}); }
function togglePersonAll(id, value) { _teamCall(`/api/team/people/${id}`, 'PATCH', {all_projects: value}); }

function addPersonProject(id, selectEl) {
  const pid = parseInt(selectEl.value);
  if (!pid) return;
  const person = teamData.people.find(p => p.id === id);
  _teamCall(`/api/team/people/${id}/projects`, 'PUT', {project_ids: [...person.project_ids, pid]});
}
function removePersonProject(id, pid) {
  const person = teamData.people.find(p => p.id === id);
  _teamCall(`/api/team/people/${id}/projects`, 'PUT', {project_ids: person.project_ids.filter(x => x !== pid)});
}

async function addAbsence(e, personId) {
  e.preventDefault();
  const f = e.target;
  const start = f.start.value, end = f.end.value || f.start.value;
  if (await _teamCall(`/api/team/people/${personId}/absences`, 'POST',
        {start_date: start, end_date: end, description: f.description.value.trim()}, 'Assenza aggiunta')) f.reset();
}

function _fmtAbsDate(iso) { return iso.slice(8, 10) + '/' + iso.slice(5, 7); }

function editAbsence(id) {
  const row = document.getElementById(`abs-${id}`);
  const a = teamData.people.flatMap(p => p.absences).find(x => x.id === id);
  row.innerHTML = `
    <form onsubmit="saveAbsence(event, ${id})" style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
      <input class="gantt-input" type="date" name="start" value="${a.start_date}" required style="width:9.5rem;">
      <input class="gantt-input" type="date" name="end" value="${a.end_date}" required style="width:9.5rem;">
      <input class="gantt-input" name="description" value="${escHtml(a.description || '')}" placeholder="descrizione" style="flex:1;min-width:6rem;width:auto;">
      <button class="gantt-btn-sm" type="submit">Salva</button>
      <button class="gantt-btn-sm" type="button" onclick="renderTeam()">Annulla</button>
    </form>`;
}
function saveAbsence(e, id) {
  e.preventDefault();
  const f = e.target;
  _teamCall(`/api/team/absences/${id}`, 'PATCH', {start_date: f.start.value, end_date: f.end.value, description: f.description.value});
}
function deleteAbsence(id) { _teamCall(`/api/team/absences/${id}`, 'DELETE', null, 'Assenza eliminata'); }

function _absenceRow(a) {
  return `<div id="abs-${a.id}" style="display:flex;gap:8px;align-items:baseline;padding:4px 0;font-size:0.82rem;">
    <span style="white-space:nowrap;font-variant-numeric:tabular-nums;">${_fmtAbsDate(a.start_date)}${a.end_date !== a.start_date ? ' – ' + _fmtAbsDate(a.end_date) : ''}</span>
    <span style="flex:1;color:var(--text-muted);">${a.description ? escHtml(a.description) : '<em style="opacity:.6;">senza descrizione</em>'}</span>
    <button class="hide-btn" style="opacity:.8" onclick="editAbsence(${a.id})" title="Modifica">✎</button>
    <button class="hide-btn" style="opacity:.8" onclick="deleteAbsence(${a.id})" title="Elimina">✕</button></div>`;
}

function renderTeam() {
  const box = document.getElementById('team-list');
  document.getElementById('team-count').textContent = teamData.people.length;
  if (!teamData.people.length) {
    box.innerHTML = '<div class="empty" style="grid-column:1/-1;">Nessuna persona. Aggiungi te stesso (spunta "lavora su tutti i progetti") e i tuoi collaboratori.</div>';
    return;
  }
  const today = window.NOTED_BOOT.today;
  box.innerHTML = teamData.people.map(p => {
    const current = p.absences.filter(a => a.end_date >= today);
    const past = p.absences.filter(a => a.end_date < today);
    const assigned = new Set(p.project_ids);
    const options = teamData.projects.filter(x => !assigned.has(x.id))
      .map(x => `<option value="${x.id}">${escHtml(x.cliente ? x.cliente + ' › ' : '')}${escHtml(x.name)}</option>`).join('');
    const chips = p.project_ids.map(pid => teamData.projects.find(x => x.id === pid)).filter(Boolean)
      .map(x => `<span class="count-badge" style="padding:3px 4px 3px 9px;">${escHtml(x.cliente ? x.cliente + ' › ' : '')}${escHtml(x.name)}
        <button class="hide-btn" style="opacity:.8;margin-left:2px;" onclick="removePersonProject(${p.id}, ${x.id})" title="Togli dal progetto">✕</button></span>`).join(' ');
    const projectsHtml = p.all_projects
      ? '<div style="font-size:0.8rem;color:var(--text-muted);">Su <strong>tutti i progetti</strong>, anche quelli futuri.</div>'
      : `<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">${chips || '<span style="font-size:0.78rem;color:var(--text-dim);">Nessun progetto: le sue assenze non colorano il Gantt.</span>'}</div>
         ${options ? `<select class="gantt-zoom-btn" style="margin-top:6px;" onchange="addPersonProject(${p.id}, this); this.value='';"><option value="">＋ aggiungi a un progetto…</option>${options}</select>` : ''}`;
    return `
    <div style="border:1px solid var(--border);border-radius:10px;padding:14px;background:var(--surface);">
      <div style="display:flex;align-items:center;gap:8px;">
        <span onclick="toggleTeamColor(${p.id})" title="Cambia colore" style="width:14px;height:14px;border-radius:50%;background:${p.color || '#8b93d6'};cursor:pointer;flex-shrink:0;"></span>
        <span style="font-weight:700;font-size:0.95rem;cursor:pointer;" onclick="renamePerson(${p.id}, ${escHtml(JSON.stringify(p.name))})" title="Clicca per rinominare">${escHtml(p.name)}</span>
        <label style="margin-left:auto;display:flex;gap:5px;align-items:center;font-size:0.72rem;color:var(--text-muted);cursor:pointer;" title="Lavora su tutti i progetti, anche i futuri">
          <input type="checkbox" ${p.all_projects ? 'checked' : ''} onchange="togglePersonAll(${p.id}, this.checked)"> tutti i progetti</label>
        <button class="hide-btn" style="opacity:.7;" onclick="deletePerson(${p.id}, ${escHtml(JSON.stringify(p.name))}, ${p.absences.length})" title="Elimina la persona">🗑</button>
      </div>
      ${_teamColorOpen === p.id ? `<div style="display:flex;gap:6px;margin:8px 0 0 22px;">${teamData.palette.map(c =>
        `<span onclick="setPersonColor(${p.id}, '${c}')" style="width:18px;height:18px;border-radius:50%;background:${c};cursor:pointer;border:2px solid ${p.color === c ? 'var(--text)' : 'transparent'};"></span>`).join('')}</div>` : ''}
      <div class="section-title" style="font-size:0.7rem;margin:12px 0 6px;">Progetti</div>
      ${projectsHtml}
      <div class="section-title" style="font-size:0.7rem;margin:14px 0 4px;">Assenze</div>
      ${current.map(_absenceRow).join('') || '<div style="font-size:0.78rem;color:var(--text-dim);padding:2px 0 4px;">Nessuna assenza in programma.</div>'}
      ${past.length ? `<details style="margin-top:2px;"><summary style="cursor:pointer;font-size:0.72rem;color:var(--text-dim);">Passate (${past.length})</summary>${past.slice().reverse().map(_absenceRow).join('')}</details>` : ''}
      <form onsubmit="addAbsence(event, ${p.id})" style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-top:8px;">
        <input class="gantt-input" type="date" name="start" required style="width:9.5rem;" title="Dal">
        <input class="gantt-input" type="date" name="end" style="width:9.5rem;" title="Al (vuoto = un solo giorno)">
        <input class="gantt-input" name="description" placeholder="descrizione (ferie, trasferta…)" maxlength="80" style="flex:1;min-width:7rem;width:auto;">
        <button class="gantt-btn-sm" type="submit">＋ Assenza</button>
      </form>
    </div>`;
  }).join('');
}

// ── Clienti: pagina cliente/progetto ──────────────────────────────────────────
let hubIndex = [];
let hubSel = JSON.parse(localStorage.getItem('noted-hub-sel') || 'null');   // {cliente, project, noCliente, noProject}

function openHub(cliente, project) {
  hubSel = {cliente: cliente || null, project: project || null, noCliente: false, noProject: false};
  localStorage.setItem('noted-hub-sel', JSON.stringify(hubSel));
  switchTab('hub');
}

function selectHub(cliente, project, noCliente, noProject) {
  hubSel = {cliente, project, noCliente: !!noCliente, noProject: !!noProject};
  localStorage.setItem('noted-hub-sel', JSON.stringify(hubSel));
  renderHubList();
  loadHubDetail();
}

async function loadHub() {
  try {
    const res = await apiFetch('/api/hub');
    hubIndex = await res.json();
    renderHubList();
    if (hubSel) loadHubDetail();
  } catch (e) { console.error(e); }
}

function _hubBadges(x) {
  return `${x.overdue ? `<span class="count-badge" style="background:rgba(248,113,113,0.18);color:var(--red);">${x.overdue} in ritardo</span>` : ''}`
       + `${x.followups ? `<span class="count-badge" style="color:var(--yellow);">🔔 ${x.followups}</span>` : ''}`
       + `<span class="count-badge">${x.open}</span>`;
}

function renderHubList() {
  const box = document.getElementById('hub-list');
  const f = (document.getElementById('hub-filter').value || '').trim().toLowerCase();
  const isSel = (c, p) => hubSel && !!hubSel.noCliente === !c && (hubSel.cliente || null) === (c || null)
    && (hubSel.project || null) === (p || null) && !!hubSel.noProject === (p === null && hubSel.noProject);
  let html = '';
  for (const c of hubIndex) {
    const projects = c.projects.filter(p => !f || (c.cliente || 'senza cliente').toLowerCase().includes(f)
      || (p.project || '').toLowerCase().includes(f));
    if (f && !projects.length && !(c.cliente || 'senza cliente').toLowerCase().includes(f)) continue;
    const cArg = c.cliente ? escHtml(JSON.stringify(c.cliente)) : 'null';
    const clientSel = hubSel && !hubSel.project && !hubSel.noProject && (hubSel.cliente || null) === (c.cliente || null)
      && !!hubSel.noCliente === !c.cliente;
    html += `<div onclick="selectHub(${cArg}, null, ${!c.cliente}, false)"
      style="display:flex;gap:6px;align-items:center;padding:6px 8px;margin-top:8px;border-radius:6px;cursor:pointer;font-weight:700;font-size:0.8rem;${clientSel ? 'background:var(--accent-dim);color:var(--accent);' : ''}">
      <span style="flex:1;">${c.cliente ? '🏢 ' + escHtml(c.cliente) : 'Senza cliente'}</span>${_hubBadges(c)}</div>`;
    for (const p of projects) {
      const pArg = p.project ? escHtml(JSON.stringify(p.project)) : 'null';
      const sel = hubSel && (hubSel.project || null) === (p.project || null) && (hubSel.cliente || null) === (c.cliente || null)
        && (p.project || hubSel.noProject);
      html += `<div onclick="selectHub(${cArg}, ${pArg}, ${!c.cliente}, ${!p.project})"
        style="display:flex;gap:6px;align-items:center;padding:4px 8px 4px 22px;border-radius:6px;cursor:pointer;font-size:0.76rem;${sel ? 'background:var(--accent-dim);color:var(--accent);' : 'color:var(--text-muted);'}">
        <span style="flex:1;">${p.project ? escHtml(p.project) : '(senza progetto)'}</span>${_hubBadges(p)}</div>`;
    }
  }
  box.innerHTML = html || '<div class="empty">Nessun cliente o progetto. Scrivi una nota con <code>#progetto</code>.</div>';
}

function _hubQuery() {
  const q = new URLSearchParams();
  if (hubSel.cliente) q.set('cliente', hubSel.cliente);
  if (hubSel.project) q.set('project', hubSel.project);
  if (hubSel.noCliente) q.set('no_cliente', 'true');
  if (hubSel.noProject) q.set('no_project', 'true');
  return q.toString();
}

async function loadHubDetail() {
  if (!hubSel) return;
  const box = document.getElementById('hub-detail');
  try {
    const res = await apiFetch('/api/hub/detail?' + _hubQuery());
    renderHubDetail(await res.json(), box);
  } catch (e) { console.error(e); box.innerHTML = '<div class="empty">Errore nel caricamento.</div>'; }
}

function renderHubDetail(d, box) {
  const today = window.NOTED_BOOT.today;
  const title = [hubSel.cliente ? '🏢 ' + escHtml(hubSel.cliente) : (hubSel.noCliente ? 'Senza cliente' : ''),
                 hubSel.project ? escHtml(hubSel.project) : (hubSel.noProject ? '(senza progetto)' : '')]
    .filter(Boolean).join(' › ');
  const st = d.stats;
  const stat = (label, n, color) => `<span class="count-badge" style="padding:4px 10px;${color && n ? 'color:' + color + ';' : ''}">${label} <strong>${n}</strong></span>`;

  let tasks = '';
  let band = null;
  for (const n of d.open) {
    if (n.band !== band) {
      band = n.band;
      tasks += `<div class="section-title" style="font-size:0.76rem;margin:14px 0 4px;">${d.labels[band]}</div>`;
    }
    tasks += _noteCardHtml(n, today);
  }
  const section = (t, count, inner) => inner ? `
    <div class="section-header" style="margin-top:18px;"><span class="section-title">${t}</span><span class="count-badge">${count}</span></div>${inner}` : '';
  const links = d.links.map(l => `
    <div style="display:flex;gap:8px;align-items:center;padding:5px 0;font-size:0.82rem;">
      <span class="count-badge">${escHtml(l.source)}</span>
      <a href="${escHtml(l.url)}" target="_blank" rel="noopener noreferrer" style="color:var(--text);text-decoration:none;flex:1;" title="${escHtml(l.url)}">${escHtml(l.title)}</a>
      ${l.project ? '' : ''}</div>`).join('');
  const docs = d.docs.map(x => `
    <div style="display:flex;gap:8px;align-items:center;padding:5px 0;font-size:0.82rem;">
      <span>📎</span><a href="#" onclick="openDoc(${x.id});return false;" style="color:var(--text);text-decoration:none;flex:1;">${escHtml(x.orig_name)}</a>
      <span style="color:var(--text-dim);font-size:0.7rem;">${escHtml(x.created_at.slice(0, 10))}</span></div>`).join('');
  const decisions = d.decisions.map(x => `
    <div style="display:flex;gap:8px;padding:5px 0;font-size:0.83rem;line-height:1.45;cursor:pointer;" onclick="openMeeting(${x.note_id})" title="Apri il meeting">
      <span>📌</span><span style="flex:1;">${escHtml(x.text)}</span>
      <span style="color:var(--text-dim);font-size:0.7rem;white-space:nowrap;">${escHtml(x.date.slice(5).split('-').reverse().join('/'))} · ${escHtml(x.meeting)}</span></div>`).join('');
  const meetings = d.meetings.map(m => `
    <div style="display:flex;gap:10px;align-items:baseline;padding:6px 0;cursor:pointer;border-bottom:1px solid var(--border);" onclick="openMeeting(${m.note_id})" title="Apri il meeting">
      <span style="color:var(--text-dim);font-size:0.72rem;white-space:nowrap;">${escHtml(m.date.split('-').reverse().join('/'))}</span>
      <div style="flex:1;min-width:0;">
        <div style="font-weight:600;font-size:0.86rem;">📝 ${escHtml(m.title)}${hubSel && !hubSel.project && m.project ? ` <span class="project-badge" style="margin-left:4px;">${escHtml(m.project)}</span>` : ''}</div>
        ${m.participants.length ? `<div style="font-size:0.72rem;color:var(--text-muted);">👥 ${escHtml(m.participants.join(', '))}</div>` : ''}
        ${m.decisions.map(x => `<div style="font-size:0.76rem;color:var(--text-muted);">📌 ${escHtml(x.length > 120 ? x.slice(0, 119) + '…' : x)}</div>`).join('')}
      </div>
      <span class="count-badge">${m.decision_count} dec.</span><span class="count-badge">${m.action_count} az.</span>
    </div>`).join('');
  const plain = d.plain.map(n => _noteCardHtml(n, today)).join('');
  const done = d.done.map(n => _noteCardHtml(n, today)).join('');

  box.innerHTML = `
    <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
      <h2 style="margin:0;font-size:1.15rem;">${title}</h2>
      <button class="gantt-btn-sm" onclick="openReport()" title="Report di avanzamento da inviare, esportabile in DOCX/PDF">📄 Report</button>
      <button class="gantt-btn-sm" onclick="openMeeting(null, {cliente: hubSel.cliente, project: hubSel.project})" title="Registra un meeting di questo cliente/progetto">📝 Nuovo meeting</button>
      <div style="display:flex;gap:6px;flex-wrap:wrap;">
        ${stat('Aperte', st.open)}${stat('In ritardo', st.overdue, 'var(--red)')}${stat('Da sollecitare', st.followups, 'var(--yellow)')}
        ${stat('In attesa/bloccate', st.waiting)}${stat('Fatte', st.done)}
        ${st.next_due ? `<span class="count-badge" style="padding:4px 10px;">Prossima scadenza <strong>${st.next_due}</strong></span>` : ''}
      </div>
    </div>
    ${(d.absences || []).length ? `<div style="font-size:0.78rem;color:var(--text-muted);margin:10px 0 0;line-height:1.7;">
      🌴 <strong>Assenze di chi lavora qui:</strong> ${d.absences.map(a => `<span class="count-badge" style="padding:3px 9px;border-left:3px solid ${a.color || '#8b93d6'};">${escHtml(a.person)}${a.description ? ' (' + escHtml(a.description) + ')' : ''} · ${a.start_date.slice(8, 10)}/${a.start_date.slice(5, 7)}${a.end_date !== a.start_date ? '–' + a.end_date.slice(8, 10) + '/' + a.end_date.slice(5, 7) : ''}</span>`).join(' ')}</div>` : ''}
    <div style="display:flex;gap:6px;margin:12px 0 4px;">
      <input class="gantt-input" id="hub-add-input" style="flex:1;width:auto;min-width:0;padding:8px 12px;"
             placeholder="＋ Nuova attività per ${hubSel.project ? 'questo progetto' : 'questo cliente'}… (@persona !alta venerdì)"
             onkeydown="if(event.key==='Enter') addHubTask()">
    </div>
    <div style="display:flex;gap:6px;margin:6px 0 8px;">
      <input class="gantt-input" id="hub-ask-input" style="flex:1;width:auto;min-width:0;padding:8px 12px;"
             placeholder="🔎 Chiedi su ${hubSel.project ? 'questo progetto' : 'questo cliente'}… (es. cosa abbiamo deciso?)"
             onkeydown="if(event.key==='Enter') askHub()">
      <button class="gantt-btn" style="width:auto;flex:none;padding:8px 16px;" onclick="askHub()">Chiedi</button>
    </div>
    <div id="hub-ask-answer" style="display:none;margin-bottom:12px;padding:12px 14px;background:var(--surface);border:1px solid var(--border);border-radius:8px;font-size:0.85rem;line-height:1.5;"></div>
    ${d.open.length ? tasks : '<div class="empty" style="margin-top:14px;">Nessuna attività aperta. 🎉</div>'}
    ${section('🗓 Meeting', d.meetings.length, meetings)}
    ${section('📌 Decisioni', d.decisions.length, decisions)}
    ${section('🔗 Link', d.links.length, links)}
    ${section('📎 Documenti', d.docs.length, docs)}
    ${section('📝 Appunti recenti', d.plain.length, plain)}
    ${d.done.length ? `<details style="margin-top:18px;"><summary style="cursor:pointer;font-size:0.8rem;color:var(--text-muted);">✅ Completate di recente (${d.done.length})</summary>${done}</details>` : ''}`;
}

// ── Report di avanzamento (cliente/progetto) ──────────────────────────────────
const REPORT_SECTIONS = [
  ['done', 'Completato'], ['wip', 'In corso'], ['waiting', 'In attesa / bloccate'],
  ['overdue', 'In ritardo'], ['upcoming', 'Prossime scadenze'], ['decisions', 'Decisioni dai meeting'], ['notes', 'Appunti'],
];
let _reportFilename = 'report';

function openReport() {
  document.getElementById('report-modal')?.remove();
  const overlay = document.createElement('div');
  overlay.id = 'report-modal';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.55);display:flex;align-items:center;justify-content:center;z-index:2000;';
  overlay.onclick = (e) => { if (e.target === overlay) overlay.remove(); };
  overlay.innerHTML = `
    <div style="background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:20px;max-width:760px;width:94%;max-height:92vh;overflow-y:auto;">
      <div style="display:flex;align-items:center;margin-bottom:10px;">
        <span style="font-weight:700;">📄 Report di avanzamento</span>
        <button onclick="document.getElementById('report-modal').remove()" style="margin-left:auto;background:none;border:none;color:var(--text-muted);font-size:1.1rem;cursor:pointer;">✕</button>
      </div>
      <div style="display:flex;gap:12px;flex-wrap:wrap;align-items:center;font-size:0.8rem;margin-bottom:8px;">
        <label>Periodo
          <select id="report-days" class="gantt-zoom-btn" onchange="loadReport()">
            <option value="7">ultimi 7 giorni</option><option value="14">ultimi 14 giorni</option>
            <option value="30">ultimi 30 giorni</option>
          </select></label>
        ${REPORT_SECTIONS.map(([k, l]) => `<label style="display:flex;gap:4px;align-items:center;"><input type="checkbox" class="report-sec" value="${k}" checked onchange="loadReport()"> ${l}</label>`).join('')}
        <label style="display:flex;gap:4px;align-items:center;"><input type="checkbox" id="report-updates" checked onchange="loadReport()"> Ultimo aggiornamento di ogni task</label>
      </div>
      <div style="font-size:0.7rem;color:var(--text-dim);margin-bottom:6px;">Riletto e ritoccabile qui sotto prima dell'invio. Se cambi periodo o sezioni il testo viene rigenerato (le tue modifiche si perdono).</div>
      <textarea id="report-text" spellcheck="false" style="width:100%;min-height:340px;box-sizing:border-box;background:var(--surface2);border:1px solid var(--border);border-radius:8px;color:var(--text);font-family:ui-monospace,Menlo,monospace;font-size:0.8rem;padding:10px;resize:vertical;"></textarea>
      <div style="display:flex;gap:8px;margin-top:12px;flex-wrap:wrap;">
        <button class="gantt-btn" style="width:auto;padding:6px 14px;" onclick="copyReport()">📋 Copia</button>
        <button class="gantt-btn" style="width:auto;padding:6px 14px;" onclick="exportReport('docx')">⬇ Word (.docx)</button>
        <button class="gantt-btn" style="width:auto;padding:6px 14px;" onclick="exportReport('pdf')">🖨 PDF</button>
        <button class="gantt-btn-sm" onclick="exportReport('md')">⬇ Markdown</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);
  loadReport();
}

async function loadReport() {
  const q = new URLSearchParams(_hubQuery());
  q.set('days', document.getElementById('report-days').value);
  q.set('sections', [...document.querySelectorAll('.report-sec:checked')].map(c => c.value).join(','));
  q.set('updates', document.getElementById('report-updates').checked ? 'true' : 'false');
  const area = document.getElementById('report-text');
  try {
    const res = await apiFetch('/api/hub/report?' + q.toString());
    if (!res.ok) throw new Error();
    const data = await res.json();
    area.value = data.markdown;
    _reportFilename = data.filename;
  } catch { area.value = 'Errore nella generazione del report.'; }
}

function copyReport() {
  navigator.clipboard.writeText(document.getElementById('report-text').value)
    .then(() => toast('Report copiato', 'success')).catch(() => toast('Errore copia', 'error'));
}

// Stesso export dell'Editor (DOCX/PDF/MD) applicato al testo del report
async function exportReport(format) {
  const content = document.getElementById('report-text').value.trim();
  if (!content) { toast('Report vuoto', 'info'); return; }
  try {
    const res = await fetch(`/api/editor/export/${format}`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({content, filename: _reportFilename}),
    });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || 'Errore export');
    if (format === 'pdf') {                       // si apre la finestra di stampa → "Salva come PDF"
      const win = window.open('', '_blank');
      win.document.write(await res.text());
      win.document.close();
      return;
    }
    const blob = await res.blob();
    const m = (res.headers.get('content-disposition') || '').match(/filename="?([^"]+)"?/);
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = m ? m[1] : `${_reportFilename}.${format}`;
    a.click();
    URL.revokeObjectURL(a.href);
    toast(`${format.toUpperCase()} scaricato`, 'success');
  } catch (e) { toast(e.message, 'error'); }
}

function _hubScope() {
  const s = {};
  if (hubSel.cliente) s.cliente = hubSel.cliente;
  if (hubSel.project) s.project = hubSel.project;
  return s;
}

async function askHub() { return _askInto('hub-ask-input', 'hub-ask-answer', _hubScope()); }

// Nuova attività già dentro il cliente/progetto aperto (la sintassi rapida funziona, tranne #…)
async function addHubTask() {
  const input = document.getElementById('hub-add-input');
  const text = input.value.trim();
  if (!text) return;
  const q = await quickParse(text);
  const parsed = q && q.recognized ? q : null;
  const body = {
    content: parsed ? parsed.content : text,
    cliente: hubSel.cliente || (parsed && parsed.cliente) || null,
    project: hubSel.project || (parsed && parsed.project) || null,
    assignee: parsed ? parsed.assignee : null,
    priority: (parsed && parsed.priority) || 'medium',
    start_date: parsed ? parsed.start_date : null,
    due_date: parsed ? parsed.due_date : null,
    followup_date: parsed ? parsed.followup_date : null,
    recurrence: parsed ? parsed.recurrence : null,
    status: parsed ? (parsed.status !== null || /(^|\s)\/nota(\s|$)/i.test(text) ? parsed.status : 'todo') : 'todo',
  };
  const res = await apiFetch('/api/notes', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  if (!res.ok) { toast('Errore nel salvataggio', 'error'); return; }
  const created = await res.json();
  input.value = '';
  toast('Attività aggiunta', 'success');
  if (created.warnings && created.warnings.length) toast('⚠️ ' + created.warnings.join(' · '), 'error');
  loadHub();
}

// ── Link: raccoglitore per cliente/progetto ───────────────────────────────────
let _linksTimer = null;
function loadLinksDebounced() { clearTimeout(_linksTimer); _linksTimer = setTimeout(loadLinks, 200); }

async function loadLinks() {
  const q = document.getElementById('links-search').value.trim();
  const sort = document.getElementById('links-sort').value;
  try {
    const res = await apiFetch(`/api/links?q=${encodeURIComponent(q)}&sort=${sort}`);
    renderLinks(await res.json(), sort);
  } catch (e) { console.error(e); }
}

function _linkRowHtml(l) {
  const ctxBadges = [l.cliente ? `🏢 ${escHtml(l.cliente)}` : '', l.project ? escHtml(l.project) : '']
    .filter(Boolean).map(t => `<span class="project-badge">${t}</span>`).join('');
  return `
    <div class="note" style="display:flex;gap:10px;align-items:center;">
      <div style="flex:1;min-width:0;">
        <a href="${escHtml(l.url)}" target="_blank" rel="noopener noreferrer"
           style="font-weight:600;color:var(--text);text-decoration:none;" title="${escHtml(l.url)}">${escHtml(l.title)}</a>
        <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-top:3px;font-size:0.7rem;color:var(--text-dim);">
          <span class="count-badge">${escHtml(l.source)}</span>${ctxBadges}
          <span>${escHtml(l.created_at.slice(0, 10))}</span>
          ${l.note_id ? `<span title="Collegato a una nota">📝 nota #${l.note_id}</span>` : ''}
        </div>
      </div>
      <button class="hide-btn" onclick="window.open(${escHtml(JSON.stringify(l.url))},'_blank','noopener')" title="Apri">↗</button>
      <button class="hide-btn" onclick="copyLink(${l.id})" title="Copia link">📋</button>
      <button class="hide-btn" onclick="editLink(${l.id})" title="Modifica">✎</button>
      <button class="delete-btn" onclick="deleteLink(${l.id})" title="Elimina">✕</button>
    </div>`;
}

function renderLinks(links, sort) {
  window._links = Object.fromEntries(links.map(l => [l.id, l]));
  document.getElementById('links-count').textContent = links.length;
  const list = document.getElementById('links-list');
  if (!links.length) {
    list.innerHTML = '<div class="empty">Nessun link. Incollane uno qui sopra, oppure incolla un indirizzo in una nota: verrà salvato da solo.</div>';
    return;
  }
  if (sort !== 'cliente') { list.innerHTML = links.map(_linkRowHtml).join(''); return; }
  // raggruppati per cliente / progetto
  let html = '', lastGroup = null;
  for (const l of links) {
    const group = [l.cliente || 'Senza cliente', l.project].filter(Boolean).join(' › ');
    if (group !== lastGroup) {
      html += `<div class="section-title" style="font-size:0.74rem;margin:14px 0 4px;">${l.cliente ? '🏢 ' : ''}${escHtml(group)}</div>`;
      lastGroup = group;
    }
    html += _linkRowHtml(l);
  }
  list.innerHTML = html;
}

async function addLink(e) {
  e.preventDefault();
  const body = {
    url: document.getElementById('link-url').value.trim(),
    title: document.getElementById('link-title').value.trim(),
    cliente: document.getElementById('link-cliente').value.trim() || null,
    project: document.getElementById('link-project').value.trim() || null,
  };
  const res = await apiFetch('/api/links', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  if (!res.ok) { toast((await res.json().catch(() => ({}))).detail || 'Errore salvataggio link', 'error'); return; }
  // cliente/progetto restano compilati: si salvano spesso più link di fila per lo stesso progetto
  document.getElementById('link-url').value = '';
  document.getElementById('link-title').value = '';
  toast('Link salvato', 'success');
  loadLinks();
}

function copyLink(id) {
  navigator.clipboard.writeText(window._links[id].url)
    .then(() => toast('Link copiato', 'success')).catch(() => toast('Errore copia', 'error'));
}

function editLink(id) {
  const l = window._links[id];
  document.getElementById('link-edit-modal')?.remove();
  const overlay = document.createElement('div');
  overlay.id = 'link-edit-modal';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.55);display:flex;align-items:center;justify-content:center;z-index:2000;';
  overlay.onclick = (ev) => { if (ev.target === overlay) overlay.remove(); };
  overlay.innerHTML = `
    <form style="background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:20px;max-width:480px;width:90%;display:flex;flex-direction:column;gap:8px;"
          onsubmit="saveLink(event, ${id})">
      <div style="font-weight:700;">✎ Modifica link</div>
      <input class="gantt-input" id="le-title" value="${escHtml(l.title)}" placeholder="Nome">
      <input class="gantt-input" id="le-url" value="${escHtml(l.url)}" placeholder="Indirizzo" required>
      <input class="gantt-input" id="le-cliente" list="cliente-datalist" value="${escHtml(l.cliente || '')}" placeholder="cliente" autocomplete="off">
      <input class="gantt-input" id="le-project" list="project-datalist" value="${escHtml(l.project || '')}" placeholder="progetto" autocomplete="off">
      <div style="display:flex;gap:8px;margin-top:6px;">
        <button class="gantt-btn" type="submit" style="width:auto;padding:6px 16px;">Salva</button>
        <button class="gantt-btn-sm" type="button" onclick="document.getElementById('link-edit-modal').remove()">Annulla</button>
      </div>
    </form>`;
  document.body.appendChild(overlay);
}

async function saveLink(e, id) {
  e.preventDefault();
  const res = await apiFetch(`/api/links/${id}`, {
    method: 'PATCH', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      title: document.getElementById('le-title').value,
      url: document.getElementById('le-url').value,
      cliente: document.getElementById('le-cliente').value,
      project: document.getElementById('le-project').value,
    }),
  });
  if (!res.ok) { toast((await res.json().catch(() => ({}))).detail || 'Errore', 'error'); return; }
  document.getElementById('link-edit-modal').remove();
  loadLinks();
}

async function deleteLink(id) {
  if (!await showConfirm('Eliminare il link?', 'Le note che lo contengono non vengono toccate.')) return;
  const res = await apiFetch(`/api/links/${id}`, {method: 'DELETE'});
  if (res.ok) { toast('Link eliminato'); loadLinks(); } else toast('Errore', 'error');
}

async function importLinksFromNotes() {
  const res = await apiFetch('/api/links/import-from-notes', {method: 'POST'});
  const data = await res.json();
  toast(data.created ? `${data.created} link trovati nelle note` : 'Nessun nuovo link nelle note');
  loadLinks();
}

// ── Oggi: panoramica + domande alle note (AI locale) ──────────────────────────
function renderOverview(o) {
  const box = document.getElementById('overview-box');
  if (!box) return;
  const today = window.NOTED_BOOT.today;
  const chip = (label, n, tab) => `<span class="count-badge" style="cursor:${tab?'pointer':'default'};padding:4px 10px;" ${tab?`onclick="switchTab('${tab}')"`:''}>${label} <strong>${n}</strong></span>`;
  const list = (title, notes) => notes.length ? `
    <div class="section-header" style="margin-top:14px;"><span class="section-title" style="font-size:0.78rem;">${title}</span>
    <span class="count-badge">${notes.length}</span></div>${notes.map(n => _noteCardHtml(n, today)).join('')}` : '';
  // un task da sollecitare compare solo lì, non anche in "In attesa"/"Ferme"
  const fuIds = new Set((o.followups || []).map(n => n.id));
  ['wip', 'waiting', 'stale'].forEach(k => { o[k] = o[k].filter(n => !fuIds.has(n.id)); });
  const followups = (o.followups || []).length ? `
    <div class="section-header" style="margin-top:6px;"><span class="section-title" style="font-size:0.78rem;color:var(--yellow);">🔔 Da sollecitare</span>
    <span class="count-badge">${o.followups.length}</span></div>
    ${o.followups.map(n => _noteCardHtml(n, today) + `
      <div style="display:flex;gap:6px;margin:-4px 0 10px 4px;">
        <button class="gantt-btn-sm" onclick="followupAnswered(${n.id})" title="Ha risposto: toglie il sollecito e riporta il task a 'da fare'">✓ Ha risposto</button>
        <button class="gantt-btn-sm" onclick="snoozeFollowup(${n.id}, 1)" title="Ripropone domani">+1 gg</button>
        <button class="gantt-btn-sm" onclick="snoozeFollowup(${n.id}, 3)" title="Ripropone tra 3 giorni">+3 gg</button>
        <button class="gantt-btn-sm" onclick="snoozeFollowup(${n.id}, 7)" title="Ripropone tra una settimana">+1 sett</button>
      </div>`).join('')}` : '';
  const fd = iso => iso.slice(8, 10) + '/' + iso.slice(5, 7);
  const absentHtml = (o.absent || []).length ? `
    <div style="font-size:0.8rem;color:var(--text-muted);margin:2px 0 10px;line-height:1.7;">
      🌴 <strong>Assenti:</strong> ${o.absent.map(a => `<span class="count-badge" style="padding:3px 9px;border-left:3px solid ${a.color || '#8b93d6'};">${escHtml(a.person)}${a.description ? ' (' + escHtml(a.description) + ')' : ''} · ${a.now ? 'fino al ' + fd(a.end_date) : 'dal ' + fd(a.start_date) + (a.end_date !== a.start_date ? ' al ' + fd(a.end_date) : '')}</span>`).join(' ')}
    </div>` : '';
  box.innerHTML = absentHtml + followups + `
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:6px;">
      ${chip('📥 Da classificare', o.inbox_count, 'board')}
      ${chip('Aperte', o.open_count, 'board')}
      ${o.projects.map(p => `<span class="count-badge" style="cursor:pointer;padding:4px 10px;" onclick='openHub(null, ${escHtml(JSON.stringify(p.name))})' title="Apri la pagina del progetto">${escHtml(p.name)} <strong>${p.open}</strong></span>`).join('')}
    </div>
    ${list('🔄 In corso', o.wip)}
    ${list('⏳ In attesa / bloccate', o.waiting)}
    ${o.stale_count ? `
      <div class="section-header" style="margin-top:14px;">
        <span class="section-title" style="font-size:0.78rem;">💤 Ferme da oltre 7 giorni</span>
        <span class="count-badge">${o.stale_count}</span>
        <button class="gantt-btn-sm" style="margin-left:auto;" onclick="openCleanup()" title="Rivedi i task fermi uno per uno: decidi tu cosa farne">🧹 Rivedi${o.stale_count > o.stale.length ? ` tutti (${o.stale_count})` : ''}</button>
      </div>${o.stale.map(n => _noteCardHtml(n, today)).join('')}` : ''}`;
}

async function askNotes() { return _askInto('ask-input', 'ask-answer', {}); }

// Domanda alle note, opzionalmente limitata a un cliente/progetto (scope).
async function _askInto(inputId, outId, scope) {
  const input = document.getElementById(inputId);
  const out = document.getElementById(outId);
  const q = input.value.trim();
  if (!q) return;
  out.style.display = 'block';
  out.innerHTML = '<span style="color:var(--text-muted);">⏳ Cerco nelle note…</span>';
  try {
    const res = await apiFetch('/api/ask', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({question: q, ...scope}),
    });
    const raw = await res.text();
    let data = {};
    try { data = JSON.parse(raw); } catch { /* risposta non JSON (errore del server) */ }
    if (!res.ok) throw new Error(data.detail || `Errore del server (${res.status}). Dettagli in noted.log`);
    // Le fonti non servono quasi mai: restano a un clic ("Fonti"), solo per le risposte del modello.
    const refs = data.mode === 'tasks' ? '' : data.sources.map(n => `<div style="font-size:0.72rem;color:var(--text-muted);margin-top:4px;">
      <strong>[N${n.id}]</strong> ${escHtml(n.created_at.slice(0,10))} — ${escHtml(n.content.slice(0,110))}${n.content.length>110?'…':''}</div>`).join('');
    // [N12] → piccola etichetta discreta invece di testo in mezzo alla frase
    const body = renderMarkdown(data.answer).replace(/\[N(\d+)\]/g, '<sup class="ask-ref">#$1</sup>');
    out.innerHTML = `<div class="ask-md">${body}</div>
      ${refs ? `<details style="margin-top:8px;"><summary style="cursor:pointer;font-size:0.72rem;color:var(--text-dim);">Fonti (${data.sources.length})</summary>${refs}</details>` : ''}`;
  } catch (e) {
    out.innerHTML = `<span style="color:var(--danger,#f87171);">${escHtml(e.message)}</span>`;
  }
}

// ── Estrazione task da una nota: l'AI propone, l'utente conferma ──────────────
async function extractTasks(noteId, btn) {
  const original = btn.textContent;
  btn.textContent = '⏳'; btn.disabled = true;
  try {
    const res = await apiFetch(`/api/notes/${noteId}/extract-tasks`, {method: 'POST'});
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Errore estrazione');
    if (!data.tasks.length) { toast('Nessuna attività esplicita trovata nella nota'); return; }
    _showTaskProposals(noteId, data);
  } catch (e) {
    toast(e.message || 'Errore estrazione', 'error');
  } finally {
    btn.textContent = original; btn.disabled = false;
  }
}

function _showTaskProposals(noteId, data) {
  document.getElementById('task-proposals-modal')?.remove();
  const overlay = document.createElement('div');
  overlay.id = 'task-proposals-modal';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.55);display:flex;align-items:center;justify-content:center;z-index:2000;';
  overlay.onclick = (e) => { if (e.target === overlay) overlay.remove(); };
  window._taskProposals = data;
  overlay.innerHTML = `
    <div style="background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:20px;max-width:640px;width:92%;max-height:85vh;overflow-y:auto;">
      <div style="font-weight:700;margin-bottom:4px;">🧩 Attività proposte</div>
      <div style="font-size:0.72rem;color:var(--text-muted);margin-bottom:12px;">${data.hint || `Suggerite dall'AI locale dal testo della nota #${noteId}.`} Deseleziona o modifica prima di creare.${data.project ? ` Erediteranno il progetto <strong>${escHtml(data.project)}</strong>.` : ''}</div>
      ${data.tasks.map((t, i) => `
        <div style="margin-bottom:10px;">
          <div style="display:flex;gap:8px;align-items:center;">
            <input type="checkbox" id="tp-chk-${i}" checked>
            <input class="gantt-input" id="tp-title-${i}" value="${escHtml(t.title)}" style="flex:1;width:auto;min-width:0;">
            <input type="date" class="gantt-input" id="tp-due-${i}" value="${t.due_date || ''}" style="width:150px;flex:none;" title="Scadenza (facoltativa)">
          </div>
          ${(t.assignee || t.priority === 'high' || t.priority === 'low') ? `<div style="margin:3px 0 0 26px;font-size:0.7rem;color:var(--text-muted);display:flex;gap:6px;">
            ${t.assignee ? `<span class="count-badge">👤 ${t.assignee.split(',').map(a => '@' + escHtml(a)).join(' ')}</span>` : ''}
            ${t.priority === 'high' ? '<span class="count-badge">❗ priorità alta</span>' : (t.priority === 'low' ? '<span class="count-badge">priorità bassa</span>' : '')}
          </div>` : ''}
        </div>`).join('')}
      <div style="display:flex;gap:8px;margin-top:14px;">
        <button class="gantt-btn" style="width:auto;padding:6px 16px;" onclick="createProposedTasks()">Crea selezionate</button>
        <button class="gantt-btn-sm" onclick="document.getElementById('task-proposals-modal').remove()">Annulla</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);
}

async function createProposedTasks() {
  const data = window._taskProposals;
  let created = 0;
  for (let i = 0; i < data.tasks.length; i++) {
    if (!document.getElementById(`tp-chk-${i}`).checked) continue;
    const title = document.getElementById(`tp-title-${i}`).value.trim();
    if (!title) continue;
    const res = await apiFetch('/api/notes', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        content: title, status: 'todo', priority: data.tasks[i].priority,
        due_date: document.getElementById(`tp-due-${i}`).value || null,
        cliente: data.cliente || null, project: data.project || null,
        assignee: data.tasks[i].assignee || null,
      }),
    });
    if (res.ok) created++;
  }
  document.getElementById('task-proposals-modal')?.remove();
  toast(`${created} attività create`, 'success');
  loadNotes(); if (activeTab === 'activity') loadActivity();
}

function renderActivity(data) {
  const list = document.getElementById('activity-list');
  const today = window.NOTED_BOOT.today;
  const hidden = _loadHidden();

  const sections = [
    { key: 'overdue', title: '⚠️ In ritardo', emptyOk: true },
    { key: 'due_soon', title: '📅 In scadenza', emptyOk: true },
    { key: 'starting_today', title: '🚀 Iniziano oggi', emptyOk: true },
    { key: 'no_date', title: '· Senza data', emptyOk: true },
  ];

  const totalVisible = sections.reduce((sum, s) => sum + (data[s.key] || []).filter(n => !hidden.has(n.id)).length, 0);
  if (!totalVisible) {
    list.innerHTML = `<div class="empty">Niente in ritardo, in scadenza, in partenza oggi o senza data. 🎉</div>`;
    return;
  }

  list.innerHTML = sections.map(s => {
    const notes = (data[s.key] || []).filter(n => !hidden.has(n.id));
    if (!notes.length) return '';
    return `
      <div class="section-header" style="margin-top:14px;">
        <span class="section-title" style="font-size:0.78rem;">${s.title}</span>
        <span class="count-badge">${notes.length}</span>
      </div>
      ${notes.map(n => _noteCardHtml(n, today)).join('')}
    `;
  }).join('');
}

function renderFilterBar() {
  const bar = document.getElementById('filter-bar');
  if (!activeTag && !activeProject) { bar.style.display = 'none'; return; }
  bar.style.display = 'flex';
  bar.innerHTML = '';
  if (activeTag) bar.innerHTML += `<span class="filter-chip">#${escHtml(activeTag)} <button onclick="clearFilter('tag')">✕</button></span>`;
  if (activeProject) bar.innerHTML += `<span class="filter-chip">${escHtml(activeProject)} <button onclick="clearFilter('project')">✕</button></span>`;
}

function filterBy(type, value) {
  if (type === 'tag') activeTag = value;
  else activeProject = value;
  loadNotes();
}

function clearFilter(type) {
  if (type === 'tag') activeTag = null;
  else activeProject = null;
  loadNotes();
}

// ── Add note ──────────────────────────────────────────────────────────────────
const textarea = document.getElementById('note-input');

textarea.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    document.getElementById('add-form').requestSubmit();
  }
  // auto-resize
  setTimeout(() => { textarea.style.height = 'auto'; textarea.style.height = textarea.scrollHeight + 'px'; }, 0);
});

// ── Inserimento rapido: #progetto @persona !alta venerdì … ────────────────────
async function quickParse(text) {
  try {
    const res = await apiFetch('/api/quick-parse', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({text}),
    });
    return res.ok ? await res.json() : null;
  } catch { return null; }
}

function _fmtDay(iso) {
  const d = new Date(iso + 'T00:00:00');
  return d.toLocaleDateString('it-IT', {weekday: 'short', day: '2-digit', month: '2-digit'});
}

const _STATUS_IT = {todo: 'da fare', wip: 'in corso', waiting: 'in attesa', blocked: 'bloccato', done: 'fatto'};

function _quickChips(q) {
  const chip = (t, extra = '') => `<span class="count-badge" style="padding:3px 9px;${extra}">${t}</span>`;
  const isNew = 'color:var(--accent);';
  const chips = [];
  if (q.cliente) chips.push(chip(`🏢 ${escHtml(q.cliente)}${q.new_cliente ? ' · nuovo' : ''}`, q.new_cliente ? isNew : ''));
  if (q.project) chips.push(chip(`📁 ${escHtml(q.project)}${q.new_project ? ' · nuovo' : ''}`, q.new_project ? isNew : ''));
  if (q.assignee) chips.push(chip('👤 ' + q.assignee.split(',').map(a => '@' + escHtml(a)).join(' ')));
  if (q.start_date) chips.push(chip(`🚀 ${_fmtDay(q.start_date)}`));
  if (q.due_date) chips.push(chip(`📅 ${_fmtDay(q.due_date)}`));
  if (q.followup_date) chips.push(chip(`🔔 sollecito ${_fmtDay(q.followup_date)}`));
  if (q.recurrence) chips.push(chip(`🔁 ${escHtml(q.recurrence_label || q.recurrence)}`, 'color:var(--accent);'));
  if (q.priority) chips.push(chip(`❗ ${q.priority === 'high' ? 'alta' : q.priority === 'low' ? 'bassa' : 'media'}`));
  chips.push(chip(q.status ? `▶ ${_STATUS_IT[q.status] || q.status}` : '📝 appunto'));
  (q.warnings || []).forEach(w => chips.push(chip('⚠️ ' + escHtml(w), 'color:var(--red);')));
  return chips.join('');
}

let _quickTimer = null, _quickSeq = 0;
function updateQuickPreview() {
  clearTimeout(_quickTimer);
  const box = document.getElementById('quick-preview');
  const text = textarea.value.trim();
  if (!text) { box.style.display = 'none'; return; }
  _quickTimer = setTimeout(async () => {
    const seq = ++_quickSeq;
    const q = await quickParse(text);
    if (seq !== _quickSeq) return;              // risposta superata da una digitazione più recente
    if (!q || !q.recognized) { box.style.display = 'none'; return; }
    box.innerHTML = _quickChips(q);
    box.style.display = 'flex';
  }, 250);
}
textarea.addEventListener('input', updateQuickPreview);

// Applica quanto riconosciuto ai campi del modulo: i campi già compilati a mano vincono sempre.
let _quickRecurrence = null;
let _quickFollowup = null;   // il modulo non ha un campo sollecito: la data riconosciuta viaggia da qui
function _applyQuick(q) {
  _quickFollowup = q.followup_date || null;
  _quickRecurrence = q.recurrence || null;
  const setIfEmpty = (id, v) => { const el = document.getElementById(id); if (v && !el.value.trim()) el.value = v; };
  setIfEmpty('note-cliente', q.cliente);
  setIfEmpty('note-project', q.project);
  setIfEmpty('note-start', q.start_date);
  setIfEmpty('note-due', q.due_date);
  setIfEmpty('note-status', q.status);
  if (q.assignee) {
    const el = document.getElementById('note-assignee');
    el.value = _mergeAssignees(el.value, q.assignee.split(','));
  }
  const prio = document.getElementById('note-priority');
  if (q.priority && prio.value === 'medium') prio.value = q.priority;
  return q.content;
}

document.getElementById('add-form').addEventListener('submit', async e => {
  e.preventDefault();
  let content = textarea.value.trim();
  if (!content) return;
  _quickFollowup = null; _quickRecurrence = null;   // mai riusare i valori di un invio precedente fallito
  const quick = await quickParse(content);
  if (quick && quick.recognized) content = _applyQuick(quick);

  const btn = document.getElementById('add-btn');
  btn.disabled = true;

  // ── LLM enhance step ──────────────────────────────────────────────────────
  if (llmActive) {
    btn.textContent = '🦙 Elaboro…';
    try {
      const llmRes = await fetch('/api/notes/enhance', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content }),
      });
      if (llmRes.ok) {
        const enhanced = await llmRes.json();
        content = enhanced.content || content;
        if (enhanced.tags)    document.getElementById('note-tag').value     = enhanced.tags;
        if (enhanced.project) document.getElementById('note-project').value = enhanced.project;
        if (enhanced.priority) {
          const sel = document.getElementById('note-priority');
          if ([...sel.options].some(o => o.value === enhanced.priority))
            sel.value = enhanced.priority;
        }
        if (enhanced.status) {
          const sel = document.getElementById('note-status');
          if ([...sel.options].some(o => o.value === enhanced.status))
            sel.value = enhanced.status;
        }
        textarea.value = content;
      } else {
        const err = await llmRes.json().catch(() => ({}));
        toast(`🦙 ${err.detail || 'Ollama non disponibile'} — salvo nota originale`, 'error');
      }
    } catch {
      toast('🦙 Ollama non raggiungibile — salvo nota originale', 'error');
    }
  }

  btn.textContent = '⏳ Salvo…';

  try {
    const res = await apiFetch('/api/notes', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        content,
        tags: normalizeTags(document.getElementById('note-tag').value),
        cliente: document.getElementById('note-cliente').value.trim() ? normalizeProject(document.getElementById('note-cliente').value) : null,
        project: document.getElementById('note-project').value.trim() ? normalizeProject(document.getElementById('note-project').value) : null,
        assignee: _mergeAssignees(document.getElementById('note-assignee').value, _extractMentions(content)) || null,
        priority: document.getElementById('note-priority').value,
        start_date: document.getElementById('note-start').value || null,
        due_date: document.getElementById('note-due').value || null,
        followup_date: _quickFollowup,
        recurrence: _quickRecurrence,
        status: document.getElementById('note-status').value || null,
        ..._resolveStreamLink(document.getElementById('note-stream').value),
      })
    });
    if (!res.ok) throw new Error();
    const newNote = await res.json();
    if (newNote.warnings && newNote.warnings.length) toast('⚠️ ' + newNote.warnings.join(' · '), 'error');
    _quickFollowup = null; _quickRecurrence = null;
    textarea.value = '';
    textarea.style.height = 'auto';
    document.getElementById('quick-preview').style.display = 'none';
    document.getElementById('note-tag').value = '';
    document.getElementById('note-cliente').value = '';
    document.getElementById('note-project').value = '';
    document.getElementById('note-stream').value = '';
    document.getElementById('note-assignee').value = '';
    document.getElementById('note-start').value = '';
    document.getElementById('note-due').value = '';
    document.getElementById('note-priority').value = 'medium';
    document.getElementById('note-status').value = '';
    if (_pendingFiles.length) await _uploadPendingFiles(newNote.id);
    await loadNotes();
    if (window.innerWidth <= 768) closeNoteSheet();
  } catch {
    toast('Errore nel salvataggio', 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = '+ Aggiungi';
  }
});

// ── Delete note ───────────────────────────────────────────────────────────────
async function deleteNote(id) {
  const card = document.querySelector(`[data-id="${id}"]`);
  if (card) card.style.opacity = '0.4';
  try {
    const res = await apiFetch(`/api/notes/${id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error();
    await reloadActiveView();
    toast('Nota eliminata');
  } catch {
    if (card) card.style.opacity = '1';
    toast('Errore nella cancellazione', 'error');
  }
}

// ── Inline edit ──────────────────────────────────────────────────────────────
const STATUS_CYCLE = [null, 'todo', 'wip', 'waiting', 'blocked', 'done'];

// .textContent ignora i confini di blocco (<div>/<br>) che il browser crea
// incollando testo multi-riga o con Maiusc+Invio in un contenteditable —
// risultato: tutto finisce su una riga sola. .innerText rispetta invece il
// rendering (va a capo dove il testo lo mostra), quindi preserva le righe.
function _editableText(el) {
  return (el.innerText !== undefined ? el.innerText : el.textContent).trim();
}

function startEdit(el, noteId) {
  if (el.contentEditable === 'true') return;
  const original = _editableText(el);
  el.contentEditable = 'true';
  el.focus();

  // place cursor at end
  const range = document.createRange();
  range.selectNodeContents(el);
  range.collapse(false);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);

  // Incolla come testo semplice preservando gli a capo (niente formattazione
  // rich-text, niente <div> annidati che comunque textContent perderebbe).
  el.onpaste = e => {
    e.preventDefault();
    const text = (e.clipboardData || window.clipboardData).getData('text/plain');
    document.execCommand('insertText', false, text);
  };

  async function save() {
    el.contentEditable = 'false';
    const newContent = _editableText(el);
    if (!newContent || newContent === original) { el.textContent = original; return; }
    try {
      const mentions = _extractMentions(newContent);
      const patch = { content: newContent };
      if (mentions.length) {
        // Find current assignee from rendered badge if present
        const noteEl = el.closest('[data-id]');
        const curAssignee = noteEl?.querySelector('.assignee-badge:not(.assignee-empty)')?.textContent?.replace(/^@/,'').trim() || '';
        const merged = _mergeAssignees(curAssignee, mentions);
        if (merged) patch.assignee = merged;
      }
      await patchNote(noteId, patch);
      toast('Nota aggiornata', 'success');
      await reloadActiveView();
    } catch {
      el.textContent = original;
      toast('Errore salvataggio', 'error');
    }
  }

  el.onblur = save;
  el.onkeydown = e => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); el.blur(); }
    if (e.key === 'Escape') { el.textContent = original; el.contentEditable = 'false'; }
  };
}

async function cycleStatus(noteId, currentStatus) {
  const idx = STATUS_CYCLE.indexOf(currentStatus || null);
  const next = STATUS_CYCLE[(idx + 1) % STATUS_CYCLE.length];
  try {
    const updated = await patchNote(noteId, { status: next === null ? '' : next });
    if (updated.next_occurrence) toast(`🔁 Fatto. Prossima: ${updated.next_occurrence.due_date}`, 'success');
    else toast(next ? `Stato: ${next}` : 'Stato rimosso');
    await reloadActiveView();
  } catch { toast('Errore aggiornamento stato', 'error'); }
}

const PRIORITY_CYCLE = ['low', 'medium', 'high'];

async function cyclePriority(noteId, currentPriority) {
  const idx = PRIORITY_CYCLE.indexOf(currentPriority);
  const next = PRIORITY_CYCLE[(idx + 1) % PRIORITY_CYCLE.length];
  try {
    await patchNote(noteId, { priority: next });
    toast(`Priorità: ${next}`);
    await reloadActiveView();
  } catch { toast('Errore aggiornamento priorità', 'error'); }
}

function editDue(el, noteId, currentDue) {
  // replace the span with a date input inline
  const input = document.createElement('input');
  input.type = 'date';
  input.value = currentDue || '';
  input.style.cssText = 'background:var(--surface2);border:1px solid var(--accent);border-radius:6px;color:var(--text);font-size:0.72rem;padding:1px 6px;outline:none;width:130px;';
  el.replaceWith(input);
  input.focus();

  async function save() {
    const val = input.value;
    try {
      await patchNote(noteId, { due_date: val || '' });
      toast(val ? `Scadenza: ${val}` : 'Scadenza rimossa');
    } catch { toast('Errore aggiornamento scadenza', 'error'); }
    await reloadActiveView();
  }
  input.onblur = save;
  input.onkeydown = e => {
    if (e.key === 'Enter') input.blur();
    if (e.key === 'Escape') { input.onblur = null; reloadActiveView(); }
  };
}

// ── Meeting: partecipanti, appunti, decisioni, azioni ──────────────────────────
let _meetingRawNotes = null;   // testo degli appunti prima della strutturazione AI (per ripristinarlo)

async function openMeeting(noteId, defaults) {
  document.getElementById('meeting-modal')?.remove();
  let m = {title: '', participants: [], notes: '', decisions: [], actions: []};
  let cliente = (defaults && defaults.cliente) || document.getElementById('note-cliente')?.value.trim() || '';
  let project = (defaults && defaults.project) || document.getElementById('note-project')?.value.trim() || '';
  if (noteId) {
    const res = await apiFetch(`/api/meeting/${noteId}`);
    if (!res.ok) { toast('Meeting non trovato', 'error'); return; }
    const data = await res.json();
    m = data.meeting; cliente = data.note.cliente || ''; project = data.note.project || '';
  }
  _meetingRawNotes = null;
  const today = new Date().toISOString().slice(0, 10);
  const field = (id, label, value, extra = '') => `
    <label style="display:flex;flex-direction:column;gap:3px;font-size:0.7rem;color:var(--text-dim);text-transform:uppercase;letter-spacing:0.04em;${extra}">${label}
      <input class="gantt-input" id="${id}" value="${escHtml(value)}" autocomplete="off" style="text-transform:none;letter-spacing:0;font-size:0.85rem;"></label>`;
  const area = (id, label, value, rows, hint) => `
    <label style="display:flex;flex-direction:column;gap:3px;font-size:0.7rem;color:var(--text-dim);text-transform:uppercase;letter-spacing:0.04em;margin-top:10px;">
      <span>${label} <span style="text-transform:none;letter-spacing:0;color:var(--text-dim);opacity:.8;">${hint || ''}</span></span>
      <textarea id="${id}" rows="${rows}" style="text-transform:none;letter-spacing:0;background:var(--surface2);border:1px solid var(--border);border-radius:8px;color:var(--text);font-family:inherit;font-size:0.85rem;line-height:1.5;padding:8px 10px;resize:vertical;">${escHtml(value)}</textarea></label>`;
  const overlay = document.createElement('div');
  overlay.id = 'meeting-modal';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.55);display:flex;align-items:center;justify-content:center;z-index:2000;';
  overlay.onmousedown = (e) => { if (e.target === overlay) overlay.dataset.close = '1'; else delete overlay.dataset.close; };
  overlay.onclick = (e) => { if (e.target === overlay && overlay.dataset.close) overlay.remove(); };
  overlay.innerHTML = `
    <div style="background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:20px;max-width:720px;width:95%;max-height:94vh;overflow-y:auto;">
      <div style="display:flex;align-items:center;margin-bottom:12px;">
        <span style="font-weight:700;">📝 ${noteId ? 'Meeting' : 'Nuovo meeting'}</span>
        <button onclick="document.getElementById('meeting-modal').remove()" style="margin-left:auto;background:none;border:none;color:var(--text-muted);font-size:1.1rem;cursor:pointer;">✕</button>
      </div>
      <div style="display:grid;grid-template-columns:2fr 1fr;gap:10px;">
        ${field('mt-title', 'Titolo', m.title === 'Meeting' && !noteId ? '' : m.title)}
        <label style="display:flex;flex-direction:column;gap:3px;font-size:0.7rem;color:var(--text-dim);text-transform:uppercase;letter-spacing:0.04em;">Data
          <input class="gantt-input" type="date" id="mt-date" value="${today}" ${noteId ? 'disabled title="La data del meeting non si cambia"' : ''}></label>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr 1.4fr;gap:10px;margin-top:10px;">
        <label style="display:flex;flex-direction:column;gap:3px;font-size:0.7rem;color:var(--text-dim);text-transform:uppercase;letter-spacing:0.04em;">Cliente
          <input class="gantt-input" id="mt-cliente" list="cliente-datalist" value="${escHtml(cliente)}" autocomplete="off" oninput="_refreshProjectDatalist()" style="font-size:0.85rem;"></label>
        <label style="display:flex;flex-direction:column;gap:3px;font-size:0.7rem;color:var(--text-dim);text-transform:uppercase;letter-spacing:0.04em;">Progetto
          <input class="gantt-input" id="mt-project" list="project-datalist" value="${escHtml(project)}" autocomplete="off" onfocus="_refreshProjectDatalist()" style="font-size:0.85rem;"></label>
        ${field('mt-people', 'Partecipanti', m.participants.join(', '))}
      </div>
      ${area('mt-notes', 'Appunti', m.notes, 8, '(anche disordinati: incolla tutto qui)')}
      <div style="display:flex;gap:8px;align-items:center;margin:6px 0 0;">
        <button class="gantt-btn-sm" id="mt-ai-btn" onclick="meetingStructureAI()" title="Divide gli appunti in decisioni, azioni e partecipanti con l'AI locale: la proposta si rivede prima di salvare">✨ Struttura con AI</button>
        <button class="gantt-btn-sm" id="mt-undo-btn" onclick="meetingUndoAI()" style="display:none;">↩ Ripristina il testo originale</button>
      </div>
      ${area('mt-decisions', '📌 Decisioni', m.decisions.join('\n'), 3, '(una per riga)')}
      ${area('mt-actions', '✅ Azioni', m.actions.join('\n'), 3, '(una per riga — @persona, !alta, venerdì funzionano)')}
      <div style="display:flex;gap:8px;margin-top:16px;flex-wrap:wrap;">
        <button class="gantt-btn" style="width:auto;padding:6px 16px;" onclick="saveMeeting(${noteId || 'null'}, false)">Salva</button>
        <button class="gantt-btn" style="width:auto;padding:6px 16px;" onclick="saveMeeting(${noteId || 'null'}, true)" title="Salva e propone un'attività per ogni azione (da confermare)">Salva e crea attività dalle azioni</button>
        <button class="gantt-btn-sm" onclick="document.getElementById('meeting-modal').remove()">Annulla</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);
  document.getElementById(noteId ? 'mt-notes' : 'mt-title').focus();
}

async function meetingStructureAI() {
  const notes = document.getElementById('mt-notes');
  const text = notes.value.trim();
  if (!text) { toast('Scrivi o incolla prima gli appunti', 'info'); return; }
  const btn = document.getElementById('mt-ai-btn');
  btn.textContent = '⏳ Elaboro…'; btn.disabled = true;
  try {
    const res = await apiFetch('/api/meeting/structure', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({text}),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Errore');
    _meetingRawNotes = notes.value;                          // si può sempre tornare indietro
    notes.value = data.notes;
    const merge = (id, items) => {                           // aggiunge, non sovrascrive ciò che c'è già
      const el = document.getElementById(id);
      const have = el.value.split('\n').map(l => l.trim()).filter(Boolean);
      el.value = [...have, ...items.filter(i => !have.includes(i))].join('\n');
    };
    merge('mt-decisions', data.decisions);
    merge('mt-actions', data.actions);
    const people = document.getElementById('mt-people');
    if (!people.value.trim() && data.participants.length) people.value = data.participants.join(', ');
    document.getElementById('mt-undo-btn').style.display = '';
    toast('Proposta pronta: controlla decisioni e azioni prima di salvare', 'success');
  } catch (e) { toast(e.message || 'AI non disponibile', 'error'); }
  finally { btn.textContent = '✨ Struttura con AI'; btn.disabled = false; }
}

function meetingUndoAI() {
  if (_meetingRawNotes === null) return;
  document.getElementById('mt-notes').value = _meetingRawNotes;     // decisioni/azioni proposte restano modificabili a mano
  _meetingRawNotes = null;
  document.getElementById('mt-undo-btn').style.display = 'none';
}

async function saveMeeting(noteId, thenTasks) {
  const v = id => document.getElementById(id).value;
  const body = {
    title: v('mt-title'), participants: v('mt-people'), notes: v('mt-notes'),
    decisions: v('mt-decisions'), actions: v('mt-actions'),
    cliente: v('mt-cliente').trim() || null, project: v('mt-project').trim() || null,
    created_on: noteId ? null : v('mt-date'),
  };
  const res = await apiFetch(noteId ? `/api/meeting/${noteId}` : '/api/meeting', {
    method: noteId ? 'PUT' : 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
  });
  if (!res.ok) { toast((await res.json().catch(() => ({}))).detail || 'Errore salvataggio', 'error'); return; }
  const note = await res.json();
  document.getElementById('meeting-modal').remove();
  toast('Meeting salvato — lo trovi in Clienti', 'success');
  if (thenTasks) await meetingActionsToTasks(note);
  reloadActiveView();
}

// Un'attività proposta per ogni azione; la sintassi rapida (@persona !alta venerdì) viene interpretata.
async function meetingActionsToTasks(note) {
  const actions = note.meeting ? (await (await apiFetch(`/api/meeting/${note.id}`)).json()).meeting.actions : [];
  if (!actions.length) { toast('Nessuna azione da trasformare in attività', 'info'); return; }
  const parsed = await Promise.all(actions.map(a => quickParse(a)));
  const tasks = actions.map((a, i) => {
    const q = parsed[i] && parsed[i].recognized ? parsed[i] : null;
    return {title: q ? q.content : a, due_date: q ? q.due_date : null,
            priority: (q && q.priority) || 'medium', assignee: q ? q.assignee : null};
  });
  _showTaskProposals(note.id, {tasks, cliente: note.cliente, project: note.project,
    hint: `Una per ogni azione del meeting "${note.meeting.title}".`});
}

// ── Pulizia dei task fermi: la vista mostra, tu decidi ─────────────────────────
async function openCleanup() {
  document.getElementById('cleanup-modal')?.remove();
  const overlay = document.createElement('div');
  overlay.id = 'cleanup-modal';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.55);display:flex;align-items:center;justify-content:center;z-index:2000;';
  overlay.onmousedown = (e) => { if (e.target === overlay) overlay.dataset.close = '1'; else delete overlay.dataset.close; };
  overlay.onclick = (e) => { if (e.target === overlay && overlay.dataset.close) overlay.remove(); };
  overlay.innerHTML = `
    <div style="background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:20px;max-width:760px;width:95%;max-height:92vh;display:flex;flex-direction:column;">
      <div style="display:flex;align-items:center;gap:10px;margin-bottom:4px;">
        <span style="font-weight:700;">🧹 Task fermi</span>
        <span class="count-badge" id="cleanup-count">…</span>
        <button class="gantt-btn-sm" onclick="loadCleanup()" title="Ricarica l'elenco">↻</button>
        <button onclick="document.getElementById('cleanup-modal').remove(); reloadActiveView();" style="margin-left:auto;background:none;border:none;color:var(--text-muted);font-size:1.1rem;cursor:pointer;">✕</button>
      </div>
      <div style="font-size:0.72rem;color:var(--text-muted);margin-bottom:10px;line-height:1.45;">
        Task aperti che non tocchi da oltre 7 giorni. <strong>Non cambia nulla finché non scegli tu</strong>:
        "Ancora attivo" li toglie da qui per un'altra settimana, "Rimanda" li fa tornare in Oggi alla data scelta.</div>
      <div id="cleanup-list" style="overflow-y:auto;"></div>
    </div>`;
  document.body.appendChild(overlay);
  await loadCleanup();
}

async function loadCleanup() {
  const box = document.getElementById('cleanup-list');
  if (!box) return;
  try {
    const res = await apiFetch('/api/stale');
    renderCleanup(await res.json());
  } catch { box.innerHTML = '<div class="empty">Errore nel caricamento.</div>'; }
}

function _cleanupRowHtml(n) {
  const badge = (t, extra = '') => `<span class="count-badge" style="${extra}">${t}</span>`;
  const meta = [
    badge(`💤 fermo da ${n.idle_days} giorni`, 'color:var(--yellow);'),
    n.cliente ? badge('🏢 ' + escHtml(n.cliente)) : '', n.project ? badge(escHtml(n.project)) : '',
    n.status ? badge(STATUS_LABEL[n.status] || n.status) : '',
    n.due_date ? badge('📅 ' + n.due_date, n.due_date < window.NOTED_BOOT.today ? 'color:var(--red);' : '') : '',
    n.followup_date ? badge('🔔 ' + n.followup_date, 'color:var(--yellow);') : '',
  ].filter(Boolean).join(' ');
  const btn = (label, call, title = '') => `<button class="gantt-btn-sm" onclick="${call}" ${title ? `title="${escHtml(title)}"` : ''}>${label}</button>`;
  return `
    <div id="cl-${n.id}" style="border:1px solid var(--border);border-radius:8px;padding:10px 12px;margin-bottom:8px;background:var(--surface2);">
      <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;font-size:0.72rem;">${meta}<span style="margin-left:auto;color:var(--text-dim);">#${n.id}</span></div>
      <div style="font-size:0.9rem;margin:6px 0 2px;line-height:1.4;">${escHtml(n.content)}</div>
      ${n.last_update ? `<div style="font-size:0.74rem;color:var(--text-muted);">💬 ${escHtml(n.last_update)}</div>` : ''}
      <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-top:8px;">
        ${btn('✓ Ancora attivo', `cleanupAction(${n.id}, 'active')`, 'Lo segni come rivisto oggi: esce da questo elenco per un\'altra settimana')}
        <span style="font-size:0.7rem;color:var(--text-dim);margin-left:4px;">Rimanda</span>
        ${btn('+3 gg', `cleanupAction(${n.id}, 'snooze', 3)`, 'Torna in Oggi tra 3 giorni')}
        ${btn('+1 sett', `cleanupAction(${n.id}, 'snooze', 7)`)}
        ${btn('+2 sett', `cleanupAction(${n.id}, 'snooze', 14)`)}
        <span style="margin-left:auto;display:flex;gap:6px;">
          ${btn('💬 Aggiorna', `openUpdates(${n.id})`, 'Scrivi un aggiornamento nel diario del task')}
          ${btn('✔ Chiudi', `cleanupAction(${n.id}, 'done')`, 'Segnalo come completato')}
          ${btn('🗑', `cleanupAction(${n.id}, 'delete')`, 'Elimina il task (chiede conferma)')}
        </span>
      </div>
    </div>`;
}

function renderCleanup(rows) {
  const box = document.getElementById('cleanup-list');
  document.getElementById('cleanup-count').textContent = rows.length;
  box.innerHTML = rows.length ? rows.map(_cleanupRowHtml).join('')
    : '<div class="empty" style="padding:30px 0;">Tutto in ordine: nessun task fermo. 🎉</div>';
}

function _cleanupRowDone(noteId) {
  document.getElementById(`cl-${noteId}`)?.remove();
  const left = document.querySelectorAll('#cleanup-list [id^="cl-"]').length;
  document.getElementById('cleanup-count').textContent = left;
  if (!left) renderCleanup([]);
}

async function cleanupAction(noteId, action, days) {
  try {
    if (action === 'delete') {
      const row = document.querySelector(`#cl-${noteId} div[style*="font-size:0.9rem"]`);
      if (!await showConfirm('Eliminare il task?', `<strong>${escHtml(row ? row.textContent : 'Task #' + noteId)}</strong><br>Verranno eliminati anche i suoi aggiornamenti. Non si può annullare.`)) return;
      const res = await apiFetch(`/api/notes/${noteId}`, { method: 'DELETE' });
      if (!res.ok) throw new Error('Eliminazione non riuscita');
      toast('Task eliminato');
    } else if (action === 'active') {
      const res = await apiFetch(`/api/notes/${noteId}/touch`, { method: 'POST' });
      if (!res.ok) throw new Error('Errore');
      toast('Ok: lo riguardi tra una settimana');
    } else if (action === 'snooze') {
      const d = new Date(); d.setDate(d.getDate() + days);
      const iso = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
      await patchNote(noteId, { followup_date: iso });
      toast(`Te lo ripropongo il ${iso}`);
    } else if (action === 'done') {
      const updated = await patchNote(noteId, { status: 'done' });
      toast(updated.next_occurrence ? `🔁 Fatto. Prossima: ${updated.next_occurrence.due_date}` : 'Task completato', 'success');
    }
    _cleanupRowDone(noteId);
  } catch (e) { toast(e.message || 'Errore', 'error'); }
}

// ── Aggiornamenti datati sul task (diario) ─────────────────────────────────────
function _fmtDateTime(iso) {
  const d = new Date(iso);   // il server salva in UTC: il browser converte nell'ora locale
  return d.toLocaleString('it-IT', {day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit'});
}

async function openUpdates(noteId) {
  document.getElementById('updates-modal')?.remove();
  const label = (document.querySelector(`[data-id="${noteId}"] .note-content, [data-id="${noteId}"] .board-card-content`)?.textContent || `Task #${noteId}`).trim();
  const overlay = document.createElement('div');
  overlay.id = 'updates-modal';
  overlay.dataset.noteId = noteId;
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.55);display:flex;align-items:center;justify-content:center;z-index:2000;';
  overlay.onclick = (e) => { if (e.target === overlay) overlay.remove(); };
  overlay.innerHTML = `
    <div style="background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:20px;max-width:620px;width:94%;max-height:90vh;display:flex;flex-direction:column;">
      <div style="display:flex;align-items:flex-start;gap:10px;margin-bottom:10px;">
        <div><div style="font-size:0.7rem;color:var(--text-dim);text-transform:uppercase;letter-spacing:0.05em;">Aggiornamenti</div>
        <div style="font-weight:700;line-height:1.35;">${escHtml(label)}</div></div>
        <button onclick="document.getElementById('updates-modal').remove()" style="margin-left:auto;background:none;border:none;color:var(--text-muted);font-size:1.1rem;cursor:pointer;">✕</button>
      </div>
      <textarea id="upd-input" rows="2" placeholder="Cosa è successo? (Invio per salvare, Maiusc+Invio per andare a capo)"
        style="width:100%;box-sizing:border-box;background:var(--surface2);border:1px solid var(--border);border-radius:8px;color:var(--text);font-family:inherit;font-size:0.85rem;padding:8px 10px;resize:vertical;"
        onkeydown="if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();addUpdate(${noteId});}"></textarea>
      <div style="font-size:0.68rem;color:var(--text-dim);margin:4px 0 10px;line-height:1.45;">
        Per cambiare anche il task: <code>/wip</code> <code>/attesa</code> <code>/bloccato</code> <code>/fatto</code> e <code>sollecito 18/11</code>
        — es. <em>/wip sollecito 18/11 chiedere conferma a Stefania</em>. Il resto è solo testo.</div>
      <div id="upd-list" style="overflow-y:auto;min-height:60px;"></div>
    </div>`;
  document.body.appendChild(overlay);
  document.getElementById('upd-input').focus();
  await loadUpdates(noteId);
}

async function loadUpdates(noteId) {
  const box = document.getElementById('upd-list');
  if (!box) return;
  try {
    const res = await apiFetch(`/api/notes/${noteId}/updates`);
    const ups = await res.json();
    box.innerHTML = ups.length ? ups.map(u => `
      <div id="upd-${u.id}" style="border-left:2px solid var(--accent);padding:2px 0 2px 10px;margin:0 0 10px;">
        <div style="font-size:0.68rem;color:var(--text-dim);display:flex;gap:8px;align-items:center;">
          <span>${escHtml(_fmtDateTime(u.created_at))}</span>
          <span style="margin-left:auto;display:flex;gap:6px;">
            <button class="hide-btn" style="opacity:1" onclick="editUpdate(${u.id},${noteId})" title="Modifica">✎</button>
            <button class="delete-btn" style="opacity:0.6" onclick="deleteUpdate(${u.id},${noteId})" title="Elimina">✕</button></span>
        </div>
        <div class="upd-text" style="font-size:0.85rem;line-height:1.5;white-space:pre-wrap;">${escHtml(u.content)}</div>
      </div>`).join('') : '<div class="empty">Nessun aggiornamento. Scrivi qui sopra il primo.</div>';
  } catch { box.innerHTML = '<div class="empty">Errore nel caricamento.</div>'; }
}

async function addUpdate(noteId) {
  const input = document.getElementById('upd-input');
  const text = input.value.trim();
  if (!text) return;
  input.disabled = true;
  try {
    const res = await apiFetch(`/api/notes/${noteId}/updates`, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({content: text}),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Errore');
    input.value = '';
    if (data.changes.length) toast(`Task aggiornato — ${data.changes.join(' · ')}`, 'success');
    if (data.next_occurrence) toast(`🔁 Fatto. Prossima: ${data.next_occurrence.due_date}`, 'success');
    await loadUpdates(noteId);
    reloadActiveView();                       // la scheda mostra subito l'ultimo aggiornamento
    if (document.getElementById('cleanup-modal')) loadCleanup();   // un task aggiornato non è più fermo
  } catch (e) { toast(e.message || 'Errore salvataggio aggiornamento', 'error'); }
  finally { input.disabled = false; input.focus(); }
}

function editUpdate(updateId, noteId) {
  const row = document.getElementById(`upd-${updateId}`);
  const textEl = row.querySelector('.upd-text');
  const area = document.createElement('textarea');
  area.value = textEl.textContent;
  area.rows = 2;
  area.style.cssText = 'width:100%;box-sizing:border-box;background:var(--surface2);border:1px solid var(--accent);border-radius:6px;color:var(--text);font-family:inherit;font-size:0.85rem;padding:6px 8px;';
  textEl.replaceWith(area);
  area.focus();
  let cancelled = false;
  area.onblur = async () => {
    if (cancelled) return;
    const val = area.value.trim();
    if (val && val !== textEl.textContent) {
      const res = await apiFetch(`/api/updates/${updateId}`, {
        method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({content: val}),
      });
      if (!res.ok) toast('Errore modifica', 'error');
      reloadActiveView();
    }
    loadUpdates(noteId);
  };
  area.onkeydown = e => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); area.blur(); }
    if (e.key === 'Escape') { cancelled = true; loadUpdates(noteId); }
  };
}

async function deleteUpdate(updateId, noteId) {
  if (!await showConfirm('Eliminare l\'aggiornamento?', 'Il testo del task non viene toccato.')) return;
  const res = await apiFetch(`/api/updates/${updateId}`, {method: 'DELETE'});
  if (!res.ok) { toast('Errore eliminazione', 'error'); return; }
  await loadUpdates(noteId);
  reloadActiveView();
}

const RECURRENCE_PRESETS = [
  ['', 'Nessuna (task singolo)'], ['daily', 'Ogni giorno'], ['weekdays', 'Ogni giorno feriale (lun–ven)'],
  ['weekly', 'Ogni settimana'], ['every:2:weeks', 'Ogni 2 settimane'], ['monthly', 'Ogni mese'],
  ['monthend', 'Ogni fine mese'], ['every:3:months', 'Ogni 3 mesi'], ['yearly', 'Ogni anno'],
  ['weekly:0', 'Ogni lunedì'], ['weekly:1', 'Ogni martedì'], ['weekly:2', 'Ogni mercoledì'],
  ['weekly:3', 'Ogni giovedì'], ['weekly:4', 'Ogni venerdì'],
];

function editRecurrence(noteId, current) {
  document.getElementById('recurrence-modal')?.remove();
  const overlay = document.createElement('div');
  overlay.id = 'recurrence-modal';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.55);display:flex;align-items:center;justify-content:center;z-index:2000;';
  overlay.onclick = (e) => { if (e.target === overlay) overlay.remove(); };
  const known = RECURRENCE_PRESETS.some(([v]) => v === (current || ''));
  const options = RECURRENCE_PRESETS.map(([v, l]) => `
    <label style="display:flex;gap:8px;align-items:center;padding:4px 2px;cursor:pointer;font-size:0.85rem;">
      <input type="radio" name="rec-rule" value="${v}" ${v === (current || '') ? 'checked' : ''}> ${l}</label>`).join('');
  overlay.innerHTML = `
    <div style="background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:20px;max-width:380px;width:90%;max-height:85vh;overflow-y:auto;">
      <div style="font-weight:700;margin-bottom:4px;">🔁 Ricorrenza</div>
      <div style="font-size:0.72rem;color:var(--text-muted);margin-bottom:10px;line-height:1.45;">
        Quando completi il task ne nasce uno nuovo, con la scadenza successiva del calendario.
        Per fermare la serie scegli "Nessuna" o elimina il task.${known ? '' : `<br>Regola attuale personalizzata: <code>${escHtml(current)}</code>.`}</div>
      ${options}
      <div style="display:flex;gap:8px;margin-top:14px;">
        <button class="gantt-btn" style="width:auto;padding:6px 16px;" onclick="saveRecurrence(${noteId})">Salva</button>
        <button class="gantt-btn-sm" onclick="document.getElementById('recurrence-modal').remove()">Annulla</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);
}

async function saveRecurrence(noteId) {
  const val = document.querySelector('#recurrence-modal input[name="rec-rule"]:checked')?.value ?? '';
  document.getElementById('recurrence-modal').remove();
  try {
    await patchNote(noteId, { recurrence: val });
    toast(val ? 'Ricorrenza impostata' : 'Ricorrenza rimossa');
  } catch { toast('Errore aggiornamento ricorrenza', 'error'); }
  await reloadActiveView();
}

function editFollowup(el, noteId, current) {
  const input = document.createElement('input');
  input.type = 'date';
  input.value = current || '';
  input.style.cssText = 'background:var(--surface2);border:1px solid var(--accent);border-radius:6px;color:var(--text);font-size:0.72rem;padding:1px 6px;outline:none;width:130px;';
  el.replaceWith(input);
  input.focus();
  const reload = () => reloadActiveView();
  input.onblur = async () => {
    try {
      await patchNote(noteId, { followup_date: input.value || '' });
      toast(input.value ? `Sollecito: ${input.value}` : 'Sollecito rimosso');
    } catch { toast('Errore aggiornamento sollecito', 'error'); }
    await reload();
  };
  input.onkeydown = e => {
    if (e.key === 'Enter') input.blur();
    if (e.key === 'Escape') { input.onblur = null; reload(); }
  };
}

// Dopo il sollecito: rimanda di N giorni (il task resta in attesa)…
async function snoozeFollowup(noteId, days) {
  const d = new Date(); d.setDate(d.getDate() + days);
  const iso = d.getFullYear() + '-' + String(d.getMonth()+1).padStart(2,'0') + '-' + String(d.getDate()).padStart(2,'0');
  try { await patchNote(noteId, { followup_date: iso }); toast(`Te lo ripropongo il ${iso}`); }
  catch { toast('Errore', 'error'); }
  await reloadActiveView();
}

// …oppure ha risposto: il sollecito sparisce e il task torna "da fare".
async function followupAnswered(noteId) {
  try { await patchNote(noteId, { followup_date: '', status: 'todo' }); toast('Risposta ricevuta: task di nuovo da fare'); }
  catch { toast('Errore', 'error'); }
  await reloadActiveView();
}

async function patchNote(noteId, data) {
  const card = document.querySelector(`.note-item[data-id="${noteId}"]`);
  if (card) card.classList.add('saving');
  try {
    const res = await apiFetch(`/api/notes/${noteId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
    if (!res.ok) throw new Error();
    const updated = await res.json();
    if (updated.warnings && updated.warnings.length) toast('⚠️ ' + updated.warnings.join(' · '), 'error');   // assegnatario assente
    return updated;
  } finally {
    if (card) card.classList.remove('saving');
  }
}

// ── Load recap by id ─────────────────────────────────────────────────────────
async function loadRecap(id) {
  try {
    const res = await fetch(`/api/recaps/${id}`);
    if (!res.ok) throw new Error();
    const r = await res.json();
    document.getElementById('recap-content').innerHTML =
      `<div class="recap-box" id="recap-box">${renderRecap(r.summary)}</div>`;
    // highlight active item
    document.querySelectorAll('.recap-day').forEach(el => el.classList.remove('recap-day-active'));
    const row = document.getElementById(`recap-row-${id}`);
    if (row) row.classList.add('recap-day-active');
  } catch { toast('Errore caricamento recap', 'error'); }
}

// ── Delete recap ─────────────────────────────────────────────────────────────
async function deleteRecap(id) {
  const row = document.getElementById(`recap-row-${id}`);
  if (row) row.style.opacity = '0.4';
  try {
    const res = await fetch(`/api/recaps/${id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error();
    if (row) row.remove();
    toast('Recap eliminato');
  } catch {
    if (row) row.style.opacity = '1';
    toast('Errore nella cancellazione', 'error');
  }
}

// ── Auto-refresh ──────────────────────────────────────────────────────────────
function resetRefresh() {
  clearInterval(refreshTimer);
  if (isToday(currentDate)) {
    refreshTimer = setInterval(loadNotes, REFRESH_INTERVAL);
  }
}

// ── Helpers ───────────────────────────────────────────────────────────────────
function escHtml(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

// Markdown → sanitized HTML. Recap/note content can embed anything the user
// (or the AI, echoing note text back) typed, so never innerHTML the raw
// output of marked.parse() — always go through this.
// Recap: i riferimenti [N12] diventano piccole etichette #12 (come nelle risposte di "Chiedi")
function renderRecap(raw) {
  return renderMarkdown(raw).replace(/\[N(\d+)\]/g, '<sup class="ask-ref">#$1</sup>');
}

function renderMarkdown(raw) {
  const html = marked.parse(raw || '');
  return typeof DOMPurify !== 'undefined' ? DOMPurify.sanitize(html) : escHtml(raw || '');
}

function normalizeProject(raw) {
  return raw.trim().toUpperCase();
}

function normalizeTags(raw) {
  return raw
    .split(/[|;,]+/)
    .map(t => t.trim().replace(/^#+/, ''))
    .filter(t => t.length > 0)
    .map(t => {
      const parts = t.split(/[\s\-_]+/);
      return parts[0].toLowerCase() +
        parts.slice(1).map(p => p.charAt(0).toUpperCase() + p.slice(1).toLowerCase()).join('');
    })
    .join(',');
}

// ── Generate recap ────────────────────────────────────────────────────────────
async function _streamToRecapBox(url, doneLabel) {
  const dailyBtn = document.getElementById('gen-daily-btn');
  const weeklyBtn = document.getElementById('gen-weekly-btn');
  const box = document.getElementById('recap-content');

  dailyBtn.disabled = weeklyBtn.disabled = true;
  box.innerHTML = '<div class="recap-box" id="recap-box" style="color:var(--text-muted);font-size:0.82rem;min-height:60px;"></div>';
  const recapBox = document.getElementById('recap-box');

  try {
    const res = await apiFetch(url, { method: 'POST' });
    if (!res.ok) throw new Error((await res.json()).detail || 'Errore');
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let full = '';
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      full += decoder.decode(value, { stream: true });
      recapBox.innerHTML = renderRecap(full);
      recapBox.scrollIntoView({ block: 'nearest' });
    }
    toast(doneLabel, 'success');
    await refreshRecentRecaps();
  } catch(e) {
    box.innerHTML = `<div class="no-recap" style="color:var(--red)">${e.message}</div>`;
    toast(e.message, 'error');
  } finally {
    dailyBtn.disabled = weeklyBtn.disabled = false;
    dailyBtn.textContent = '🤖 Daily';
    weeklyBtn.textContent = '📅 Weekly';
  }
}

// ── Import loading modal ──────────────────────────────────────────────────────
function showImportLoading() {
  document.getElementById('confirm-title').textContent = 'Importazione in corso…';
  document.getElementById('confirm-body').innerHTML = `
    <div style="margin:12px 0 4px;">
      <div style="background:var(--surface2);border-radius:100px;height:6px;overflow:hidden;">
        <div id="import-progress-bar" style="height:100%;width:0%;background:var(--accent);border-radius:100px;transition:width 0.4s ease;"></div>
      </div>
    </div>
    <div id="import-status" style="font-size:0.78rem;color:var(--text-muted);margin-top:8px;">Caricamento file…</div>`;
  document.getElementById('confirm-buttons').style.display = 'none';
  document.getElementById('confirm-modal').classList.add('show');
  return {
    progress(pct, label) {
      document.getElementById('import-progress-bar').style.width = pct + '%';
      if (label) document.getElementById('import-status').textContent = label;
    },
    success() {
      document.getElementById('confirm-title').textContent = 'Operazione riuscita';
      document.getElementById('confirm-body').innerHTML = `
        <div style="text-align:center;padding:8px 0;">
          <div style="font-size:2rem;margin-bottom:8px;">✅</div>
          <div style="color:var(--green);font-weight:600;">Database importato correttamente.</div>
          <div style="color:var(--text-muted);font-size:0.78rem;margin-top:6px;">Ricarico l\'app…</div>
        </div>`;
    },
    close() {
      document.getElementById('confirm-modal').classList.remove('show');
      document.getElementById('confirm-buttons').style.display = '';
    }
  };
}

// Anteprima di un recap in elenco: testo pulito dal markdown (**, #, [N12], intestazioni) e dall'avviso "senza AI"
function _recapPreview(summary) {
  const text = summary.replace(/^_Riepilogo senza elaborazione AI[^\n]*_\s*/, '')
    .replace(/\[N\d+\]/g, '').replace(/[*#_`]/g, '').replace(/\s+/g, ' ').trim();
  return text.slice(0, 90);
}

async function refreshRecentRecaps() {
  try {
    const res = await apiFetch('/api/recaps/recent');
    const recaps = await res.json();
    const container = document.querySelector('.sidebar-section:last-child');
    if (!container) return;
    const list = recaps.map(r => {
      const d = new Date(r.recap_date + 'T12:00:00');
      const label = d.toLocaleDateString('it-IT', { day: '2-digit', month: 'short', year: 'numeric' });
      const time = r.created_at ? r.created_at.slice(11, 16) : '';
      const preview = _recapPreview(r.summary);
      return `
      <div class="recap-day" id="recap-row-${r.id}">
        <div class="recap-day-body" onclick="loadRecap(${r.id})">
          <div class="recap-day-date">${label} <span style="opacity:0.55">${time}</span> &mdash; ${r.notes_count} note</div>
          <div class="recap-day-preview">${escHtml(preview)}...</div>
        </div>
        <button class="recap-delete-btn" onclick="deleteRecap(${r.id})" title="Elimina recap">✕</button>
      </div>`;
    }).join('');
    const header = container.querySelector('.section-header');
    const existing = container.querySelectorAll('.recap-day, .no-recap');
    existing.forEach(el => el.remove());
    header.insertAdjacentHTML('afterend', list || '<div class="no-recap">Nessun recap recente.</div>');
  } catch(e) { console.error(e); }
}

async function generateRecap() {
  document.getElementById('gen-daily-btn').textContent = '⏳ Generando...';
  await _streamToRecapBox('/api/recap', 'Recap daily salvato 💾');
}

async function generateWeeklyRecap() {
  document.getElementById('gen-weekly-btn').textContent = '⏳ Generando...';
  await _streamToRecapBox('/api/recap/weekly', 'Recap weekly salvato 💾');
}

// ── Schedule ──────────────────────────────────────────────────────────────────
function _setScheduleToggleUI(enabled) {
  const pill = document.getElementById('schedule-toggle-pill');
  const dot  = document.getElementById('schedule-toggle-dot');
  const cfg  = document.getElementById('schedule-config');
  document.getElementById('schedule-enabled').checked = enabled;
  pill.style.background = enabled ? 'var(--accent)' : 'var(--surface2)';
  dot.style.background  = enabled ? '#fff' : 'var(--text-muted)';
  dot.style.transform   = enabled ? 'translateX(14px)' : 'translateX(0)';
  cfg.style.display     = enabled ? 'block' : 'none';
}

async function onScheduleToggle(enabled) {
  _setScheduleToggleUI(enabled);
  if (!enabled) {
    await fetch('/api/schedule', { method: 'DELETE' });
    toast('Recap automatico disattivato');
  } else {
    await saveSchedule();
  }
}

function toggleDay(btn) {
  btn.classList.toggle('active');
}

function setScheduleType(type) {
  document.getElementById('sched-type-daily').classList.toggle('active', type === 'daily');
  document.getElementById('sched-type-weekly').classList.toggle('active', type === 'weekly');
}

async function saveSchedule() {
  const time = document.getElementById('schedule-time').value;
  const days = [...document.querySelectorAll('#schedule-days .day-btn.active')]
    .map(b => parseInt(b.dataset.day));
  const type = document.getElementById('sched-type-daily').classList.contains('active') ? 'daily' : 'weekly';
  if (!time) { toast('Inserisci un orario valido', 'error'); return; }
  if (days.length === 0) { toast('Seleziona almeno un giorno', 'error'); return; }
  const res = await fetch('/api/schedule', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ time, days, type }),
  });
  if (res.ok) toast(`Recap ${type} automatico alle ${time} ✓`);
  else toast('Errore nel salvataggio', 'error');
}

async function initSchedule() {
  const res = await fetch('/api/schedule');
  const data = await res.json();
  if (data.time) {
    document.getElementById('schedule-time').value = data.time;
    document.querySelectorAll('#schedule-days .day-btn').forEach(btn => {
      btn.classList.toggle('active', data.days.includes(parseInt(btn.dataset.day)));
    });
    setScheduleType(data.type || 'daily');
    _setScheduleToggleUI(true);
    _renderSchedulerStatus(data.last_run);
  } else {
    _setScheduleToggleUI(false);
  }
}

function _renderSchedulerStatus(s) {
  const el = document.getElementById('schedule-last-run');
  if (!s || !s.ts) { el.style.display = 'none'; return; }
  const dt = new Date(s.ts);
  const isToday = dt.toDateString() === new Date().toDateString();
  const label = isToday
    ? `oggi ${dt.toLocaleTimeString('it-IT', {hour:'2-digit', minute:'2-digit'})}`
    : dt.toLocaleDateString('it-IT', {day:'2-digit', month:'short'}) + ' ' + dt.toLocaleTimeString('it-IT', {hour:'2-digit', minute:'2-digit'});
  el.style.display = 'block';
  if (s.ok) {
    el.innerHTML = `<span style="color:var(--green)">✓ Ultimo: ${label}</span>`;
  } else {
    el.innerHTML = `<span style="color:var(--red)" title="${escHtml(s.error || '')}">✗ Errore: ${label}</span>`;
  }
}

initSchedule();

// ── Board ─────────────────────────────────────────────────────────────────────
async function loadBoard() {
  const dot = document.getElementById('board-refresh-dot');
  if (dot) { dot.classList.add('active'); setTimeout(() => dot.classList.remove('active'), 600); }
  const q = document.getElementById('board-q-filter').value.trim();
  const cliente = document.getElementById('board-cliente-filter').value.trim();
  const tag = document.getElementById('board-tag-filter').value.trim().replace(/^#/, '');
  const project = document.getElementById('board-project-filter').value.trim();
  const phaseLink = _resolveStreamLink(document.getElementById('board-phase-filter').value);
  const assignee = document.getElementById('board-assignee-filter').value.trim();
  const priority = document.getElementById('board-priority-filter').value;
  const due = document.getElementById('board-due-filter').value;
  const createdToday = document.getElementById('board-created-today-filter').checked;
  const noCliente = document.getElementById('board-no-cliente-filter').checked;
  const noProject = document.getElementById('board-no-project-filter').checked;
  const noTag = document.getElementById('board-no-tag-filter').checked;
  const params = new URLSearchParams();
  if (q) params.set('q', q);
  if (cliente) params.set('cliente', cliente);
  if (tag) params.set('tag', tag);
  if (project) params.set('project', project);
  if (phaseLink.milestone_id) params.set('milestone_id', phaseLink.milestone_id);
  if (phaseLink.stream_id) params.set('stream_id', phaseLink.stream_id);
  if (assignee) params.set('assignee', assignee);
  if (priority) params.set('priority', priority);
  if (due) params.set('due', due);
  if (createdToday) params.set('created', 'today');
  if (noCliente) params.set('no_cliente', 'true');
  if (noProject) params.set('no_project', 'true');
  if (noTag) params.set('no_tag', 'true');
  try {
    const res = await apiFetch('/api/board?' + params);
    const data = await res.json();
    renderBoard(data);
  } catch(e) { console.error(e); }
}

function clearBoardFilters() {
  document.getElementById('board-q-filter').value = '';
  document.getElementById('board-cliente-filter').value = '';
  document.getElementById('board-tag-filter').value = '';
  document.getElementById('board-project-filter').value = '';
  document.getElementById('board-phase-filter').value = '';
  document.getElementById('board-assignee-filter').value = '';
  document.getElementById('board-priority-filter').value = '';
  document.getElementById('board-due-filter').value = '';
  document.getElementById('board-created-today-filter').checked = false;
  document.getElementById('board-no-cliente-filter').checked = false;
  document.getElementById('board-no-project-filter').checked = false;
  document.getElementById('board-no-tag-filter').checked = false;
  loadBoard();
}

let _boardDoneOpen = localStorage.getItem('noted-board-done-open') === '1';
function toggleBoardDone() {
  _boardDoneOpen = !_boardDoneOpen;
  localStorage.setItem('noted-board-done-open', _boardDoneOpen ? '1' : '0');
  loadBoard();
}

function renderBoard(data) {
  const container = document.getElementById('board-container');
  const today = new Date().toISOString().slice(0,10);
  const hidden = _loadHidden();
  const COLS = [
    { key: 'inbox',    label: '📥 Inbox',     color: 'var(--text-muted)' },
    { key: 'todo',     label: '⬜ Todo',      color: 'var(--blue)' },
    { key: 'wip',      label: '🔄 In corso',  color: 'var(--yellow)' },
    { key: 'waiting',  label: '⏳ Waiting',   color: '#a78bfa' },
    { key: 'blocked',  label: '🚫 Bloccati',  color: 'var(--red)' },
    { key: 'done',     label: '✅ Done',      color: 'var(--green)' },
  ];
  container.innerHTML = COLS.map(col => {
    const allNotes  = data[col.key] || [];
    const visible   = allNotes.filter(n => !hidden.has(n.id));
    const hiddenCol = allNotes.filter(n => hidden.has(n.id));
    const hiddenChip = hiddenCol.length
      ? `<div style="padding:6px 8px;border-top:1px solid var(--border);">
          <button onclick="toggleShowHidden()" style="background:none;border:none;font-size:0.7rem;color:var(--text-muted);cursor:pointer;width:100%;text-align:left;">
            🙈 ${hiddenCol.length} nascost${hiddenCol.length===1?'a':'e'}
          </button>
        </div>`
      : '';
    const shownDimmed = _showHiddenTemp
      ? allNotes.filter(n => _loadHidden().has(n.id)).map(n => boardCard(n, today, true)).join('')
      : '';
    // Done è chiusa di default: le card non si vedono (restano contate e si può trascinarci sopra).
    const collapsed = col.key === 'done' && !_boardDoneOpen;
    const collapseBtn = col.key === 'done'
      ? `<button class="board-col-toggle" onclick="toggleBoardDone()" title="${collapsed ? 'Mostra' : 'Nascondi'} le note completate">${collapsed ? '▸' : '▾'}</button>`
      : '';
    return `
    <div class="board-col${collapsed ? ' collapsed' : ''}" data-status="${col.key}">
      <div class="board-col-header">
        <span class="board-col-title" style="color:${col.color}">${col.label}</span>
        <span class="count-badge" id="col-count-${col.key}">${visible.length}</span>
        ${collapseBtn}
      </div>
      <div class="board-col-body" data-status="${col.key}">
        ${collapsed ? '' : visible.map(n => boardCard(n, today)).join('')}
        ${collapsed ? '' : shownDimmed}
      </div>
      ${collapsed ? '' : hiddenChip}
    </div>`;
  }).join('');
  initSortable();
}

function initSortable() {
  document.querySelectorAll('.board-col-body').forEach(colBody => {
    Sortable.create(colBody, {
      group: 'board',
      animation: 150,
      ghostClass: 'board-card-ghost',
      chosenClass: 'board-card-chosen',
      dragClass: 'board-card-drag',
      onEnd: async function(evt) {
        const noteId = parseInt(evt.item.dataset.id);
        const toColBody = evt.to;
        const toStatus = toColBody.dataset.status;
        const columnIds = [...toColBody.querySelectorAll('.board-card[data-id]')]
          .map(el => parseInt(el.dataset.id));

        // Update badge counts
        [evt.from, evt.to].forEach(col => {
          const status = col.dataset.status;
          const badge = document.getElementById(`col-count-${status}`);
          if (badge) badge.textContent = col.querySelectorAll('.board-card[data-id]').length;
        });

        try {
          await apiFetch(`/api/notes/${noteId}/move`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ status: toStatus, column_ids: columnIds }),
          });
        } catch(e) {
          toast('Errore aggiornamento posizione', 'error');
          loadBoard();
        }
      }
    });
  });
}

function boardCard(n, today, dimmed = false) {
  const assigneeHtml = _parseAssignees(n.assignee).map(a => `<span class="assignee-badge">@${escHtml(a)}</span>`).join('');
  const projHtml = n.project ? `<span class="project-badge">${escHtml(n.project)}</span>` : '';
  const dueHtml = (n.due_date || n.status !== 'done')
    ? `<span class="due-date ${n.due_date ? (n.due_date < today ? 'overdue' : (n.due_date === today ? 'soon' : '')) : 'due-empty'}" style="font-size:0.65rem;cursor:pointer" onclick="event.stopPropagation();editDue(this,${n.id},'${n.due_date||''}')" title="Clicca per ${n.due_date ? 'cambiare' : 'impostare'} la scadenza">${n.due_date ? '📅 '+n.due_date : '+ scadenza'}</span>`
    : '';
  const followupHtml = (n.status === 'waiting' || n.status === 'blocked' || n.followup_date)
    ? `<span class="due-date${n.followup_date ? (n.followup_date <= today ? ' overdue' : '') : ' due-empty'}" style="font-size:0.65rem;cursor:pointer" onclick="event.stopPropagation();editFollowup(this,${n.id},'${n.followup_date||''}')" title="Quando sollecitare: da quel giorno il task risale in Oggi">${n.followup_date ? '🔔 '+n.followup_date : '+ sollecito'}</span>`
    : '';
  const hideHtml = dimmed
    ? `<button class="hide-btn" style="opacity:1;color:var(--accent);" onclick="event.stopPropagation();unhideNote(${n.id})" title="Mostra nota">👁</button>`
    : `<button class="hide-btn" onclick="event.stopPropagation();hideNote(${n.id})" title="Nascondi nota">🙈</button>
       <button class="delete-btn" onclick="event.stopPropagation();deleteNote(${n.id})" title="Elimina">✕</button>`;
  return `
  <div class="board-card priority-${n.priority}${dimmed ? ' shown-hidden' : ''}" data-id="${n.id}" onclick="openNoteFromCard(event,${n.id},'${n.created_at}')" style="${dimmed ? 'pointer-events:auto;' : ''}">
    <div class="board-card-content" onclick="event.stopPropagation();startEdit(this,${n.id})" title="Clicca per modificare">${escHtml(n.content)}</div>
    <div class="board-card-meta">
      ${projHtml}${assigneeHtml}
      <span class="status status-${n.status}" onclick="event.stopPropagation();cycleStatus(${n.id},'${n.status||''}')" title="Avanza stato" style="cursor:pointer">${STATUS_LABEL[n.status]||''}</span>
      ${n.update_count ? `<span class="due-date" style="font-size:0.65rem;cursor:pointer" onclick="event.stopPropagation();openUpdates(${n.id})" title="${escHtml(n.last_update || '')}">💬 ${n.update_count}</span>` : ''}
      ${dueHtml}${followupHtml}${n.recurrence ? `<span class="due-date" style="font-size:0.65rem;color:var(--accent);" title="Task ricorrente">🔁 ${escHtml(n.recurrence_label)}</span>` : ''}
      <span class="board-card-actions">${hideHtml}</span>
    </div>
  </div>`;
}

// ── Inline edit: tags, project, assignee ─────────────────────────────────────
function editTags(container, noteId, currentTags) {
  const input = document.createElement('input');
  input.type = 'text';
  input.value = currentTags;
  input.placeholder = 'tag1, tag2, ...';
  input.style.cssText = 'background:var(--surface2);border:1px solid var(--accent);border-radius:6px;color:var(--text);font-size:0.72rem;padding:2px 8px;outline:none;min-width:120px;max-width:200px;';
  container.replaceWith(input);
  input.focus();
  input.select();
  const reload = () => activeTab === 'activity' ? loadActivity() : loadNotes();
  async function save() {
    const val = normalizeTags(input.value);
    try {
      await patchNote(noteId, { tags: val });
    } catch { toast('Errore aggiornamento tag', 'error'); }
    reload();
  }
  input.onblur = save;
  input.onkeydown = e => {
    if (e.key === 'Enter') input.blur();
    if (e.key === 'Escape') reload();
  };
}

function editProject(el, noteId, currentProject, currentCliente) {
  const input = document.createElement('input');
  input.type = 'text';
  input.value = currentProject;
  input.placeholder = 'progetto';
  input.setAttribute('list', 'project-datalist');
  input.setAttribute('autocomplete', 'off');
  input.style.cssText = 'background:var(--surface2);border:1px solid var(--accent);border-radius:6px;color:var(--text);font-size:0.72rem;padding:2px 8px;outline:none;width:120px;';
  _populateProjectDatalist(currentCliente);
  el.replaceWith(input);
  input.focus();
  input.select();
  const reload = () => activeTab === 'activity' ? loadActivity() : loadNotes();
  async function save() {
    const raw = input.value.trim();
    const val = raw ? normalizeProject(raw) : '';
    try {
      await patchNote(noteId, { project: val });
      if (val) toast(`Progetto: ${val}`); else toast('Progetto rimosso');
    } catch { toast('Errore aggiornamento progetto', 'error'); }
    reload();
  }
  input.onblur = save;
  input.onkeydown = e => {
    if (e.key === 'Enter') input.blur();
    if (e.key === 'Escape') reload();
  };
}

function editCliente(el, noteId, currentCliente) {
  const input = document.createElement('input');
  input.type = 'text';
  input.value = currentCliente;
  input.placeholder = 'cliente';
  input.setAttribute('list', 'cliente-datalist');
  input.setAttribute('autocomplete', 'off');
  input.style.cssText = 'background:var(--surface2);border:1px solid var(--accent);border-radius:6px;color:var(--text);font-size:0.72rem;padding:2px 8px;outline:none;width:120px;';
  el.replaceWith(input);
  input.focus();
  input.select();
  const reload = () => activeTab === 'activity' ? loadActivity() : loadNotes();
  async function save() {
    const raw = input.value.trim();
    const val = raw ? normalizeProject(raw) : '';
    try {
      await patchNote(noteId, { cliente: val });
      if (val) toast(`Cliente: ${val}`); else toast('Cliente rimosso');
    } catch { toast('Errore aggiornamento cliente', 'error'); }
    reload();
  }
  input.onblur = save;
  input.onkeydown = e => {
    if (e.key === 'Enter') input.blur();
    if (e.key === 'Escape') reload();
  };
}

function editStart(el, noteId, currentStart) {
  const input = document.createElement('input');
  input.type = 'date';
  input.value = currentStart || '';
  input.style.cssText = 'background:var(--surface2);border:1px solid var(--accent);border-radius:6px;color:var(--text);font-size:0.72rem;padding:1px 6px;outline:none;width:130px;';
  el.replaceWith(input);
  input.focus();

  async function save() {
    const val = input.value;
    try {
      await patchNote(noteId, { start_date: val || '' });
      toast(val ? `Data inizio: ${val}` : 'Data inizio rimossa');
    } catch { toast('Errore aggiornamento data inizio', 'error'); }
    await loadNotes();
  }
  const reload = () => activeTab === 'activity' ? loadActivity() : loadNotes();
  input.onblur = save;
  input.onkeydown = e => {
    if (e.key === 'Enter') input.blur();
    if (e.key === 'Escape') reload();
  };
}

function editAssignee(el, noteId, currentAssignee) {
  // Click on any of the multiple badges → edit the whole assignee string
  // Find the container that holds all the badges for this note
  const container = el.parentElement;
  const allBadges = [...container.querySelectorAll('.assignee-badge')];

  const input = document.createElement('input');
  input.type = 'text';
  // Show as "@mario @luigi" for readability
  const names = _parseAssignees(currentAssignee);
  input.value = names.map(n => '@' + n).join(' ');
  input.placeholder = '@persona1 @persona2';
  input.setAttribute('list', 'team-datalist');
  input.style.cssText = 'background:var(--surface2);border:1px solid var(--accent);border-radius:6px;color:var(--text);font-size:0.72rem;padding:2px 8px;outline:none;width:140px;';
  // Replace only the first badge, remove the rest
  allBadges[0].replaceWith(input);
  allBadges.slice(1).forEach(b => b.remove());
  input.focus();
  input.select();

  const reload = () => activeTab === 'activity' ? loadActivity() : loadNotes();
  async function save() {
    const merged = _parseAssignees(input.value).join(',');
    try {
      await patchNote(noteId, { assignee: merged });
      if (merged) toast(merged.split(',').map(a=>'@'+a).join(' '), 'success');
      else toast('Assignee rimosso');
    } catch { toast('Errore aggiornamento assignee', 'error'); }
    reload();
  }
  input.onblur = save;
  input.onkeydown = e => {
    if (e.key === 'Enter') input.blur();
    if (e.key === 'Escape') reload();
  };
}

// ── Ricerca globale (campo "Cerca" nella barra in alto) ───────────────────────
let _gsTimer = null, _gsSeq = 0, _gsResults = [], _gsActive = -1, _gsTerms = [];

// Evidenziazione che ignora maiuscole e accenti: ogni vocale diventa una classe di caratteri accentati
const _ACCENT_CLASSES = {a: 'aàáâäã', e: 'eèéêë', i: 'iìíîï', o: 'oòóôöõ', u: 'uùúûü', c: 'cç', n: 'nñ'};
function _termRegex(terms) {
  const parts = terms.map(t => [...t].map(ch => {
    const cls = _ACCENT_CLASSES[ch];
    return cls ? `[${cls}]` : ch.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }).join(''));
  return parts.length ? new RegExp(`(${parts.join('|')})`, 'gi') : null;
}
function _highlight(text, terms) {
  const re = _termRegex(terms);
  if (!re) return escHtml(text);
  return text.split(re).map((seg, i) => i % 2 ? `<mark>${escHtml(seg)}</mark>` : escHtml(seg)).join('');
}

function globalSearchFocus() {
  const q = document.getElementById('global-search').value.trim();
  if (q.length >= 2 && _gsResults.length) document.getElementById('global-search-results').style.display = 'block';
}

function globalSearchInput() {
  clearTimeout(_gsTimer);
  const q = document.getElementById('global-search').value.trim();
  const box = document.getElementById('global-search-results');
  if (q.length < 2) { box.style.display = 'none'; _gsResults = []; return; }
  _gsTimer = setTimeout(() => runGlobalSearch(q), 180);
}

async function runGlobalSearch(q) {
  const seq = ++_gsSeq;
  const box = document.getElementById('global-search-results');
  try {
    const res = await apiFetch('/api/search/all?q=' + encodeURIComponent(q));
    if (seq !== _gsSeq) return;                          // risposta superata da una digitazione più recente
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Errore');
    _gsResults = data.results; _gsTerms = data.terms; _gsActive = data.results.length ? 0 : -1;
    renderGlobalSearch(data);
    box.style.display = 'block';
  } catch (e) {
    box.innerHTML = `<div class="sr-empty">Ricerca non riuscita: ${escHtml(e.message || '')}</div>`;
    box.style.display = 'block';
  }
}

function _srIcon(r) {
  if (r.kind === 'meeting') return '📝 Meeting';
  if (r.kind === 'task') return ({done: '✅', wip: '🔄', waiting: '⏳', blocked: '🚫'}[r.status] || '⬜') + ' ' + (STATUS_LABEL[r.status] || r.status).replace(/^\S+ /, '');
  return '📄 Nota';
}

function renderGlobalSearch(data) {
  const box = document.getElementById('global-search-results');
  if (!data.results.length) {
    box.innerHTML = `<div class="sr-empty">Nessun risultato per “${escHtml(data.query)}”.<br><span style="font-size:0.72rem;color:var(--text-dim);">Cerco in testo, cliente, progetto, assegnatario, tag, aggiornamenti e meeting — maiuscole e accenti non contano.</span></div>`;
    return;
  }
  const date = iso => iso.slice(8, 10) + '/' + iso.slice(5, 7) + '/' + iso.slice(0, 4);
  box.innerHTML = data.results.map((r, i) => {
    const where = [r.cliente, r.project].filter(Boolean).join(' › ');
    const extra = r.matched.filter(m => m !== 'testo').map(m => `<span class="count-badge" style="font-size:0.62rem;">trovato in: ${escHtml(m)}</span>`).join(' ');
    return `<div class="sr-item${i === _gsActive ? ' active' : ''}" data-i="${i}" onclick="openSearchResult(${i})" onmousemove="_gsHover(${i})">
      <div class="sr-meta"><span>${escHtml(_srIcon(r))}</span>${where ? `<strong>${escHtml(where)}</strong>` : ''}<span>· ${date(r.created_at)}</span>${r.due_date ? `<span>· 📅 ${date(r.due_date)}</span>` : ''}${extra}</div>
      <div class="sr-text">${_highlight(r.snippet, _gsTerms)}</div>
      ${r.update_snippet ? `<div class="sr-upd">💬 ${_highlight(r.update_snippet, _gsTerms)}</div>` : ''}
    </div>`;
  }).join('') + `<div class="sr-foot">${data.total} risultat${data.total === 1 ? 'o' : 'i'}${data.total > data.results.length ? ` (mostro i primi ${data.results.length}: affina la ricerca)` : ''} · ↑↓ per scorrere · Invio per aprire · Esc per chiudere</div>`;
}

function _gsHover(i) { _gsActive = i; document.querySelectorAll('#global-search-results .sr-item').forEach(el => el.classList.toggle('active', +el.dataset.i === i)); }

function closeGlobalSearch() { document.getElementById('global-search-results').style.display = 'none'; }

function openSearchResult(i) {
  const r = _gsResults[i];
  if (!r) return;
  closeGlobalSearch();
  document.getElementById('global-search').blur();
  if (r.kind === 'meeting') openMeeting(r.id);          // i verbali non stanno nelle note: si aprono direttamente
  else goToNote(null, r.created_at, r.id);               // il giorno della nota, con la nota evidenziata
}

function globalSearchKey(e) {
  const box = document.getElementById('global-search-results');
  if (e.key === 'Escape') { closeGlobalSearch(); e.target.blur(); e.stopPropagation(); return; }
  if (box.style.display === 'none' || !_gsResults.length) return;
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault();
    _gsActive = (_gsActive + (e.key === 'ArrowDown' ? 1 : -1) + _gsResults.length) % _gsResults.length;
    _gsHover(_gsActive);
    box.querySelector('.sr-item.active')?.scrollIntoView({block: 'nearest'});
  } else if (e.key === 'Enter') {
    e.preventDefault();
    openSearchResult(Math.max(_gsActive, 0));
  }
}

document.addEventListener('click', e => {
  if (!document.getElementById('header-search').contains(e.target)) closeGlobalSearch();
});

// ── Keyboard shortcuts ────────────────────────────────────────────────────────
document.addEventListener('keydown', e => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {          // ⌘K / Ctrl+K: cerca, da qualsiasi punto
    e.preventDefault();
    const box = document.getElementById('global-search');
    box.focus(); box.select();
    return;
  }
  const tag = document.activeElement.tagName;
  const isEditing = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || document.activeElement.contentEditable === 'true';

  if (e.key === 'Escape') {
    if (document.getElementById('voice-modal').classList.contains('show')) {
      _closeVoiceModal();
    } else if (document.getElementById('shortcuts-modal').classList.contains('show')) {
      closeShortcuts();
    } else if (document.getElementById('settings-modal').classList.contains('open')) {
      closeSettings();
    } else if (isEditing) {
      document.activeElement.blur();
    }
    return;
  }

  if (isEditing) return;

  if (e.key === '/') {
    e.preventDefault();
    document.getElementById('global-search').focus();
    return;
  }
  if (e.key === 'n' || e.key === 'N') {
    e.preventDefault();
    switchTab('notes');
    setTimeout(() => document.getElementById('note-input').focus(), 50);
  }
  if (e.key === '1') { e.preventDefault(); switchTab('notes'); }
  if (e.key === '2') { e.preventDefault(); switchTab('board'); }
  if (e.key === '3') { e.preventDefault(); switchTab('gantt'); }
  if (e.key === '4') { e.preventDefault(); switchTab('docs'); }
  if (e.key === '7') { e.preventDefault(); switchTab('editor'); }
  if (e.key === ',') { e.preventDefault(); openSettings(); }
  if (e.key === '?') { e.preventDefault(); toggleShortcuts(); }
});

// ── Confirm modal ─────────────────────────────────────────────────────────────
let _confirmResolve = null;

function showConfirm(title, body, confirmLabel = 'Elimina') {
  document.getElementById('confirm-title').textContent = title;
  document.getElementById('confirm-body').innerHTML = body;
  document.getElementById('confirm-ok').textContent = confirmLabel;
  document.getElementById('confirm-modal').classList.add('show');
  return new Promise(resolve => {
    _confirmResolve = resolve;
    document.getElementById('confirm-ok').onclick = () => {
      document.getElementById('confirm-modal').classList.remove('show');
      _confirmResolve = null;
      resolve(true);
    };
  });
}

function closeConfirm(e) {
  if (e && e.target !== document.getElementById('confirm-modal')) return;
  document.getElementById('confirm-modal').classList.remove('show');
  if (_confirmResolve) { _confirmResolve(false); _confirmResolve = null; }
}

function toggleShortcuts() {
  document.getElementById('shortcuts-modal').classList.toggle('show');
}

function closeShortcuts(e) {
  if (!e || e.target === document.getElementById('shortcuts-modal')) {
    document.getElementById('shortcuts-modal').classList.remove('show');
  }
}

// ── Dimensione del testo ──────────────────────────────────────────────────────
const FONT_SIZES = ['xs', 's', 'm', 'l', 'xl'];
const FONT_DEFAULT = 'm';

function currentFontSize() {
  const saved = localStorage.getItem('noted-font');
  return FONT_SIZES.includes(saved) ? saved : FONT_DEFAULT;
}

function setFontSize(size) {
  if (!FONT_SIZES.includes(size)) return;
  localStorage.setItem('noted-font', size);
  document.documentElement.dataset.font = size;
  renderFontButtons();
}

function renderFontButtons() {
  const cur = currentFontSize();
  document.querySelectorAll('.font-size-btn').forEach(b => {
    const on = b.dataset.size === cur;
    b.style.background = on ? 'var(--accent)' : 'var(--surface2)';
    b.style.color = on ? '#0d0f1a' : 'var(--text-muted)';
    b.style.borderColor = on ? 'var(--accent)' : 'var(--border)';
  });
}

function openSettings() {
  renderFontButtons();
  document.getElementById('settings-modal').classList.add('open');
  loadOllamaSettings();
  loadDocRoot();
  loadApiToken();
  initSchedule();
}
function closeSettings(e) {
  if (e && e.target !== document.getElementById('settings-modal')) return;
  document.getElementById('settings-modal').classList.remove('open');
}

function goToNote(e, dateStr, noteId = null) {
  if (e) e.preventDefault();
  switchTab('notes');
  if (noteId) pendingHighlightNoteId = noteId;
  navigateToDate(String(dateStr).slice(0, 10));
}

function openNoteFromCard(e, noteId, createdAt) {
  if (e?.target?.closest('button,input,select,textarea,a,[contenteditable="true"]')) return;
  goToNote(e, createdAt, noteId);
}

function highlightPendingNote() {
  if (!pendingHighlightNoteId) return;
  const target = document.querySelector(`.note-item[data-id="${pendingHighlightNoteId}"]`);
  if (!target) return;
  pendingHighlightNoteId = null;
  target.scrollIntoView({ behavior: 'smooth', block: 'center' });
  target.classList.add('note-highlight');
  setTimeout(() => target.classList.remove('note-highlight'), 1800);
}

// ── Gantt ─────────────────────────────────────────────────────────────────────
const GANTT_COLORS = ['#818cf8','#60a5fa','#34d399','#fbbf24','#f87171','#a78bfa','#fb923c','#2dd4bf','#f472b6','#a3e635'];
let ganttData = null;
let ganttZoom = 'auto';
const _GANTT_RANGES = ['auto', 'week', '2weeks', '3weeks', 'month', 'fiscal_year', 'all'];
// perimetro visibile: 3weeks (default, ricordato) | auto (fino all'ultima scadenza aperta) | week | 2weeks | month | fiscal_year | all
let ganttRange = (() => {
  const saved = localStorage.getItem('noted-gantt-range');
  return _GANTT_RANGES.includes(saved) ? saved : '3weeks';
})();
(() => { const sel = document.getElementById('gantt-range-select'); if (sel) sel.value = ganttRange; })();
let _fiscalYearStartMonth = 9;   // 1-12, caricato da /api/settings (v. loadDocRoot)

// Inizio/fine dell'anno fiscale che contiene `d`, dato il mese di inizio
// configurato — stessa formula del backend (v. db/config.py:fiscal_year_bounds).
function _fiscalYearBounds(d, startMonth) {
  const y = d.getFullYear(), m = d.getMonth() + 1;
  const startYear = m >= startMonth ? y : y - 1;
  const start = new Date(startYear, startMonth - 1, 1);
  const end = new Date(startYear + 1, startMonth - 1, 1);
  end.setDate(end.getDate() - 1);
  return [start, end];
}
let _expandedProjectId = null;   // un solo progetto espanso alla volta nella sidebar
let _expandedStreamId = null;    // un solo stream espanso alla volta (dentro il progetto espanso)

function _hexToHsl(hex) {
  const c = (hex || '').replace('#', '');
  const r = parseInt(c.substr(0, 2), 16) / 255, g = parseInt(c.substr(2, 2), 16) / 255, b = parseInt(c.substr(4, 2), 16) / 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b);
  let h, s, l = (max + min) / 2;
  if (max === min) { h = s = 0; }
  else {
    const d = max - min;
    s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
    switch (max) {
      case r: h = (g - b) / d + (g < b ? 6 : 0); break;
      case g: h = (b - r) / d + 2; break;
      default: h = (r - g) / d + 4;
    }
    h /= 6;
  }
  return [h * 360, s * 100, l * 100];
}

function _hslToHex(h, s, l) {
  h /= 360; s /= 100; l /= 100;
  let r, g, b;
  if (s === 0) { r = g = b = l; }
  else {
    const hue2rgb = (p, q, t) => {
      if (t < 0) t += 1;
      if (t > 1) t -= 1;
      if (t < 1/6) return p + (q - p) * 6 * t;
      if (t < 1/2) return q;
      if (t < 2/3) return p + (q - p) * (2/3 - t) * 6;
      return p;
    };
    const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
    const p = 2 * l - q;
    r = hue2rgb(p, q, h + 1/3);
    g = hue2rgb(p, q, h);
    b = hue2rgb(p, q, h - 1/3);
  }
  const toHex = x => Math.round(x * 255).toString(16).padStart(2, '0');
  return `#${toHex(r)}${toHex(g)}${toHex(b)}`;
}

// Colore di uno Stream: stessa tinta (hue) del cliente/progetto, ma con una
// gradazione di luminosità diversa per ciascuno Stream — restano riconoscibili
// come "famiglia" dello stesso progetto ma distinguibili tra loro a colpo
// d'occhio. Le Fasi dentro uno Stream ereditano semplicemente questo colore.
function _streamColor(baseHex, index, total) {
  if (total <= 1) return baseHex;
  const [h, s, l] = _hexToHsl(baseHex);
  const spread = 28;
  const minL = Math.max(28, l - spread / 2);
  const maxL = Math.min(74, l + spread / 2);
  const newL = minL + (maxL - minL) * (index / (total - 1));
  return _hslToHex(h, Math.min(92, s + 8), newL);
}

// Testo bianco o scuro a seconda della luminanza del colore, per garantire leggibilità
// sopra un chip a tinta piena (funziona sia in tema chiaro che scuro).
function _contrastText(hex) {
  const c = (hex || '').replace('#', '');
  if (c.length !== 6) return '#ffffff';
  const r = parseInt(c.substr(0, 2), 16), g = parseInt(c.substr(2, 2), 16), b = parseInt(c.substr(4, 2), 16);
  const luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
  return luminance > 0.7 ? '#14161f' : '#ffffff';
}

function setGanttZoom(z) {
  ganttZoom = z;
  document.querySelectorAll('.gantt-zoom-btn').forEach(b => b.classList.remove('active'));
  document.getElementById(`zoom-${z}`).classList.add('active');
  if (ganttData) renderGanttChart(ganttData);
}

function setGanttRange(r) {
  ganttRange = r;
  localStorage.setItem('noted-gantt-range', r);
  if (ganttData) renderGanttChart(ganttData);
}

// Stampa/esporta PDF del Gantt: forza il perimetro "Tutto il periodo" (altrimenti
// si stamperebbe solo la finestra corrente di pochi giorni/settimane) e apre la
// finestra di stampa del browser — landscape e "un cliente per pagina" sono
// gestiti in CSS (vedi @media print in app.css), qui basta assicurarsi di essere
// sulla tab Gantt col perimetro giusto prima di invocare window.print().
async function printGantt() {
  if (activeTab !== 'gantt') switchTab('gantt');
  const prevRange = ganttRange;
  if (ganttData && ganttRange !== 'all') {
    ganttRange = 'all';
    renderGanttChart(ganttData);
    await new Promise(r => setTimeout(r, 50));
  }
  window.print();
  if (prevRange !== 'all') {
    ganttRange = prevRange;
    if (ganttData) renderGanttChart(ganttData);
  }
}

async function loadGantt() {
  try {
    const res = await apiFetch('/api/gantt');
    ganttData = await res.json();
    renderGanttPanel(ganttData);
    renderGanttChart(ganttData);
    loadStreamDatalist();
    loadClientProjectsDatalist();
  } catch(e) { console.error(e); }
}

// ── Stream/Fase search (campo "fase" nel form nota) ────────────────────────────
// Una nota si aggancia o a una Fase specifica, o direttamente a uno Stream
// (lavoro semplice che non merita una scomposizione in fasi — la nota stessa
// fa da "fase"): la chiave è prefissata "phase:"/"stream:" per distinguerle.
let _streamLabelToKey = {};

async function loadStreamDatalist() {
  try {
    const res = await apiFetch('/api/gantt/streams/all');
    const data = await res.json();
    _streamLabelToKey = {};
    const list = document.getElementById('stream-datalist');
    if (!list) return;
    list.innerHTML = data.streams.map(s => {
      _streamLabelToKey[s.label] = s.key;
      return `<option value="${escHtml(s.label)}"></option>`;
    }).join('');
  } catch {}
}

function _resolveStreamLink(text) {
  const t = (text || '').trim();
  const key = t && _streamLabelToKey[t];
  if (!key) return { milestone_id: null, stream_id: null };
  const [kind, idStr] = key.split(':');
  const id = parseInt(idStr, 10);
  return kind === 'stream' ? { milestone_id: null, stream_id: id } : { milestone_id: id, stream_id: null };
}

// ── Cliente/progetto autocomplete (form nota) ──────────────────────────────────
// Il campo "progetto" suggerisce, mentre scrivi (o al focus), solo i progetti
// del cliente già inserito — evita di riscrivere nomi lunghi. Se il cliente è
// vuoto o non riconosciuto, si vedono tutti i progetti noti (nessun filtro).
let _allClientProjects = [];

async function loadClientProjectsDatalist() {
  try {
    const res = await apiFetch('/api/gantt/client-projects');
    _allClientProjects = await res.json();
    const clienteList = document.getElementById('cliente-datalist');
    if (clienteList) {
      const clientNames = [...new Set(_allClientProjects.map(p => p.client_name).filter(Boolean))].sort();
      clienteList.innerHTML = clientNames.map(c => `<option value="${escHtml(c)}"></option>`).join('');
    }
    _refreshProjectDatalist();
  } catch {}
}

// `cliente` esplicito per filtrare l'edit inline di una nota esistente (dove
// il cliente di riferimento è quello della nota, non il campo del form in
// alto); omesso, legge il campo "cliente" del form di inserimento rapido.
function _populateProjectDatalist(cliente) {
  const list = document.getElementById('project-datalist');
  if (!list) return;
  const c = (cliente || '').trim().toLowerCase();
  const matches = c
    ? _allClientProjects.filter(p => (p.client_name || '').toLowerCase() === c)
    : _allClientProjects;
  const names = [...new Set(matches.map(p => p.name))].sort();
  list.innerHTML = names.map(n => `<option value="${escHtml(n)}"></option>`).join('');
}

function _refreshProjectDatalist() {
  _populateProjectDatalist(document.getElementById('note-cliente')?.value);
}

// Riga di pallini colore selezionabili: 🎲 = automatico (dal nome, solo se includeAuto), poi la palette.
// `makeOnclick(argLiteral)` deve restituire la stringa completa per l'attributo onclick.
function _colorSwatchesHtml(selected, makeOnclick, includeAuto = true) {
  const autoSel = !selected;
  let html = `<div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">`;
  if (includeAuto) {
    html += `<div data-swatch title="Automatico (colore dal nome)" onclick="${makeOnclick('null')}"
      style="width:16px;height:16px;border-radius:50%;cursor:pointer;display:flex;align-items:center;justify-content:center;
      font-size:0.5rem;border:2px solid ${autoSel ? 'var(--text)' : 'transparent'};background:var(--bg-hover);">🎲</div>`;
  }
  html += GANTT_COLORS.map(c => `<div data-swatch onclick="${makeOnclick(`'${c}'`)}"
    style="width:16px;height:16px;border-radius:50%;cursor:pointer;background:${c};border:2px solid ${selected===c ? 'var(--text)' : 'transparent'};"></div>`).join('');
  html += `</div>`;
  return html;
}

let _projectColorPickerOpenId = null;

function toggleProjectColorPicker(id, e) {
  if (e) e.stopPropagation();
  _projectColorPickerOpenId = _projectColorPickerOpenId === id ? null : id;
  renderGanttPanel(ganttData);
}

async function setProjectColor(id, color) {
  try {
    const res = await apiFetch(`/api/gantt/projects/${id}`, {
      method: 'PATCH',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({color}),
    });
    if (!res.ok) throw new Error();
    _projectColorPickerOpenId = null;
    await loadGantt();
  } catch { toast('Errore', 'error'); }
}


function _renderPhaseItem(ph, color) {
  const dates = (ph.start_date && ph.end_date) ? `<span class="gantt-ms-dates">${ph.start_date} → ${ph.end_date}</span>`
              : `<span class="gantt-ms-dates" style="font-style:italic;">senza date</span>`;
  // Una nota agganciata direttamente allo Stream si presenta come una fase,
  // ma non è una Fase vera: click apre la nota (non l'editor fase) e non è
  // "eliminabile" da qui — si scollega dalla nota stessa (badge 🏁 nel form).
  if (ph.is_note) {
    const doneStyle = ph.status === 'done' ? 'opacity:0.55;text-decoration:line-through' : '';
    return `
      <div class="gantt-ms-item" onclick="goToNote(event,'${ph.created_at}',${ph.note_id})" title="Nota collegata direttamente allo stream — clicca per aprirla">
        <span style="width:6px;height:6px;border-radius:50%;background:${color};flex-shrink:0;display:inline-block;margin-top:4px;opacity:0.65;"></span>
        <div class="gantt-ms-body" style="${doneStyle}">
          <span>📝 ${ph.status === 'done' ? '✅ ' : ''}${escHtml(ph.name)}</span>
          ${dates}
        </div>
      </div>`;
  }
  return `
    <div class="gantt-ms-item" data-pid="${ph.id}" onclick="editGanttPhase(${ph.id})" title="Clicca per modificare nome/date">
      <span style="width:6px;height:6px;border-radius:50%;background:${color};flex-shrink:0;display:inline-block;margin-top:4px;opacity:0.65;"></span>
      <div class="gantt-ms-body">
        <span>🏁 ${escHtml(ph.name)}</span>
        ${dates}
        ${ph.linked_notes && ph.linked_notes.length ? `<span style="font-size:0.62rem;background:var(--accent-dim);color:var(--accent);border-radius:4px;padding:1px 5px;margin-left:4px;">📎 ${ph.linked_notes.length}</span>` : ''}
      </div>
      <button class="gantt-ms-del" onclick="event.stopPropagation();deletePhase(${ph.id},event)" title="Elimina">✕</button>
    </div>`;
}

function toggleStreamExpand(id) {
  _expandedStreamId = (_expandedStreamId === id) ? null : id;
  renderGanttPanel(ganttData);
}

function _renderStreamItem(s, color) {
  const expanded = s.id === _expandedStreamId;
  const phases = s.phases || [];
  const totalLinked = phases.reduce((sum, ph) => sum + ((ph.linked_notes || []).length), 0);
  // Con Fasi, le date sono l'aggregato min/max calcolato dal backend (v.
  // crud._stream_data) — qui solo mostrate, non modificabili direttamente;
  // senza Fasi, sono le date "proprie" dello Stream, modificabili sotto.
  const dateSummary = (s.start_date && s.end_date) ? ` · ${s.start_date} → ${s.end_date}` : '';
  const summary = phases.length
    ? `<span class="gantt-ms-dates">${phases.length} fas${phases.length===1?'e':'i'} · ${s.progress}%${dateSummary}</span>`
    : (dateSummary
        ? `<span class="gantt-ms-dates">${s.start_date} → ${s.end_date}</span>`
        : `<span class="gantt-ms-dates" style="font-style:italic;">nessuna fase</span>`);
  const periodRow = (!phases.length) ? `
    <div style="display:flex;gap:4px;align-items:center;padding:2px 0 8px;" onclick="event.stopPropagation()">
      <span style="font-size:0.68rem;color:var(--text-dim);flex-shrink:0;">Periodo:</span>
      <input class="gantt-input" type="date" value="${s.start_date || ''}" onchange="setStreamDate(${s.id},'start_date',this.value)" style="font-size:0.68rem;padding:2px 3px;width:auto;min-width:0;flex:1;">
      <span style="color:var(--text-dim);flex-shrink:0;">→</span>
      <input class="gantt-input" type="date" value="${s.end_date || ''}" onchange="setStreamDate(${s.id},'end_date',this.value)" style="font-size:0.68rem;padding:2px 3px;width:auto;min-width:0;flex:1;">
    </div>` : `
    <div style="font-size:0.66rem;color:var(--text-dim);font-style:italic;padding:2px 0 8px;">Periodo calcolato dalle fasi (min/max)</div>`;
  const streamBody = expanded ? `
    <div style="padding-left:14px;">
      <input class="gantt-input" value="${escHtml(s.name)}" onclick="event.stopPropagation()"
             onchange="renameStream(${s.id},this.value)" maxlength="80"
             style="font-size:0.75rem;padding:3px 7px;width:100%;margin:2px 0 6px;">
      ${periodRow}
      <div class="gantt-milestones-list">
        ${phases.map(ph => _renderPhaseItem(ph, color)).join('') || `<div style="color:var(--text-dim);font-size:0.7rem;padding:2px 0 6px">Nessuna fase.</div>`}
      </div>
      <div style="display:flex;gap:4px;">
        <button class="gantt-add-ms-btn" onclick="event.stopPropagation();toggleAddPhase(${s.id},this)">+ fase</button>
        <button class="gantt-add-ms-btn" onclick="event.stopPropagation();addStandardPhases(${s.id})" title="Crea Analisi e Requisiti / Implementazione / UAT / Rilascio in PROD in un click">+ fasi standard</button>
      </div>
      <form class="gantt-add-ms-form" id="gantt-phase-form-${s.id}" onsubmit="addPhase(event,${s.id})" onclick="event.stopPropagation()">
        <input class="gantt-input" name="name" placeholder="Nome fase" maxlength="80" required style="font-size:0.75rem;padding:3px 7px;">
        <div style="display:flex;flex-direction:column;gap:4px;">
          <input class="gantt-input" type="date" name="start" style="font-size:0.75rem;padding:3px 7px;">
          <input class="gantt-input" type="date" name="end" style="font-size:0.75rem;padding:3px 7px;">
        </div>
        <div style="display:flex;gap:4px;">
          <button type="submit" class="gantt-btn-sm">Aggiungi</button>
          <button type="button" class="gantt-btn-sm" onclick="toggleAddPhase(${s.id})">Annulla</button>
        </div>
      </form>
    </div>` : '';
  return `
    <div class="gantt-ms-item" data-mid="${s.id}" onclick="toggleStreamExpand(${s.id})" title="Clicca per espandere">
      <span style="font-size:0.55rem;color:var(--text-dim);width:8px;flex-shrink:0;">${expanded ? '▼' : '▶'}</span>
      <span style="width:6px;height:6px;border-radius:50%;background:${color};flex-shrink:0;display:inline-block;margin-top:4px"></span>
      <div class="gantt-ms-body">
        <span>${escHtml(s.name)}</span>
        ${summary}
        ${totalLinked ? `<span style="font-size:0.62rem;background:var(--accent-dim);color:var(--accent);border-radius:4px;padding:1px 5px;margin-left:4px;">📎 ${totalLinked}</span>` : ''}
      </div>
      <button class="gantt-ms-del" onclick="event.stopPropagation();deleteStream(${s.id},event)" title="Elimina">✕</button>
    </div>
    ${streamBody}`;
}

function toggleProjectExpand(id) {
  _expandedProjectId = (_expandedProjectId === id) ? null : id;
  _expandedStreamId = null;
  renderGanttPanel(ganttData);
}

async function setProjectDate(id, field, value) {
  try {
    const res = await apiFetch(`/api/gantt/projects/${id}`, {
      method: 'PATCH',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({ [field]: value || '' }),
    });
    if (!res.ok) throw new Error();
    await loadGantt();
  } catch { toast('Errore', 'error'); }
}

function _renderProjectItem(p, clients) {
  const expanded = p.id === _expandedProjectId;
  const body = expanded ? `
      ${!p.is_background ? `
      <div style="display:flex;gap:4px;align-items:center;padding:2px 0 8px;">
        <span style="font-size:0.68rem;color:var(--text-dim);flex-shrink:0;">Periodo:</span>
        <input class="gantt-input" type="date" value="${p.start_date || ''}" onchange="setProjectDate(${p.id},'start_date',this.value)" style="font-size:0.68rem;padding:2px 3px;width:auto;min-width:0;flex:1;">
        <span style="color:var(--text-dim);flex-shrink:0;">→</span>
        <input class="gantt-input" type="date" value="${p.end_date || ''}" onchange="setProjectDate(${p.id},'end_date',this.value)" style="font-size:0.68rem;padding:2px 3px;width:auto;min-width:0;flex:1;">
      </div>` : ''}
      ${!p.is_background ? `<div style="font-size:0.7rem;color:var(--text-dim);padding:0 0 6px;line-height:1.5;">
        ${p.tasks_total ? `${p.tasks_done}/${p.tasks_total} attività completate (${p.progress}%)` : 'Nessuna attività.'}<br>
        Le attività sono le note con questo progetto: la barra usa inizio e scadenza.</div>` : ''}` : '';

  const colorPickerOpen = p.id === _projectColorPickerOpenId;
  return `
    <div class="gantt-project-item">
      <div class="gantt-project-header" onclick="toggleProjectExpand(${p.id})">
        <span style="font-size:0.6rem;color:var(--text-dim);width:10px;">${expanded ? '▼' : '▶'}</span>
        <div class="gantt-project-dot" onclick="toggleProjectColorPicker(${p.id},event)" title="Cambia colore" style="background:${p.color};cursor:pointer;"></div>
        <span class="gantt-project-name">${escHtml(p.name)}</span>
        ${p.is_background ?`<span style="font-size:0.62rem;background:var(--surface2);border:1px solid var(--border);border-radius:4px;padding:1px 5px;color:var(--text-muted);margin-left:2px;">sfondo</span>` : ''}
        <button class="gantt-project-archive" onclick="event.stopPropagation();archiveGanttProject(${p.id},event)" title="Archivia progetto" style="opacity:0;transition:opacity 0.15s;">📦</button>
        <button class="gantt-project-del" onclick="event.stopPropagation();deleteGanttProject(${p.id},event)" title="Elimina progetto">✕</button>
      </div>
      ${colorPickerOpen ? `<div style="padding:2px 0 6px 28px;">${_colorSwatchesHtml(p.color, (arg) => `setProjectColor(${p.id},${arg})`, false)}</div>` : ''}
      ${body}
    </div>
  `;
}

function renderGanttPanel(data) {
  if (_projectColorPickerOpenId && !data.projects.some(p => p.id === _projectColorPickerOpenId)) {
    _projectColorPickerOpenId = null;
  }
  if (_expandedProjectId && !data.projects.some(p => p.id === _expandedProjectId)) {
    _expandedProjectId = null;
  }
  if (_expandedStreamId && !data.projects.some(p => (p.streams || []).some(s => s.id === _expandedStreamId))) {
    _expandedStreamId = null;
  }
  const list = document.getElementById('gantt-projects-list');

  // Sezione archivio in fondo — va calcolata anche se non ci sono progetti attivi,
  // altrimenti un utente con tutti i progetti archiviati non avrebbe modo di
  // raggiungere il pulsante "ripristina".
  const archivedHtml = (data.archived_projects && data.archived_projects.length) ? `
    <div class="gantt-archive-section" id="gantt-archive-section">
      <button class="gantt-archive-toggle" onclick="toggleGanttArchive()" id="gantt-archive-toggle">
        📦 Archivio <span style="font-size:0.68rem;background:var(--surface2);border-radius:10px;padding:1px 7px;margin-left:4px;">${data.archived_projects.length}</span>
        <span id="gantt-archive-chevron" style="margin-left:auto;font-size:0.7rem;color:var(--text-dim);">▶</span>
      </button>
      <div id="gantt-archive-list" style="display:none;flex-direction:column;gap:4px;padding:4px 0;">
        ${data.archived_projects.map(p => `
          <div class="gantt-archived-item">
            <div class="gantt-project-dot" style="background:${p.color};opacity:0.5;"></div>
            <span style="flex:1;font-size:0.78rem;color:var(--text-muted);">${escHtml(p.name)}</span>
            <button onclick="unarchiveGanttProject(${p.id},event)" title="Ripristina progetto" style="background:none;border:1px solid var(--border);border-radius:5px;color:var(--text-muted);font-size:0.68rem;padding:2px 8px;cursor:pointer;transition:all 0.15s;" onmouseover="this.style.borderColor='var(--accent)';this.style.color='var(--accent)'" onmouseout="this.style.borderColor='var(--border)';this.style.color='var(--text-muted)'">↩ ripristina</button>
          </div>
        `).join('')}
      </div>
    </div>` : '';

  if (!data.projects.length) {
    list.innerHTML = '<div style="color:var(--text-dim);font-size:0.8rem;padding:8px 0">Nessun progetto. Aggiungine uno qui sotto.</div>' + archivedHtml;
    return;
  }

  // Raggruppa i progetti per cliente — "Senza cliente" in fondo
  const groups = new Map();
  for (const p of data.projects) {
    const key = p.client_id || 'none';
    if (!groups.has(key)) groups.set(key, { name: p.client_name, projects: [] });
    groups.get(key).projects.push(p);
  }
  const withClient = [...groups.entries()].filter(([k]) => k !== 'none');
  const withoutClient = groups.get('none');

  let groupsHtml = withClient.map(([_, g]) => `
    <div class="gantt-panel-title" style="font-size:0.7rem;margin-top:14px;">🏢 ${escHtml(g.name)}</div>
    ${g.projects.map(p => _renderProjectItem(p, data.clients)).join('')}
  `).join('');
  if (withoutClient) {
    groupsHtml += `
    <div class="gantt-panel-title" style="font-size:0.7rem;margin-top:14px;color:var(--text-dim);">Senza cliente</div>
    ${withoutClient.projects.map(p => _renderProjectItem(p, data.clients)).join('')}`;
  }

  list.innerHTML = groupsHtml + archivedHtml;
}

function toggleGanttArchive() {
  const list = document.getElementById('gantt-archive-list');
  const chevron = document.getElementById('gantt-archive-chevron');
  const open = list.style.display === 'none';
  list.style.display = open ? 'flex' : 'none';
  chevron.textContent = open ? '▼' : '▶';
}

async function archiveGanttProject(id, e) {
  e.stopPropagation();
  try {
    await apiFetch(`/api/gantt/projects/${id}/archive`, { method: 'PATCH' });
    toast('Progetto archiviato', 'success');
    await loadGantt();
  } catch { toast('Errore', 'error'); }
}

async function unarchiveGanttProject(id, e) {
  e.stopPropagation();
  try {
    await apiFetch(`/api/gantt/projects/${id}/unarchive`, { method: 'PATCH' });
    toast('Progetto ripristinato', 'success');
    await loadGantt();
  } catch { toast('Errore', 'error'); }
}

function toggleAddStream(projectId, btn) {
  const form = document.getElementById(`gantt-stream-form-${projectId}`);
  form.classList.toggle('open');
}

async function addStream(e, projectId) {
  e.preventDefault();
  const form = e.target;
  const name = form.name.value.trim();
  if (!name) return;
  const start = form.start ? form.start.value : '';
  const end = form.end ? form.end.value : '';
  try {
    const res = await apiFetch('/api/gantt/streams', {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({project_id: projectId, name, start_date: start || null, end_date: end || null}),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Errore');
    }
    form.reset();
    form.classList.remove('open');
    toast('Stream aggiunto', 'success');
    await loadGantt();
  } catch(err) { toast(err.message || 'Errore', 'error'); }
}

async function deleteStream(id, e) {
  e.stopPropagation();
  try {
    const res = await apiFetch(`/api/gantt/streams/${id}`, {method:'DELETE'});
    if (!res.ok) throw new Error();
    toast('Stream eliminato');
    await loadGantt();
  } catch { toast('Errore eliminazione', 'error'); }
}

async function renameStream(id, name) {
  name = name.trim();
  if (!name) return;
  try {
    const res = await apiFetch(`/api/gantt/streams/${id}`, {
      method: 'PATCH',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({name}),
    });
    if (!res.ok) throw new Error();
    await loadGantt();
  } catch { toast('Errore rinomina', 'error'); }
}

async function setStreamDate(id, field, value) {
  try {
    const res = await apiFetch(`/api/gantt/streams/${id}`, {
      method: 'PATCH',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({ [field]: value || '' }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Errore');
    }
    await loadGantt();
  } catch(err) { toast(err.message || 'Errore', 'error'); }
}

function toggleAddPhase(streamId, btn) {
  const form = document.getElementById(`gantt-phase-form-${streamId}`);
  form.classList.toggle('open');
}

async function addPhase(e, streamId) {
  e.preventDefault();
  e.stopPropagation();
  const form = e.target;
  const name = form.name.value.trim();
  if (!name) return;
  const start = form.start ? form.start.value : '';
  const end = form.end ? form.end.value : '';
  try {
    const res = await apiFetch('/api/gantt/phases', {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({stream_id: streamId, name, start_date: start || null, end_date: end || null}),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Errore');
    }
    form.reset();
    form.classList.remove('open');
    toast('Fase aggiunta', 'success');
    await loadGantt();
  } catch(err) { toast(err.message || 'Errore', 'error'); }
}

async function addStandardPhases(streamId) {
  try {
    const res = await apiFetch('/api/gantt/phases/standard', {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({stream_id: streamId}),
    });
    if (!res.ok) throw new Error();
    toast('Fasi standard create', 'success');
    await loadGantt();
  } catch { toast('Errore', 'error'); }
}

async function deletePhase(id, e) {
  e.stopPropagation();
  try {
    const res = await apiFetch(`/api/gantt/phases/${id}`, {method:'DELETE'});
    if (!res.ok) throw new Error();
    toast('Fase eliminata');
    await loadGantt();
  } catch { toast('Errore eliminazione', 'error'); }
}

// Fasi con entrambe le date, appiattite su tutti gli Stream del progetto —
// solo queste possono comparire come barre sulla timeline (una Fase senza
// date esiste comunque come contenitore di note, visibile solo nel pannello
// laterale). Ritorna i riferimenti reali (non copie): serve perché altrove si
// annotano flag come _atRisk direttamente sull'oggetto, e devono persistere
// tra chiamate multiple nello stesso render.
function _datedStreams(p) {
  const result = [];
  for (const s of (p.streams || [])) {
    const phases = s.phases || [];
    for (const ph of phases) {
      if (ph.start_date && ph.end_date) {
        ph._streamId = s.id;
        ph._streamName = s.name;
        result.push(ph);
      }
    }
    // Uno Stream senza Fasi ma con date proprie (v. crud._stream_data) non ha
    // righe-fase da disegnare, ma le sue date devono comunque contare per il
    // range/ordinamento a livello di progetto — voce sintetica, marcata per
    // essere esclusa dal render come riga-fase (v. _isStreamOnly più sotto).
    if (!phases.length && s.start_date && s.end_date) {
      result.push({
        id: `stream-${s.id}`, name: s.name, start_date: s.start_date, end_date: s.end_date,
        _streamId: s.id, _streamName: s.name, _isStreamOnly: true, linked_notes: [],
      });
    }
  }
  return result;
}

function renderGanttChart(data) {
  const chart = document.getElementById('gantt-chart');
  const absences = data.absences || [];
  const hiddenNotes = _loadHidden();   // una nota nascosta (Board/Note) si nasconde anche qui
  const hasDatedWork = data.projects.some(p => _datedStreams(p).length || (!p.is_background && (p.notes || []).length));
  if (!hasDatedWork && !absences.length) {
    chart.innerHTML = '<div class="gantt-empty">Nessuna attività da mostrare.<br>Scrivi una nota con cliente e progetto (e una scadenza): comparirà qui da sola.</div>';
    return;
  }

  // Sempre data locale (evita offset UTC in CEST/CET)
  function _lds(d) {
    return d.getFullYear() + '-' + String(d.getMonth()+1).padStart(2,'0') + '-' + String(d.getDate()).padStart(2,'0');
  }
  const _now = new Date();
  const todayStr = _lds(_now);

  // Calculate full data date range (serve per il perimetro "Tutto" e come verifica che
  // esista almeno una fase datata) — la start date minima segue solo cliente/progetto,
  // le assenze non devono anticiparla ma possono estendere la fine se durano più a
  // lungo di qualsiasi progetto. Se non esiste ancora nessuna fase datata (solo
  // assenze), l'intervallo lo definiscono loro.
  let dataMinDate = null, dataMaxDate = null;
  for (const p of data.projects) {
    if (p.start_date && (!dataMinDate || p.start_date < dataMinDate)) dataMinDate = p.start_date;
    if (p.end_date && (!dataMaxDate || p.end_date > dataMaxDate)) dataMaxDate = p.end_date;
    for (const m of _datedStreams(p)) {
      if (!dataMinDate || m.start_date < dataMinDate) dataMinDate = m.start_date;
      if (!dataMaxDate || m.end_date > dataMaxDate) dataMaxDate = m.end_date;
    }
    // Gantt derivato dai task: il periodo dei dati è quello delle attività.
    if (!p.is_background) for (const n of (p.notes || [])) {
      const s0 = n.start_date || n.due_date || n.created_at;
      const e0 = n.due_date || n.start_date || n.created_at;
      if (!dataMinDate || s0 < dataMinDate) dataMinDate = s0;
      if (!dataMaxDate || e0 > dataMaxDate) dataMaxDate = e0;
    }
  }
  const hasProjectMinDate = !!dataMinDate;
  for (const a of absences) {
    if (!hasProjectMinDate && (!dataMinDate || a.start_date < dataMinDate)) dataMinDate = a.start_date;
    if (!dataMaxDate || a.end_date > dataMaxDate) dataMaxDate = a.end_date;
  }
  if (!dataMinDate) { chart.innerHTML = '<div class="gantt-empty">Aggiungi delle fasi con date per visualizzare il Gantt.</div>'; return; }

  // Perimetro visibile: "Tutto" mostra l'intero intervallo dei dati (comportamento
  // storico); le altre opzioni sono finestre ancorate a oggi (con un piccolo margine
  // sui giorni passati per non perdere di vista cose appena chiuse/in ritardo),
  // indipendenti dai dati — così il selettore si comporta come un vero calendario.
  let startD, endD;
  if (ganttRange === 'all') {
    startD = new Date(dataMinDate + 'T00:00:00'); startD.setDate(startD.getDate() - 3);
    endD = new Date(dataMaxDate + 'T00:00:00'); endD.setDate(endD.getDate() + 7);
  } else if (ganttRange === 'fiscal_year') {
    [startD, endD] = _fiscalYearBounds(_now, _fiscalYearStartMonth);
  } else {
    const RANGE_FORWARD_DAYS = { auto: 18, week: 7, '2weeks': 14, '3weeks': 21, month: 30 };
    const fwd = RANGE_FORWARD_DAYS[ganttRange] ?? 18;
    startD = new Date(_now.getFullYear(), _now.getMonth(), _now.getDate() - 3);
    endD = new Date(_now.getFullYear(), _now.getMonth(), _now.getDate() + fwd);
    // Nessuna data di inizio fissa: la finestra parte dal task APERTO più vecchio (scaduto incluso),
    // così il ritardo non sparisce mai dal Gantt; "prossime N" limita solo la fine.
    let oldestOpen = null;
    for (const p of data.projects) if (!p.is_background) for (const n of (p.notes || [])) {
      if (n.status === 'done') continue;
      const s0 = n.start_date || n.due_date;
      if (s0 && (!oldestOpen || s0 < oldestOpen)) oldestOpen = s0;
    }
    if (oldestOpen && oldestOpen < _lds(startD)) {
      startD = new Date(oldestOpen + 'T00:00:00'); startD.setDate(startD.getDate() - 1);
    }
    // Vista "automatica": non nasconde lavoro aperto — si estende fino
    // all'ultima data delle attività non completate (max 6 mesi avanti).
    if (ganttRange === 'auto') {
      let lastOpen = null;
      for (const p of data.projects) if (!p.is_background) for (const n of (p.notes || [])) {
        if (n.status === 'done') continue;
        const e0 = n.due_date || n.start_date;
        if (e0 && (!lastOpen || e0 > lastOpen)) lastOpen = e0;
      }
      if (lastOpen) {
        const limit = new Date(_now.getFullYear(), _now.getMonth(), _now.getDate() + 183);
        const want = new Date(lastOpen + 'T00:00:00'); want.setDate(want.getDate() + 3);
        if (want > endD) endD = want < limit ? want : limit;
      }
    }
  }
  const totalMs = endD - startD;
  const totalDays = totalMs / 86400000;
  const startDStr = _lds(startD), endDStr = _lds(endD);
  // Un item [s,e] è visibile se il suo intervallo interseca il perimetro corrente.
  function _inRange(s, e) {
    const ss = (s || '').slice(0, 10), ee = (e || s || '').slice(0, 10);
    return !(ee < startDStr || ss > endDStr);
  }

  function pct(dateStr) {
    const d = new Date(dateStr + 'T00:00:00');
    return Math.max(0, Math.min(100, (d - startD) / totalMs * 100)).toFixed(2);
  }

  const _warnD = new Date(_now); _warnD.setDate(_warnD.getDate()+7);
  const warnCutoff = _lds(_warnD);

  // Compute at-risk milestones (end_date within 7 days + project has blocked/wip notes)
  const atRiskList = [];
  for (const p of data.projects) {
    for (const m of _datedStreams(p)) {
      m._atRisk = p.has_risk_blocker && m.end_date >= todayStr && m.end_date <= warnCutoff;
      m._overdue = m.end_date < todayStr;
      if (m._atRisk) atRiskList.push({ project: p.name, stream: m._isStreamOnly ? m.name : `${m._streamName} · ${m.name}`, end: m.end_date });
    }
  }

  // Build scale header marks
  const zoom = ganttZoom === 'auto'
    ? (totalDays < 60 ? 'day' : totalDays < 180 ? 'week' : 'month')
    : ganttZoom;
  const oneDayPct = 1 / totalDays * 100;

  let scaleMarks = '', monthMarks = '', weekendBandsHtml = '';
  let headerHeight = '20px';

  if (zoom === 'day') {
    headerHeight = '36px';
    // Month row (top): one block per calendar month
    const mCur = new Date(startD.getFullYear(), startD.getMonth(), 1);
    while (mCur <= endD) {
      const clampedStart = mCur < startD ? startD : mCur;
      const nextM = new Date(mCur.getFullYear(), mCur.getMonth()+1, 1);
      const clampedEnd = nextM > endD ? endD : nextM;
      const left = pct(_lds(clampedStart));
      const right = pct(_lds(clampedEnd));
      const width = Math.max(0, parseFloat(right) - parseFloat(left)).toFixed(2);
      const label = mCur.toLocaleDateString('it-IT', {month:'long', year:'numeric'});
      monthMarks += `<div class="gantt-month-mark" style="left:${left}%;width:${width}%;top:0;height:16px;">${label}</div>`;
      mCur.setMonth(mCur.getMonth()+1);
    }
    // Day row (bottom) + weekend bands
    const dCur = new Date(startD);
    while (dCur <= endD) {
      const dow = dCur.getDay();
      const isWeekend = dow === 0 || dow === 6;
      const left = pct(_lds(dCur));
      const w = oneDayPct.toFixed(2);
      const cls = isWeekend ? 'weekend' : 'workday';
      scaleMarks += `<div class="gantt-day-mark ${cls}" style="left:${left}%;width:${w}%;top:18px;height:18px;">${dCur.getDate()}</div>`;
      if (isWeekend) {
        weekendBandsHtml += `<div class="gantt-weekend-band" style="left:${left}%;width:${w}%;"></div>`;
      }
      dCur.setDate(dCur.getDate()+1);
    }
  } else {
    // Week/month zoom — single row, weekend bands for week zoom
    const cur = new Date(startD);
    while (cur <= endD) {
      const left = pct(_lds(cur));
      const width = zoom === 'week' ? (7/totalDays*100).toFixed(2)
                  : (() => {
                      const dim = new Date(cur.getFullYear(), cur.getMonth()+1, 0).getDate();
                      return (dim/totalDays*100).toFixed(2);
                    })();
      const label = zoom === 'week'
        ? `W${getWeekNumber(cur)} · ${cur.toLocaleDateString('it-IT', {day:'2-digit',month:'2-digit'})}`
        : cur.toLocaleDateString('it-IT', {month:'short', year:'2-digit'});
      scaleMarks += `<div class="gantt-scale-mark" style="left:${left}%;width:${width}%">${label}</div>`;
      if (zoom === 'week') cur.setDate(cur.getDate()+7);
      else cur.setMonth(cur.getMonth()+1);
    }
    // Weekend bands for week view
    if (zoom === 'week') {
      const wCur = new Date(startD);
      while (wCur <= endD) {
        const dow = wCur.getDay();
        if (dow === 6 || dow === 0) {
          const left = pct(_lds(wCur));
          weekendBandsHtml += `<div class="gantt-weekend-band" style="left:${left}%;width:${oneDayPct.toFixed(2)}%;"></div>`;
        }
        wCur.setDate(wCur.getDate()+1);
      }
    }
  }

  // Today line
  const todayLeft = pct(todayStr);
  const todayLine = `<div class="gantt-today-line" style="left:${todayLeft}%" title="Oggi"></div>`;

  // Assenze delle persone del Team. In alto: una riga per persona (barre con la breve descrizione).
  // Sullo sfondo: la tinta della persona colora SOLO i progetti a cui lavora (project_ids; null = tutti,
  // per chi lavora su tutti i progetti) — v. _absenceBandsFor più sotto, dentro il blocco di ogni progetto.
  const visibleAbsences = absences.filter(a => _inRange(a.start_date, a.end_date));
  const _absSpan = a => {
    const left = pct(a.start_date);
    const endExcl = new Date(a.end_date + 'T00:00:00'); endExcl.setDate(endExcl.getDate()+1);
    const width = Math.max(parseFloat(pct(_lds(endExcl))) - parseFloat(left), oneDayPct).toFixed(2);
    return {left, width};
  };
  const _fmtShort = iso => iso.slice(8, 10) + '/' + iso.slice(5, 7);
  const _absenceBandsFor = p => visibleAbsences
    .filter(a => a.project_ids === null || a.project_ids.includes(p.id))
    .map(a => { const {left, width} = _absSpan(a);
      return `<div class="gantt-abs-band" style="left:${left}%;width:${width}%;background:${a.color || '#8b93d6'};" title="${escHtml(a.person)}${a.description ? ' — ' + escHtml(a.description) : ''}"></div>`; })
    .join('');

  // Periodi (frozen zone, UAT, produzione...): sfondo verticale per cliente (o solo per un suo progetto);
  // senza cliente valgono per tutti. Sono note con tag "periodo", non righe del Gantt.
  const visiblePeriods = (data.periods || []).filter(x => _inRange(x.start_date, x.end_date));
  const _periodBandsFor = p => visiblePeriods
    .filter(x => (!x.cliente || (p.client_name || '').toLowerCase() === x.cliente.toLowerCase())
              && (!x.project || p.name.toLowerCase() === x.project.toLowerCase()))
    .map(x => { const {left, width} = _absSpan(x);
      return `<div class="gantt-period-band" style="left:${left}%;width:${width}%;--pc:${x.color};" title="${escHtml(x.content)} (${_fmtShort(x.start_date)}–${_fmtShort(x.end_date)})"><span>${escHtml(x.content)}</span></div>`; })
    .join('');

  // Chiusure ufficio (festività, ponti): fascia grigia su TUTTI i clienti, nello strato dei weekend.
  window._ganttClosures = data.closures || [];
  for (const c of window._ganttClosures.filter(c => _inRange(c.start_date, c.end_date))) {
    const {left, width} = _absSpan(c);
    weekendBandsHtml += `<div class="gantt-closure-band" style="left:${left}%;width:${width}%;" title="${escHtml(c.label)} (${_fmtShort(c.start_date)}–${_fmtShort(c.end_date)})"><span>${escHtml(c.label)}</span></div>`;
  }
  if (document.getElementById('closures-panel')?.style.display === 'block') renderClosuresPanel();

  const people = new Map();
  for (const a of visibleAbsences) {
    if (!people.has(a.person_id)) people.set(a.person_id, {name: a.person, color: a.color || '#8b93d6', list: []});
    people.get(a.person_id).list.push(a);
  }
  const absenceRowsHtml = people.size ? `
    <div class="gantt-row" style="margin-bottom:2px;position:relative;z-index:1;">
      <div class="gantt-row-label project">🌴 Assenze</div>
      <div class="gantt-row-track" style="height:4px;"><div class="gantt-track-bg" style="opacity:0.3"></div>${todayLine}</div>
    </div>
    ${[...people.values()].map(person => `
      <div class="gantt-row">
        <div class="gantt-row-label"><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${person.color};margin-right:6px;"></span>${escHtml(person.name)}</div>
        <div class="gantt-row-track">
          <div class="gantt-track-bg"></div>
          ${todayLine}
          ${person.list.map(a => { const {left, width} = _absSpan(a);
            return `<div class="gantt-bar gantt-abs-bar" style="left:${left}%;width:${width}%;background:${person.color};color:${_contrastText(person.color)};" title="${escHtml(person.name)}: ${a.start_date} → ${a.end_date}${a.description ? ' — ' + escHtml(a.description) : ''}">
              <span class="gantt-bar-label">${a.description ? escHtml(a.description) : 'assente'} <span style="opacity:.75;">${_fmtShort(a.start_date)}–${_fmtShort(a.end_date)}</span></span></div>`; }).join('')}
        </div>
      </div>`).join('')}
  ` : '';

  // Solo le fasi che ricadono nel perimetro visibile — un progetto compare nel
  // grafico solo se ne ha almeno una in vista (stesso criterio di prima, ma
  // ristretto al periodo selezionato invece che a tutto lo storico).
  function _rangeDatedStreams(p) {
    return _datedStreams(p).filter(m => _inRange(m.start_date, m.end_date));
  }

  // Ordina i progetti per cliente, poi per nome progetto, poi per data fine (ASC) —
  // i progetti senza cliente vanno in fondo.
  function _projectEndDate(p) {
    return _rangeDatedStreams(p).reduce((max, m) => (!max || m.end_date > max) ? m.end_date : max, null);
  }
  // Ogni progetto normale (non sfondo) compare nel grafico anche senza nessuno
  // Stream datato — basta che esista (creato automaticamente da una nota con
  // cliente+progetto): resta una riga senza barre finché non gli si aggiungono
  // date, così è visibile e modificabile da qui invece di sparire nel nulla.
  const chartProjects = data.projects.filter(p => !p.is_background);
  chartProjects.sort((a, b) => {
    const aHasClient = !!a.client_name, bHasClient = !!b.client_name;
    if (aHasClient !== bHasClient) return aHasClient ? -1 : 1;
    const ca = (a.client_name || '').toLowerCase(), cb = (b.client_name || '').toLowerCase();
    if (ca !== cb) return ca < cb ? -1 : 1;
    const na = a.name.toLowerCase(), nb = b.name.toLowerCase();
    if (na !== nb) return na < nb ? -1 : 1;
    const ea = _projectEndDate(a) || '', eb = _projectEndDate(b) || '';
    return ea < eb ? -1 : ea > eb ? 1 : 0;
  });

  // Build rows (assenze in cima, poi progetti normali)
  // In stampa, ogni cliente deve stare su una pagina propria (vedi
  // .gantt-client-page in app.css): i progetti sono già ordinati per cliente,
  // quindi basta aprire un nuovo wrapper quando il client_id cambia.
  let rowsHtml = absenceRowsHtml;
  let _lastClientKey;
  for (const p of chartProjects) {
    const clientKey = p.client_id || 'none';
    if (clientKey !== _lastClientKey) {
      if (_lastClientKey !== undefined) rowsHtml += `</div>`;
      rowsHtml += `<div class="gantt-client-page">`;
      _lastClientKey = clientKey;
    }
    const _projStart = rowsHtml.length;      // tutto ciò che segue, fino a fine progetto, finisce nel suo blocco
    const datedMs = _rangeDatedStreams(p);
    const projectLabel = p.client_name ? `${escHtml(p.client_name)} - ${escHtml(p.name)}` : escHtml(p.name);
    // Il periodo del progetto (se impostato) racchiude visivamente i suoi
    // Stream sottostanti — è il progetto principale, gli Stream vivono dentro.
    const hasProjectPeriod = p.start_date && p.end_date && _inRange(p.start_date, p.end_date);
    let projectBarHtml = '';
    if (hasProjectPeriod) {
      const pLeft = pct(p.start_date);
      const pEndExcl = new Date(p.end_date + 'T00:00:00'); pEndExcl.setDate(pEndExcl.getDate()+1);
      const pWidth = Math.max(parseFloat(pct(_lds(pEndExcl))) - parseFloat(pLeft), oneDayPct).toFixed(2);
      projectBarHtml = `<div class="gantt-project-bar" style="left:${pLeft}%;width:${pWidth}%;border-color:${p.color};" title="Periodo progetto: ${p.start_date} → ${p.end_date}"></div>`;
    }
    // Project label row
    rowsHtml += `
    <div class="gantt-row" style="margin-bottom:2px;margin-top:12px;position:relative;z-index:1;">
      <div class="gantt-row-label project">${projectLabel}</div>
      <div class="gantt-row-track" style="height:${hasProjectPeriod ? '10px' : '4px'};"><div class="gantt-track-bg" style="opacity:0.3"></div>${todayLine}${projectBarHtml}</div>
    </div>`;

    // Righe Stream: ogni Stream del progetto compare come intestazione (anche
    // senza fasi datate in perimetro — stesso criterio "sempre visibile" già
    // usato per i progetti, un livello più in basso), con sotto una riga per
    // ciascuna delle sue fasi datate in perimetro (le altre fasi restano
    // visibili solo nel pannello laterale).
    const phasesByStream = new Map();
    for (const ph of datedMs) {
      if (!phasesByStream.has(ph._streamId)) phasesByStream.set(ph._streamId, []);
      phasesByStream.get(ph._streamId).push(ph);
    }
    const _projStreams = p.streams || [];
    _projStreams.forEach((s, streamIdx) => {
      const sColor = _streamColor(p.color, streamIdx, _projStreams.length);
      // Date effettive dello Stream, già calcolate dal backend: aggregato
      // min/max delle sue Fasi se ne ha, altrimenti le date proprie dello
      // Stream (v. crud._stream_data) — sempre mostrate quando presenti, non
      // solo con più di una fase: uno Stream senza fasi non avrebbe
      // altrimenti alcuna barra propria sulla timeline.
      const streamPhases = (phasesByStream.get(s.id) || []).filter(ph => !ph._isStreamOnly);
      let streamBarHtml = '';
      if (s.start_date && s.end_date && _inRange(s.start_date, s.end_date)) {
        const sLeft = pct(s.start_date);
        const sEndExcl = new Date(s.end_date + 'T00:00:00'); sEndExcl.setDate(sEndExcl.getDate()+1);
        const sWidth = Math.max(parseFloat(pct(_lds(sEndExcl))) - parseFloat(sLeft), oneDayPct).toFixed(2);
        // Lo Stream si distingue dalle sue Fasi sottostanti con un riempimento
        // pieno (le Fasi invece restano a solo bordo, v. sotto).
        streamBarHtml = `<div class="gantt-project-bar" style="left:${sLeft}%;width:${sWidth}%;background:${sColor};border:none;opacity:0.45;" title="${escHtml(s.name)}: ${s.start_date} → ${s.end_date}"></div>`;
      }
      rowsHtml += `
      <div class="gantt-row" style="margin-bottom:2px;margin-top:6px;position:relative;z-index:1;">
        <div class="gantt-row-label" style="font-size:0.68rem;font-weight:600;color:var(--text-dim);padding-left:6px;" title="${escHtml(s.name)}">${escHtml(s.name)}</div>
        <div class="gantt-row-track" style="height:${streamBarHtml ? '8px' : '3px'};"><div class="gantt-track-bg" style="opacity:0.2"></div>${todayLine}${streamBarHtml}</div>
      </div>`;

      for (const ph of streamPhases) {
        const barLeft = pct(ph.start_date);
        const barRight = pct(ph.end_date);
        const barWidth = Math.max(parseFloat(barRight) - parseFloat(barLeft), oneDayPct).toFixed(2);
        const riskBadge = ph._atRisk ? ' ⚠️' : '';
        const riskStyle = ph._atRisk
          ? `outline: 2px solid var(--yellow); outline-offset: 1px;`
          : ph._overdue ? `opacity:0.6;` : '';
        const labelStyle = ph._atRisk ? 'color:var(--yellow);font-weight:600;' : '';
        // Una nota agganciata direttamente allo Stream si comporta come una
        // fase (barra, rischio, ecc.) ma resta cliccabile per aprire la nota.
        // Distinzione visiva richiesta: la Fase vera è solo bordo colorato
        // (il riempimento pieno è riservato allo Stream, v. sopra); la nota
        // invece è a colore pieno ma non mostra il proprio testo dentro la
        // barra (già cliccabile a sinistra) — solo icona di stato + date,
        // così resta leggibile anche su barre strette.
        const isNotePhase = !!ph.is_note;
        const doneBarStyle = (isNotePhase && ph.status === 'done') ? 'opacity:0.6;' : '';
        const nameHtml = isNotePhase
          ? `<a href="#" onclick="goToNote(event,'${ph.created_at}',${ph.note_id})" style="color:inherit;text-decoration:none;" onmouseover="this.style.color='var(--accent)'" onmouseout="this.style.color=''">📝 ${escHtml(ph.name)}</a>`
          : escHtml(ph.name);
        const barStyle = isNotePhase
          ? `background:${sColor};${riskStyle}${doneBarStyle}`
          : `background:transparent;border:2px solid ${sColor};color:${sColor};${riskStyle}`;
        const barContent = isNotePhase
          ? `${STATUS_EMOJI[ph.status] || '⬜'} ${ph.start_date} → ${ph.end_date}`
          : `${escHtml(ph.name)}${riskBadge}`;
        rowsHtml += `
        <div class="gantt-row gantt-phase-row">
          <div class="gantt-row-label" title="${escHtml(ph.name)}" style="${labelStyle}padding-left:16px;">${nameHtml}${riskBadge}</div>
          <div class="gantt-row-track">
            <div class="gantt-track-bg"></div>
            ${todayLine}
            <div class="gantt-bar" style="left:${barLeft}%;width:${barWidth}%;${barStyle}" title="${ph.start_date} → ${ph.end_date}">
              <span class="gantt-bar-label">${barContent}</span>
            </div>
          </div>
        </div>`;
        // Sub-task notes linked to this milestone, già ordinate per periodo dal
        // backend (solo quelle visibili nel perimetro corrente e non nascoste)
        const visibleLinkedNotes = (ph.linked_notes || []).filter(ln => {
          if (hiddenNotes.has(ln.id)) return false;
          // v. commento sullo stesso pattern per le note di progetto sopra:
          // solo inizio senza scadenza = lavoro aperto, niente limite indietro.
          if (ln.start_date && !ln.due_date) return _inRange(ln.start_date, endDStr);
          const d = ln.start_date || ln.due_date || ln.created_at;
          return _inRange(d, d);
        });
        if (visibleLinkedNotes.length) {
          for (const ln of visibleLinkedNotes) {
            const lnDate = ln.start_date || ln.due_date || ln.created_at;
            const statusIcon = STATUS_EMOJI[ln.status] || '·';
            const doneStyle = ln.status === 'done' ? 'opacity:0.4;text-decoration:line-through' : '';
            // Se ha sia start che due date, una barra (start -> due), non solo un puntino.
            const markerHtml = (ln.start_date && ln.due_date)
              ? (() => {
                  const barLeft = pct(ln.start_date);
                  const barRight = pct(ln.due_date);
                  const barWidth = Math.max(parseFloat(barRight) - parseFloat(barLeft), oneDayPct).toFixed(2);
                  return `<div class="gantt-subnote-bar" style="left:${barLeft}%;width:${barWidth}%;background:${sColor};${ln.status==='done'?'opacity:0.35':''}" title="${escHtml(ln.content)} (${ln.start_date} → ${ln.due_date})"></div>`;
                })()
              : `<div class="gantt-subnote-pin" style="left:${pct(lnDate)}%;background:${sColor};${ln.status==='done'?'opacity:0.35':''}" title="${escHtml(ln.content)} (${lnDate})"></div>`;
            rowsHtml += `
            <div class="gantt-row gantt-subnote-row">
              <div class="gantt-row-label" style="${doneStyle};padding-left:28px;font-size:0.64rem;gap:4px;">
                <span style="font-size:0.7em;">${statusIcon}</span>
                <a href="#" onclick="goToNote(event,'${ln.created_at}')"
                   style="color:var(--text-dim);text-decoration:none;"
                   onmouseover="this.style.color='var(--accent)'"
                   onmouseout="this.style.color='var(--text-dim)'">${escHtml(ln.content)}</a>
              </div>
              <div class="gantt-row-track" style="height:20px;">
                ${todayLine}
                ${markerHtml}
              </div>
            </div>`;
          }
        }
      }
    });

    // Una riga per ogni nota del progetto non già rappresentata altrove (Fase o
    // Stream diretto) — visibile comunque anche senza alcuna data (piazzata
    // sulla data di creazione) o con la sola start_date (piazzata lì): la
    // barra "start → due" si mostra solo quando entrambe le date ci sono,
    // altrimenti un puntino/emoji di stato sull'unica data disponibile.
    for (const n of p.notes.filter(n => {
      if (hiddenNotes.has(n.id)) return false;
      // Completati e già conclusi prima di oggi: sono storia, non servono a pianificare.
      if (n.status === 'done' && (n.due_date || n.start_date || n.created_at) < todayStr) return false;
      // Solo inizio, nessuna scadenza: è lavoro aperto/in corso, senza una
      // fine nota — non va nascosto solo perché è iniziato più di qualche
      // giorno fa (il perimetro di default guarda solo 3gg indietro). Resta
      // visibile finché il suo inizio non è nel futuro oltre la finestra
      // corrente, ignorando il limite all'indietro.
      if (n.start_date && !n.due_date) return _inRange(n.start_date, endDStr);
      const s = n.start_date || n.due_date || n.created_at;
      const e = n.due_date || n.start_date || n.created_at;
      return _inRange(s, e);
    })) {
      const anchor = n.start_date || n.due_date || n.created_at;
      const hasBar = n.start_date && n.due_date;
      const assigneeTip = n.assignee ? ` · @${n.assignee}` : '';
      const dateTip = hasBar ? `${n.start_date} → ${n.due_date}`
        : n.start_date ? `da ${n.start_date}`
        : n.due_date ? n.due_date
        : `creata ${anchor}`;
      const tooltip = `(${dateTip})${assigneeTip}`;
      const labelText = `#${n.id} ${n.content}`;
      const doneStyle = n.status === 'done' ? 'opacity:0.45;text-decoration:line-through' : '';
      const isPlainTodo = !n.status || n.status === 'todo';
      // rosso solo se scaduta e non completata; altrimenti il colore del progetto
      const taskColor = (n.status !== 'done' && (n.due_date || '9999') < todayStr) ? 'var(--red)' : p.color;
      const markerHtml = hasBar
        ? (() => {
            const barLeft = pct(n.start_date);
            const barRight = pct(n.due_date);
            const barWidth = Math.max(parseFloat(barRight) - parseFloat(barLeft), oneDayPct).toFixed(2);
            // Il ✅ va in testa all'etichetta (non in coda): con barre strette il
            // testo viene troncato con "…" e un suffisso finirebbe sempre tagliato.
            const doneBadge = n.status === 'done' ? '✅ ' : '';
            return `<div class="gantt-bar" style="left:${barLeft}%;width:${barWidth}%;background:${taskColor};color:${taskColor==='var(--red)'?'#fff':_contrastText(p.color)};${n.status==='done'?'opacity:0.55':''}" title="${escHtml(tooltip)}">
                      <span class="gantt-bar-label">${doneBadge}${escHtml(n.content)}</span>
                    </div>`;
          })()
        : (isPlainTodo
            ? `<div class="gantt-diamond overdue" style="left:${pct(anchor)}%;background:${taskColor};" title="${escHtml(tooltip)}"></div>`
            : `<div class="gantt-note-emoji" style="left:${pct(anchor)}%;" title="${escHtml(tooltip)}">${STATUS_EMOJI[n.status] || '⬜'}</div>`);
      const _isBlocker = (n.blocks || []).length > 0 && n.status !== 'done';
      const _isBlocked = (n.blocked_by || []).length > 0 && n.status !== 'done';
      const _depCls = (_isBlocker ? ' gantt-is-blocker' : '') + (_isBlocked ? ' gantt-is-blocked' : '');
      const _depBadge = (_isBlocker ? '<span class="gantt-dep-badge" title="Blocca altri task">🚧</span>' : '')
        + (_isBlocked ? '<span class="gantt-dep-badge" title="In attesa di un altro task">⛓️</span>' : '');
      // Occorrenze future di un task ricorrente: sbiadite, solo indicative (nascono quando completi l'attuale).
      const _durDays = hasBar ? Math.round((new Date(n.due_date) - new Date(n.start_date)) / 86400000) : 0;
      const ghostHtml = (n.future || []).filter(f => _inRange(f, f)).map(f => {
        const label = `🔁 ${n.content} — prossima occorrenza ${f} (si crea quando completi questa)`;
        if (!hasBar) return `<div class="gantt-diamond gantt-ghost" style="left:${pct(f)}%;background:${p.color};" title="${escHtml(label)}"></div>`;
        const fs = new Date(f + 'T00:00:00'); fs.setDate(fs.getDate() - _durDays);
        const fl = pct(_lds(fs));
        const fw = Math.max(parseFloat(pct(f)) - parseFloat(fl), oneDayPct).toFixed(2);
        return `<div class="gantt-bar gantt-ghost" style="left:${fl}%;width:${fw}%;background:${p.color};" title="${escHtml(label)}"></div>`;
      }).join('');
      rowsHtml += `
      <div class="gantt-row gantt-notes-row${_depCls}">
        <div class="gantt-row-label" style="${doneStyle}">${_depBadge}
          <a href="#" onclick="goToNote(event,'${n.created_at}')" title="${escHtml(tooltip)}" style="color:var(--text-dim);text-decoration:none;font-size:0.68rem;font-style:italic;" onmouseover="this.style.color='var(--accent)'" onmouseout="this.style.color='var(--text-dim)'">${escHtml(labelText)}</a>
        </div>
        <div class="gantt-row-track" style="height:24px;" data-nid="${n.id}" data-blocked-by="${(n.blocked_by || []).join(',')}">
          ${todayLine}
          ${ghostHtml}
          ${markerHtml}
        </div>
      </div>`;
    }
    // Sfondo delle assenze: solo delle persone che lavorano su QUESTO progetto, disegnato nel suo blocco
    const _bands = _periodBandsFor(p) + _absenceBandsFor(p);
    if (_bands) {
      const _segment = rowsHtml.slice(_projStart);
      rowsHtml = rowsHtml.slice(0, _projStart)
        + `<div class="gantt-proj-block"><div class="gantt-abs-layer">${_bands}</div>${_segment}</div>`;
    }
  }
  if (_lastClientKey !== undefined) rowsHtml += `</div>`;

  const warningPanel = atRiskList.length ? `
  <div style="background:rgba(234,179,8,0.08);border:1px solid var(--yellow);border-radius:8px;padding:10px 14px;margin-bottom:14px;font-size:0.78rem;">
    <div style="font-weight:700;color:var(--yellow);margin-bottom:6px;">⚠️ ${atRiskList.length} stream a rischio</div>
    ${atRiskList.map(r => `<div style="color:var(--text-muted);margin-bottom:2px;">· <strong style="color:var(--text)">${escHtml(r.project)}</strong> — ${escHtml(r.stream)} <span style="color:var(--red)">(scade ${r.end})</span></div>`).join('')}
  </div>` : '';

  chart.innerHTML = warningPanel + `
  <div class="gantt-container">
    <div class="gantt-header-row">
      <div class="gantt-label-col"></div>
      <div class="gantt-scale" style="position:relative;height:${headerHeight};">
        ${monthMarks}
        ${scaleMarks}
      </div>
    </div>
    <div class="gantt-body" style="position:relative;">
      <div style="position:absolute;left:15rem;right:0;top:0;bottom:0;overflow:hidden;pointer-events:none;z-index:0;">
        ${weekendBandsHtml}
      </div>
      ${rowsHtml}
    </div>
  </div>`;
  drawGanttDeps(chart);
  if (!window._ganttDepsResizeBound) {
    window._ganttDepsResizeBound = true;
    window.addEventListener('resize', () => {
      const c = document.getElementById('gantt-chart');
      if (c && c.offsetParent) drawGanttDeps(c);
    });
  }
}

// Frecce blocker → task bloccato sopra il Gantt. Si misurano le posizioni reali
// degli elementi (le righe sono separate), quindi va richiamata dopo ogni render/resize.
function drawGanttDeps(chart) {
  const body = chart.querySelector('.gantt-body');
  if (!body) return;
  const old = body.querySelector('.gantt-deps-svg');
  if (old) old.remove();
  const tracks = {};
  body.querySelectorAll('.gantt-row-track[data-nid]').forEach(t => { tracks[t.dataset.nid] = t; });
  const base = body.getBoundingClientRect();
  const markerOf = t => t.querySelector('.gantt-bar:not(.gantt-ghost), .gantt-diamond:not(.gantt-ghost), .gantt-note-emoji');
  const lines = [];
  Object.values(tracks).forEach(t => {
    const toM = markerOf(t);
    if (!toM || !t.dataset.blockedBy) return;
    const to = toM.getBoundingClientRect();
    t.dataset.blockedBy.split(',').filter(Boolean).forEach(bid => {
      const bt = tracks[bid];
      const fromM = bt && markerOf(bt);
      if (!fromM) return;  // blocker in un altro progetto/contesto non visibile: niente freccia
      const from = fromM.getBoundingClientRect();
      const done = bt.closest('.gantt-notes-row').querySelector('.gantt-row-label[style*="line-through"]');
      const x1 = from.right - base.left, y1 = from.top + from.height / 2 - base.top;
      const x2 = to.left - base.left,   y2 = to.top + to.height / 2 - base.top;
      const mid = Math.max(x1 + 10, Math.min(x2 - 10, (x1 + x2) / 2));
      const path = x2 >= x1 + 20
        ? `M${x1},${y1} H${mid} V${y2} H${x2 - 2}`
        : `M${x1},${y1} H${x1 + 10} V${(y1 + y2) / 2} H${x2 - 10} V${y2} H${x2 - 2}`;  // all'indietro: scalino
      lines.push(`<path d="${path}" class="gantt-dep-line${done ? ' done' : ''}" marker-end="url(#gantt-arrow)"/>`);
    });
  });
  if (!lines.length) return;
  body.insertAdjacentHTML('beforeend',
    `<svg class="gantt-deps-svg" width="${base.width}" height="${base.height}">
       <defs><marker id="gantt-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">
         <path d="M0,0 L8,4 L0,8 z" fill="var(--red)"/></marker></defs>${lines.join('')}</svg>`);
}

function toggleClosures() {
  const p = document.getElementById('closures-panel');
  p.style.display = p.style.display === 'block' ? 'none' : 'block';
  if (p.style.display === 'block') renderClosuresPanel();
}

async function addItalianHolidays() {
  const y = document.getElementById('closure-year');
  const year = parseInt(y.value, 10) || new Date().getFullYear();
  const res = await apiFetch(`/api/gantt/closures/italian-holidays?year=${year}`, {method: 'POST'});
  if (!res.ok) { toast('Anno non valido', 'error'); return; }
  const {added} = await res.json();
  toast(added ? `Aggiunte ${added} festività ${year}` : `Festività ${year} già presenti`);
  await loadGantt();
}

function renderClosuresPanel() {
  const y = document.getElementById('closure-year');
  if (!y.value) y.value = new Date().getFullYear();
  const list = window._ganttClosures || [];
  document.getElementById('closures-list').innerHTML = list.length
    ? list.map(c => `<div style="display:flex;gap:8px;align-items:center;padding:2px 0;">
        <span>🏢 <strong>${escHtml(c.label)}</strong> · ${c.start_date.split('-').reverse().join('/')}${c.end_date !== c.start_date ? ' → ' + c.end_date.split('-').reverse().join('/') : ''}</span>
        <button class="gantt-btn-sm" type="button" onclick="removeClosure('${c.id}')" title="Elimina">✕</button></div>`).join('')
    : '<div style="color:var(--text-muted);">Nessuna chiusura definita.</div>';
}

async function addClosure(e) {
  e.preventDefault();
  const start = document.getElementById('closure-start').value;
  const end = document.getElementById('closure-end').value;
  const label = document.getElementById('closure-label').value.trim();
  if (!start) { toast('Indica la data di inizio', 'error'); return; }
  const res = await apiFetch('/api/gantt/closures', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({start_date: start, end_date: end || null, label})});
  if (!res.ok) { toast((await res.json().catch(() => ({}))).detail || 'Errore', 'error'); return; }
  e.target.reset();
  await loadGantt();
}

async function removeClosure(id) {
  const res = await apiFetch(`/api/gantt/closures/${id}`, {method: 'DELETE'});
  if (!res.ok) { toast('Errore eliminazione', 'error'); return; }
  await loadGantt();
}

function getWeekNumber(d) {
  const date = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()));
  const dayNum = date.getUTCDay() || 7;
  date.setUTCDate(date.getUTCDate() + 4 - dayNum);
  const yearStart = new Date(Date.UTC(date.getUTCFullYear(), 0, 1));
  return Math.ceil((((date - yearStart) / 86400000) + 1) / 7);
}

async function deleteGanttProject(id, e) {
  e.stopPropagation();
  try {
    const res = await apiFetch(`/api/gantt/projects/${id}`, {method:'DELETE'});
    if (!res.ok) throw new Error();
    toast('Progetto eliminato');
    await loadGantt();
  } catch { toast('Errore eliminazione', 'error'); }
}

function editNoteStream(e, noteId, currentKey, project) {
  e.stopPropagation();
  const existing = document.getElementById('ms-picker');
  if (existing) { const prev = existing._noteId; existing.remove(); if (prev === noteId) return; }

  const btn = e.currentTarget;
  const rect = btn.getBoundingClientRect();
  const picker = document.createElement('div');
  picker.id = 'ms-picker';
  picker._noteId = noteId;
  picker.style.cssText = `position:fixed;top:${rect.bottom + 4}px;left:${rect.left}px;background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:4px;z-index:1000;min-width:200px;max-height:280px;overflow-y:auto;box-shadow:0 4px 20px rgba(0,0,0,0.35);`;
  picker.innerHTML = `
    <div style="padding:3px 8px 5px;font-size:0.62rem;color:var(--text-dim);font-weight:700;text-transform:uppercase;letter-spacing:0.05em;">Collega a fase o stream</div>
    <div class="ms-pick-item${!currentKey?' ms-pick-active':''}" onclick="setNoteStreamLink(${noteId},'')">— nessuna</div>
    <div id="ms-pick-body"><div style="padding:6px 10px;font-size:0.72rem;color:var(--text-muted);">Caricamento…</div></div>`;
  document.body.appendChild(picker);

  const closeHandler = (ev) => {
    if (!picker.contains(ev.target)) { picker.remove(); document.removeEventListener('click', closeHandler); }
  };
  setTimeout(() => document.addEventListener('click', closeHandler), 0);

  // Tutti gli Stream e le Fasi del contesto (non solo quelli del progetto
  // della nota — la nota potrebbe non avere un campo "progetto" testuale
  // valorizzato se è stata collegata direttamente tramite il campo "fase").
  // Uno Stream senza fasi si può agganciare direttamente (📁): la nota stessa
  // fa da "fase" nel Gantt — utile per lavoro semplice, es. "attività extra".
  apiFetch('/api/gantt/streams/all')
    .then(r => r.json()).then(data => {
      const body = document.getElementById('ms-pick-body');
      if (!body) return;
      if (!data.streams.length) {
        body.innerHTML = `<div style="padding:6px 10px;font-size:0.72rem;color:var(--text-muted);">Nessuno stream disponibile</div>`;
        return;
      }
      body.innerHTML = data.streams.map(s => {
        const icon = s.key.startsWith('stream:') ? '📁' : '🏁';
        return `<div class="ms-pick-item${s.key===currentKey?' ms-pick-active':''}" onclick="setNoteStreamLink(${noteId},'${s.key}')">${icon} ${escHtml(s.label)}</div>`;
      }).join('');
    });
}

async function setNoteStreamLink(noteId, key) {
  const picker = document.getElementById('ms-picker');
  if (picker) picker.remove();
  let body;
  if (!key) {
    body = { clear_milestone: true, clear_stream_id: true };
  } else {
    const [kind, idStr] = key.split(':');
    const id = parseInt(idStr, 10);
    body = kind === 'stream' ? { stream_id: id } : { milestone_id: id };
  }
  try {
    await apiFetch(`/api/notes/${noteId}`, {
      method: 'PATCH',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify(body)
    });
    await loadNotes();
    toast(key ? 'Nota collegata' : 'Collegamento rimosso', 'success');
  } catch { toast('Errore', 'error'); }
}

function _findStreamById(streamId) {
  if (!ganttData) return null;
  for (const project of ganttData.projects) {
    const s = (project.streams || []).find(s => s.id === streamId);
    if (s) return s;
  }
  return null;
}

function _findPhaseById(phaseId) {
  if (!ganttData) return null;
  for (const project of ganttData.projects) {
    for (const s of (project.streams || [])) {
      const ph = (s.phases || []).find(ph => ph.id === phaseId);
      if (ph) return ph;
    }
  }
  return null;
}

function editGanttPhase(phaseId) {
  const phase = _findPhaseById(phaseId);
  if (!phase) return;

  const item = document.querySelector(`.gantt-ms-item[data-pid="${phaseId}"]`);
  if (!item || item.classList.contains('editing')) return;
  item.classList.add('editing');
  item.innerHTML = `
    <form class="gantt-ms-edit-form" onsubmit="saveGanttPhase(event,${phaseId})">
      <input class="gantt-input" name="name" value="${escHtml(phase.name)}" maxlength="80" required>
      <div class="gantt-ms-edit-dates">
        <input class="gantt-input" type="date" name="start" value="${phase.start_date || ''}">
        <input class="gantt-input" type="date" name="end" value="${phase.end_date || ''}">
      </div>
      <div class="gantt-ms-edit-actions">
        <button type="submit" class="gantt-btn-sm">Salva</button>
        <button type="button" class="gantt-btn-sm" onclick="event.stopPropagation();loadGantt()">Annulla</button>
      </div>
    </form>
  `;
  item.querySelector('input[name="start"]').focus();
}

async function saveGanttPhase(e, phaseId) {
  e.preventDefault();
  e.stopPropagation();
  const form = e.target;
  const name = form.name.value.trim();
  const start = form.start.value;
  const end = form.end.value;
  if (!name) return;
  try {
    const res = await apiFetch(`/api/gantt/phases/${phaseId}`, {
      method: 'PATCH',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({name, start_date: start, end_date: end}),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Errore');
    }
    toast('Fase aggiornata', 'success');
    await loadGantt();
    if (activeTab === 'due') await loadDueNotes();
    if (activeTab === 'focus') await loadFocus();
  } catch(err) {
    toast(err.message || 'Errore aggiornamento fase', 'error');
  }
}

// ── Dependencies ──────────────────────────────────────────────────────────────
const STATUS_ICON = {todo:'⬜',wip:'🔄',waiting:'⏳',blocked:'🚫',done:'✅'};
let _openDepsPanel = null;

// La stessa scheda può essere disegnata in più viste (Note, Oggi, Clienti…) con gli stessi id:
// getElementById restituirebbe la copia della vista NASCOSTA. Si usa sempre l'istanza visibile.
function _visibleById(id) {
  const all = document.querySelectorAll(`[id="${id}"]`);
  // la visibilità si giudica dalla SCHEDA che contiene l'elemento: un pannello chiuso è display:none
  // anche nella vista giusta, quindi non basta guardare l'elemento stesso
  return [...all].find(el => ((el.closest('.note-item') || el).offsetParent !== null)) || all[0] || null;
}

// ── Link collegati a una nota (es. "Compilare Business Requirements" → il file nei Link) ──
function _linkChipsHtml(noteId, links) {
  return links.map(l => `<span class="dep-chip" style="display:inline-flex;gap:4px;align-items:center;">
      <a href="${escHtml(l.url)}" target="_blank" rel="noopener noreferrer" style="color:inherit;text-decoration:none;" title="${escHtml(l.url)}">🔗 ${escHtml(l.title)}</a>
      <span onclick="detachLink(${noteId}, ${l.id})" title="Scollega dalla nota" style="cursor:pointer;opacity:.7;">✕</span></span>`).join('')
    + `<span class="dep-chip add-dep" onclick="toggleLinkPanel(${noteId})" title="Collega un link salvato a questa nota">+ link</span>`;
}

function _refreshLinkChips(noteId, links) {
  document.querySelectorAll(`[id="link-chips-${noteId}"]`).forEach(row => {
    row.style.marginTop = links.length ? '5px' : '0';
    row.innerHTML = _linkChipsHtml(noteId, links);
  });
}

async function toggleLinkPanel(noteId) {
  const panel = _visibleById(`link-panel-${noteId}`);
  if (!panel) return;
  if (panel.classList.contains('open')) { panel.classList.remove('open'); return; }
  panel.classList.add('open');
  await refreshLinkPanel(noteId);
}

async function refreshLinkPanel(noteId, query = '') {
  const panel = _visibleById(`link-panel-${noteId}`);
  if (!panel || !panel.classList.contains('open')) return;
  const all = await (await apiFetch('/api/links?sort=title')).json();
  const mine = all.filter(l => l.note_id === noteId);
  _refreshLinkChips(noteId, mine);
  const q = query.toLowerCase();
  const matches = all.filter(l => l.note_id !== noteId
    && (!q || [l.title, l.url, l.cliente, l.project].some(v => (v || '').toLowerCase().includes(q)))).slice(0, 8);
  panel.innerHTML = `
    <div class="deps-section-title">🔗 Collega un link salvato</div>
    <input class="dep-search-input" id="link-search-${noteId}" value="${escHtml(query)}" placeholder="Cerca per nome, cliente, progetto…" autocomplete="off"
           oninput="refreshLinkPanel(${noteId}, this.value)">
    ${matches.length ? matches.map(l => `
      <div class="dep-search-item" onclick="attachLink(${noteId}, ${l.id})" title="${escHtml(l.url)}">
        <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escHtml(l.title)}</span>
        <span style="color:var(--text-dim);font-size:0.7rem;">${escHtml([l.cliente, l.project].filter(Boolean).join(' › '))}</span>
      </div>`).join('') : '<div style="padding:6px 2px;color:var(--text-dim);font-size:0.75rem;">Nessun link trovato (salvalo prima nel tab 🔗 Link).</div>'}`;
  if (query) { const i = document.getElementById(`link-search-${noteId}`); if (i) { i.focus(); i.setSelectionRange(query.length, query.length); } }
}

async function _setLinkNote(linkId, noteId) {
  const res = await apiFetch(`/api/links/${linkId}`, {method: 'PATCH', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({note_id: noteId})});
  if (!res.ok) toast('Errore', 'error');
  return res.ok;
}
async function attachLink(noteId, linkId) { if (await _setLinkNote(linkId, noteId)) await refreshLinkPanel(noteId); }
async function detachLink(noteId, linkId) {
  if (await _setLinkNote(linkId, null)) {
    const all = await (await apiFetch('/api/links?sort=title')).json();
    _refreshLinkChips(noteId, all.filter(l => l.note_id === noteId));
    await refreshLinkPanel(noteId);
  }
}

async function toggleDepsPanel(noteId) {
  const panel = _visibleById(`deps-panel-${noteId}`);
  if (!panel) return;
  if (panel.classList.contains('open')) {
    panel.classList.remove('open');
    _openDepsPanel = null;
    return;
  }
  // Close any other open panel
  if (_openDepsPanel && _openDepsPanel !== noteId) {
    document.querySelectorAll(`[id="deps-panel-${_openDepsPanel}"]`).forEach(el => el.classList.remove('open'));
  }
  _openDepsPanel = noteId;
  panel.innerHTML = '<div style="color:var(--text-dim);font-size:0.78rem;padding:4px 0;">Carico…</div>';
  panel.classList.add('open');
  await refreshDepsPanel(noteId);
}

async function refreshDepsPanel(noteId) {
  const panel = _visibleById(`deps-panel-${noteId}`);
  if (!panel || !panel.classList.contains('open')) return;
  const res = await apiFetch(`/api/notes/${noteId}/deps`);
  const data = await res.json();

  const renderList = (items, isBlocker) => items.length ? items.map(n => {
    const icon = STATUS_ICON[n.status] || '';
    const label = isBlocker ? 'Rimuovi blocker' : 'Rimuovi';
    const removeCall = isBlocker
      ? `removeDep(${noteId}, ${n.id})`
      : `removeDep(${n.id}, ${noteId})`;
    return `<div class="dep-item">
      <span class="dep-item-id">#${n.id}</span>
      <span class="dep-item-content" title="${escHtml(n.content)}">${escHtml(n.content)}</span>
      ${n.status ? `<span class="dep-item-status status-${n.status}">${icon} ${n.status}</span>` : ''}
      <button class="dep-remove-btn" onclick="${removeCall}" title="${label}">✕</button>
    </div>`;
  }).join('') : '<div style="color:var(--text-dim);font-size:0.75rem;padding:2px 0;">Nessuna</div>';

  panel.innerHTML = `
    <div class="deps-section-title">🚫 Bloccata da</div>
    ${renderList(data.blockers, true)}
    <div class="deps-section-title">▶ Blocca</div>
    ${renderList(data.blocking, false)}
    <div class="deps-section-title">Aggiungi blocker</div>
    <input class="dep-search-input" id="dep-search-${noteId}" placeholder="Cerca per ID o testo…" oninput="searchDeps(${noteId})" autocomplete="off">
    <div id="dep-results-${noteId}" class="dep-search-results" style="display:none;"></div>`;

  // Refresh chips too
  _refreshDepChips(noteId, data);
}

function _refreshDepChips(noteId, data) {
  const bl = data.blockers.length, bk = data.blocking.length;
  const html = `
    ${bl ? `<span class="dep-chip blocker" onclick="toggleDepsPanel(${noteId})">🚫 ${bl} blocker${bl>1?'s':''}</span>` : ''}
    ${bk ? `<span class="dep-chip blocking" onclick="toggleDepsPanel(${noteId})">▶ blocca ${bk}</span>` : ''}
    <span class="dep-chip add-dep" onclick="toggleDepsPanel(${noteId})">+ dipendenza</span>`;
  // aggiorna tutte le copie della scheda (anche quelle nelle viste non visibili)
  document.querySelectorAll(`[id="deps-chips-${noteId}"]`).forEach(row => {
    row.style.marginTop = (bl || bk) ? '5px' : '0';
    row.innerHTML = html;
  });
}

let _depSearchTimer = null;
async function searchDeps(noteId) {
  clearTimeout(_depSearchTimer);
  _depSearchTimer = setTimeout(async () => {
    const q = _visibleById(`dep-search-${noteId}`)?.value.trim();
    const resultsEl = _visibleById(`dep-results-${noteId}`);
    if (!resultsEl) return;
    if (!q) { resultsEl.style.display = 'none'; return; }

    // Search by ID or text
    let url = `/api/notes?`;
    const numQ = parseInt(q);
    if (!isNaN(numQ) && String(numQ) === q) {
      // lookup by ID: fetch all and filter client-side (no search-by-id endpoint)
      url += `tag=&`;
    }
    const res = await apiFetch(`/api/search?q=${encodeURIComponent(q)}&limit=8`);
    if (!res.ok) { resultsEl.style.display = 'none'; return; }
    const notes = await res.json();
    const filtered = notes.filter(n => n.id !== noteId);
    if (!filtered.length) { resultsEl.innerHTML = '<div style="padding:8px 10px;color:var(--text-dim);font-size:0.78rem;">Nessun risultato</div>'; resultsEl.style.display = 'block'; return; }
    resultsEl.style.display = 'block';
    resultsEl.innerHTML = filtered.map(n => `
      <div class="dep-search-item" onclick="addDep(${noteId}, ${n.id})">
        <span class="dep-item-id">#${n.id}</span>
        <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escHtml(n.content)}</span>
        ${n.status ? `<span class="dep-item-status status-${n.status}">${STATUS_ICON[n.status]||''}</span>` : ''}
      </div>`).join('');
  }, 250);
}

async function addDep(noteId, blockerId) {
  const res = await apiFetch(`/api/notes/${noteId}/deps`, {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({blocker_id: blockerId}),
  });
  if (!res.ok) { const e = await res.json(); toast(e.detail || 'Errore', 'error'); return; }
  const inp = _visibleById(`dep-search-${noteId}`);
  if (inp) inp.value = '';
  const rd = _visibleById(`dep-results-${noteId}`);
  if (rd) rd.style.display = 'none';
  await refreshDepsPanel(noteId);
}

async function removeDep(noteId, blockerId) {
  await apiFetch(`/api/notes/${noteId}/deps/${blockerId}`, { method: 'DELETE' });
  await refreshDepsPanel(noteId);
}

// ── Mobile sidebar ────────────────────────────────────────────────────────────
function toggleMobileSidebar() {
  document.getElementById('sidebar').classList.toggle('mobile-open');
  document.getElementById('sidebar-backdrop').classList.toggle('show');
}
function closeMobileSidebar() {
  document.getElementById('sidebar').classList.remove('mobile-open');
  document.getElementById('sidebar-backdrop').classList.remove('show');
}

function toggleSidebarSection(id) {
  const el = document.getElementById(id);
  if (!el) return;
  el.classList.toggle('collapsed');
  // Persisti stato in localStorage
  const key = `noted-sidebar-${id}`;
  localStorage.setItem(key, el.classList.contains('collapsed') ? '1' : '0');
}

// Ripristina stato collassato al caricamento
(function _restoreSidebarSections() {
  ['section-schedule', 'section-ollama', 'section-docs'].forEach(id => {
    const el = document.getElementById(id);
    if (!el) return;
    const stored = localStorage.getItem(`noted-sidebar-${id}`);
    // default: collapsed (stored === null → collapsed)
    if (stored === '0') el.classList.remove('collapsed');
    else el.classList.add('collapsed');
  });
})();

// ── Local IP button ───────────────────────────────────────────────────────────
async function _loadLocalIp() {
  try {
    const res = await fetch('/api/local-ip');
    const { url, ip } = await res.json();
    if (ip === '127.0.0.1') return;
    const btn = document.getElementById('ip-btn');
    btn.textContent = `📱 ${ip}`;
    btn.style.display = '';
    btn._url = url;
  } catch {}
}
async function copyLocalUrl() {
  const btn = document.getElementById('ip-btn');
  const url = btn._url;
  if (!url) return;
  try {
    await navigator.clipboard.writeText(url);
    const orig = btn.textContent;
    btn.textContent = '✓ Copiato!';
    setTimeout(() => { btn.textContent = orig; }, 1500);
  } catch {
    toast(url, 'success');
  }
}

// ── Service Worker ────────────────────────────────────────────────────────────
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/static/sw.js').catch(() => {});
}

// ── Documents ─────────────────────────────────────────────────────────────────
function _fileIcon(mime, name) {
  if (!mime) mime = '';
  if (mime.startsWith('image/')) return '🖼';
  if (mime === 'application/pdf') return '📄';
  if (mime.startsWith('application/vnd.openxmlformats') || mime === 'application/msword') return '📝';
  if (mime.startsWith('video/')) return '🎥';
  if (mime.startsWith('audio/')) return '🎵';
  if (mime === 'application/zip' || mime === 'application/x-tar') return '📦';
  return '📎';
}

function _fmtSize(bytes) {
  if (!bytes) return '';
  if (bytes < 1024) return `${bytes}B`;
  if (bytes < 1024*1024) return `${(bytes/1024).toFixed(0)}KB`;
  return `${(bytes/1024/1024).toFixed(1)}MB`;
}

async function openDoc(docId) {
  try {
    await fetch(`/api/docs/${docId}/open`, { method: 'POST' });
  } catch { toast('Impossibile aprire il file', 'error'); }
}

// Pending files for new note form
let _pendingFiles = [];

document.getElementById('attach-input').addEventListener('change', e => {
  _pendingFiles = [..._pendingFiles, ...Array.from(e.target.files)];
  e.target.value = '';
  _renderAttachPreview();
});

function _renderAttachPreview() {
  const el = document.getElementById('attach-preview');
  if (!el) return;
  // Revoke previous object URLs to avoid memory leaks
  el.querySelectorAll('img[data-obj-url]').forEach(img => URL.revokeObjectURL(img.src));
  el.innerHTML = _pendingFiles.map((f, i) => {
    if (f.type.startsWith('image/')) {
      const objUrl = URL.createObjectURL(f);
      return `
        <span class="attach-chip" style="align-items:center;">
          <img data-obj-url="1" src="${escHtml(objUrl)}" alt="${escHtml(f.name)}"
               style="height:40px;width:auto;max-width:80px;object-fit:cover;border-radius:4px;flex-shrink:0;">
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escHtml(f.name)}</span>
          <button type="button" onclick="_removeAttach(${i})" style="background:none;border:none;cursor:pointer;color:var(--text-dim);padding:0;font-size:11px;flex-shrink:0;">×</button>
        </span>
      `;
    }
    return `
      <span class="attach-chip">
        ${_fileIcon(f.type, f.name)}
        <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escHtml(f.name)}</span>
        <button type="button" onclick="_removeAttach(${i})" style="background:none;border:none;cursor:pointer;color:var(--text-dim);padding:0;font-size:11px;flex-shrink:0;">×</button>
      </span>
    `;
  }).join('');
}

function _removeAttach(i) {
  _pendingFiles.splice(i, 1);
  _renderAttachPreview();
}

async function _uploadPendingFiles(noteId) {
  for (const f of _pendingFiles) {
    const fd = new FormData();
    fd.append('file', f);
    try {
      await fetch(`/api/notes/${noteId}/docs`, { method: 'POST', body: fd });
    } catch { /* silently skip */ }
  }
  _pendingFiles = [];
  _renderAttachPreview();
}

// Input file nascosto per allegare a note esistenti
let _attachTargetNoteId = null;
const _attachExistingInput = document.createElement('input');
_attachExistingInput.type = 'file';
_attachExistingInput.multiple = true;
_attachExistingInput.style.display = 'none';
document.body.appendChild(_attachExistingInput);
_attachExistingInput.addEventListener('change', async e => {
  const files = Array.from(e.target.files);
  e.target.value = '';
  if (!_attachTargetNoteId || !files.length) return;
  for (const f of files) {
    const fd = new FormData();
    fd.append('file', f);
    try {
      await fetch(`/api/notes/${_attachTargetNoteId}/docs`, { method: 'POST', body: fd });
    } catch { toast('Upload fallito', 'error'); }
  }
  await loadNotes();
  toast('File allegato', 'success');
});

function attachToNote(noteId) {
  _attachTargetNoteId = noteId;
  _attachExistingInput.click();
}

// ── Settings: doc_root ────────────────────────────────────────────────────────
async function loadDocRoot() {
  try {
    const r = await fetch('/api/settings');
    const s = await r.json();
    const inp = document.getElementById('doc-root-input');
    if (inp && s.doc_root) inp.value = s.doc_root;
    const fySelect = document.getElementById('fiscal-year-month-select');
    if (fySelect && s.fiscal_year_start_month) fySelect.value = String(s.fiscal_year_start_month);
    if (s.fiscal_year_start_month) _fiscalYearStartMonth = s.fiscal_year_start_month;
  } catch {}
}

async function saveDocRoot() {
  const val = document.getElementById('doc-root-input')?.value?.trim();
  if (!val) return;
  try {
    await fetch('/api/settings', {
      method: 'PATCH',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({ doc_root: val })
    });
    toast('Cartella salvata', 'success');
  } catch { toast('Errore', 'error'); }
}

async function saveFiscalYearMonth() {
  const month = parseInt(document.getElementById('fiscal-year-month-select').value, 10);
  try {
    await fetch('/api/settings', {
      method: 'PATCH',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({ fiscal_year_start_month: month })
    });
    toast('Anno fiscale aggiornato', 'success');
  } catch { toast('Errore', 'error'); }
}

async function openDocFolder() {
  try {
    await fetch('/api/docs/open-folder-root', { method: 'POST' });
  } catch { toast('Impossibile aprire la cartella', 'error'); }
}

// ── Settings: API token ────────────────────────────────────────────────────────
let _apiTokenValue = '';

async function loadApiToken() {
  try {
    const r = await fetch('/api/settings/token');
    const s = await r.json();
    _apiTokenValue = s.token || '';
    const inp = document.getElementById('api-token-input');
    if (inp) inp.value = _apiTokenValue;
  } catch {}
}

function toggleApiTokenVisibility() {
  const inp = document.getElementById('api-token-input');
  if (!inp) return;
  inp.type = inp.type === 'password' ? 'text' : 'password';
}

async function copyApiToken() {
  if (!_apiTokenValue) return;
  try {
    await navigator.clipboard.writeText(_apiTokenValue);
    toast('Token copiato', 'success');
  } catch { toast('Impossibile copiare', 'error'); }
}

async function regenerateApiToken() {
  const ok = await showConfirm(
    'Rigenerare il token?',
    'I dispositivi già configurati (telefono, altri browser) smetteranno di funzionare finché non inserisci di nuovo il nuovo token.',
    'Rigenera'
  );
  if (!ok) return;
  try {
    const r = await fetch('/api/settings/token/regenerate', { method: 'POST' });
    const s = await r.json();
    _apiTokenValue = s.token || '';
    const inp = document.getElementById('api-token-input');
    if (inp) inp.value = _apiTokenValue;
    localStorage.setItem(NOTED_TOKEN_KEY, _apiTokenValue);
    toast('Token rigenerato', 'success');
  } catch { toast('Errore', 'error'); }
}

// ── Update check ─────────────────────────────────────────────────────────────
async function checkForUpdate() {
  try {
    const res = await fetch('/api/version');
    if (!res.ok) return;
    const data = await res.json();
    if (data.has_update) {
      const banner = document.getElementById('update-banner');
      const text = document.getElementById('update-banner-text');
      const link = document.getElementById('update-banner-link');
      if (!banner || !text) return;
      text.textContent = `noted ${data.release_name} disponibile (versione attuale: ${data.current}) — aggiorna con: pip install -e . --upgrade`;
      if (link && data.release_url) link.href = data.release_url;
      banner.style.display = 'flex';
    }
  } catch { /* silenzioso */ }
}

// ── Paste screenshot ──────────────────────────────────────────────────────────
document.getElementById('note-input')?.addEventListener('paste', function(e) {
  const items = e.clipboardData?.items;
  if (!items) return;
  for (const item of items) {
    if (item.type.startsWith('image/')) {
      e.preventDefault();
      const blob = item.getAsFile();
      if (!blob) continue;
      const ext = item.type.split('/')[1] || 'png';
      const file = new File([blob], `screenshot_${Date.now()}.${ext}`, { type: item.type });
      _pendingFiles.push(file);
      _renderAttachPreview();
      toast('📸 Screenshot allegato — verrà salvato con la nota', 'success');
      break;
    }
  }
});

// Pannello "Progetti" del Gantt ridimensionabile trascinando il bordo destro —
// larghezza persistita in localStorage così resta come l'utente l'ha lasciata.
function _initGanttPanelResize() {
  const handle = document.getElementById('gantt-resize-handle');
  const panel = document.querySelector('.gantt-panel');
  if (!handle || !panel) return;
  const MIN_W = 220, MAX_W = 640;
  const saved = parseInt(localStorage.getItem('noted-gantt-panel-width'), 10);
  if (saved && saved >= MIN_W && saved <= MAX_W) panel.style.width = saved + 'px';

  let dragging = false, startX = 0, startWidth = 0;
  handle.addEventListener('mousedown', (e) => {
    dragging = true;
    startX = e.clientX;
    startWidth = panel.getBoundingClientRect().width;
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    e.preventDefault();
  });
  document.addEventListener('mousemove', (e) => {
    if (!dragging) return;
    const newWidth = Math.min(MAX_W, Math.max(MIN_W, startWidth + (e.clientX - startX)));
    panel.style.width = newWidth + 'px';
  });
  document.addEventListener('mouseup', () => {
    if (!dragging) return;
    dragging = false;
    document.body.style.cursor = '';
    document.body.style.userSelect = '';
    localStorage.setItem('noted-gantt-panel-width', Math.round(panel.getBoundingClientRect().width));
  });
}

// ── Init ──────────────────────────────────────────────────────────────────────
loadNotes();
resetRefresh();
_loadLocalIp();
loadDocRoot();
loadOllamaSettings();
loadStreamDatalist();
loadClientProjectsDatalist();
checkForUpdate();
_initGanttPanelResize();

// ── Voice input ───────────────────────────────────────────────────────────────
let _mediaRecorder = null;
let _audioChunks = [];
let _audioBlob = null;

function toggleVoiceRecording() {
  if (_mediaRecorder && _mediaRecorder.state === 'recording') {
    stopVoiceRecording();
  } else {
    startVoiceRecording();
  }
}

async function startVoiceRecording() {
  try {
    if (!navigator.mediaDevices?.getUserMedia) {
      toast('Il microfono richiede HTTPS. Esegui: noted setup-https — poi riavvia.', 'error');
      return;
    }
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const mimeType = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
      ? 'audio/webm;codecs=opus'
      : MediaRecorder.isTypeSupported('audio/webm') ? 'audio/webm' : 'audio/mp4';
    _mediaRecorder = new MediaRecorder(stream, { mimeType });
    _audioChunks = [];
    _mediaRecorder.ondataavailable = e => { if (e.data.size > 0) _audioChunks.push(e.data); };
    _mediaRecorder.onstop = () => {
      stream.getTracks().forEach(t => t.stop());
      _audioBlob = new Blob(_audioChunks, { type: mimeType });
      const url = URL.createObjectURL(_audioBlob);
      document.getElementById('voice-playback').src = url;
      _showVoiceStep('review');
    };
    _mediaRecorder.start(100);
    document.getElementById('mic-btn').classList.add('recording');
    _showVoiceModal();
    _showVoiceStep('recording');
  } catch (err) {
    toast('Microfono non disponibile: ' + err.message, 'error');
  }
}

function stopVoiceRecording() {
  if (_mediaRecorder && _mediaRecorder.state !== 'inactive') {
    _mediaRecorder.stop();
    document.getElementById('mic-btn').classList.remove('recording');
  }
}

function restartVoiceRecording() {
  _audioBlob = null;
  _audioChunks = [];
  const pb = document.getElementById('voice-playback');
  pb.src = '';
  startVoiceRecording();
}

async function transcribeAudio() {
  if (!_audioBlob) return;
  _showVoiceStep('loading');
  try {
    const form = new FormData();
    form.append('audio', _audioBlob, 'recording.webm');
    const res = await fetch('/api/voice/transcribe', { method: 'POST', body: form });
    let data;
    try { data = await res.json(); } catch { data = {}; }
    if (!res.ok) throw new Error(data.detail || 'Errore trascrizione');
    document.getElementById('voice-transcript-text').value = data.text || '';
    _showVoiceStep('transcript');
  } catch (err) {
    toast('Trascrizione fallita: ' + err.message, 'error');
    _showVoiceStep('review');
  }
}

function useVoiceTranscript() {
  const text = document.getElementById('voice-transcript-text').value.trim();
  if (text) {
    const ta = document.getElementById('note-input');
    ta.value = text;
    ta.style.height = 'auto';
    ta.style.height = ta.scrollHeight + 'px';
    ta.focus();
  }
  _closeVoiceModal();
}

function _showVoiceModal() {
  document.getElementById('voice-modal').classList.add('show');
}

function _showVoiceStep(step) {
  ['recording', 'review', 'transcript', 'loading'].forEach(s => {
    document.getElementById(`voice-step-${s}`).style.display = s === step ? '' : 'none';
  });
}

function _closeVoiceModal() {
  stopVoiceRecording();
  document.getElementById('voice-modal').classList.remove('show');
  document.getElementById('mic-btn').classList.remove('recording');
}

function closeVoiceModal(e) {
  if (!e || e.target === document.getElementById('voice-modal')) {
    _closeVoiceModal();
  }
}

// ── PWA refresh ───────────────────────────────────────────────────────────────
function pwaRefresh() {
  const btn = document.getElementById('pwa-refresh');
  btn.classList.add('spinning');
  const tab = document.getElementById('tab-notes')?.classList.contains('active') ? 'notes'
    : document.getElementById('tab-board')?.classList.contains('active') ? 'board'
    : document.getElementById('tab-gantt')?.classList.contains('active') ? 'gantt'
    : document.getElementById('tab-docs')?.classList.contains('active') ? 'docs'
    : 'notes';
  const done = () => btn.classList.remove('spinning');
  if (tab === 'notes') loadNotes().finally(done);
  else if (tab === 'board') loadBoard().finally(done);
  else if (tab === 'gantt') loadGantt().finally(done);
  else if (tab === 'docs') loadDocList().finally(done);
  else done();
}

// Pull-to-refresh
(function () {
  const THRESHOLD = 80;
  let startY = 0, pulling = false, reached = false;
  const ind = document.getElementById('ptr-indicator');
  const spin = ind.querySelector('.ptr-spinner');

  document.addEventListener('touchstart', e => {
    if (window.scrollY === 0 && e.touches.length === 1) {
      startY = e.touches[0].clientY;
      pulling = true;
      reached = false;
    }
  }, { passive: true });

  document.addEventListener('touchmove', e => {
    if (!pulling) return;
    const dy = e.touches[0].clientY - startY;
    if (dy <= 0) { pulling = false; return; }
    const pct = Math.min(dy / THRESHOLD, 1);
    ind.style.transform = `translateX(-50%) translateY(${-60 + pct * 70}px)`;
    ind.classList.toggle('visible', dy > 20);
    if (dy >= THRESHOLD && !reached) { reached = true; ind.classList.add('ready'); spin.classList.add('spin'); }
    if (dy < THRESHOLD && reached) { reached = false; ind.classList.remove('ready'); spin.classList.remove('spin'); }
  }, { passive: true });

  document.addEventListener('touchend', () => {
    if (!pulling) return;
    pulling = false;
    ind.style.transform = '';
    ind.classList.remove('visible', 'ready');
    spin.classList.remove('spin');
    if (reached) pwaRefresh();
  });
})();

// ── Doc analysis ──────────────────────────────────────────────────────────────
let _analysisItems = [];   // risultati correnti dall'AI

function openDocAnalysis() {
  switchTab('docs');
}
function closeDocAnalysis(e) {
  // legacy no-op — l'analisi è ora nel tab docs
}

function loadDocList() {
  _loadDocsForAnalysis();
}

async function _loadDocsForAnalysis() {
  const ctx = document.getElementById('ctx-label')?.textContent?.toLowerCase() || 'default';
  const list = document.getElementById('doc-selector-list');
  list.innerHTML = '<div style="color:var(--text-muted);font-size:0.8rem;padding:8px 0;">Caricamento…</div>';
  try {
    const [attachedRes, folderRes] = await Promise.all([
      fetch(`/api/docs?ctx=${encodeURIComponent(ctx)}`),
      fetch('/api/docs/folder-scan'),
    ]);
    const attached = await attachedRes.json();
    const found = folderRes.ok ? await folderRes.json() : [];

    if (!attached.length && !found.length) {
      list.innerHTML = '<div style="color:var(--text-muted);font-size:0.8rem;padding:8px 0;">Nessun documento trovato.<br>Allega file alle tue note, o mettili nella cartella impostata in Impostazioni.</div>';
      return;
    }

    // Clic sul NOME o sul pulsante ↗ = apre il documento; la casella (o il resto della riga) lo
    // seleziona per l'analisi; 🗑 lo elimina (e toglie il file dal disco).
    const _item = (key, mime, name, relPath, size) => `
      <label class="doc-selector-item" id="dsel-${_safeDomId(key)}">
        <input type="checkbox" value="${escHtml(key)}" onchange="_syncSelectorStyle(this)">
        <div style="min-width:0;flex:1;">
          <div class="doc-selector-name doc-open-link" onclick="openDocItem(event, ${escHtml(JSON.stringify(key))})" title="Apri il documento">${_fileIcon(mime, name)} ${escHtml(name)}</div>
          <div class="doc-selector-meta">${escHtml(relPath.split('/').slice(0,-1).join(' / '))} · ${_fmtSize(size)}</div>
        </div>
        <span class="doc-item-actions">
          <button type="button" class="hide-btn" onclick="openDocItem(event, ${escHtml(JSON.stringify(key))})" title="Apri">↗</button>
          <button type="button" class="hide-btn" onclick="deleteDocItem(event, ${escHtml(JSON.stringify(key))}, ${escHtml(JSON.stringify(name))})" title="Elimina il documento e il file">🗑</button>
        </span>
      </label>`;

    let html = '';
    if (attached.length) {
      html += `<div class="doc-selector-group-label">📎 Allegati alle note</div>`;
      html += attached.map(d => _item(`doc:${d.id}`, d.mime_type, d.orig_name, d.rel_path, d.size_bytes)).join('');
    }
    if (found.length) {
      html += `<div class="doc-selector-group-label">📁 Trovati nella cartella</div>`;
      html += found.map(d => _item(`folder:${d.rel_path}`, d.mime_type, d.orig_name, d.rel_path, d.size_bytes)).join('');
    }
    list.innerHTML = html;
  } catch {
    list.innerHTML = '<div style="color:var(--red);font-size:0.8rem;">Errore nel caricamento</div>';
  }
}

// Apre il documento con l'app predefinita del sistema (allegato → per id; file della cartella → per percorso)
async function openDocItem(e, key) {
  e.preventDefault(); e.stopPropagation();        // non deve cambiare la selezione per l'analisi
  try {
    const res = key.startsWith('doc:')
      ? await fetch(`/api/docs/${key.slice(4)}/open`, { method: 'POST' })
      : await fetch('/api/docs/open-path', { method: 'POST', headers: {'Content-Type': 'application/json'},
                                             body: JSON.stringify({rel_path: key.slice(7)}) });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || 'Impossibile aprire il file');
  } catch (err) { toast(err.message || 'Impossibile aprire il file', 'error'); }
}

async function deleteDocItem(e, key, name) {
  e.preventDefault(); e.stopPropagation();
  const attached = key.startsWith('doc:');
  const ok = await showConfirm('Eliminare il documento?',
    `<strong>${escHtml(name)}</strong><br>` + (attached ? 'Viene tolto dalla nota a cui è allegato e ' : '')
    + `il file viene rimosso anche dalla cartella documenti (su Mac finisce nel <strong>Cestino</strong>, da dove si può recuperare).`);
  if (!ok) return;
  try {
    const res = attached
      ? await fetch(`/api/docs/${key.slice(4)}?remove_file=true`, { method: 'DELETE' })
      : await fetch(`/api/docs/by-path?rel_path=${encodeURIComponent(key.slice(7))}`, { method: 'DELETE' });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || 'Eliminazione non riuscita');
    toast(data.file_removed ? `Eliminato — file ${data.detail}` : `Allegato eliminato (${data.detail})`, 'success');
  } catch (err) { toast(err.message || 'Eliminazione non riuscita', 'error'); }
  _loadDocsForAnalysis();
}

const _MAX_ANALYSIS_DOCS = 5;

// Una chiave "doc:5" o "folder:sotto/cartella con spazi/file.pdf" non è un
// selettore CSS valido as-is (":" e "/" hanno significato speciale) — qui
// serve solo per un id DOM leggibile, il valore vero resta nell'attributo
// value del checkbox.
function _safeDomId(key) {
  return key.replace(/[^a-zA-Z0-9_-]/g, '_');
}

function _syncSelectorStyle(checkbox) {
  const all = [...document.querySelectorAll('#doc-selector-list input[type=checkbox]')];
  const nChecked = all.filter(c => c.checked).length;

  // Se si cerca di aggiungere oltre il limite, blocca
  if (checkbox.checked && nChecked > _MAX_ANALYSIS_DOCS) {
    checkbox.checked = false;
    toast(`Massimo ${_MAX_ANALYSIS_DOCS} documenti per analisi`, 'error');
    _updateDocSelCount();
    return;
  }

  checkbox.closest('.doc-selector-item')?.classList.toggle('selected', checkbox.checked);
  _updateDocSelCount();
}

function _updateDocSelCount() {
  const all     = [...document.querySelectorAll('#doc-selector-list input[type=checkbox]')];
  const n       = all.filter(c => c.checked).length;
  const el      = document.getElementById('doc-sel-count');
  if (!el) return;
  el.textContent = `${n} / ${_MAX_ANALYSIS_DOCS} selezionati`;
  el.style.color = n >= _MAX_ANALYSIS_DOCS ? 'var(--yellow)' : 'var(--text-muted)';
}

// Depth selector visual highlight
document.addEventListener('change', e => {
  if (e.target.name !== 'analysis-depth') return;
  ['low','medium','high'].forEach(d => {
    const lbl = document.getElementById(`depth-${d}`);
    if (!lbl) return;
    const active = e.target.value === d;
    lbl.style.borderColor = active ? 'var(--accent)' : 'var(--border)';
    lbl.style.background   = active ? 'var(--accent-dim)' : '';
  });
});

async function runDocAnalysis() {
  const checked = [...document.querySelectorAll('#doc-selector-list input[type=checkbox]:checked')];
  if (!checked.length) { toast('Seleziona almeno un documento', 'error'); return; }

  // Ogni value è "doc:<id>" (allegato a una nota) o "folder:<rel_path>"
  // (trovato scansionando doc_root) — v. _loadDocsForAnalysis.
  const docIds = [], folderPaths = [];
  for (const c of checked) {
    const [kind, ...rest] = c.value.split(':');
    const value = rest.join(':');
    if (kind === 'doc') docIds.push(parseInt(value));
    else if (kind === 'folder') folderPaths.push(value);
  }
  const extra  = document.getElementById('doc-analysis-extra').value.trim();
  const depth  = document.querySelector('input[name="analysis-depth"]:checked')?.value || 'medium';

  const btn = document.getElementById('doc-analyze-btn');
  btn.disabled = true;
  btn.textContent = '⏳ Analisi…';

  document.getElementById('doc-analysis-placeholder').style.display = 'none';
  document.getElementById('doc-analysis-loading').style.display = 'flex';
  document.getElementById('doc-analysis-output').style.display = 'none';

  try {
    const res = await fetch('/api/analyze-docs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ doc_ids: docIds, folder_paths: folderPaths, extra_instructions: extra || null, depth }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `Errore ${res.status}`);
    }
    const result = await res.json();
    _renderAnalysisResults(result);
  } catch (e) {
    document.getElementById('doc-analysis-loading').style.display = 'none';
    document.getElementById('doc-analysis-placeholder').style.display = 'flex';
    toast(`Analisi fallita: ${e.message}`, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = '🤖 Analizza';
  }
}

function _renderAnalysisResults(result) {
  document.getElementById('doc-analysis-loading').style.display = 'none';
  document.getElementById('doc-analysis-output').style.display = 'flex';

  // Summary
  document.getElementById('doc-analysis-summary').textContent = result.summary || '—';

  // Insights
  const insights = result.insights || [];
  const insightsWrap = document.getElementById('doc-insights-wrap');
  if (insights.length) {
    document.getElementById('doc-analysis-insights').innerHTML =
      insights.map(i => `<li>${escHtml(i)}</li>`).join('');
    insightsWrap.style.display = 'block';
  } else {
    insightsWrap.style.display = 'none';
  }

  // Items
  _analysisItems = result.items || [];
  const itemsWrap = document.getElementById('doc-items-wrap');
  const itemsEl   = document.getElementById('doc-analysis-items');
  if (_analysisItems.length) {
    itemsEl.innerHTML = _analysisItems.map((item, i) => {
      const isNote = item.type === 'note';
      const typeLabel = isNote ? '📝 Nota / Todo' : '📊 Stream';
      const meta = [];
      if (item.project) meta.push(`<span class="project-badge">${escHtml(item.project)}</span>`);
      if (isNote) {
        if (item.tags) meta.push(`<span class="tag">${escHtml(item.tags)}</span>`);
        if (item.priority) meta.push(`<span class="priority priority-${item.priority}">${item.priority}</span>`);
        if (item.status) meta.push(`<span class="status status-${item.status}">${item.status}</span>`);
      } else {
        if (item.start_date) meta.push(`<span style="font-size:0.68rem;color:var(--text-muted);">📅 ${item.start_date} → ${item.end_date || '?'}</span>`);
      }
      return `
        <div class="doc-item-card selected" id="ditem-${i}" onclick="_toggleDocItem(${i})">
          <input type="checkbox" checked onchange="_toggleDocItem(${i})" onclick="event.stopPropagation()" id="ditem-chk-${i}" style="accent-color:var(--accent);margin-top:3px;flex-shrink:0;">
          <div class="doc-item-body">
            <div class="doc-item-type">${typeLabel}</div>
            <div class="doc-item-content">${escHtml(isNote ? item.content : item.name)}</div>
            ${meta.length ? `<div class="doc-item-meta">${meta.join('')}</div>` : ''}
          </div>
        </div>`;
    }).join('');
    document.getElementById('doc-select-all').checked = true;
    itemsWrap.style.display = 'block';
  } else {
    itemsWrap.style.display = 'none';
  }
}

function _toggleDocItem(i) {
  const chk  = document.getElementById(`ditem-chk-${i}`);
  const card = document.getElementById(`ditem-${i}`);
  chk.checked = !chk.checked;
  card.classList.toggle('selected', chk.checked);
}

function docSelectAll(checked) {
  _analysisItems.forEach((_, i) => {
    const chk  = document.getElementById(`ditem-chk-${i}`);
    const card = document.getElementById(`ditem-${i}`);
    if (chk) { chk.checked = checked; card?.classList.toggle('selected', checked); }
  });
}

async function createDocItems() {
  const ctx = document.getElementById('ctx-label')?.textContent?.toLowerCase() || 'default';
  const btn = document.getElementById('doc-create-btn');
  btn.disabled = true;
  btn.textContent = '⏳ Creazione…';

  let created = 0, skipped = 0;
  const milestones = [];

  for (let i = 0; i < _analysisItems.length; i++) {
    const chk = document.getElementById(`ditem-chk-${i}`);
    if (!chk?.checked) continue;
    const item = _analysisItems[i];

    if (item.type === 'note') {
      try {
        const res = await fetch(`/api/notes?ctx=${encodeURIComponent(ctx)}`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            content:  item.content,
            tags:     item.tags || '',
            project:  item.project || null,
            priority: item.priority || 'medium',
            status:   item.status || null,
          }),
        });
        if (res.ok) created++;
        else skipped++;
      } catch { skipped++; }
    } else if (item.type === 'milestone') {
      milestones.push(item);
    }
  }

  btn.disabled = false;
  btn.textContent = '✓ Crea selezionati';

  if (created) {
    await loadNotes();
    toast(`✓ ${created} element${created > 1 ? 'i creati' : 'e creato'}`, 'success');
  }

  if (milestones.length) {
    const names = milestones.map(m => `• ${m.name} (${m.project})`).join('\n');
    toast(`${milestones.length} stream da creare manualmente nel Gantt:\n${names}`, '');
    console.info('Stream suggeriti:', milestones);
  }

  if (skipped) toast(`${skipped} element${skipped > 1 ? 'i' : 'o'} non creato per errore`, 'error');
}

// ── Ollama LLM ────────────────────────────────────────────────────────────────

function toggleLlm() {
  llmActive = !llmActive;
  _syncLlmBtn();
  if (llmActive) checkOllamaStatus();
}

function _syncLlmBtn() {
  const btn = document.getElementById('llm-btn');
  if (!btn) return;
  btn.style.borderColor  = llmActive ? 'var(--accent)' : '';
  btn.style.background   = llmActive ? 'var(--accent-dim)' : '';
  btn.style.color        = llmActive ? 'var(--accent)' : '';
  btn.title = llmActive ? 'LLM attivo — clicca per disattivare' : 'Attiva elaborazione LLM (Ollama)';
}

async function checkOllamaStatus() {
  const dot = document.getElementById('ollama-status-dot');
  try {
    const res = await fetch('/api/ollama/status');
    const data = await res.json();
    if (dot) dot.style.background = data.ok ? 'var(--green)' : 'var(--red)';
    const hint = document.getElementById('ollama-models-hint');
    if (hint) {
      hint.textContent = data.ok
        ? `Modelli disponibili: ${data.models.join(', ') || '—'}`
        : 'Non raggiungibile. Avvia Ollama con: ollama serve';
      hint.style.color = data.ok ? 'var(--text-dim)' : 'var(--red)';
    }
    if (llmActive && !data.ok) {
      toast('🦙 Ollama non raggiungibile — attivalo con: ollama serve', 'error');
      llmActive = false;
      _syncLlmBtn();
    }
  } catch {
    if (dot) dot.style.background = 'var(--red)';
  }
}

async function loadOllamaSettings() {
  try {
    const res = await fetch('/api/ollama/settings');
    const data = await res.json();
    const urlEl   = document.getElementById('ollama-url-input');
    const modelEl = document.getElementById('ollama-model-input');
    if (urlEl)   urlEl.value   = data.url   || '';
    if (modelEl) modelEl.value = data.model || '';
  } catch {}
  checkOllamaStatus();
}

async function saveOllamaSettings() {
  const url   = document.getElementById('ollama-url-input')?.value.trim();
  const model = document.getElementById('ollama-model-input')?.value.trim();
  try {
    await fetch('/api/ollama/settings', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: url || null, model: model || null }),
    });
    toast('Impostazioni Ollama salvate', 'ok');
    checkOllamaStatus();
  } catch {
    toast('Errore salvataggio impostazioni', 'error');
  }
}

// ── Markdown Editor ───────────────────────────────────────────────────────────
let _editorInited = false;

function initEditor() {
  if (_editorInited) return;
  _editorInited = true;
  const ta = document.getElementById('editor-textarea');
  // Restore draft
  const saved = localStorage.getItem('noted-editor-draft');
  if (saved) ta.value = saved;
  ta.addEventListener('input', () => {
    localStorage.setItem('noted-editor-draft', ta.value);
    _editorPreview();
  });
  ta.addEventListener('keydown', _editorKeydown);
  _renderBreaksButton();
  _editorPreview();
}

// ── "Invio = a capo (<br>)": ogni riga andata a capo resta una riga a capo, in anteprima e nei file esportati ──
const EDITOR_BREAKS_KEY = 'noted-editor-breaks';
function editorBreaks() { return localStorage.getItem(EDITOR_BREAKS_KEY) !== '0'; }   // acceso di default

function toggleEditorBreaks() {
  localStorage.setItem(EDITOR_BREAKS_KEY, editorBreaks() ? '0' : '1');
  _renderBreaksButton();
  _editorPreview();
  toast(editorBreaks() ? 'Invio = a capo: attivo' : 'Invio = a capo: spento (le righe consecutive si uniscono, come in Markdown standard)', 'info');
}

function _renderBreaksButton() {
  const b = document.getElementById('editor-breaks-btn');
  if (!b) return;
  const on = editorBreaks();
  b.style.background = on ? 'var(--accent-dim)' : '';
  b.style.borderColor = on ? 'var(--accent)' : 'var(--border)';
  b.style.color = on ? 'var(--accent)' : 'var(--text-muted)';
  b.title = on ? 'Invio = a capo (<br>): ATTIVO — clicca per usare il Markdown standard (le righe consecutive si uniscono)'
               : 'Invio = a capo (<br>): spento — clicca per attivarlo';
}

function _editorPreview() {
  const ta = document.getElementById('editor-textarea');
  const preview = document.getElementById('editor-preview');
  if (!ta || !preview) return;
  if (typeof marked === 'undefined') { preview.innerHTML = '<em>marked.js non caricato</em>'; return; }
  const html = marked.parse(ta.value || '', { breaks: editorBreaks() });
  preview.innerHTML = typeof DOMPurify !== 'undefined' ? DOMPurify.sanitize(html) : escHtml(ta.value || '');
}

// ── Modifica del testo: passa da execCommand così ⌘Z (Annulla) funziona anche dopo i pulsanti della barra ──
function _edReplace(ta, start, end, text, selStart, selEnd) {
  ta.focus();
  ta.setSelectionRange(start, end);
  let ok = false;
  try { ok = document.execCommand('insertText', false, text); } catch { /* ripiego sotto */ }
  if (!ok) {
    ta.setRangeText(text, start, end, 'end');
    ta.dispatchEvent(new Event('input', { bubbles: true }));
  }
  ta.setSelectionRange(selStart ?? start + text.length, selEnd ?? selStart ?? start + text.length);
}

// righe interessate dalla selezione: da inizio della prima a fine dell'ultima
function _edLineRange(ta) {
  const v = ta.value;
  const start = ta.selectionStart;
  let end = ta.selectionEnd;
  if (end > start && v[end - 1] === '\n') end -= 1;          // selezione che termina a inizio riga: non includerla
  const lineStart = v.lastIndexOf('\n', start - 1) + 1;
  let lineEnd = v.indexOf('\n', end);
  if (lineEnd === -1) lineEnd = v.length;
  return { lineStart, lineEnd, text: v.slice(lineStart, lineEnd) };
}

// racchiude/toglie i simboli attorno alla selezione (grassetto, corsivo, codice nella riga)
function _edToggleWrap(ta, marker, placeholder) {
  const v = ta.value, s0 = ta.selectionStart, e0 = ta.selectionEnd, m = marker.length;
  const sel = v.slice(s0, e0);
  if (sel && v.slice(s0 - m, s0) === marker && v.slice(e0, e0 + m) === marker) {          // già racchiuso: togli
    _edReplace(ta, s0 - m, e0 + m, sel, s0 - m, e0 - m);
    return;
  }
  if (sel.length > m * 2 && sel.startsWith(marker) && sel.endsWith(marker)) {            // selezione include i simboli
    const inner = sel.slice(m, -m);
    _edReplace(ta, s0, e0, inner, s0, s0 + inner.length);
    return;
  }
  const text = sel || placeholder;
  _edReplace(ta, s0, e0, marker + text + marker, s0 + m, s0 + m + text.length);
}

const _EDIT_PREFIX = {
  h1:    { make: () => '# ',     test: /^#\s+/ },
  h2:    { make: () => '## ',    test: /^##\s+/ },
  h3:    { make: () => '### ',   test: /^###\s+/ },
  ul:    { make: () => '- ',     test: /^[-*+]\s+(?!\[[ xX]\])/ },
  ol:    { make: i => `${i + 1}. `, test: /^\d+\.\s+/ },
  task:  { make: () => '- [ ] ', test: /^[-*+]\s+\[[ xX]\]\s+/ },
  quote: { make: () => '> ',     test: /^>\s?/ },
};
const _ANY_PREFIX = /^(#{1,6}\s+|[-*+]\s+\[[ xX]\]\s+|[-*+]\s+|\d+\.\s+|>\s?)/;

// titoli, liste, citazione: si applicano a tutte le righe selezionate; se le hanno già tutte, si tolgono
function _edTogglePrefix(ta, kind) {
  const { lineStart, lineEnd, text } = _edLineRange(ta);
  const def = _EDIT_PREFIX[kind];
  const lines = text.split('\n');
  const split = l => { const m = l.match(/^(\s*)(.*)$/); return [m[1], m[2]]; };
  const filled = lines.filter(l => l.trim());
  const allHave = filled.length > 0 && filled.every(l => def.test.test(split(l)[1]));
  let n = 0;
  const out = lines.map(l => {
    const [indent, body] = split(l);
    if (!l.trim() && lines.length > 1) return l;                          // le righe vuote restano vuote
    const bare = body.replace(allHave ? def.test : _ANY_PREFIX, '');
    return allHave ? indent + bare : indent + def.make(n++) + (bare || (lines.length === 1 ? '' : bare));
  });
  const joined = out.join('\n');
  const caret = lineStart + joined.length;
  _edReplace(ta, lineStart, lineEnd, joined, lines.length === 1 ? caret : lineStart, caret);
}

// blocchi (codice, linea, tabella) sempre su righe proprie
function _edInsertBlock(ta, block, caretInBlock) {
  const v = ta.value, s0 = ta.selectionStart, e0 = ta.selectionEnd;
  const before = v.slice(0, s0), after = v.slice(e0);
  const lead = before === '' || before.endsWith('\n\n') ? '' : (before.endsWith('\n') ? '\n' : '\n\n');
  const tail = after === '' || after.startsWith('\n\n') ? '\n' : (after.startsWith('\n') ? '\n' : '\n\n');
  const text = lead + block + tail;
  const base = s0 + lead.length;
  _edReplace(ta, s0, e0, text, base + (caretInBlock ?? block.length), base + (caretInBlock ?? block.length));
}

function editorCmd(cmd) {
  const ta = document.getElementById('editor-textarea');
  ta.focus();
  const s0 = ta.selectionStart, e0 = ta.selectionEnd, sel = ta.value.slice(s0, e0);
  switch (cmd) {
    case 'bold':   _edToggleWrap(ta, '**', 'testo'); break;
    case 'italic': _edToggleWrap(ta, '*', 'testo'); break;
    case 'code':   _edToggleWrap(ta, '`', 'codice'); break;
    case 'h1': case 'h2': case 'h3': case 'ul': case 'ol': case 'task': case 'quote':
      _edTogglePrefix(ta, cmd); break;
    case 'codeblock': {                                                     // sempre su più righe
      const body = sel || '';
      const block = '```\n' + body + '\n```';
      _edInsertBlock(ta, block, 4 + body.length);                           // cursore alla fine del codice (o dentro, se vuoto)
      break;
    }
    case 'hr': _edInsertBlock(ta, '---'); break;
    case 'link': {
      const isUrl = /^(https?:\/\/|www\.)\S+$/i.test(sel.trim());
      if (isUrl) _edReplace(ta, s0, e0, `[testo](${sel.trim()})`, s0 + 1, s0 + 6);
      else { const label = sel || 'testo'; _edReplace(ta, s0, e0, `[${label}](https://)`, s0 + label.length + 3, s0 + label.length + 11); }
      break;
    }
    case 'table':
      _edInsertBlock(ta, '| Colonna 1 | Colonna 2 | Colonna 3 |\n|-----------|-----------|-----------|\n| cella     | cella     | cella     |', 2);
      break;
  }
}

// Scorciatoie e comodità nell'area di testo
function _editorKeydown(e) {
  const ta = e.target;
  const mod = e.metaKey || e.ctrlKey;
  if (mod && !e.altKey && !e.shiftKey) {
    const cmd = { KeyB: 'bold', KeyI: 'italic', KeyE: 'code' }[e.code];
    if (cmd) { e.preventDefault(); editorCmd(cmd); return; }
  }
  if (mod && e.altKey && !e.shiftKey) {
    const cmd = { Digit1: 'h1', Digit2: 'h2', Digit3: 'h3', KeyC: 'codeblock', KeyL: 'link', Minus: 'hr' }[e.code];
    if (cmd) { e.preventDefault(); editorCmd(cmd); return; }
  }
  if (mod && e.shiftKey && !e.altKey) {
    const cmd = { Digit7: 'ol', Digit8: 'ul', Digit9: 'task', Period: 'quote' }[e.code];
    if (cmd) { e.preventDefault(); editorCmd(cmd); return; }
  }
  if (e.key === 'Enter' && !e.shiftKey && !mod && !e.altKey && ta.selectionStart === ta.selectionEnd) { _editorEnter(e, ta); return; }
  if (e.key === 'Tab' && !mod && !e.altKey) _editorTab(e, ta);
}

// Invio in una lista: continua l'elenco (stesso simbolo, numero successivo, nuova casella); su una voce vuota lo chiude
function _editorEnter(e, ta) {
  const v = ta.value, pos = ta.selectionStart;
  const lineStart = v.lastIndexOf('\n', pos - 1) + 1;
  const lineEnd = (() => { const k = v.indexOf('\n', pos); return k === -1 ? v.length : k; })();
  const line = v.slice(lineStart, lineEnd);
  const m = line.match(/^(\s*)([-*+] \[[ xX]\] |[-*+] |\d+\. |> ?)(.*)$/);
  if (!m) return;
  const [, indent, marker, content] = m;
  const contentStart = lineStart + indent.length + marker.length;
  if (pos < contentStart) return;                                            // cursore dentro il simbolo: comportamento normale
  e.preventDefault();
  if (!content.trim()) {                                                     // voce vuota: chiude la lista (o riduce il rientro)
    if (indent.length >= 2) _edReplace(ta, lineStart, lineEnd, indent.slice(2) + marker);
    else _edReplace(ta, lineStart, lineEnd, '');
    return;
  }
  let next = marker;
  if (/^\d+\. $/.test(marker)) next = `${parseInt(marker, 10) + 1}. `;
  else if (/\[[ xX]\]/.test(marker)) next = marker.replace(/\[[ xX]\]/, '[ ]');
  // se si spezza una voce a metà, gli spazi che restavano all'inizio della parte spostata si perdono (niente "-  testo")
  const spaces = (v.slice(pos, lineEnd).match(/^ */) || [''])[0].length;
  _edReplace(ta, pos, pos + spaces, '\n' + indent + next);
}

// Tab / Maiusc+Tab: rientro di liste e righe selezionate (altrove Tab resta lo spostamento del focus, per accessibilità)
function _editorTab(e, ta) {
  const { lineStart, lineEnd, text } = _edLineRange(ta);
  const multi = text.includes('\n');
  const isList = /^\s*([-*+] |\d+\. |> ?)/.test(text);
  if (!multi && !isList) return;
  e.preventDefault();
  const lines = text.split('\n');
  const out = e.shiftKey ? lines.map(l => l.replace(/^( {1,2}|\t)/, '')) : lines.map(l => (l.trim() ? '  ' + l : l));
  const joined = out.join('\n');
  const delta = joined.length - text.length;
  const keepSel = multi || ta.selectionStart !== ta.selectionEnd;
  const caret = Math.max(lineStart, ta.selectionStart + (e.shiftKey ? Math.max(delta, -2) : 2));
  _edReplace(ta, lineStart, lineEnd, joined, keepSel ? lineStart : caret, keepSel ? lineStart + joined.length : caret);
}

function editorClear() {
  if (document.getElementById('editor-textarea').value && !confirm('Cancellare il documento corrente?')) return;
  document.getElementById('editor-textarea').value = '';
  document.getElementById('editor-filename').value = '';
  document.getElementById('editor-preview').innerHTML = '';
  localStorage.removeItem('noted-editor-draft');
}

async function editorExport(format) {
  const content = document.getElementById('editor-textarea').value.trim();
  if (!content) { toast('Editor vuoto', 'info'); return; }
  const filename = document.getElementById('editor-filename').value.trim();
  const btn = document.querySelector(`.editor-tb-export[onclick*="'${format}'"]`);
  const origText = btn?.textContent;
  if (btn) btn.textContent = '⏳…';

  try {
    const res = await fetch(`/api/editor/export/${format}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content, filename, breaks: editorBreaks() }),
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || 'Errore export');
    }

    if (format === 'pdf') {
      const html = await res.text();
      const win = window.open('', '_blank');
      win.document.write(html);
      win.document.close();
      return;
    }

    const blob = await res.blob();
    const disposition = res.headers.get('content-disposition') || '';
    const nameMatch = disposition.match(/filename="?([^"]+)"?/);
    const dlName = nameMatch ? nameMatch[1] : `export.${format}`;
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = dlName;
    a.click();
    URL.revokeObjectURL(a.href);
    toast(`${format.toUpperCase()} scaricato`, 'success');
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    if (btn) btn.textContent = origText;
  }
}
