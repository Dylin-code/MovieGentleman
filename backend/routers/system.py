import tkinter as tk
from tkinter import filedialog
from fastapi import APIRouter
import threading
import os
import logging

router = APIRouter(prefix="/system", tags=["system"])
logger = logging.getLogger("moviegentleman.system")

def open_folder_dialog():
    """Run tkinter dialog in a separate thread context if needed, 
    but for simple script main thread usually works. 
    However, FastAPI runs in threads. Tkinter needs main thread or careful handling.
    We will try basic approach: create root, hide it, ask dir, destroy root.
    """
    try:
        root = tk.Tk()
        root.withdraw()  # Hide the main window
        root.attributes('-topmost', True) # Bring to front
        folder_path = filedialog.askdirectory()
        root.destroy()
        return folder_path
    except Exception as e:
        logger.warning("event=system.pick_folder_failed err=%s", str(e))
        return None

@router.get("/pick-folder")
def pick_folder():
    # Note: Running GUI from a web server thread can be tricky.
    # If this hangs, we might need a dedicated thread or process.
    # For local single-user app on Windows, this often works 'okay'.
    path = open_folder_dialog()
    normalized = os.path.normpath(path) if path else ""
    return {"path": normalized}
