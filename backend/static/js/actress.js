// Actress inline edit on the detail view, plus the actress-name click that
// searches the library by that actress.

import { API_URL } from './api.js';
import { state } from './state.js';
import { applyActressSearch, fetchMovies } from './movie-list.js';
import {
    editActressBtn,
    editActressRow,
    actressInput,
    saveActressBtn,
    cancelActressBtn,
    movieGirl,
} from './dom.js';

async function saveActress() {
    if (!state.currentMovieId || !actressInput) return;
    const name = actressInput.value.trim();
    if (saveActressBtn) {
        saveActressBtn.disabled = true;
        saveActressBtn.textContent = 'Saving...';
    }
    try {
        const res = await fetch(`${API_URL}/movies/${state.currentMovieId}/actress`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ girl_name: name })
        });
        if (!res.ok) {
            const msg = await res.json().catch(() => ({}));
            throw new Error(msg.detail || 'Failed to save actress');
        }
        const movie = await res.json().catch(() => ({}));
        if (movieGirl) movieGirl.textContent = movie.girl_name || 'Unknown Actress';
        if (editActressRow) editActressRow.style.display = 'none';
        fetchMovies(true);
    } catch (e) {
        alert(e.message || 'Failed to save actress');
    } finally {
        if (saveActressBtn) {
            saveActressBtn.disabled = false;
            saveActressBtn.textContent = 'Save';
        }
    }
}

export function initActress() {
    if (movieGirl) {
        movieGirl.addEventListener('click', e => {
            const name = movieGirl.dataset.actress || '';
            if (!name) return;
            e.preventDefault();
            e.stopPropagation();
            applyActressSearch(decodeURIComponent(name), true);
        });
    }

    if (editActressBtn) {
        editActressBtn.addEventListener('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            if (!editActressRow) return;
            const isHidden = editActressRow.style.display === 'none' || !editActressRow.style.display;
            editActressRow.style.display = isHidden ? 'flex' : 'none';
            if (isHidden && actressInput) {
                actressInput.focus();
                actressInput.select();
            }
        });
    }

    if (cancelActressBtn) {
        cancelActressBtn.addEventListener('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            if (editActressRow) editActressRow.style.display = 'none';
        });
    }

    if (saveActressBtn) {
        saveActressBtn.addEventListener('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            saveActress();
        });
    }
    if (actressInput) {
        actressInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') saveActress();
            if (e.key === 'Escape' && editActressRow) editActressRow.style.display = 'none';
        });
    }
}
