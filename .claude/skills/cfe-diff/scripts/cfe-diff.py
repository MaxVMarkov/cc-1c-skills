#!/usr/bin/env python3
# cfe-diff v1.8 — Analyze and compare 1C configuration extension (CFE)
# Source: https://github.com/Nikolay-Shirokov/cc-1c-skills

import argparse
import os
import re
import sys
from lxml import etree

# Регистронезависимый ввод — паритет с PS1: в PowerShell имена параметров и [ValidateSet]
# регистр не различают, в argparse совпадение точное.
def ci_parse_args(parser, argv=None):
    """parse_args по правилам PS: имена параметров и значения choices регистронезависимы."""
    argv = list(sys.argv[1:] if argv is None else argv)
    names = {s.lower(): s for a in parser._actions for s in a.option_strings}
    for i, tok in enumerate(argv):
        if tok.startswith('-') and tok.lower() in names:
            argv[i] = names[tok.lower()]
    # choices — зеркало [ValidateSet]; канонизируем ДО разбора, иначе argparse отвергнет регистр
    choice_map = {}
    for a in parser._actions:
        if a.choices:
            for s in a.option_strings:
                choice_map[s] = {str(c).lower(): c for c in a.choices}
    for i in range(len(argv) - 1):
        m = choice_map.get(argv[i])
        if m and argv[i + 1].lower() in m:
            argv[i + 1] = m[argv[i + 1].lower()]
    return parser.parse_args(argv)


# --- Namespace maps ---

MD_NSMAP = {
    "md": "http://v8.1c.ru/8.3/MDClasses",
    "xr": "http://v8.1c.ru/8.3/xcf/readable",
}

FORM_NSMAP = {
    "f": "http://v8.1c.ru/8.3/xcf/logform",
}

# --- Type -> directory mapping ---

CHILD_TYPE_DIR_MAP = {
    "Catalog": "Catalogs",
    "Document": "Documents",
    "Enum": "Enums",
    "CommonModule": "CommonModules",
    "CommonPicture": "CommonPictures",
    "CommonCommand": "CommonCommands",
    "CommonTemplate": "CommonTemplates",
    "ExchangePlan": "ExchangePlans",
    "Report": "Reports",
    "DataProcessor": "DataProcessors",
    "InformationRegister": "InformationRegisters",
    "AccumulationRegister": "AccumulationRegisters",
    "ChartOfCharacteristicTypes": "ChartsOfCharacteristicTypes",
    "ChartOfAccounts": "ChartsOfAccounts",
    "AccountingRegister": "AccountingRegisters",
    "ChartOfCalculationTypes": "ChartsOfCalculationTypes",
    "CalculationRegister": "CalculationRegisters",
    "BusinessProcess": "BusinessProcesses",
    "Task": "Tasks",
    "Subsystem": "Subsystems",
    "Role": "Roles",
    "Constant": "Constants",
    "FunctionalOption": "FunctionalOptions",
    "DefinedType": "DefinedTypes",
    "FunctionalOptionsParameter": "FunctionalOptionsParameters",
    "CommonForm": "CommonForms",
    "DocumentJournal": "DocumentJournals",
    "SessionParameter": "SessionParameters",
    "StyleItem": "StyleItems",
    "EventSubscription": "EventSubscriptions",
    "ScheduledJob": "ScheduledJobs",
    "SettingsStorage": "SettingsStorages",
    "FilterCriterion": "FilterCriteria",
    "CommandGroup": "CommandGroups",
    "DocumentNumerator": "DocumentNumerators",
    "Sequence": "Sequences",
    "ExternalDataSource": "ExternalDataSources",
    "IntegrationService": "IntegrationServices",
    "CommonAttribute": "CommonAttributes",
    "Style": "Styles",
    "XDTOPackage": "XDTOPackages",
    "WebService": "WebServices",
    "HTTPService": "HTTPServices",
    "WSReference": "WSReferences",
    "Bot": "Bots",
    "PaletteColor": "PaletteColors",
}


# --- Helper: check if object is borrowed ---

