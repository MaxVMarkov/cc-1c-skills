#!/usr/bin/env python3
# cfe-form-update v1.0 — Поиск и обновление устаревших заимствованных форм расширения (CFE)
# Source: https://github.com/Nikolay-Shirokov/cc-1c-skills

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from copy import deepcopy
from lxml import etree

COMPANION_TAGS = {
    "ExtendedTooltip", "ContextMenu", "SearchStringAddition",
    "ViewStatusAddition", "SearchControlAddition",
}
SKIP_COMPARE_TAGS = {"ChoiceParameterLinks", "TypeLink"}
SOURCE_IGNORE_PROPS = {"CommandName", "CommandSet", "ChoiceParameterLinks", "TypeLink", "Width"}
SOURCE_DATA_PATH_PROPS = {
    "DataPath", "TitleDataPath", "FooterDataPath", "HeaderDataPath",
    "MultipleValueDataPath", "MultipleValuePresentDataPath", "RowPictureDataPath",
}
SOURCE_STD_PATH_ALIASES = {
    "number": "Номер", "date": "Дата", "ref": "Ссылка",
    "description": "Наименование", "code": "Код", "deletionmark": "ПометкаУдаления",
}
FORM_STRUCTURAL_SECTIONS = {
    "Events", "Attributes", "Commands", "Parameters", "CommandInterface", "BaseForm",
}
ROOT_NON_PROPS = FORM_STRUCTURAL_SECTIONS | {"ChildItems", "AutoCommandBar"}

DIR2TYPE = {
    "Catalogs": "Catalog", "Documents": "Document", "DataProcessors": "DataProcessor",
    "Reports": "Report", "InformationRegisters": "InformationRegister",
    "AccumulationRegisters": "AccumulationRegister", "AccountingRegisters": "AccountingRegister",
    "CalculationRegisters": "CalculationRegister", "ChartsOfCharacteristicTypes": "ChartOfCharacteristicTypes",
    "ChartsOfAccounts": "ChartOfAccounts", "ChartsOfCalculationTypes": "ChartOfCalculationTypes",
    "BusinessProcesses": "BusinessProcess", "Tasks": "Task", "ExchangePlans": "ExchangePlan",
    "DocumentJournals": "DocumentJournal", "CommonForms": "CommonForm", "Enums": "Enum",
    "Constants": "Constant", "Sequences": "Sequence", "ExternalDataSources": "ExternalDataSource",
    "FilterCriteria": "FilterCriterion", "SettingsStorages": "SettingsStorage",
    "CommandGroups": "CommandGroup", "DocumentNumerators": "DocumentNumerator",
}

