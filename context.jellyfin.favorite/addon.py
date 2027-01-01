import json
import os
import sqlite3
import urllib.request
import xbmc
import xbmcgui
import xbmcvfs

SUPPORTED_TYPES = ("movie", "tvshow", "episode")


def get_jellyfin_connection():
    """Read active Jellyfin server URL, UserId, and AccessToken from plugin.video.jellyfin."""
    jf_data_dir = xbmcvfs.translatePath("special://profile/addon_data/plugin.video.jellyfin/")
    if not os.path.exists(jf_data_dir):
        return None

    for fname in os.listdir(jf_data_dir):
        if fname.endswith(".json"):
            fpath = os.path.join(jf_data_dir, fname)
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    data = json.load(f)
                servers = data.get("Servers", [])
                for srv in servers:
                    token = srv.get("AccessToken")
                    user_id = srv.get("UserId")
                    addr = srv.get("ManualAddress") or srv.get("LocalAddress") or srv.get("RemoteAddress")
                    if token and user_id and addr:
                        return {
                            "url": addr.rstrip("/"),
                            "user_id": user_id,
                            "token": token,
                        }
            except Exception:
                continue
    return None


def get_jellyfin_item_id(kodi_db_id, media_type):
    """Translate Kodi DBID + media_type into a Jellyfin ItemId via jellyfin.db."""
    db_dir = xbmcvfs.translatePath("special://database/")
    jf_db = os.path.join(db_dir, "jellyfin.db")
    if not os.path.exists(jf_db):
        return None

    jf_type_map = {
        "movie": "Movie",
        "tvshow": "Series",
        "episode": "Episode",
    }
    target_type = jf_type_map.get(media_type)

    try:
        conn = sqlite3.connect(jf_db)
        cur = conn.cursor()
        cur.execute(
            "SELECT jellyfin_id FROM jellyfin WHERE kodi_id = ? AND media_type = ?",
            (int(kodi_db_id), target_type),
        )
        row = cur.fetchone()
        conn.close()
        return row[0] if row else None
    except Exception as e:
        xbmc.log(f"[context.jellyfin.favorite] DB lookup error: {e}", xbmc.LOGERROR)
        return None


def jf_api_request(conn_info, endpoint, method="GET"):
    """Perform an authenticated HTTP request against the Jellyfin server."""
    url = f"{conn_info['url']}{endpoint}"
    headers = {
        "X-Emby-Token": conn_info["token"],
        "Accept": "application/json",
    }
    req = urllib.request.Request(url, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=4) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}


def open_native_context_menu():
    xbmc.executebuiltin("Action(ContextMenu)")


def main():
    db_type = xbmc.getInfoLabel("ListItem.DBTYPE").strip().lower()
    db_id = xbmc.getInfoLabel("ListItem.DBID").strip()
    title = xbmc.getInfoLabel("ListItem.Title").strip() or "Item"

    # Fallback immediately to native context menu for non-library items
    if db_type not in SUPPORTED_TYPES or not db_id or not db_id.isdigit():
        open_native_context_menu()
        return

    conn_info = get_jellyfin_connection()
    jf_id = get_jellyfin_item_id(db_id, db_type)

    # If Jellyfin sync mapping isn't found, fall back cleanly to native menu
    if not conn_info or not jf_id:
        open_native_context_menu()
        return

    try:
        item_info = jf_api_request(conn_info, f"/Users/{conn_info['user_id']}/Items/{jf_id}")
        is_fav = bool(item_info.get("UserData", {}).get("IsFavorite", False))
    except Exception as e:
        xbmc.log(f"[context.jellyfin.favorite] Status check failed: {e}", xbmc.LOGERROR)
        open_native_context_menu()
        return

    fav_label = "Remove from Favorites" if is_fav else "Add to Favorites"
    choice = xbmcgui.Dialog().contextmenu([fav_label, "More Options..."])

    if choice == 0:
        method = "DELETE" if is_fav else "POST"
        try:
            jf_api_request(conn_info, f"/Users/{conn_info['user_id']}/FavoriteItems/{jf_id}", method=method)
            msg = f"Removed {title} from Favorites" if is_fav else f"Added {title} to Favorites"
            xbmcgui.Dialog().notification("Jellyfin", msg, xbmcgui.NOTIFICATION_INFO, 2500)
        except Exception as e:
            xbmc.log(f"[context.jellyfin.favorite] Toggle failed: {e}", xbmc.LOGERROR)
            xbmcgui.Dialog().notification("Jellyfin", "Failed to update Favorite status", xbmcgui.NOTIFICATION_ERROR, 3000)
    elif choice == 1:
        open_native_context_menu()


if __name__ == "__main__":
    main()
