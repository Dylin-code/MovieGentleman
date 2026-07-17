// Entry point. ES modules are deferred, so the DOM is ready by the time this
// runs (replacing the original DOMContentLoaded wrapper). Each feature module
// exposes an init* that attaches its event listeners; main wires them, resumes
// any in-flight background task polling, then loads the first page of movies.

import { initJobs, resumeOnLoad } from './jobs.js';
import { initMovieList, fetchMovies } from './movie-list.js';
import { initPlayer } from './player.js';
import { initSingleActions } from './single-actions.js';
import { initDiagnose } from './diagnose.js';
import { initTags } from './tags.js';
import { initActress } from './actress.js';
import { initSettings } from './settings.js';
import { initImportUi } from './import-ui.js';
import { initAutomation } from './automation.js';
import { initPrefs } from './prefs.js';

initJobs();
initMovieList();
initPlayer();
initSingleActions();
initDiagnose();
initTags();
initActress();
initSettings();
initImportUi();
initAutomation();
initPrefs();

// Resume polling if a task is already running when the page loads.
resumeOnLoad();

// Initial load
fetchMovies(true);
