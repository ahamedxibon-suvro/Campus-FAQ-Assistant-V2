// ============================================================
// CHAT-DEMO.JS — Full chat logic
// Send, File upload, Voice I/O, Sessions, Retry
// ============================================================

let currentSessionId = null;
let isListening = false;
let selectedFile = null;
let selectedFileType = null;
let lastUserMessage = "";
let lastFileContext = null;


// ============ TOAST HELPER ============
function showToast(msg, type = 'success') {
    const t = document.createElement('div');
    t.className = `toast ${type}`;
    t.textContent = msg;
    document.body.appendChild(t);
    requestAnimationFrame(() => t.classList.add('show'));
    setTimeout(() => {
        t.classList.remove('show');
        setTimeout(() => t.remove(), 300);
    }, 2200);
}

// ============ FILE UPLOAD ============
window.handleFileSelect = function (event, type) {
    const file = event.target.files[0];
    if (!file) return;
    selectedFile = file;
    selectedFileType = type;
    const preview = document.getElementById('filePreview');
    const fileName = document.getElementById('fileName');
    if (preview && fileName) {
        fileName.innerText = `📄 ${file.name}`;
        preview.style.display = 'flex';
    }
};

window.removeFile = function () {
    selectedFile = null;
    selectedFileType = null;
    const preview = document.getElementById('filePreview');
    if (preview) preview.style.display = 'none';
    const pdf = document.getElementById('pdfInput');
    const img = document.getElementById('imageInput');
    if (pdf) pdf.value = '';
    if (img) img.value = '';
};

// ============ SETTINGS MODAL ============
window.openSettings = function () {
    const m = document.getElementById('settingsModal');
    if (m) m.style.display = 'flex';
};
window.closeSettings = function () {
    const m = document.getElementById('settingsModal');
    if (m) m.style.display = 'none';
};