def parse_cli_args(parser, argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    names = {s.lower(): s for a in parser._actions for s in a.option_strings}
    out = []
    for i, tok in enumerate(argv):
        low = tok.lower()
        if tok.startswith("-") and low in names:
            out.append(names[low])
        elif out and out[-1] in ("-Mode",) and low in ("check", "update"):
            out.append(low)
        else:
            out.append(tok)
    return parser.parse_args(out)

def localname(el):
    if el is None or not isinstance(el.tag, str):
        return ""
    return etree.QName(el).localname

def child_local(node, name):
    if node is None:
        return None
    for c in node:
        if isinstance(c.tag, str) and localname(c) == name:
            return c
    return None

def children_local(node, name):
    if node is None:
        return []
    return [c for c in node if isinstance(c.tag, str) and localname(c) == name]

def parse_xml(path):
    parser = etree.XMLParser(remove_blank_text=True)
    return etree.parse(path, parser).getroot()

def read_text(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        return fh.read()

def norm_text(val):
    if not val:
        return ""
    return re.sub(r"\s+", " ", val.replace("\r\n", "\n").replace("\r", "\n")).strip()

def canon_node(node, ignore_id=False, drop_tags=None, tilde=False):
    if node is None or not isinstance(node.tag, str):
        return ""
    ln = localname(node)
    if drop_tags and ln in drop_tags:
        return ""
    attrs = []
    for k, v in node.attrib.items():
        kl = etree.QName(k).localname
        if ignore_id and kl == "id":
            continue
        attrs.append((kl, v))
    attrs.sort()
    parts = []
    t = norm_text(node.text)
    if t and tilde and (ln.endswith("DataPath") or ln == "Field") and t.startswith("~"):
        t = t[1:]
    if t:
        parts.append(t)
    for c in node:
        if not isinstance(c.tag, str):
            continue
        cln = localname(c)
        if drop_tags and cln in drop_tags:
            continue
        s = canon_node(c, ignore_id=ignore_id, drop_tags=drop_tags, tilde=tilde)
        if s:
            parts.append(s)
        tt = norm_text(c.tail)
        if tt:
            parts.append(tt)
    head = "<" + ln
    if attrs:
        head += " " + " ".join(str(k) + "=" + str(v) for k, v in attrs)
    head += ">"
    return head + "".join(parts) + "</>"

def is_element_node(node):
    return isinstance(node.tag, str) and node.get("name") and node.get("id") is not None

def is_primary_element(node):
    return is_element_node(node) and localname(node) not in COMPANION_TAGS

def build_primary_index(part):
    idx = {}
    order = [0]

    def register(node, parent_name, ancestors, siblings, pos):
        name = node.get("name")
        if not name:
            return
        key = name.lower()
        if key in idx:
            return
        rec = {
            "name": name, "node": node, "parent": parent_name, "anc": list(ancestors),
            "siblings": list(siblings), "pos": pos, "order": order[0],
        }
        order[0] += 1
        idx[key] = rec

        kids = []
        for c in node:
            if not isinstance(c.tag, str):
                continue
            if localname(c) == "ChildItems":
                for cc in c:
                    if is_primary_element(cc):
                        kids.append(cc)
            elif is_primary_element(c):
                kids.append(c)
        names = [k.get("name") for k in kids]
        for i, k in enumerate(kids):
            register(k, name, ancestors + [name], names, i)

    kids = []
    for c in part:
        if not isinstance(c.tag, str):
            continue
        if localname(c) == "ChildItems":
            for cc in c:
                if is_primary_element(cc):
                    kids.append(cc)
        elif is_primary_element(c):
            kids.append(c)
    names = [k.get("name") for k in kids]
    for i, k in enumerate(kids):
        register(k, "", [], names, i)
    return idx

def prop_map(node, root=False):
    m = {}
    if node is None:
        return m
    for c in node:
        if not isinstance(c.tag, str):
            continue
        ln = localname(c)
        if ln in ("ChildItems", "Events") or ln in COMPANION_TAGS:
            continue
        if is_element_node(c):
            continue
        if root and ln in FORM_STRUCTURAL_SECTIONS:
            continue
        key = ln
        n = 2
        while key in m:
            key = ln + "#" + str(n)
            n += 1
        m[key] = c
    return m

def prop_diff_keys(elem_a, elem_b, root=False):
    ma = prop_map(elem_a, root=root)
    mb = prop_map(elem_b, root=root)
    keys = []
    for k in sorted(set(ma) | set(mb)):
        va = canon_node(ma[k], ignore_id=True, tilde=True) if k in ma else None
        vb = canon_node(mb[k], ignore_id=True, tilde=True) if k in mb else None
        if va != vb:
            keys.append(k)
    return keys, ma, mb

def normalize_source_data_path(node):
    if node is None:
        return ""
    text = norm_text(node.text or "")
    if text.startswith("~"):
        text = text[1:]
    parts = text.split(".")
    for i in range(1, len(parts)):
        seg = parts[i]
        low = seg.lower()
        if low in SOURCE_STD_PATH_ALIASES and ":" not in seg and "/" not in seg:
            parts[i] = SOURCE_STD_PATH_ALIASES[low]
    return ".".join(parts)

def source_prop_equiv(key, node_a, node_b):
    if key in SOURCE_DATA_PATH_PROPS:
        if node_a is None or node_b is None:
            return True
        return normalize_source_data_path(node_a) == normalize_source_data_path(node_b)
    va = canon_node(node_a, ignore_id=True, tilde=True) if node_a is not None else None
    vb = canon_node(node_b, ignore_id=True, tilde=True) if node_b is not None else None
    if va == vb:
        return True
    if key == "HorizontalStretch" and (va is None or vb is None):
        return (va or vb) == "<HorizontalStretch>false</>"
    if key == "ChoiceHistoryOnInput" and (va is None or vb is None):
        return (va or vb) == "<ChoiceHistoryOnInput>DontUse</>"
    if key in ("ReadOnly", "Title") and (va is None or vb is None):
        return True
    return False

def source_prop_diff_keys(elem_a, elem_b, root=False):
    ma = prop_map(elem_a, root=root)
    mb = prop_map(elem_b, root=root)
    keys = []
    for k in sorted(set(ma) | set(mb)):
        if root:
            if k == "CommandSet":
                continue
            va = canon_node(ma[k], ignore_id=True, tilde=True) if k in ma else None
            vb = canon_node(mb[k], ignore_id=True, tilde=True) if k in mb else None
            if va != vb:
                keys.append(k)
        else:
            if k in SOURCE_IGNORE_PROPS:
                continue
            if not source_prop_equiv(k, ma.get(k), mb.get(k)):
                keys.append(k)
    return keys, ma, mb

def read_events(node):
    res = []
    ev = child_local(node, "Events")
    if ev is None:
        return res
    for e in ev:
        if isinstance(e.tag, str) and localname(e) == "Event":
            res.append((e.get("name") or "", e.get("callType") or "", norm_text(e.text)))
    return res

def companions_map(node):
    res = {}
    if node is None:
        return res
    for c in node:
        if isinstance(c.tag, str) and localname(c) in COMPANION_TAGS:
            res.setdefault(localname(c), []).append(c)
    return res

def companion_canon(node):
    if node is None or not isinstance(node.tag, str):
        return ""
    ln = localname(node)
    attrs = []
    for k, v in node.attrib.items():
        kl = etree.QName(k).localname
        if kl == "id":
            continue
        if kl == "name" and ln in COMPANION_TAGS:
            continue
        attrs.append((kl, v))
    attrs.sort()
    parts = []
    t = norm_text(node.text)
    if t:
        parts.append(t)
    for c in node:
        if not isinstance(c.tag, str):
            continue
        if localname(c) in ("CommandName", "CommandSet"):
            continue
        s = companion_canon(c)
        if s:
            parts.append(s)
        tt = norm_text(c.tail)
        if tt:
            parts.append(tt)
    head = "<" + ln
    if attrs:
        head += " " + " ".join(str(k) + "=" + str(v) for k, v in attrs)
    head += ">"
    return head + "".join(parts) + "</>"

def find_base_form(root):
    return child_local(root, "BaseForm")

def get_form_meta_info(meta_path):
    root = parse_xml(meta_path)
    obj = None
    for c in root:
        if isinstance(c.tag, str):
            obj = c
            break
    if obj is None:
        return None
    props = child_local(obj, "Properties")
    if props is None:
        return None
    ob = child_local(props, "ObjectBelonging")
    if ob is None or norm_text(ob.text) != "Adopted":
        return None
    ext_uuid = child_local(props, "ExtendedConfigurationObject")
    name = child_local(props, "Name")
    obj_uuid = obj.get("uuid")
    return {
        "object_uuid": obj_uuid,
        "extended_uuid": norm_text(ext_uuid.text) if ext_uuid is not None else "",
        "name": norm_text(name.text) if name is not None else "",
        "object_tag": localname(obj),
    }

def base_form_meta_uuid(meta_path):
    if not os.path.isfile(meta_path):
        return ""
    root = parse_xml(meta_path)
    for c in root:
        if isinstance(c.tag, str):
            return c.get("uuid") or ""
    return ""

def resolve_source_form_name(cfg_dir, dir_name, obj_name, form_name, extended_uuid):
    if dir_name == "CommonForms":
        forms_dir = os.path.join(cfg_dir, "CommonForms")
        direct = os.path.join(forms_dir, form_name + ".xml")
        if os.path.isfile(direct) and (not extended_uuid or base_form_meta_uuid(direct).lower() == extended_uuid.lower()):
            return form_name
    else:
        forms_dir = os.path.join(cfg_dir, dir_name, obj_name, "Forms")
        direct = os.path.join(forms_dir, form_name + ".xml")
        if os.path.isfile(direct) and (not extended_uuid or base_form_meta_uuid(direct).lower() == extended_uuid.lower()):
            return form_name
    if extended_uuid and os.path.isdir(forms_dir):
        for fn in sorted(os.listdir(forms_dir)):
            if not fn.lower().endswith(".xml"):
                continue
            p = os.path.join(forms_dir, fn)
            if os.path.isfile(p) and base_form_meta_uuid(p).lower() == extended_uuid.lower():
                return fn[:-4]
    return form_name

def base_form_has_main(bf_node):
    attrs = child_local(bf_node, "Attributes")
    if attrs is None:
        return False
    for a in attrs:
        if isinstance(a.tag, str) and localname(a) == "Attribute":
            mark = child_local(a, "MainAttribute")
            if mark is not None and norm_text(mark.text).lower() == "true":
                return True
    return False

def base_form_main_attr_name(bf_node):
    attrs = child_local(bf_node, "Attributes")
    if attrs is None:
        return None
    for a in attrs:
        if isinstance(a.tag, str) and localname(a) == "Attribute":
            mark = child_local(a, "MainAttribute")
            if mark is not None and norm_text(mark.text).lower() == "true":
                return a.get("name")
    return None

def discover_borrowed_forms(ext_dir, cfg_dir):
    records = []
    seen = set()

    def add_form(dir_name, obj_name, form_name, meta_path):
        if meta_path in seen:
            return
        seen.add(meta_path)
        info = get_form_meta_info(meta_path)
        if info is None:
            return
        if dir_name == "CommonForms":
            rel_dir = "CommonForms"
            ext_form_path = os.path.join(ext_dir, "CommonForms", form_name, "Ext", "Form.xml")
            if not os.path.isfile(ext_form_path):
                return
            source_name = resolve_source_form_name(cfg_dir, dir_name, "", form_name, info["extended_uuid"])
            src_form_path = os.path.join(cfg_dir, "CommonForms", source_name, "Ext", "Form.xml")
            type_name = "CommonForm"
            spec = "CommonForm." + form_name
            temp_rel = os.path.join("CommonForms", source_name, "Ext", "Form.xml")
        else:
            type_name = DIR2TYPE.get(dir_name)
            if not type_name:
                return
            ext_form_path = os.path.join(ext_dir, dir_name, obj_name, "Forms", form_name, "Ext", "Form.xml")
            if not os.path.isfile(ext_form_path):
                return
            source_name = resolve_source_form_name(cfg_dir, dir_name, obj_name, form_name, info["extended_uuid"])
            src_form_path = os.path.join(cfg_dir, dir_name, obj_name, "Forms", source_name, "Ext", "Form.xml")
            spec = type_name + "." + obj_name + ".Form." + form_name
            temp_rel = os.path.join(dir_name, obj_name, "Forms", source_name, "Ext", "Form.xml")
        ext_root = parse_xml(ext_form_path)
        bf = find_base_form(ext_root)
        if bf is None:
            return
        object_spec = ("CommonForm." + source_name) if dir_name == "CommonForms" else (
            type_name + "." + obj_name + ".Form." + source_name)
        records.append({
            "spec": spec, "dir_name": dir_name, "obj_name": obj_name,
            "form_name": form_name, "source_name": source_name, "type_name": type_name,
            "ext_form_path": ext_form_path, "src_form_path": src_form_path,
            "meta_path": meta_path, "has_main": base_form_has_main(bf),
            "object_spec": object_spec, "temp_rel": temp_rel,
        })

    common_dir = os.path.join(ext_dir, "CommonForms")
    if os.path.isdir(common_dir):
        for fn in sorted(os.listdir(common_dir)):
            if fn.lower().endswith(".xml"):
                p = os.path.join(common_dir, fn)
                if os.path.isfile(p):
                    add_form("CommonForms", "", fn[:-4], p)

    for dirpath, dirnames, filenames in os.walk(ext_dir):
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in ("ext", "__pycache__", ".git"))
        if os.path.basename(dirpath).lower() != "forms":
            continue
        obj_dir = os.path.dirname(dirpath)
        dir_name = os.path.basename(os.path.dirname(obj_dir))
        obj_name = os.path.basename(obj_dir)
        if not dir_name or not obj_name:
            continue
        for fn in sorted(filenames):
            if fn.lower().endswith(".xml"):
                add_form(dir_name, obj_name, fn[:-4], os.path.join(dirpath, fn))
    records.sort(key=lambda r: r["spec"].lower())
    return records

def filter_records(records, name_filter):
    if not name_filter:
        return records, []
    parts = [x.strip().lower() for x in name_filter.split(",") if x.strip()]
    selected = []
    matched = set()
    for r in records:
        spec_low = r["spec"].lower()
        hit = False
        for sel in parts:
            if sel == "*" or sel == spec_low or spec_low.startswith(sel + ".") or (sel.endswith(".form.") and spec_low.startswith(sel)):
                hit = True
                matched.add(sel)
        if hit:
            selected.append(r)
    missing = [s for s in parts if s not in matched and s != "*"]
    return selected, missing

def sibling_script(skill_name, script_name):
    skills_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(skills_dir, skill_name, "scripts", script_name)

def run_python_script(script_path, args, timeout=240):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    cmd = [sys.executable, "-X", "utf8", script_path] + args
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, timeout=timeout)

