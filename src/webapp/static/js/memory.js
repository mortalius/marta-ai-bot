import { api, tg, escapeHtml, showError, spinnerHtml } from './core.js';

var expandedFactIndices = {};

export async function loadMemory(silent) {
    var container = document.getElementById('screen-memory');
    if (!silent || container.children.length === 0) {
        container.innerHTML = spinnerHtml();
        expandedFactIndices = {};
    }
    try {
        var data = await api('/api/memory');
        if (!data) return;
        if (data.facts.length === 0) {
            container.innerHTML =
                '<div class="text-center py-16">'
                + '<svg class="w-10 h-10 text-gray-600 mx-auto mb-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2a4 4 0 0 1 4 4c0 1.95-1.4 3.58-3.25 3.93L12 22"/><path d="M12 2a4 4 0 0 0-4 4c0 1.95 1.4 3.58 3.25 3.93"/><path d="M16 16c0-2.21-1.79-4-4-4s-4 1.79-4 4"/></svg>'
                + '<p class="text-gray-500 text-sm">Память пуста.<br>Марта запоминает факты из ваших разговоров.</p>'
                + '</div>';
            return;
        }
        var html = '<div class="space-y-1">';
        data.facts.forEach(function(fact, i) {
            var cleanFact = fact.replace(/^-\s*/, '');
            html += '<div class="flex items-start gap-2 py-2 px-3 rounded-md cursor-pointer transition-colors duration-150 active:bg-surface/60" style="background: #15151b;" onclick="toggleFact(' + i + ')">'
                + '<span class="text-accent font-sans text-xs mt-0.5 flex-shrink-0">&rsaquo;</span>'
                + '<span id="fact-' + i + '" class="flex-1 text-xs text-gray-300 font-sans leading-relaxed fact-clamped">' + escapeHtml(cleanFact) + '</span>'
                + '<button class="p-1 text-gray-700 hover:text-red-400 transition-colors duration-150 flex-shrink-0" onclick="event.stopPropagation(); deleteFact(' + i + ')" style="opacity: 0.3;"'
                + ' onmouseenter="this.style.opacity=1" onmouseleave="this.style.opacity=0.3">'
                + '<svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>'
                + '</button>'
                + '</div>';
        });
        html += '</div>';
        html += '<div class="text-center mt-6"><button class="text-xs text-gray-600 hover:text-red-400 transition-colors duration-150" onclick="clearAllMemory()">Очистить память</button></div>';
        container.innerHTML = html;
    } catch (e) {
        container.innerHTML = '<div class="text-red-400 text-sm text-center py-8">' + escapeHtml(e.message) + '</div>';
    }
}

export function toggleFact(index) {
    var el = document.getElementById('fact-' + index);
    if (!el) return;
    if (expandedFactIndices[index]) {
        el.classList.remove('fact-expanded');
        el.classList.add('fact-clamped');
        delete expandedFactIndices[index];
    } else {
        el.classList.remove('fact-clamped');
        el.classList.add('fact-expanded');
        expandedFactIndices[index] = true;
    }
}

export function deleteFact(index) {
    tg.showConfirm('Удалить этот факт из памяти?', function(confirmed) {
        if (confirmed) {
            doDeleteFact(index);
        }
    });
}

async function doDeleteFact(index) {
    try {
        await api('/api/memory/' + index, { method: 'DELETE' });
        loadMemory();
    } catch (e) {
        showError(e.message);
    }
}

export function clearAllMemory() {
    tg.showConfirm('Очистить всю память? Это действие необратимо.', function(confirmed) {
        if (confirmed) {
            doClearAllMemory();
        }
    });
}

async function doClearAllMemory() {
    try {
        await api('/api/memory', { method: 'DELETE' });
        loadMemory();
    } catch (e) {
        showError(e.message);
    }
}
