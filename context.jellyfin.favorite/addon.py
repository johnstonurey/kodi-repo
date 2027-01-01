import glob
import json
import os
import re
import sqlite3
import sys
import urllib.request
import xbmc
import xbmcgui
import xbmcvfs

SUPPORTED_TYPES = ("movie", "tvshow", "episode")
CACHE_PROP = "context.jellyfin.favorite.creds"
CONTAINERS_PROP = "context.jellyfin.favorite.containers"

JF_TYPE_MAP = {
    "movie": ("Movie", "movie"),
    "tvshow": ("Series", "tvshow"),
    "episode": ("Episode", "episode"),
}

def discover_skin_containers():
    win = xbmcgui.Window(10000)
    cached = win.getProperty(CONTAINERS_PROP)
    if cached:
        try:
            return json.loads(cached)
        except Exception:
            pass

    ids = set()
    skin_xml_dir = xbmcvfs.translatePath("special://skin/xml/")
    pattern = re.compile(r"<control\b[^>]*\btype=[\"\x27](?:list|panel|fixedlist|wraplist)[\"\x27][^>]*\bid=[\"\x27](\d+)[\"\x27]|<control\b[^>]*\bid=[\"\x27](\d+)[\"\x27][^>]*\btype=[\"\x27](?:list|panel|fixedlist|wraplist)[\"\x27]", re.IGNORECASE)
    for xml_file in glob.glob(os.path.join(skin_xml_dir, "*.xml")):
        try:
            with open(xml_file, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            for m in pattern.finditer(content):
                cid = m.group(1) or m.group(2)
                if cid and int(cid) > 0:
                    ids.add(int(cid))
        except Exception:
            continue

    result = sorted(ids)
    win.setProperty(CONTAINERS_PROP, json.dumps(result))
    return result

def get_focused_home_widget_id():
    for cid in discover_skin_containers():
        if xbmc.getCondVisibility(f"Window(Home).Control.HasFocus({cid})"):
            return str(cid)
    try:
        focus_id = xbmcgui.Window(10000).getFocusId()
        if focus_id and focus_id > 0:
            q = f"Window(Home).Container({focus_id}).ListItem.Label"
            val = xbmc.getInfoLabel(q).strip()
            if val and val != q:
                return str(focus_id)
    except Exception:
        pass
    return ""

def get_active_prefixes():
    prefixes = ["Container.ListItem", "ListItem"]
    cur_win = xbmcgui.getCurrentWindowId()
    if cur_win == 10000:
        widget_id = get_focused_home_widget_id()
        if widget_id:
            prefixes.insert(0, f"Window(Home).Container({widget_id}).ListItem")
    elif cur_win == 10025:
        prefixes.extend(["Window(Videos).Container.ListItem", "Window(Videos).ListItem"])
    return prefixes

def get_item_metadata():
    fields = ("DBID", "DBTYPE", "Title", "TVShowTitle", "Year", "Label", "FolderPath", "FileNameAndPath", "Path")
    for pfx in get_active_prefixes():
        data = {"_prefix": pfx}
        for f in fields:
            q = f"{pfx}.{f}"
            val = xbmc.getInfoLabel(q).strip()
            if val and val != q:
                data[f] = val
        if data.get("DBID") or data.get("Label") or data.get("Title") or data.get("FileNameAndPath") or data.get("FolderPath"):
            return data
    return {}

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

def lookup_db_item(kodi_db_id, media_type):
    if not kodi_db_id or not kodi_db_id.isdigit():
        return None, None
    jf_db = os.path.join(xbmcvfs.translatePath("special://database/"), "jellyfin.db")
    if not os.path.exists(jf_db):
        return None, None

    target_types = JF_TYPE_MAP.get(media_type, ())
    try:
        conn = sqlite3.connect(jf_db)
        cur = conn.cursor()
        if target_types:
            placeholders = ",".join("?" for _ in target_types)
            cur.execute(
                f"SELECT jellyfin_id, checksum FROM jellyfin WHERE kodi_id = ? AND (media_type IN ({placeholders}) OR jellyfin_type IN ({placeholders}))",
                (int(kodi_db_id), *target_types, *target_types),
            )
        else:
            cur.execute("SELECT jellyfin_id, checksum FROM jellyfin WHERE kodi_id = ?", (int(kodi_db_id),))
        row = cur.fetchone()
        conn.close()
        if not row:
            return None, None
        jf_id, checksum_raw = row[0], row[1]
        is_fav = None
        if isinstance(checksum_raw, str) and checksum_raw.startswith("{"):
            try:
                is_fav = bool(json.loads(checksum_raw).get("IsFavorite", False))
            except Exception:
                pass
        return jf_id, is_fav
    except Exception as e:
        xbmc.log(f"[context.jellyfin.favorite] DB lookup error: {e}", xbmc.LOGERROR)
        return None, None

def jf_api_request(conn_info, endpoint, method="GET"):
    base = conn_info["url"]
    url = f"{base}{endpoint}"
    token = conn_info["token"]
    headers = {
        "Authorization": f"MediaBrowser Client=\"Kodi\", Device=\"Kodi\", DeviceId=\"context.jellyfin.favorite\", Version=\"2.1.2\", Token=\"{token}\"",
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
    win = xbmcgui.Window(10000)
    clear_state(win)

    cur_win = xbmcgui.getCurrentWindowId()
    meta = get_item_metadata()
    pfx = meta.get("_prefix", "")

    container_folder = xbmc.getInfoLabel("Container.FolderPath").strip()
    paths = [
        container_folder,
        meta.get("FolderPath", ""),
        meta.get("FileNameAndPath", ""),
        meta.get("Path", ""),
    ]

    db_type = meta.get("DBTYPE", "").lower()
    db_id = meta.get("DBID", "")
    title = meta.get("Title") or meta.get("Label") or "Item"

    if not db_id or not db_id.isdigit():
        for p in paths:
            m = re.search(r"videodb://(?:movies|tvshows)/titles/(\d+)", p)
            if m:
                db_id = m.group(1)
                if not db_type:
                    db_type = "tvshow" if "/tvshows/" in p else "movie"
                break

    jf_id, is_fav = lookup_db_item(db_id, db_type) if (db_id and db_type in SUPPORTED_TYPES) else (None, None)
    xbmc.log(
        f"[JF-FAV-TRACE] win={cur_win} pfx={pfx!r} db_type={db_type!r} db_id={db_id!r} title={title!r} folder={container_folder!r} -> jf_id={jf_id!r} is_fav={is_fav!r}",
        xbmc.LOGINFO,
    )

    if cur_win == 10025 and container_folder.startswith("plugin://plugin.video.jellyfin"):
        return

    if db_type not in SUPPORTED_TYPES or not jf_id:
        return

    if is_fav is None:
        conn_info = get_jellyfin_connection()
        if not conn_info:
            return
        try:
            uid = conn_info["user_id"]
            item_info = jf_api_request(conn_info, f"/Users/{uid}/Items/{jf_id}")
            is_fav = bool((item_info.get("UserData") or {}).get("IsFavorite", False))
        except Exception as e:
            win.clearProperty(CACHE_PROP)
            xbmc.log(f"[context.jellyfin.favorite] Check status failed: {e}", xbmc.LOGERROR)
            return

    win.setProperty("Jellyfin.FavLabel", "Remove from Favorites" if is_fav else "Add to Favorites")
    win.setProperty("Jellyfin.FavIsFav", "true" if is_fav else "false")
    win.setProperty("Jellyfin.FavItemId", jf_id)
    win.setProperty("Jellyfin.FavTitle", title)
    win.setProperty("Jellyfin.FavReady", "true")
    if xbmc.getCondVisibility("Window.IsActive(contextmenu)"):
        xbmc.executebuiltin("SetFocus(9001)")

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
        uid = conn_info["user_id"]
        jf_api_request(conn_info, f"/Users/{uid}/FavoriteItems/{jf_id}", method=method)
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
