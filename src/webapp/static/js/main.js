// ── Imports ──────────────────────────────────────────
import { tg, api, getCurrentTab, setCurrentUser, setCurrentTab, showError, toggleMenu, closeAllMenus } from './core.js';
import { loadDashboard } from './home.js';
import { loadCalendar, toggleEventCard, selectCalDay, calNavWeek, calGoToday, toggleCalFilters, calToggleFilter, toggleMonthPicker, calPickerYear, calPickMonth, deleteCalEvent, showCreateEvent, editCalEvent, submitCreateEvent, updateEvDescCounter, cancelTrigger } from './calendar.js';
import { loadNotes, openNote, closeNote, saveNote, deleteNote, openCreateNote, createNote, copyNotePreview, showLabelFilter, toggleNoteFilter, removeNoteFilter, showLabelPicker, pickLabel, pickLabelCustom, removeLabelFromNote, showCreateNoteLabelPicker, pickCreateNoteLabel, pickCreateNoteLabelCustom, removeCreateNoteLabel, updateCharCounter, resetNoteView, switchToEditMode, switchToViewMode } from './notes.js';
import { loadMemory, toggleFact, deleteFact, clearAllMemory } from './memory.js';
import { loadProfile, toggleProfilePersona, handlePersonaTap, toggleProfileTimezone, filterTimezones, toggleChangelog, selectTimezone } from './profile.js';

// ── Window bindings (for onclick handlers in HTML) ──
window.switchTab = switchTab;
window.loadTab = loadTab;

// Core
window.toggleMenu = toggleMenu;
window.closeAllMenus = closeAllMenus;

// Home
window.loadDashboard = loadDashboard;

// Calendar
window.loadCalendar = loadCalendar;
window.toggleEventCard = toggleEventCard;
window.selectCalDay = selectCalDay;
window.calNavWeek = calNavWeek;
window.calGoToday = calGoToday;
window.toggleCalFilters = toggleCalFilters;
window.calToggleFilter = calToggleFilter;
window.toggleMonthPicker = toggleMonthPicker;
window.calPickerYear = calPickerYear;
window.calPickMonth = calPickMonth;
window.deleteCalEvent = deleteCalEvent;
window.showCreateEvent = showCreateEvent;
window.editCalEvent = editCalEvent;
window.submitCreateEvent = submitCreateEvent;
window.updateEvDescCounter = updateEvDescCounter;
window.cancelTrigger = cancelTrigger;

// Notes
window.loadNotes = loadNotes;
window.openNote = openNote;
window.closeNote = closeNote;
window.saveNote = saveNote;
window.deleteNote = deleteNote;
window.openCreateNote = openCreateNote;
window.createNote = createNote;
window.copyNotePreview = copyNotePreview;
window.showLabelFilter = showLabelFilter;
window.toggleNoteFilter = toggleNoteFilter;
window.removeNoteFilter = removeNoteFilter;
window.showLabelPicker = showLabelPicker;
window.pickLabel = pickLabel;
window.pickLabelCustom = pickLabelCustom;
window.removeLabelFromNote = removeLabelFromNote;
window.showCreateNoteLabelPicker = showCreateNoteLabelPicker;
window.pickCreateNoteLabel = pickCreateNoteLabel;
window.pickCreateNoteLabelCustom = pickCreateNoteLabelCustom;
window.removeCreateNoteLabel = removeCreateNoteLabel;
window.updateCharCounter = updateCharCounter;
window.switchToEditMode = switchToEditMode;
window.switchToViewMode = switchToViewMode;

// Memory
window.loadMemory = loadMemory;
window.toggleFact = toggleFact;
window.deleteFact = deleteFact;
window.clearAllMemory = clearAllMemory;

// Profile
window.loadProfile = loadProfile;
window.toggleProfilePersona = toggleProfilePersona;
window.handlePersonaTap = handlePersonaTap;
window.toggleProfileTimezone = toggleProfileTimezone;
window.filterTimezones = filterTimezones;
window.toggleChangelog = toggleChangelog;
window.selectTimezone = selectTimezone;

// ── Tab switching ───────────────────────────────────
function switchTab(tab) {
    setCurrentTab(tab);

    document.querySelectorAll('.tab-btn').forEach(function(btn) {
        var isActive = btn.dataset.tab === tab;
        btn.classList.toggle('text-accent', isActive);
        btn.classList.toggle('text-gray-500', !isActive);
        btn.querySelector('.tab-indicator').style.opacity = isActive ? '1' : '0';
    });
    document.querySelectorAll('.tab-screen').forEach(function(el) {
        el.classList.add('hidden');
    });
    var screen = document.getElementById('screen-' + tab);
    screen.classList.remove('hidden');

    if (tab === 'notes') {
        resetNoteView();
    }

    // Use silent refresh when the screen already has content (returning to tab)
    var hasContent = screen.children.length > 0;
    loadTab(tab, hasContent);
}

function loadTab(tab, silent) {
    switch (tab) {
        case 'home': loadDashboard(silent); break;
        case 'profile': loadProfile(silent); break;
        case 'calendar': loadCalendar(silent); break;
        case 'notes': loadNotes(silent); break;
        case 'memory': loadMemory(silent); break;
    }
}

// ── Init ────────────────────────────────────────────
tg.ready();
tg.expand();

async function init() {
    try {
        var user = await api('/api/me');
        setCurrentUser(user);
        if (!user) return;
        document.getElementById('loading-screen').style.display = 'none';
        var appEl = document.getElementById('app');
        appEl.classList.remove('hidden');
        appEl.classList.add('flex');

        // Deep link support
        var startParam = (window.location.hash && window.location.hash.substring(1))
            || (tg.initDataUnsafe && tg.initDataUnsafe.start_param)
            || '';
        if (startParam.startsWith('note_')) {
            var noteId = parseInt(startParam.replace('note_', ''), 10);
            if (noteId) {
                switchTab('notes');
                setTimeout(function() { openNote(noteId); }, 200);
                return;
            }
        }
        switchTab('home');
    } catch (e) {
        if (e.message && (e.message.includes('403') || e.message.includes('not authorized'))) {
            document.getElementById('loading-screen').style.display = 'none';
            var denied = document.getElementById('access-denied');
            denied.classList.remove('hidden');
            denied.classList.add('flex');
        } else {
            document.getElementById('loading-screen').querySelector('.text-gray-400').textContent =
                'Ошибка загрузки: ' + e.message;
        }
    }
}

init();

// Silently refresh current tab when Mini App becomes visible again
document.addEventListener('visibilitychange', function() {
    if (!document.hidden) {
        loadTab(getCurrentTab(), true);
    }
});

// Close any open menus on body click
document.addEventListener('click', function() {
    closeAllMenus();
});
