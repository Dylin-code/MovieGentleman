// Import modal: directory picker, start-import request and kicking off the
// post-import pollers (thumbnails / auto-process pipeline / auto-tag).

import { API_URL } from './api.js';
import { getAutoTagRetryZeroEnabled } from './prefs.js';
import {
    pollGenerationStatus,
    pollImportPipelineStatus,
    pollAutoTagStatus,
} from './jobs.js';
import { fetchMovies } from './movie-list.js';
import {
    importBtn,
    importModal,
    closeImportModalBtn,
    startImportBtn,
    importPathInput,
    importStatus,
    browseFolderBtn,
    autoGenerateThumbnails,
    autoTagAfterImport,
    autoProcessAfterImport,
    progressFooter,
    progressText,
    progressBarFill,
    progressCount,
} from './dom.js';

export function initImportUi() {
    // Import modal interactions
    if (importBtn && importModal) {
        importBtn.onclick = () => importModal.classList.add('active');
        if (closeImportModalBtn) closeImportModalBtn.onclick = () => importModal.classList.remove('active');
        importModal.onclick = e => {
            if (e.target === importModal) importModal.classList.remove('active');
        };
    }

    if (browseFolderBtn) {
        browseFolderBtn.onclick = async () => {
            browseFolderBtn.disabled = true;
            browseFolderBtn.textContent = '...';
            try {
                const res = await fetch(`${API_URL}/system/pick-folder`);
                if (res.ok) {
                    const data = await res.json();
                    if (data.path) importPathInput.value = String(data.path).replace(/\//g, '\\');
                }
            } catch (e) {
                console.error(e);
            } finally {
                browseFolderBtn.disabled = false;
                browseFolderBtn.textContent = 'Browse';
            }
        };
    }

    if (startImportBtn) {
        startImportBtn.onclick = async () => {
            const path = importPathInput.value.trim();
            if (!path) {
                importStatus.style.display = 'block';
                importStatus.style.color = '#ff6b6b';
                importStatus.textContent = 'Please enter a directory path.';
                return;
            }

            startImportBtn.disabled = true;
            startImportBtn.textContent = 'Importing...';
            importStatus.style.display = 'block';
            importStatus.style.color = '#ccc';
            importStatus.textContent = 'Processing...';

            const generateParam = autoGenerateThumbnails && autoGenerateThumbnails.checked;
            const autoTagParam = autoTagAfterImport && autoTagAfterImport.checked;
            const autoProcessParam = autoProcessAfterImport && autoProcessAfterImport.checked;
            const autoTagRetryZeroParam = autoTagParam && getAutoTagRetryZeroEnabled();

            try {
                if (generateParam && progressFooter) {
                    progressFooter.style.display = 'block';
                    if (progressBarFill) progressBarFill.style.width = '0%';
                    if (progressText) progressText.textContent = 'Starting...';
                    if (progressCount) progressCount.textContent = '0/0';
                }

                const params = new URLSearchParams({
                    generate_thumbnails: generateParam ? 'true' : 'false',
                    auto_tag: autoTagParam ? 'true' : 'false',
                    auto_tag_retry_zero_rating: autoTagRetryZeroParam ? 'true' : 'false',
                    auto_process: autoProcessParam ? 'true' : 'false',
                });

                const res = await fetch(`${API_URL}/movies/import?${params.toString()}`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ path })
                });
                const data = await res.json();
                if (!res.ok) throw new Error(data.detail || 'Import failed');

                importStatus.style.color = '#8aff7c';
                importStatus.textContent = `Added: ${data.added}, Skipped: ${data.skipped}`;

                if (generateParam) pollGenerationStatus();
                if (autoProcessParam) pollImportPipelineStatus();
                if (autoTagParam) pollAutoTagStatus();
                fetchMovies(true);
            } catch (e) {
                importStatus.style.color = '#ff6b6b';
                importStatus.textContent = e.message || 'Import failed.';
            } finally {
                startImportBtn.disabled = false;
                startImportBtn.textContent = 'Start Import';
            }
        };
    }
}
