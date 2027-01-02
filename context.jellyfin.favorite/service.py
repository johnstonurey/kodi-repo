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
JF_TYPE_MAP = {
    "movie": ("Movie", "movie"),
    "tvshow": ("Series", "tvshow"),
    "episode": ("Episode", "episode"),
}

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
        "Authorization": f"MediaBrowser Client=\"Kodi\", Device=\"Kodi\", DeviceId=\"context.jellyfin.favorite\", Version=\"3.2.1\", Token=\"{token}\"",
        "X-Emby-Token": token,
        "Accept": "application/json",
    }
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=4) as resp:
        body = resp.read().decode("utf-8")
        payload = json.loads(body) if body else {}
    user_data = payload.get("UserData") or {}
    return bool(user_data.get("IsFavorite", False)), payload.get("Name") or ""

def probe_focused_item():
    win_id = xbmcgui.getCurrentWindowId()
    info = {"win": win_id, "dbtype": "", "dbid": 0, "title": "", "path": "", "folder": ""}
    info["folder"] = xbmc.getInfoLabel("Container.FolderPath").strip()

    # 1. Standard InfoLabels (works immediately on library/smartlist windows)
    for pfx in ("ListItem", "Container.ListItem"):
        dbid_s = xbmc.getInfoLabel(f"{pfx}.DBID").strip()
        dbtype_s = xbmc.getInfoLabel(f"{pfx}.DBTYPE").strip().lower()
        title_s = xbmc.getInfoLabel(f"{pfx}.Title").strip() or xbmc.getInfoLabel(f"{pfx}.Label").strip()
        path_s = xbmc.getInfoLabel(f"{pfx}.FileNameAndPath").strip() or xbmc.getInfoLabel(f"{pfx}.FolderPath").strip() or xbmc.getInfoLabel(f"{pfx}.Path").strip()
        if (dbid_s.isdigit() and int(dbid_s) > 0) or dbtype_s or path_s.startswith("videodb://"):
            info["dbid"] = int(dbid_s) if dbid_s.isdigit() else 0
            info["dbtype"] = dbtype_s
            info["title"] = title_s
            info["path"] = path_s
            info["src"] = pfx
            break

    # 2. Home screen widget fallback: check focused control and probe active child container IDs
    if info["dbid"] <= 0 and not info["dbtype"]:
        try:
            w = xbmcgui.Window(win_id if win_id not in (10106, 9999) else 10000)
            ctrl = w.getFocus()
            fid = ctrl.getId()
            info["focus_id"] = fid
            info["sys_cid"] = xbmc.getInfoLabel("System.CurrentControlID").strip()
            if hasattr(ctrl, "getSelectedItem"):
                li = ctrl.getSelectedItem()
                if li:
                    info["li_label"] = li.getLabel()
                    info["li_path"] = li.getPath()
                    info["li_pos"] = ctrl.getSelectedPosition()
            # Probe child containers of focused widget row (e.g. fid=19011 -> 190110..190119 or +1000/+2000)
            candidates = [fid]
            if info["sys_cid"].isdigit():
                candidates.append(int(info["sys_cid"]))
            candidates.extend(range(fid * 10, fid * 10 + 10))
            candidates.extend([fid + 1000, fid + 2000, fid + 100, fid + 1])
            for cid in candidates:
                dbid_s = xbmc.getInfoLabel(f"Window(Home).Container({cid}).ListItem.DBID").strip()
                dbtype_s = xbmc.getInfoLabel(f"Window(Home).Container({cid}).ListItem.DBTYPE").strip().lower()
                if (dbid_s.isdigit() and int(dbid_s) > 0) or dbtype_s:
                    info["dbid"] = int(dbid_s) if dbid_s.isdigit() else 0
                    info["dbtype"] = dbtype_s
                    info["title"] = xbmc.getInfoLabel(f"Window(Home).Container({cid}).ListItem.Title").strip() or xbmc.getInfoLabel(f"Window(Home).Container({cid}).ListItem.Label").strip()
                    info["path"] = xbmc.getInfoLabel(f"Window(Home).Container({cid}).ListItem.Path").strip()
                    info["src"] = f"Window(Home).Container({cid})"
                    break
        except Exception as e:
            info["focus_err"] = str(e)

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
    home_win.clearProperty("Jellyfin.FavLabel")
    home_win.clearProperty("Jellyfin.FavItemId")
    home_win.clearProperty("Jellyfin.FavIsFav")

    info = probe_focused_item()
    mtype = info.get("dbtype", "")
    dbid = info.get("dbid", 0)
    folder = info.get("folder", "")

    if folder.startswith("plugin://plugin.video.jellyfin"):
        xbmc.log(f"[JF-M3] Skipped native jellyfin plugin folder: {info!r}", xbmc.LOGINFO)
        return

    jf_id, _, _ = resolve_jellyfin_id(dbid, mtype)
    if not jf_id:
        xbmc.log(f"[JF-M3] Context opened -> no jf_id resolved: info={info!r}", xbmc.LOGINFO)
        return

    conn_info = get_jellyfin_connection()
    if not conn_info:
        xbmc.log(f"[JF-M3] Context opened -> jf_id={jf_id!r} but no credentials", xbmc.LOGWARNING)
        return

    try:
        is_fav, jf_name = fetch_favorite_status(conn_info, jf_id)
    except Exception as e:
        home_win.clearProperty(CACHE_PROP)
        xbmc.log(f"[JF-M3] API error for jf_id={jf_id!r}: {e}", xbmc.LOGERROR)
        return

    label = "Remove from Favorites" if is_fav else "Add to Favorites"
    home_win.setProperty("Jellyfin.FavLabel", label)
    home_win.setProperty("Jellyfin.FavItemId", jf_id)
    home_win.setProperty("Jellyfin.FavIsFav", "true" if is_fav else "false")
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    xbmc.log(
        f"[JF-M3] Context opened ({elapsed_ms}ms) -> type={mtype!r} kodi_id={dbid} jf_id={jf_id!r} name={jf_name!r} IsFavorite={is_fav} label={label!r}",
        xbmc.LOGINFO,
    )

if __name__ == "__main__":
    monitor = xbmc.Monitor()
    was_open = False
    while not monitor.abortRequested():
        is_open = xbmc.getCondVisibility("Window.IsActive(contextmenu)")
        if is_open and not was_open:
            on_context_opened()
        elif not is_open and was_open:
            w = xbmcgui.Window(10000)
            w.clearProperty("Jellyfin.FavLabel")
            w.clearProperty("Jellyfin.FavItemId")
            w.clearProperty("Jellyfin.FavIsFav")
        was_open = is_open
        if monitor.waitForAbort(0.05):
            break
