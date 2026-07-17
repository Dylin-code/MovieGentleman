// Detail overlay: openDetail/closeOverlay, the custom progress bar (scrub +
// buffered), the feel rating quick-edit and keyboard seeking. The hover preview
// is delegated to preview.js; the playability gating panel to playability.js.

import { API_URL } from './api.js';
import { clamp, formatTime } from './utils.js';
import { state, spriteMetaCache } from './state.js';
import { initHoverPreview } from './preview.js';
import {
    clearPlayerStatusWatch,
    hidePlayerStatusPanel,
    showPlayerStatusPanel,
} from './playability.js';
import { clearSingleTaskPolling } from './single-actions.js';
import { fetchMovies } from './movie-list.js';
import {
    videoPlayer,
    overlay,
    closeBtn,
    customProgress,
    customProgressBar,
    customProgressBuffered,
    customProgressPlayed,
    customProgressHandle,
    customTimeCurrent,
    customTimeDuration,
    customPreview,
    movieTitle,
    movieDesignation,
    movieGirl,
    movieFeel,
    moviePath,
    actressInput,
    editActressRow,
    tagCloud,
    editTagsArea,
    editTagsBtn,
    feelSlider,
    saveFeelBtn,
} from './dom.js';

let isScrubbing = false;

// Detail view
export async function openDetail(id) {
    state.currentMovieId = id;
    // A sprite may have been generated since the last visit — re-check once
    // per detail open instead of pinning the first 404 for the whole session.
    spriteMetaCache.delete(id);
    clearPlayerStatusWatch();
    hidePlayerStatusPanel();
    if (videoPlayer) {
        videoPlayer.pause();
        videoPlayer.src = '';
        videoPlayer.load();
    }
    if (editActressRow) editActressRow.style.display = 'none';
    if (overlay) overlay.classList.add('active');

    try {
        const res = await fetch(`${API_URL}/movies/${id}`);
        const movie = await res.json();

        if (movieTitle) movieTitle.textContent = movie.filename;
        if (movieDesignation) movieDesignation.textContent = movie.designation;
        const actressName = movie.girl_name ? String(movie.girl_name).trim() : '';
        if (movieGirl) {
            movieGirl.textContent = actressName || 'Unknown Actress';
            if (actressName) {
                movieGirl.classList.add('actress-link');
                movieGirl.dataset.actress = encodeURIComponent(actressName);
            } else {
                movieGirl.classList.remove('actress-link');
                movieGirl.removeAttribute('data-actress');
            }
        }
        if (actressInput) actressInput.value = actressName;
        if (movieFeel) movieFeel.textContent = movie.feel ?? '—';
        if (moviePath) moviePath.textContent = movie.path;
        if (feelSlider) feelSlider.value = movie.feel ?? 0;
        if (movieFeel && feelSlider) movieFeel.textContent = feelSlider.value;

        if (tagCloud) {
            tagCloud.innerHTML = '';
            if (movie.tags && movie.tags.length) {
                movie.tags.forEach(tag => {
                    const tagEl = document.createElement('span');
                    tagEl.className = 'tag';
                    tagEl.textContent = tag.name;
                    tagCloud.appendChild(tagEl);
                });
            } else {
                tagCloud.innerHTML = '<span style="color: #666; font-size: 0.8rem">No Tags</span>';
            }
        }

        state.originalTagIds = new Set();
        state.editingTagIds = new Set();
        if (movie.tags && Array.isArray(movie.tags)) {
            movie.tags.forEach(t => {
                const idVal = typeof t === 'object' ? t.id : t;
                if (idVal) {
                    state.originalTagIds.add(idVal);
                    state.editingTagIds.add(idVal);
                }
            });
        }
        if (editTagsArea && tagCloud) {
            editTagsArea.style.display = 'none';
            tagCloud.style.display = 'flex';
            if (editTagsBtn) {
                editTagsBtn.innerHTML =
                    '<i data-lucide="edit-2" style="width: 14px; height: 14px; margin-right: 4px;"></i> Edit';
            }
        }

        // web_ready === false → gated (status panel); true or null → play.
        const playable = movie.web_ready !== false;
        if (playable) {
            hidePlayerStatusPanel();
            if (videoPlayer) {
                videoPlayer.src = `${API_URL}/movies/${id}/stream`;
                videoPlayer.load();
                bindCustomProgressToVideo();
            }
        } else {
            showPlayerStatusPanel(movie);
        }
        if (window.lucide) lucide.createIcons();
    } catch (e) {
        console.error('Error fetching details:', e);
    }
}

function getBarPercentFromEvent(e) {
    if (!customProgressBar) return 0;
    const rect = customProgressBar.getBoundingClientRect();
    const x = clamp(e.clientX - rect.left, 0, rect.width);
    return rect.width > 0 ? (x / rect.width) : 0;
}

