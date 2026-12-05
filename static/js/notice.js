// ============================================================
// NOTICE.JS — Live notices loader (bilingual + search + filter)
// ============================================================

(function () {
    // ---------- Helpers ----------
    function escapeHtml(str) {
        if (str == null) return '';
        const d = document.createElement('div');
        d.textContent = String(str);
        return d.innerHTML.replaceAll('"', '&quot;').replaceAll("'", '&#39;');
    }

    function safeUrl(url) {
        if (!url) return '#';
        const u = String(url).trim();
        if (/^https?:\/\//i.test(u) || u.startsWith('/')) return u;
        return '#';
    }

    function getLangSafe() {
        return (window.getLang && window.getLang()) || 'en';
    }

    // ---------- Renderers ----------
    function renderNotice(n, compact) {
        const lang = getLangSafe();
        const title = lang === 'cn' ? (n.title_cn || n.title) : n.title;
        const date = n.date || '';
        const link = "#";
        const target = `data-notice-id="${Number(n.id)}"`;

        if (compact) {
            return `
                <div class="notice-item">
                    <div class="notice-dot"></div>
                    <div class="notice-text">
                        <div class="notice-date">${escapeHtml(date)}</div>
                        <a href="${escapeHtml(link)}" ${target} class="notice-title">
                            ${escapeHtml(title)}
                        </a>
                    </div>
                </div>`;
        }

        return `
            <a href="${escapeHtml(link)}" ${target} class="notice-card">
                <div class="notice-icon-box">📌</div>
                <div class="notice-content">
                    <div class="notice-card-title">${escapeHtml(title)}</div>
                    <div class="notice-card-date">📅 ${escapeHtml(date)}</div>
                </div>
            </a>`;
    }

    function openNotice(n) {
        const cn=getLangSafe()==='cn';
        const dialog=document.createElement('dialog');
        dialog.className='notice-detail-dialog';
        dialog.style.width='min(92vw, 620px)';
        const title=document.createElement('h2');title.textContent=cn?(n.title_cn||n.title):n.title;
        const date=document.createElement('p');date.textContent=n.date||'';date.style.margin='10px 0';
        const details=document.createElement('p');details.style.whiteSpace='pre-wrap';details.style.overflowWrap='anywhere';details.textContent=(cn?(n.description_cn||n.description):(n.description||n.description_cn)) || (cn?'此公告没有附加详情。':'No additional details were provided for this notice.');
        dialog.append(title,date,details);
        if(safeUrl(n.link)!=='#') {const a=document.createElement('a');a.href=safeUrl(n.link);a.target='_blank';a.rel='noopener noreferrer';a.textContent=cn?'查看原文':'Open original notice';a.style.display='block';a.style.marginTop='16px';dialog.append(a);}
        const close=document.createElement('button');close.type='button';close.textContent=cn?'关闭':'Close';close.style.marginTop='20px';close.onclick=()=>dialog.close();dialog.append(close);
        dialog.addEventListener('close',()=>dialog.remove());document.body.append(dialog);dialog.showModal();
    }
    document.addEventListener('click',event=>{const link=event.target.closest('[data-notice-id]');if(!link)return;event.preventDefault();const n=_allNoticesCache.find(x=>Number(x.id)===Number(link.dataset.noticeId));if(n)openNotice(n);});
    // ---------- Cache ----------
    let _allNoticesCache = [];
    let _fetchPromise = null;

    async function fetchNotices(force = false) {
        if (!force && _allNoticesCache.length > 0) return _allNoticesCache;
        if (_fetchPromise) return _fetchPromise;

        _fetchPromise = (async () => {
            try {
                const res = await fetch('/api/live_notices');
                if (!res.ok) throw new Error('HTTP ' + res.status);
                const data = await res.json();
                _allNoticesCache = data.notices || [];
                return _allNoticesCache;
            } finally {
                _fetchPromise = null;
            }
        })();
        return _fetchPromise;
    }

    // ---------- Home page (top 3) ----------
    async function loadHomeNotices() {
        const container = document.getElementById('liveNoticeList');
        if (!container) return;
        try {
            const notices = await fetchNotices();
            if (notices.length === 0) {
                container.innerHTML = `<div class="notice-empty">${
                    getLangSafe() === 'cn' ? '暂无公告。' : 'No notices available.'
                }</div>`;
                return;
            }
            container.innerHTML = notices.slice(0, 3).map(n => renderNotice(n, true)).join('');
        } catch (e) {
            container.innerHTML = `<div class="notice-error">${
                getLangSafe() === 'cn' ? '加载公告失败。' : 'Failed to load notices.'
            }</div>`;
        }
    }

    // ---------- Full page + search ----------
    async function loadFullNotices() {
        const container = document.getElementById('fullNoticeList');
        if (!container) return;

        container.innerHTML = `<div class="loading-text">${
            getLangSafe() === 'cn' ? '正在加载...' : 'Loading notices...'
        }</div>`;

        try {
            await fetchNotices();
            renderFiltered();
        } catch (e) {
            container.innerHTML = `<div class="notice-error">${
                getLangSafe() === 'cn' ? '加载公告出错。' : 'Error loading notices.'
            }</div>`;
        }
    }

    function renderFiltered() {
        const container = document.getElementById('fullNoticeList');
        if (!container) return;

        const search = (document.getElementById('noticeSearch')?.value || '').toLowerCase().trim();
        const lang = getLangSafe();

        let filtered = _allNoticesCache;
        if (search) {
            filtered = filtered.filter(n => {
                const hay = `${n.title || ''} ${n.title_cn || ''} ${n.date || ''} ${n.description || ''} ${n.description_cn || ''}`.toLowerCase();
                return hay.includes(search);
            });
        }

        if (filtered.length === 0) {
            container.innerHTML = `<div class="notice-empty">${
                lang === 'cn' ? '没有找到公告。' : 'No notices found.'
            }</div>`;
            return;
        }
        container.innerHTML = filtered.map(n => renderNotice(n, false)).join('');
    }

    // ---------- Init ----------
    document.addEventListener('DOMContentLoaded', () => {
        loadHomeNotices();
        loadFullNotices();

        const searchEl = document.getElementById('noticeSearch');
        if (searchEl) {
            let t = null;
            searchEl.addEventListener('input', () => {
                clearTimeout(t);
                t = setTimeout(renderFiltered, 200);
            });
        }
    });

    // Re-render when language changes
    window.addEventListener('languageChanged', () => {
        const homeEl = document.getElementById('liveNoticeList');
        if (homeEl) loadHomeNotices();
        const fullEl = document.getElementById('fullNoticeList');
        if (fullEl) renderFiltered();
    });
})();