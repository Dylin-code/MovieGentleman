// Settings modal: optimize worker count + SSD temp folder.

import { API_URL } from './api.js';
import {
    settingsBtn,
    settingsModal,
    settingsCloseBtn,
    settingsSaveBtn,
    optimizeWorkersInput,
    useSsdTmpCheckbox,
    ssdTmpDirInput,
} from './dom.js';

function syncSsdTmpInput() {
    if (!ssdTmpDirInput || !useSsdTmpCheckbox) return;
    ssdTmpDirInput.disabled = !useSsdTmpCheckbox.checked;
}

async function loadSettings() {
    if (!optimizeWorkersInput || !useSsdTmpCheckbox || !ssdTmpDirInput) return;
    try {
        const res = await fetch(`${API_URL}/movies/settings`);
        if (!res.ok) throw new Error('Failed to load settings');
        const data = await res.json();
        optimizeWorkersInput.value = data.optimize_max_workers ?? 3;
        useSsdTmpCheckbox.checked = !!data.use_ssd_tmp;
        ssdTmpDirInput.value = data.ssd_tmp_dir || '';
        syncSsdTmpInput();
    } catch (e) {
        alert(e.message || 'Failed to load settings');
    }
}

async function saveSettings() {
    if (!optimizeWorkersInput || !useSsdTmpCheckbox || !ssdTmpDirInput) return;
    const payload = {
        optimize_max_workers: Number(optimizeWorkersInput.value || 1),
        use_ssd_tmp: !!useSsdTmpCheckbox.checked,
        ssd_tmp_dir: ssdTmpDirInput.value || ''
    };
    try {
        const res = await fetch(`${API_URL}/movies/settings`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        if (!res.ok) {
            const msg = await res.json().catch(() => ({}));
            throw new Error(msg.detail || 'Failed to save settings');
        }
        if (settingsModal) settingsModal.classList.remove('active');
    } catch (e) {
        alert(e.message || 'Failed to save settings');
    }
}

export function initSettings() {
    if (settingsBtn && settingsModal) {
        settingsBtn.onclick = () => {
            settingsModal.classList.add('active');
            loadSettings();
        };
        if (settingsCloseBtn) settingsCloseBtn.onclick = () => settingsModal.classList.remove('active');
        settingsModal.onclick = e => {
            if (e.target === settingsModal) settingsModal.classList.remove('active');
        };
    }
    if (settingsSaveBtn) settingsSaveBtn.addEventListener('click', saveSettings);
    if (useSsdTmpCheckbox) useSsdTmpCheckbox.addEventListener('change', syncSsdTmpInput);
}