// ============ MAIN ============
window.onload = function () {
    const chatLog = document.getElementById('chatLog');
    const input = document.getElementById('chatInput');
    const sendBtn = document.getElementById('sendBtn');
    const micBtn = document.getElementById('micBtn');
    const welcome = document.getElementById('welcomeMsg');

    if (!chatLog || !input || !sendBtn) return;

    // ---------- Append message ----------
    function appendMessage(text, type, isRetryable = false) {
        if (welcome) welcome.style.display = 'none';
        const div = document.createElement('div');
        div.className = `msg ${type}`;

        const contentDiv = document.createElement('div');
        contentDiv.style.whiteSpace = 'pre-wrap';
        const sections = type==='bot' ? String(text).replace(/\*/g,'').split(/\n\n(?:Related questions|相关问题)\n(?=• )/) : [String(text)];
        for (const part of sections[0].split(/(https:\/\/[a-zA-Z0-9.-]+\.whit\.edu\.cn[^\s]*)/g)) {
            if (/^https:\/\/[a-zA-Z0-9.-]+\.whit\.edu\.cn(?:\/|$)/.test(part)) {
                const link = document.createElement('a');
                link.href = part;
                link.textContent = part;
                link.target = '_blank';
                link.rel = 'noopener noreferrer';
                contentDiv.append(link);
            } else {
                contentDiv.append(document.createTextNode(part));
            }
        }
        div.appendChild(contentDiv);

        if (type === 'bot') {
            const safeId = 'msg_' + Date.now() + Math.floor(Math.random() * 1000);
            contentDiv.id = safeId;

            if(sections[1]){
                const suggestions=document.createElement('div');
                suggestions.className='follow-ups';
                const title=document.createElement('strong');
                title.textContent=sections[1].match(/[\u4e00-\u9fff]/)?'相关问题':'Related questions';
                suggestions.append(title);
                for(const line of sections[1].split('\n')){
                    const question=line.replace(/^• /,'');
                    const button=document.createElement('button');
                    button.type='button';button.textContent=question;
                    button.onclick=()=>window.sendQuickMessage(question);
                    suggestions.append(button);
                }
                div.append(suggestions);
            }
            const actions = document.createElement('div');
            actions.className = 'chat-actions';

            const lang = window.getLang ? window.getLang() : 'en';
            const copyLabel = lang === 'cn' ? '📋 复制' : '📋 Copy';
            const listenLabel = lang === 'cn' ? '🔊 朗读' : '🔊 Listen';
            const retryLabel = lang === 'cn' ? '🔄 重试' : '🔄 Retry';

            actions.innerHTML = `
                <button class="chat-action-btn" onclick="copyMessage('${safeId}')">${copyLabel}</button>
                <button class="chat-action-btn" id="btn_${safeId}" onclick="toggleVoice('${safeId}', this)" data-listening="0">${listenLabel}</button>
                ${isRetryable ? `<button class="chat-action-btn retry-btn" onclick="retryLastMessage()">${retryLabel}</button>` : ''}
            `;
            div.appendChild(actions);

            if (window.applyLang) window.applyLang();
        }
        chatLog.appendChild(div);
        chatLog.scrollTop = chatLog.scrollHeight;
    }

    function appendTyping() {
        if (welcome) welcome.style.display = 'none';
        const div = document.createElement('div');
        div.className = 'msg bot typing';
        div.innerHTML = '<i></i><i></i><i></i>';
        chatLog.appendChild(div);
        chatLog.scrollTop = chatLog.scrollHeight;
        return div;
    }

    // ---------- Send message ----------
    async function sendMessage(textOverride = null, isVoiceInput = false) {
        const text = (textOverride || input.value).trim();

        // File branch
        if (selectedFile) {
            const fileToProcess = selectedFile;
            const type = selectedFileType;
            const userPrompt = text;
            removeFile();
            input.value = '';
            appendMessage(
                `📄 ${type === 'pdf' ? 'Document' : 'Image'}: ${fileToProcess.name}`,
                'user'
            );
            const typing = appendTyping();

            const formData = new FormData();
            formData.append('file', fileToProcess);

            try {
                const endpoint = type === 'pdf' ? '/api/read_pdf' : '/api/read_image';
                const res = await fetch(endpoint, { method: 'POST', body: formData });
                const data = await res.json();
                typing.remove();

                if (data.error) {
                    appendMessage(`❌ ${data.error}`, 'bot', true);
                    return;
                }

                if (!data.text || !data.text.trim()) {
                    appendMessage(getLang() === 'cn' ? '未找到可读文本。' : 'No readable text found.', 'bot');
                    return;
                }
                if (chatLog.dataset.aiEnabled === '0') {
                    appendMessage(data.text, 'bot');
                    return;
                }
                lastFileContext = { name: fileToProcess.name, text: data.text, type };

                const prompt = userPrompt
                    ? `User's instruction: "${userPrompt}".\n\nDocument text:\n${data.text}\n\nFulfill the instruction in the language used.`
                    : `Document text:\n${data.text}\n\nPlease summarize in English.`;
                await sendMessageToAI(prompt, false, true, userPrompt);
            } catch (e) {
                typing.remove();
                appendMessage(`❌ ${e.message}`, 'bot', true);
            }
            return;
        }

        if (!text) return;
        await sendMessageToAI(text, isVoiceInput, false);
    }

    async function sendMessageToAI(text, isVoiceInput = false, isFileUpload = false, userPrompt = "") {
        if (welcome) welcome.style.display = 'none';
        if (!isFileUpload) {
            appendMessage(text, 'user');
            lastUserMessage = text;
        } else if (userPrompt) {
            appendMessage(userPrompt, 'user');
            lastUserMessage = userPrompt;
        }

        input.value = '';
        sendBtn.disabled = true;

        const lang = window.getLang ? window.getLang() : 'en';
        sendBtn.innerHTML = lang === 'cn' ? '⏳ 发送中...' : '⏳ Sending...';

        const typing = appendTyping();

        try {
            const res = await fetch('/api/chat', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ message: text, session_id: currentSessionId })
            });
            const data = await res.json();
            typing.remove();

            if (!res.ok) {
                appendMessage(data.reply || '⚠️ Server error.', 'bot', true);
                return;
            }

            if (!currentSessionId && data.session_id) {
                currentSessionId = data.session_id;
                loadHistory();
            }

            appendMessage(data.reply, 'bot');
            const status=chatLog.closest('.glass-panel')?.querySelector('[data-ai-status]') || document.querySelector('[data-ai-status]');
            if(status && typeof data.ai_used==='boolean'){
                status.dataset.en=data.ai_used?'DeepSeek AI':data.ai_status==='unavailable'?'AI unavailable':'Campus FAQs';status.dataset.cn=data.ai_used?'DeepSeek AI':data.ai_status==='unavailable'?'AI 暂不可用':'校园问答库';status.textContent=window.getLang()==='cn'?status.dataset.cn:status.dataset.en;
            }
            if (isVoiceInput) playVoiceFromText(data.reply);
        } catch (error) {
            typing.remove();
            appendMessage('⚠️ Server error. Click retry to try again.', 'bot', true);
        } finally {
            sendBtn.disabled = false;
            const l = window.getLang ? window.getLang() : 'en';
            sendBtn.innerHTML = `<span>✈️</span> <span>${l === 'cn' ? '发送' : 'Send'}</span>`;
            input.focus();
        }
    }

    // ---------- Retry ----------
    window.retryLastMessage = function () {
        if (lastFileContext) {
            const prompt = lastUserMessage
                ? `User's instruction: "${lastUserMessage}".\n\nDocument text:\n${lastFileContext.text}`
                : `Document text:\n${lastFileContext.text}\n\nPlease summarize in English.`;
            sendMessageToAI(prompt, false, true, lastUserMessage || "");
        } else if (lastUserMessage) {
            sendMessageToAI(lastUserMessage, false, false);
        }
    };

    // ---------- Quick message ----------
    window.sendQuickMessage = function (text) {
        sendMessage(text);
    };

    // ---------- New chat ----------
    window.newChat = function () {
        currentSessionId = null;
        chatLog.replaceChildren(welcome);
        if (welcome) welcome.style.display = 'block';
        input.focus();
    };

    // ---------- History ----------
    window.loadHistory = async function () {
        try {
            const res = await fetch('/api/sessions');
            const data = await res.json();
            const historyContainer = document.getElementById('historyList');
            const allHistoryContainer = document.getElementById('allHistoryList');
            const lang = window.getLang ? window.getLang() : 'en';

            if (data.sessions && data.sessions.length > 0) {
                const recent = data.sessions.slice(0, 5);
                const html = recent.map(s => `
                    <div class="history-item">
                        <div class="history-item-title" onclick="openSession(${s.id})" style="display:flex;gap:6px;flex:1;cursor:pointer;">
                            <span>${s.is_pinned ? '📌' : '💬'}</span>
                            <span>${escapeHtml(s.title)}</span>
                        </div>
                        <button class="history-item-delete" onclick="event.stopPropagation();deleteSession(${s.id})" title="Delete">✖</button>
                    </div>
                `).join('');
                if (historyContainer) historyContainer.innerHTML = html;
                if (allHistoryContainer) {
                    allHistoryContainer.innerHTML = data.sessions.map(s => `
                        <div class="history-item">
                            <div class="history-item-title" onclick="openSession(${s.id});closeHistoryModal();" style="display:flex;gap:6px;flex:1;cursor:pointer;">
                                <span>${s.is_pinned ? '📌' : '💬'}</span>
                                <span>${escapeHtml(s.title)}</span>
                            </div>
                            <button class="history-item-delete" onclick="event.stopPropagation();deleteSession(${s.id})" title="Delete">✖</button>
                        </div>
                    `).join('');
                }
            } else {
                const empty = `<div style="font-size:0.8rem;color:var(--text-dim);padding:8px;">${lang === 'cn' ? '暂无历史' : 'No history yet.'}</div>`;
                if (historyContainer) historyContainer.innerHTML = empty;
                if (allHistoryContainer) allHistoryContainer.innerHTML = empty;
            }
        } catch (e) { console.error(e); }
    };

    window.deleteSession = async function (sid) {
        const lang = window.getLang ? window.getLang() : 'en';
        if (!confirm(lang === 'cn' ? '删除此聊天记录？' : 'Delete this chat history?')) return;
        try {
            const res = await fetch(`/api/session/delete/${sid}`, { method: 'DELETE' });
            if (res.ok) {
                if (currentSessionId === sid) window.newChat();
                loadHistory();
                showToast(lang === 'cn' ? '已删除' : 'Deleted');
            } else {
                showToast(lang === 'cn' ? '删除失败' : 'Delete failed', 'error');
            }
        } catch (e) {
            showToast(lang === 'cn' ? '错误' : 'Error', 'error');
        }
    };

    window.openSession = async function (sid) {
        currentSessionId = sid;
        chatLog.replaceChildren(welcome);
        if (welcome) welcome.style.display = 'none';
        try {
            const res = await fetch(`/api/session/${sid}`);
            const data = await res.json();
            if (data.messages) {
                data.messages.forEach(m =>
                    appendMessage(m.content, m.role === 'user' ? 'user' : 'bot')
                );
            }
        } catch (e) { console.error(e); }
    };

    window.openHistoryModal = function () {
        loadHistory();
        const m = document.getElementById('historyModal');
        if (m) m.style.display = 'flex';
    };
    window.closeHistoryModal = function () {
        const m = document.getElementById('historyModal');
        if (m) m.style.display = 'none';
    };

    // ---------- Event listeners ----------
    sendBtn.addEventListener('click', e => {
        e.preventDefault();
        stopAllVoices();
        sendMessage();
    });
    input.addEventListener('keydown', e => {
        if (e.key === 'Enter') {
            e.preventDefault();
            stopAllVoices();
            sendMessage();
        }
    });

    // ---------- Voice input (mic) ----------
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (SpeechRecognition && micBtn) {
        const rec = new SpeechRecognition();
        rec.continuous = false;
        rec.interimResults = false;

        micBtn.addEventListener('click', e => {
            e.preventDefault();
            stopAllVoices();
            if (isListening) rec.stop();
            else {
                const isCN = document.getElementById('langCN')?.classList.contains('active');
                rec.lang = isCN ? 'zh-CN' : 'en-US';
                try { rec.start(); } catch (err) {}
            }
        });

        rec.onstart = () => {
            isListening = true;
            micBtn.classList.add('mic-listening');
            micBtn.innerHTML = '🛑';
        };
        rec.onend = () => {
            isListening = false;
            micBtn.classList.remove('mic-listening');
            micBtn.innerHTML = '🎤';
        };
        rec.onresult = e => {
            const t = e.results[0][0].transcript;
            input.value = t;
            sendMessage(t, true);
        };
        rec.onerror = () => {
            isListening = false;
            micBtn.classList.remove('mic-listening');
            micBtn.innerHTML = '🎤';
        };
    }

    // ---------- Init ----------
    loadHistory();

    // Re-render labels on language change
    window.addEventListener('languageChanged', () => {
        const sendLbl = sendBtn.querySelector('span:last-child');
        if (sendLbl && !sendBtn.disabled) {
            const l = window.getLang();
            sendBtn.innerHTML = `<span>✈️</span> <span>${l === 'cn' ? '发送' : 'Send'}</span>`;
        }
    });
};

