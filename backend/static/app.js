// MovieGentleman frontend interactions
document.addEventListener('DOMContentLoaded', () => {
    const API_URL =
        window.__API_URL__ ||
        window.location.origin;
    const PAGE_LIMIT = 50;

    let currentOffset = 0;
    let isLoading = false;
    let hasMore = true;
    let searchQuery = '';
    let sortBy = 'newest';
    let selectedTags = new Set();
    let currentMovieId = null;
    let pollingInterval = null;
    let autoTagPollingInterval = null;
    let optimizePollingInterval = null;
    let singleTaskPollingInterval = null;
    let previewVideo = null;
    let previewToken = 0;
    let isScrubbing = false;

    // Core DOM nodes
    const movieGrid = document.getElementById('movieGrid');
    const loading = document.getElementById('loading');
    const sentinel = document.getElementById('sentinel');
    const searchInput = document.getElementById('searchInput');
    const searchClearBtn = document.getElementById('searchClearBtn');
    const sortSelect = document.getElementById('sortSelect');
    const filterBtn = document.getElementById('filterBtn');
    const filterModal = document.getElementById('filterModal');
    const filterTagList = document.getElementById('filterTagList');
    const clearFiltersBtn = document.getElementById('clearFiltersBtn');
    const applyFiltersBtn = document.getElementById('applyFiltersBtn');

    // Detail view
    const overlay = document.getElementById('overlay');
    const closeBtn = document.getElementById('closeBtn');
    const videoPlayer = document.getElementById('videoPlayer');
    const customProgress = document.getElementById('customProgress');
    const customProgressBar = document.getElementById('customProgressBar');
    const customProgressBuffered = document.getElementById('customProgressBuffered');
    const customProgressPlayed = document.getElementById('customProgressPlayed');
    const customProgressHandle = document.getElementById('customProgressHandle');
    const customTimeCurrent = document.getElementById('customTimeCurrent');
    const customTimeDuration = document.getElementById('customTimeDuration');
    const customPreview = document.getElementById('customPreview');
    const customPreviewCanvas = document.getElementById('customPreviewCanvas');
    const customPreviewTime = document.getElementById('customPreviewTime');
    const movieTitle = document.getElementById('movieTitle');
    const movieDesignation = document.getElementById('movieDesignation');
    const movieGirl = document.getElementById('movieGirl');
    const movieFeel = document.getElementById('movieFeel');
    const moviePath = document.getElementById('moviePath');
    const editActressBtn = document.getElementById('editActressBtn');
    const editActressRow = document.getElementById('editActressRow');
    const actressInput = document.getElementById('actressInput');
    const saveActressBtn = document.getElementById('saveActressBtn');
    const cancelActressBtn = document.getElementById('cancelActressBtn');
    const tagCloud = document.getElementById('tagCloud');
    const editTagsBtn = document.getElementById('editTagsBtn');
    const editTagsArea = document.getElementById('editTagsArea');
    const editTagsList = document.getElementById('editTagsList');
    const feelSlider = document.getElementById('feelSlider');
    const saveFeelBtn = document.getElementById('saveFeelBtn');
    const singleAutoTagBtn = document.getElementById('singleAutoTagBtn');
    const singleGenThumbBtn = document.getElementById('singleGenThumbBtn');
    const singleOptimizeBtn = document.getElementById('singleOptimizeBtn');
    const singleAutoActressBtn = document.getElementById('singleAutoActressBtn');
    const singleCheckBtn = document.getElementById('singleCheckBtn');
    const singleDeleteBtn = document.getElementById('singleDeleteBtn');

    // Tag management modal
    const manageTagsBtn = document.getElementById('manageTagsBtn');
    const manageTagsModal = document.getElementById('manageTagsModal');
    const settingsBtn = document.getElementById('settingsBtn');
    const settingsModal = document.getElementById('settingsModal');
    const settingsCloseBtn = document.getElementById('settingsCloseBtn');
    const settingsSaveBtn = document.getElementById('settingsSaveBtn');
    const optimizeWorkersInput = document.getElementById('optimizeWorkersInput');
    const useSsdTmpCheckbox = document.getElementById('useSsdTmpCheckbox');
    const ssdTmpDirInput = document.getElementById('ssdTmpDirInput');
    const closeManageTagsBtn = document.getElementById('closeManageTagsBtn');
    const manageTagsList = document.getElementById('manageTagsList');
    const newTagInput = document.getElementById('newTagInput');
    const createTagBtn = document.getElementById('createTagBtn');
    const deleteConfirmModal = document.getElementById('deleteConfirmModal');
    const deleteConfirmBtn = document.getElementById('deleteConfirmBtn');
    const deleteCancelBtn = document.getElementById('deleteCancelBtn');
    const deleteConfirmTitle = document.getElementById('deleteConfirmTitle');
    const diagnoseModal = document.getElementById('diagnoseModal');
    const diagnoseInfo = document.getElementById('diagnoseInfo');
    const diagnoseIssues = document.getElementById('diagnoseIssues');
    const diagnoseCloseBtn = document.getElementById('diagnoseCloseBtn');

    // Import modal
    const importBtn = document.getElementById('importBtn');
    const importModal = document.getElementById('importModal');
    const closeImportModalBtn = document.getElementById('closeImportModalBtn');
    const startImportBtn = document.getElementById('startImportBtn');
    const importPathInput = document.getElementById('importPathInput');
    const importStatus = document.getElementById('importStatus');
    const browseFolderBtn = document.getElementById('browseFolderBtn');
    const autoGenerateThumbnails = document.getElementById('autoGenerateThumbnails');
    const autoTagAfterImport = document.getElementById('autoTagAfterImport');
    const autoFaststartAfterImport = document.getElementById('autoFaststartAfterImport');

    // Thumbnail generation controls
    const genThumbsBtn = document.getElementById('genThumbsBtn');
    const autoTagBtn = document.getElementById('autoTagBtn');
    const autoTagRetryZeroBtn = document.getElementById('autoTagRetryZeroBtn');
    const autoActressBtn = document.getElementById('autoActressBtn');
    const toolbarDropdown = document.getElementById('toolbarDropdown');
    const toolbarToggle = document.getElementById('toolbarToggle');
    const faststartBatchBtn = document.getElementById('faststartBatchBtn');
    const progressFooter = document.getElementById('progressFooter');
    const progressText = document.getElementById('progressText');
    const progressBarFill = document.getElementById('progressBarFill');
    const progressCount = document.getElementById('progressCount');
    const progressStopBtn = document.getElementById('progressStopBtn');

    if (videoPlayer) {
        videoPlayer.preload = 'auto';
    }

    let currentProgressTask = null;
    const stopEndpoints = {
        optimize_batch: '/movies/optimize/batch-stop',
        auto_tag: '/movies/auto-tag/stop',
        auto_actress: '/movies/auto-actress/stop',
        thumbnails: '/movies/generate-thumbnails/stop'
    };

    function setProgressTask(task) {
        currentProgressTask = task;
        if (progressStopBtn) {
            progressStopBtn.disabled = !task;
        }
    }

    setProgressTask(null);

    const AUTO_TAG_RETRY_ZERO_KEY = 'autoTagRetryZeroRating';
    function getAutoTagRetryZeroEnabled() {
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

    // Tag editing state
    let originalTagIds = new Set();
    let editingTagIds = new Set();

    // Rating controls
    if (feelSlider && movieFeel) {
        feelSlider.addEventListener('input', () => {
            movieFeel.textContent = feelSlider.value;
        });
    }
    if (saveFeelBtn) {
        saveFeelBtn.addEventListener('click', async () => {
            if (!currentMovieId) return;
            const value = parseInt(feelSlider?.value ?? '0', 10);
            if (Number.isNaN(value)) return;
            saveFeelBtn.disabled = true;
            saveFeelBtn.textContent = 'Saving...';
            try {
                const res = await fetch(`${API_URL}/movies/${currentMovieId}/rating`, {
                    method: 'PATCH',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ feel: value })
                });
                if (!res.ok) {
                    const msg = await res.json().catch(() => ({}));
                    alert(msg.detail || 'Failed to save rating');
                    return;
                }
                const movie = await res.json();
                if (movieFeel) movieFeel.textContent = movie.feel ?? value;
                if (feelSlider) feelSlider.value = movie.feel ?? value;
                // refresh list to reflect new sort if user on rating sorting
                fetchMovies(true);
            } catch (e) {
                console.error('Failed to save rating', e);
                alert('Failed to save rating');
            } finally {
                saveFeelBtn.disabled = false;
                saveFeelBtn.textContent = 'Save';
            }
        });
    }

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

    // Fetch movies
    async function fetchMovies(isNewSearch = false) {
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
    function applyActressSearch(name, closeAfter = false) {
        const trimmed = String(name || '').trim();
        if (!trimmed) return;
        searchQuery = trimmed;
        if (searchInput) searchInput.value = trimmed;
        fetchMovies(true);
        if (closeAfter) closeOverlay();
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
    function updateSearchClearVisibility() {
        if (!searchClearBtn) return;
        const hasValue = !!(searchInput && searchInput.value.trim());
        searchClearBtn.style.display = hasValue ? 'flex' : 'none';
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

    if (movieGirl) {
        movieGirl.addEventListener('click', e => {
            const name = movieGirl.dataset.actress || '';
            if (!name) return;
            e.preventDefault();
            e.stopPropagation();
            applyActressSearch(decodeURIComponent(name), true);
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

    // Detail view
    async function openDetail(id) {
        currentMovieId = id;
        if (videoPlayer) {
            videoPlayer.pause();
            videoPlayer.src = '';
            videoPlayer.load();
        }
        if (editActressRow) editActressRow.style.display = 'none';
        if (overlay) overlay.classList.add('active');

        try {
            const res = await fetch(`${API_URL}/movies/${id}`);
            const movie = await res.json();

            if (movieTitle) movieTitle.textContent = movie.filename;
            if (movieDesignation) movieDesignation.textContent = movie.designation;
            const actressName = movie.girl_name ? String(movie.girl_name).trim() : '';
            if (movieGirl) {
                movieGirl.textContent = actressName || 'Unknown Actress';
                if (actressName) {
                    movieGirl.classList.add('actress-link');
                    movieGirl.dataset.actress = encodeURIComponent(actressName);
                } else {
                    movieGirl.classList.remove('actress-link');
                    movieGirl.removeAttribute('data-actress');
                }
            }
            if (actressInput) actressInput.value = actressName;
            if (movieFeel) movieFeel.textContent = movie.feel ?? '—';
            if (moviePath) moviePath.textContent = movie.path;
            if (feelSlider) feelSlider.value = movie.feel ?? 0;
            if (movieFeel && feelSlider) movieFeel.textContent = feelSlider.value;

            if (tagCloud) {
                tagCloud.innerHTML = '';
                if (movie.tags && movie.tags.length) {
                    movie.tags.forEach(tag => {
                        const tagEl = document.createElement('span');
                        tagEl.className = 'tag';
                        tagEl.textContent = tag.name;
                        tagCloud.appendChild(tagEl);
                    });
                } else {
                    tagCloud.innerHTML = '<span style="color: #666; font-size: 0.8rem">No Tags</span>';
                }
            }

            originalTagIds = new Set();
            editingTagIds = new Set();
            if (movie.tags && Array.isArray(movie.tags)) {
                movie.tags.forEach(t => {
                    const idVal = typeof t === 'object' ? t.id : t;
                    if (idVal) {
                        originalTagIds.add(idVal);
                        editingTagIds.add(idVal);
                    }
                });
            }
            if (editTagsArea && tagCloud) {
                editTagsArea.style.display = 'none';
                tagCloud.style.display = 'flex';
                if (editTagsBtn) {
                    editTagsBtn.innerHTML =
                        '<i data-lucide="edit-2" style="width: 14px; height: 14px; margin-right: 4px;"></i> Edit';
                }
            }

            if (videoPlayer) {
                if (videoPlayer) {
                    videoPlayer.src = `${API_URL}/movies/${id}/stream`;
                    videoPlayer.load();
                }
                bindCustomProgressToVideo();
            }
            if (window.lucide) lucide.createIcons();
        } catch (e) {
            console.error('Error fetching details:', e);
        }
    }

    function formatTime(seconds) {
        if (!Number.isFinite(seconds) || seconds < 0) return '0:00';
        const s = Math.floor(seconds);
        const m = Math.floor(s / 60);
        const r = s % 60;
        return `${m}:${String(r).padStart(2, '0')}`;
    }

    function clamp(v, min, max) {
        return Math.max(min, Math.min(max, v));
    }

    function getBarPercentFromEvent(e) {
        if (!customProgressBar) return 0;
        const rect = customProgressBar.getBoundingClientRect();
        const x = clamp(e.clientX - rect.left, 0, rect.width);
        return rect.width > 0 ? (x / rect.width) : 0;
    }

    function bindCustomProgressToVideo() {
        if (!videoPlayer || !customProgressBar) return;

        const updateTimeRow = () => {
            const cur = videoPlayer.currentTime || 0;
            const dur = videoPlayer.duration || 0;
            if (customTimeCurrent) customTimeCurrent.textContent = formatTime(cur);
            if (customTimeDuration) customTimeDuration.textContent = formatTime(dur);
        };

        const updatePlayed = () => {
            const cur = videoPlayer.currentTime || 0;
            const dur = videoPlayer.duration || 0;
            const pct = dur > 0 ? (cur / dur) * 100 : 0;
            if (customProgressPlayed) customProgressPlayed.style.width = `${pct}%`;
            if (customProgressHandle) customProgressHandle.style.left = `${pct}%`;
            updateTimeRow();
        };

        const updateBuffered = () => {
            const dur = videoPlayer.duration || 0;
            if (!dur || !videoPlayer.buffered || videoPlayer.buffered.length === 0) {
                if (customProgressBuffered) customProgressBuffered.style.width = '0%';
                return;
            }
            let end = 0;
            for (let i = 0; i < videoPlayer.buffered.length; i++) {
                end = Math.max(end, videoPlayer.buffered.end(i));
            }
            const pct = (end / dur) * 100;
            if (customProgressBuffered) customProgressBuffered.style.width = `${clamp(pct, 0, 100)}%`;
        };

        const seekToPercent = (pct) => {
            const dur = videoPlayer.duration || 0;
            if (!dur) return;
            videoPlayer.currentTime = clamp(pct, 0, 1) * dur;
        };

        let primePreviewAt = null;
        videoPlayer.onloadedmetadata = () => {
            if (customProgress) customProgress.style.display = 'block';
            updateTimeRow();
            updatePlayed();
            updateBuffered();
            if (primePreviewAt) {
                const dur = videoPlayer.duration || 0;
                const t = dur ? Math.min(0.1, Math.max(0, dur - 0.1)) : 0;
                primePreviewAt(t);
            }
        };
        videoPlayer.ontimeupdate = () => {
            if (!isScrubbing) updatePlayed();
        };
        videoPlayer.onprogress = updateBuffered;

        customProgressBar.onpointerdown = (e) => {
            isScrubbing = true;
            try { customProgressBar.setPointerCapture(e.pointerId); } catch (_) {}
            const pct = getBarPercentFromEvent(e);
            if (customProgressPlayed) customProgressPlayed.style.width = `${pct * 100}%`;
            if (customProgressHandle) customProgressHandle.style.left = `${pct * 100}%`;
            seekToPercent(pct);
        };
        customProgressBar.onpointermove = (e) => {
            const pct = getBarPercentFromEvent(e);
            if (isScrubbing) {
                if (customProgressPlayed) customProgressPlayed.style.width = `${pct * 100}%`;
                if (customProgressHandle) customProgressHandle.style.left = `${pct * 100}%`;
                seekToPercent(pct);
            }
        };
        const stopScrub = () => {
            isScrubbing = false;
        };
        customProgressBar.onpointerup = stopScrub;
        customProgressBar.onpointercancel = stopScrub;

        // Hover preview
        if (customPreview && customPreviewCanvas && customPreviewTime) {
            const ctx = customPreviewCanvas.getContext('2d');
            const previewCache = new Map();
            let previewAbort = null;

            const getCacheKey = (movieId, t, w) => `${movieId}:${t.toFixed(1)}:${w}`;
            const setCache = (key, value) => {
                previewCache.set(key, value);
                if (previewCache.size > 200) {
                    const firstKey = previewCache.keys().next().value;
                    const first = previewCache.get(firstKey);
                    if (first && first.url) URL.revokeObjectURL(first.url);
                    previewCache.delete(firstKey);
                }
            };

            const drawImageToCanvas = (img) => {
                if (!ctx) return;
                try {
                    ctx.drawImage(img, 0, 0, customPreviewCanvas.width, customPreviewCanvas.height);
                } catch (_) {}
            };

            const requestPreviewAt = async (timeSec) => {
                if (!ctx || !currentMovieId) return;
                const dur = videoPlayer.duration || 0;
                if (!dur) return;
                const t = clamp(timeSec, 0, Math.max(0, dur - 0.01));
                const token = ++previewToken;
                const rounded = Math.round(t * 5) / 5;
                const w = customPreviewCanvas.width;
                const cacheKey = getCacheKey(currentMovieId, rounded, w);

                const cached = previewCache.get(cacheKey);
                if (cached && cached.bitmap) {
                    drawImageToCanvas(cached.bitmap);
                    return;
                }

                if (previewAbort) previewAbort.abort();
                previewAbort = new AbortController();

                const url = `${API_URL}/movies/${currentMovieId}/preview?t=${rounded}&w=${w}`;
                try {
                    const res = await fetch(url, { signal: previewAbort.signal });
                    if (!res.ok) return;
                    const blob = await res.blob();
                    if (token !== previewToken) return;

                    if (typeof createImageBitmap === 'function') {
                        const bitmap = await createImageBitmap(blob);
                        if (token !== previewToken) return;
                        setCache(cacheKey, { bitmap });
                        drawImageToCanvas(bitmap);
                        return;
                    }

                    const img = new Image();
                    const objectUrl = URL.createObjectURL(blob);
                    img.onload = () => {
                        URL.revokeObjectURL(objectUrl);
                        if (token !== previewToken) return;
                        setCache(cacheKey, { bitmap: img });
                        drawImageToCanvas(img);
                    };
                    img.onerror = () => {
                        URL.revokeObjectURL(objectUrl);
                    };
                    img.src = objectUrl;
                } catch (_) {}
            };

            let hoverRaf = 0;
            let lastPreviewTime = -1;
            let previewInFlight = false;
            let queuedPreviewTime = null;
            const queuePreviewAt = (timeSec) => {
                queuedPreviewTime = timeSec;
                if (previewInFlight) return;
                const run = async () => {
                    if (queuedPreviewTime == null) return;
                    const t = queuedPreviewTime;
                    queuedPreviewTime = null;
                    previewInFlight = true;
                    await requestPreviewAt(t);
                    previewInFlight = false;
                    if (queuedPreviewTime != null) run();
                };
                run();
            };
            primePreviewAt = queuePreviewAt;

            customProgressBar.onmousemove = (e) => {
                const dur = videoPlayer.duration || 0;
                if (!dur) return;
                const rect = customProgressBar.getBoundingClientRect();
                const x = clamp(e.clientX - rect.left, 0, rect.width);
                const pct = rect.width > 0 ? (x / rect.width) : 0;
                const t = pct * dur;

                customPreview.style.display = 'block';
                // Clamp preview tooltip inside bar bounds (tooltip ~176px wide).
                const half = 88;
                const clampedX = clamp(x, half, Math.max(half, rect.width - half));
                customPreview.style.left = `${clampedX}px`;
                customPreviewTime.textContent = formatTime(t);

                if (hoverRaf) cancelAnimationFrame(hoverRaf);
                hoverRaf = requestAnimationFrame(() => {
                    if (Math.abs(t - lastPreviewTime) < 0.2) return;
                    lastPreviewTime = t;
                    queuePreviewAt(t);
                });
            };
            customProgressBar.onmouseleave = () => {
                customPreview.style.display = 'none';
            };
        }

        updateTimeRow();
        updatePlayed();
        updateBuffered();
    }

    async function triggerSingleAutoTag() {
        if (!currentMovieId) return;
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
            const res = await fetch(`${API_URL}/movies/${currentMovieId}/auto-tag?${params.toString()}`, { method: 'POST' });
            if (!res.ok) {
                const msg = await res.json().catch(() => ({}));
                throw new Error(msg.detail || 'Failed to start auto-tag');
            }

            singleTaskPollingInterval = setInterval(async () => {
                if (!currentMovieId) return;
                try {
                    const sres = await fetch(`${API_URL}/movies/${currentMovieId}/auto-tag-status`);
                    if (!sres.ok) return;
                    const status = await sres.json().catch(() => ({}));
                    if (status.is_running) {
                        if (progressText) progressText.textContent = status.details || 'Auto-tagging...';
                    } else {
                        clearSingleTaskPolling();
                        if (progressFooter) progressFooter.style.display = 'none';
                        openDetail(currentMovieId);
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
        if (!currentMovieId) return;
        clearSingleTaskPolling();
        try {
            if (progressFooter) {
                progressFooter.style.display = 'block';
                if (progressBarFill) progressBarFill.style.width = '0%';
                if (progressText) progressText.textContent = 'Generating thumbnail (single)...';
                if (progressCount) progressCount.textContent = '';
            }

            const res = await fetch(`${API_URL}/movies/${currentMovieId}/generate-thumbnail?force=true`, { method: 'POST' });
            if (!res.ok) {
                const msg = await res.json().catch(() => ({}));
                throw new Error(msg.detail || 'Failed to start thumbnail generation');
            }

            singleTaskPollingInterval = setInterval(async () => {
                if (!currentMovieId) return;
                try {
                    const sres = await fetch(`${API_URL}/movies/${currentMovieId}/thumbnail-generation-status`);
                    if (!sres.ok) return;
                    const status = await sres.json().catch(() => ({}));
                    if (status.is_running) {
                        if (progressText) progressText.textContent = status.details || 'Generating thumbnail...';
                    } else {
                        clearSingleTaskPolling();
                        if (progressFooter) progressFooter.style.display = 'none';
                        fetchMovies(true);
                    }
                } catch (_) {}
            }, 1200);
        } catch (e) {
            clearSingleTaskPolling();
            if (progressFooter) progressFooter.style.display = 'none';
            alert(e.message || 'Thumbnail generation failed');
        }
    }

    function formatOptimizeStatus(status, prefix) {
        const actionLabels = {
            transcode: 'Transcoding',
            faststart: 'Faststart remux',
        };
        const action = status && status.action ? actionLabels[status.action] || status.action : '';
        const details = status && status.details ? status.details : '';
        const lines = [];
        if (prefix) {
            lines.push(status && status.stop_requested ? `${prefix}: Stop requested` : prefix);
        }
        if (status && status.tasks && typeof status.tasks === 'object') {
            const taskLines = Object.values(status.tasks);
            if (taskLines.length > 0) {
                taskLines.forEach((line) => {
                    if (line) lines.push(`- ${line}`);
                });
                return lines.join('\n');
            }
        }
        if (details && action) {
            lines.push(`${action} - ${details}`);
        } else if (details) {
            lines.push(details);
        } else if (action) {
            lines.push(action);
        } else {
            lines.push('Working...');
        }
        return lines.join('\n');
    }

    function startOptimizePolling() {
        clearOptimizePolling();
        if (progressFooter) {
            progressFooter.style.display = 'block';
            if (progressBarFill) progressBarFill.style.width = '0%';
            if (progressText) progressText.textContent = 'Optimize: Starting...';
            if (progressCount) progressCount.textContent = '';
        }
        optimizePollingInterval = setInterval(async () => {
            if (!currentMovieId) return;
            try {
                const sres = await fetch(`${API_URL}/movies/${currentMovieId}/optimize-status`);
                if (!sres.ok) return;
                const status = await sres.json().catch(() => ({}));
                if (status.is_running) {
                    if (progressText) progressText.textContent = formatOptimizeStatus(status, 'Optimize');
                } else {
                    clearOptimizePolling();
                    if (progressFooter) progressFooter.style.display = 'none';
                    if (status && status.ok) {
                        openDetail(currentMovieId);
                    } else if (status && status.details) {
                        alert(status.details);
                    }
                }
            } catch (_) {}
        }, 1200);
    }

    async function triggerSingleOptimize() {
        if (!currentMovieId) return;
        clearOptimizePolling();
        try {
            if (videoPlayer) {
                videoPlayer.pause();
                videoPlayer.src = '';
                videoPlayer.load();
            }
            startOptimizePolling();
            const res = await fetch(`${API_URL}/movies/${currentMovieId}/optimize`, { method: 'POST' });
            if (!res.ok) {
                const msg = await res.json().catch(() => ({}));
                throw new Error(msg.detail || 'Failed to start optimize');
            }
        } catch (e) {
            clearOptimizePolling();
            if (progressFooter) progressFooter.style.display = 'none';
            alert(e.message || 'Optimize failed');
        }
    }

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
        if (!currentMovieId) return;
        if (singleCheckBtn) {
            singleCheckBtn.disabled = true;
            singleCheckBtn.textContent = 'Checking...';
        }
        if (diagnoseInfo) diagnoseInfo.textContent = 'Checking...';
        if (diagnoseIssues) diagnoseIssues.innerHTML = '';
        openDiagnoseModal();

        try {
            const res = await fetch(`${API_URL}/movies/${currentMovieId}/diagnose`);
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
        if (!currentMovieId) return;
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
            const res = await fetch(`${API_URL}/movies/${currentMovieId}?delete_file=true`, {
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

    async function triggerAutoActress(event) {
        if (event) {
            event.preventDefault();
            event.stopPropagation();
        }
        if (window.__autoActressBusy) return;
        window.__autoActressBusy = true;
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
            window.__autoActressBusy = false;
        }
    }

    async function triggerSingleAutoActress() {
        if (!currentMovieId) return;
        clearSingleTaskPolling();
        try {
            if (progressFooter) {
                progressFooter.style.display = 'block';
                if (progressBarFill) progressBarFill.style.width = '0%';
                if (progressText) progressText.textContent = 'Auto filling actress...';
                if (progressCount) progressCount.textContent = '';
            }
            const res = await fetch(`${API_URL}/movies/${currentMovieId}/auto-actress?use_web=true`, { method: 'POST' });
            if (!res.ok) {
                const msg = await res.json().catch(() => ({}));
                throw new Error(msg.detail || 'Failed to start auto actress');
            }
            singleTaskPollingInterval = setInterval(async () => {
                if (!currentMovieId) return;
                try {
                    const sres = await fetch(`${API_URL}/movies/${currentMovieId}/auto-actress-status`);
                    if (!sres.ok) return;
                    const status = await sres.json().catch(() => ({}));
                    if (status.is_running) {
                        if (progressText) progressText.textContent = status.details || 'Auto filling actress...';
                    } else {
                        clearSingleTaskPolling();
                        if (progressFooter) progressFooter.style.display = 'none';
                        openDetail(currentMovieId);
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
        if (optimizePollingInterval) {
            clearInterval(optimizePollingInterval);
            optimizePollingInterval = null;
        }
    }

    function clearSingleTaskPolling() {
        if (singleTaskPollingInterval) {
            clearInterval(singleTaskPollingInterval);
            singleTaskPollingInterval = null;
        }
    }

    function closeOverlay() {
        if (overlay) overlay.classList.remove('active');
        clearSingleTaskPolling();
        if (editActressRow) editActressRow.style.display = 'none';
        if (customPreview) customPreview.style.display = 'none';
        if (videoPlayer) {
            videoPlayer.pause();
            videoPlayer.src = '';
            videoPlayer.load();
        }
    }

    if (closeBtn) closeBtn.onclick = closeOverlay;
    if (overlay) {
        overlay.onclick = e => {
            if (e.target === overlay) closeOverlay();
        };
    }

    // Toggle previews
    const togglePreviewsBtn = document.getElementById('togglePreviewsBtn');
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
    const backToTopBtn = document.getElementById('backToTopBtn');
    if (backToTopBtn) {
        window.addEventListener('scroll', () => {
            if (window.scrollY > 300) backToTopBtn.classList.add('visible');
            else backToTopBtn.classList.remove('visible');
        });
        backToTopBtn.onclick = () => window.scrollTo({ top: 0, behavior: 'smooth' });
    }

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

    if (progressStopBtn) progressStopBtn.addEventListener('click', stopCurrentTask);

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
                    <button class="delete-tag-btn" onclick="deleteTag(${tagId}, '${tagName}')" ${!tagId ? 'disabled' : ''}>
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

    window.deleteTag = async (id, name) => {
        if (!confirm(`Delete tag "${name}"? This cannot be undone.`)) return;
        try {
            const res = await fetch(`${API_URL}/movies/tags/${id}`, { method: 'DELETE' });
            if (!res.ok) throw new Error('Failed to delete');
            renderManageTagsList();
        } catch (e) {
            alert('Error deleting tag');
        }
    };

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
                await renderEditTags(currentMovieId);
                if (window.lucide) lucide.createIcons();
                return;
            }

            // Save changes
            editTagsBtn.disabled = true;
            editTagsBtn.textContent = 'Saving...';
            try {
                const toAdd = [...editingTagIds].filter(id => !originalTagIds.has(id));
                const toRemove = [...originalTagIds].filter(id => !editingTagIds.has(id));

                const promises = [];
                toAdd.forEach(tagId => {
                    promises.push(fetch(`${API_URL}/movies/${currentMovieId}/tags?tag_id=${tagId}`, { method: 'POST' }));
                });
                toRemove.forEach(tagId => {
                    promises.push(fetch(`${API_URL}/movies/${currentMovieId}/tags/${tagId}`, { method: 'DELETE' }));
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
            if (currentMovieId) openDetail(currentMovieId);
        };
    }

    async function renderEditTags(movieId) {
        if (!movieId || !editTagsList) return;
        editTagsList.innerHTML = 'Loading...';
        try {
            const tagsRes = await fetch(`${API_URL}/movies/tags`);
            const allTags = await tagsRes.json();

            const movieRes = await fetch(`${API_URL}/movies/${movieId}`);
            const movie = await movieRes.json();

            originalTagIds = new Set();
            editingTagIds = new Set();

            if (movie.tags && Array.isArray(movie.tags)) {
                movie.tags.forEach(t => {
                    const idVal = typeof t === 'object' ? t.id : t;
                    if (idVal) {
                        originalTagIds.add(idVal);
                        editingTagIds.add(idVal);
                    }
                });
            }

            editTagsList.innerHTML = '';
            allTags.forEach(tag => {
                const tagName = typeof tag === 'object' ? tag.name : tag;
                const tagId = typeof tag === 'object' ? tag.id : null;
                const chip = document.createElement('div');
                chip.className = `edit-tag-chip ${tagId && editingTagIds.has(tagId) ? 'active' : ''}`;
                chip.textContent = tagName;
                if (tagId) {
                    chip.onclick = () => {
                        if (editingTagIds.has(tagId)) {
                            editingTagIds.delete(tagId);
                            chip.classList.remove('active');
                        } else {
                            editingTagIds.add(tagId);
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
            const faststartParam = autoFaststartAfterImport && autoFaststartAfterImport.checked;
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
                    faststart: faststartParam ? 'true' : 'false',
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
                if (faststartParam) pollFaststartBatchStatus();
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

    // Thumbnail generation trigger and progress bar
    function pollGenerationStatus() {
        if (pollingInterval) return;
        if (progressFooter) progressFooter.style.display = 'block';
        pollingInterval = setInterval(async () => {
            try {
                const res = await fetch(`${API_URL}/movies/generation-status`);
                const status = await res.json();
                if (status.is_running) {
                    setProgressTask('thumbnails');
                    const percent = status.total > 0 ? (status.current / status.total) * 100 : 0;
                    if (progressBarFill) progressBarFill.style.width = `${percent}%`;
                    if (progressText) {
                        progressText.textContent = status.stop_requested
                            ? 'Stop requested. Waiting for current file...'
                            : status.details;
                    }
                    if (progressCount) progressCount.textContent = `${status.current}/${status.total}`;
                } else {
                    clearInterval(pollingInterval);
                    pollingInterval = null;
                    if (progressFooter) progressFooter.style.display = 'none';
                    setProgressTask(null);
                    fetchMovies(true);
                }
            } catch (e) {
                console.error('Polling error', e);
            }
        }, 1500);
    }

    function pollAutoTagStatus() {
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

    // Resume polling if a task is already running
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
        if (window.__autoTagBusy) {
            console.log('Auto tag already starting/running');
            return;
        }
        window.__autoTagBusy = true;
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
            window.__autoTagBusy = false;
        } catch (e) {
            console.error(e);
            alert(e.message || 'Auto tag failed');
            if (progressFooter) progressFooter.style.display = 'none';
            setProgressTask(null);
            window.__autoTagBusy = false;
        }
    }

    function pollFaststartBatchStatus() {
        if (window.__faststartPolling) return;
        window.__faststartPolling = true;
        if (progressFooter) progressFooter.style.display = 'block';
        const interval = setInterval(async () => {
            try {
                const res = await fetch(`${API_URL}/movies/optimize/batch-status`);
                const status = await res.json();
                if (status.is_running) {
                    setProgressTask('optimize_batch');
                    const percent = status.total > 0 ? (status.current / status.total) * 100 : 0;
                    if (progressBarFill) progressBarFill.style.width = `${percent}%`;
                    if (progressText) progressText.textContent = formatOptimizeStatus(status, 'Batch optimize');
                    if (progressCount) progressCount.textContent = `${status.current}/${status.total}`;
                } else {
                    clearInterval(interval);
                    window.__faststartPolling = false;
                    if (progressFooter) progressFooter.style.display = 'none';
                    setProgressTask(null);
                }
            } catch (e) {
                console.error('Optimize batch polling error', e);
            }
        }, 1500);
    }

    async function triggerFaststartBatch(event) {
        if (event) {
            event.preventDefault();
            event.stopPropagation();
        }
        if (window.__faststartBatchBusy) return;
        window.__faststartBatchBusy = true;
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
            window.__faststartBatchBusy = false;
        }
    }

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

    if (autoTagRetryZeroBtn) {
        autoTagRetryZeroBtn.addEventListener('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            setAutoTagRetryZeroEnabled(!getAutoTagRetryZeroEnabled());
        });
        syncAutoTagRetryZeroButton();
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

    // Expose globally for inline onclick fallback
    window.triggerGenerateThumbnails = triggerGenerateThumbnails;
    window.triggerAutoTag = triggerAutoTag;
    window.triggerFaststartBatch = triggerFaststartBatch;

    if (genThumbsBtn) {
        genThumbsBtn.addEventListener('click', triggerGenerateThumbnails);
    } else {
        console.warn('genThumbsBtn not found in DOM');
    }

    if (singleAutoTagBtn) singleAutoTagBtn.addEventListener('click', triggerSingleAutoTag);
    if (singleGenThumbBtn) singleGenThumbBtn.addEventListener('click', triggerSingleGenerateThumbnail);
    if (singleOptimizeBtn) singleOptimizeBtn.addEventListener('click', triggerSingleOptimize);
    if (singleAutoActressBtn) singleAutoActressBtn.addEventListener('click', triggerSingleAutoActress);
    if (singleCheckBtn) singleCheckBtn.addEventListener('click', triggerSingleDiagnose);
    if (singleDeleteBtn) singleDeleteBtn.addEventListener('click', openDeleteConfirm);
    if (deleteConfirmBtn) deleteConfirmBtn.addEventListener('click', confirmSingleDelete);
    if (deleteCancelBtn) deleteCancelBtn.addEventListener('click', closeDeleteConfirm);
    if (deleteConfirmModal) {
        deleteConfirmModal.addEventListener('click', (e) => {
            if (e.target === deleteConfirmModal) closeDeleteConfirm();
        });
    }
    if (diagnoseCloseBtn) diagnoseCloseBtn.addEventListener('click', closeDiagnoseModal);
    if (diagnoseModal) {
        diagnoseModal.addEventListener('click', (e) => {
            if (e.target === diagnoseModal) closeDiagnoseModal();
        });
    }

    if (autoActressBtn) autoActressBtn.addEventListener('click', triggerAutoActress);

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

    async function saveActress() {
        if (!currentMovieId || !actressInput) return;
        const name = actressInput.value.trim();
        if (saveActressBtn) {
            saveActressBtn.disabled = true;
            saveActressBtn.textContent = 'Saving...';
        }
        try {
            const res = await fetch(`${API_URL}/movies/${currentMovieId}/actress`, {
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

    // Keyboard shortcuts (overlay): ArrowLeft/ArrowRight seek +/- 10 seconds.
    document.addEventListener('keydown', (e) => {
        if (!overlay || !overlay.classList.contains('active')) return;
        const active = document.activeElement;
        const isTyping = active && (active.tagName === 'INPUT' || active.tagName === 'TEXTAREA' || active.isContentEditable);
        if (isTyping) return;
        if (!videoPlayer) return;
        if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
            e.preventDefault();
            const delta = e.key === 'ArrowLeft' ? -10 : 10;
            const dur = videoPlayer.duration || 0;
            const next = (videoPlayer.currentTime || 0) + delta;
            videoPlayer.currentTime = dur ? clamp(next, 0, dur) : Math.max(0, next);
        }
    });

    // Initial load
    fetchMovies(true);
});