def get_object_info(obj_type, obj_name, extension_path):
    if obj_type not in CHILD_TYPE_DIR_MAP:
        return None
    dir_name = CHILD_TYPE_DIR_MAP[obj_type]
    obj_file = os.path.join(extension_path, dir_name, f"{obj_name}.xml")

    if not os.path.isfile(obj_file):
        return {"Borrowed": False, "File": obj_file, "Exists": False}

    parser_xml = etree.XMLParser(remove_blank_text=False)
    doc = etree.parse(obj_file, parser_xml)
    doc_root = doc.getroot()

    # Find first element child
    obj_el = None
    for c in doc_root:
        if isinstance(c.tag, str):
            obj_el = c
            break

    if obj_el is None:
        return {"Borrowed": False, "File": obj_file, "Exists": True}

    props_el = obj_el.find("md:Properties", MD_NSMAP)
    ob_node = None
    if props_el is not None:
        ob_node = props_el.find("md:ObjectBelonging", MD_NSMAP)

    borrowed = ob_node is not None and ob_node.text == "Adopted"

    return {
        "Borrowed": borrowed,
        "File": obj_file,
        "Exists": True,
        "Type": obj_type,
        "Name": obj_name,
        "DirName": dir_name,
        "ObjElement": obj_el,
    }


# --- Helper: find .bsl files for object ---

def get_bsl_files(obj_type, obj_name, extension_path):
    if obj_type not in CHILD_TYPE_DIR_MAP:
        return []
    dir_name = CHILD_TYPE_DIR_MAP[obj_type]
    obj_dir = os.path.join(extension_path, dir_name, obj_name)

    if not os.path.isdir(obj_dir):
        return []

    bsl_files = []
    ext_dir = os.path.join(obj_dir, "Ext")
    if os.path.isdir(ext_dir):
        for item in os.listdir(ext_dir):
            if item.lower().endswith(".bsl"):
                bsl_files.append(os.path.join(ext_dir, item))

    # Модуль общей формы — у неё самой, Ext/Form/Module.bsl (у прочих объектов такого файла нет)
    own_form_module = os.path.join(ext_dir, "Form", "Module.bsl")
    if os.path.isfile(own_form_module):
        bsl_files.append(own_form_module)

    # Forms
    forms_dir = os.path.join(obj_dir, "Forms")
    if os.path.isdir(forms_dir):
        for dirpath, dirnames, filenames in os.walk(forms_dir):
            for fn in filenames:
                if fn == "Module.bsl":
                    bsl_files.append(os.path.join(dirpath, fn))

    return bsl_files


# Built-in language keywords in both spellings. The platform accepts either one in any module
# (pairs taken from the platform string tables), so a module written in English is ordinary
# source, not a broken one: we must read both and emit the spelling we read.
def bsl_keywords():
    return {
        "ru": {
            "Async": "Асинх", "Proc": "Процедура", "EndProc": "КонецПроцедуры",
            "Func": "Функция", "EndFunc": "КонецФункции", "Val": "Знач",
            "Region": "Область", "EndRegion": "КонецОбласти",
            "If": "Если", "Then": "Тогда", "ElsIf": "ИначеЕсли", "Else": "Иначе", "EndIf": "КонецЕсли",
            # Platform spells the negation "Не"; we emit "НЕ" as this skill always has —
            # the language is case-insensitive, and the lower case would churn every snapshot.
            "And": "И", "Or": "Или", "Not": "НЕ",
            "Insert": "Вставка", "EndInsert": "КонецВставки", "Delete": "Удаление", "EndDelete": "КонецУдаления",
            "Before": "Перед", "After": "После", "Around": "Вместо", "Control": "ИзменениеИКонтроль",
            "Proceed": "ПродолжитьВызов", "Return": "Возврат",
            # Not a keyword: name of the local the generated Instead-stub declares. Lives here so
            # that the language of emitted text is decided in exactly one place.
            "ResultVar": "Результат",
            "Directives": ["НаКлиенте", "НаСервере", "НаСервереБезКонтекста", "НаКлиентеНаСервереБезКонтекста", "НаКлиентеНаСервере"],
        },
        "en": {
            "Async": "Async", "Proc": "Procedure", "EndProc": "EndProcedure",
            "Func": "Function", "EndFunc": "EndFunction", "Val": "Val",
            "Region": "Region", "EndRegion": "EndRegion",
            "If": "If", "Then": "Then", "ElsIf": "ElsIf", "Else": "Else", "EndIf": "EndIf",
            "And": "And", "Or": "Or", "Not": "Not",
            "Insert": "Insert", "EndInsert": "EndInsert", "Delete": "Delete", "EndDelete": "EndDelete",
            "Before": "Before", "After": "After", "Around": "Around", "Control": "ChangeAndValidate",
            "Proceed": "ProceedWithCall", "Return": "Return",
            "ResultVar": "Result",
            "Directives": ["AtClient", "AtServer", "AtServerNoContext", "AtClientAtServerNoContext", "AtClientAtServer"],
        },
    }