def create_temp_extension(cfg_dir, tmp_dir):
    init_py = sibling_script("cfe-init", "cfe-init.py")
    if not os.path.isfile(init_py):
        raise RuntimeError("Не найден скрипт cfe-init.py рядом с навыком (нужен навык cfe-init)")
    res = run_python_script(init_py, [
        "-Name", "ВремФормыРасширения", "-OutputDir", tmp_dir,
        "-ConfigPath", cfg_dir, "-NoRole",
    ])
    if res.returncode != 0:
        raise RuntimeError("cfe-init завершился с ошибкой: " + (res.stderr or res.stdout).strip()[-800:])

def render_fresh_skeleton(tmp_ext, cfg_dir, rec):
    borrow_py = sibling_script("cfe-borrow", "cfe-borrow.py")
    if not os.path.isfile(borrow_py):
        raise RuntimeError("Не найден скрипт cfe-borrow.py рядом с навыком (нужен навык cfe-borrow)")
    args = ["-ExtensionPath", tmp_ext, "-ConfigPath", cfg_dir, "-Object", rec["object_spec"]]
    if rec["has_main"]:
        args += ["-BorrowMainAttribute", "Form"]
    res = run_python_script(borrow_py, args)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout).strip()[-800:])
    path = os.path.join(tmp_ext, rec["temp_rel"])
    if not os.path.isfile(path):
        raise RuntimeError("cfe-borrow не создал ожидаемый Form.xml: " + rec["temp_rel"])
    return path

def md_property_name(el):
    props = child_local(el, "Properties")
    if props is None:
        return None
    nm = child_local(props, "Name")
    if nm is None:
        return None
    val = norm_text(nm.text)
    return val or None

def object_metadata_maps(meta_path):
    attrs = {}
    ts = {}
    ts_attrs = {}
    root = parse_xml(meta_path)
    obj = None
    for c in root:
        if isinstance(c.tag, str):
            obj = c
            break
    if obj is None:
        return attrs, ts, ts_attrs
    co = child_local(obj, "ChildObjects")
    if co is None:
        return attrs, ts, ts_attrs
    for c in co:
        if not isinstance(c.tag, str):
            continue
        ln = localname(c)
        name = md_property_name(c)
        if not name:
            continue
        low = name.lower()
        if ln == "TabularSection":
            ts[low] = c.get("uuid") or ""
            tco = child_local(c, "ChildObjects")
            if tco is not None:
                for tc in tco:
                    if isinstance(tc.tag, str) and localname(tc) == "Attribute":
                        tn = md_property_name(tc)
                        if tn and tc.get("uuid"):
                            ts_attrs[low + "|" + tn.lower()] = tc.get("uuid")
        elif ln in ("Attribute", "Dimension", "Resource", "AddressingAttribute",
                    "AccountingFlag", "ExtDimensionAccountingFlag"):
            if c.get("uuid"):
                attrs[low] = c.get("uuid")
    return attrs, ts, ts_attrs

def extension_visible_maps(meta_path):
    names = set()
    ts_cols = {}
    root = parse_xml(meta_path)
    obj = None
    for c in root:
        if isinstance(c.tag, str):
            obj = c
            break
    if obj is None:
        return names, ts_cols
    co = child_local(obj, "ChildObjects")
    if co is None:
        return names, ts_cols
    for c in co:
        if not isinstance(c.tag, str):
            continue
        ln = localname(c)
        name = md_property_name(c)
        if not name:
            continue
        low = name.lower()
        if ln == "TabularSection":
            names.add(low)
            cols = set()
            tco = child_local(c, "ChildObjects")
            if tco is not None:
                for tc in tco:
                    if isinstance(tc.tag, str) and localname(tc) == "Attribute":
                        tn = md_property_name(tc)
                        if tn:
                            cols.add(tn.lower())
            ts_cols[low] = cols
        elif ln in ("Attribute", "Dimension", "Resource", "AddressingAttribute",
                    "AccountingFlag", "ExtDimensionAccountingFlag"):
            names.add(low)
    return names, ts_cols

