import glob
import json
import os
import re
import sqlite3
import time
import urllib.request
import xbmc
import xbmcgui
import xbmcvfs

CACHE_PROP = "context.jellyfin.favorite.creds"
DEFAULT_LABEL = "Toggle Jellyfin Favorite Status"
JF_TYPE_MAP = {
    "movie": ("Movie", "movie"),
    "tvshow": ("Series", "tvshow"),
    "episode": ("Episode", "episode"),
}
_WIDGET_IDS_CACHE = None

def valid_info(val):
    if not val:
        return ""
    v = val.strip()
    if not v or ("(" in v and ")" in v and "ListItem." in v):
        return ""
    return v

def discover_home_widget_ids():
    global _WIDGET_IDS_CACHE
    if _WIDGET_IDS_CACHE is not None:
        return _WIDGET_IDS_CACHE
    ids = []
    seen = set()
    xml_dir = xbmcvfs.translatePath("special://skin/xml/")
    if xml_dir and os.path.isdir(xml_dir):
        for path in sorted(glob.glob(os.path.join(xml_dir, "script-fentastic-widget_*.xml"))): 
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    raw = f.read()
                for m in re.finditer(r"<control\s+type=\"(?:list|panel|fixedlist|wraplist)\"\s+id=\"(\d+)\"", raw):
                    cid = int(m.group(1))
                    if cid not in seen:
                        seen.add(cid)
                        ids.append(cid)
            except Exception:
                pass
    _WIDGET_IDS_CACHE = ids
    xbmc.log(f"[JF-M3] Discovered home widget container IDs: {ids}", xbmc.LOGINFO)
    return ids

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
        srv = (data.get("Servers") or [{}])[0]
        addr = srv.get("address") or srv.get("ManualAddress") or srv.get("LocalAddress")
        user_id = srv.get("UserId")
        token = srv.get("AccessToken")
        for u in srv.get("Users") or []:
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
        xbmc.log(f"[JF-M3] Failed reading data.json: {e}", xbmc.LOGERROR)
    return None

def resolve_jellyfin_id(kodi_db_id, media_type):
    if not kodi_db_id or kodi_db_id <= 0:
        return None, None, None
    jf_db = os.path.join(xbmcvfs.translatePath("special://database/"), "jellyfin.db")
    if not os.path.exists(jf_db):
        return None, None, None
    target_types = JF_TYPE_MAP.get(media_type, ())
    try:
        conn = sqlite3.connect(jf_db)
        cur = conn.cursor()
        if target_types:
            placeholders = ",".join("?" for _ in target_types)
            cur.execute(
                f"SELECT jellyfin_id, media_type, jellyfin_type FROM jellyfin WHERE kodi_id = ? AND (media_type IN ({placeholders}) OR jellyfin_type IN ({placeholders}))",
                (int(kodi_db_id), *target_types, *target_types),
            )
        else:
            cur.execute("SELECT jellyfin_id, media_type, jellyfin_type FROM jellyfin WHERE kodi_id = ?", (int(kodi_db_id),))
        row = cur.fetchone()
        conn.close()
        if row:
            return row[0], row[1], row[2]
    except Exception as e:
        xbmc.log(f"[JF-M3] jellyfin.db query error: {e}", xbmc.LOGERROR)
    return None, None, None

def fetch_favorite_status(conn_info, jf_id):
    base = conn_info["url"]
    uid = conn_info["user_id"]
    token = conn_info["token"]
    url = f"{base}/Users/{uid}/Items/{jf_id}"
    headers = {
        "Authorization": f"MediaBrowser Client=\"Kodi\", Device=\"Kodi\", DeviceId=\"context.jellyfin.favorite\", Version=\"3.3.0\", Token=\"{token}\"",
        "X-Emby-Token": token,
        "Accept": "application/json",
    }
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=4) as resp:
        body = resp.read().decode("utf-8")
        payload = json.loads(body) if body else {}
    user_data = payload.get("UserData") or {}
    return bool(user_data.get("IsFavorite", False)), payload.get("Name") or ""