// ============ UTILITIES ============
function escapeHtml(str) {
    const d = document.createElement('div');
    d.textContent = str == null ? '' : String(str);
    return d.innerHTML;
}

function removeEmojis(text) {
    return text.replace(
        /[\u{1F600}-\u{1F64F}\u{1F300}-\u{1F5FF}\u{1F680}-\u{1F6FF}\u{1F700}-\u{1F77F}\u{1F780}-\u{1F7FF}\u{1F800}-\u{1F8FF}\u{1F900}-\u{1F9FF}\u{1FA00}-\u{1FA6F}\u{1FA70}-\u{1FAFF}\u{2600}-\u{26FF}\u{2700}-\u{27BF}]/gu,
        ''
    );
}

// ============ VOICE OUTPUT ============
window.stopAllVoices = function () {
    if ('speechSynthesis' in window) window.speechSynthesis.cancel();
    document.querySelectorAll('button[id^="btn_"]').forEach(b => {
        b.dataset.listening = '0';
        const l = window.getLang ? window.getLang() : 'en';
        b.innerHTML = l === 'cn' ? '🔊 朗读' : '🔊 Listen';
    });
};

window.copyMessage = function (id) {
    const el = document.getElementById(id);
    if (!el) return;
    navigator.clipboard.writeText(el.innerText).then(() => {
        const l = window.getLang ? window.getLang() : 'en';
        showToast(l === 'cn' ? '已复制' : 'Copied!');
    }).catch(() => {
        showToast('Copy failed', 'error');
    });
};