def build_path_encoder(rec, ext_dir, cfg_dir, ext_root, old_bf):
    if rec.get("dir_name") == "CommonForms":
        return None
    main_name = base_form_main_attr_name(old_bf)
    if not main_name:
        return None
    e_sec = child_local(ext_root, "Attributes")
    e_main = find_attr(e_sec, main_name)
    if e_main is None or not e_main.get("id"):
        return None
    base_md = os.path.join(cfg_dir, rec["dir_name"], rec["obj_name"] + ".xml")
    ext_md = os.path.join(ext_dir, rec["dir_name"], rec["obj_name"] + ".xml")
    if not os.path.isfile(base_md) or not os.path.isfile(ext_md):
        return None
    base_attrs, base_ts, base_ts_attrs = object_metadata_maps(base_md)
    if not base_attrs and not base_ts:
        return None
    visible_names, visible_ts = extension_visible_maps(ext_md)
    return {
        "main_name": main_name, "main_id": e_main.get("id"),
        "base_attrs": base_attrs, "base_ts": base_ts, "base_ts_attrs": base_ts_attrs,
        "visible_names": visible_names, "visible_ts": visible_ts,
    }

def encode_path_text(raw, ctx):
    if not raw or ctx is None:
        return raw
    stripped = raw.strip()
    if not stripped:
        return raw
    tilde = stripped.startswith("~")
    work = stripped[1:] if tilde else stripped
    parts = work.split(".")
    if len(parts) < 2 or parts[0].lower() != ctx["main_name"].lower():
        return raw
    seg1 = re.sub(r"\[.*$", "", parts[1])
    s1 = seg1.lower()
    if s1 in ctx["visible_names"]:
        if s1 in ctx["visible_ts"] and len(parts) >= 3:
            seg2 = re.sub(r"\[.*$", "", parts[2]).lower()
            if seg2 in ctx["visible_ts"][s1]:
                return raw
            u1 = ctx["base_ts"].get(s1)
            u2 = ctx["base_ts_attrs"].get(s1 + "|" + seg2)
            if u1 and u2 and len(parts) == 3:
                return ("~" if tilde else "") + ctx["main_id"] + "/0:" + u1 + "/0:" + u2
        return raw
    if len(parts) == 2 and s1 in ctx["base_attrs"]:
        return ("~" if tilde else "") + ctx["main_id"] + "/0:" + ctx["base_attrs"][s1]
    if len(parts) == 3 and s1 in ctx["base_ts"]:
        seg2 = re.sub(r"\[.*$", "", parts[2]).lower()
        u1 = ctx["base_ts"].get(s1)
        u2 = ctx["base_ts_attrs"].get(s1 + "|" + seg2)
        if u1 and u2:
            return ("~" if tilde else "") + ctx["main_id"] + "/0:" + u1 + "/0:" + u2
    return raw

def apply_path_encoder(fresh_root, ctx):
    if ctx is None:
        return
    for e in fresh_root.iter():
        if not isinstance(e.tag, str):
            continue
        if not localname(e).endswith("DataPath"):
            continue
        if e.text:
            new_val = encode_path_text(e.text, ctx)
            if new_val != e.text:
                e.text = new_val

def attr_section_info(part):
    sec = child_local(part, "Attributes")
    attrs = []
    ca = None
    if sec is not None:
        for c in sec:
            if not isinstance(c.tag, str):
                continue
            ln = localname(c)
            if ln == "Attribute" and c.get("name"):
                attrs.append(c)
            elif ln == "ConditionalAppearance":
                ca = c
    return sec, attrs, ca

def source_attr_changes(old_bf, fresh_bf):
    _, o_attrs, o_ca = attr_section_info(old_bf)
    _, n_attrs, n_ca = attr_section_info(fresh_bf)
    om = {a.get("name").lower(): a for a in o_attrs}
    main_names = set()
    for part in (old_bf, fresh_bf):
        mname = base_form_main_attr_name(part)
        if mname:
            main_names.add(mname.lower())
    changed = []
    for a in n_attrs:
        nm = a.get("name")
        key = nm.lower()
        if key in main_names:
            continue
        if key not in om:
            changed.append(nm)
        elif canon_node(a, ignore_id=True, tilde=True) != canon_node(om[key], ignore_id=True, tilde=True):
            changed.append(nm)
    if o_ca is None and n_ca is not None:
        changed.append("ConditionalAppearance")
    elif o_ca is not None and n_ca is None:
        changed.append("ConditionalAppearance")
    elif o_ca is not None and n_ca is not None:
        if canon_node(o_ca, ignore_id=True, tilde=True) != canon_node(n_ca, ignore_id=True, tilde=True):
            changed.append("ConditionalAppearance")
    if base_form_main_attr_name(old_bf) and not base_form_main_attr_name(fresh_bf):
        changed.append("главный реквизит")
    return changed

def source_changes(old_bf, fresh_bf):
    oi = build_primary_index(old_bf)
    ni = build_primary_index(fresh_bf)
    added = [ni[k]["name"] for k in ni if k not in oi]
    removed = [oi[k]["name"] for k in oi if k not in ni]
    changed = {}
    for key in oi:
        if key not in ni:
            continue
        a = oi[key]["node"]
        b = ni[key]["node"]
        diffs = []
        if localname(a) != localname(b):
            diffs.append("тип")
        pd, _, _ = source_prop_diff_keys(a, b)
        diffs.extend(pd)
        if read_events(a) != read_events(b):
            diffs.append("Events")
        if diffs:
            changed[key] = {"name": b.get("name"), "props": diffs, "bf_node": a, "fresh_node": b}
    root_props_diff, _, _ = source_prop_diff_keys(old_bf, fresh_bf, root=True)
    attrs_changed = source_attr_changes(old_bf, fresh_bf)
    companions_changed = False
    for key in oi:
        if key in ni and companion_delta_tags(oi[key]["node"], ni[key]["node"]):
            companions_changed = True
            break
    tree_changed = companions_changed
    stale = bool(added or removed or changed or root_props_diff or attrs_changed or companions_changed)
    return {
        "added": added, "removed": removed, "changed": changed,
        "root_props": root_props_diff, "attrs_changed": attrs_changed,
        "tree_changed": tree_changed, "stale": stale,
        "old_index": oi, "fresh_index": ni,
    }

def companion_delta_tags(node_e, node_bf):
    ce = companions_map(node_e)
    cb = companions_map(node_bf)
    tags = []
    for tag in sorted(set(ce) | set(cb)):
        la = [companion_canon(x) for x in ce.get(tag, [])]
        lb = [companion_canon(x) for x in cb.get(tag, [])]
        if la != lb:
            tags.append(tag)
    return tags

