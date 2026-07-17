"""
Faststart merge — file integration, not a transcode.

Kept as a StatusManager task (see WP1 notes): it integrates already-produced
``.faststart.mp4`` files next to their originals and is unrelated to the
transcode scheduling that moved to the job queue.
"""

import os

from sqlmodel import Session, select

from backend.database import engine
from backend.models import Movie
from backend.services.status_manager import StatusManager
from backend.services.optimize.common import _facade


def faststart_merge_task() -> None:
    sm = StatusManager.get()
    status = sm.faststart_merge
    if status.is_running:
        return

    status.start(processed=0, skipped=0, failed=0, last_error="")

    try:
        with Session(engine) as session:
            movies = session.exec(select(Movie)).all()
            status.total = len(movies)
            if not movies:
                status.details = "No movies to process"
                status.is_running = False
                return

            for idx, movie in enumerate(movies):
                status.current = idx + 1
                path = getattr(movie, "path", "") or ""
                status.details = f"Checking: {os.path.basename(path) or 'unknown'}"
                if not path or not os.path.exists(path):
                    status.skipped += 1
                    continue

                base, ext = os.path.splitext(path)
                ext_lower = ext.lower()
                fast_path = base + ".faststart.mp4"
                if not os.path.exists(fast_path):
                    status.skipped += 1
                    continue

                status.details = f"Replacing: {os.path.basename(path)}"
                try:
                    _facade().recycle_path(path)
                    if ext_lower == ".mp4":
                        os.replace(fast_path, path)
                        status.processed += 1
                    else:
                        new_path = base + ".mp4"
                        os.replace(fast_path, new_path)
                        movie.path = new_path
                        movie.filename = os.path.basename(new_path)
                        session.add(movie)
                        session.commit()
                        status.processed += 1
                except OSError as e:
                    status.failed += 1
                    status.last_error = str(e)
    except Exception as e:
        status.last_error = str(e)
        status.details = f"Error: {e}"
    finally:
        status.is_running = False
        if not status.details.startswith("Error:"):
            status.details = (
                f"Completed (processed {status.processed}, "
                f"skipped {status.skipped}, "
                f"failed {status.failed})"
            )
