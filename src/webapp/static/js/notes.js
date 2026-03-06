import { api, tg, escapeHtml, escapeAttr, formatDate, showError, spinnerHtml } from './core.js';

var currentNoteId = null;
var _currentNote = null;
var activeNoteLabels = [];
var createNoteLabels = [];

export function resetNoteView() {
    currentNoteId = null;
    _currentNote = null;
    document.getElementById('notes-list').style.display = '';
    document.getElementById('note-detail').classList.add('hidden');
}

export async function loadNotes() {
    var listContainer = document.getElementById('notes-list');
    if (currentNoteId) return;
    listContainer.innerHTML = spinnerHtml();
    try {
        var data = await api('/api/notes');
        if (!data) return;
        var filterHtml = '<div class="flex items-center gap-2 mb-4">'
            + '<button onclick="showLabelFilter()" class="px-3 py-1.5 text-xs bg-surface border border-border rounded-md text-gray-400 hover:text-white hover:border-accent transition-colors duration-150">'
            + '<svg class="w-3.5 h-3.5 inline mr-1" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/></svg>Фильтр'
            + '</button>'
            + '<button onclick="openCreateNote()" class="px-3 py-1.5 text-xs bg-accent text-white rounded-md hover:bg-accent-dim transition-colors duration-150">'
            + '+ Новая'
            + '</button>'
            + '</div>';

        if (activeNoteLabels.length > 0) {
            filterHtml += '<div class="flex flex-wrap gap-1 mb-3">';
            activeNoteLabels.forEach(function(l) {
                filterHtml += '<span class="text-[10px] px-2 py-1 bg-accent/20 text-accent rounded-full flex items-center gap-1">'
                    + escapeHtml(l)
                    + '<button onclick="event.stopPropagation(); removeNoteFilter(\'' + escapeAttr(l) + '\')" class="hover:text-white">&times;</button>'
                    + '</span>';
            });
            filterHtml += '</div>';
        }

        if (data.notes.length === 0) {
            listContainer.innerHTML = filterHtml
                + '<div class="text-center py-16">'
                + '<svg class="w-10 h-10 text-gray-600 mx-auto mb-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>'
                + '<p class="text-gray-500 text-sm">Нет заметок.<br>Попросите Марту сохранить заметку в чате!</p>'
                + '</div>';
            return;
        }

        var filtered = data.notes;
        if (activeNoteLabels.length > 0) {
            filtered = data.notes.filter(function(n) {
                if (!n.labels || n.labels.length === 0) return false;
                return activeNoteLabels.some(function(l) { return n.labels.indexOf(l) !== -1; });
            });
        }

        var html = filterHtml;
        if (filtered.length === 0 && activeNoteLabels.length > 0) {
            html += '<div class="text-center py-8"><p class="text-gray-500 text-sm">Нет заметок с выбранными метками</p></div>';
        }
        filtered.forEach(function(n) {
            var labelHtml = '';
            if (n.labels && n.labels.length > 0) {
                var shown = n.labels.slice(0, 2);
                shown.forEach(function(l) {
                    labelHtml += '<span class="text-[10px] px-1.5 py-0.5 bg-accent/10 text-accent rounded">' + escapeHtml(l) + '</span>';
                });
                if (n.labels.length > 2) {
                    labelHtml += '<span class="text-[10px] px-1.5 py-0.5 bg-gray-700/50 text-gray-400 rounded">+' + (n.labels.length - 2) + '</span>';
                }
            }

            html += '<div class="bg-surface border border-border rounded-md p-3 mb-3 cursor-pointer hover:border-accent/50 transition-colors duration-150 relative group" onclick="openNote(' + n.id + ')">'
                + '<button class="absolute top-2 right-2 p-1.5 text-gray-600 hover:text-accent transition-colors duration-150 opacity-70 hover:opacity-100" onclick="event.stopPropagation(); copyNotePreview(' + n.id + ', this)" title="Скопировать">'
                + '<svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>'
                + '</button>'
                + '<div class="text-sm font-medium mb-1 pr-8">' + escapeHtml(n.title) + '</div>'
                + (labelHtml ? '<div class="flex flex-wrap gap-1 mb-1.5">' + labelHtml + '</div>' : '')
                + '<div class="text-xs text-gray-400 truncate pr-8">' + escapeHtml(n.preview) + '</div>'
                + '<div class="text-[11px] text-gray-600 mt-2">' + formatDate(n.updated_at) + '</div>'
                + '</div>';
        });
        listContainer.innerHTML = html;
    } catch (e) {
        listContainer.innerHTML = '<div class="text-red-400 text-sm text-center py-8">' + escapeHtml(e.message) + '</div>';
    }
}

