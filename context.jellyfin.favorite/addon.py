import json
import os
import re
import sqlite3
import sys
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

def inspect_clicked_listitem():
    li = getattr(sys, "listitem", None)
    if not li:
        return {}

    info = {
        "label": (li.getLabel() or "").strip(),
        "path": (li.getPath() or "").strip(),
        "dbtype": "",
        "dbid": 0,
        "title": "",
        "tvshowtitle": "",
        "season": -1,
        "episode": -1,
    }

    try:
        tag = li.getVideoInfoTag()
        if tag:
            info["dbtype"] = (tag.getMediaType() or "").strip().lower()
            info["dbid"] = int(tag.getDbId() or 0)
            info["title"] = (tag.getTitle() or "").strip()
            info["tvshowtitle"] = (tag.getTVShowTitle() or "").strip()
            info["season"] = int(tag.getSeason() if tag.getSeason() is not None else -1)
            info["episode"] = int(tag.getEpisode() if tag.getEpisode() is not None else -1)
    except Exception as e:
        xbmc.log(f"[JF-M2] getVideoInfoTag error: {e}", xbmc.LOGERROR)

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
        xbmc.log(f"[JF-M2] jellyfin.db query error: {e}", xbmc.LOGERROR)

    return None, None, None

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
        xbmc.log(f"[JF-M2] data.json not found at {data_path}", xbmc.LOGERROR)
        return None

    try:
        with open(data_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        servers = data.get("Servers") or []
        if not servers:
            xbmc.log("[JF-M2] No Servers entry in data.json", xbmc.LOGERROR)
            return None
        srv = servers[0]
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
        xbmc.log("[JF-M2] Incomplete credentials in data.json", xbmc.LOGERROR)
    except Exception as e:
        xbmc.log(f"[JF-M2] Failed reading data.json: {e}", xbmc.LOGERROR)
    return None

def fetch_favorite_status(conn_info, jf_id):
    base = conn_info["url"]
    uid = conn_info["user_id"]
    token = conn_info["token"]
    url = f"{base}/Users/{uid}/Items/{jf_id}"
    headers = {
        "Authorization": f"MediaBrowser Client=\"Kodi\", Device=\"Kodi\", DeviceId=\"context.jellyfin.favorite\", Version=\"3.1.0\", Token=\"{token}\"",
        "X-Emby-Token": token,
        "Accept": "application/json",
    }
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=5) as resp:
        body = resp.read().decode("utf-8")
        payload = json.loads(body) if body else {}
    user_data = payload.get("UserData") or {}
    return bool(user_data.get("IsFavorite", False)), payload.get("Name") or ""

def main():
    win_id = xbmcgui.getCurrentWindowId()
    info = inspect_clicked_listitem()
    mtype = info.get("dbtype", "")
    dbid = info.get("dbid", 0)
    jf_id, jf_mtype, jf_jtype = resolve_jellyfin_id(dbid, mtype)
    title = info.get("title") or info.get("label") or "Item"

    if not jf_id:
        xbmc.log(f"[JF-M2] win={win_id} info={info!r} -> jf_id=None", xbmc.LOGWARNING)
        xbmcgui.Dialog().notification(title, "Jellyfin ID not found", xbmcgui.NOTIFICATION_WARNING, 3500)
        return

    conn_info = get_jellyfin_connection()
    if not conn_info:
        xbmcgui.Dialog().notification(title, "Jellyfin credentials unavailable", xbmcgui.NOTIFICATION_ERROR, 3500)
        return

    try:
        is_fav, jf_name = fetch_favorite_status(conn_info, jf_id)
    except Exception as e:
        xbmcgui.Window(10000).clearProperty(CACHE_PROP)
        xbmc.log(f"[JF-M2] API query failed for jf_id={jf_id}: {e}", xbmc.LOGERROR)
        xbmcgui.Dialog().notification(title, f"API error: {e}", xbmcgui.NOTIFICATION_ERROR, 4000)
        return

    xbmc.log(
        f"[JF-M2] win={win_id} type={mtype!r} kodi_id={dbid} jf_id={jf_id!r} jf_name={jf_name!r} -> IsFavorite={is_fav}",
        xbmc.LOGINFO,
    )
    fav_text = "Favorite: YES" if is_fav else "Favorite: NO"
    xbmcgui.Dialog().notification(jf_name or title, f"{fav_text} ({mtype})", xbmcgui.NOTIFICATION_INFO, 4000)

if __name__ == "__main__":
    main()
