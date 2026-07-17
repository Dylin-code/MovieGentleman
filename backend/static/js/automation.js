// Library-wide automation from the Tools toolbar: generate thumbnails, auto-tag,
// batch optimize and auto-actress. The re-entrancy guards that used to live on
// window.__*Busy are module-local flags now (no globals).

import { API_URL } from './api.js';
import {
    setProgressTask,
    pollGenerationStatus,
    pollAutoTagStatus,
    pollFaststartBatchStatus,
} from './jobs.js';
import { getAutoTagRetryZeroEnabled } from './prefs.js';
import { fetchMovies } from './movie-list.js';
import {
    progressFooter,
    progressText,
    progressBarFill,
    progressCount,
    genThumbsBtn,
    autoTagBtn,
    autoActressBtn,
    faststartBatchBtn,
    toolbarToggle,
    toolbarDropdown,
} from './dom.js';

let autoTagBusy = false;
let autoActressBusy = false;
let faststartBatchBusy = false;

async function triggerGenerateThumbnails(event) {
    if (event) event.preventDefault();
    console.log('Generate Thumbnails clicked');
    if (!confirm('Generate thumbnails for all missing videos? This may take a while.')) return;
    try {
        if (progressFooter) {
            progressFooter.style.display = 'block';
            if (progressBarFill) progressBarFill.style.width = '0%';
            if (progressText) progressText.textContent = 'Starting...';
            if (progressCount) progressCount.textContent = '0/0';
        }
        setProgressTask('thumbnails');

        const res = await fetch(`${API_URL}/movies/generate-thumbnails`, { method: 'POST' });
        if (!res.ok) {
            const msg = await res.json().catch(() => ({}));
            alert(msg.detail || 'Failed to start thumbnail generation.');
            if (progressFooter) progressFooter.style.display = 'none';
            setProgressTask(null);
            return;
        }
        pollGenerationStatus();
    } catch (e) {
        console.error('Generate thumbnails error', e);
        alert('Failed to start thumbnail generation.');
        setProgressTask(null);
    }
}

async function triggerAutoTag(event) {
    if (event) {
        event.preventDefault();
        event.stopPropagation();
    }
    if (autoTagBusy) {
        console.log('Auto tag already starting/running');
        return;
    }
    autoTagBusy = true;
    console.log('triggerAutoTag clicked');
    // Native confirm is blocked in some environments; proceed without it.
    console.log('Proceeding without confirm');
    try {
        if (progressFooter) {
            progressFooter.style.display = 'block';
            if (progressBarFill) progressBarFill.style.width = '0%';
            if (progressText) progressText.textContent = 'Starting auto-tag...';
            if (progressCount) progressCount.textContent = '0/0';
        }
        setProgressTask('auto_tag');
        console.log('POST /movies/auto-tag');
        const params = new URLSearchParams({
            retry_zero_rating: getAutoTagRetryZeroEnabled() ? 'true' : 'false',
        });
        const res = await fetch(`${API_URL}/movies/auto-tag?${params.toString()}`, { method: 'POST' });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || 'Auto tag failed');
        pollAutoTagStatus();
        autoTagBusy = false;
    } catch (e) {
        console.error(e);
        alert(e.message || 'Auto tag failed');
        if (progressFooter) progressFooter.style.display = 'none';
        setProgressTask(null);
        autoTagBusy = false;
    }
}

