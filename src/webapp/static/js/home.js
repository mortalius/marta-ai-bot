import { api, currentUser, escapeHtml, formatDate, spinnerHtml } from './core.js';

export async function loadDashboard(silent) {
    var container = document.getElementById('screen-home');
    var firstName = (currentUser && currentUser.first_name) || 'User';

    var now = new Date();
    var todayStr = 'Сегодня ' + now.toLocaleDateString('ru-RU', {day: '2-digit', month: 'long'}) + ', ' + now.toLocaleDateString('ru-RU', {weekday: 'long'});

    // On silent refresh, only reload dynamic content sections
    if (silent && container.children.length > 0) {
        loadDashTriggers();
        loadDashNotes();
        return;
    }

    container.innerHTML =
        '<div class="mb-6">'
        + '<h1 class="text-2xl font-bold mb-1">Привет, ' + escapeHtml(firstName) + '</h1>'
        + '<p class="text-gray-400 text-sm">' + todayStr + '</p>'
        + '</div>'
        + '<div id="dash-triggers" class="mb-6">'
        + '<div class="flex items-center justify-between mb-3">'
        + '<h2 class="text-sm font-semibold text-gray-400 uppercase tracking-wider">Ближайшие события</h2>'
        + '</div>'
        + '<div id="dash-triggers-content">' + spinnerHtml() + '</div>'
        + '</div>'
        + '<div id="dash-notes" class="mb-6">'
        + '<div class="flex items-center justify-between mb-3">'
        + '<h2 class="text-sm font-semibold text-gray-400 uppercase tracking-wider">Последние заметки</h2>'
        + '</div>'
        + '<div id="dash-notes-content">' + spinnerHtml() + '</div>'
        + '</div>'
        + '<div class="flex gap-2 flex-wrap">'
        + '<button onclick="switchTab(\'calendar\')" class="px-4 py-2 bg-surface border border-border rounded-md text-sm text-gray-300 hover:text-white hover:border-accent transition-all duration-150">Календарь</button>'
        + '<button onclick="switchTab(\'notes\')" class="px-4 py-2 bg-surface border border-border rounded-md text-sm text-gray-300 hover:text-white hover:border-accent transition-all duration-150">Все заметки</button>'
        + '<button onclick="switchTab(\'memory\')" class="px-4 py-2 bg-surface border border-border rounded-md text-sm text-gray-300 hover:text-white hover:border-accent transition-all duration-150">Память</button>'
        + '</div>';

    loadDashTriggers();
    loadDashNotes();
}

async function loadDashTriggers() {
    var el = document.getElementById('dash-triggers-content');
    try {
        var now = new Date();
        var todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate());
        var to = new Date(todayStart.getTime() + 14 * 86400000).toISOString();
        var results = await Promise.all([
            api('/api/events?from=' + encodeURIComponent(todayStart.toISOString()) + '&to=' + encodeURIComponent(to)),
            api('/api/triggers'),
        ]);
        var events = results[0] || [];
        var triggers = (results[1] && results[1].triggers) || [];

        if (events.length === 0 && triggers.length === 0) {
            el.innerHTML = '<p class="text-gray-500 text-sm">Нет ближайших событий</p>';
            return;
        }

        var html = '';
        events.slice(0, 2).forEach(function(e) {
            var start = new Date(e.start_at);
            var timeStr = e.all_day ? start.toLocaleDateString('ru', {day:'numeric', month:'short'}) : formatDate(e.start_at);
            html += '<div class="bg-surface border border-border rounded-md p-3 mb-2 flex items-center gap-3">'
                + '<div class="w-8 h-8 rounded-md bg-accent/10 flex items-center justify-center flex-shrink-0">'
                + '<svg class="w-4 h-4 text-accent" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2" ry="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>'
                + '</div>'
                + '<div class="flex-1 min-w-0">'
                + '<div class="text-sm font-medium truncate">' + escapeHtml(e.title) + '</div>'
                + '<div class="text-xs text-gray-500">' + timeStr + '</div>'
                + '</div>'
                + '</div>';
        });
        if (events.length < 2) {
            triggers.slice(0, 2 - events.length).forEach(function(t) {
                html += '<div class="bg-surface border border-border rounded-md p-3 mb-2 flex items-center gap-3">'
                    + '<div class="w-8 h-8 rounded-md bg-accent/10 flex items-center justify-center flex-shrink-0">'
                    + '<svg class="w-4 h-4 text-accent" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>'
                    + '</div>'
                    + '<div class="flex-1 min-w-0">'
                    + '<div class="text-sm font-medium truncate">' + escapeHtml(t.name) + '</div>'
                    + '<div class="text-xs text-gray-500">' + (t.next_fire_at ? formatDate(t.next_fire_at) : '') + '</div>'
                    + '</div>'
                    + (t.is_recurring ? '<span class="text-[10px] px-1.5 py-0.5 bg-accent/10 text-accent rounded">повтор</span>' : '')
                    + '</div>';
            });
        }
        el.innerHTML = html;
    } catch (e) {
        el.innerHTML = '<p class="text-red-400 text-sm">' + escapeHtml(e.message) + '</p>';
    }
}

async function loadDashNotes() {
    var el = document.getElementById('dash-notes-content');
    try {
        var data = await api('/api/notes');
        if (!data) return;
        if (data.notes.length === 0) {
            el.innerHTML = '<p class="text-gray-500 text-sm">Нет заметок</p>';
            return;
        }
        var html = '';
        var shown = data.notes.slice(0, 2);
        shown.forEach(function(n) {
            html += '<div class="bg-surface border border-border rounded-md p-3 mb-2 cursor-pointer hover:border-accent/50 transition-colors duration-150" onclick="switchTab(\'notes\'); setTimeout(function(){ openNote(' + n.id + '); }, 100);">'
                + '<div class="text-sm font-medium mb-0.5">' + escapeHtml(n.title) + '</div>'
                + '<div class="text-xs text-gray-500 truncate">' + escapeHtml(n.preview) + '</div>'
                + '</div>';
        });
        el.innerHTML = html;
    } catch (e) {
        el.innerHTML = '<p class="text-red-400 text-sm">' + escapeHtml(e.message) + '</p>';
    }
}
