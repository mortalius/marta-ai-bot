import { api, tg, escapeHtml, escapeAttr, showError, closeAllMenus } from './core.js';

// ── Calendar state ──────────────────────────────────
var calendarDate = new Date();
var calendarEvents = [];
var calendarTriggers = [];
var calShowReminders = localStorage.getItem('calShowReminders') === 'true';
var calShowTasks = localStorage.getItem('calShowTasks') === 'true';
var calFiltersOpen = false;
var calMonthPickerOpen = false;
var expandedEventIds = {};
var CAL_STRIP_DAYS = 21;
var currentStripDays = [];

function isSameDay(a, b) {
    return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
}

function getWeekDays(centerDate) {
    var d = new Date(centerDate);
    var day = d.getDay();
    var diff = d.getDate() - day + (day === 0 ? -6 : 1);
    var monday = new Date(d.setDate(diff));
    var days = [];
    for (var i = 0; i < 7; i++) {
        var dd = new Date(monday);
        dd.setDate(monday.getDate() + i);
        days.push(dd);
    }
    return days;
}

function getStripDays(centerDate) {
    var half = Math.floor(CAL_STRIP_DAYS / 2);
    var start = new Date(centerDate);
    start.setDate(start.getDate() - half);
    var days = [];
    for (var i = 0; i < CAL_STRIP_DAYS; i++) {
        var dd = new Date(start);
        dd.setDate(start.getDate() + i);
        days.push(dd);
    }
    return days;
}

function pad2(n) { return n < 10 ? '0' + n : '' + n; }

// ── Render helpers ──────────────────────────────────

function _getLinkedReminders(eventId) {
    return calendarTriggers.filter(function(t) {
        return t.event_id === eventId && t.action_type === 'send_message';
    });
}

function renderEventCard(e) {
    var start = new Date(e.start_at);
    var startTime = e.all_day ? 'Весь день' : start.toLocaleTimeString('ru', {hour:'2-digit', minute:'2-digit'});
    var timeStr = startTime;
    if (e.end_at && !e.all_day) {
        var end = new Date(e.end_at);
        timeStr += ' \u2013 ' + end.toLocaleTimeString('ru', {hour:'2-digit', minute:'2-digit'});
    }
    var locHtml = e.location ? '<div class="text-[13px] text-gray-500 mt-0.5">\ud83d\udccd ' + escapeHtml(e.location) + '</div>' : '';
    var descHtml = e.description ? '<div class="text-[13px] text-gray-500 mt-0.5">' + escapeHtml(e.description) + '</div>' : '';

    // Linked reminders
    var linkedReminders = _getLinkedReminders(e.id);
    var remindersHtml = '';
    if (linkedReminders.length > 0) {
        remindersHtml = '<div class="mt-1.5 pt-1.5 border-t border-border/40">';
        linkedReminders.forEach(function(t) {
            var fire = t.next_fire_at ? new Date(t.next_fire_at) : null;
            var rTimeStr = fire ? fire.toLocaleTimeString('ru', {hour:'2-digit', minute:'2-digit'}) : '';
            var recurStr = t.is_recurring ? ' · 🔁' : '';
            remindersHtml += '<div class="text-[12px] text-gray-500 flex items-center gap-1 mt-0.5">'
                + '🔔 ' + escapeHtml(t.name)
                + (rTimeStr ? ' <span class="text-gray-600">' + rTimeStr + recurStr + '</span>' : '')
                + '</div>';
        });
        remindersHtml += '</div>';
    }

    var isExpanded = !!expandedEventIds[e.id];
    var hasExtra = e.location || e.description || linkedReminders.length > 0;
    var clampClass = (hasExtra && !isExpanded) ? 'event-card-clamped' : 'event-card-expanded';
    return '<div class="bg-surface border border-border rounded-xl p-3 mb-2 relative" onclick="toggleEventCard(' + e.id + ')">'
        + '<div class="flex items-start justify-between">'
        + '<div class="flex-1 min-w-0">'
        + '<div class="text-[15px] font-medium">\ud83d\udd35 ' + escapeHtml(e.title) + '</div>'
        + '<div class="text-[13px] text-gray-400 mt-0.5">' + timeStr + '</div>'
        + (hasExtra ? '<div class="' + clampClass + '">' + locHtml + descHtml + remindersHtml + '</div>' : '')
        + '</div>'
        + '<div class="relative ml-2" onclick="event.stopPropagation()">'
        + '<button onclick="toggleMenu(\'menu-event-' + e.id + '\')" class="p-1 text-gray-500 hover:text-gray-300">\u22ee</button>'
        + '<div id="menu-event-' + e.id + '" class="menu-popup">'
        + '<div class="menu-item" onclick="editCalEvent(' + e.id + ')">Изменить</div>'
        + '<div class="menu-item danger" onclick="deleteCalEvent(' + e.id + ',\'' + escapeAttr(e.title) + '\')">Удалить</div>'
        + '</div>'
        + '</div>'
        + '</div>'
        + '</div>';
}