export async function copyNotePreview(id, btnEl) {
    try {
        var note = await api('/api/notes/' + id);
        if (!note) return;
        await navigator.clipboard.writeText(note.content || '');
        var origSvg = btnEl.innerHTML;
        btnEl.innerHTML = '<svg class="w-4 h-4 text-accent" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>';
        setTimeout(function() { btnEl.innerHTML = origSvg; }, 1500);
    } catch (e) {
        showError('Не удалось скопировать');
    }
}

function renderMarkdown(text) {
    if (!text) return '';
    try {
        if (typeof window.marked !== 'undefined' && typeof window.marked.parse === 'function') {
            window.marked.use({ breaks: true, gfm: true });
            return window.marked.parse(text);
        }
    } catch (e) {
        console.error('marked.parse error:', e);
        return '<p class="text-red-400 text-xs mb-2">Markdown error: ' + escapeHtml(e.message) + '</p>'
            + '<p>' + escapeHtml(text).replace(/\n/g, '<br>') + '</p>';
    }
    // Diagnostic: show why marked isn't available
    var status = window._markedStatus || 'unknown';
    console.warn('marked not available, status:', status);
    return '<p class="text-yellow-400 text-xs mb-2">⚠ marked: ' + escapeHtml(status) + '</p>'
        + '<p>' + escapeHtml(text).replace(/\n/g, '<br>') + '</p>';
}

function buildLabelsHtml(note) {
    var html = '<div class="flex flex-wrap gap-1 mb-3" id="note-labels-container">';
    (note.labels || []).forEach(function(l) {
        html += '<span class="text-[10px] px-2 py-1 bg-accent/20 text-accent rounded-full flex items-center gap-1">'
            + escapeHtml(l)
            + '<button onclick="removeLabelFromNote(' + note.id + ', \'' + escapeAttr(l) + '\')" class="hover:text-white">&times;</button>'
            + '</span>';
    });
    html += '<button onclick="showLabelPicker(' + note.id + ')" '
        + 'class="text-[10px] px-2 py-1 bg-surface border border-dashed border-gray-600 text-gray-500 rounded-full hover:border-accent hover:text-accent transition-colors duration-150">'
        + '+ метка</button>';
    html += '</div>';
    return html;
}

function renderNoteView(note) {
    var detailContainer = document.getElementById('note-detail');
    detailContainer.innerHTML =
        '<button class="flex items-center gap-1 text-accent text-sm mb-4 hover:underline" onclick="closeNote()">'
        + '<svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"/></svg>'
        + 'Назад'
        + '</button>'
        + '<div class="flex items-center justify-between mb-3">'
        + '<h2 class="text-lg font-semibold text-white">' + escapeHtml(note.title) + '</h2>'
        + '<button onclick="switchToEditMode()" class="flex items-center gap-1 px-2.5 py-1.5 text-xs text-gray-400 bg-surface border border-border rounded-md hover:text-accent hover:border-accent transition-colors duration-150">'
        + '<svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>'
        + 'Редактировать'
        + '</button>'
        + '</div>'
        + buildLabelsHtml(note)
        + '<div class="note-markdown bg-surface border border-border rounded-md p-3">'
        + renderMarkdown(note.content)
        + '</div>'
        + '<div class="text-[11px] text-gray-600 mt-2">Создана: ' + formatDate(note.created_at) + ' &middot; Обновлена: ' + formatDate(note.updated_at) + '</div>'
        + '<div class="flex gap-2 mt-4">'
        + '<button class="flex-1 py-2.5 bg-surface border border-border text-red-400 text-sm font-medium rounded-md hover:bg-red-400/10 transition-colors duration-150" onclick="deleteNote(' + note.id + ', \'' + escapeAttr(note.title) + '\')">Удалить</button>'
        + '</div>';
}

