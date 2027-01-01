import os
import xbmc
import xbmcvfs

KEYMAP_XML = """<?xml version="1.0" encoding="UTF-8"?>
<keymap>
    <Home>
        <keyboard>
            <select mod="longpress">RunScript(context.jellyfin.favorite)</select>
            <enter mod="longpress">RunScript(context.jellyfin.favorite)</enter>
        </keyboard>
    </Home>
    <Videos>
        <keyboard>
            <select mod="longpress">RunScript(context.jellyfin.favorite)</select>
            <enter mod="longpress">RunScript(context.jellyfin.favorite)</enter>
        </keyboard>
    </Videos>
</keymap>
"""

def ensure_keymap():
    keymap_dir = xbmcvfs.translatePath("special://profile/keymaps/")
    if not os.path.exists(keymap_dir):
        os.makedirs(keymap_dir, exist_ok=True)
    keymap_path = os.path.join(keymap_dir, "jellyfin_favorite.xml")
    
    write_needed = True
    if os.path.exists(keymap_path):
        with open(keymap_path, "r", encoding="utf-8") as f:
            if f.read() == KEYMAP_XML:
                write_needed = False

    if write_needed:
        with open(keymap_path, "w", encoding="utf-8") as f:
            f.write(KEYMAP_XML)
        xbmc.executebuiltin("Action(reloadkeymaps)")
        xbmc.log("[context.jellyfin.favorite] Installed jellyfin_favorite.xml keymap", xbmc.LOGINFO)

if __name__ == "__main__":
    ensure_keymap()
    monitor = xbmc.Monitor()
    while not monitor.abortRequested():
        if monitor.waitForAbort(60):
            break
