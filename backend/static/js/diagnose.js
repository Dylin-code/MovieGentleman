// "Check" modal: probes the current movie and lists codec info + fixable issues.

import { API_URL } from './api.js';
import { state } from './state.js';
import { formatTime } from './utils.js';
import {
    singleCheckBtn,
    diagnoseModal,
    diagnoseInfo,
    diagnoseIssues,
    diagnoseCloseBtn,
} from './dom.js';

function openDiagnoseModal() {
    if (diagnoseModal) diagnoseModal.classList.add('active');
}

function closeDiagnoseModal() {
    if (diagnoseModal) diagnoseModal.classList.remove('active');
}

function formatBitrate(bps) {
    if (!bps || !Number.isFinite(bps)) return 'Unknown';
    const mbps = bps / 1000 / 1000;
    return `${mbps.toFixed(1)} Mbps`;
}

async function triggerSingleDiagnose() {
    if (!state.currentMovieId) return;
    if (singleCheckBtn) {
        singleCheckBtn.disabled = true;
        singleCheckBtn.textContent = 'Checking...';
    }
    if (diagnoseInfo) diagnoseInfo.textContent = 'Checking...';
    if (diagnoseIssues) diagnoseIssues.innerHTML = '';
    openDiagnoseModal();

    try {
        const res = await fetch(`${API_URL}/movies/${state.currentMovieId}/diagnose`);
        if (!res.ok) {
            const msg = await res.json().catch(() => ({}));
            throw new Error(msg.detail || 'Failed to check movie');
        }
        const data = await res.json();
        const v = data.video || {};
        if (diagnoseInfo) {
            const parts = [];
            if (v.codec) parts.push(`codec: <code>${v.codec}</code>`);
            if (v.format) parts.push(`format: <code>${v.format}</code>`);
            if (v.duration) parts.push(`duration: <code>${formatTime(v.duration)}</code>`);
            if (v.bitrate) parts.push(`bitrate: <code>${formatBitrate(v.bitrate)}</code>`);
            if (v.avg_fps) parts.push(`fps: <code>${v.avg_fps}</code>`);
            diagnoseInfo.innerHTML = parts.join(' &nbsp;|&nbsp; ') || 'No video info available.';
        }

        const issues = Array.isArray(data.issues) ? data.issues : [];
        if (diagnoseIssues) {
            diagnoseIssues.innerHTML = '';
            if (!issues.length) {
                diagnoseIssues.innerHTML = '<div class="diagnose-issue"><span>No issues detected.</span><span class="diagnose-tag">OK</span></div>';
            } else {
                issues.forEach(issue => {
                    const item = document.createElement('div');
                    item.className = `diagnose-issue ${issue.fixable ? 'fixable' : ''}`;
                    const tag = issue.fixable ? 'Fixable' : 'Info';
                    item.innerHTML = `<span>${issue.message}</span><span class="diagnose-tag ${issue.fixable ? 'fixable' : ''}">${tag}</span>`;
                    diagnoseIssues.appendChild(item);
                });
            }
        }
    } catch (e) {
        if (diagnoseIssues) {
            diagnoseIssues.innerHTML = `<div class="diagnose-issue"><span>${e.message || 'Check failed'}</span><span class="diagnose-tag">Error</span></div>`;
        }
    } finally {
        if (singleCheckBtn) {
            singleCheckBtn.disabled = false;
            singleCheckBtn.innerHTML =
                '<i data-lucide="stethoscope" style="width: 14px; height: 14px; margin-right: 4px;"></i> Check';
            if (window.lucide) lucide.createIcons();
        }
    }
}

export function initDiagnose() {
    if (singleCheckBtn) singleCheckBtn.addEventListener('click', triggerSingleDiagnose);
    if (diagnoseCloseBtn) diagnoseCloseBtn.addEventListener('click', closeDiagnoseModal);
    if (diagnoseModal) {
        diagnoseModal.addEventListener('click', (e) => {
            if (e.target === diagnoseModal) closeDiagnoseModal();
        });
    }
}
