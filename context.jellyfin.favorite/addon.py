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

def get_info(label):
    queries = [
        f"Container.ListItem.{label}",
        f"ListItem.{label}",
        f"Window(Videos).ListItem.{label}",
        f"Window(Home).ListItem.{label}",
    ]
    try:
        home_focus = xbmcgui.Window(10000).getFocusId()
        if home_focus:
            queries.insert(0, f"Window(Home).Container({home_focus}).ListItem.{label}")
    except Exception:
        pass
    try:
        vid_focus = xbmcgui.Window(10025).getFocusId()
        if vid_focus:
            queries.insert(0, f"Window(Videos).Container({vid_focus}).ListItem.{label}")
    except Exception:
        pass

    for q in queries:
        val = xbmc.getInfoLabel(q).strip()
        if val and val != q:
            return val
    return ""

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

def jf_api_request(conn_info, endpoint, method="GET"):
    url = f"{conn_info['url']}{endpoint}"
    token = conn_info["token"]
    headers = {
        "Authorization": f'MediaBrowser Client="Kodi", Device="Kodi", DeviceId="context.jellyfin.favorite", Version="1.3.8", Token="{token}"',
        "X-Emby-Token": token,
        "Accept": "application/json",
    }
    req = urllib.request.Request(url, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=4) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}

def lookup_in_jellyfin_db(kodi_db_id, media_type):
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
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [r[0] for r in cur.fetchall()]

        for tbl in tables:
            cur.execute(f"PRAGMA table_info({tbl})")
            cols = [r[1] for r in cur.fetchall()]
            cols_lower = {c.lower(): c for c in cols}
            jf_col = cols_lower.get("jellyfin_id") or cols_lower.get("jellyfinid") or cols_lower.get("emby_id")
            kodi_col = cols_lower.get("kodi_id") or cols_lower.get("kodiid")
            if not (jf_col and kodi_col):
                continue

            type_col = cols_lower.get("media_type") or cols_lower.get("kodi_type") or cols_lower.get("type")
            if type_col and target_types:
                placeholders = ",".join("?" for _ in target_types)
                cur.execute(
                    f"SELECT {jf_col} FROM {tbl} WHERE {kodi_col} = ? AND {type_col} IN ({placeholders})",
                    (int(kodi_db_id), *target_types),
                )
            else:
                cur.execute(f"SELECT {jf_col} FROM {tbl} WHERE {kodi_col} = ?", (int(kodi_db_id),))

            row = cur.fetchone()
            if row and row[0]:
                conn.close()
                return row[0]
        conn.close()
    except Exception as e:
        xbmc.log(f"[context.jellyfin.favorite] DB lookup error: {e}", xbmc.LOGERROR)
    return None

def lookup_via_jellyfin_api(conn_info, title, media_type, year):
    if not title:
        return None
    jf_item_type = {"movie": "Movie", "tvshow": "Series", "episode": "Episode"}.get(media_type)
    params = {
        "SearchTerm": title,
        "Recursive": "true",
        "Limit": "10",
        "Fields": "ProductionYear",
    }
    if jf_item_type:
        params["IncludeItemTypes"] = jf_item_type
    qs = urllib.parse.urlencode(params)
    try:
        res = jf_api_request(conn_info, f"/Users/{conn_info['user_id']}/Items?{qs}")
        items = res.get("Items") or []
        for it in items:
            if (it.get("Name") or "").strip().lower() == title.strip().lower():
                if not year or not it.get("ProductionYear") or str(it.get("ProductionYear")) == str(year):
                    return it.get("Id")
        if items:
            return items[0].get("Id")
    except Exception as e:
        xbmc.log(f"[context.jellyfin.favorite] API search fallback error: {e}", xbmc.LOGERROR)
    return None

def get_jellyfin_item_id(conn_info, kodi_db_id, media_type, path, title, year):
    for prop in ("Property(jellyfin_id)", "Property(jellyfinid)", "UniqueID(jellyfin)", "UniqueID(emby)"):
        direct_id = get_info(prop)
        if direct_id and len(direct_id) >= 16:
            return direct_id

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

    if (not kodi_db_id or not kodi_db_id.isdigit()) and path:
        m = re.search(r"videodb://(?:movies|tvshows)/titles/(\d+)", path)
        if m:
            kodi_db_id = m.group(1)
            if not media_type:
                media_type = "tvshow" if "/tvshows/" in path else "movie"

    db_match = lookup_in_jellyfin_db(kodi_db_id, media_type)
    if db_match:
        return db_match

    return lookup_via_jellyfin_api(conn_info, title, media_type, year)

def clear_state(win):
    win.clearProperty("Jellyfin.FavReady")
    win.clearProperty("Jellyfin.FavLabel")
    win.clearProperty("Jellyfin.FavIsFav")
    win.clearProperty("Jellyfin.FavItemId")
    win.clearProperty("Jellyfin.FavTitle")

def check_status():
    win = xbmcgui.Window(10000)
    clear_state(win)

    db_type = get_info("DBTYPE").lower()
    db_id = get_info("DBID")
    title = get_info("Title") or get_info("Label") or ""
    year = get_info("Year")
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

    jf_id = get_jellyfin_item_id(conn_info, db_id, db_type, path, title, year)
    if not jf_id:
        return

    try:
        item_info = jf_api_request(conn_info, f"/Users/{conn_info['user_id']}/Items/{jf_id}")
        is_fav = bool((item_info.get("UserData") or {}).get("IsFavorite", False))
        win.setProperty("Jellyfin.FavLabel", "Remove from Favorites" if is_fav else "Add to Favorites")
        win.setProperty("Jellyfin.FavIsFav", "true" if is_fav else "false")
        win.setProperty("Jellyfin.FavItemId", jf_id)
        win.setProperty("Jellyfin.FavTitle", title or item_info.get("Name") or "Item")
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
