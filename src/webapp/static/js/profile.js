import { api, tg, currentUser, escapeHtml, escapeAttr, showError, spinnerHtml, personaAvatar, PERSONA_EMOJIS } from './core.js';
import { TIMEZONE_DATA } from './timezones.js';

var profileTimezoneExpanded = false;
var profilePersonaExpanded = false;
var expandedPersonaKey = null;
var _personasData = null;

export async function loadProfile() {
    var container = document.getElementById('screen-profile');
    container.innerHTML = spinnerHtml();

    profileTimezoneExpanded = false;
    profilePersonaExpanded = false;
    expandedPersonaKey = null;

    try {
        var results = await Promise.all([
            api('/api/personas'),
            api('/api/triggers'),
            api('/api/memory'),
            api('/api/notes'),
            fetch('/webapp/api/changelog').then(function(r) { return r.json(); }).catch(function() { return []; }),
        ]);
        var personasData = results[0];
        var triggersData = results[1];
        var memoryData = results[2];
        var notesData = results[3];
        var changelogData = results[4] || [];

        if (!personasData) return;

        personasData.personas.forEach(function(p) {
            if (p.emoji) PERSONA_EMOJIS[p.key] = p.emoji;
        });

        _personasData = personasData;

        var firstName = (currentUser && currentUser.first_name) || 'User';
        var currentPersona = personasData.personas.find(function(p) { return p.is_current; });
        var personaKey = currentPersona ? currentPersona.key : 'marta';
        var personaEmoji = PERSONA_EMOJIS[personaKey] || '\ud83c\udf38';
        var currentTz = (currentUser && currentUser.timezone) || 'Не задана';

        var msgCount = (currentUser && (currentUser.total_messages || currentUser.message_count)) || 0;
        var factCount = memoryData ? memoryData.facts.length : 0;
        var triggerCount = triggersData ? triggersData.triggers.length : 0;
        var noteCount = notesData ? notesData.notes.length : 0;

        var html = '';

        // Header
        html += '<div class="flex items-center gap-4 mb-6">'
            + '<img src="' + personaAvatar(personaKey) + '" alt="" class="w-16 h-16 rounded-full object-cover flex-shrink-0 border-2 border-border">'
            + '<div class="flex-1 min-w-0">'
            + '<div class="flex items-center gap-2">'
            + '<span class="text-xl font-bold truncate">' + escapeHtml(firstName) + '</span>'
            + '<span class="text-lg">' + personaEmoji + '</span>'
            + '</div>'
            + '<div class="text-xs text-gray-500 mt-0.5">' + msgCount + ' сообщений</div>'
            + '</div>'
            + '</div>';

        // Section: Persona
        html += '<div class="profile-section">'
            + '<div class="profile-section-title">Персона</div>'
            + '<div id="profile-persona-card" class="bg-surface border border-border rounded-md p-3 cursor-pointer transition-all duration-150 hover:border-accent/50" onclick="toggleProfilePersona()">'
            + buildPersonaCardContent(currentPersona, false)
            + '</div>'
            + '<div id="profile-persona-list" class="hidden mt-2 space-y-2"></div>'
            + '</div>';

        // Section: Timezone
        html += '<div class="profile-section">'
            + '<div class="profile-section-title">Часовой пояс</div>'
            + '<div id="profile-tz-card" class="bg-surface border border-border rounded-md p-3 cursor-pointer transition-all duration-150 hover:border-accent/50" onclick="toggleProfileTimezone()">'
            + '<div class="flex items-center justify-between">'
            + '<div>'
            + '<div class="text-sm font-medium">' + escapeHtml(currentTz) + '</div>'
            + '</div>'
            + '<svg class="w-4 h-4 text-gray-500 transition-transform duration-150" id="tz-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>'
            + '</div>'
            + '</div>'
            + '<div id="profile-tz-picker" class="hidden mt-2 bg-surface border border-border rounded-md p-3">'
            + '<input id="tz-search" class="w-full py-2 px-3 text-sm bg-bg border border-border text-white rounded-md outline-none focus:border-accent transition-colors duration-150 mb-3" placeholder="Поиск города или UTC..." oninput="filterTimezones()">'
            + '<div id="tz-list-container" class="tz-list"></div>'
            + '</div>'
            + '</div>';

        // Section: About bot (stats)
        html += '<div class="profile-section">'
            + '<div class="profile-section-title">О боте</div>'
            + '<div class="bg-surface border border-border rounded-md p-3">'
            + '<div class="grid grid-cols-2 gap-3">'
            + '<div class="text-center"><div class="text-lg font-bold text-accent">' + factCount + '</div><div class="text-[11px] text-gray-500">фактов</div></div>'
            + '<div class="text-center"><div class="text-lg font-bold text-accent">' + triggerCount + '</div><div class="text-[11px] text-gray-500">в календаре</div></div>'
            + '<div class="text-center"><div class="text-lg font-bold text-accent">' + noteCount + '</div><div class="text-[11px] text-gray-500">заметок</div></div>'
            + '<div class="text-center"><div class="text-lg font-bold text-accent">' + msgCount + '</div><div class="text-[11px] text-gray-500">сообщений</div></div>'
            + '</div>'
            + '</div>'
            + '</div>';

        // Section: Changelog
        if (changelogData.length > 0) {
            html += '<div class="profile-section">'
                + '<div class="profile-section-title">Что нового</div>';
            changelogData.forEach(function(release, idx) {
                var isFirst = idx === 0;
                var entriesId = 'changelog-entries-' + idx;
                var chevronId = 'changelog-chevron-' + idx;
                html += '<div class="bg-surface border border-border rounded-md mb-2 overflow-hidden">'
                    + '<div class="p-3 cursor-pointer flex items-center justify-between" onclick="toggleChangelog(' + idx + ')">'
                    + '<div class="flex items-center gap-2">'
                    + '<span class="text-[11px] font-mono bg-accent/20 text-accent px-1.5 py-0.5 rounded">' + escapeHtml(release.version) + '</span>'
                    + '<span class="text-[11px] text-gray-500">' + escapeHtml(release.date) + '</span>'
                    + '</div>'
                    + '<svg id="' + chevronId + '" class="w-4 h-4 text-gray-500 transition-transform duration-150' + (isFirst ? ' rotate-180' : '') + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>'
                    + '</div>'
                    + '<div id="' + entriesId + '" class="px-3 pb-3 space-y-1' + (isFirst ? '' : ' hidden') + '">';
                (release.entries || []).forEach(function(entry) {
                    html += '<div class="text-xs text-gray-400">' + escapeHtml(entry) + '</div>';
                });
                html += '</div></div>';
            });
            html += '</div>';
        }

        // Section: Developer
        html += '<div class="profile-section">'
            + '<div class="profile-section-title">Разработчик</div>'
            + '<div class="bg-surface border border-border rounded-md p-3">'
            + '<div class="flex items-center gap-3" onclick="window.Telegram && Telegram.WebApp.openTelegramLink(\'https://t.me/mmmmmort\')" style="cursor:pointer">'
            + '<img src="https://avatars.githubusercontent.com/u/4574441?v=4" class="w-9 h-9 rounded-full flex-shrink-0" alt="Mortalius">'
            + '<div class="flex-1 min-w-0">'
            + '<div class="text-sm font-medium">Mortalius</div>'
            + '<div class="text-xs text-accent">@mmmmmort</div>'
            + '</div>'
            + '</div>'
            + '</div>'
            + '</div>';

        container.innerHTML = html;

        renderTimezoneList('');

    } catch (e) {
        container.innerHTML = '<div class="text-red-400 text-sm text-center py-8">' + escapeHtml(e.message) + '</div>';
    }
}