BSL_KW = bsl_keywords()


# Edit marker kind at the start of a line: Insert/Delete/EndInsert/EndDelete, None if none.
# The marker owns the start of the line only — a trailing comment does not bother the platform
# and must not bother us either.
def bsl_marker_kind(line):
    kw = BSL_KW
    for k in ("EndInsert", "EndDelete", "Insert", "Delete"):
        if re.match(r'^\s*#(?:' + kw["ru"][k] + '|' + kw["en"][k] + r')\b', line, re.IGNORECASE):
            return k
    return None


# Parse interceptor annotations present in a module. Type is normalized to the Russian spelling
# so everything downstream stays single-language; raw keeps what the file actually says.
# Accepted spellings (all seen in real dumps; matching is case-insensitive):
#   &Вместо("Метод")              — current form
#   &вместо ("Процедура Метод")   — old form with a space and the keyword inside the literal
#   //&После("Метод")             — an annotation whose declaration is commented out
# The BOM sits in the very first line of a dump file and is not whitespace, so it is stripped too.
# Commented interceptors are reported with commented=True: they never fire at runtime.
def get_interceptors(lines):
    kw = BSL_KW
    keys = ("Before", "After", "Control", "Around")
    alt = []
    norm = {}
    for k in keys:
        alt.append(kw["ru"][k])
        alt.append(kw["en"][k])
        norm[kw["ru"][k].lower()] = kw["ru"][k]
        norm[kw["en"][k].lower()] = kw["ru"][k]
    decl = '(?:(?:' + '|'.join([kw["ru"]["Proc"], kw["en"]["Proc"], kw["ru"]["Func"], kw["en"]["Func"]]) + r')\s+)'
    pat = re.compile(r'^\s*&(' + '|'.join(alt) + r')\s*\(\s*"(?:' + decl + r')?([^"]+)"\s*\)', re.IGNORECASE)
    com = re.compile(r'^\s*//\s*&(' + '|'.join(alt) + r')\s*\(\s*"(?:' + decl + r')?([^"]+)"\s*\)', re.IGNORECASE)
    legacy_pat = re.compile(r'"\s*(Процедура|Функция|Procedure|Function)\s+', re.IGNORECASE)
    result = []
    for i in range(len(lines)):
        t = lines[i].lstrip("\ufeff").strip()
        m = pat.match(t)
        commented = False
        if not m:
            m = com.match(t)
            if not m:
                continue
            commented = True
        # Old dumps carry the keyword inside the literal: &вместо ("Процедура Метод"). Platform 8.5
        # rejects that form at applicability check, so it is reported separately (legacy=True).
        raw = m.group(1)
        result.append({
            "type": norm[raw.lower()], "raw": raw, "method": m.group(2), "line": i,
            "commented": commented, "legacy": bool(legacy_pat.search(t)),
        })
    return result


# --- Helper: read a .bsl and parse its interceptors ---

def get_file_interceptors(bsl_path):
    if not os.path.isfile(bsl_path):
        return []

    with open(bsl_path, "r", encoding="utf-8-sig") as fh:
        lines = fh.readlines()

    return [{
        "Type": ic["type"],
        "Raw": ic["raw"],
        "Method": ic["method"],
        "Line": ic["line"] + 1,
        "Commented": ic["commented"],
        "Legacy": ic["legacy"],
        "File": bsl_path,
    } for ic in get_interceptors(lines)]


# --- Helper: extract insert-marker blocks from .bsl ---

def get_insertion_blocks(bsl_path):
    if not os.path.isfile(bsl_path):
        return []

    with open(bsl_path, "r", encoding="utf-8-sig") as fh:
        lines = fh.readlines()

    blocks = []
    in_block = False
    block_lines = []
    start_line = 0

    for i, line in enumerate(lines):
        kind = bsl_marker_kind(line)
        if kind == "Insert":
            in_block = True
            block_lines = []
            start_line = i + 1
        elif kind == "EndInsert" and in_block:
            in_block = False
            blocks.append({
                "StartLine": start_line,
                "EndLine": i + 1,
                "Code": "\n".join(block_lines).strip(),
                "File": bsl_path,
            })
        elif in_block:
            block_lines.append(line.rstrip("\n").rstrip("\r"))

    return blocks


