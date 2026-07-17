// Per-movie actions from the detail overlay: auto-tag, thumbnail, optimize,
// auto-actress and delete. Auto-tag and auto-actress share the legacy
// singleTaskPollingInterval, so they live together here; optimize/thumbnail use
// the /jobs/active watcher. clearSingleTaskPolling is exported for closeOverlay.

import { API_URL } from './api.js';
import { state } from './state.js';
import { JobPoller } from './jobs.js';
import { openDetail, closeOverlay } from './player.js';
import { fetchMovies } from './movie-list.js';
import { getAutoTagRetryZeroEnabled } from './prefs.js';
import {
    videoPlayer,
    progressFooter,
    progressText,
    progressBarFill,
    progressCount,
    singleAutoTagBtn,
    singleGenThumbBtn,
    singleOptimizeBtn,
    singleAutoActressBtn,
    singleDeleteBtn,
    deleteConfirmModal,
    deleteConfirmBtn,
    deleteCancelBtn,
    deleteConfirmTitle,
    movieTitle,
} from './dom.js';

let singleTaskPollingInterval = null;
let optimizeJobWatch = null;
let thumbnailJobWatch = null;

async function triggerSingleAutoTag() {
    if (!state.currentMovieId) return;
    clearSingleTaskPolling();
    try {
        if (progressFooter) {
            progressFooter.style.display = 'block';
            if (progressBarFill) progressBarFill.style.width = '0%';
            if (progressText) progressText.textContent = 'Starting auto-tag (single)...';
            if (progressCount) progressCount.textContent = '';
        }

        const params = new URLSearchParams({
            retry_zero_rating: getAutoTagRetryZeroEnabled() ? 'true' : 'false',
        });
        const res = await fetch(`${API_URL}/movies/${state.currentMovieId}/auto-tag?${params.toString()}`, { method: 'POST' });
        if (!res.ok) {
            const msg = await res.json().catch(() => ({}));
            throw new Error(msg.detail || 'Failed to start auto-tag');
        }

        singleTaskPollingInterval = setInterval(async () => {
            if (!state.currentMovieId) return;
            try {
                const sres = await fetch(`${API_URL}/movies/${state.currentMovieId}/auto-tag-status`);
                if (!sres.ok) return;
                const status = await sres.json().catch(() => ({}));
                if (status.is_running) {
                    if (progressText) progressText.textContent = status.details || 'Auto-tagging...';
                } else {
                    clearSingleTaskPolling();
                    if (progressFooter) progressFooter.style.display = 'none';
                    openDetail(state.currentMovieId);
                }
            } catch (_) {}
        }, 1200);
    } catch (e) {
        clearSingleTaskPolling();
        if (progressFooter) progressFooter.style.display = 'none';
        alert(e.message || 'Auto tag failed');
    }
}

async function triggerSingleGenerateThumbnail() {
    if (!state.currentMovieId) return;
    clearSingleTaskPolling();
    try {
        if (progressFooter) {
            progressFooter.style.display = 'block';
            if (progressBarFill) progressBarFill.style.width = '0%';
            if (progressText) progressText.textContent = 'Generating thumbnail (single)...';
            if (progressCount) progressCount.textContent = '';
        }

        const res = await fetch(`${API_URL}/movies/${state.currentMovieId}/generate-thumbnail?force=true`, { method: 'POST' });
        if (!res.ok) {
            const msg = await res.json().catch(() => ({}));
            throw new Error(msg.detail || 'Failed to start thumbnail generation');
        }

        const movieId = state.currentMovieId;
        const watcher = (jobs) => {
            const job = jobs.find(j => j.type === 'thumbnail' && j.movie_id === movieId);
            if (job) {
                if (progressText) progressText.textContent = job.detail || 'Generating thumbnail...';
                return;
            }
            JobPoller.unsubscribe(watcher);
            if (thumbnailJobWatch === watcher) thumbnailJobWatch = null;
            if (progressFooter) progressFooter.style.display = 'none';
            fetchMovies(true);
        };
        thumbnailJobWatch = watcher;
        JobPoller.subscribe(watcher);
    } catch (e) {
        clearSingleTaskPolling();
        if (progressFooter) progressFooter.style.display = 'none';
        alert(e.message || 'Thumbnail generation failed');
    }
}

function startOptimizePolling() {
    clearOptimizePolling();
    if (progressFooter) {
        progressFooter.style.display = 'block';
        if (progressBarFill) progressBarFill.style.width = '0%';
        if (progressText) progressText.textContent = 'Optimize: Starting...';
        if (progressCount) progressCount.textContent = '';
    }
    const movieId = state.currentMovieId;
    const watcher = async (jobs) => {
        const job = jobs.find(j => j.type === 'optimize' && j.movie_id === movieId);
        if (job) {
            if (progressText) {
                const detail = job.detail || (job.state === 'queued' ? 'Queued...' : 'Working...');
                progressText.textContent = `Optimize: ${detail}`;
            }
            return;
        }
        // Job left the active list — fetch the final verdict once.
        JobPoller.unsubscribe(watcher);
        if (optimizeJobWatch === watcher) optimizeJobWatch = null;
        if (progressFooter) progressFooter.style.display = 'none';
        fetchMovies(true); // refresh status badges
        try {
            const sres = await fetch(`${API_URL}/movies/${movieId}/optimize-status`);
            const status = sres.ok ? await sres.json().catch(() => ({})) : {};
            if (status && status.ok) {
                openDetail(movieId);
            } else if (status && status.details && status.details !== 'Idle') {
                alert(status.details);
            }
        } catch (_) {}
    };
    optimizeJobWatch = watcher;
    JobPoller.subscribe(watcher);
}