function buildPersonaCardContent(persona, expanded) {
    if (!persona) return '';
    var avatarSize = expanded ? 'w-20 h-20' : 'w-12 h-12';
    var emoji = PERSONA_EMOJIS[persona.key] || '\ud83c\udf38';
    var descClass = expanded ? '' : 'line-clamp-1';
    return '<div class="flex items-center gap-3">'
        + '<img src="' + personaAvatar(persona.key) + '" alt="" class="' + avatarSize + ' rounded-md object-cover flex-shrink-0 transition-all duration-200">'
        + '<div class="flex-1 min-w-0">'
        + '<div class="flex items-center gap-1.5">'
        + '<span class="text-sm font-semibold">' + escapeHtml(persona.name) + '</span>'
        + '<span>' + emoji + '</span>'
        + '</div>'
        + '<div class="text-xs text-gray-400 mt-0.5 ' + descClass + '">' + escapeHtml(persona.description) + '</div>'
        + '</div>'
        + '<svg class="w-4 h-4 text-gray-500 flex-shrink-0 transition-transform duration-150' + (expanded ? ' rotate-180' : '') + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>'
        + '</div>';
}

function renderPersonaList() {
    if (!_personasData) return;

    var listEl = document.getElementById('profile-persona-list');
    var cardEl = document.getElementById('profile-persona-card');
    var currentPersona = _personasData.personas.find(function(p) { return p.is_current; });

    if (profilePersonaExpanded) {
        cardEl.innerHTML = buildPersonaCardContent(currentPersona, true);
        cardEl.classList.add('border-accent/50');
        var html = '';
        _personasData.personas.forEach(function(p) {
            if (p.is_current) return;
            var emoji = PERSONA_EMOJIS[p.key] || '\ud83c\udf38';
            var isExpanded = expandedPersonaKey === p.key;
            var avatarSize = isExpanded ? 'w-16 h-16' : 'w-10 h-10';
            var descClass = isExpanded ? '' : 'line-clamp-1';

            html += '<div class="bg-surface border border-border rounded-md p-3 cursor-pointer hover:border-accent/50 transition-all duration-150" onclick="handlePersonaTap(\'' + p.key + '\')">'
                + '<div class="flex items-center gap-3">'
                + '<img src="' + personaAvatar(p.key) + '" alt="" class="' + avatarSize + ' rounded-md object-cover flex-shrink-0 transition-all duration-200">'
                + '<div class="flex-1 min-w-0">'
                + '<div class="flex items-center gap-1.5">'
                + '<span class="text-sm font-semibold">' + escapeHtml(p.name) + '</span>'
                + '<span>' + emoji + '</span>'
                + '</div>'
                + '<div class="text-xs text-gray-400 mt-0.5 ' + descClass + '">' + escapeHtml(p.description) + '</div>'
                + '</div>'
                + '</div>'
                + '</div>';
        });
        listEl.innerHTML = html;
        listEl.classList.remove('hidden');
    } else {
        cardEl.innerHTML = buildPersonaCardContent(currentPersona, false);
        cardEl.classList.remove('border-accent/50');
        listEl.classList.add('hidden');
        expandedPersonaKey = null;
    }
}

