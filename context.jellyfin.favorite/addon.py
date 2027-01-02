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
    }
    try:
        tag = li.getVideoInfoTag()
        if tag:
            info["dbtype"] = (tag.getMediaType() or "").strip().lower()
            info["dbid"] = int(tag.getDbId() or 0)
            info["title"] = (tag.getTitle() or "").strip()
    except Exception:
        pass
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
        xbmc.log(f"[JF-M3] jellyfin.db query error: {e}", xbmc.LOGERROR)
        return None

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

def jf_request(conn_info, endpoint, method="GET"):
    base = conn_info["url"]
    token = conn_info["token"]
    url = f"{base}{endpoint}"
    headers = {
        "Authorization": f"MediaBrowser Client=\"Kodi\", Device=\"Kodi\", DeviceId=\"context.jellyfin.favorite\", Version=\"3.3.0\", Token=\"{token}\"",
        "X-Emby-Token": token,
        "Accept": "application/json",
    }
    req = urllib.request.Request(url, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}

def main():
    info = inspect_clicked_listitem()
    jf_id = resolve_jellyfin_id(info.get("dbid", 0), info.get("dbtype", ""))
    title = info.get("title") or info.get("label") or "Item"
    if not jf_id:
        xbmcgui.Dialog().notification(title, "Jellyfin item not found", xbmcgui.NOTIFICATION_WARNING, 3000)
        return

    conn_info = get_jellyfin_connection()
    if not conn_info:
        xbmcgui.Dialog().notification(title, "Jellyfin credentials unavailable", xbmcgui.NOTIFICATION_ERROR, 3000)
        return

    uid = conn_info["user_id"]
    try:
        item_data = jf_request(conn_info, f"/Users/{uid}/Items/{jf_id}", method="GET")
        is_fav = bool((item_data.get("UserData") or {}).get("IsFavorite", False))
        jf_name = item_data.get("Name") or title
        method = "DELETE" if is_fav else "POST"
        jf_request(conn_info, f"/Users/{uid}/FavoriteItems/{jf_id}", method=method)
        new_state = not is_fav
        msg = f"Added {jf_name} to Favorites" if new_state else f"Removed {jf_name} from Favorites"
        xbmc.log(f"[JF-M3] Toggled jf_id={jf_id!r} ({jf_name!r}) -> IsFavorite={new_state}", xbmc.LOGINFO)
        xbmcgui.Dialog().notification("Jellyfin", msg, xbmcgui.NOTIFICATION_INFO, 3000)
    except Exception as e:
        xbmcgui.Window(10000).clearProperty(CACHE_PROP)
        xbmc.log(f"[JF-M3] Toggle failed for jf_id={jf_id!r}: {e}", xbmc.LOGERROR)
        xbmcgui.Dialog().notification("Jellyfin", f"Toggle failed: {e}", xbmcgui.NOTIFICATION_ERROR, 3500)

if __name__ == "__main__":
    main()