function _renderTriggerCard(t) {
    var fire = new Date(t.next_fire_at);
    var timeStr = fire.toLocaleTimeString('ru', {hour:'2-digit', minute:'2-digit'});
    var recurStr = t.is_recurring ? ' \u00b7 \ud83d\udd01' : '';
    var isReminder = t.action_type === 'send_message';
    var icon = isReminder ? '\ud83d\udd14' : '\u26a1';
    var suffix = isReminder ? '' : ' \u00b7 автозадача';
    return '<div class="border border-dashed border-border/60 rounded-xl p-3 mb-2 opacity-80 relative">'
        + '<div class="flex items-start justify-between">'
        + '<div class="flex-1 min-w-0">'
        + '<div class="text-[15px] font-medium text-gray-300">' + icon + ' ' + escapeHtml(t.name) + '</div>'
        + '<div class="text-[13px] text-gray-500 mt-0.5">' + timeStr + suffix + recurStr + '</div>'
        + '</div>'
        + '<div class="relative ml-2">'
        + '<button onclick="toggleMenu(\'menu-trigger-' + t.id + '\')" class="p-1 text-gray-500 hover:text-gray-300">\u22ee</button>'
        + '<div id="menu-trigger-' + t.id + '" class="menu-popup">'
        + '<div class="menu-item danger" onclick="cancelTrigger(' + t.id + ',\'' + escapeAttr(t.name) + '\')">Отменить</div>'
        + '</div>'
        + '</div>'
        + '</div>'
        + '</div>';
}

function _buildTimelineHtml() {
    var dayEvents = calendarEvents.filter(function(e) {
        return isSameDay(new Date(e.start_at), calendarDate);
    });
    var dayTriggers = calendarTriggers.filter(function(t) {
        if (!t.next_fire_at) return false;
        return isSameDay(new Date(t.next_fire_at), calendarDate);
    });

    // Unlinked triggers only (linked ones shown on event cards)
    var unlinkedReminders = calShowReminders ? dayTriggers.filter(function(t) { return t.action_type === 'send_message' && !t.event_id; }) : [];
    var unlinkedTasks = calShowTasks ? dayTriggers.filter(function(t) { return t.action_type === 'agent_process' && !t.event_id; }) : [];
    var unlinkedTriggers = unlinkedReminders.concat(unlinkedTasks);

    // Build unified timeline items sorted by time
    var items = [];
    dayEvents.forEach(function(e) {
        var time = e.all_day ? 0 : new Date(e.start_at).getTime();
        items.push({ type: 'event', time: time, allDay: !!e.all_day, data: e });
    });
    unlinkedTriggers.forEach(function(t) {
        items.push({ type: 'trigger', time: new Date(t.next_fire_at).getTime(), allDay: false, data: t });
    });
    // All-day events first, then sort by time
    items.sort(function(a, b) {
        if (a.allDay && !b.allDay) return -1;
        if (!a.allDay && b.allDay) return 1;
        return a.time - b.time;
    });

    var html = '';
    var selectedDateStr = calendarDate.toLocaleDateString('ru-RU', {day: 'numeric', month: 'long', weekday: 'long'});
    html += '<div class="text-center text-[13px] text-gray-500 mb-3">' + selectedDateStr.charAt(0).toUpperCase() + selectedDateStr.slice(1) + '</div>';

    items.forEach(function(item) {
        if (item.type === 'event') {
            html += renderEventCard(item.data);
        } else {
            html += _renderTriggerCard(item.data);
        }
    });

    var hasItems = items.length > 0;
    if (!hasItems) {
        html += '<div class="text-center text-gray-500 py-6 text-[15px]">Нет событий</div>';
        var upcoming = calendarEvents.filter(function(e) {
            return new Date(e.start_at) > calendarDate;
        }).sort(function(a, b) { return new Date(a.start_at) - new Date(b.start_at); });
        if (upcoming.length > 0) {
            html += '<div class="mt-2">'
                + '<div class="text-[13px] font-semibold text-gray-400 uppercase tracking-wider mb-2">Ближайшие</div>';
            var shownDates = {};
            upcoming.slice(0, 5).forEach(function(e) {
                var d = new Date(e.start_at);
                var dayKey = d.toLocaleDateString('ru', {day: 'numeric', month: 'long'});
                if (!shownDates[dayKey]) {
                    shownDates[dayKey] = true;
                    html += '<div class="text-[13px] text-gray-500 mt-3 mb-1">' + dayKey + '</div>';
                }
                html += renderEventCard(e);
            });
            html += '</div>';
        }
    }
    return html;
}