function renderNoteEdit(note) {
    var detailContainer = document.getElementById('note-detail');
    detailContainer.innerHTML =
        '<button class="flex items-center gap-1 text-accent text-sm mb-4 hover:underline" onclick="closeNote()">'
        + '<svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"/></svg>'
        + 'Назад'
        + '</button>'
        + '<div class="flex items-center justify-between mb-3">'
        + '<input id="note-edit-title" class="flex-1 text-lg font-semibold bg-transparent border-b border-border text-white outline-none pb-2 focus:border-accent transition-colors duration-150" value="' + escapeAttr(note.title) + '">'
        + '<button onclick="switchToViewMode()" class="flex items-center gap-1 px-2.5 py-1.5 ml-3 text-xs text-gray-400 bg-surface border border-border rounded-md hover:text-accent hover:border-accent transition-colors duration-150 flex-shrink-0">'
        + '<svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>'
        + 'Просмотр'
        + '</button>'
        + '</div>'
        + buildLabelsHtml(note)
        + '<textarea id="note-edit-content" class="w-full min-h-[200px] text-sm bg-surface border border-border text-gray-200 rounded-md p-3 outline-none resize-y leading-relaxed focus:border-accent transition-colors duration-150 font-mono" oninput="updateCharCounter(this)">'
        + escapeHtml(note.content) + '</textarea>'
        + '<div class="flex justify-between mt-1"><div class="text-[11px] text-gray-600">Создана: ' + formatDate(note.created_at) + ' &middot; Обновлена: ' + formatDate(note.updated_at) + '</div>'
        + '<span id="char-counter" class="text-[11px] text-gray-600">' + (note.content || '').length + ' / 2000</span></div>'
        + '<div class="flex gap-2 mt-4">'
        + '<button class="flex-1 py-2.5 bg-accent text-white text-sm font-medium rounded-md hover:bg-accent-dim transition-colors duration-150" onclick="saveNote(' + note.id + ')">Сохранить</button>'
        + '<button class="flex-1 py-2.5 bg-surface border border-border text-red-400 text-sm font-medium rounded-md hover:bg-red-400/10 transition-colors duration-150" onclick="deleteNote(' + note.id + ', \'' + escapeAttr(note.title) + '\')">Удалить</button>'
        + '</div>';
}

export function switchToEditMode() {
    if (_currentNote) renderNoteEdit(_currentNote);
}

export function switchToViewMode() {
    if (!_currentNote) return;
    var titleEl = document.getElementById('note-edit-title');
    var contentEl = document.getElementById('note-edit-content');
    if (titleEl) _currentNote.title = titleEl.value.trim() || _currentNote.title;
    if (contentEl) _currentNote.content = contentEl.value;
    renderNoteView(_currentNote);
}

export async function openNote(id) {
    currentNoteId = id;
    var listContainer = document.getElementById('notes-list');
    var detailContainer = document.getElementById('note-detail');
    listContainer.style.display = 'none';
    detailContainer.classList.remove('hidden');
    detailContainer.innerHTML = spinnerHtml();
    try {
        var note = await api('/api/notes/' + id);
        if (!note) return;
        _currentNote = note;
        renderNoteView(note);
    } catch (e) {
        detailContainer.innerHTML = '<div class="text-red-400 text-sm text-center py-8">' + escapeHtml(e.message) + '</div>';
    }
}

export function closeNote() {
    currentNoteId = null;
    _currentNote = null;
    var listContainer = document.getElementById('notes-list');
    var detailContainer = document.getElementById('note-detail');
    detailContainer.classList.add('hidden');
    listContainer.style.display = '';
    loadNotes();
}

export async function saveNote(id) {
    var title = document.getElementById('note-edit-title').value.trim();
    var content = document.getElementById('note-edit-content').value.trim();
    if (!title) {
        showError('Заголовок не может быть пустым');
        return;
    }
    if (content.length > 2000) {
        showError('Текст слишком длинный (макс. 2000 символов)');
        return;
    }
    try {
        await api('/api/notes/' + id, {
            method: 'PUT',
            body: JSON.stringify({ title: title, content: content }),
        });
        tg.showAlert('Заметка сохранена');
    } catch (e) {
        showError(e.message);
    }
}

export function deleteNote(id, title) {
    tg.showConfirm('Удалить заметку "' + title + '"?', function(confirmed) {
        if (confirmed) {
            doDeleteNote(id);
        }
    });
}

async function doDeleteNote(id) {
    try {
        await api('/api/notes/' + id, { method: 'DELETE' });
        closeNote();
    } catch (e) {
        showError(e.message);
    }
}

