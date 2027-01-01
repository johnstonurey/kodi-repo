import copy
import os
import xml.etree.ElementTree as ET
import xbmc
import xbmcgui
import xbmcvfs

PATCH_MARKER = "9001"
OLD_KEYMAP = "special://profile/keymaps/jellyfin_favorite.xml"

def notify(msg):
    xbmc.log(f"[context.jellyfin.favorite] {msg}", xbmc.LOGINFO)
    xbmcgui.Dialog().notification("JF Fav Patcher", msg, xbmcgui.NOTIFICATION_INFO, 3500)

def cleanup_old_keymap():
    path = xbmcvfs.translatePath(OLD_KEYMAP)
    if os.path.exists(path):
        try:
            os.remove(path)
            xbmc.executebuiltin("Action(reloadkeymaps)")
        except Exception as e:
            xbmc.log(f"[context.jellyfin.favorite] Keymap cleanup error: {e}", xbmc.LOGERROR)

def find_dialog_xml():
    skin_id = xbmc.getSkinDir()
    candidates = [
        xbmcvfs.translatePath(f"special://home/addons/{skin_id}/xml/DialogContextMenu.xml"),
        xbmcvfs.translatePath(f"special://home/addons/{skin_id}/1080i/DialogContextMenu.xml"),
        xbmcvfs.translatePath("special://skin/xml/DialogContextMenu.xml"),
        xbmcvfs.translatePath("special://skin/1080i/DialogContextMenu.xml"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None

def patch_active_skin():
    xml_path = find_dialog_xml()
    if not xml_path or not os.access(xml_path, os.W_OK):
        return False

    try:
        bak_path = xml_path + ".jf_bak"
        if os.path.exists(bak_path):
            with open(bak_path, "r", encoding="utf-8") as f:
                raw = f.read()
        else:
            with open(xml_path, "r", encoding="utf-8") as f:
                raw = f.read()
            with open(bak_path, "w", encoding="utf-8") as f:
                f.write(raw)

        # Check if already patched with v1.2.2 wrapper
        with open(xml_path, "r", encoding="utf-8") as f:
            current_raw = f.read()
        if "jf_fav_wrapper" in current_raw:
            return False

        root = ET.fromstring(raw)
        tree = ET.ElementTree(root)

        # 1. Run check script on dialog open
        onload_cmd = "RunScript(context.jellyfin.favorite,check)"
        onload_el = ET.Element("onload")
        onload_el.text = onload_cmd
        root.insert(0, onload_el)

        # 2. Find grouplist 996 and button 1000
        parent_map = {child: parent for parent in root.iter() for child in parent}
        list_ctrl = None
        btn_1000 = None
        for ctrl in root.iter("control"):
            cid = ctrl.attrib.get("id")
            if cid == "996":
                list_ctrl = ctrl
            elif cid == "1000":
                btn_1000 = ctrl

        if list_ctrl is None:
            notify("No id=996 found in DialogContextMenu.xml")
            return False

        container = parent_map[list_ctrl]

        # Capture original position/size from grouplist 996
        orig_left = (list_ctrl.findtext("left") or "0").strip()
        orig_top = (list_ctrl.findtext("top") or "100").strip()
        orig_width = (list_ctrl.findtext("width") or "450").strip()
        orig_height = (list_ctrl.findtext("height") or "325").strip()

        # Build wrapper grouplist so 9001 and 996 stack cleanly with zero gap when 9001 is hidden
        wrapper = ET.Element("control", {"type": "grouplist", "id": "9000"})
        ET.SubElement(wrapper, "description").text = "jf_fav_wrapper"
        ET.SubElement(wrapper, "left").text = orig_left
        ET.SubElement(wrapper, "top").text = orig_top
        ET.SubElement(wrapper, "width").text = orig_width
        ET.SubElement(wrapper, "height").text = orig_height
        ET.SubElement(wrapper, "orientation").text = "vertical"
        ET.SubElement(wrapper, "itemgap").text = "0"
        ET.SubElement(wrapper, "usecontrolcoords").text = "true"

        # Clone button 1000 styling for 9001
        if btn_1000 is not None:
            fav_btn = copy.deepcopy(btn_1000)
            fav_btn.attrib["id"] = PATCH_MARKER
            for tag in ("top", "label", "label2", "onclick", "visible", "onup", "ondown"):
                for old in fav_btn.findall(tag):
                    fav_btn.remove(old)

            # Hide Kodi-native Add/Remove to favourites on button 1000
            hide_cond = "!String.IsEqual(Control.GetLabel(1000),$LOCALIZE[14076]) + !String.IsEqual(Control.GetLabel(1000),$LOCALIZE[14077])"
            existing_vis = btn_1000.find("visible")
            if existing_vis is not None and (existing_vis.text or "").strip():
                existing_vis.text = f"({existing_vis.text.strip()}) + ({hide_cond})"
            else:
                ET.SubElement(btn_1000, "visible").text = hide_cond
        else:
            fav_btn = ET.Element("control", {"type": "button", "id": PATCH_MARKER})
            ET.SubElement(fav_btn, "left").text = "25"
            ET.SubElement(fav_btn, "width").text = "400"
            ET.SubElement(fav_btn, "height").text = "65"
            ET.SubElement(fav_btn, "align").text = "center"

        ET.SubElement(fav_btn, "label").text = "$INFO[Window(Home).Property(Jellyfin.FavLabel)]"
        ET.SubElement(fav_btn, "onclick").text = "Dialog.Close(contextmenu)"
        ET.SubElement(fav_btn, "onclick").text = "RunScript(context.jellyfin.favorite,toggle)"
        ET.SubElement(fav_btn, "visible").text = "String.IsEqual(Window(Home).Property(Jellyfin.FavReady),true)"
        ET.SubElement(fav_btn, "ondown").text = "996"

        # Adjust grouplist 996 inside wrapper so it sits directly below 9001
        for tag in ("left", "top"):
            el = list_ctrl.find(tag)
            if el is not None:
                el.text = "0"
        ET.SubElement(list_ctrl, "onup").text = PATCH_MARKER
        ET.SubElement(list_ctrl, "onfocus", {"condition": "String.IsEqual(Window(Home).Property(Jellyfin.FavReady),true)"}).text = f"SetFocus({PATCH_MARKER})"

        idx = list(container).index(list_ctrl)
        container.remove(list_ctrl)
        wrapper.append(fav_btn)
        wrapper.append(list_ctrl)
        container.insert(idx, wrapper)

        ET.indent(tree, space="    ")
        tree.write(xml_path, encoding="utf-8", xml_declaration=True)
        notify("Patched DialogContextMenu.xml (v1.2.2)! Restart Kodi once.")
        return True
    except Exception as e:
        notify(f"Patch error: {e}")
        return False

if __name__ == "__main__":
    cleanup_old_keymap()
    patch_active_skin()

    monitor = xbmc.Monitor()
    last_skin = xbmc.getSkinDir()
    while not monitor.abortRequested():
        if monitor.waitForAbort(10):
            break
        cur_skin = xbmc.getSkinDir()
        if cur_skin != last_skin:
            last_skin = cur_skin
            patch_active_skin()
