// Mark same-origin writes so the server can reject cross-site forms.
const campusFetch = window.fetch.bind(window);
window.fetch = (input, options = {}) => {
    const url = new URL(input instanceof Request ? input.url : input, location.href);
    if (url.origin === location.origin && /^(POST|PUT|DELETE)$/i.test(options.method || 'GET')) {
        const headers = new Headers(options.headers);
        headers.set('X-Campus-Request', '1');
        options = { ...options, headers };
    }
    return campusFetch(input, options);
};
document.addEventListener('keydown', event => {
    if (event.target.matches('[role="button"]') && ['Enter',' '].includes(event.key)) {
        event.preventDefault();
        event.target.click();
    }
});
// ============================================================
// MAIN.JS — Language (EN/CN) + Theme (Dark/Light) System
// ============================================================

// ============ LANGUAGE ============
let currentLang = localStorage.getItem('lang') || 'en';

function applyLang() {
    currentLang = localStorage.getItem('lang') || 'en';

    // Active button state
    const enBtn = document.getElementById('langEN');
    const cnBtn = document.getElementById('langCN');
    if (enBtn && cnBtn) {
        enBtn.classList.toggle('active', currentLang === 'en');
        cnBtn.classList.toggle('active', currentLang === 'cn');
    }

    // Text content
    document.querySelectorAll('[data-en]').forEach(el => {
        const text = el.getAttribute('data-' + currentLang);
        if (text !== null && text !== '') {
            if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') {
                el.value = text;
            } else {
                el.textContent = text;
            }
        }
    });

    // Placeholders
    document.querySelectorAll('[data-en-ph]').forEach(el => {
        const ph = el.getAttribute('data-' + currentLang + '-ph');
        if (ph) el.placeholder = ph;
    });

    // Chat input default
    const chatInput = document.getElementById('chatInput');
    if (chatInput && !chatInput.value) {
        chatInput.placeholder = currentLang === 'en' ? "Ask a question..." : "提问...";
    }

    document.documentElement.lang = currentLang === 'cn' ? 'zh-CN' : 'en';
    window.dispatchEvent(new CustomEvent('languageChanged', { detail: { lang: currentLang } }));
}

function toggleLang() {
    currentLang = currentLang === 'en' ? 'cn' : 'en';
    localStorage.setItem('lang', currentLang);
    applyLang();
}

window.getLang = () => currentLang;
window.applyLang = applyLang;
window.toggleLang = toggleLang;

// ============ THEME (DARK / LIGHT) ============
function applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('theme', theme);

    document.querySelectorAll('.theme-toggle').forEach(btn => {
        btn.textContent = theme === 'dark' ? '☀️' : '🌙';
        btn.title = theme === 'dark' ? 'Switch to Light Mode' : 'Switch to Dark Mode';
        btn.setAttribute('aria-label', btn.title);
    });
}

function getTheme() {
    return localStorage.getItem('theme') || 'light';
}

function toggleTheme() {
    const next = getTheme() === 'dark' ? 'light' : 'dark';
    applyTheme(next);
}

window.getTheme = getTheme;
window.applyTheme = applyTheme;
window.toggleTheme = toggleTheme;

// ---------- Apply theme IMMEDIATELY (no flash of wrong theme) ----------
(function () {
    const savedTheme = localStorage.getItem('theme') || 'light';
    document.documentElement.setAttribute('data-theme', savedTheme);
})();

// ---------- Init after DOM ----------
document.addEventListener('DOMContentLoaded', () => {
    applyTheme(getTheme());
    applyLang();
});
document.addEventListener('click', async event => {
    const link = event.target.closest('a[href="/logout"]');
    if (!link) return;
    event.preventDefault();
    const cn = getLang() === 'cn';
    const modal = document.createElement('dialog');
    modal.innerHTML = cn ? '<h2>确认退出登录？</h2><form method="dialog"><button value="no" autofocus>取消</button><button value="yes">确认退出</button></form>' : '<h2>Log out of your account?</h2><form method="dialog"><button value="no" autofocus>Cancel</button><button value="yes">Yes, log out</button></form>';
    modal.addEventListener('close', async () => {
        if (modal.returnValue === 'yes' && (await fetch('/logout', {method:'POST'})).ok) location.assign('/login');
        modal.remove();
    });
    document.body.append(modal);
    modal.showModal();
});

async function refreshNotifications() {
    if (document.hidden || !document.querySelector('[data-count]')) return;
    try {
        const response = await fetch('/api/notifications');
        if (!response.ok) return;
        const { senders, support } = await response.json();
        const counts = {messages: senders.reduce((sum,s) => sum+s.unread,0), support};
        for (const badge of document.querySelectorAll('[data-count], [data-sender]')) {
            const count = badge.dataset.count ? counts[badge.dataset.count] : senders.find(s=>s.id===Number(badge.dataset.sender))?.unread || 0;
            badge.textContent = count;
            badge.hidden = !count;
        }
    } catch { /* Retry on the next refresh. */ }
}
refreshNotifications();
setInterval(refreshNotifications, 4000);
document.addEventListener('visibilitychange', refreshNotifications);
document.querySelectorAll('[data-utc]').forEach(time => {
    const date = new Date(time.dataset.utc.replace(' ','T')+'Z');
    if (!isNaN(date)) time.textContent=date.toLocaleString();
});
document.querySelectorAll('form[data-save]').forEach(form => form.addEventListener('submit',async event=>{
    event.preventDefault();
    const button=form.querySelector('button[type=submit]') || form.querySelector('button:not([type=button])');
    button.disabled=true;
    const fields=new FormData(form);
    const multipart=form.enctype==='multipart/form-data';
    try {
        const response=await fetch(form.dataset.save,{method:'POST',headers:multipart?{}:{'Content-Type':'application/json'},body:multipart?fields:JSON.stringify(Object.fromEntries(fields))});
        if (!response.ok) throw new Error((await response.json()).message || 'Please try again.');
        location.reload();
    } catch(error) {
        const status=form.querySelector('.photo-status') || document.querySelector('#formStatus');
        if(status) status.textContent=error.message;
        button.disabled=false;
    }
}));

const ticketList = document.querySelector('[data-ticket-list]');
if (ticketList) {
    let lastMarkup = '';
    setInterval(async () => {
        if (document.hidden) return;
        try {
            const response = await fetch('/support?rows=' + ticketList.dataset.ticketList);
            if (!response.ok || response.redirected) return;
            const markup = await response.text();
            if (markup === lastMarkup) return;
            lastMarkup = markup;
            ticketList.innerHTML = markup;
            ticketList.querySelectorAll('[data-en]').forEach(label => label.textContent=label.dataset[getLang()]);
            ticketList.querySelectorAll('[data-utc]').forEach(time => {
                time.textContent = new Date(time.dataset.utc.replace(' ','T')+'Z').toLocaleString();
            });
        } catch { /* Retry when the inbox is visible again. */ }
    }, 4000);
}
