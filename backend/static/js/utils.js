// Pure, dependency-free helpers shared across modules.

export function formatTime(seconds) {
    if (!Number.isFinite(seconds) || seconds < 0) return '0:00';
    const s = Math.floor(seconds);
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${m}:${String(r).padStart(2, '0')}`;
}

export function clamp(v, min, max) {
    return Math.max(min, Math.min(max, v));
}

export function escapeHtml(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// Playability status (T2.5): MovieRead carries web_ready (bool|null),
// processing_state (none|queued|processing|ready|failed) and last_error.
export function getMovieStatus(movie) {
    const state = movie && movie.processing_state ? movie.processing_state : 'none';
    const webReady = movie ? movie.web_ready : null;
    if (state === 'failed') return { key: 'failed', label: '處理失敗' };
    if (state === 'processing') return { key: 'processing', label: '處理中' };
    if (state === 'queued') return { key: 'queued', label: '排隊中' };
    if (webReady === true || state === 'ready') return { key: 'ready', label: '可播' };
    if (webReady === false) return { key: 'blocked', label: '待處理' };
    return { key: 'unknown', label: '未探測' };
}