def compute_extension_delta(root):
    bf = find_base_form(root)
    if bf is None:
        return None
    ei = build_primary_index(root)
    bi = build_primary_index(bf)
    delta = {
        "added": [], "removed": {}, "changed": {}, "moved": {},
        "companions": {}, "root_props": {}, "index": ei, "bf_index": bi,
    }
    for key, rec in ei.items():
        if key not in bi:
            delta["added"].append(rec)
            continue
        brec = bi[key]
        diffs, emap, bmap = prop_diff_keys(rec["node"], brec["node"])
        tag_changed = localname(rec["node"]) != localname(brec["node"])
        ev_changed = read_events(rec["node"]) != read_events(brec["node"])
        if diffs or tag_changed or ev_changed:
            delta["changed"][key] = {
                "node": rec["node"], "bf_node": brec["node"],
                "props": diffs, "tag": tag_changed, "events": ev_changed,
                "emap": emap, "bmap": bmap,
            }
        if rec["parent"].lower() != brec["parent"].lower():
            delta["moved"][key] = {
                "rec": rec, "old_parent": brec["parent"], "new_parent": rec["parent"],
            }
        ct = companion_delta_tags(rec["node"], brec["node"])
        if ct:
            delta["companions"][key] = {
                "node": rec["node"], "bf_node": brec["node"], "tags": ct,
            }
    for key, brec in bi.items():
        if key not in ei:
            delta["removed"][key] = brec
    keys, emap, bmap = prop_diff_keys(root, bf, root=True)
    for k in keys:
        delta["root_props"][k] = {"node": emap.get(k), "bf_node": bmap.get(k)}
    return delta

def source_conflicts(delta, src):
    notes = []
    if delta is None or src is None:
        return notes
    ext_added = {r["name"].lower(): r for r in delta["added"]}
    ext_changed = delta["changed"]
    src_added = {n.lower(): n for n in src["added"]}
    src_removed = {n.lower(): n for n in src["removed"]}
    src_changed = src["changed"]

    for key, sc in src_changed.items():
        nm = sc["name"]
        if key in ext_changed:
            ec = ext_changed[key]
            common = sorted(set(sc["props"]) & set(ec["props"]))
            if ec["tag"] or common:
                props_txt = ", ".join(common) if common else "тип элемента"
                notes.append("элемент " + nm + ": изменён и в источнике, и в расширении (" + props_txt + ") — останется вариант расширения")
        if key in delta["removed"]:
            notes.append("элемент " + nm + ": изменён в источнике, но удалён в расширении — изменение источника не попадёт в форму")
    for key, rc in delta["removed"].items():
        nm = rc["name"]
        if key in src_changed:
            notes.append("элемент " + nm + ": удалён в расширении, а в источнике изменён — останется удаление расширения")
    for key in src_removed:
        if key in ext_changed:
            notes.append("элемент " + src_removed[key] + ": удалён в источнике, но изменён в расширении — правка расширения потеряется")
    for key, rec in ext_added.items():
        if key in src_added:
            notes.append("элемент " + rec["name"] + ": добавлен и в источнике, и в расширении — возможен конфликт имён")
        parent = rec["parent"].lower()
        if parent and parent in src_removed:
            notes.append("элемент " + rec["name"] + ": его родитель " + rec["parent"] + " удалён в источнике — потребуется перенос")
    for key, mv in delta["moved"].items():
        if key in src_removed:
            notes.append("элемент " + mv["rec"]["name"] + ": перенесён в расширении, но удалён в источнике — перенос не применится")
    for key, ch in delta["changed"].items():
        if key in src_removed:
            notes.append("элемент " + ch["node"].get("name") + ": изменён в расширении, но удалён в источнике — правка расширения потеряется")
    for k in delta["root_props"]:
        if k in src["root_props"]:
            notes.append("свойство формы " + k + ": изменено и в источнике, и в расширении — останется вариант расширения")
    return notes

class IdAllocator:
    def __init__(self, start):
        self.next = start

    def new(self):
        val = self.next
        self.next += 1
        return str(val)

def element_namespace(node):
    if node is not None and isinstance(node.tag, str) and node.tag.startswith("{"):
        return node.tag[1:].split("}")[0]
    return ""

def new_child(parent, name):
    ns = element_namespace(parent)
    tag = "{" + ns + "}" + name if ns else name
    return etree.SubElement(parent, tag)

def is_direct_child(node, parent):
    return node is not None and node.getparent() is parent

def max_ui_element_id(root):
    max_id = 0
    for c in root:
        if not isinstance(c.tag, str):
            continue
        if localname(c) not in ("AutoCommandBar", "ChildItems"):
            continue
        for e in c.iter():
            if not isinstance(e.tag, str):
                continue
            val = e.get("id")
            if val and val != "-1":
                try:
                    max_id = max(max_id, int(val))
                except ValueError:
                    pass
    return max_id

def remap_subtree_ids(node, alloc):
    for e in node.iter():
        if not isinstance(e.tag, str):
            continue
        val = e.get("id")
        if val is not None and val != "-1":
            try:
                int(val)
                e.set("id", alloc.new())
            except ValueError:
                pass

def property_matches(node, local):
    return (isinstance(node.tag, str) and localname(node) == local
            and not is_element_node(node) and localname(node) not in COMPANION_TAGS)

def set_property(k_node, e_node, key, new_node, root=False):
    local = key.split("#")[0]
    matches = [c for c in k_node if property_matches(c, local)]
    if new_node is None:
        for m in matches:
            k_node.remove(m)
        return
    clone = deepcopy(new_node)
    clone.tail = None
    if matches:
        pos = list(k_node).index(matches[0])
        for m in matches:
            k_node.remove(m)
        k_node.insert(pos, clone)
        return
    skip = FORM_STRUCTURAL_SECTIONS | {"ChildItems", "AutoCommandBar"} if root else {
        "ChildItems", "Events"} | COMPANION_TAGS
    e_children = [c for c in e_node if isinstance(c.tag, str)]
    idx = None
    for i, c in enumerate(e_children):
        if localname(c) == local and not is_element_node(c) and localname(c) not in COMPANION_TAGS:
            idx = i
            break
    target = None
    insert_before = False
    if idx is not None:
        for j in range(idx - 1, -1, -1):
            ln = localname(e_children[j])
            if ln in skip or is_element_node(e_children[j]) or ln in COMPANION_TAGS:
                continue
            prevs = [c for c in k_node if property_matches(c, ln)]
            if prevs:
                target = prevs[-1]
                break
        if target is None:
            for j in range(idx + 1, len(e_children)):
                ln = localname(e_children[j])
                if ln in skip or is_element_node(e_children[j]) or ln in COMPANION_TAGS:
                    continue
                nxts = [c for c in k_node if property_matches(c, ln)]
                if nxts:
                    target = nxts[0]
                    insert_before = True
                    break
    if target is not None:
        pos = list(k_node).index(target)
        k_node.insert(pos if insert_before else pos + 1, clone)
    else:
        ci = child_local(k_node, "ChildItems")
        if ci is not None:
            k_node.insert(list(k_node).index(ci), clone)
        else:
            k_node.append(clone)

def merge_element_events(k_node, e_node, bf_node):
    ev_e = read_events(e_node)
    ev_b = read_events(bf_node)
    if ev_e == ev_b:
        return
    b_map = {(nm, ct): h for nm, ct, h in ev_b}
    needed = [item for item in ev_e if b_map.get((item[0], item[1])) != item[2]]
    if not needed:
        return
    k_ev = child_local(k_node, "Events")
    if k_ev is None:
        k_ev = new_child(k_node, "Events")
        ci = child_local(k_node, "ChildItems")
        if ci is not None:
            k_node.remove(k_ev)
            k_node.insert(list(k_node).index(ci), k_ev)
    existing = {}
    for c in k_ev:
        if isinstance(c.tag, str) and localname(c) == "Event":
            existing[(c.get("name") or "", c.get("callType") or "")] = c
    ns = element_namespace(k_node)
    bf_map_needed = {(nm, ct): h for nm, ct, h in ev_b}
    for nm, ct, handler in ev_e:
        if bf_map_needed.get((nm, ct)) == handler:
            continue
        key = (nm, ct)
        if key in existing:
            existing[key].text = handler
        else:
            tag = "{" + ns + "}Event" if ns else "Event"
            ne = etree.SubElement(k_ev, tag)
            if nm:
                ne.set("name", nm)
            if ct:
                ne.set("callType", ct)
            ne.text = handler

