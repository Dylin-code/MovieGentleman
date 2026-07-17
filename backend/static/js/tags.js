// Tag management modal (create/delete tags) and inline tag editing on the movie
// detail view. The former inline `onclick="deleteTag(...)"` (which needed a
// global) is replaced by a delegated click listener on the tag list.

import { API_URL } from './api.js';
import { state } from './state.js';
import { openDetail } from './player.js';
import {
    manageTagsBtn,
    manageTagsModal,
    closeManageTagsBtn,
    manageTagsList,
    newTagInput,
    createTagBtn,
    editTagsBtn,
    editTagsArea,
    editTagsList,
    tagCloud,
} from './dom.js';

async function renderManageTagsList() {
    if (!manageTagsList) return;
    manageTagsList.innerHTML = '<div style="text-align:center; color:#666">Loading...</div>';
    try {
        const res = await fetch(`${API_URL}/movies/tags`);
        const tags = await res.json();
        manageTagsList.innerHTML = '';
        tags.forEach(tag => {
            const tagName = typeof tag === 'object' ? tag.name : tag;
            const tagId = typeof tag === 'object' ? tag.id : null;
            const item = document.createElement('div');
            item.className = 'tag-list-item';
            item.innerHTML = `
                <span class="tag-name">${tagName}</span>
                <button class="delete-tag-btn" data-tag-id="${tagId}" data-tag-name="${tagName}" ${!tagId ? 'disabled' : ''}>
                    <i data-lucide="trash-2" style="width: 16px; height: 16px;"></i>
                </button>
            `;
            manageTagsList.appendChild(item);
        });
        if (window.lucide) lucide.createIcons();
    } catch (e) {
        manageTagsList.innerHTML = '<div style="color:red">Error loading tags</div>';
    }
}

async function deleteTag(id, name) {
    if (!confirm(`Delete tag "${name}"? This cannot be undone.`)) return;
    try {
        const res = await fetch(`${API_URL}/movies/tags/${id}`, { method: 'DELETE' });
        if (!res.ok) throw new Error('Failed to delete');
        renderManageTagsList();
    } catch (e) {
        alert('Error deleting tag');
    }
}

async function renderEditTags(movieId) {
    if (!movieId || !editTagsList) return;
    editTagsList.innerHTML = 'Loading...';
    try {
        const tagsRes = await fetch(`${API_URL}/movies/tags`);
        const allTags = await tagsRes.json();

        const movieRes = await fetch(`${API_URL}/movies/${movieId}`);
        const movie = await movieRes.json();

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

        editTagsList.innerHTML = '';
        allTags.forEach(tag => {
            const tagName = typeof tag === 'object' ? tag.name : tag;
            const tagId = typeof tag === 'object' ? tag.id : null;
            const chip = document.createElement('div');
            chip.className = `edit-tag-chip ${tagId && state.editingTagIds.has(tagId) ? 'active' : ''}`;
            chip.textContent = tagName;
            if (tagId) {
                chip.onclick = () => {
                    if (state.editingTagIds.has(tagId)) {
                        state.editingTagIds.delete(tagId);
                        chip.classList.remove('active');
                    } else {
                        state.editingTagIds.add(tagId);
                        chip.classList.add('active');
                    }
                };
            } else {
                chip.style.opacity = '0.5';
                chip.title = 'Tag ID missing';
            }
            editTagsList.appendChild(chip);
        });
    } catch (e) {
        console.error(e);
        editTagsList.innerHTML = 'Error loading tags';
    }
}

export function initTags() {
    // Manage tags modal
    if (manageTagsBtn && manageTagsModal) {
        manageTagsBtn.onclick = () => {
            manageTagsModal.classList.add('active');
            renderManageTagsList();
        };
        if (closeManageTagsBtn) closeManageTagsBtn.onclick = () => manageTagsModal.classList.remove('active');
        manageTagsModal.onclick = e => {
            if (e.target === manageTagsModal) manageTagsModal.classList.remove('active');
        };
    }

    // Delete tag (delegated — replaces the former inline onclick global).
    if (manageTagsList) {
        manageTagsList.addEventListener('click', (e) => {
            const btn = e.target.closest('.delete-tag-btn');
            if (!btn || btn.disabled) return;
            deleteTag(Number(btn.dataset.tagId), btn.dataset.tagName || '');
        });
    }

    if (createTagBtn && newTagInput) {
        createTagBtn.onclick = async () => {
            const name = newTagInput.value.trim();
            if (!name) return;
            try {
                const res = await fetch(`${API_URL}/movies/tags`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ name })
                });
                if (!res.ok) {
                    const err = await res.json();
                    alert(err.detail || 'Failed to create tag');
                    return;
                }
                newTagInput.value = '';
                renderManageTagsList();
            } catch (e) {
                alert('Error creating tag');
            }
        };
    }

    // Edit tags inline on detail
    if (editTagsBtn && editTagsArea && editTagsList) {
        editTagsBtn.onclick = async () => {
            const isEditing = editTagsArea.style.display !== 'none';
            if (!isEditing) {
                editTagsArea.style.display = 'block';
                tagCloud.style.display = 'none';
                editTagsBtn.textContent = 'Done';
                await renderEditTags(state.currentMovieId);
                if (window.lucide) lucide.createIcons();
                return;
            }

            // Save changes
            editTagsBtn.disabled = true;
            editTagsBtn.textContent = 'Saving...';
            try {
                const toAdd = [...state.editingTagIds].filter(id => !state.originalTagIds.has(id));
                const toRemove = [...state.originalTagIds].filter(id => !state.editingTagIds.has(id));

                const promises = [];
                toAdd.forEach(tagId => {
                    promises.push(fetch(`${API_URL}/movies/${state.currentMovieId}/tags?tag_id=${tagId}`, { method: 'POST' }));
                });
                toRemove.forEach(tagId => {
                    promises.push(fetch(`${API_URL}/movies/${state.currentMovieId}/tags/${tagId}`, { method: 'DELETE' }));
                });
                await Promise.all(promises);
            } catch (e) {
                console.error('Error saving tags:', e);
                alert('Some tags failed to save.');
            } finally {
                editTagsBtn.disabled = false;
                editTagsBtn.innerHTML =
                    '<i data-lucide="edit-2" style="width: 14px; height: 14px; margin-right: 4px;"></i> Edit';
            }

            editTagsArea.style.display = 'none';
            tagCloud.style.display = 'flex';
            if (state.currentMovieId) openDetail(state.currentMovieId);
        };
    }
}
