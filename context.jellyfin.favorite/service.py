import copy
import os
import xml.etree.ElementTree as ET
import xbmc
import xbmcvfs

PATCH_MARKER = "9001"
OLD_KEYMAP = "special://profile/keymaps/jellyfin_favorite.xml"

def cleanup_old_keymap():
    path = xbmcvfs.translatePath(OLD_KEYMAP)
    if os.path.exists(path):
        try:
            os.remove(path)
            xbmc.executebuiltin("Action(reloadkeymaps)")
            xbmc.log("[context.jellyfin.favorite] Removed legacy jellyfin_favorite.xml keymap", xbmc.LOGINFO)
        except Exception as e:
            xbmc.log(f"[context.jellyfin.favorite] Keymap cleanup error: {e}", xbmc.LOGERROR)

def find_dialog_xml():
    skin_dir = xbmcvfs.translatePath("special://skin/")
    for sub in ("xml", "1080i", "720p"):
        candidate = os.path.join(skin_dir, sub, "DialogContextMenu.xml")
        if os.path.isfile(candidate):
            return candidate
    return None

def patch_active_skin():
    xml_path = find_dialog_xml()
    if not xml_path or not os.access(xml_path, os.W_OK):
        return False

    try:
        with open(xml_path, "r", encoding="utf-8") as f:
            raw = f.read()

        if f'id="{PATCH_MARKER}"' in raw:
            return False

        # Backup original once
        bak_path = xml_path + ".jf_bak"
        if not os.path.exists(bak_path):
            with open(bak_path, "w", encoding="utf-8") as f:
                f.write(raw)

        tree = ET.parse(xml_path)
        root = tree.getroot()

        # 1. Add <onload> hook to check Jellyfin favorite state on dialog open
        onload_cmd = "RunScript(context.jellyfin.favorite,check)"
        has_onload = any((el.text or "").strip() == onload_cmd for el in root.findall("onload"))
        if not has_onload:
            onload_el = ET.Element("onload")
            onload_el.text = onload_cmd
            root.insert(0, onload_el)

        # 2. Locate grouplist id="996" and its parent container
        parent_map = {child: parent for parent in root.iter() for child in parent}
        grouplist = None
        for ctrl in root.iter("control"):
            if ctrl.attrib.get("id") == "996":
                grouplist = ctrl
                break

        if grouplist is None:
            xbmc.log("[context.jellyfin.favorite] Could not find grouplist 996 in DialogContextMenu.xml", xbmc.LOGWARNING)
            return False

        container = parent_map[grouplist]

        # 3. Clone template button id="1000" (or build clean fallback button)
        btn_1000 = None
        for ctrl in root.iter("control"):
            if ctrl.attrib.get("id") == "1000":
                btn_1000 = ctrl
                break

        if btn_1000 is not None:
            fav_btn = copy.deepcopy(btn_1000)
            fav_btn.attrib["id"] = PATCH_MARKER
            for tag in ("label", "label2", "onclick", "visible"):
                for old in fav_btn.findall(tag):
                    fav_btn.remove(old)

            # Hide Kodi-native local Add/Remove to favourites on button 1000
            hide_cond = "!String.IsEqual(Control.GetLabel(1000),$LOCALIZE[14076]) + !String.IsEqual(Control.GetLabel(1000),$LOCALIZE[14077])"
            existing_vis = btn_1000.find("visible")
            if existing_vis is not None and (existing_vis.text or "").strip():
                existing_vis.text = f"({existing_vis.text.strip()}) + ({hide_cond})"
            else:
                vis_1000 = ET.SubElement(btn_1000, "visible")
                vis_1000.text = hide_cond
        else:
            fav_btn = ET.Element("control", {"type": "button", "id": PATCH_MARKER})
            ET.SubElement(fav_btn, "width").text = "400"
            ET.SubElement(fav_btn, "height").text = "60"
            ET.SubElement(fav_btn, "align").text = "center"
            ET.SubElement(fav_btn, "aligny").text = "center"

        lbl = ET.SubElement(fav_btn, "label")
        lbl.text = "$INFO[Window(Home).Property(Jellyfin.FavLabel)]"

        clk = ET.SubElement(fav_btn, "onclick")
        clk.text = "Dialog.Close(contextmenu)"
        clk2 = ET.SubElement(fav_btn, "onclick")
        clk2.text = "RunScript(context.jellyfin.favorite,toggle)"

        vis = ET.SubElement(fav_btn, "visible")
        vis.text = "String.IsEqual(Window(Home).Property(Jellyfin.FavReady),true)"

        # Insert custom button right above grouplist 996
        idx = list(container).index(grouplist)
        container.insert(idx, fav_btn)

        # Ensure D-pad down from 9001 moves smoothly into 996 (and up from 996 moves to 9001)
        if fav_btn.find("ondown") is None:
            ET.SubElement(fav_btn, "ondown").text = "996"
        if grouplist.find("onup") is None:
            ET.SubElement(grouplist, "onup").text = PATCH_MARKER

        ET.indent(tree, space="    ")
        tree.write(xml_path, encoding="utf-8", xml_declaration=True)
        xbmc.log(f"[context.jellyfin.favorite] Patched {xml_path} successfully", xbmc.LOGINFO)
        return True
    except Exception as e:
        xbmc.log(f"[context.jellyfin.favorite] XML patch error: {e}", xbmc.LOGERROR)
        return False

if __name__ == "__main__":
    cleanup_old_keymap()
    if patch_active_skin():
        xbmc.executebuiltin("ReloadSkin()")

    monitor = xbmc.Monitor()
    last_skin = xbmc.getSkinDir()
    while not monitor.abortRequested():
        if monitor.waitForAbort(10):
            break
        cur_skin = xbmc.getSkinDir()
        if cur_skin != last_skin:
            last_skin = cur_skin
            if patch_active_skin():
                xbmc.executebuiltin("ReloadSkin()")
