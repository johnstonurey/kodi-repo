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

JF_TYPE_MAP = {
    "movie": ("Movie", "movie"),
    "tvshow": ("Series", "tvshow"),
    "episode": ("Episode", "episode"),
}


def get_active_prefixes():
    prefixes = ["Container.ListItem", "ListItem"]
    cur_win = xbmcgui.getCurrentWindowId()
    if cur_win == 10000:
        home_win = xbmcgui.Window(10000)
        widget_id = home_win.getProperty("fentastic.widget_rating_row").strip()
        if widget_id and widget_id.isdigit():
            prefixes.insert(0, f"Window(Home).Container({widget_id}).ListItem")
        else:
            # Check focused/active FENtastic Home widget container IDs
            for cid in (*range(510, 600), *range(2000, 2300)):
                if xbmc.getCondVisibility(f"Window(Home).Control.HasFocus({cid})"):
                    prefixes.insert(0, f"Window(Home).Container({cid}).ListItem")
                    break
    elif cur_win == 10025:
        prefixes.extend(["Window(Videos).Container.ListItem", "Window(Videos).ListItem"])
    return prefixes


def get_item_metadata():
    fields = ("DBID", "DBTYPE", "Title", "Label", "FolderPath", "FileNameAndPath", "Path")
    for pfx in get_active_prefixes():
        data = {}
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


def lookup_db_jellyfin_id(kodi_db_id, media_type):
    if not kodi_db_id or not kodi_db_id.isdigit():
        return None

    jf_db = os.path.join(xbmcvfs.translatePath("special://database/"), "jellyfin.db")
    if not os.path.exists(jf_db):
        return None

    target_types = JF_TYPE_MAP.get(media_type, ())
    try:
        conn = sqlite3.connect(jf_db)
        cur = conn.cursor()
        if target_types:
            placeholders = ",".join("?" for _ in target_types)
            cur.execute(
                f"SELECT jellyfin_id FROM jellyfin WHERE kodi_id = ? AND (media_type IN ({placeholders}) OR jellyfin_type IN ({placeholders}))",
                (int(kodi_db_id), *target_types, *target_types),
            )
        else:
            cur.execute("SELECT jellyfin_id FROM jellyfin WHERE kodi_id = ?", (int(kodi_db_id),))
        row = cur.fetchone()
        conn.close()
        return row[0] if row else None
    except Exception as e:
        xbmc.log(f"[context.jellyfin.favorite] DB lookup error: {e}", xbmc.LOGERROR)
        return None


def extract_plugin_jellyfin_id(path):
    if not path or "plugin.video.jellyfin" not in path:
        return None
    if "?" in path:
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
        for key in ("id", "item_id", "itemid", "jellyfin_id"):
            vals = qs.get(key)
            if vals and re.fullmatch(r"[0-9a-fA-F]{32}", vals[0]):
                return vals[0]
    # Use the last 32-char hex segment in plugin://plugin.video.jellyfin/<view_id>/<item_id>/
    matches = re.findall(r"([0-9a-fA-F]{32})", path)
    return matches[-1] if matches else None


def get_jellyfin_item_id(kodi_db_id, media_type, paths):
    # 1. Prefer verified jellyfin.db lookup by (kodi_id, media_type)
    jf_id = lookup_db_jellyfin_id(kodi_db_id, media_type)
    if jf_id:
        return jf_id

    # 2. Fallback to plugin:// URL extraction (last 32-char ID, avoiding library view_id)
    for p in paths:
        jf_id = extract_plugin_jellyfin_id(p)
        if jf_id:
            return jf_id
    return None


def jf_api_request(conn_info, endpoint, method="GET"):
    url = f"{conn_info['url']}{endpoint}"
    token = conn_info["token"]
    headers = {
        "Authorization": f'MediaBrowser Client="Kodi", Device="Kodi", DeviceId="context.jellyfin.favorite", Version="1.4.0", Token="{token}"',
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

    meta = get_item_metadata()
    folder_path = xbmc.getInfoLabel("Container.FolderPath").strip()
    if folder_path.startswith("plugin://plugin.video.jellyfin"):
        return

    if not meta:
        return

    db_type = meta.get("DBTYPE", "").lower()
    db_id = meta.get("DBID", "")
    title = meta.get("Title") or meta.get("Label") or "Item"
    paths = [meta.get("FolderPath", ""), meta.get("FileNameAndPath", ""), meta.get("Path", "")]

    if not db_id or not db_id.isdigit():
        for p in paths:
            m = re.search(r"videodb://(?:movies|tvshows)/titles/(\d+)", p)
            if m:
                db_id = m.group(1)
                if not db_type:
                    db_type = "tvshow" if "/tvshows/" in p else "movie"
                break

    has_jf_path = any("plugin.video.jellyfin" in p for p in paths if p)
    if db_type not in SUPPORTED_TYPES and not has_jf_path:
        return

    conn_info = get_jellyfin_connection()
    if not conn_info:
        return

    jf_id = get_jellyfin_item_id(db_id, db_type, paths)
    if not jf_id:
        return

    try:
        item_info = jf_api_request(conn_info, f"/Users/{conn_info['user_id']}/Items/{jf_id}")
        user_data = item_info.get("UserData")
        if user_data is None:
            return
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
