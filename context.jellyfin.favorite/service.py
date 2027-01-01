import os
import re
import xbmc
import xbmcgui
import xbmcvfs

PATCH_TAG = "jf_fav_patch_v141"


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

    # 1. Trigger check_status() on dialog load
    if "<onload>" not in modified:
        modified = re.sub(
            r"(<window[^>]*>)",
            r"\1\n\t<onload>RunScript(context.jellyfin.favorite,check)</onload>",
            modified,
            count=1,
        )

    # 2. Expand background height from 455 -> 520 when Jellyfin.FavReady is active so row #1 never overflows the bottom
    bg_block = (
        '<control type="group">\n'
        '\t\t\t<visible>String.IsEmpty(Window(Home).Property(Jellyfin.FavReady))</visible>\n'
        '\t\t\t<include content="DialogBackgroundCommons">\n'
        '\t\t\t\t<param name="width" value="530" />\n'
        '\t\t\t\t<param name="height" value="455" />\n'
        '\t\t\t\t<param name="header_label" value="$LOCALIZE[31001]" />\n'
        '\t\t\t\t<param name="header_id" value="2" />\n'
        '\t\t\t</include>\n'
        '\t\t</control>\n'
        '\t\t<control type="group">\n'
        '\t\t\t<visible>!String.IsEmpty(Window(Home).Property(Jellyfin.FavReady))</visible>\n'
        '\t\t\t<include content="DialogBackgroundCommons">\n'
        '\t\t\t\t<param name="width" value="530" />\n'
        '\t\t\t\t<param name="height" value="520" />\n'
        '\t\t\t\t<param name="header_label" value="$LOCALIZE[31001]" />\n'
        '\t\t\t\t<param name="header_id" value="2" />\n'
        '\t\t\t</include>\n'
        '\t\t</control>'
    )
    modified = re.sub(
        r'<include content="DialogBackgroundCommons">.*?</include>',
        bg_block,
        modified,
        count=1,
        flags=re.DOTALL,
    )

    # 3. Inject custom row #1 button (9001) and slide grouplist 996 down by 65px when ready
    button_9001 = (
        f'<!-- {PATCH_TAG} -->\n'
        '\t\t<control type="button" id="9001">\n'
        '\t\t\t<left>0</left>\n'
        '\t\t\t<top>65</top>\n'
        '\t\t\t<width>530</width>\n'
        '\t\t\t<height>65</height>\n'
        '\t\t\t<font>font13</font>\n'
        '\t\t\t<align>center</align>\n'
        '\t\t\t<aligny>center</aligny>\n'
        '\t\t\t<textoffsetx>20</textoffsetx>\n'
        '\t\t\t<textcolor>grey</textcolor>\n'
        '\t\t\t<focusedcolor>white</focusedcolor>\n'
        '\t\t\t<texturefocus colordiffuse="button_focus">lists/focus.png</texturefocus>\n'
        '\t\t\t<texturenofocus />\n'
        '\t\t\t<pulseonselect>false</pulseonselect>\n'
        '\t\t\t<label>$INFO[Window(Home).Property(Jellyfin.FavLabel)]</label>\n'
        '\t\t\t<ondown>996</ondown>\n'
        '\t\t\t<onup>996</onup>\n'
        '\t\t\t<onclick>RunScript(context.jellyfin.favorite,toggle)</onclick>\n'
        '\t\t\t<onclick>Dialog.Close(contextmenu)</onclick>\n'
        '\t\t\t<visible>!String.IsEmpty(Window(Home).Property(Jellyfin.FavReady))</visible>\n'
        '\t\t</control>\n'
        '\t\t<control type="grouplist" id="996">\n'
        '\t\t\t<animation effect="slide" start="0,0" end="0,65" time="0" condition="!String.IsEmpty(Window(Home).Property(Jellyfin.FavReady))">Conditional</animation>'
    )
    modified = modified.replace('<control type="grouplist" id="996">', button_9001, 1)

    # 4. Suppress duplicate native Kodi ("favourites") and plugin.video.jellyfin ("favorites") items on button 1000
    hide_cond = (
        '\t\t\t\t<visible>![!String.IsEmpty(Window(Home).Property(Jellyfin.FavReady)) + '
        '[String.IsEqual(Control.GetLabel(1000),$LOCALIZE[14076]) | '
        'String.IsEqual(Control.GetLabel(1000),$LOCALIZE[14077]) | '
        'String.IsEqual(Control.GetLabel(1000),Add to favorites) | '
        'String.IsEqual(Control.GetLabel(1000),Remove from favorites)]]</visible>\n'
        '\t\t\t</control>'
    )
    modified = re.sub(
        r'(<control type="button" id="1000">.*?)</control>',
        r"\1" + hide_cond,
        modified,
        count=1,
        flags=re.DOTALL,
    )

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