def extract_from_prefix(pfx):
    dbid_s = valid_info(xbmc.getInfoLabel(f"{pfx}.DBID"))
    dbtype_s = valid_info(xbmc.getInfoLabel(f"{pfx}.DBTYPE")).lower()
    title_s = valid_info(xbmc.getInfoLabel(f"{pfx}.Title")) or valid_info(xbmc.getInfoLabel(f"{pfx}.Label"))
    path_s = (
        valid_info(xbmc.getInfoLabel(f"{pfx}.FileNameAndPath"))
        or valid_info(xbmc.getInfoLabel(f"{pfx}.FolderPath"))
        or valid_info(xbmc.getInfoLabel(f"{pfx}.Path"))
    )
    if (dbid_s.isdigit() and int(dbid_s) > 0) or dbtype_s or path_s.startswith("videodb://"):
        return {
            "dbid": int(dbid_s) if dbid_s.isdigit() else 0,
            "dbtype": dbtype_s,
            "title": title_s,
            "path": path_s,
            "src": pfx,
        }
    return None

def probe_focused_item():
    win_id = xbmcgui.getCurrentWindowId()
    info = {"win": win_id, "dbtype": "", "dbid": 0, "title": "", "path": "", "folder": ""}
    info["folder"] = valid_info(xbmc.getInfoLabel("Container.FolderPath"))

    for pfx in ("ListItem", "Container.ListItem"):
        hit = extract_from_prefix(pfx)
        if hit:
            info.update(hit)
            break

    if info["dbid"] <= 0 and not info["dbtype"]:
        for cid in discover_home_widget_ids():
            if xbmc.getCondVisibility(f"Control.HasFocus({cid})"):
                hit = extract_from_prefix(f"Window(Home).Container({cid}).ListItem")
                if hit:
                    info.update(hit)
                    break

    if info["dbid"] <= 0 and not info["dbtype"]:
        for cid in discover_home_widget_ids():
            hit = extract_from_prefix(f"Window(Home).Container({cid}).ListItem")
            if hit and hit.get("dbid", 0) > 0:
                info.update(hit)
                break

    if info["dbid"] <= 0 and info["path"]:
        m = re.search(r"videodb://(movies|tvshows)/titles/(\d+)(?:/(\d+)/(\d+))?", info["path"])
        if m:
            kind, tid, season_s, ep_s = m.groups()
            if ep_s:
                info["dbtype"] = info["dbtype"] or "episode"
                info["dbid"] = int(ep_s)
            else:
                info["dbtype"] = info["dbtype"] or ("tvshow" if kind == "tvshows" else "movie")
                info["dbid"] = int(tid)

    return info

def on_context_opened():
    t0 = time.monotonic()
    home_win = xbmcgui.Window(10000)
    home_win.setProperty("Jellyfin.FavLabel", DEFAULT_LABEL)

    info = probe_focused_item()
    mtype = info.get("dbtype", "")
    dbid = info.get("dbid", 0)
    folder = info.get("folder", "")

    if folder.startswith("plugin://plugin.video.jellyfin"):
        return

    jf_id, _, _ = resolve_jellyfin_id(dbid, mtype)
    if not jf_id:
        xbmc.log(f"[JF-M3] Context opened -> unresolved: info={info!r}", xbmc.LOGINFO)
        return

    conn_info = get_jellyfin_connection()
    if not conn_info:
        return

    try:
        is_fav, jf_name = fetch_favorite_status(conn_info, jf_id)
    except Exception as e:
        home_win.clearProperty(CACHE_PROP)
        xbmc.log(f"[JF-M3] API error for jf_id={jf_id!r}: {e}", xbmc.LOGERROR)
        return

    label = "Remove from Favorites" if is_fav else "Add to Favorites"
    home_win.setProperty("Jellyfin.FavLabel", label)
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    xbmc.log(
        f"[JF-M3] Context opened ({elapsed_ms}ms) via {info.get(\x27src\x27)} -> type={mtype!r} kodi_id={dbid} jf_id={jf_id!r} name={jf_name!r} IsFavorite={is_fav} label={label!r}",
        xbmc.LOGINFO,
    )

if __name__ == "__main__":
    monitor = xbmc.Monitor()
    home_win = xbmcgui.Window(10000)
    home_win.setProperty("Jellyfin.FavLabel", DEFAULT_LABEL)
    was_open = False
    while not monitor.abortRequested():
        is_open = xbmc.getCondVisibility("Window.IsActive(contextmenu)")
        if is_open and not was_open:
            on_context_opened()
        elif not is_open and was_open:
            home_win.setProperty("Jellyfin.FavLabel", DEFAULT_LABEL)
        was_open = is_open
        if monitor.waitForAbort(0.05):
            break
