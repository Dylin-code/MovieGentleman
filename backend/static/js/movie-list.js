// Movie grid: fetch, render, status badges, search / sort / tag filter,
// infinite scroll and the view toggles (previews, back-to-top).

import { API_URL } from './api.js';
import { escapeHtml, getMovieStatus } from './utils.js';
import { openDetail, closeOverlay } from './player.js';
import {
    movieGrid,
    loading,
    sentinel,
    searchInput,
    searchClearBtn,
    sortSelect,
    filterBtn,
    filterModal,
    filterTagList,
    clearFiltersBtn,
    applyFiltersBtn,
    togglePreviewsBtn,
    backToTopBtn,
} from './dom.js';

const PAGE_LIMIT = 50;

let currentOffset = 0;
let isLoading = false;
let hasMore = true;
let searchQuery = '';
let sortBy = 'newest';
const selectedTags = new Set();

// Fetch movies
export async function fetchMovies(isNewSearch = false) {
    if (isLoading) return;
    isLoading = true;
    if (loading) loading.style.display = 'block';

    if (isNewSearch) {
        currentOffset = 0;
        movieGrid.innerHTML = '';
        hasMore = true;
        window.scrollTo({ top: 0, behavior: 'auto' });
    }

    try {
        const url = new URL(`${API_URL}/movies`);
        url.searchParams.append('offset', currentOffset);
        url.searchParams.append('limit', PAGE_LIMIT);
        url.searchParams.append('sort_by', sortBy);
        if (searchQuery) url.searchParams.append('q', searchQuery);
        selectedTags.forEach(tag => url.searchParams.append('tags', tag));

        const response = await fetch(url);
        if (!response.ok) throw new Error('API Error');
        const movies = await response.json();

        if (movies.length < PAGE_LIMIT) hasMore = false;
        renderMovies(movies);
        currentOffset += movies.length;
        if (window.lucide) lucide.createIcons();
    } catch (e) {
        console.error('Error fetching movies:', e);
    } finally {
        isLoading = false;
        if (loading) loading.style.display = 'none';
    }
}

function buildStatusBadge(movie) {
    const status = getMovieStatus(movie);
    if (status.key === 'ready') return ''; // playable → keep the card clean
    const title = status.key === 'failed' && movie.last_error
        ? ` title="${escapeHtml(movie.last_error)}"`
        : '';
    return `<span class="status-badge ${status.key}"${title}>${status.label}</span>`;
}

function renderMovies(movies) {
    movies.forEach(movie => {
        const card = document.createElement('div');
        card.className = 'movie-card';
        card.onclick = () => openDetail(movie.id);
        const feelScore = movie.feel ?? '—';
        const actressName = movie.girl_name ? String(movie.girl_name).trim() : '';
        const actressLabel = actressName
            ? `<button type="button" class="actress-link" data-actress="${encodeURIComponent(actressName)}">${actressName}</button>`
            : '<span class="actress-muted">Unknown</span>';

        card.innerHTML = `
            <div class="card-thumb" style="position: relative;">
                <i data-lucide="play-circle" class="thumb-placeholder"></i>
                <img
                    src="${API_URL}/movies/${movie.id}/thumbnail"
                    alt="${movie.filename}"
                    loading="lazy"
                    class="thumb-img"
                    onload="this.classList.add('loaded'); this.parentElement.querySelector('.thumb-placeholder').style.display='none'"
                    onerror="this.style.display='none'"
                />
                ${buildStatusBadge(movie)}
            </div>
            <div class="card-content">
                <div class="card-title" title="${movie.filename}">${movie.filename}</div>
                <div class="card-meta">
                    ${actressLabel}
                    <span class="feel-score">${feelScore}</span>
                </div>
            </div>
        `;
        movieGrid.appendChild(card);
    });
}

// Search + sort handlers
export function applyActressSearch(name, closeAfter = false) {
    const trimmed = String(name || '').trim();
    if (!trimmed) return;
    searchQuery = trimmed;
    if (searchInput) searchInput.value = trimmed;
    fetchMovies(true);
    if (closeAfter) closeOverlay();
}

function updateSearchClearVisibility() {
    if (!searchClearBtn) return;
    const hasValue = !!(searchInput && searchInput.value.trim());
    searchClearBtn.style.display = hasValue ? 'flex' : 'none';
}