# --- Helper: analyze form for callType events and commands ---

def get_form_interceptors(form_xml_path):
    if not os.path.isfile(form_xml_path):
        return None

    parser_xml = etree.XMLParser(remove_blank_text=False)
    try:
        doc = etree.parse(form_xml_path, parser_xml)
    except Exception:
        return None

    f_root = doc.getroot()
    base_form = f_root.find("f:BaseForm", FORM_NSMAP)
    is_borrowed = base_form is not None

    interceptors = []

    # Form-level events with callType
    events_node = f_root.find("f:Events", FORM_NSMAP)
    if events_node is not None:
        for evt in events_node.findall("f:Event", FORM_NSMAP):
            ct = evt.get("callType", "")
            if ct:
                evt_name = evt.get("name", "")
                evt_text = evt.text or ""
                interceptors.append(f"Event:{evt_name} [{ct}] -> {evt_text}")

    # Element-level events with callType (scan all elements recursively)
    child_items = f_root.find("f:ChildItems", FORM_NSMAP)
    if child_items is not None:
        # Walk all descendant elements looking for Events/Event[@callType]
        f_ns = FORM_NSMAP["f"]
        for el in child_items.iter():
            if not isinstance(el.tag, str):
                continue
            el_name = el.get("name", "")
            if not el_name:
                continue
            events_sub = el.find(f"{{{f_ns}}}Events")
            if events_sub is None:
                continue
            for evt in events_sub.findall(f"{{{f_ns}}}Event"):
                ct = evt.get("callType", "")
                if ct:
                    evt_name = evt.get("name", "")
                    evt_text = evt.text or ""
                    interceptors.append(f"Element:{el_name}.{evt_name} [{ct}] -> {evt_text}")

    # Commands with callType on Action
    f_ns = FORM_NSMAP["f"]
    cmds_node = f_root.find(f"{{{f_ns}}}Commands")
    if cmds_node is not None:
        for cmd in cmds_node.findall(f"{{{f_ns}}}Command"):
            cmd_name = cmd.get("name", "")
            for action in cmd.findall(f"{{{f_ns}}}Action"):
                ct = action.get("callType", "")
                if ct:
                    action_text = action.text or ""
                    interceptors.append(f"Command:{cmd_name} [{ct}] -> {action_text}")

    return {
        "IsBorrowed": is_borrowed,
        "Interceptors": interceptors,
    }


# --- Mode A: Extension overview ---