function bindCustomProgressToVideo() {
    if (!videoPlayer || !customProgressBar) return;

    const updateTimeRow = () => {
        const cur = videoPlayer.currentTime || 0;
        const dur = videoPlayer.duration || 0;
        if (customTimeCurrent) customTimeCurrent.textContent = formatTime(cur);
        if (customTimeDuration) customTimeDuration.textContent = formatTime(dur);
    };

    const updatePlayed = () => {
        const cur = videoPlayer.currentTime || 0;
        const dur = videoPlayer.duration || 0;
        const pct = dur > 0 ? (cur / dur) * 100 : 0;
        if (customProgressPlayed) customProgressPlayed.style.width = `${pct}%`;
        if (customProgressHandle) customProgressHandle.style.left = `${pct}%`;
        updateTimeRow();
    };

    const updateBuffered = () => {
        const dur = videoPlayer.duration || 0;
        if (!dur || !videoPlayer.buffered || videoPlayer.buffered.length === 0) {
            if (customProgressBuffered) customProgressBuffered.style.width = '0%';
            return;
        }
        let end = 0;
        for (let i = 0; i < videoPlayer.buffered.length; i++) {
            end = Math.max(end, videoPlayer.buffered.end(i));
        }
        const pct = (end / dur) * 100;
        if (customProgressBuffered) customProgressBuffered.style.width = `${clamp(pct, 0, 100)}%`;
    };

    const seekToPercent = (pct) => {
        const dur = videoPlayer.duration || 0;
        if (!dur) return;
        videoPlayer.currentTime = clamp(pct, 0, 1) * dur;
    };

    let primePreviewAt = null;
    videoPlayer.onloadedmetadata = () => {
        if (customProgress) customProgress.style.display = 'block';
        updateTimeRow();
        updatePlayed();
        updateBuffered();
        if (primePreviewAt) {
            const dur = videoPlayer.duration || 0;
            const t = dur ? Math.min(0.1, Math.max(0, dur - 0.1)) : 0;
            primePreviewAt(t);
        }
    };
    videoPlayer.ontimeupdate = () => {
        if (!isScrubbing) updatePlayed();
    };
    videoPlayer.onprogress = updateBuffered;

    customProgressBar.onpointerdown = (e) => {
        isScrubbing = true;
        try { customProgressBar.setPointerCapture(e.pointerId); } catch (_) {}
        const pct = getBarPercentFromEvent(e);
        if (customProgressPlayed) customProgressPlayed.style.width = `${pct * 100}%`;
        if (customProgressHandle) customProgressHandle.style.left = `${pct * 100}%`;
        seekToPercent(pct);
    };
    customProgressBar.onpointermove = (e) => {
        const pct = getBarPercentFromEvent(e);
        if (isScrubbing) {
            if (customProgressPlayed) customProgressPlayed.style.width = `${pct * 100}%`;
            if (customProgressHandle) customProgressHandle.style.left = `${pct * 100}%`;
            seekToPercent(pct);
        }
    };
    const stopScrub = () => {
        isScrubbing = false;
    };
    customProgressBar.onpointerup = stopScrub;
    customProgressBar.onpointercancel = stopScrub;

    // Hover preview (sprite sheet + /preview fallback) lives in preview.js.
    primePreviewAt = initHoverPreview();

    updateTimeRow();
    updatePlayed();
    updateBuffered();
}

export function closeOverlay() {
    if (overlay) overlay.classList.remove('active');
    clearSingleTaskPolling();
    clearPlayerStatusWatch();
    hidePlayerStatusPanel();
    if (editActressRow) editActressRow.style.display = 'none';
    if (customPreview) customPreview.style.display = 'none';
    if (videoPlayer) {
        videoPlayer.pause();
        videoPlayer.src = '';
        videoPlayer.load();
    }
}

async function saveRating() {
    if (!state.currentMovieId) return;
    const value = parseInt(feelSlider?.value ?? '0', 10);
    if (Number.isNaN(value)) return;
    saveFeelBtn.disabled = true;
    saveFeelBtn.textContent = 'Saving...';
    try {
        const res = await fetch(`${API_URL}/movies/${state.currentMovieId}/rating`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ feel: value })
        });
        if (!res.ok) {
            const msg = await res.json().catch(() => ({}));
            alert(msg.detail || 'Failed to save rating');
            return;
        }
        const movie = await res.json();
        if (movieFeel) movieFeel.textContent = movie.feel ?? value;
        if (feelSlider) feelSlider.value = movie.feel ?? value;
        // refresh list to reflect new sort if user on rating sorting
        fetchMovies(true);
    } catch (e) {
        console.error('Failed to save rating', e);
        alert('Failed to save rating');
    } finally {
        saveFeelBtn.disabled = false;
        saveFeelBtn.textContent = 'Save';
    }
}

export function initPlayer() {
    if (videoPlayer) {
        videoPlayer.preload = 'auto';
    }

    // Rating controls
    if (feelSlider && movieFeel) {
        feelSlider.addEventListener('input', () => {
            movieFeel.textContent = feelSlider.value;
        });
    }
    if (saveFeelBtn) {
        saveFeelBtn.addEventListener('click', saveRating);
    }

    if (closeBtn) closeBtn.onclick = closeOverlay;
    if (overlay) {
        overlay.onclick = e => {
            if (e.target === overlay) closeOverlay();
        };
    }

    // Keyboard shortcuts (overlay): ArrowLeft/ArrowRight seek +/- 10 seconds.
    document.addEventListener('keydown', (e) => {
        if (!overlay || !overlay.classList.contains('active')) return;
        const active = document.activeElement;
        const isTyping = active && (active.tagName === 'INPUT' || active.tagName === 'TEXTAREA' || active.isContentEditable);
        if (isTyping) return;
        if (!videoPlayer) return;
        if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
            e.preventDefault();
            const delta = e.key === 'ArrowLeft' ? -10 : 10;
            const dur = videoPlayer.duration || 0;
            const next = (videoPlayer.currentTime || 0) + delta;
            videoPlayer.currentTime = dur ? clamp(next, 0, dur) : Math.max(0, next);
        }
    });
}
