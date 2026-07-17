// Client-side preferences persisted in localStorage.
//
// Currently just the "retry once for rating=0 movies" auto-tag toggle. Exposed
// as a shared getter so import-ui, single-actions and automation can read it,
// plus an init that wires the toolbar toggle pill.

import { autoTagRetryZeroBtn } from './dom.js';

const AUTO_TAG_RETRY_ZERO_KEY = 'autoTagRetryZeroRating';

export function getAutoTagRetryZeroEnabled() {
    try {
        return localStorage.getItem(AUTO_TAG_RETRY_ZERO_KEY) === 'true';
    } catch (_) {
        return false;
    }
}

function syncAutoTagRetryZeroButton() {
    if (!autoTagRetryZeroBtn) return;
    const enabled = getAutoTagRetryZeroEnabled();
    autoTagRetryZeroBtn.classList.toggle('is-active', enabled);
    autoTagRetryZeroBtn.title = enabled
        ? 'Auto Tag: retry once for rating=0 movies (ON)'
        : 'Auto Tag: retry once for rating=0 movies (OFF)';
}

function setAutoTagRetryZeroEnabled(enabled) {
    try {
        localStorage.setItem(AUTO_TAG_RETRY_ZERO_KEY, enabled ? 'true' : 'false');
    } catch (_) {}
    syncAutoTagRetryZeroButton();
}

export function initPrefs() {
    if (autoTagRetryZeroBtn) {
        autoTagRetryZeroBtn.addEventListener('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            setAutoTagRetryZeroEnabled(!getAutoTagRetryZeroEnabled());
        });
        syncAutoTagRetryZeroButton();
    }
}
