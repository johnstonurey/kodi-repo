import os
import xbmc
import xbmcvfs

PATCH_TAG = "jf_fav_patch_v207"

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
            modified = modified[:idx+1] + "
	<onload>RunScript(context.jellyfin.favorite,check)</onload>" + modified[idx+1:]

    # Expand background height to fit extra row cleanly
    modified = modified.replace('<param name="height" value="455" />', '<param name="height" value="520" />', 1)

    # Shift bottom scroll indicator down 65px when button 9001 is visible
    modified = modified.replace(
        '<control type="image" id="998">',
        '<control type="image" id="998">
			<animation effect="slide" start="0,0" end="0,65" time="0" condition="!String.IsEmpty(Window(Home).Property(Jellyfin.FavReady))">Conditional</animation>',
        1,
    )

    button_9001 = (
        f"<!-- {PATCH_TAG} -->
"
        '		<control type="button" id="9001">
'
        '			<left>0</left>
'
        '			<top>100</top>
'
        '			<width>450</width>
'
        '			<height>65</height>
'
        '			<font>font13</font>
'
        '			<align>center</align>
'
        '			<aligny>center</aligny>
'
        '			<textoffsetx>20</textoffsetx>
'
        '			<textcolor>grey</textcolor>
'
        '			<focusedcolor>white</focusedcolor>
'
        '			<texturefocus colordiffuse="button_focus">lists/focus.png</texturefocus>
'
        '			<texturenofocus />
'
        '			<pulseonselect>false</pulseonselect>
'
        '			<label>$INFO[Window(Home).Property(Jellyfin.FavLabel)]</label>
'
        '			<ondown>1001</ondown>
'
        '			<onup>1001</onup>
'
        '			<onclick>RunScript(context.jellyfin.favorite,toggle)</onclick>
'
        '			<onclick>Dialog.Close(contextmenu)</onclick>
'
        '			<visible>!String.IsEmpty(Window(Home).Property(Jellyfin.FavReady))</visible>
'
        '		</control>
'
        '		<control type="grouplist" id="996">
'
        '			<animation effect="slide" start="0,0" end="0,65" time="0" condition="!String.IsEmpty(Window(Home).Property(Jellyfin.FavReady))">Conditional</animation>'
    )
    modified = modified.replace('<control type="grouplist" id="996">', button_9001, 1)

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

if __name__ == "__main__":
    monitor = SkinMonitor()
    if patch_dialog_xml():
        xbmc.executebuiltin("ReloadSkin()")
    monitor.waitForAbort()