def mode_a(objects, extension_path):
    borrowed_list = []
    own_list = []

    for obj in objects:
        info = get_object_info(obj["Type"], obj["Name"], extension_path)
        if info is None:
            print(f"  [?] {obj['Type']}.{obj['Name']} \u2014 unknown type")
            continue
        if not info["Exists"]:
            print(f"  [?] {obj['Type']}.{obj['Name']} \u2014 file not found")
            continue

        if info["Borrowed"]:
            borrowed_list.append(obj)

            print(f"  [BORROWED] {obj['Type']}.{obj['Name']}")

            # Find .bsl files and interceptors
            bsl_files = get_bsl_files(obj["Type"], obj["Name"], extension_path)
            for bsl in bsl_files:
                rel_path = bsl.replace(extension_path, "").lstrip("\\/")
                interceptor_list = get_file_interceptors(bsl)
                if len(interceptor_list) > 0:
                    for ic in interceptor_list:
                        print(f'             &{ic["Raw"]}("{ic["Method"]}") \u2014 line {ic["Line"]} in {rel_path}')
                else:
                    print(f"             {rel_path} (no interceptors)")

            # Check for own attributes/forms in ChildObjects
            obj_el = info.get("ObjElement")
            if obj_el is not None:
                child_obj = obj_el.find("md:ChildObjects", MD_NSMAP)
                if child_obj is not None:
                    own_attrs = 0
                    own_forms = 0
                    own_ts = 0
                    borrowed_items = 0
                    form_names = []
                    for c in child_obj:
                        if not isinstance(c.tag, str):
                            continue
                        ln = etree.QName(c.tag).localname
                        c_props = c.find("md:Properties", MD_NSMAP)
                        if c_props is not None:
                            c_ob = c_props.find("md:ObjectBelonging", MD_NSMAP)
                            if c_ob is not None and c_ob.text == "Adopted":
                                borrowed_items += 1
                                continue
                        if ln == "Attribute":
                            own_attrs += 1
                        elif ln == "TabularSection":
                            own_ts += 1
                        elif ln == "Form":
                            form_names.append(c.text or "")
                            own_forms += 1

                    parts = []
                    if own_attrs > 0:
                        parts.append(f"{own_attrs} own attrs")
                    if own_ts > 0:
                        parts.append(f"{own_ts} own TS")
                    if own_forms > 0:
                        parts.append(f"{own_forms} own forms")
                    if borrowed_items > 0:
                        parts.append(f"{borrowed_items} borrowed items")
                    if len(parts) > 0:
                        print(f"             ChildObjects: {', '.join(parts)}")

                    # Analyze forms
                    for fn in form_names:
                        form_xml_path = os.path.join(
                            extension_path, info["DirName"], info["Name"],
                            "Forms", fn, "Ext", "Form.xml"
                        )
                        fi = get_form_interceptors(form_xml_path)
                        if fi is None:
                            print(f"             Form.{fn} (?)")
                            continue
                        form_tag = "borrowed" if fi["IsBorrowed"] else "own"
                        if len(fi["Interceptors"]) > 0:
                            print(f"             Form.{fn} ({form_tag}):")
                            for ic in fi["Interceptors"]:
                                print(f"               {ic}")
                        else:
                            print(f"             Form.{fn} ({form_tag})")

            # Общая форма — сама форма: перехваты событий и команд из её Ext/Form.xml
            if obj["Type"] == "CommonForm":
                cf_form_xml = os.path.join(extension_path, info["DirName"], info["Name"], "Ext", "Form.xml")
                cfi = get_form_interceptors(cf_form_xml)
                if cfi is not None and len(cfi["Interceptors"]) > 0:
                    print("             Form:")
                    for ic in cfi["Interceptors"]:
                        print(f"               {ic}")
        else:
            own_list.append(obj)
            print(f"  [OWN]      {obj['Type']}.{obj['Name']}")

            # Brief info for own objects
            obj_el = info.get("ObjElement")
            if obj_el is not None:
                child_obj = obj_el.find("md:ChildObjects", MD_NSMAP)
                if child_obj is not None:
                    attrs = 0
                    forms = 0
                    ts = 0
                    for c in child_obj:
                        if not isinstance(c.tag, str):
                            continue
                        ln = etree.QName(c.tag).localname
                        if ln == "Attribute":
                            attrs += 1
                        elif ln == "TabularSection":
                            ts += 1
                        elif ln == "Form":
                            forms += 1
                    parts = []
                    if attrs > 0:
                        parts.append(f"{attrs} attrs")
                    if ts > 0:
                        parts.append(f"{ts} TS")
                    if forms > 0:
                        parts.append(f"{forms} forms")
                    if len(parts) > 0:
                        print(f"             {', '.join(parts)}")

    print("")
    print(f"=== Summary: {len(borrowed_list)} borrowed, {len(own_list)} own objects ===")


# --- Mode B: Transfer check ---