def find_k_append_ref(container, rec, k_index):
    siblings = rec["siblings"]
    pos = rec["pos"]
    prev_node = None
    next_node = None
    for j in range(pos - 1, -1, -1):
        skey = siblings[j].lower()
        cand = k_index.get(skey)
        if cand is not None and is_direct_child(cand, container):
            prev_node = cand
            break
    if prev_node is None:
        for j in range(pos + 1, len(siblings)):
            skey = siblings[j].lower()
            cand = k_index.get(skey)
            if cand is not None and is_direct_child(cand, container):
                next_node = cand
                break
    return prev_node, next_node

def insert_by_ref(container, clone, prev_node, next_node):
    if prev_node is not None:
        pos = list(container).index(prev_node)
        container.insert(pos + 1, clone)
    elif next_node is not None:
        pos = list(container).index(next_node)
        container.insert(pos, clone)
    else:
        container.append(clone)

def apply_companions_delta(k_node, e_node, bf_node, tags, alloc):
    ce = companions_map(e_node)
    cb = companions_map(bf_node)
    for tag in tags:
        old_k = [c for c in k_node if isinstance(c.tag, str) and localname(c) == tag]
        insert_pos = None
        if old_k:
            insert_pos = list(k_node).index(old_k[0])
            for c in old_k:
                k_node.remove(c)
        e_list = ce.get(tag, [])
        if not e_list:
            continue
        clones = []
        for src in e_list:
            cl = deepcopy(src)
            cl.tail = None
            remap_subtree_ids(cl, alloc)
            clones.append(cl)
        if insert_pos is not None:
            for i, cl in enumerate(clones):
                k_node.insert(insert_pos + i, cl)
        else:
            # восстановить позицию по порядку e_node относительно уже имеющихся соседей
            e_children = [c for c in e_node if isinstance(c.tag, str)]
            e_idx = None
            for i, c in enumerate(e_children):
                if localname(c) == tag:
                    e_idx = i
                    break
            ref = None
            before = False
            if e_idx is not None:
                for j in range(e_idx - 1, -1, -1):
                    ln = localname(e_children[j])
                    matches = [c for c in k_node if isinstance(c.tag, str) and localname(c) == ln]
                    if matches:
                        ref = matches[-1]
                        break
                if ref is None:
                    for j in range(e_idx + 1, len(e_children)):
                        ln = localname(e_children[j])
                        matches = [c for c in k_node if isinstance(c.tag, str) and localname(c) == ln]
                        if matches:
                            ref = matches[0]
                            before = True
                            break
            if ref is not None:
                pos = list(k_node).index(ref)
                pos = pos if before else pos + 1
                for i, cl in enumerate(clones):
                    k_node.insert(pos + i, cl)
            else:
                ci = child_local(k_node, "ChildItems")
                if ci is not None:
                    pos = list(k_node).index(ci)
                    for i, cl in enumerate(clones):
                        k_node.insert(pos + i, cl)
                else:
                    for cl in clones:
                        k_node.append(cl)

def find_attr(sec, name):
    if sec is None or not name:
        return None
    low = name.lower()
    for c in sec:
        if isinstance(c.tag, str) and localname(c) == "Attribute" and (c.get("name") or "").lower() == low:
            return c
    return None

def attr_sig(node):
    if node is None:
        return None
    return canon_node(node, ignore_id=True, tilde=True)

def attr_sig_without_columns(node):
    if node is None:
        return None
    return canon_node(node, ignore_id=True, tilde=True, drop_tags={"Columns"})

def replace_child_by_index(parent, old_node, new_node):
    pos = list(parent).index(old_node)
    parent.remove(old_node)
    parent.insert(pos, new_node)

def merge_root_attributes(root_ext, fresh_root, old_bf, k_root):
    warnings = []
    e_sec = child_local(root_ext, "Attributes")
    bf_sec = child_local(old_bf, "Attributes")
    fresh_sec = child_local(fresh_root, "Attributes")
    if e_sec is not None:
        new_sec = deepcopy(e_sec)
    elif fresh_sec is not None:
        new_sec = deepcopy(fresh_sec)
    else:
        existing = child_local(k_root, "Attributes")
        new_sec = deepcopy(existing) if existing is not None else None
    if new_sec is None:
        return warnings

    bf_main_name = base_form_main_attr_name(old_bf)
    fresh_main_name = base_form_main_attr_name(fresh_root) or bf_main_name
    if bf_main_name and fresh_main_name:
        bf_main = find_attr(bf_sec, bf_main_name)
        fresh_main = find_attr(fresh_sec, fresh_main_name)
        e_main = find_attr(new_sec, bf_main_name)
        if bf_main is not None and fresh_main is not None and e_main is not None:
            # Columns у заимствованного главного реквизита Конфигуратор пишет только в форму
            # расширения, а в BaseForm не сохраняет — это не правка расширения.
            ext_custom = attr_sig_without_columns(e_main) != attr_sig_without_columns(bf_main)
            if not ext_custom:
                clone = deepcopy(fresh_main)
                old_id = e_main.get("id")
                if old_id is not None:
                    clone.set("id", old_id)
                replace_child_by_index(new_sec, e_main, clone)
            elif attr_sig(fresh_main) != attr_sig(bf_main):
                warnings.append("главный реквизит формы изменён и в источнике, и в расширении — останется вариант расширения")

    e_ca = child_local(e_sec, "ConditionalAppearance") if e_sec is not None else None
    bf_ca = child_local(bf_sec, "ConditionalAppearance") if bf_sec is not None else None
    fresh_ca = child_local(fresh_sec, "ConditionalAppearance") if fresh_sec is not None else None
    new_ca = child_local(new_sec, "ConditionalAppearance")
    if fresh_ca is not None:
        if e_ca is None:
            if bf_ca is None and new_ca is None:
                cl = deepcopy(fresh_ca)
                cl.tail = None
                new_sec.append(cl)
            elif bf_ca is not None and attr_sig(fresh_ca) != attr_sig(bf_ca):
                warnings.append("условное оформление изменено в источнике, но удалено/отсутствует в расширении — останется вариант расширения")
        else:
            if attr_sig(e_ca) == attr_sig(bf_ca):
                if attr_sig(fresh_ca) != attr_sig(bf_ca):
                    if new_ca is not None:
                        cl = deepcopy(fresh_ca)
                        cl.tail = None
                        replace_child_by_index(new_sec, new_ca, cl)
                    else:
                        cl = deepcopy(fresh_ca)
                        cl.tail = None
                        new_sec.append(cl)
            elif attr_sig(fresh_ca) != attr_sig(bf_ca):
                warnings.append("условное оформление изменено и в источнике, и в расширении — останется вариант расширения")
    else:
        if new_ca is not None:
            if bf_ca is not None and attr_sig(e_ca) == attr_sig(bf_ca):
                new_sec.remove(new_ca)

    old_k_sec = child_local(k_root, "Attributes")
    if old_k_sec is not None:
        replace_child_by_index(k_root, old_k_sec, new_sec)
    else:
        k_root.append(new_sec)
    return warnings

