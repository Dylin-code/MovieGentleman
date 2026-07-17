// Playability gating panel (T2.5): movies with web_ready === false get a status
// panel instead of a <video> src that is doomed to fail. While the pipeline is
// active it mirrors the movie's jobs and reloads the detail view when they end.

import { state } from './state.js';
import { getMovieStatus } from './utils.js';
import { JobPoller } from './jobs.js';
import { openDetail } from './player.js';
import { fetchMovies } from './movie-list.js';
import {
    playerStatusPanel,
    playerStatusTitle,
    playerStatusDetail,
    playerStatusJobs,
    playerStatusError,
    videoWrapper,
    customProgress,
    overlay,
} from './dom.js';

// Job-queue watcher for the movie currently shown in the status panel.
let playerStatusJobWatch = null;

export function clearPlayerStatusWatch() {
    if (playerStatusJobWatch) {
        JobPoller.unsubscribe(playerStatusJobWatch);
        playerStatusJobWatch = null;
    }
}

export function hidePlayerStatusPanel() {
    if (playerStatusPanel) playerStatusPanel.style.display = 'none';
    if (videoWrapper) videoWrapper.style.display = '';
}

function renderPlayerStatusJobs(jobsForMovie) {
    if (!playerStatusJobs) return;
    if (!jobsForMovie || !jobsForMovie.length) {
        playerStatusJobs.textContent = '';
        return;
    }
    const typeLabels = {
        probe: '格式探測',
        optimize: '轉檔優化',
        faststart: 'Faststart 重封裝',
        thumbnail: '縮圖',
    };
    const stateLabels = { queued: '排隊中', processing: '進行中' };
    playerStatusJobs.textContent = jobsForMovie
        .map(j => {
            const name = typeLabels[j.type] || j.type;
            const extra = j.detail || stateLabels[j.state] || j.state;
            return `${name}:${extra}`;
        })
        .join('\n');
}

export function showPlayerStatusPanel(movie) {
    if (!playerStatusPanel) return;
    const status = getMovieStatus(movie);
    const texts = {
        failed: {
            title: '處理失敗',
            detail: '影片轉換失敗,可點下方 Optimize 重試。',
        },
        processing: {
            title: '影片處理中',
            detail: '正在轉換為瀏覽器可播放的格式,完成後會自動重新載入。',
        },
        queued: {
            title: '排隊等待處理',
            detail: '已排入處理佇列,輪到時會自動開始並更新狀態。',
        },
        blocked: {
            title: '此影片格式瀏覽器無法直接播放',
            detail: '請點下方 Optimize 轉檔為可播格式。',
        },
    };
    const text = texts[status.key] || texts.blocked;
    if (playerStatusTitle) playerStatusTitle.textContent = text.title;
    if (playerStatusDetail) playerStatusDetail.textContent = text.detail;
    if (playerStatusError) {
        playerStatusError.textContent =
            status.key === 'failed' && movie.last_error ? movie.last_error : '';
    }
    renderPlayerStatusJobs([]);
    if (videoWrapper) videoWrapper.style.display = 'none';
    if (customProgress) customProgress.style.display = 'none';
    playerStatusPanel.style.display = 'flex';

    // While the pipeline is active, mirror this movie's jobs in the panel
    // and reload the detail view once they finish.
    if (status.key === 'queued' || status.key === 'processing') {
        watchPlayerStatusJobs(movie.id);
    }
}

function watchPlayerStatusJobs(movieId) {
    clearPlayerStatusWatch();
    let sawJobs = false;
    const watcher = (jobs) => {
        if (state.currentMovieId !== movieId || !overlay || !overlay.classList.contains('active')) {
            JobPoller.unsubscribe(watcher);
            if (playerStatusJobWatch === watcher) playerStatusJobWatch = null;
            return;
        }
        const mine = jobs.filter(j => j.movie_id === movieId);
        if (mine.length) {
            sawJobs = true;
            renderPlayerStatusJobs(mine);
            return;
        }
        JobPoller.unsubscribe(watcher);
        if (playerStatusJobWatch === watcher) playerStatusJobWatch = null;
        if (sawJobs) {
            // Jobs finished — reload state (plays if now ready) + badges.
            openDetail(movieId);
            fetchMovies(true);
        } else if (playerStatusJobs) {
            playerStatusJobs.textContent = '目前沒有進行中的任務。';
        }
    };
    playerStatusJobWatch = watcher;
    JobPoller.subscribe(watcher);
}
