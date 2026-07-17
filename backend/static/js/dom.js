// Central registry of static DOM element references.
//
// ES modules with `type="module"` are deferred, so the document is fully parsed
// before any module body runs — every getElementById below resolves at load
// time exactly as the original DOMContentLoaded handler did. Feature modules
// import only the nodes they touch; function bodies then reference the same
// identifiers they always did (this is what keeps the split a pure move).

// Core list / toolbar
export const movieGrid = document.getElementById('movieGrid');
export const loading = document.getElementById('loading');
export const sentinel = document.getElementById('sentinel');
export const searchInput = document.getElementById('searchInput');
export const searchClearBtn = document.getElementById('searchClearBtn');
export const sortSelect = document.getElementById('sortSelect');
export const filterBtn = document.getElementById('filterBtn');
export const filterModal = document.getElementById('filterModal');
export const filterTagList = document.getElementById('filterTagList');
export const clearFiltersBtn = document.getElementById('clearFiltersBtn');
export const applyFiltersBtn = document.getElementById('applyFiltersBtn');

// Detail view
export const overlay = document.getElementById('overlay');
export const closeBtn = document.getElementById('closeBtn');
export const videoPlayer = document.getElementById('videoPlayer');
export const videoWrapper = document.getElementById('videoWrapper');
export const playerStatusPanel = document.getElementById('playerStatusPanel');
export const playerStatusTitle = document.getElementById('playerStatusTitle');
export const playerStatusDetail = document.getElementById('playerStatusDetail');
export const playerStatusJobs = document.getElementById('playerStatusJobs');
export const playerStatusError = document.getElementById('playerStatusError');
export const customProgress = document.getElementById('customProgress');
export const customProgressBar = document.getElementById('customProgressBar');
export const customProgressBuffered = document.getElementById('customProgressBuffered');
export const customProgressPlayed = document.getElementById('customProgressPlayed');
export const customProgressHandle = document.getElementById('customProgressHandle');
export const customTimeCurrent = document.getElementById('customTimeCurrent');
export const customTimeDuration = document.getElementById('customTimeDuration');
export const customPreview = document.getElementById('customPreview');
export const customPreviewCanvas = document.getElementById('customPreviewCanvas');
export const customPreviewTime = document.getElementById('customPreviewTime');
export const movieTitle = document.getElementById('movieTitle');
export const movieDesignation = document.getElementById('movieDesignation');
export const movieGirl = document.getElementById('movieGirl');
export const movieFeel = document.getElementById('movieFeel');
export const moviePath = document.getElementById('moviePath');
export const editActressBtn = document.getElementById('editActressBtn');
export const editActressRow = document.getElementById('editActressRow');
export const actressInput = document.getElementById('actressInput');
export const saveActressBtn = document.getElementById('saveActressBtn');
export const cancelActressBtn = document.getElementById('cancelActressBtn');
export const tagCloud = document.getElementById('tagCloud');
export const editTagsBtn = document.getElementById('editTagsBtn');
export const editTagsArea = document.getElementById('editTagsArea');
export const editTagsList = document.getElementById('editTagsList');
export const feelSlider = document.getElementById('feelSlider');
export const saveFeelBtn = document.getElementById('saveFeelBtn');
export const singleAutoTagBtn = document.getElementById('singleAutoTagBtn');
export const singleGenThumbBtn = document.getElementById('singleGenThumbBtn');
export const singleOptimizeBtn = document.getElementById('singleOptimizeBtn');
export const singleAutoActressBtn = document.getElementById('singleAutoActressBtn');
export const singleCheckBtn = document.getElementById('singleCheckBtn');
export const singleDeleteBtn = document.getElementById('singleDeleteBtn');

// Tag management modal
export const manageTagsBtn = document.getElementById('manageTagsBtn');
export const manageTagsModal = document.getElementById('manageTagsModal');
export const settingsBtn = document.getElementById('settingsBtn');
export const settingsModal = document.getElementById('settingsModal');
export const settingsCloseBtn = document.getElementById('settingsCloseBtn');
export const settingsSaveBtn = document.getElementById('settingsSaveBtn');
export const optimizeWorkersInput = document.getElementById('optimizeWorkersInput');
export const useSsdTmpCheckbox = document.getElementById('useSsdTmpCheckbox');
export const ssdTmpDirInput = document.getElementById('ssdTmpDirInput');
export const closeManageTagsBtn = document.getElementById('closeManageTagsBtn');
export const manageTagsList = document.getElementById('manageTagsList');
export const newTagInput = document.getElementById('newTagInput');
export const createTagBtn = document.getElementById('createTagBtn');
export const deleteConfirmModal = document.getElementById('deleteConfirmModal');
export const deleteConfirmBtn = document.getElementById('deleteConfirmBtn');
export const deleteCancelBtn = document.getElementById('deleteCancelBtn');
export const deleteConfirmTitle = document.getElementById('deleteConfirmTitle');
export const diagnoseModal = document.getElementById('diagnoseModal');
export const diagnoseInfo = document.getElementById('diagnoseInfo');
export const diagnoseIssues = document.getElementById('diagnoseIssues');
export const diagnoseCloseBtn = document.getElementById('diagnoseCloseBtn');

// Import modal
export const importBtn = document.getElementById('importBtn');
export const importModal = document.getElementById('importModal');
export const closeImportModalBtn = document.getElementById('closeImportModalBtn');
export const startImportBtn = document.getElementById('startImportBtn');
export const importPathInput = document.getElementById('importPathInput');
export const importStatus = document.getElementById('importStatus');
export const browseFolderBtn = document.getElementById('browseFolderBtn');
export const autoGenerateThumbnails = document.getElementById('autoGenerateThumbnails');
export const autoTagAfterImport = document.getElementById('autoTagAfterImport');
export const autoProcessAfterImport = document.getElementById('autoProcessAfterImport');

// Thumbnail generation / automation controls
export const genThumbsBtn = document.getElementById('genThumbsBtn');
export const autoTagBtn = document.getElementById('autoTagBtn');
export const autoTagRetryZeroBtn = document.getElementById('autoTagRetryZeroBtn');
export const autoActressBtn = document.getElementById('autoActressBtn');
export const toolbarDropdown = document.getElementById('toolbarDropdown');
export const toolbarToggle = document.getElementById('toolbarToggle');
export const faststartBatchBtn = document.getElementById('faststartBatchBtn');
export const progressFooter = document.getElementById('progressFooter');
export const progressText = document.getElementById('progressText');
export const progressBarFill = document.getElementById('progressBarFill');
export const progressCount = document.getElementById('progressCount');
export const progressStopBtn = document.getElementById('progressStopBtn');

// View toggles (looked up mid-file in the original)
export const togglePreviewsBtn = document.getElementById('togglePreviewsBtn');
export const backToTopBtn = document.getElementById('backToTopBtn');
