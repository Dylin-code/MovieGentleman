// Job-queue polling infrastructure and the shared progress footer.
//
// A single 1s loop over GET /jobs/active (JobPoller) fans the active-job list
// out to subscribed watchers; the batch/import pollers below are watchers that
// track their own subset and drive the bottom progress bar. Auto-tag /
// auto-actress keep their own legacy status polling (they are not jobs).

import { API_URL } from './api.js';
import { fetchMovies } from './movie-list.js';
import {
    progressFooter,
    progressText,
    progressBarFill,
    progressCount,
    progressStopBtn,
} from './dom.js';

// ------------------------------------------------------------------
// Unified job polling (T1.7): a single 1s loop over GET /jobs/active.
// Watchers receive the full active-job list each tick and unsubscribe
// themselves when the jobs they track disappear. When the list is empty
// every watcher gets one final call and the loop stops entirely.
// (auto-tag / auto-actress keep their own legacy polling — not jobs.)
// ------------------------------------------------------------------
export const JobPoller = {
    timer: null,
    watchers: new Set(),
    subscribe(watcher) {
        this.watchers.add(watcher);
        if (!this.timer) {
            this.timer = setInterval(() => this.tick(), 1000);
            this.tick();
        }
    },
    unsubscribe(watcher) {
        this.watchers.delete(watcher);
        if (!this.watchers.size) this.stop();
    },
    stop() {
        if (this.timer) {
            clearInterval(this.timer);
            this.timer = null;
        }
    },
    async tick() {
        let jobs;
        try {
            const res = await fetch(`${API_URL}/jobs/active`);
            if (!res.ok) return;
            jobs = await res.json();
        } catch (_) {
            return; // transient error — keep polling
        }
        if (!Array.isArray(jobs)) jobs = [];
        [...this.watchers].forEach((watcher) => {
            try { watcher(jobs); } catch (e) { console.error('Job watcher error', e); }
        });
        if (!jobs.length) {
            // Watchers were notified once with an empty list (their
            // completion paths ran); nothing active remains, so stop.
            this.watchers.clear();
            this.stop();
        }
    }
};

// ------------------------------------------------------------------
// Progress footer control + Stop button.
// ------------------------------------------------------------------
let currentProgressTask = null;
const stopEndpoints = {
    optimize_batch: '/movies/optimize/batch-stop',
    auto_tag: '/movies/auto-tag/stop',
    auto_actress: '/movies/auto-actress/stop',
    thumbnails: '/movies/generate-thumbnails/stop'
};

export function setProgressTask(task) {
    currentProgressTask = task;
    if (progressStopBtn) {
        progressStopBtn.disabled = !task;
    }
}

async function stopCurrentTask() {
    if (!currentProgressTask) return;
    const endpoint = stopEndpoints[currentProgressTask];
    if (!endpoint) return;
    if (progressStopBtn) progressStopBtn.disabled = true;
    try {
        const res = await fetch(`${API_URL}${endpoint}`, { method: 'POST' });
        if (!res.ok) {
            const msg = await res.json().catch(() => ({}));
            throw new Error(msg.detail || 'Failed to stop task');
        }
        if (progressText) progressText.textContent = 'Stop requested. Waiting for running tasks...';
    } catch (e) {
        alert(e.message || 'Failed to stop task');
        if (progressStopBtn) progressStopBtn.disabled = false;
    }
}

// Watcher handles for the batch/import pollers (module-local).
let generationJobWatch = null;
let optimizeBatchJobWatch = null;
let importPipelineJobWatch = null;
let autoTagPollingInterval = null;

// Thumbnail generation trigger and progress bar (job-queue watcher).
// Totals are seeded once from the legacy batch-status endpoint; progress
// then follows the shrinking /jobs/active list — no second polling loop.
export function pollGenerationStatus() {
    if (generationJobWatch) return;
    if (progressFooter) progressFooter.style.display = 'block';
    let total = 0;
    let seeded = false;
    const seedTotal = async () => {
        try {
            const res = await fetch(`${API_URL}/movies/generation-status`);
            if (res.ok) {
                const s = await res.json().catch(() => ({}));
                total = Math.max(total, s.total || 0);
            }
        } catch (_) {}
    };
    const watcher = (jobs) => {
        const batchJobs = jobs.filter(j => j.type === 'thumbnail' && j.batch_id);
        if (batchJobs.length) {
            setProgressTask('thumbnails');
            if (!seeded) { seeded = true; seedTotal(); }
            if (batchJobs.length > total) total = batchJobs.length;
            const current = Math.max(0, total - batchJobs.length);
            const percent = total > 0 ? (current / total) * 100 : 0;
            if (progressBarFill) progressBarFill.style.width = `${percent}%`;
            const running = batchJobs.find(j => j.state === 'processing');
            if (progressText) progressText.textContent = (running && running.detail) || 'Generating thumbnails...';
            if (progressCount) progressCount.textContent = `${current}/${total}`;
            return;
        }
        JobPoller.unsubscribe(watcher);
        if (generationJobWatch === watcher) generationJobWatch = null;
        if (progressFooter) progressFooter.style.display = 'none';
        setProgressTask(null);
        fetchMovies(true);
    };
    generationJobWatch = watcher;
    JobPoller.subscribe(watcher);
}

