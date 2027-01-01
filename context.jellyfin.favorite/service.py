import json
import os
import xbmc
import xbmcgui
import xbmcvfs

PATCH_TAG = "jf_fav_patch_v220"
SNAP_PROP = "context.jellyfin.favorite.last_item"

def find_dialog_xml():
    candidates = [
        xbmcvfs.translatePath("special://skin/xml/DialogContextMenu.xml"),
        xbmcvfs.translatePath("special://home/addons/skin.fentastic/xml/DialogContextMenu.xml"),
        xbmcvfs.translatePath("special://home/addons/skin.fentastic.plus/xml/DialogContextMenu.xml"),
    ]
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return None

def patch_dialog_xml():
    xml_path = find_dialog_xml()
    if not xml_path:
        return False

    try:
        with open(xml_path, "r", encoding="utf-8") as f:
            current_raw = f.read()
    except Exception as e:
        xbmc.log(f"[JF Fav Patcher] Read error: {e}", xbmc.LOGERROR)
        return False

    if PATCH_TAG in current_raw:
        return False

    backup_path = xml_path + ".jffav.bak"
    if os.path.exists(backup_path):
        try:
            with open(backup_path, "r", encoding="utf-8") as f:
                raw = f.read()
        except Exception:
            raw = current_raw
    else:
        raw = current_raw
        try:
            with open(backup_path, "w", encoding="utf-8") as f:
                f.write(raw)
        except Exception as e:
            xbmc.log(f"[JF Fav Patcher] Backup write error: {e}", xbmc.LOGERROR)

    modified = raw

    if "<onload>" not in modified:
        idx = modified.find(">", modified.find("<window"))
        if idx != -1:
            modified = modified[:idx+1] + "\n\t<onload>RunScript(context.jellyfin.favorite,check)</onload>" + modified[idx+1:]

    modified = modified.replace("<height>575</height>", "<height>640</height>", 1)
    modified = modified.replace("<param name=\"height\" value=\"575\" />", "<param name=\"height\" value=\"640\" />", 1)

    modified = modified.replace(
        "<control type=\"image\" id=\"998\">",
        "<control type=\"image\" id=\"998\">\n\t\t\t<animation effect=\"slide\" start=\"0,0\" end=\"0,65\" time=\"0\" condition=\"!String.IsEmpty(Window(Home).Property(Jellyfin.FavReady))\">Conditional</animation>",
        1,
    )

    button_9001 = (
        f"<!-- {PATCH_TAG} -->\n"
        "\t\t<control type=\"button\" id=\"9001\">\n"
        "\t\t\t<left>0</left>\n"
        "\t\t\t<top>100</top>\n"
        "\t\t\t<width>450</width>\n"
        "\t\t\t<height>65</height>\n"
        "\t\t\t<font>font13</font>\n"
        "\t\t\t<align>center</align>\n"
        "\t\t\t<aligny>center</aligny>\n"
        "\t\t\t<textoffsetx>20</textoffsetx>\n"
        "\t\t\t<textcolor>grey</textcolor>\n"
        "\t\t\t<focusedcolor>white</focusedcolor>\n"
        "\t\t\t<texturefocus colordiffuse=\"button_focus\">lists/focus.png</texturefocus>\n"
        "\t\t\t<texturenofocus />\n"
        "\t\t\t<pulseonselect>false</pulseonselect>\n"
        "\t\t\t<label>$INFO[Window(Home).Property(Jellyfin.FavLabel)]</label>\n"
        "\t\t\t<ondown>1001</ondown>\n"
        "\t\t\t<onup>1001</onup>\n"
        "\t\t\t<onclick>RunScript(context.jellyfin.favorite,toggle)</onclick>\n"
        "\t\t\t<onclick>Dialog.Close(contextmenu)</onclick>\n"
        "\t\t\t<visible>!String.IsEmpty(Window(Home).Property(Jellyfin.FavReady))</visible>\n"
        "\t\t</control>\n"
        "\t\t<control type=\"grouplist\" id=\"996\">\n"
        "\t\t\t<animation effect=\"slide\" start=\"0,0\" end=\"0,65\" time=\"0\" condition=\"!String.IsEmpty(Window(Home).Property(Jellyfin.FavReady))\">Conditional</animation>"
    )
    modified = modified.replace("<control type=\"grouplist\" id=\"996\">", button_9001, 1)

    if modified != current_raw:
        try:
            with open(xml_path, "w", encoding="utf-8") as f:
                f.write(modified)
            xbmc.log(f"[JF Fav Patcher] Successfully patched {xml_path} ({PATCH_TAG})", xbmc.LOGINFO)
            return True
        except Exception as e:
            xbmc.log(f"[JF Fav Patcher] Write error: {e}", xbmc.LOGERROR)
    return False

class SkinMonitor(xbmc.Monitor):
    def onNotification(self, sender, method, data):
        if method in ("GUI.OnScreensaverDeactivated", "System.OnWake"):
            patch_dialog_xml()

def capture_native_focus():
    if xbmc.getCondVisibility("Window.IsActive(contextmenu)"):
        return
    win_id = xbmcgui.getCurrentWindowId()
    if win_id in (10106, 9999):
        return
    try:
        win = xbmcgui.Window(win_id)
        ctrl = win.getFocus()
        if not hasattr(ctrl, "getSelectedItem"):
            return
        li = ctrl.getSelectedItem()
        if not li:
            return
        snap = {
            "_src": f"NativeFocus(win={win_id},ctrl={ctrl.getId()})",
            "Label": (li.getLabel() or "").strip(),
            "Path": (li.getPath() or "").strip(),
        }
        tag = li.getVideoInfoTag()
        if tag:
            dbid = tag.getDbId()
            if dbid and dbid > 0:
                snap["DBID"] = str(dbid)
            mtype = (tag.getMediaType() or "").strip().lower()
            if mtype:
                snap["DBTYPE"] = mtype
            title = (tag.getTitle() or "").strip()
            if title:
                snap["Title"] = title
            show_title = (tag.getTVShowTitle() or "").strip()
            if show_title:
                snap["TVShowTitle"] = show_title
            year = tag.getYear()
            if year and year > 0:
                snap["Year"] = str(year)
            imdb = (tag.getIMDBNumber() or "").strip()
            if imdb:
                snap["IMDBNumber"] = imdb
            for provider in ("tmdb", "imdb", "tvdb"):
                uid = (tag.getUniqueID(provider) or "").strip()
                if uid:
                    snap[f"UniqueID({provider})"] = uid
        snap = {k: v for k, v in snap.items() if v}
        if len(snap) > 1:
            xbmcgui.Window(10000).setProperty(SNAP_PROP, json.dumps(snap))
    except Exception:
        pass

if __name__ == "__main__":
    monitor = SkinMonitor()
    if patch_dialog_xml():
        xbmc.executebuiltin("ReloadSkin()")
    while not monitor.abortRequested():
        capture_native_focus()
        if monitor.waitForAbort(0.25):
            break