async function loadTags() {
    try {
        const res = await fetch(`${API_URL}/movies/tags`);
        const tags = await res.json();
        filterTagList.innerHTML = '';
        tags.forEach(tag => {
            const tagName = typeof tag === 'object' ? tag.name : tag;
            const wrapper = document.createElement('div');
            const checkbox = document.createElement('input');
            checkbox.type = 'checkbox';
            checkbox.id = `tag-${tagName}`;
            checkbox.className = 'tag-checkbox';
            checkbox.checked = selectedTags.has(tagName);
            checkbox.onchange = e => {
                if (e.target.checked) selectedTags.add(tagName);
                else selectedTags.delete(tagName);
            };
            const label = document.createElement('label');
            label.htmlFor = `tag-${tagName}`;
            label.className = 'tag-label';
            label.textContent = tagName;
            wrapper.appendChild(checkbox);
            wrapper.appendChild(label);
            filterTagList.appendChild(wrapper);
        });
        filterTagList.dataset.loaded = 'true';
    } catch (e) {
        filterTagList.innerHTML = '<div style="color:red">Failed to load tags</div>';
    }
}

export function initMovieList() {
    // Infinite scroll observer
    if (sentinel) {
        const observer = new IntersectionObserver(
            entries => {
                entries.forEach(entry => {
                    if (entry.isIntersecting && !isLoading && hasMore) {
                        fetchMovies();
                    }
                });
            },
            { root: null, rootMargin: '0px', threshold: 0.1 }
        );
        observer.observe(sentinel);
    }

    if (movieGrid) {
        movieGrid.addEventListener('click', e => {
            const link = e.target.closest('.actress-link');
            if (!link) return;
            const name = decodeURIComponent(link.dataset.actress || '');
            e.preventDefault();
            e.stopPropagation();
            applyActressSearch(name);
        });
    }

    if (searchInput) {
        let debounceTimer;
        searchInput.addEventListener('input', e => {
            clearTimeout(debounceTimer);
            debounceTimer = setTimeout(() => {
                searchQuery = e.target.value.trim();
                fetchMovies(true);
                updateSearchClearVisibility();
            }, 400);
        });
    }
    if (searchClearBtn) {
        searchClearBtn.addEventListener('click', () => {
            if (searchInput) searchInput.value = '';
            searchQuery = '';
            updateSearchClearVisibility();
            fetchMovies(true);
            if (searchInput) searchInput.focus();
        });
        updateSearchClearVisibility();
    }

    if (sortSelect) {
        sortSelect.addEventListener('change', e => {
            sortBy = e.target.value;
            fetchMovies(true);
        });
    }

    // Filter modal
    if (filterBtn && filterModal) {
        filterBtn.onclick = () => {
            filterModal.classList.add('active');
            if (!filterTagList.dataset.loaded) loadTags();
        };
        filterModal.onclick = e => {
            if (e.target === filterModal) filterModal.classList.remove('active');
        };
    }
    if (clearFiltersBtn) {
        clearFiltersBtn.onclick = () => {
            selectedTags.clear();
            filterTagList.querySelectorAll('input[type="checkbox"]').forEach(box => (box.checked = false));
        };
    }
    if (applyFiltersBtn) {
        applyFiltersBtn.onclick = () => {
            filterModal.classList.remove('active');
            fetchMovies(true);
        };
    }

    // Toggle previews
    if (togglePreviewsBtn && movieGrid) {
        togglePreviewsBtn.onclick = () => {
            movieGrid.classList.toggle('hide-previews');
            const isHidden = movieGrid.classList.contains('hide-previews');
            togglePreviewsBtn.innerHTML = `
                <i data-lucide="${isHidden ? 'eye-off' : 'eye'}" style="width: 1rem; height: 1rem; margin-right: 0.5rem;"></i>
                <span>Previews</span>
            `;
            if (window.lucide) lucide.createIcons();
        };
    }

    // Back-to-top
    if (backToTopBtn) {
        window.addEventListener('scroll', () => {
            if (window.scrollY > 300) backToTopBtn.classList.add('visible');
            else backToTopBtn.classList.remove('visible');
        });
        backToTopBtn.onclick = () => window.scrollTo({ top: 0, behavior: 'smooth' });
    }
}