export function pollAutoTagStatus() {
    if (autoTagPollingInterval) return;
    if (progressFooter) progressFooter.style.display = 'block';
    autoTagPollingInterval = setInterval(async () => {
        try {
            const res = await fetch(`${API_URL}/movies/auto-tag-status`);
            const status = await res.json();
            if (status.is_running) {
                setProgressTask('auto_tag');
                const percent = status.total > 0 ? (status.current / status.total) * 100 : 0;
                if (progressBarFill) progressBarFill.style.width = `${percent}%`;
                if (progressText) {
                    progressText.textContent = status.stop_requested
                        ? 'Stop requested. Waiting for current movie...'
                        : (status.details || 'Auto-tagging...');
                }
                if (progressCount) progressCount.textContent = `${status.current}/${status.total}`;
            } else {
                clearInterval(autoTagPollingInterval);
                autoTagPollingInterval = null;
                if (progressFooter) progressFooter.style.display = 'none';
                setProgressTask(null);
                fetchMovies(true);
            }
        } catch (e) {
            console.error('Auto-tag polling error', e);
        }
    }, 1500);
}

// Batch optimize progress (job-queue watcher over /jobs/active).
export function pollFaststartBatchStatus() {
    if (optimizeBatchJobWatch) return;
    if (progressFooter) progressFooter.style.display = 'block';
    let total = 0;
    let seeded = false;
    const seedTotal = async () => {
        try {
            const res = await fetch(`${API_URL}/movies/optimize/batch-status`);
            if (res.ok) {
                const s = await res.json().catch(() => ({}));
                total = Math.max(total, s.total || 0);
            }
        } catch (_) {}
    };
    const watcher = (jobs) => {
        const batchJobs = jobs.filter(j => j.type === 'optimize' && j.batch_id);
        if (batchJobs.length) {
            setProgressTask('optimize_batch');
            if (!seeded) { seeded = true; seedTotal(); }
            if (batchJobs.length > total) total = batchJobs.length;
            const current = Math.max(0, total - batchJobs.length);
            const percent = total > 0 ? (current / total) * 100 : 0;
            if (progressBarFill) progressBarFill.style.width = `${percent}%`;
            if (progressText) {
                const lines = batchJobs
                    .filter(j => j.state === 'processing' && j.detail)
                    .map(j => `- ${j.detail}`);
                progressText.textContent = lines.length
                    ? ['Batch optimize:', ...lines].join('\n')
                    : 'Batch optimize: Working...';
            }
            if (progressCount) progressCount.textContent = `${current}/${total}`;
            return;
        }
        JobPoller.unsubscribe(watcher);
        if (optimizeBatchJobWatch === watcher) optimizeBatchJobWatch = null;
        if (progressFooter) progressFooter.style.display = 'none';
        setProgressTask(null);
        fetchMovies(true); // refresh status badges
    };
    optimizeBatchJobWatch = watcher;
    JobPoller.subscribe(watcher);
}

// Import auto-process pipeline progress (probe → optimize follow-ups).
// Tracks the pipeline's probe/optimize/faststart jobs via /jobs/active and
// refreshes the movie list on completion so status badges update.
export function pollImportPipelineStatus() {
    if (importPipelineJobWatch) return;
    if (progressFooter) progressFooter.style.display = 'block';
    let maxSeen = 0;
    const PIPELINE_TYPES = ['probe', 'optimize', 'faststart'];
    const watcher = (jobs) => {
        const pipelineJobs = jobs.filter(
            j => j.batch_id && PIPELINE_TYPES.includes(j.type)
        );
        if (pipelineJobs.length) {
            // Stop maps to the optimize batch-stop compat endpoint, which
            // cancels the batch's optimize jobs (probes are light anyway).
            setProgressTask('optimize_batch');
            if (pipelineJobs.length > maxSeen) maxSeen = pipelineJobs.length;
            const done = Math.max(0, maxSeen - pipelineJobs.length);
            const percent = maxSeen > 0 ? (done / maxSeen) * 100 : 0;
            if (progressBarFill) progressBarFill.style.width = `${percent}%`;
            if (progressText) {
                const running = pipelineJobs.find(j => j.state === 'processing' && j.detail);
                progressText.textContent = running
                    ? `Auto process: ${running.detail}`
                    : 'Auto process: working...';
            }
            if (progressCount) progressCount.textContent = `${done}/${maxSeen}`;
            return;
        }
        JobPoller.unsubscribe(watcher);
        if (importPipelineJobWatch === watcher) importPipelineJobWatch = null;
        if (progressFooter) progressFooter.style.display = 'none';
        setProgressTask(null);
        fetchMovies(true); // refresh status badges
    };
    importPipelineJobWatch = watcher;
    JobPoller.subscribe(watcher);
}

// Resume polling if a task is already running when the page loads.
export function resumeOnLoad() {
    fetch(`${API_URL}/movies/generation-status`)
        .then(res => res.json())
        .then(status => {
            if (status.is_running) {
                setProgressTask('thumbnails');
                pollGenerationStatus();
            }
        })
        .catch(() => { });

    fetch(`${API_URL}/movies/auto-tag-status`)
        .then(res => res.json())
        .then(status => {
            if (status.is_running) {
                setProgressTask('auto_tag');
                pollAutoTagStatus();
            }
        })
        .catch(() => { });

    fetch(`${API_URL}/movies/optimize/batch-status`)
        .then(res => res.json())
        .then(status => {
            if (status.is_running) {
                setProgressTask('optimize_batch');
                pollFaststartBatchStatus();
            }
        })
        .catch(() => { });
}

export function initJobs() {
    setProgressTask(null);
    if (progressStopBtn) progressStopBtn.addEventListener('click', stopCurrentTask);
}
