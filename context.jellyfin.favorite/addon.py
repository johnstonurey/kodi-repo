import glob
import os
import re
import sqlite3
import sys
import xbmc
import xbmcgui
import xbmcvfs

JF_TYPE_MAP = {
    "movie": ("Movie", "movie"),
    "tvshow": ("Series", "tvshow"),
    "episode": ("Episode", "episode"),
}

def restore_clean_dialog_xml():
    candidates = [
        xbmcvfs.translatePath("special://skin/xml/DialogContextMenu.xml"),
        xbmcvfs.translatePath("special://home/addons/skin.fentastic/xml/DialogContextMenu.xml"),
        xbmcvfs.translatePath("special://home/addons/skin.fentastic.plus/xml/DialogContextMenu.xml"),
    ]
    for xml_path in candidates:
        bak_path = xml_path + ".jffav.bak"
        if xml_path and os.path.exists(bak_path):
            try:
                with open(bak_path, "r", encoding="utf-8") as f:
                    orig = f.read()
                with open(xml_path, "w", encoding="utf-8") as f:
                    f.write(orig)
                os.remove(bak_path)
                xbmc.log(f"[JF-M1] Restored clean {xml_path}", xbmc.LOGINFO)
            except Exception as e:
                xbmc.log(f"[JF-M1] Restore failed for {xml_path}: {e}", xbmc.LOGERROR)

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
        xbmc.log(f"[JF-M1] getVideoInfoTag error: {e}", xbmc.LOGERROR)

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
        xbmc.log(f"[JF-M1] jellyfin.db query error: {e}", xbmc.LOGERROR)

    return None, None, None

def main():
    restore_clean_dialog_xml()
    win_id = xbmcgui.getCurrentWindowId()
    info = inspect_clicked_listitem()
    jf_id, jf_mtype, jf_jtype = resolve_jellyfin_id(info.get("dbid", 0), info.get("dbtype", ""))

    xbmc.log(
        f"[JF-M1] win={win_id} info={info!r} -> jf_id={jf_id!r} jf_media_type={jf_mtype!r} jf_jellyfin_type={jf_jtype!r}",
        xbmc.LOGINFO,
    )

    summary = (
        f"type={info.get(\x27dbtype\x27) or \x27?\x27} | "
        f"kodi_id={info.get(\x27dbid\x27) or 0} | "
        f"jf_id={jf_id or \x27NOT FOUND\x27}"
    )
    title = info.get("title") or info.get("label") or "JF Milestone 1"
    level = xbmcgui.NOTIFICATION_INFO if jf_id else xbmcgui.NOTIFICATION_WARNING
    xbmcgui.Dialog().notification(title, summary, level, 4500)

if __name__ == "__main__":
    main()