def find_ui_element(root, name_low):
    for c in root:
        if not isinstance(c.tag, str):
            continue
        ln = localname(c)
        if ln not in ("AutoCommandBar", "ChildItems"):
            continue
        for e in c.iter():
            if is_primary_element(e) and (e.get("name") or "").lower() == name_low:
                return e
    return None

def merge_form(root_ext, fresh_root):
    warnings = []
    old_bf = find_base_form(root_ext)
    fresh_bf = find_base_form(fresh_root)
    if old_bf is None or fresh_bf is None:
        raise ValueError("в исходной или свежей форме отсутствует BaseForm")
    delta = compute_extension_delta(root_ext)
    if delta is None:
        raise ValueError("не удалось вычислить правки расширения")
    k_root = deepcopy(fresh_root)
    for c in list(k_root):
        if isinstance(c.tag, str) and localname(c) == "BaseForm":
            k_root.remove(c)
    fresh_bf_copy = deepcopy(fresh_bf)
    root_main_name = base_form_main_attr_name(old_bf)
    if root_main_name:
        ext_main = find_attr(child_local(root_ext, "Attributes"), root_main_name)
        bf_main = find_attr(child_local(fresh_bf_copy, "Attributes"), root_main_name)
        if ext_main is not None and bf_main is not None and ext_main.get("id"):
            bf_main.set("id", ext_main.get("id"))
    alloc = IdAllocator(max(1000000, max_ui_element_id(k_root) + 1))
    k_index = {key: rec["node"] for key, rec in build_primary_index(k_root).items()}

    for key, info in delta["root_props"].items():
        set_property(k_root, root_ext, key, info["node"], root=True)

    for key, ch in delta["changed"].items():
        k_node = k_index.get(key)
        if k_node is None:
            continue
        if ch["tag"]:
            par = k_node.getparent()
            if par is not None:
                clone = deepcopy(ch["node"])
                clone.tail = None
                remap_subtree_ids(clone, alloc)
                replace_child_by_index(par, k_node, clone)
                k_index[key] = clone
            continue
        for pk in ch["props"]:
            if pk in ("тип", "id", "Events"):
                continue
            set_property(k_node, ch["node"], pk, ch["emap"].get(pk), root=False)
        if ch["events"]:
            merge_element_events(k_node, ch["node"], ch["bf_node"])

    for key, cd in delta["companions"].items():
        k_node = k_index.get(key)
        if k_node is not None:
            apply_companions_delta(k_node, cd["node"], cd["bf_node"], cd["tags"], alloc)

    for key, rc in delta["removed"].items():
        k_node = k_index.get(key)
        if k_node is not None:
            par = k_node.getparent()
            if par is not None:
                par.remove(k_node)
            k_index.pop(key, None)

    added_keys = {r["name"].lower() for r in delta["added"]}
    added_roots = [r for r in delta["added"] if r["parent"].lower() not in added_keys]
    added_roots.sort(key=lambda r: r["order"])
    for rec in added_roots:
        key = rec["name"].lower()
        if key in k_index:
            warnings.append("элемент " + rec["name"] + ": имя уже есть в новой форме источника — добавление расширения пропущено")
            continue
        parent_name = rec["parent"]
        if parent_name == "":
            container = child_local(k_root, "ChildItems")
            if container is None:
                container = new_child(k_root, "ChildItems")
        else:
            parent_node = k_index.get(parent_name.lower())
            if parent_node is None:
                parent_node = find_ui_element(k_root, parent_name.lower())
            if parent_node is None:
                fallback = None
                for anc in reversed(rec["anc"]):
                    cand = k_index.get(anc.lower())
                    if cand is not None:
                        fallback = cand
                        break
                if fallback is None:
                    warnings.append("элемент " + rec["name"] + ": родитель " + parent_name + " отсутствует — добавление пропущено")
                    continue
                warnings.append("элемент " + rec["name"] + ": родитель " + parent_name + " отсутствует — добавлен в " + (fallback.get("name") or "корень"))
                parent_node = fallback
            container = child_local(parent_node, "ChildItems")
            if container is None:
                container = new_child(parent_node, "ChildItems")
        prev_node, next_node = find_k_append_ref(container, rec, k_index)
        clone = deepcopy(rec["node"])
        clone.tail = None
        remap_subtree_ids(clone, alloc)
        insert_by_ref(container, clone, prev_node, next_node)
        k_index[key] = clone

    for key, mv in delta["moved"].items():
        k_node = k_index.get(key)
        if k_node is None:
            continue
        rec = mv["rec"]
        parent_name = rec["parent"]
        if parent_name == "":
            container = child_local(k_root, "ChildItems")
            if container is None:
                container = new_child(k_root, "ChildItems")
        else:
            parent_node = k_index.get(parent_name.lower())
            if parent_node is None:
                parent_node = find_ui_element(k_root, parent_name.lower())
            if parent_node is None:
                warnings.append("элемент " + rec["name"] + ": новый родитель " + parent_name + " отсутствует — перенос пропущен")
                continue
            container = child_local(parent_node, "ChildItems")
            if container is None:
                container = new_child(parent_node, "ChildItems")
        par = k_node.getparent()
        if par is not None:
            par.remove(k_node)
        prev_node, next_node = find_k_append_ref(container, rec, k_index)
        insert_by_ref(container, k_node, prev_node, next_node)

    warnings.extend(merge_root_attributes(root_ext, fresh_root, old_bf, k_root))

    e_events = child_local(root_ext, "Events")
    for ev in children_local(k_root, "Events"):
        k_root.remove(ev)
    if e_events is not None:
        ev_copy = deepcopy(e_events)
        ev_copy.tail = None
        ci = child_local(k_root, "ChildItems")
        if ci is not None:
            k_root.insert(list(k_root).index(ci), ev_copy)
        else:
            k_root.append(ev_copy)

    for sec_name in ("Commands", "Parameters", "CommandInterface"):
        for existing in children_local(k_root, sec_name):
            k_root.remove(existing)
    for sec_name in ("Commands", "Parameters", "CommandInterface"):
        sec_e = child_local(root_ext, sec_name)
        if sec_e is not None:
            sc = deepcopy(sec_e)
            sc.tail = None
            k_root.append(sc)
    fresh_bf_copy.tail = None
    k_root.append(fresh_bf_copy)
    return k_root, warnings

def short_list(items, limit=5):
    vals = [str(x) for x in items]
    s = ", ".join(vals[:limit])
    if len(vals) > limit:
        s += ", … (" + str(len(vals)) + ")"
    return s