async function triggerAutoActress(event) {
    if (event) {
        event.preventDefault();
        event.stopPropagation();
    }
    if (autoActressBusy) return;
    autoActressBusy = true;
    try {
        if (progressFooter) {
            progressFooter.style.display = 'block';
            if (progressBarFill) progressBarFill.style.width = '0%';
            if (progressText) progressText.textContent = 'Starting auto-actress...';
            if (progressCount) progressCount.textContent = '0/0';
        }
        setProgressTask('auto_actress');
        const res = await fetch(`${API_URL}/movies/auto-actress?use_web=true`, { method: 'POST' });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || 'Auto actress failed');

        const interval = setInterval(async () => {
            try {
                const sres = await fetch(`${API_URL}/movies/auto-actress-status`);
                const status = await sres.json().catch(() => ({}));
                if (status.is_running) {
                    const percent = status.total > 0 ? (status.current / status.total) * 100 : 0;
                    if (progressBarFill) progressBarFill.style.width = `${percent}%`;
                    if (progressText) {
                        progressText.textContent = status.stop_requested
                            ? 'Stop requested. Waiting for current movie...'
                            : (status.details || 'Auto actress...');
                    }
                    if (progressCount) progressCount.textContent = `${status.current}/${status.total}`;
                } else {
                    clearInterval(interval);
                    if (progressFooter) progressFooter.style.display = 'none';
                    setProgressTask(null);
                    fetchMovies(true);
                }
            } catch (_) {}
        }, 1500);
    } catch (e) {
        alert(e.message || 'Auto actress failed');
        if (progressFooter) progressFooter.style.display = 'none';
        setProgressTask(null);
    } finally {
        autoActressBusy = false;
    }
}

async function triggerFaststartBatch(event) {
    if (event) {
        event.preventDefault();
        event.stopPropagation();
    }
    if (faststartBatchBusy) return;
    faststartBatchBusy = true;
    try {
        if (progressFooter) {
            progressFooter.style.display = 'block';
            if (progressBarFill) progressBarFill.style.width = '0%';
            if (progressText) progressText.textContent = 'Batch optimize: Starting...';
            if (progressCount) progressCount.textContent = '0/0';
        }
        setProgressTask('optimize_batch');
        const res = await fetch(`${API_URL}/movies/optimize/batch`, { method: 'POST' });
        if (!res.ok) {
            const msg = await res.json().catch(() => ({}));
            alert(msg.detail || 'Failed to start optimize.');
            if (progressFooter) progressFooter.style.display = 'none';
            setProgressTask(null);
            return;
        }
        pollFaststartBatchStatus();
    } catch (e) {
        console.error('Optimize error', e);
        alert('Failed to start optimize.');
        if (progressFooter) progressFooter.style.display = 'none';
        setProgressTask(null);
    } finally {
        faststartBatchBusy = false;
    }
}

export function initAutomation() {
    if (autoTagBtn) {
        console.log('autoTagBtn found, binding click');
        autoTagBtn.addEventListener('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            triggerAutoTag(e);
        });
    } else {
        console.warn('autoTagBtn not found in DOM');
    }

    if (toolbarToggle && toolbarDropdown) {
        toolbarToggle.addEventListener('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            toolbarDropdown.classList.toggle('open');
        });
        document.addEventListener('click', () => {
            toolbarDropdown.classList.remove('open');
        });
    }

    if (faststartBatchBtn) {
        faststartBatchBtn.addEventListener('click', triggerFaststartBatch);
    }

    // Extra safety: capture clicks on Optimize even if replaced.
    document.addEventListener('click', (e) => {
        if (e.__faststartHandled) return;
        const target = e.target;
        const btn = target && target.closest ? target.closest('#faststartBatchBtn') : null;
        if (btn) {
            e.__faststartHandled = true;
            e.preventDefault();
            e.stopPropagation();
            triggerFaststartBatch(e);
        }
    }, true);

    // Extra safety: capture clicks on Auto Tag even if replaced.
    document.addEventListener('click', (e) => {
        if (e.__autoTagHandled) return;
        const target = e.target;
        const btn = target && target.closest ? target.closest('#autoTagBtn') : null;
        if (btn) {
            e.__autoTagHandled = true;
            e.preventDefault();
            e.stopPropagation();
            triggerAutoTag(e);
        }
    }, true);

    if (genThumbsBtn) {
        genThumbsBtn.addEventListener('click', triggerGenerateThumbnails);
    } else {
        console.warn('genThumbsBtn not found in DOM');
    }

    if (autoActressBtn) autoActressBtn.addEventListener('click', triggerAutoActress);
}