def mode_b(objects, extension_path, config_path):
    transferred = 0
    not_transferred = 0
    needs_review = 0

    for obj in objects:
        info = get_object_info(obj["Type"], obj["Name"], extension_path)
        if info is None or not info["Exists"] or not info["Borrowed"]:
            continue

        # Find .bsl files with &ИзменениеИКонтроль
        bsl_files = get_bsl_files(obj["Type"], obj["Name"], extension_path)
        for bsl in bsl_files:
            interceptor_list = get_file_interceptors(bsl)
            mac_interceptors = [ic for ic in interceptor_list if ic["Type"] == "\u0418\u0437\u043c\u0435\u043d\u0435\u043d\u0438\u0435\u0418\u041a\u043e\u043d\u0442\u0440\u043e\u043b\u044c" and not ic["Commented"]]

            if len(mac_interceptors) == 0:
                continue

            for ic in mac_interceptors:
                method_name = ic["Method"]
                rel_bsl = bsl.replace(extension_path, "").lstrip("\\/")

                # Find #Вставка blocks in this file
                insert_blocks = get_insertion_blocks(bsl)

                if len(insert_blocks) == 0:
                    print(f'  [NEEDS_REVIEW] {obj["Type"]}.{obj["Name"]} \u2014 &\u0418\u0437\u043c\u0435\u043d\u0435\u043d\u0438\u0435\u0418\u041a\u043e\u043d\u0442\u0440\u043e\u043b\u044c("{method_name}") \u2014 no #\u0412\u0441\u0442\u0430\u0432\u043a\u0430 blocks')
                    needs_review += 1
                    continue

                # Find corresponding module in config
                if obj["Type"] not in CHILD_TYPE_DIR_MAP:
                    continue
                config_bsl = bsl.replace(extension_path, config_path)

                if not os.path.isfile(config_bsl):
                    print(f'  [NEEDS_REVIEW] {obj["Type"]}.{obj["Name"]} \u2014 &\u0418\u0437\u043c\u0435\u043d\u0435\u043d\u0438\u0435\u0418\u041a\u043e\u043d\u0442\u0440\u043e\u043b\u044c("{method_name}") \u2014 config module not found')
                    needs_review += 1
                    continue

                with open(config_bsl, "r", encoding="utf-8-sig") as fh:
                    config_content = fh.read()

                all_transferred = True
                for block in insert_blocks:
                    code = block["Code"]
                    if not code:
                        continue

                    # Normalize whitespace for comparison
                    code_norm = re.sub(r'\s+', ' ', code)
                    config_norm = re.sub(r'\s+', ' ', config_content)

                    if code_norm not in config_norm:
                        all_transferred = False

                if all_transferred:
                    print(f'  [TRANSFERRED]     {obj["Type"]}.{obj["Name"]} \u2014 &\u0418\u0437\u043c\u0435\u043d\u0435\u043d\u0438\u0435\u0418\u041a\u043e\u043d\u0442\u0440\u043e\u043b\u044c("{method_name}") \u2014 {len(insert_blocks)} block(s)')
                    transferred += 1
                else:
                    print(f'  [NOT_TRANSFERRED] {obj["Type"]}.{obj["Name"]} \u2014 &\u0418\u0437\u043c\u0435\u043d\u0435\u043d\u0438\u0435\u0418\u041a\u043e\u043d\u0442\u0440\u043e\u043b\u044c("{method_name}") \u2014 some blocks not found in config')
                    not_transferred += 1

    print("")
    print(f"=== Transfer check: {transferred} transferred, {not_transferred} not transferred, {needs_review} needs review ===")


# ============================================================
# MODE C: Signature check (&Вместо/&После vs original)
# ============================================================
# Every &Вместо/&После interceptor must repeat the original method's parameter list verbatim
# (names, order, defaults, Знач) — the platform compares them when the extension is applied.
# Applicability check does NOT catch missing defaults or an interceptor whose target no longer
# exists, so this mode is the only automated guard. Proven on platform 8.5.1.1529 / УТ 11.5.27.47.


def split_param_text(text):
    out, cur, q, depth = [], "", False, 0
    for ch in text:
        if ch == '"':
            q = not q
        if not q:
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth = max(0, depth - 1)
            elif ch == ',' and depth == 0:
                out.append(cur)
                cur = ""
                continue
        cur += ch
    out.append(cur)
    return [re.sub(r'\s+', ' ', p).strip() for p in out if re.sub(r'\s+', ' ', p).strip()]


# Read a parameter list starting at the given '(' (multi-line, quote-aware).
def read_param_list(lines, line_idx, open_idx):
    buf, depth, q = [], 0, False
    j, k = line_idx, open_idx
    while j < len(lines) and (j - line_idx) < 40:
        line = lines[j]
        while k < len(line):
            ch = line[k]
            if ch == '"':
                q = not q
            if not q:
                if ch == '(':
                    if depth > 0:
                        buf.append(ch)
                    depth += 1
                elif ch == ')':
                    depth -= 1
                    if depth == 0:
                        return split_param_text("".join(buf))
                    buf.append(ch)
                else:
                    buf.append(ch)
            else:
                buf.append(ch)
            k += 1
        buf.append(" ")
        j += 1
        k = 0
    return None


DECL_PAT = re.compile(r'^\s*(Процедура|Функция|Procedure|Function)\s+([A-Za-zА-Яа-яЁё0-9_]+)\s*\(', re.IGNORECASE)