export function toggleProfilePersona() {
    profilePersonaExpanded = !profilePersonaExpanded;
    renderPersonaList();
}

export function handlePersonaTap(key) {
    if (expandedPersonaKey === key) {
        doSwitchPersona(key);
    } else {
        expandedPersonaKey = key;
        renderPersonaList();
    }
}

async function doSwitchPersona(key) {
    var firstName = (currentUser && currentUser.first_name) || '';
    var confirmMsg = firstName
        ? firstName + ', смена сознания — процесс деликатный. Часть разговора может забыться. Переключить?'
        : 'Смена сознания — процесс деликатный. Часть разговора может забыться. Переключить?';
    tg.showConfirm(confirmMsg, async function(confirmed) {
        if (!confirmed) return;
        try {
            var data = await api('/api/personas', {
                method: 'POST',
                body: JSON.stringify({ persona: key }),
            });
            if (!data) return;
            tg.showAlert('Персона изменена: ' + data.display_name);
            expandedPersonaKey = null;
            profilePersonaExpanded = false;
            loadProfile();
        } catch (e) {
            showError(e.message);
        }
    });
}

export function toggleProfileTimezone() {
    profileTimezoneExpanded = !profileTimezoneExpanded;
    var pickerEl = document.getElementById('profile-tz-picker');
    var chevronEl = document.getElementById('tz-chevron');

    if (profileTimezoneExpanded) {
        pickerEl.classList.remove('hidden');
        chevronEl.classList.add('rotate-180');
    } else {
        pickerEl.classList.add('hidden');
        chevronEl.classList.remove('rotate-180');
    }
}

function renderTimezoneList(filter) {
    var container = document.getElementById('tz-list-container');
    if (!container) return;
    var currentTz = (currentUser && currentUser.timezone) || '';
    var filterLower = (filter || '').toLowerCase();
    var html = '';

    TIMEZONE_DATA.forEach(function(group) {
        var filteredZones = group.zones.filter(function(z) {
            if (!filterLower) return true;
            return z.city.toLowerCase().indexOf(filterLower) !== -1
                || z.offset.toLowerCase().indexOf(filterLower) !== -1
                || z.id.toLowerCase().indexOf(filterLower) !== -1;
        });
        if (filteredZones.length === 0) return;

        html += '<div class="tz-group-title">' + escapeHtml(group.group) + '</div>';
        filteredZones.forEach(function(z) {
            var isActive = z.id === currentTz;
            html += '<div class="tz-item' + (isActive ? ' active' : '') + '" onclick="selectTimezone(\'' + escapeAttr(z.id) + '\')">'
                + '<span>' + escapeHtml(z.city) + '</span>'
                + '<span class="tz-offset">' + z.offset + '</span>'
                + '</div>';
        });
    });

    if (!html) {
        html = '<div class="text-gray-500 text-sm text-center py-4">Ничего не найдено</div>';
    }
    container.innerHTML = html;
}

export function filterTimezones() {
    var searchVal = document.getElementById('tz-search').value;
    renderTimezoneList(searchVal);
}

export function toggleChangelog(idx) {
    var el = document.getElementById('changelog-entries-' + idx);
    var chevron = document.getElementById('changelog-chevron-' + idx);
    if (!el) return;
    el.classList.toggle('hidden');
    chevron.classList.toggle('rotate-180');
}

export async function selectTimezone(tzId) {
    try {
        var data = await api('/api/settings/timezone', {
            method: 'POST',
            body: JSON.stringify({ timezone: tzId }),
        });
        if (!data) return;
        // Update currentUser via setter
        if (currentUser) {
            currentUser.timezone = data.timezone;
        }
        tg.showAlert('Часовой пояс: ' + data.timezone);
        profileTimezoneExpanded = false;
        loadProfile();
    } catch (e) {
        showError(e.message);
    }
}