function _isInCurrentStrip(date) {
    if (currentStripDays.length === 0) return false;
    var first = currentStripDays[0];
    var last = currentStripDays[currentStripDays.length - 1];
    return date >= first && date <= last;
}

function _updateDaySelection() {
    var today = new Date();
    var dayNames = ['пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'вс'];
    var daysWithEvents = {};
    calendarEvents.forEach(function(e) {
        var d = new Date(e.start_at);
        daysWithEvents[d.getFullYear() + '-' + d.getMonth() + '-' + d.getDate()] = true;
    });
    var strip = document.getElementById('cal-day-strip');
    if (!strip) return;
    var buttons = strip.querySelectorAll('.day-strip-item');
    buttons.forEach(function(btn, i) {
        if (i >= currentStripDays.length) return;
        var d = currentStripDays[i];
        var isSelected = isSameDay(d, calendarDate);
        var isToday = isSameDay(d, today);
        var hasEvent = !!daysWithEvents[d.getFullYear() + '-' + d.getMonth() + '-' + d.getDate()];
        var dayIdx = (d.getDay() + 6) % 7;
        // Update day name span
        var spans = btn.querySelectorAll('span');
        if (spans[0]) spans[0].className = 'text-[10px] uppercase leading-tight ' + (isSelected ? 'text-accent' : 'text-gray-400');
        if (spans[1]) spans[1].className = 'text-[13px] font-semibold leading-tight ' + (isSelected ? 'text-accent' : (isToday ? 'text-white' : 'text-gray-400'));
        // Update dot
        var dot = btn.querySelector('.w-1');
        if (dot) dot.className = 'w-1 h-1 rounded-full mt-px ' + (hasEvent ? (isSelected ? 'bg-accent' : 'bg-gray-500') : 'bg-transparent');
    });
}

function _updateTimelineOnly() {
    var timeline = document.getElementById('cal-timeline');
    if (timeline) timeline.innerHTML = _buildTimelineHtml();
}

function _updateHeader() {
    var monthNames = ['Январь','Февраль','Март','Апрель','Май','Июнь','Июль','Август','Сентябрь','Октябрь','Ноябрь','Декабрь'];
    var monthYear = monthNames[calendarDate.getMonth()] + ' ' + calendarDate.getFullYear();
    var today = new Date();
    var isCurrentWeek = isSameDay(calendarDate, today);

    // Update month/year button text
    var container = document.getElementById('screen-calendar');
    if (!container) return;
    var monthBtn = container.querySelector('button[onclick="toggleMonthPicker()"]');
    if (monthBtn) monthBtn.textContent = monthYear;

    // Update today button visibility
    var headerRow = monthBtn && monthBtn.parentElement;
    if (headerRow) {
        var existingTodayBtn = headerRow.querySelector('button[onclick="calGoToday()"]');
        if (isCurrentWeek && existingTodayBtn) {
            existingTodayBtn.remove();
        } else if (!isCurrentWeek && !existingTodayBtn) {
            var btn = document.createElement('button');
            btn.setAttribute('onclick', 'calGoToday()');
            btn.className = 'text-[11px] text-accent font-medium px-2 py-0.5 rounded-md bg-accent/10 hover:bg-accent/20 transition-colors';
            btn.textContent = 'Сегодня';
            headerRow.appendChild(btn);
        }
    }
}

function renderCalendar(weekDays) {
    var container = document.getElementById('screen-calendar');
    var today = new Date();
    var dayNames = ['пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'вс'];
    var monthNames = ['Январь','Февраль','Март','Апрель','Май','Июнь','Июль','Август','Сентябрь','Октябрь','Ноябрь','Декабрь'];

    var monthYear = monthNames[calendarDate.getMonth()] + ' ' + calendarDate.getFullYear();
    var isCurrentWeek = isSameDay(calendarDate, today);

    var daysWithEvents = {};
    calendarEvents.forEach(function(e) {
        var d = new Date(e.start_at);
        daysWithEvents[d.getFullYear() + '-' + d.getMonth() + '-' + d.getDate()] = true;
    });

    var stripDays = getStripDays(calendarDate);
    currentStripDays = stripDays;
    var dayStripHtml = stripDays.map(function(d) {
        var isSelected = isSameDay(d, calendarDate);
        var isToday = isSameDay(d, today);
        var hasEvent = !!daysWithEvents[d.getFullYear() + '-' + d.getMonth() + '-' + d.getDate()];
        var dateNum = d.getDate();
        var ts = d.getTime();
        var dayIdx = (d.getDay() + 6) % 7;
        return '<button onclick="selectCalDay(' + ts + ')" class="day-strip-item flex flex-col items-center gap-px py-1 rounded-lg transition-colors" style="width:calc(100%/7);min-width:calc(100%/7);">'
            + '<span class="text-[10px] uppercase leading-tight ' + (isSelected ? 'text-accent' : 'text-gray-400') + '">' + dayNames[dayIdx] + '</span>'
            + '<span class="text-[13px] font-semibold leading-tight ' + (isSelected ? 'text-accent' : (isToday ? 'text-white' : 'text-gray-400')) + '">' + dateNum + '</span>'
            + '<div class="w-1 h-1 rounded-full mt-px ' + (hasEvent ? (isSelected ? 'bg-accent' : 'bg-gray-500') : 'bg-transparent') + '"></div>'
            + '</button>';
    }).join('');

    var timelineHtml = _buildTimelineHtml();

    var filtersHtml = '<div id="cal-filters" class="' + (calFiltersOpen ? '' : 'hidden ') + 'flex gap-3 py-2 px-4 bg-bg border-b border-border">'
        + '<label class="flex items-center gap-1.5 text-[13px] text-gray-400 cursor-pointer">'
        + '<input type="checkbox" ' + (calShowReminders ? 'checked' : '') + ' onchange="calToggleFilter(\'reminders\', this.checked)" class="rounded border-border bg-surface text-accent w-3.5 h-3.5">'
        + ' \ud83d\udd14 Напоминания'
        + '</label>'
        + '<label class="flex items-center gap-1.5 text-[13px] text-gray-400 cursor-pointer">'
        + '<input type="checkbox" ' + (calShowTasks ? 'checked' : '') + ' onchange="calToggleFilter(\'tasks\', this.checked)" class="rounded border-border bg-surface text-accent w-3.5 h-3.5">'
        + ' \u26a1 Поручения'
        + '</label>'
        + '</div>';

    var todayBtnHtml = !isCurrentWeek
        ? '<button onclick="calGoToday()" class="text-[11px] text-accent font-medium px-2 py-0.5 rounded-md bg-accent/10 hover:bg-accent/20 transition-colors">Сегодня</button>'
        : '';

    var filterBtnClass = (calShowReminders || calShowTasks) ? 'text-accent' : 'text-gray-400';
    var filterBtnHtml = '<button onclick="toggleCalFilters()" class="p-1.5 ' + filterBtnClass + ' hover:text-white transition-colors">'
        + '<svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/></svg>'
        + '</button>';

    container.innerHTML = '<div style="position:sticky;top:0;z-index:30;background:#0F0F13;">'
        + '<div class="flex items-center justify-between px-4 pt-4 pb-2">'
        + '<button onclick="calNavWeek(-1)" class="p-1.5 text-gray-400 hover:text-white">\u25c0</button>'
        + '<div class="flex items-center gap-2">'
        + '<button onclick="toggleMonthPicker()" class="text-base font-bold tracking-tight text-white hover:text-accent transition-colors">' + monthYear + '</button>'
        + todayBtnHtml
        + '</div>'
        + '<div class="flex items-center gap-0.5">'
        + filterBtnHtml
        + '<button onclick="calNavWeek(1)" class="p-1.5 text-gray-400 hover:text-white">\u25b6</button>'
        + '</div>'
        + '</div>'
        + '<div id="cal-month-picker" class="hidden px-4 pb-3"></div>'
        + '<div id="cal-day-strip" class="day-strip-scroll bg-surface rounded-xl py-0.5 mx-4 mb-2">' + dayStripHtml + '</div>'
        + filtersHtml
        + '</div>'
        + '<div id="cal-timeline" class="px-4 pt-2">' + timelineHtml + '</div>'
        + '<button onclick="showCreateEvent()" class="fixed bottom-24 right-4 w-12 h-12 bg-accent rounded-full flex items-center justify-center text-white text-2xl shadow-lg hover:bg-accent-dim transition-colors z-40">+</button>';

    // Scroll day strip to center selected day
    var strip = document.getElementById('cal-day-strip');
    if (strip) {
        var _userScrollEnabled = false;

        function centerStrip() {
            var iw = strip.scrollWidth / stripDays.length;
            if (iw > 0) {
                var half = Math.floor(CAL_STRIP_DAYS / 2);
                strip.scrollLeft = iw * half - strip.clientWidth / 2 + iw / 2;
            }
            setTimeout(function() { _userScrollEnabled = true; }, 400);
        }

        requestAnimationFrame(function() { requestAnimationFrame(centerStrip); });

        var scrollTimeout = null;
        strip.addEventListener('scroll', function() {
            if (!_userScrollEnabled) return;
            clearTimeout(scrollTimeout);
            scrollTimeout = setTimeout(function() {
                var itemWidth = strip.scrollWidth / stripDays.length;
                if (itemWidth <= 0) return;
                if (strip.scrollLeft < itemWidth * 2) {
                    var firstVisible = Math.round(strip.scrollLeft / itemWidth);
                    var targetDate = stripDays[firstVisible];
                    if (targetDate && !isSameDay(targetDate, calendarDate)) {
                        tg.HapticFeedback.impactOccurred('light');
                        selectCalDay(targetDate.getTime());
                    }
                } else if (strip.scrollLeft > strip.scrollWidth - strip.clientWidth - itemWidth * 2) {
                    var lastVisible = Math.round((strip.scrollLeft + strip.clientWidth) / itemWidth) - 1;
                    var targetDate = stripDays[lastVisible];
                    if (targetDate && !isSameDay(targetDate, calendarDate)) {
                        tg.HapticFeedback.impactOccurred('light');
                        selectCalDay(targetDate.getTime());
                    }
                }
            }, 150);
        }, {passive: true});
    }
}

// ── Public API ──────────────────────────────────────

export async function loadCalendar(silent) {
    var container = document.getElementById('screen-calendar');
    var isSilent = silent && container.children.length > 0;

    if (!isSilent) {
        container.innerHTML = '<div class="flex justify-center py-12"><div class="w-7 h-7 border-[3px] border-gray-600 border-t-accent rounded-full" style="animation: spin 0.8s linear infinite;"></div></div>';
    }

    var weekDays = getWeekDays(calendarDate);
    var stripRange = getStripDays(calendarDate);
    var fromDate = new Date(stripRange[0].getFullYear(), stripRange[0].getMonth(), stripRange[0].getDate());
    var toDate = new Date(stripRange[stripRange.length - 1].getFullYear(), stripRange[stripRange.length - 1].getMonth(), stripRange[stripRange.length - 1].getDate() + 1);
    var from = fromDate.toISOString();
    var to = toDate.toISOString();

    try {
        var results = await Promise.all([
            api('/api/events?from=' + encodeURIComponent(from) + '&to=' + encodeURIComponent(to)),
            api('/api/triggers'),
        ]);
        calendarEvents = results[0] || [];
        calendarTriggers = (results[1] && results[1].triggers) || [];

        if (isSilent) {
            // Update only timeline and day dots without re-rendering the full UI
            _updateDaySelection();
            _updateTimelineOnly();
        } else {
            renderCalendar(weekDays);
        }
    } catch (e) {
        if (!isSilent) {
            container.innerHTML = '<div class="text-center text-gray-400 py-12">Ошибка загрузки</div>';
        }
    }
}

export function toggleEventCard(id) {
    if (expandedEventIds[id]) {
        delete expandedEventIds[id];
    } else {
        expandedEventIds[id] = true;
    }
    _updateTimelineOnly();
}

export function selectCalDay(timestamp) {
    calendarDate = new Date(timestamp);
    if (_isInCurrentStrip(calendarDate)) {
        _updateDaySelection();
        _updateTimelineOnly();
        _updateHeader();
    } else {
        renderCalendar(getWeekDays(calendarDate));
    }
}

export function calNavWeek(dir) {
    calendarDate.setDate(calendarDate.getDate() + dir * 7);
    renderCalendar(getWeekDays(calendarDate));
    _fetchCalendarData();
}

function _fetchCalendarData() {
    var stripRange = getStripDays(calendarDate);
    var fromDate = new Date(stripRange[0].getFullYear(), stripRange[0].getMonth(), stripRange[0].getDate());
    var toDate = new Date(stripRange[stripRange.length - 1].getFullYear(), stripRange[stripRange.length - 1].getMonth(), stripRange[stripRange.length - 1].getDate() + 1);
    Promise.all([
        api('/api/events?from=' + encodeURIComponent(fromDate.toISOString()) + '&to=' + encodeURIComponent(toDate.toISOString())),
        api('/api/triggers'),
    ]).then(function(results) {
        calendarEvents = results[0] || [];
        calendarTriggers = (results[1] && results[1].triggers) || [];
        var timeline = document.getElementById('cal-timeline');
        if (timeline) {
            timeline.innerHTML = _buildTimelineHtml();
            _updateStripDots();
        } else {
            renderCalendar(getWeekDays(calendarDate));
        }
    }).catch(function() {});
}

function _updateStripDots() {
    var daysWithEvents = {};
    calendarEvents.forEach(function(e) {
        var d = new Date(e.start_at);
        daysWithEvents[d.getFullYear() + '-' + d.getMonth() + '-' + d.getDate()] = true;
    });
    var strip = document.getElementById('cal-day-strip');
    if (!strip) return;
    var dots = strip.querySelectorAll('.day-strip-item .w-1');
    var stripDays = getStripDays(calendarDate);
    dots.forEach(function(dot, i) {
        if (i < stripDays.length) {
            var d = stripDays[i];
            var hasEvent = !!daysWithEvents[d.getFullYear() + '-' + d.getMonth() + '-' + d.getDate()];
            var isSelected = isSameDay(d, calendarDate);
            dot.className = 'w-1 h-1 rounded-full mt-px ' + (hasEvent ? (isSelected ? 'bg-accent' : 'bg-gray-500') : 'bg-transparent');
        }
    });
}

export function calGoToday() {
    selectCalDay(new Date().getTime());
    _fetchCalendarData();
}

export function toggleCalFilters() {
    calFiltersOpen = !calFiltersOpen;
    var el = document.getElementById('cal-filters');
    if (el) el.classList.toggle('hidden', !calFiltersOpen);
}

export function calToggleFilter(type, checked) {
    if (type === 'reminders') {
        calShowReminders = checked;
        localStorage.setItem('calShowReminders', checked);
    } else if (type === 'tasks') {
        calShowTasks = checked;
        localStorage.setItem('calShowTasks', checked);
    }
    _updateTimelineOnly();
}

export function toggleMonthPicker() {
    calMonthPickerOpen = !calMonthPickerOpen;
    var el = document.getElementById('cal-month-picker');
    if (!calMonthPickerOpen) { el.classList.add('hidden'); el.innerHTML = ''; return; }
    el.classList.remove('hidden');
    var monthNamesShort = ['Янв','Фев','Мар','Апр','Май','Июн','Июл','Авг','Сен','Окт','Ноя','Дек'];
    var curMonth = calendarDate.getMonth();
    var curYear = calendarDate.getFullYear();
    var yearHtml = '<div class="flex items-center justify-center gap-4 mb-2">'
        + '<button onclick="calPickerYear(-1)" class="text-gray-400 hover:text-white p-1">\u25c0</button>'
        + '<span id="cal-picker-year" class="text-sm font-semibold text-white">' + curYear + '</span>'
        + '<button onclick="calPickerYear(1)" class="text-gray-400 hover:text-white p-1">\u25b6</button>'
        + '</div>';
    var gridHtml = '<div class="grid grid-cols-4 gap-1.5">';
    for (var m = 0; m < 12; m++) {
        var isCur = m === curMonth && curYear === calendarDate.getFullYear();
        gridHtml += '<button onclick="calPickMonth(' + m + ')" class="py-1.5 rounded-lg text-xs font-medium transition-colors '
            + (isCur ? 'bg-accent/20 text-accent' : 'text-gray-400 hover:text-white hover:bg-surface') + '">'
            + monthNamesShort[m] + '</button>';
    }
    gridHtml += '</div>';
    el.innerHTML = '<div class="bg-surface border border-border rounded-xl p-3">' + yearHtml + gridHtml + '</div>';
}

export function calPickerYear(dir) {
    var el = document.getElementById('cal-picker-year');
    var y = parseInt(el.textContent) + dir;
    el.textContent = y;
}

export function calPickMonth(month) {
    var yearEl = document.getElementById('cal-picker-year');
    var year = yearEl ? parseInt(yearEl.textContent) : calendarDate.getFullYear();
    calendarDate = new Date(year, month, 1);
    calMonthPickerOpen = false;
    renderCalendar(getWeekDays(calendarDate));
    _fetchCalendarData();
}

export function deleteCalEvent(id, title) {
    tg.showConfirm('Удалить событие \u00ab' + title + '\u00bb?', async function(ok) {
        if (!ok) return;
        closeAllMenus();
        try {
            await api('/api/events/' + id, {method:'DELETE'});
            tg.HapticFeedback.notificationOccurred('success');
            loadCalendar();
        } catch(e) { showError('Ошибка удаления'); }
    });
}

export function showCreateEvent(prefill) {
    prefill = prefill || {};
    var container = document.getElementById('screen-calendar');
    var defDate = prefill.date ? new Date(prefill.date) : new Date();
    var y = defDate.getFullYear();
    var m = String(defDate.getMonth() + 1).padStart(2, '0');
    var d = String(defDate.getDate()).padStart(2, '0');
    var dateStr = y + '-' + m + '-' + d;
    var inputCls = 'w-full bg-surface border border-border rounded-xl px-4 py-3 text-[15px] text-white focus:border-accent outline-none appearance-none';
    container.innerHTML = '<div class="p-4"><div class="mb-5">'
        + '<button onclick="loadCalendar()" class="text-gray-400 hover:text-white text-[15px] flex items-center gap-1.5">'
        + '<svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5"/><path d="M12 19l-7-7 7-7"/></svg>'
        + 'Назад</button>'
        + '</div>'
        + '<input id="ev-title" type="text" maxlength="255" class="w-full text-lg font-semibold bg-transparent border-b border-border text-white outline-none pb-2 mb-5 focus:border-accent transition-colors duration-150" placeholder="Название события" value="' + escapeAttr(prefill.title || '') + '">'
        + '<div class="space-y-4">'
        + '<div>'
        + '<label class="text-[13px] font-medium text-gray-400 mb-1.5 block">Дата</label>'
        + '<input id="ev-date" type="date" value="' + dateStr + '" class="' + inputCls + ' cal-input">'
        + '</div>'
        + '<div class="flex items-center gap-3">'
        + '<label class="flex items-center gap-2.5 text-[15px] text-gray-300 cursor-pointer">'
        + '<input id="ev-allday" type="checkbox" onchange="document.getElementById(\'ev-times\').classList.toggle(\'hidden\', this.checked)" class="rounded border-border bg-surface text-accent w-4 h-4">'
        + ' Весь день'
        + '</label>'
        + '</div>'
        + '<div id="ev-times" class="flex gap-3">'
        + '<div class="flex-1">'
        + '<label class="text-[13px] font-medium text-gray-400 mb-1.5 block">Начало</label>'
        + '<input id="ev-start" type="time" value="' + escapeAttr(prefill.startTime || '') + '" class="' + inputCls + ' cal-input">'
        + '</div>'
        + '<div class="flex-1">'
        + '<label class="text-[13px] font-medium text-gray-400 mb-1.5 block">Конец</label>'
        + '<input id="ev-end" type="time" value="' + escapeAttr(prefill.endTime || '') + '" class="' + inputCls + ' cal-input">'
        + '</div>'
        + '</div>'
        + '<div>'
        + '<label class="text-[13px] font-medium text-gray-400 mb-1.5 block">Место</label>'
        + '<input id="ev-location" type="text" maxlength="500" class="' + inputCls + '" placeholder="Кафе на Тверской" value="' + escapeAttr(prefill.location || '') + '">'
        + '</div>'
        + '<div>'
        + '<label class="text-[13px] font-medium text-gray-400 mb-1.5 block">Дополнительно</label>'
        + '<textarea id="ev-description" maxlength="2000" class="w-full min-h-[80px] bg-surface border border-border text-[15px] text-gray-200 rounded-xl p-4 outline-none resize-y leading-relaxed focus:border-accent transition-colors duration-150" placeholder="Заметки, ссылки, детали..." oninput="updateEvDescCounter(this)">' + escapeHtml(prefill.description || '') + '</textarea>'
        + '<div class="flex justify-end mt-1"><span id="ev-desc-counter" class="text-[11px] text-gray-600">' + (prefill.description || '').length + ' / 2000</span></div>'
        + '</div>'
        + '<button onclick="submitCreateEvent(' + (prefill.editId || 'null') + ')" class="w-full bg-accent hover:bg-accent-dim text-white font-semibold py-3 rounded-xl transition-colors text-[15px] mt-1">' + (prefill.editId ? 'Сохранить' : 'Создать') + '</button>'
        + '</div></div>';
}

export function updateEvDescCounter(textarea) {
    var counter = document.getElementById('ev-desc-counter');
    if (!counter) return;
    var len = textarea.value.length;
    counter.textContent = len + ' / 2000';
    if (len > 2000) counter.className = 'text-[11px] text-red-400 font-medium';
    else if (len > 1800) counter.className = 'text-[11px] text-yellow-400';
    else counter.className = 'text-[11px] text-gray-600';
}

export async function editCalEvent(id) {
    closeAllMenus();
    var ev = calendarEvents.find(function(e) { return e.id === id; });
    if (!ev) { showError('Событие не найдено'); return; }
    var start = new Date(ev.start_at);
    var startTime = ev.all_day ? '' : pad2(start.getHours()) + ':' + pad2(start.getMinutes());
    var endTime = '';
    if (ev.end_at && !ev.all_day) {
        var end = new Date(ev.end_at);
        endTime = pad2(end.getHours()) + ':' + pad2(end.getMinutes());
    }
    showCreateEvent({
        editId: id,
        title: ev.title,
        date: ev.start_at,
        startTime: startTime,
        endTime: endTime,
        location: ev.location || '',
        description: ev.description || '',
        allDay: !!ev.all_day,
    });
    if (ev.all_day) {
        var cb = document.getElementById('ev-allday');
        if (cb) { cb.checked = true; document.getElementById('ev-times').classList.add('hidden'); }
    }
}

export async function submitCreateEvent(editId) {
    var title = document.getElementById('ev-title').value.trim();
    if (!title) { showError('Введите название'); return; }
    var date = document.getElementById('ev-date').value;
    var allDay = document.getElementById('ev-allday').checked;
    var startTime = document.getElementById('ev-start').value;
    var endTime = document.getElementById('ev-end').value;
    var desc = (document.getElementById('ev-description').value || '').trim();
    if (desc.length > 2000) { showError('Описание слишком длинное (макс. 2000 символов)'); return; }

    var start_at, end_at = null;
    if (allDay) {
        start_at = new Date(date + 'T00:00:00').toISOString();
    } else {
        if (!startTime) { showError('Укажите время начала'); return; }
        start_at = new Date(date + 'T' + startTime).toISOString();
        if (endTime) end_at = new Date(date + 'T' + endTime).toISOString();
    }

    var body = {title: title, start_at: start_at, end_at: end_at, all_day: allDay, location: document.getElementById('ev-location').value.trim(), description: desc};

    try {
        if (editId) {
            await api('/api/events/' + editId, { method: 'PUT', body: JSON.stringify(body) });
        } else {
            await api('/api/events', { method: 'POST', body: JSON.stringify(body) });
        }
        tg.HapticFeedback.notificationOccurred('success');
        loadCalendar();
    } catch(e) { showError(editId ? 'Ошибка сохранения' : 'Ошибка создания'); }
}

export function cancelTrigger(id, name) {
    closeAllMenus();
    tg.showConfirm('Выключить напоминание "' + name + '"?', function(confirmed) {
        if (confirmed) {
            doCancelTrigger(id);
        }
    });
}

async function doCancelTrigger(id) {
    try {
        await api('/api/triggers/' + id, { method: 'DELETE' });
        loadCalendar();
    } catch (e) {
        showError(e.message);
    }
}