# Declaration that owns an annotation: the first Процедура/Функция within 7 lines after it.
# The declared name does NOT have to repeat the annotation target — real extensions use arbitrary
# suffixes (Расш1_, лл, ТН_…Дополненная, …Доработанная), so the name is reported, not enforced.
def get_declared_signature(lines, ann_idx):
    for j in range(ann_idx + 1, min(ann_idx + 8, len(lines))):
        m = DECL_PAT.match(lines[j])
        if m:
            params = read_param_list(lines, j, lines[j].index("("))
            return {"Params": params or [], "DeclName": m.group(2), "Line": j + 1}
    return None


# Signature of the original method by exact name (annotation targets the original, unprefixed name).
def get_original_signature(text, method_name):
    m = re.search(r'(?im)^\s*(Процедура|Функция|Procedure|Function)\s+' + re.escape(method_name) + r'(?![A-Za-zА-Яа-яЁё0-9_])\s*\(', text)
    if not m:
        return None
    params = read_param_list(text.split("\n"), text.count("\n", 0, m.end() - 1), m.end() - 1 - (text.rfind("\n", 0, m.end() - 1) + 1))
    return {"Params": params or [], "Line": text.count("\n", 0, m.end() - 1) + 1}


def compare_params(a, b):
    if a == b:
        return "MATCH", ""
    notes = []
    if len(a) != len(b):
        notes.append(f"count {len(a)} vs {len(b)}")
    for i in range(min(len(a), len(b))):
        if a[i] != b[i]:
            notes.append(f"param {i + 1}: '{a[i]}' vs '{b[i]}'")
    return "MISMATCH", "; ".join(notes)


def run_signature_file(bsl, label, extension_path, config_path, counters):
    lines = open(bsl, "r", encoding="utf-8-sig").read().splitlines(keepends=True)
    ics = [ic for ic in get_interceptors(lines) if ic["type"] in ("Вместо", "После")]
    if not ics:
        return
    rel_bsl = bsl.replace(extension_path, "").lstrip("\\/")

    for ic in ics:
        at = f'{label} \u2014 {rel_bsl}:{ic["line"] + 1} \u2014 &{ic["type"]}({ic["method"]})'
        if ic["commented"]:
            print(f"  [COMMENTED]  {at}")
            counters["skipped"] += 1
            continue
        decl = get_declared_signature(lines, ic["line"])
        if not decl:
            print(f"  [DECL-NOT-FOUND] {at} \u2014 no declaration within 7 lines")
            counters["decl_missing"] += 1
            continue
        config_bsl = bsl.replace(extension_path, config_path)
        if not os.path.isfile(config_bsl):
            print(f"  [MODULE-NOT-FOUND] {at} \u2014 no {config_bsl}")
            counters["mod_missing"] += 1
            continue
        orig = get_original_signature(open(config_bsl, "r", encoding="utf-8-sig").read().replace("\r\n", "\n"), ic["method"])
        if not orig:
            print(f"  [ORIGINAL-NOT-FOUND] {at} \u2014 '{ic['method']}' not declared in the original module (dead interceptor)")
            counters["orig_missing"] += 1
            continue
        verdict, note = compare_params(decl["Params"], orig["Params"])
        name_note = ""
        if not decl["DeclName"].endswith(ic["method"]):
            name_note = f' ; decl-name: {decl["DeclName"]}'
        if ic["legacy"]:
            name_note += " ; legacy annotation form (platform 8.5 rejects it at apply)"
            counters["legacy"] += 1
        if verdict == "MATCH":
            print(f'  [MATCH] {at} \u2014 ({", ".join(decl["Params"])}){name_note}')
            counters["matched"] += 1
        else:
            print(f'  [MISMATCH] {at} \u2014 decl: ({", ".join(decl["Params"])}) | orig: ({", ".join(orig["Params"])}) \u2014 {note}{name_note}')
            counters["mismatched"] += 1


def mode_c(objects, extension_path, config_path):
    counters = {"matched": 0, "mismatched": 0, "orig_missing": 0, "mod_missing": 0,
                "decl_missing": 0, "skipped": 0, "legacy": 0}

    for obj in objects:
        info = get_object_info(obj["Type"], obj["Name"], extension_path)
        if info is None or not info["Exists"] or not info["Borrowed"]:
            continue
        if obj["Type"] not in CHILD_TYPE_DIR_MAP:
            continue
        for bsl in get_bsl_files(obj["Type"], obj["Name"], extension_path):
            run_signature_file(bsl, f'{obj["Type"]}.{obj["Name"]}', extension_path, config_path, counters)

    # Root-level modules of the extension (SessionModule, ManagedApplicationModule, …) have no
    # child object, so they are walked separately — the original path is identical under Ext.
    root_ext = os.path.join(extension_path, "Ext")
    if os.path.isdir(root_ext):
        for dirpath, _, filenames in os.walk(root_ext):
            for fn in filenames:
                if fn.lower().endswith(".bsl"):
                    run_signature_file(os.path.join(dirpath, fn), "(root module)", extension_path, config_path, counters)

    print("")
    print(f'=== Signature check: {counters["matched"]} matched, {counters["mismatched"]} mismatched, '
          f'{counters["orig_missing"]} original missing, {counters["mod_missing"]} module missing, '
          f'{counters["decl_missing"]} declaration missing, {counters["skipped"]} commented, {counters["legacy"]} legacy-form ===')