// ── Label filter ────────────────────────────────────

export async function showLabelFilter() {
    try {
        var data = await api('/api/labels');
        if (!data || !data.labels || data.labels.length === 0) {
            tg.showAlert('Нет меток. Добавьте метку к заметке.');
            return;
        }
        showLabelFilterOverlay(data.labels);
    } catch (e) {
        showError(e.message);
    }
}

function showLabelFilterOverlay(labels) {
    var existing = document.getElementById('label-filter-overlay');
    if (existing) existing.remove();

    var overlay = document.createElement('div');
    overlay.id = 'label-filter-overlay';
    overlay.className = 'fixed inset-0 bg-black/60 z-50 flex items-end justify-center';
    overlay.onclick = function(e) { if (e.target === overlay) overlay.remove(); };

    var html = '<div class="bg-surface border-t border-border rounded-t-xl w-full max-w-md p-4 pb-6">'
        + '<div class="text-sm font-medium text-white mb-3">Фильтр по меткам</div>'
        + '<div class="flex flex-wrap gap-2 mb-4">';
    labels.forEach(function(l) {
        var isActive = activeNoteLabels.indexOf(l) !== -1;
        html += '<button onclick="toggleNoteFilter(\'' + escapeAttr(l) + '\')" '
            + 'class="text-xs px-3 py-1.5 rounded-full transition-colors duration-150 '
            + (isActive ? 'bg-accent text-white' : 'bg-surface border border-border text-gray-400 hover:border-accent hover:text-accent')
            + '">' + escapeHtml(l) + '</button>';
    });
    html += '</div>'
        + '<button onclick="document.getElementById(\'label-filter-overlay\').remove()" '
        + 'class="w-full py-2 text-sm text-gray-400 hover:text-white transition-colors duration-150">Закрыть</button>'
        + '</div>';
    overlay.innerHTML = html;
    document.body.appendChild(overlay);
}

export function toggleNoteFilter(label) {
    var idx = activeNoteLabels.indexOf(label);
    if (idx !== -1) {
        activeNoteLabels.splice(idx, 1);
    } else {
        activeNoteLabels.push(label);
    }
    var overlay = document.getElementById('label-filter-overlay');
    if (overlay) overlay.remove();
    loadNotes();
}

export function removeNoteFilter(label) {
    var idx = activeNoteLabels.indexOf(label);
    if (idx !== -1) {
        activeNoteLabels.splice(idx, 1);
    }
    loadNotes();
}

// ── Create note ─────────────────────────────────────

export function openCreateNote() {
    currentNoteId = 'new';
    createNoteLabels = [];
    var listContainer = document.getElementById('notes-list');
    var detailContainer = document.getElementById('note-detail');
    listContainer.style.display = 'none';
    detailContainer.classList.remove('hidden');
    detailContainer.innerHTML =
        '<button class="flex items-center gap-1 text-accent text-sm mb-4 hover:underline" onclick="closeNote()">'
        + '<svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"/></svg>'
        + 'Назад'
        + '</button>'
        + '<input id="note-edit-title" class="w-full text-lg font-semibold bg-transparent border-b border-border text-white outline-none pb-2 mb-3 focus:border-accent transition-colors duration-150" placeholder="Заголовок заметки">'
        + '<div class="flex flex-wrap gap-1 mb-3" id="create-note-labels"></div>'
        + '<textarea id="note-edit-content" class="w-full min-h-[200px] text-sm bg-surface border border-border text-gray-200 rounded-md p-3 outline-none resize-y leading-relaxed focus:border-accent transition-colors duration-150 font-mono" placeholder="Текст заметки..." oninput="updateCharCounter(this)"></textarea>'
        + '<div class="flex justify-end mt-1"><span id="char-counter" class="text-[11px] text-gray-600">0 / 2000</span></div>'
        + '<div class="flex gap-2 mt-3">'
        + '<button class="flex-1 py-2.5 bg-accent text-white text-sm font-medium rounded-md hover:bg-accent-dim transition-colors duration-150" onclick="createNote()">Создать</button>'
        + '</div>';
    renderCreateNoteLabels();
}

