import json
import os
import re
import sqlite3
import sys
import urllib.parse
import urllib.request
import xbmc
import xbmcgui
import xbmcvfs

SUPPORTED_TYPES = ("movie", "tvshow", "episode")
CACHE_PROP = "context.jellyfin.favorite.creds"

def log_diag(msg):
    xbmc.log(f"[JF-FAV-DIAG] {msg}", xbmc.LOGINFO)

def dump_diagnostics():
    try:
        cur_win = xbmcgui.getCurrentWindowId()
        cur_dlg = xbmcgui.getCurrentWindowDialogId()
        focused_ctrl = xbmc.getInfoLabel("System.CurrentControlID")
        focused_win = xbmc.getInfoLabel("System.CurrentWindow")
        container_id = xbmc.getInfoLabel("System.CurrentControl")

        log_diag(f"=== CONTEXT MENU OPENED === win={cur_win} ({focused_win}) dlg={cur_dlg} focus_id={focused_ctrl} focus_label={container_id}")

        # Probe standard ListItem, Container.ListItem, and explicit Home window container prefixes
        prefixes = ["ListItem", "Container.ListItem"]
        if focused_ctrl and focused_ctrl.isdigit():
            prefixes.append(f"Container({focused_ctrl}).ListItem")

        fields = [
            "DBID", "DBTYPE", "Title", "Label", "OriginalTitle", "TVShowTitle",
            "Season", "Episode", "Year", "IMDBNumber", "UniqueID(imdb)",
            "UniqueID(tmdb)", "UniqueID(tvdb)", "UniqueID(jellyfin)",
            "FileNameAndPath", "FolderPath", "Path", "FileName",
            "Property(jellyfin_id)", "Property(JellyfinId)", "Property(item_id)",
            "Property(ItemId)", "Property(id)", "Property(DBID)", "Property(widget)"
        ]

        for pfx in prefixes:
            vals = {}
            for f in fields:
                v = xbmc.getInfoLabel(f"{pfx}.{f}").strip()
                if v:
                    vals[f] = v
            log_diag(f"PREFIX [{pfx}]: {json.dumps(vals, ensure_ascii=False)}")

        # Inspect jellyfin.db tables, columns, and sample rows
        jf_db = os.path.join(xbmcvfs.translatePath("special://database/"), "jellyfin.db")
        log_diag(f"jellyfin.db path={jf_db} exists={os.path.exists(jf_db)}")
        if os.path.exists(jf_db):
            conn = sqlite3.connect(jf_db)
            cur = conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tables = [r[0] for r in cur.fetchall()]
            log_diag(f"jellyfin.db tables: {tables}")
            for t in tables:
                cur.execute(f"PRAGMA table_info({t})")
                cols = [(r[1], r[2]) for r in cur.fetchall()]
                cur.execute(f"SELECT COUNT(*) FROM {t}")
                cnt = cur.fetchone()[0]
                cur.execute(f"SELECT * FROM {t} LIMIT 2")
                sample = cur.fetchall()
                log_diag(f"TABLE [{t}] count={cnt} cols={cols} sample={sample}")
            conn.close()
    except Exception as e:
        log_diag(f"Diagnostic dump error: {e}")

def get_info(label):
    val = xbmc.getInfoLabel(f"Container.ListItem.{label}").strip()
    if not val:
        val = xbmc.getInfoLabel(f"ListItem.{label}").strip()
    return val