# --- Main ---

def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Analyze and compare 1C configuration extension (CFE)", allow_abbrev=False)
    parser.add_argument("-ExtensionPath", required=True, help="Path to extension dump root")
    parser.add_argument("-ConfigPath", required=True, help="Path to base config dump root")
    parser.add_argument("-Mode", choices=["A", "B", "C"], default="A", help="A=overview, B=transfer check, C=signature check")
    args = ci_parse_args(parser)

    extension_path = args.ExtensionPath
    config_path = args.ConfigPath
    mode = args.Mode

    # --- Resolve paths ---
    if not os.path.isabs(extension_path):
        extension_path = os.path.join(os.getcwd(), extension_path)
    if not os.path.isabs(config_path):
        config_path = os.path.join(os.getcwd(), config_path)
    if os.path.isfile(extension_path):
        extension_path = os.path.dirname(extension_path)
    if os.path.isfile(config_path):
        config_path = os.path.dirname(config_path)

    # Canonical absolute form: module paths are later located by plain substring replace,
    # and '/'-style input would silently fail to match backslash paths produced by os.path.join.
    extension_path = os.path.abspath(extension_path).rstrip("\\/")
    config_path = os.path.abspath(config_path).rstrip("\\/")

    ext_cfg = os.path.join(extension_path, "Configuration.xml")
    src_cfg = os.path.join(config_path, "Configuration.xml")
    if not os.path.isfile(ext_cfg):
        print(f"Extension Configuration.xml not found: {ext_cfg}", file=sys.stderr)
        sys.exit(1)
    if not os.path.isfile(src_cfg):
        print(f"Config Configuration.xml not found: {src_cfg}", file=sys.stderr)
        sys.exit(1)

    # --- Parse extension Configuration.xml ---
    parser_xml = etree.XMLParser(remove_blank_text=False)
    ext_doc = etree.parse(ext_cfg, parser_xml)
    ext_root = ext_doc.getroot()

    ext_props = ext_root.find(".//md:Configuration/md:Properties", MD_NSMAP)
    ext_name_node = ext_props.find("md:Name", MD_NSMAP) if ext_props is not None else None
    ext_name = ext_name_node.text if ext_name_node is not None and ext_name_node.text else "?"
    prefix_node = ext_props.find("md:NamePrefix", MD_NSMAP) if ext_props is not None else None
    name_prefix = prefix_node.text if prefix_node is not None and prefix_node.text else ""
    purpose_node = ext_props.find("md:ConfigurationExtensionPurpose", MD_NSMAP) if ext_props is not None else None
    purpose = purpose_node.text if purpose_node is not None and purpose_node.text else "?"

    print(f"=== cfe-diff Mode {mode}: {ext_name} ({purpose}) ===")
    print(f"    NamePrefix: {name_prefix}")
    print("")

    # --- Collect ChildObjects ---
    child_obj_node = ext_root.find(".//md:Configuration/md:ChildObjects", MD_NSMAP)
    if child_obj_node is None:
        print("[WARN] No ChildObjects in extension")
        sys.exit(0)

    objects = []
    for child in child_obj_node:
        if not isinstance(child.tag, str):
            continue
        ln = etree.QName(child.tag).localname
        if ln == "Language":
            continue
        objects.append({"Type": ln, "Name": child.text or ""})

    if len(objects) == 0:
        print("No objects (besides Language) in extension.")
        sys.exit(0)

    # --- Run selected mode ---
    if mode == "A":
        mode_a(objects, extension_path)
    elif mode == "B":
        mode_b(objects, extension_path, config_path)
    elif mode == "C":
        mode_c(objects, extension_path, config_path)


if __name__ == "__main__":
    main()