export async function createNote() {
    var title = document.getElementById('note-edit-title').value.trim();
    var content = document.getElementById('note-edit-content').value.trim();
    if (!title) { showError('Заголовок обязателен'); return; }
    if (!content) { showError('Текст обязателен'); return; }
    if (content.length > 2000) { showError('Текст слишком длинный (макс. 2000 символов)'); return; }
    try {
        await api('/api/notes', {
            method: 'POST',
            body: JSON.stringify({ title: title, content: content, labels: createNoteLabels }),
        });
        tg.showAlert('Заметка создана');
        closeNote();
    } catch (e) { showError(e.message); }
}

function renderCreateNoteLabels() {
    var container = document.getElementById('create-note-labels');
    if (!container) return;
    var html = '';
    createNoteLabels.forEach(function(l) {
        html += '<span class="text-[10px] px-2 py-1 bg-accent/20 text-accent rounded-full flex items-center gap-1">'
            + escapeHtml(l)
            + '<button onclick="removeCreateNoteLabel(\'' + escapeAttr(l) + '\')" class="hover:text-white">&times;</button>'
            + '</span>';
    });
    html += '<button onclick="showCreateNoteLabelPicker()" '
        + 'class="text-[10px] px-2 py-1 bg-surface border border-dashed border-gray-600 text-gray-500 rounded-full hover:border-accent hover:text-accent transition-colors duration-150">'
        + '+ метка</button>';
    container.innerHTML = html;
}

export function removeCreateNoteLabel(label) {
    createNoteLabels = createNoteLabels.filter(function(l) { return l !== label; });
    renderCreateNoteLabels();
}

export async function showCreateNoteLabelPicker() {
    try {
        var data = await api('/api/labels');
        var allLabels = (data && data.labels) || [];
        _renderCreateLabelPicker(allLabels);
    } catch (e) {
        _renderCreateLabelPicker([]);
    }
}

function _renderCreateLabelPicker(allLabels) {
    var existing = document.getElementById('label-picker-overlay');
    if (existing) existing.remove();

    var overlay = document.createElement('div');
    overlay.id = 'label-picker-overlay';
    overlay.className = 'fixed inset-0 bg-black/60 z-50 flex items-end justify-center';
    overlay.onclick = function(e) { if (e.target === overlay) overlay.remove(); };

    var available = allLabels.filter(function(l) { return createNoteLabels.indexOf(l) === -1; });

    var html = '<div class="bg-surface border-t border-border rounded-t-xl w-full max-w-md p-4 pb-6">'
        + '<div class="text-sm font-medium text-white mb-3">Добавить метку</div>';

    if (available.length > 0) {
        html += '<div class="flex flex-wrap gap-2 mb-4">';
        available.forEach(function(l) {
            html += '<button onclick="pickCreateNoteLabel(\'' + escapeAttr(l) + '\')" '
                + 'class="text-xs px-3 py-1.5 rounded-full bg-surface border border-border text-gray-400 hover:border-accent hover:text-accent transition-colors duration-150">'
                + escapeHtml(l) + '</button>';
        });
        html += '</div>';
    }

    html += '<div class="flex gap-2">'
        + '<input id="label-picker-input" class="flex-1 text-sm bg-bg border border-border text-white rounded-md px-3 py-2 outline-none focus:border-accent transition-colors duration-150" placeholder="Новая метка...">'
        + '<button onclick="pickCreateNoteLabelCustom()" class="px-4 py-2 text-sm bg-accent text-white rounded-md hover:bg-accent-dim transition-colors duration-150">+</button>'
        + '</div>'
        + '<button onclick="document.getElementById(\'label-picker-overlay\').remove()" '
        + 'class="w-full py-2 mt-3 text-sm text-gray-400 hover:text-white transition-colors duration-150">Закрыть</button>'
        + '</div>';
    overlay.innerHTML = html;
    document.body.appendChild(overlay);
}

export function pickCreateNoteLabel(label) {
    var overlay = document.getElementById('label-picker-overlay');
    if (overlay) overlay.remove();
    if (createNoteLabels.indexOf(label) === -1) {
        createNoteLabels.push(label);
    }
    renderCreateNoteLabels();
}

export function pickCreateNoteLabelCustom() {
    var input = document.getElementById('label-picker-input');
    var label = input ? input.value.trim() : '';
    if (!label) return;
    var overlay = document.getElementById('label-picker-overlay');
    if (overlay) overlay.remove();
    if (createNoteLabels.indexOf(label) === -1) {
        createNoteLabels.push(label);
    }
    renderCreateNoteLabels();
}

