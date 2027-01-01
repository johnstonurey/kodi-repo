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
SNAP_PROP = "context.jellyfin.favorite.last_item"

JF_TYPE_MAP = {
    "movie": ("Movie", "movie"),
    "tvshow": ("Series", "tvshow"),
    "episode": ("Episode", "episode"),
}

def extract_from_listitem(li):
    if not li:
        return {}
    data = {
        "Label": (li.getLabel() or "").strip(),
        "Path": (li.getPath() or "").strip(),
    }
    try:
        tag = li.getVideoInfoTag()
        if tag:
            dbid = tag.getDbId()
            if dbid and dbid > 0:
                data["DBID"] = str(dbid)
            mtype = (tag.getMediaType() or "").strip().lower()
            if mtype:
                data["DBTYPE"] = mtype
            title = (tag.getTitle() or "").strip()
            if title:
                data["Title"] = title
            show_title = (tag.getTVShowTitle() or "").strip()
            if show_title:
                data["TVShowTitle"] = show_title
            year = tag.getYear()
            if year and year > 0:
                data["Year"] = str(year)
            imdb = (tag.getIMDBNumber() or "").strip()
            if imdb:
                data["IMDBNumber"] = imdb
            for provider in ("tmdb", "imdb", "tvdb"):
                uid = (tag.getUniqueID(provider) or "").strip()
                if uid:
                    data[f"UniqueID({provider})"] = uid
    except Exception as e:
        xbmc.log(f"[context.jellyfin.favorite] getVideoInfoTag error: {e}", xbmc.LOGDEBUG)
    return {k: v for k, v in data.items() if v}

def get_native_focused_item():
    # 1. Check sys.listitem if invoked via native kodi.context.item
    li = getattr(sys, "listitem", None)
    if li:
        meta = extract_from_listitem(li)
        if meta:
            meta["_src"] = "sys.listitem"
            return meta

    # 2. Query active window focused ControlList -> getSelectedItem() natively
    for win_id in (xbmcgui.getCurrentWindowId(), 10025, 10000):
        if win_id in (10106, 9999):
            continue
        try:
            win = xbmcgui.Window(win_id)
            ctrl = win.getFocus()
            if hasattr(ctrl, "getSelectedItem"):
                meta = extract_from_listitem(ctrl.getSelectedItem())
                if meta:
                    meta["_src"] = f"Window({win_id}).getFocus().getSelectedItem()"
                    return meta
        except Exception:
            pass

    # 3. Fallback to generic InfoLabels (works on library/plugin lists)
    fields = ("DBID", "DBTYPE", "Title", "TVShowTitle", "Year", "Label", "IMDBNumber", "UniqueID(tmdb)", "UniqueID(imdb)", "UniqueID(tvdb)", "FolderPath", "FileNameAndPath", "Path")
    for pfx in ("Container.ListItem", "ListItem"):
        meta = {"_src": pfx}
        for f in fields:
            q = f"{pfx}.{f}"
            val = xbmc.getInfoLabel(q).strip()
            if val and val != q:
                meta[f] = val
        if any(meta.get(k) for k in ("DBID", "DBTYPE", "Title", "Label", "IMDBNumber", "UniqueID(tmdb)", "Path")):
            return meta

    # 4. Fallback to pre-contextmenu snapshot captured natively by service.py
    raw_snap = xbmcgui.Window(10000).getProperty(SNAP_PROP)
    if raw_snap:
        try:
            return json.loads(raw_snap)
        except Exception:
            pass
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
        "Authorization": f"MediaBrowser Client=\"Kodi\", Device=\"Kodi\", DeviceId=\"context.jellyfin.favorite\", Version=\"2.2.0\", Token=\"{token}\"",
        "X-Emby-Token": token,
        "Accept": "application/json",
    }
    req = urllib.request.Request(url, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=4) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}

def lookup_jf_by_external_metadata(conn_info, meta):
    uid = conn_info["user_id"]
    db_type = meta.get("DBTYPE", "").lower()
    jf_types = "Movie" if db_type == "movie" else ("Series" if db_type == "tvshow" else "Movie,Series")

    provider_queries = []
    tmdb = meta.get("UniqueID(tmdb)", "").strip()
    imdb = meta.get("UniqueID(imdb)", "").strip() or meta.get("IMDBNumber", "").strip()
    tvdb = meta.get("UniqueID(tvdb)", "").strip()
    if tmdb:
        provider_queries.append(f"tmdb.{tmdb}")
    if imdb:
        provider_queries.append(f"imdb.{imdb}")
    if tvdb:
        provider_queries.append(f"tvdb.{tvdb}")

    if provider_queries:
        pq = urllib.parse.quote(",".join(provider_queries))
        res = jf_api_request(conn_info, f"/Users/{uid}/Items?Recursive=true&IncludeItemTypes={jf_types}&AnyProviderIdEquals={pq}&Fields=UserData")
        items = res.get("Items") or []
        if items:
            it = items[0]
            return it.get("Id"), bool((it.get("UserData") or {}).get("IsFavorite", False)), "provider_id"

    title = (meta.get("TVShowTitle") if db_type == "tvshow" else "") or meta.get("Title") or meta.get("Label") or ""
    title = re.sub(r"\s*\(\d{4}\)\s*$", "", title).strip()
    year = meta.get("Year", "").strip()
    if title:
        sq = urllib.parse.quote(title)
        res = jf_api_request(conn_info, f"/Users/{uid}/Items?Recursive=true&IncludeItemTypes={jf_types}&SearchTerm={sq}&Fields=UserData")
        for it in res.get("Items") or []:
            name_match = (it.get("Name") or "").strip().lower() == title.lower()
            item_year = str(it.get("ProductionYear") or "")
            year_match = (not year) or (not item_year) or (year == item_year)
            if name_match and year_match:
                return it.get("Id"), bool((it.get("UserData") or {}).get("IsFavorite", False)), "title_year"
    return None, None, "none"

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
    meta = get_native_focused_item()
    container_folder = xbmc.getInfoLabel("Container.FolderPath").strip()

    db_type = meta.get("DBTYPE", "").lower()
    db_id = meta.get("DBID", "")
    title = meta.get("Title") or meta.get("Label") or "Item"

    if not db_id or not db_id.isdigit():
        for p in (container_folder, meta.get("FolderPath", ""), meta.get("FileNameAndPath", ""), meta.get("Path", "")):
            m = re.search(r"videodb://(?:movies|tvshows)/titles/(\d+)", p)
            if m:
                db_id = m.group(1)
                if not db_type:
                    db_type = "tvshow" if "/tvshows/" in p else "movie"
                break

    jf_id, is_fav = lookup_db_item(db_id, db_type) if (db_id and db_type in SUPPORTED_TYPES) else (None, None)
    match_src = "jellyfin.db" if jf_id else "none"

    conn_info = None
    if not jf_id and meta:
        conn_info = get_jellyfin_connection()
        if conn_info:
            try:
                jf_id, is_fav, match_src = lookup_jf_by_external_metadata(conn_info, meta)
            except Exception as e:
                xbmc.log(f"[context.jellyfin.favorite] External lookup failed: {e}", xbmc.LOGERROR)

    xbmc.log(
        f"[JF-FAV-TRACE] win={cur_win} meta={meta!r} folder={container_folder!r} -> jf_id={jf_id!r} is_fav={is_fav!r} via={match_src}",
        xbmc.LOGINFO,
    )

    if cur_win == 10025 and container_folder.startswith("plugin://plugin.video.jellyfin"):
        return

    if not jf_id:
        return

    if is_fav is None:
        conn_info = conn_info or get_jellyfin_connection()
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