def format_source_changes(src, conflicts):
    lines = []
    if src["added"]:
        lines.append("    + добавлено в источнике (" + str(len(src["added"])) + "): " + short_list(src["added"]))
    if src["removed"]:
        lines.append("    - удалено в источнике (" + str(len(src["removed"])) + "): " + short_list(src["removed"]))
    if src["changed"]:
        vals = []
        for key, info in src["changed"].items():
            vals.append(info["name"] + " [" + ", ".join(info["props"]) + "]")
        lines.append("    ~ изменено в источнике (" + str(len(src["changed"])) + "): " + short_list(vals, 4))
    if src["root_props"]:
        lines.append("    ~ свойства формы: " + short_list(src["root_props"]))
    if src["attrs_changed"]:
        lines.append("    ~ реквизиты формы: " + short_list(src["attrs_changed"]))
    if (src["tree_changed"] and not src["added"] and not src["removed"] and not src["changed"]
            and not src["root_props"] and not src["attrs_changed"]):
        lines.append("    ~ прочие изменения источника (служебные элементы/подсказки)")
    for note in conflicts:
        lines.append("    ! конфликт: " + note)
    return lines

def format_extension_summary(delta):
    if delta is None:
        return "правки расширения не определены"
    add_cnt = len(delta["added"])
    ch_cnt = len(delta["changed"])
    rm_cnt = len(delta["removed"])
    mv_cnt = len(delta["moved"])
    parts = []
    if add_cnt:
        parts.append("добавлено " + str(add_cnt))
    if ch_cnt:
        parts.append("изменено " + str(ch_cnt))
    if rm_cnt:
        parts.append("удалено " + str(rm_cnt))
    if mv_cnt:
        parts.append("перенесено " + str(mv_cnt))
    if not parts:
        parts.append("визуальных правок нет")
    return ", ".join(parts)

def serialize_form(root):
    text = etree.tostring(root, pretty_print=True, encoding="unicode")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    fixed = []
    for line in text.split("\n"):
        m = re.match(r"^( +)(?=<)", line)
        if m:
            n = len(m.group(1))
            fixed.append("\t" * (n // 2) + " " * (n % 2) + line[n:])
        else:
            fixed.append(line)
    body = "\n".join(fixed).strip("\n")
    return '<?xml version="1.0" encoding="UTF-8"?>\r\n' + body.replace("\n", "\r\n")

def write_form(path, root):
    data = serialize_form(root)
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        fh.write(data)

def resolve_extension_dir(path):
    ap = os.path.abspath(path)
    if os.path.isdir(ap):
        if os.path.isfile(os.path.join(ap, "Configuration.xml")):
            return ap
        return None
    if os.path.isfile(ap) and os.path.basename(ap).lower() == "configuration.xml":
        return os.path.dirname(ap)
    return None

def resolve_config_dir(path):
    ap = os.path.abspath(path)
    if os.path.isdir(ap) and os.path.isfile(os.path.join(ap, "Configuration.xml")):
        return ap
    if os.path.isfile(ap) and os.path.basename(ap).lower() == "configuration.xml":
        return os.path.dirname(ap)
    return None

def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    parser = argparse.ArgumentParser(
        description="Поиск и обновление заимствованных форм расширения после обновления конфигурации",
        allow_abbrev=False,
    )
    parser.add_argument("-ExtensionPath", required=True)
    parser.add_argument("-ConfigPath", required=True)
    parser.add_argument("-Mode", default="check", choices=["check", "update"])
    parser.add_argument("-Name", default=None)
    args = parse_cli_args(parser)
    mode = args.Mode.lower()

    ext_dir = resolve_extension_dir(args.ExtensionPath)
    if not ext_dir:
        print("Расширение не найдено: " + args.ExtensionPath + " (нужен каталог с Configuration.xml)", file=sys.stderr)
        return 1
    cfg_dir = resolve_config_dir(args.ConfigPath)
    if not cfg_dir:
        print("Конфигурация не найдена: " + args.ConfigPath + " (нужен каталог с Configuration.xml)", file=sys.stderr)
        return 1

    records = discover_borrowed_forms(ext_dir, cfg_dir)
    if not records:
        print("В расширении не найдено заимствованных форм", file=sys.stderr)
        return 1
    selected, missing = filter_records(records, args.Name)
    if missing:
        print("Не найдены формы по -Name: " + ", ".join(missing), file=sys.stderr)
        return 1
    if not selected:
        print("Формы по -Name не выбраны", file=sys.stderr)
        return 1

    title = "проверка форм" if mode == "check" else "обновление форм"
    print("=== cfe-form-update: " + title + " ===", flush=True)
    stale_count = 0
    updated_count = 0
    ok_count = 0
    error_count = 0
    tmp_dir = tempfile.mkdtemp(prefix="cfe-form-update-")
    try:
        tmp_ext = os.path.join(tmp_dir, "ext")
        try:
            create_temp_extension(cfg_dir, tmp_ext)
        except Exception as ex:
            print("[ERROR] не удалось создать временное расширение: " + str(ex), file=sys.stderr)
            return 1
        for rec in selected:
            try:
                ext_root = parse_xml(rec["ext_form_path"])
                old_bf = find_base_form(ext_root)
                if old_bf is None:
                    print("[SKIP] " + rec["spec"] + " — нет BaseForm", flush=True)
                    continue
                delta = compute_extension_delta(ext_root)
                fresh_path = render_fresh_skeleton(tmp_ext, cfg_dir, rec)
                fresh_root = parse_xml(fresh_path)
                encoder = build_path_encoder(rec, ext_dir, cfg_dir, ext_root, old_bf)
                apply_path_encoder(fresh_root, encoder)
                fresh_bf = find_base_form(fresh_root)
                if fresh_bf is None:
                    print("[ERROR] " + rec["spec"] + " — свежий скелет без BaseForm", flush=True)
                    error_count += 1
                    continue
                src = source_changes(old_bf, fresh_bf)
                conflicts = source_conflicts(delta, src)
                if not src["stale"]:
                    ok_count += 1
                    if mode == "check":
                        print("[OK] " + rec["spec"], flush=True)
                    continue
                stale_count += 1
                if mode == "check":
                    print("[STALE] " + rec["spec"], flush=True)
                    for line in format_source_changes(src, conflicts):
                        print(line, flush=True)
                else:
                    new_root, merge_warnings = merge_form(ext_root, fresh_root)
                    merged_conflicts = list(conflicts)
                    for w in merge_warnings:
                        if w not in merged_conflicts:
                            merged_conflicts.append(w)
                    write_form(rec["ext_form_path"], new_root)
                    updated_count += 1
                    print("[UPDATED] " + rec["spec"] + " — BaseForm обновлён; правки расширения: "
                          + format_extension_summary(delta), flush=True)
                    for note in merged_conflicts:
                        print("    ! " + note, flush=True)
            except Exception as ex:
                error_count += 1
                print("[ERROR] " + rec["spec"] + " — " + str(ex), file=sys.stderr, flush=True)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    print("", flush=True)
    if mode == "check":
        print("Итого: проверено " + str(len(selected)) + ", устарело " + str(stale_count)
              + ", актуально " + str(ok_count) + ", ошибок " + str(error_count), flush=True)
        return 1 if (stale_count > 0 or error_count > 0) else 0
    print("Итого: обновлено " + str(updated_count) + ", без изменений " + str(ok_count)
          + ", ошибок " + str(error_count), flush=True)
    return 1 if error_count > 0 else 0

if __name__ == "__main__":
    sys.exit(main())