export function updateCharCounter(textarea) {
    var counter = document.getElementById('char-counter');
    if (!counter) return;
    var len = textarea.value.length;
    counter.textContent = len + ' / 2000';
    if (len > 2000) {
        counter.className = 'text-[11px] text-red-400 font-medium';
    } else if (len > 1800) {
        counter.className = 'text-[11px] text-yellow-400';
    } else {
        counter.className = 'text-[11px] text-gray-600';
    }
}

// ── Label editing (existing note) ───────────────────

export async function showLabelPicker(noteId) {
    try {
        var note = await api('/api/notes/' + noteId);
        var currentLabels = (note && note.labels) || [];
        var data = await api('/api/labels');
        var allLabels = (data && data.labels) || [];
        _renderLabelPicker(noteId, allLabels, currentLabels);
    } catch (e) {
        _renderLabelPicker(noteId, [], []);
    }
}

function _renderLabelPicker(noteId, allLabels, currentLabels) {
    var existing = document.getElementById('label-picker-overlay');
    if (existing) existing.remove();

    var overlay = document.createElement('div');
    overlay.id = 'label-picker-overlay';
    overlay.className = 'fixed inset-0 bg-black/60 z-50 flex items-end justify-center';
    overlay.onclick = function(e) { if (e.target === overlay) overlay.remove(); };

    var available = allLabels.filter(function(l) { return currentLabels.indexOf(l) === -1; });

    var html = '<div class="bg-surface border-t border-border rounded-t-xl w-full max-w-md p-4 pb-6">'
        + '<div class="text-sm font-medium text-white mb-3">Добавить метку</div>';

    if (available.length > 0) {
        html += '<div class="flex flex-wrap gap-2 mb-4">';
        available.forEach(function(l) {
            html += '<button onclick="pickLabel(' + noteId + ', \'' + escapeAttr(l) + '\')" '
                + 'class="text-xs px-3 py-1.5 rounded-full bg-surface border border-border text-gray-400 hover:border-accent hover:text-accent transition-colors duration-150">'
                + escapeHtml(l) + '</button>';
        });
        html += '</div>';
    }

    html += '<div class="flex gap-2">'
        + '<input id="label-picker-input" class="flex-1 text-sm bg-bg border border-border text-white rounded-md px-3 py-2 outline-none focus:border-accent transition-colors duration-150" placeholder="Новая метка...">'
        + '<button onclick="pickLabelCustom(' + noteId + ')" class="px-4 py-2 text-sm bg-accent text-white rounded-md hover:bg-accent-dim transition-colors duration-150">+</button>'
        + '</div>'
        + '<button onclick="document.getElementById(\'label-picker-overlay\').remove()" '
        + 'class="w-full py-2 mt-3 text-sm text-gray-400 hover:text-white transition-colors duration-150">Закрыть</button>'
        + '</div>';
    overlay.innerHTML = html;
    document.body.appendChild(overlay);
}

export function pickLabel(noteId, label) {
    var overlay = document.getElementById('label-picker-overlay');
    if (overlay) overlay.remove();
    addLabelToNote(noteId, label);
}

export function pickLabelCustom(noteId) {
    var input = document.getElementById('label-picker-input');
    var label = input ? input.value.trim() : '';
    if (!label) return;
    var overlay = document.getElementById('label-picker-overlay');
    if (overlay) overlay.remove();
    addLabelToNote(noteId, label);
}

async function addLabelToNote(noteId, label) {
    try {
        var note = await api('/api/notes/' + noteId);
        if (!note) return;
        var labels = note.labels || [];
        if (labels.indexOf(label) !== -1) {
            showError('Метка уже добавлена');
            return;
        }
        labels.push(label);
        await api('/api/notes/' + noteId, {
            method: 'PUT',
            body: JSON.stringify({ title: note.title, content: note.content, labels: labels }),
        });
        openNote(noteId);
    } catch (e) { showError(e.message); }
}

export async function removeLabelFromNote(noteId, label) {
    try {
        var note = await api('/api/notes/' + noteId);
        if (!note) return;
        var labels = (note.labels || []).filter(function(l) { return l !== label; });
        await api('/api/notes/' + noteId, {
            method: 'PUT',
            body: JSON.stringify({ title: note.title, content: note.content, labels: labels }),
        });
        openNote(noteId);
    } catch (e) { showError(e.message); }
}