async function triggerSingleOptimize() {
    if (!state.currentMovieId) return;
    clearOptimizePolling();
    try {
        if (videoPlayer) {
            videoPlayer.pause();
            videoPlayer.src = '';
            videoPlayer.load();
        }
        if (progressFooter) {
            progressFooter.style.display = 'block';
            if (progressBarFill) progressBarFill.style.width = '0%';
            if (progressText) progressText.textContent = 'Optimize: Starting...';
            if (progressCount) progressCount.textContent = '';
        }
        const res = await fetch(`${API_URL}/movies/${state.currentMovieId}/optimize`, { method: 'POST' });
        if (!res.ok) {
            const msg = await res.json().catch(() => ({}));
            throw new Error(msg.detail || 'Failed to start optimize');
        }
        // Subscribe only after the job exists so the watcher never sees a
        // pre-enqueue empty list and finishes prematurely.
        startOptimizePolling();
    } catch (e) {
        clearOptimizePolling();
        if (progressFooter) progressFooter.style.display = 'none';
        alert(e.message || 'Optimize failed');
    }
}

function openDeleteConfirm() {
    if (!deleteConfirmModal) return;
    if (deleteConfirmTitle && movieTitle) {
        deleteConfirmTitle.textContent = `Delete "${movieTitle.textContent}"?`;
    }
    deleteConfirmModal.classList.add('active');
}

function closeDeleteConfirm() {
    if (!deleteConfirmModal) return;
    deleteConfirmModal.classList.remove('active');
}

async function confirmSingleDelete() {
    if (!state.currentMovieId) return;
    if (deleteConfirmBtn) {
        deleteConfirmBtn.disabled = true;
        deleteConfirmBtn.textContent = 'Deleting...';
    }
    try {
        if (videoPlayer) {
            videoPlayer.pause();
            videoPlayer.src = '';
            videoPlayer.load();
        }
        await new Promise(resolve => setTimeout(resolve, 150));
        const res = await fetch(`${API_URL}/movies/${state.currentMovieId}?delete_file=true`, {
            method: 'DELETE'
        });
        if (!res.ok) {
            const msg = await res.json().catch(() => ({}));
            throw new Error(msg.detail || 'Failed to delete movie');
        }
        closeDeleteConfirm();
        closeOverlay();
        fetchMovies(true);
    } catch (e) {
        alert(e.message || 'Failed to delete movie');
    } finally {
        if (deleteConfirmBtn) {
            deleteConfirmBtn.disabled = false;
            deleteConfirmBtn.textContent = 'Delete';
        }
    }
}

async function triggerSingleAutoActress() {
    if (!state.currentMovieId) return;
    clearSingleTaskPolling();
    try {
        if (progressFooter) {
            progressFooter.style.display = 'block';
            if (progressBarFill) progressBarFill.style.width = '0%';
            if (progressText) progressText.textContent = 'Auto filling actress...';
            if (progressCount) progressCount.textContent = '';
        }
        const res = await fetch(`${API_URL}/movies/${state.currentMovieId}/auto-actress?use_web=true`, { method: 'POST' });
        if (!res.ok) {
            const msg = await res.json().catch(() => ({}));
            throw new Error(msg.detail || 'Failed to start auto actress');
        }
        singleTaskPollingInterval = setInterval(async () => {
            if (!state.currentMovieId) return;
            try {
                const sres = await fetch(`${API_URL}/movies/${state.currentMovieId}/auto-actress-status`);
                if (!sres.ok) return;
                const status = await sres.json().catch(() => ({}));
                if (status.is_running) {
                    if (progressText) progressText.textContent = status.details || 'Auto filling actress...';
                } else {
                    clearSingleTaskPolling();
                    if (progressFooter) progressFooter.style.display = 'none';
                    openDetail(state.currentMovieId);
                    fetchMovies(true);
                }
            } catch (_) {}
        }, 1200);
    } catch (e) {
        clearSingleTaskPolling();
        if (progressFooter) progressFooter.style.display = 'none';
        alert(e.message || 'Auto actress failed');
    }
}

function clearOptimizePolling() {
    if (optimizeJobWatch) {
        JobPoller.unsubscribe(optimizeJobWatch);
        optimizeJobWatch = null;
    }
}

export function clearSingleTaskPolling() {
    if (singleTaskPollingInterval) {
        clearInterval(singleTaskPollingInterval);
        singleTaskPollingInterval = null;
    }
    if (thumbnailJobWatch) {
        JobPoller.unsubscribe(thumbnailJobWatch);
        thumbnailJobWatch = null;
    }
}

export function initSingleActions() {
    if (singleAutoTagBtn) singleAutoTagBtn.addEventListener('click', triggerSingleAutoTag);
    if (singleGenThumbBtn) singleGenThumbBtn.addEventListener('click', triggerSingleGenerateThumbnail);
    if (singleOptimizeBtn) singleOptimizeBtn.addEventListener('click', triggerSingleOptimize);
    if (singleAutoActressBtn) singleAutoActressBtn.addEventListener('click', triggerSingleAutoActress);
    if (singleDeleteBtn) singleDeleteBtn.addEventListener('click', openDeleteConfirm);
    if (deleteConfirmBtn) deleteConfirmBtn.addEventListener('click', confirmSingleDelete);
    if (deleteCancelBtn) deleteCancelBtn.addEventListener('click', closeDeleteConfirm);
    if (deleteConfirmModal) {
        deleteConfirmModal.addEventListener('click', (e) => {
            if (e.target === deleteConfirmModal) closeDeleteConfirm();
        });
    }
}
