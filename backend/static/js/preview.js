// Progress-bar hover previews.
//
// Sprite-sheet path (D10): one offline JPEG addressed by CSS background-position.
// Fallback path: per-frame /preview endpoint drawn onto a canvas, with an
// in-memory LRU of decoded frames. initHoverPreview() wires the customProgressBar
// mousemove/leave handlers and returns a `queuePreviewAt(t)` primer (or null when
// the preview DOM is absent) that the player calls once metadata loads.

import { API_URL } from './api.js';
import { clamp, formatTime } from './utils.js';
import { state, spriteMetaCache } from './state.js';
import {
    customPreview,
    customPreviewCanvas,
    customPreviewTime,
    customProgressBar,
    videoPlayer,
} from './dom.js';

let previewToken = 0;

export function initHoverPreview() {
    if (!(customPreview && customPreviewCanvas && customPreviewTime)) return null;

    const ctx = customPreviewCanvas.getContext('2d');
    const customPreviewSprite = document.getElementById('customPreviewSprite');
    const previewCache = new Map();
    let previewAbort = null;

    // --- Sprite-sheet path (D10): one offline JPEG, pure CSS lookup ---
    const ensureSpriteMeta = async (movieId) => {
        if (spriteMetaCache.has(movieId)) return spriteMetaCache.get(movieId);
        try {
            const res = await fetch(`${API_URL}/movies/${movieId}/sprite-meta`);
            if (res.status === 404) {
                spriteMetaCache.set(movieId, null); // no sprite — fallback path
                return null;
            }
            if (!res.ok) return null; // transient error — retry next hover
            const meta = await res.json();
            spriteMetaCache.set(movieId, meta);
            return meta;
        } catch (_) {
            return null;
        }
    };

    const spriteUsable = (meta) =>
        !!(meta && meta.count > 0 && meta.cols > 0 &&
           meta.tile_width > 0 && meta.tile_height > 0 && meta.interval > 0);

    const showSpriteFrame = (movieId, meta, t) => {
        if (!customPreviewSprite) return false;
        const idx = clamp(Math.floor(t / meta.interval), 0, meta.count - 1);
        const col = idx % meta.cols;
        const row = Math.floor(idx / meta.cols);
        const el = customPreviewSprite;
        el.style.width = `${meta.tile_width}px`;
        el.style.height = `${meta.tile_height}px`;
        // Cache-bust (F3): a regenerated sheet bumps generated_at, so the
        // long-cached jpg is re-fetched instead of serving a stale sheet.
        const spriteVer = meta.generated_at ? `?v=${meta.generated_at}` : '';
        el.style.backgroundImage = `url("${API_URL}/movies/${movieId}/sprite${spriteVer}")`;
        el.style.backgroundPosition = `-${col * meta.tile_width}px -${row * meta.tile_height}px`;
        el.style.display = 'block';
        customPreviewCanvas.style.display = 'none';
        return true;
    };

    const showFallbackCanvas = () => {
        if (customPreviewSprite) customPreviewSprite.style.display = 'none';
        customPreviewCanvas.style.display = '';
    };

    const getCacheKey = (movieId, t, w) => `${movieId}:${t.toFixed(1)}:${w}`;
    const setCache = (key, value) => {
        previewCache.set(key, value);
        if (previewCache.size > 200) {
            const firstKey = previewCache.keys().next().value;
            const first = previewCache.get(firstKey);
            if (first && first.url) URL.revokeObjectURL(first.url);
            previewCache.delete(firstKey);
        }
    };

    const drawImageToCanvas = (img) => {
        if (!ctx) return;
        try {
            ctx.drawImage(img, 0, 0, customPreviewCanvas.width, customPreviewCanvas.height);
        } catch (_) {}
    };

    const requestPreviewAt = async (timeSec) => {
        if (!state.currentMovieId) return;
        const dur = videoPlayer.duration || 0;
        if (!dur) return;
        const t = clamp(timeSec, 0, Math.max(0, dur - 0.01));
        const token = ++previewToken;

        const movieId = state.currentMovieId;
        const meta = await ensureSpriteMeta(movieId);
        if (token !== previewToken) return;
        if (spriteUsable(meta) && showSpriteFrame(movieId, meta, t)) return;

        // --- Fallback: per-frame /preview endpoint on the canvas ---
        showFallbackCanvas();
        if (!ctx) return;
        const rounded = Math.round(t * 5) / 5;
        const w = customPreviewCanvas.width;
        const cacheKey = getCacheKey(state.currentMovieId, rounded, w);

        const cached = previewCache.get(cacheKey);
        if (cached && cached.bitmap) {
            drawImageToCanvas(cached.bitmap);
            return;
        }

        if (previewAbort) previewAbort.abort();
        previewAbort = new AbortController();

        const url = `${API_URL}/movies/${state.currentMovieId}/preview?t=${rounded}&w=${w}`;
        try {
            const res = await fetch(url, { signal: previewAbort.signal });
            if (!res.ok) return;
            const blob = await res.blob();
            if (token !== previewToken) return;

            if (typeof createImageBitmap === 'function') {
                const bitmap = await createImageBitmap(blob);
                if (token !== previewToken) return;
                setCache(cacheKey, { bitmap });
                drawImageToCanvas(bitmap);
                return;
            }

            const img = new Image();
            const objectUrl = URL.createObjectURL(blob);
            img.onload = () => {
                URL.revokeObjectURL(objectUrl);
                if (token !== previewToken) return;
                setCache(cacheKey, { bitmap: img });
                drawImageToCanvas(img);
            };
            img.onerror = () => {
                URL.revokeObjectURL(objectUrl);
            };
            img.src = objectUrl;
        } catch (_) {}
    };

    let hoverRaf = 0;
    let lastPreviewTime = -1;
    let previewInFlight = false;
    let queuedPreviewTime = null;
    const queuePreviewAt = (timeSec) => {
        queuedPreviewTime = timeSec;
        if (previewInFlight) return;
        const run = async () => {
            if (queuedPreviewTime == null) return;
            const t = queuedPreviewTime;
            queuedPreviewTime = null;
            previewInFlight = true;
            await requestPreviewAt(t);
            previewInFlight = false;
            if (queuedPreviewTime != null) run();
        };
        run();
    };

    customProgressBar.onmousemove = (e) => {
        const dur = videoPlayer.duration || 0;
        if (!dur) return;
        const rect = customProgressBar.getBoundingClientRect();
        const x = clamp(e.clientX - rect.left, 0, rect.width);
        const pct = rect.width > 0 ? (x / rect.width) : 0;
        const t = pct * dur;

        customPreview.style.display = 'block';
        // Clamp preview tooltip inside bar bounds (tooltip ~176px wide).
        const half = 88;
        const clampedX = clamp(x, half, Math.max(half, rect.width - half));
        customPreview.style.left = `${clampedX}px`;
        customPreviewTime.textContent = formatTime(t);

        if (hoverRaf) cancelAnimationFrame(hoverRaf);
        hoverRaf = requestAnimationFrame(() => {
            if (Math.abs(t - lastPreviewTime) < 0.2) return;
            lastPreviewTime = t;
            queuePreviewAt(t);
        });
    };
    customProgressBar.onmouseleave = () => {
        customPreview.style.display = 'none';
    };

    return queuePreviewAt;
}
