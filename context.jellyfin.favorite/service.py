import copy
import os
import xml.etree.ElementTree as ET
import xbmc
import xbmcgui
import xbmcvfs

PATCH_MARKER = "9001"
PATCH_TAG = "jf_fav_patch_v130"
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

def is_tainted(xml_text):
    markers = ("9001", "jf_fav_wrapper", "jf_fav_slide", "jf_fav_patch", "context.jellyfin.favorite")
    return any(m in xml_text for m in markers)

def get_clean_source(xml_path):
    skin_id = xbmc.getSkinDir()
    addon_data_dir = xbmcvfs.translatePath("special://profile/addon_data/context.jellyfin.favorite/")
    os.makedirs(addon_data_dir, exist_ok=True)
    safe_bak = os.path.join(addon_data_dir, f"{skin_id}_DialogContextMenu.xml.bak")

    # Remove any legacy .jf_bak inside the skin folder
    legacy_bak = xml_path + ".jf_bak"
    if os.path.exists(legacy_bak):
        try:
            os.remove(legacy_bak)
        except Exception:
            pass

    with open(xml_path, "r", encoding="utf-8") as f:
        live_raw = f.read()

    # If live XML is clean (e.g. fresh skin install), refresh our safe backup from it
    if not is_tainted(live_raw):
        with open(safe_bak, "w", encoding="utf-8") as f:
            f.write(live_raw)
        return live_raw

    # Otherwise restore from safe backup if untainted
    if os.path.exists(safe_bak):
        with open(safe_bak, "r", encoding="utf-8") as f:
            bak_raw = f.read()
        if not is_tainted(bak_raw):
            return bak_raw

    return None

def patch_active_skin():
    xml_path = find_dialog_xml()
    if not xml_path or not os.access(xml_path, os.W_OK):
        return False

    try:
        with open(xml_path, "r", encoding="utf-8") as f:
            current_raw = f.read()
        if PATCH_TAG in current_raw:
            return False

        clean_raw = get_clean_source(xml_path)
        if not clean_raw:
            notify("Please reinstall skin once so a clean DialogContextMenu.xml can be backed up.")
            return False

        root = ET.fromstring(clean_raw)
        tree = ET.ElementTree(root)

        onload_el = ET.Element("onload")
        onload_el.text = "RunScript(context.jellyfin.favorite,check)"
        root.insert(0, onload_el)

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
        orig_top = (list_ctrl.findtext("top") or "100").strip()
        btn_height = "65"
        if btn_1000 is not None and btn_1000.findtext("height"):
            btn_height = btn_1000.findtext("height").strip()

        if btn_1000 is not None:
            fav_btn = copy.deepcopy(btn_1000)
            fav_btn.attrib["id"] = PATCH_MARKER
            for tag in ("top", "label", "label2", "onclick", "visible", "onup", "ondown"):
                for old in fav_btn.findall(tag):
                    fav_btn.remove(old)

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
            ET.SubElement(fav_btn, "height").text = btn_height
            ET.SubElement(fav_btn, "align").text = "center"

        ET.SubElement(fav_btn, "description").text = PATCH_TAG
        ET.SubElement(fav_btn, "top").text = orig_top
        ET.SubElement(fav_btn, "label").text = "$INFO[Window(Home).Property(Jellyfin.FavLabel)]"
        ET.SubElement(fav_btn, "onclick").text = "Dialog.Close(contextmenu)"
        ET.SubElement(fav_btn, "onclick").text = "RunScript(context.jellyfin.favorite,toggle)"
        ET.SubElement(fav_btn, "visible").text = "String.IsEqual(Window(Home).Property(Jellyfin.FavReady),true)"
        ET.SubElement(fav_btn, "ondown").text = "996"

        anim = ET.SubElement(list_ctrl, "animation", {
            "effect": "slide",
            "end": f"0,{btn_height}",
            "time": "0",
            "condition": "String.IsEqual(Window(Home).Property(Jellyfin.FavReady),true)",
        })
        anim.text = "Conditional"
        ET.SubElement(list_ctrl, "onup").text = PATCH_MARKER
        ET.SubElement(list_ctrl, "onfocus", {
            "condition": "String.IsEqual(Window(Home).Property(Jellyfin.FavReady),true)"
        }).text = f"SetFocus({PATCH_MARKER})"

        idx = list(container).index(list_ctrl)
        container.insert(idx, fav_btn)

        ET.indent(tree, space="    ")
        tree.write(xml_path, encoding="utf-8", xml_declaration=True)
        notify("Patched DialogContextMenu.xml (v1.3.0)! Restart Kodi once.")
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
