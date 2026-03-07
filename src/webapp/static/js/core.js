// ── Telegram WebApp globals ──────────────────────────
export var tg = window.Telegram.WebApp;
export var initData = tg.initData;

// ── Shared state ────────────────────────────────────
export var currentUser = null;
export var currentTab = 'home';
export var openMenuId = null;
export var PERSONA_EMOJIS = {};

export function setCurrentUser(u) { currentUser = u; }
export function setCurrentTab(t) { currentTab = t; }
export function getCurrentTab() { return currentTab; }

// ── API wrapper ─────────────────────────────────────
export async function api(path, options) {
    options = options || {};
    var resp = await fetch('/webapp' + path, {
        method: options.method || 'GET',
        headers: {
            'X-Init-Data': initData,
            'Content-Type': 'application/json',
        },
        body: options.body || undefined,
    });
    if (!resp.ok) {
        var err = {};
        try { err = await resp.json(); } catch (e) {}
        if (resp.status === 401) {
            showError('Сессия истекла. Переоткройте Mini App.');
            return null;
        }
        throw new Error(err.error || 'HTTP ' + resp.status);
    }
    return resp.json();
}

// ── UI helpers ──────────────────────────────────────
export function showError(msg) {
    tg.showAlert(msg);
}

export function spinnerHtml() {
    return '<div class="flex justify-center py-12"><div class="w-7 h-7 border-[3px] border-gray-700 border-t-accent rounded-full" style="animation: spin 0.8s linear infinite;"></div></div>';
}

// ── Utilities ───────────────────────────────────────
export function escapeHtml(str) {
    if (!str) return '';
    var div = document.createElement('div');
    div.textContent = str;
    return div.innerHTML;
}

export function escapeAttr(str) {
    if (!str) return '';
    return str.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/'/g, '&#39;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

export function formatDate(isoStr) {
    if (!isoStr) return '';
    try {
        var d = new Date(isoStr);
        return d.toLocaleDateString('ru-RU', {
            day: 'numeric',
            month: 'short',
            year: 'numeric',
            hour: '2-digit',
            minute: '2-digit',
        });
    } catch (e) {
        return isoStr;
    }
}

export function personaAvatar(key) {
    return 'img/persona/' + encodeURIComponent(key) + '.png';
}

// ── Menu helpers ────────────────────────────────────
export function toggleMenu(menuId) {
    if (openMenuId && openMenuId !== menuId) {
        var prev = document.getElementById(openMenuId);
        if (prev) prev.classList.remove('open');
    }
    var el = document.getElementById(menuId);
    el.classList.toggle('open');
    openMenuId = el.classList.contains('open') ? menuId : null;
    event.stopPropagation();
}

export function closeAllMenus() {
    if (openMenuId) {
        var el = document.getElementById(openMenuId);
        if (el) el.classList.remove('open');
        openMenuId = null;
    }
}