def get_jellyfin_connection():
    win = xbmcgui.Window(10000)
    cached = win.getProperty(CACHE_PROP)
    if cached:
        try:
            return json.loads(cached)
        except Exception:
            pass

    data_path = xbmcvfs.translatePath("special://profile/addon_data/plugin.video.jellyfin/data.json")
    if not os.path.exists(data_path):
        return None

    try:
        with open(data_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        srv = data.get("Servers", [{}])[0]
        addr = srv.get("address") or srv.get("ManualAddress") or srv.get("LocalAddress")
        user_id = srv.get("UserId")
        token = srv.get("AccessToken")

        for u in srv.get("Users", []):
            if u.get("IsSignedInOffline") or u.get("AccessToken"):
                user_id = u.get("Id") or user_id
                token = u.get("AccessToken") or token
                if u.get("LastActivityDate"):
                    break

        if addr and user_id and token:
            creds = {"url": addr.rstrip("/"), "user_id": user_id, "token": token}
            win.setProperty(CACHE_PROP, json.dumps(creds))
            return creds
    except Exception as e:
        xbmc.log(f"[context.jellyfin.favorite] Failed reading data.json: {e}", xbmc.LOGERROR)
    return None

def get_jellyfin_item_id(kodi_db_id, media_type, path):
    if path and "plugin.video.jellyfin" in path:
        if "?" in path:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
            for key in ("id", "item_id", "itemid", "jellyfin_id"):
                vals = qs.get(key)
                if vals and re.fullmatch(r"[0-9a-fA-F]{32}", vals[0]):
                    return vals[0]
        m = re.search(r"([0-9a-fA-F]{32})", path)
        if m:
            return m.group(1)

    if not kodi_db_id or not kodi_db_id.isdigit():
        return None

    jf_db = os.path.join(xbmcvfs.translatePath("special://database/"), "jellyfin.db")
    if not os.path.exists(jf_db):
        return None

    jf_type_map = {
        "movie": ("Movie", "movie"),
        "tvshow": ("Series", "tvshow"),
        "episode": ("Episode", "episode"),
    }
    target_types = jf_type_map.get(media_type, ())

    try:
        conn = sqlite3.connect(jf_db)
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(jellyfin)")
        cols = [r[1] for r in cur.fetchall()]
        type_col = "media_type" if "media_type" in cols else ("kodi_type" if "kodi_type" in cols else None)

        if type_col and target_types:
            placeholders = ",".join("?" for _ in target_types)
            cur.execute(
                f"SELECT jellyfin_id FROM jellyfin WHERE kodi_id = ? AND {type_col} IN ({placeholders})",
                (int(kodi_db_id), *target_types),
            )
        else:
            cur.execute("SELECT jellyfin_id FROM jellyfin WHERE kodi_id = ?", (int(kodi_db_id),))

        row = cur.fetchone()
        conn.close()
        return row[0] if row else None
    except Exception as e:
        xbmc.log(f"[context.jellyfin.favorite] DB lookup error: {e}", xbmc.LOGERROR)
        return None

def jf_api_request(conn_info, endpoint, method="GET"):
    url = f"{conn_info['url']}{endpoint}"
    token = conn_info["token"]
    headers = {
        "Authorization": f'MediaBrowser Client="Kodi", Device="Kodi", DeviceId="context.jellyfin.favorite", Version="1.3.9", Token="{token}"',
        "X-Emby-Token": token,
        "Accept": "application/json",
    }
    req = urllib.request.Request(url, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=4) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}

def clear_state(win):
    win.clearProperty("Jellyfin.FavReady")
    win.clearProperty("Jellyfin.FavLabel")
    win.clearProperty("Jellyfin.FavIsFav")
    win.clearProperty("Jellyfin.FavItemId")
    win.clearProperty("Jellyfin.FavTitle")

def check_status():
    dump_diagnostics()
    win = xbmcgui.Window(10000)
    clear_state(win)

    db_type = get_info("DBTYPE").lower()
    db_id = get_info("DBID")
    title = get_info("Title") or get_info("Label") or "Item"
    path = get_info("FolderPath") or get_info("FileNameAndPath")

    if not db_id or not db_id.isdigit():
        m = re.search(r"videodb://(?:movies|tvshows)/titles/(\d+)", path)
        if m:
            db_id = m.group(1)
            if not db_type:
                db_type = "tvshow" if "/tvshows/" in path else "movie"

    if db_type not in SUPPORTED_TYPES and "plugin.video.jellyfin" not in path:
        return

    conn_info = get_jellyfin_connection()
    if not conn_info:
        return

    jf_id = get_jellyfin_item_id(db_id, db_type, path)
    if not jf_id:
        return

    try:
        item_info = jf_api_request(conn_info, f"/Users/{conn_info['user_id']}/Items/{jf_id}")
        user_data = item_info.get("UserData") or {}
        is_fav = bool(user_data.get("IsFavorite", False))
        win.setProperty("Jellyfin.FavLabel", "Remove from Favorites" if is_fav else "Add to Favorites")
        win.setProperty("Jellyfin.FavIsFav", "true" if is_fav else "false")
        win.setProperty("Jellyfin.FavItemId", jf_id)
        win.setProperty("Jellyfin.FavTitle", title)
        win.setProperty("Jellyfin.FavReady", "true")
        if xbmc.getCondVisibility("Window.IsActive(contextmenu)"):
            xbmc.executebuiltin("SetFocus(9001)")
    except Exception as e:
        win.clearProperty(CACHE_PROP)
        xbmc.log(f"[context.jellyfin.favorite] Check status failed: {e}", xbmc.LOGERROR)

def toggle_status():
    win = xbmcgui.Window(10000)
    jf_id = win.getProperty("Jellyfin.FavItemId")
    is_fav = win.getProperty("Jellyfin.FavIsFav") == "true"
    title = win.getProperty("Jellyfin.FavTitle") or "Item"

    conn_info = get_jellyfin_connection()
    if not conn_info or not jf_id:
        return

    method = "DELETE" if is_fav else "POST"
    try:
        jf_api_request(conn_info, f"/Users/{conn_info['user_id']}/FavoriteItems/{jf_id}", method=method)
        msg = f"Removed {title} from Favorites" if is_fav else f"Added {title} to Favorites"
        xbmcgui.Dialog().notification("Jellyfin", msg, xbmcgui.NOTIFICATION_INFO, 2500)
    except Exception as e:
        xbmcgui.Dialog().notification("Jellyfin", f"Toggle failed: {e}", xbmcgui.NOTIFICATION_ERROR, 3000)
    finally:
        clear_state(win)

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "check"
    if mode == "toggle":
        toggle_status()
    else:
        check_status()