window.toggleVoice = function (id, btn) {
    if (btn.dataset.listening === '1') {
        window.speechSynthesis.cancel();
        btn.dataset.listening = '0';
        const l = window.getLang ? window.getLang() : 'en';
        btn.innerHTML = l === 'cn' ? '🔊 朗读' : '🔊 Listen';
        return;
    }
    stopAllVoices();

    const el = document.getElementById(id);
    if (!el) return;
    const text = removeEmojis(el.innerText).trim();
    if (!text) return;

    const u = new SpeechSynthesisUtterance(text);
    u.lang = /[\u4e00-\u9fff]/.test(text) ? 'zh-CN' : 'en-US';
    btn.dataset.listening = '1';
    btn.innerHTML = '⏹ Stop';

    u.onend = u.onerror = () => {
        btn.dataset.listening = '0';
        const l = window.getLang ? window.getLang() : 'en';
        btn.innerHTML = l === 'cn' ? '🔊 朗读' : '🔊 Listen';
    };
    window.speechSynthesis.speak(u);
};

window.playVoiceFromText = function (text) {
    if (!('speechSynthesis' in window)) return;
    stopAllVoices();
    const clean = removeEmojis(text).split(/\n\s*(?:Source:|来源：)/)[0];
    const u = new SpeechSynthesisUtterance(clean);
    u.lang = /[\u4e00-\u9fff]/.test(clean) ? 'zh-CN' : 'en-US';
    window.speechSynthesis.speak(u);
};