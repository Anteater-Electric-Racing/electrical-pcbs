"""Anteater Racing addition: keep the library in step with the boards' schematics.

For every board that isn't excluded (boards.json "excluded"), read its schematic with kicad-cli and:
  * add parts that have an MPN but aren't in the library yet, through the normal importer
    (symbol from the schematic, footprint from the board or the KiCad/project libraries);
  * rebuild the board's tags from what is actually placed (by library part ID or MPN);
  * list what couldn't be added (no MPN, or a problem) in appdata/board-parts.json, which the
    Boards page shows as each board's to-do list.

The GitHub Action runs this with add=True on every schematic push, so one place adds parts and
two people never add the same part at once. The app runs it with add=False to refresh the list.
"""
import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from . import anteater_boards as B
from . import cad
from .bom import truth
from .sexpr import Quoted as Q, child, children, dump, parse, value
from .storage import APPDATA, json_bytes

REPORT = APPDATA + "/board-parts.json"
AUTO_NOTE = "Added automatically from the {board} schematic ({refs})."

MPN_FIELDS = ("mpn", "manufacturer part number", "manufacturer_part_number", "mfr part number", "mfr pn",
              "mfr. #", "part number", "mpn#")
MFR_FIELDS = ("manufacturer", "manufacturer name", "manufacturer_name", "mfr", "mfr.", "mfg")
# MPN prefix -> manufacturer, for schematics that give an MPN but no manufacturer
MFR_PREFIX = [
    ("RC0805", "YAGEO"), ("RC0603", "YAGEO"), ("RC1206", "YAGEO"), ("RT0805", "YAGEO"), ("CC0805", "YAGEO"),
    ("CC0603", "YAGEO"), ("RMCF", "Stackpole Electronics"), ("RNCP", "Stackpole Electronics"),
    ("CSRN", "Stackpole Electronics"), ("ERJ-", "Panasonic"), ("ECA-", "Panasonic"), ("CL10", "Samsung Electro-Mechanics"),
    ("CL21", "Samsung Electro-Mechanics"), ("CL31", "Samsung Electro-Mechanics"), ("GRM", "Murata"), ("GCM", "Murata"),
    ("EMK", "Taiyo Yuden"), ("TMK", "Taiyo Yuden"), ("CRCW", "Vishay Dale"), ("CRG0", "TE Connectivity"),
    ("C0805C", "KEMET"), ("C0603C", "KEMET"), ("0805", "KYOCERA AVX"), ("RTO020", "Vishay"), ("MP9", "Caddock"),
    ("SN65", "Texas Instruments"), ("SN74", "Texas Instruments"), ("TLV", "Texas Instruments"),
    ("TPS", "Texas Instruments"), ("LM", "Texas Instruments"), ("ISO", "Texas Instruments"), ("AMC", "Texas Instruments"),
    ("ADS", "Texas Instruments"), ("TCAN", "Texas Instruments"), ("MCP", "Microchip Technology"),
    ("IRF", "Infineon Technologies"), ("IRL", "Infineon Technologies"), ("SI23", "Vishay Siliconix"),
    ("0039", "Molex"), ("0046", "Molex"), ("39-", "Molex"), ("8742", "Molex"), ("4620", "Molex"),
    ("DT15", "TE Connectivity"), ("DT06", "TE Connectivity"), ("DT04", "TE Connectivity"),
    ("3296", "Bourns"), ("3224", "Bourns"), ("SB5", "Diodes Incorporated"), ("1N4", "onsemi"),
    ("MFR-25", "YAGEO"), ("0031.", "Schurter"), ("SLR-", "ROHM Semiconductor"),
]
NOT_A_PART = re.compile(r"^(~|-|n/?a|tbd|none|dnp|\?)$", re.I)
COMPANY = re.compile(r"\b(inc|ltd|llc|corp|gmbh|co)\.?$|^(texas instruments|lite-on|microchip|vishay|onsemi|"
                     r"murata|yageo|molex|te connectivity|analog devices|infineon)\b", re.I)
SKIP_REF = re.compile(r"^(TP|MH|H|FID|LOGO|#)\d*", re.I)

CATEGORY_BY_LIB = [
    (r"^Regulator", "Regulator"), (r"^Amplifier|Comparator", "Comparator - Op-Amp"),
    (r"^Interface_CAN", "CAN Transceiver"), (r"^Isolator|Optocoupler", "Optocoupler"),
    (r"^(Logic|74xx|4xxx|CMOS)", "Logic IC"), (r"^Timer", "Timer"), (r"^Relay", "Relay"), (r"^Switch", "Switch"),
    (r"^Converter_DCDC", "DC-DC Converter"), (r"^(MCU|RF_Module)", "Microcontroller"),
    (r"^Connector", "Connector"), (r"^Transistor_FET", "MOSFET"), (r"^Fuse", "Fuse"), (r"^Diode|Power_Protection", "Diode"),
]
CATEGORY_BY_REF = {"R": "Resistor", "C": "Capacitor", "D": "Diode", "LED": "LED", "J": "Connector", "P": "Connector",
                   "Q": "MOSFET", "K": "Relay", "SW": "Switch", "S": "Switch", "F": "Fuse", "RV": "Potentiometer",
                   "HS": "Heat Sink", "L": "Inductor", "Y": None}
TYPE_BY_REF = {"R": "resistor", "C": "capacitor", "J": "connector", "P": "connector", "U": "IC"}


def kicad_share():
    for c in (os.environ.get("KICAD_SHARE"), r"C:\Program Files\KiCad\10.0\share\kicad", "/usr/share/kicad",
              "/Applications/KiCad/KiCad.app/Contents/SharedSupport"):
        if c and (Path(c) / "footprints").is_dir():
            return Path(c)
    return None


def prefix(ref):
    return re.match(r"[A-Za-z]*", ref).group(0).upper()


def field(fields, names):
    low = {k.strip().casefold(): v.strip() for k, v in fields.items() if v and v.strip()}
    return next((low[n] for n in names if n in low), "")


def norm_mpn(mpn):
    return re.sub(r"\s+", "", mpn or "").casefold()


# ---- reading a board ---------------------------------------------------------
def placed(sch, cli):
    """Components placed on a board (BOM view): ref, value, footprint, lib_id, fields."""
    with tempfile.TemporaryDirectory() as tmp:
        xml = Path(tmp) / "bom.xml"
        r = subprocess.run([cli, "sch", "export", "python-bom", str(sch), "-o", str(xml)], capture_output=True, text=True)
        if r.returncode or not xml.exists():
            raise ValueError(f"KiCad couldn't read {sch.name}: " + (r.stderr or r.stdout)[-300:])
        root = ET.fromstring(xml.read_bytes())
    out = []
    for comp in root.findall("./components/comp"):
        fields = {f.get("name", ""): f.text or "" for f in comp.findall("./fields/field")}
        for p in comp.findall("./property"):
            fields[p.get("name", "")] = p.get("value", "true")
        ref = comp.get("ref", "")
        if (SKIP_REF.match(ref) or truth(fields.get("dnp", fields.get("DNP", "")))
                or truth(fields.get("exclude_from_bom", fields.get("Exclude from BOM", "")))):
            continue
        src = comp.find("libsource")
        out.append(dict(ref=ref, value=comp.findtext("value", ""), footprint=comp.findtext("footprint", ""),
                        lib_id=f"{src.get('lib', '')}:{src.get('part', '')}" if src is not None else "",
                        description=(src.get("description", "") if src is not None else "") or fields.get("Description", ""),
                        datasheet=comp.findtext("datasheet", "") or fields.get("Datasheet", ""), fields=fields))
    return out


def board_symbol(project_dir, lib_id, ref):
    """A symbol as embedded in the board's schematics, as a one-symbol library (or None).
    A symbol edited in the schematic is stored under its own name (lib_name, e.g. PMOS_2)."""
    trees = [parse(sch.read_text(encoding="utf-8")) for sch in sorted(project_dir.glob("*.kicad_sch"))]
    wanted = [lib_id]
    for tree in trees:
        for inst in children(tree, "symbol"):
            if any(str(p[1]) == "Reference" and str(p[2]) == ref for p in children(inst, "property")):
                if child(inst, "lib_name") is not None:
                    wanted.insert(0, str(value(inst, "lib_name")))
    for key in wanted:
        for tree in trees:
            for n in children(child(tree, "lib_symbols") or [], "symbol"):
                if str(n[1]) == key:
                    node = copy.deepcopy(n)
                    name = lib_id.split(":", 1)[-1]
                    short = key.split(":", 1)[-1]
                    node[1] = Q(name)
                    for prop in children(node, "property"):
                        if str(prop[1]) == "Reference":
                            prop[2] = Q(prefix(str(prop[2])) or "U")
                    for unit in children(node, "symbol"):
                        if str(unit[1]).startswith(short + "_"):
                            unit[1] = Q(name + str(unit[1])[len(short):])
                    return cad.symbol_library(node, name)
    return None


def pcb_footprint(pcb, ref):
    """The footprint placed for `ref` on the board, as a library footprint (or None)."""
    if not pcb.exists() or pcb.stat().st_size < 200:
        return None
    tree = parse(pcb.read_text(encoding="utf-8"))
    for fp in children(tree, "footprint"):
        refs = [str(p[2]) for p in children(fp, "property") if str(p[1]) == "Reference"]
        if refs != [ref] or str(value(fp, "layer")) != "F.Cu":
            continue
        at = child(fp, "at")
        rot = float(at[3]) if at is not None and len(at) > 3 else 0.0
        out = [fp[0], Q(str(fp[1]).split(":", 1)[-1])]
        for n in fp[2:]:
            if isinstance(n, list) and n and n[0] in ("at", "uuid", "path", "sheetname", "sheetfile", "locked", "placed"):
                continue
            if isinstance(n, list) and n and n[0] in ("pad", "property", "fp_text"):
                n = [x for x in n if not (isinstance(x, list) and x and x[0] in ("net", "uuid", "pinfunction", "pintype"))]
                pos = child(n, "at")
                if pos is not None and len(pos) > 3:  # board angles include the footprint's rotation
                    local = (float(pos[3]) - rot) % 360 if n[0] == "pad" else 0
                    del pos[3:]
                    if local:
                        pos.append(f"{local:g}")
                if n[0] == "property" and str(n[1]) == "Reference":
                    n[2] = Q("REF**")
            out.append(n)
        return dump(out) + "\n"
    return None


def library_footprint(project_dir, fp_id):
    """A footprint by its lib:name, from the project's fp-lib-table or KiCad's own libraries."""
    if ":" not in fp_id:
        return None, None
    nick, name = fp_id.split(":", 1)
    table = project_dir / "fp-lib-table"
    if table.exists():
        for lib in children(parse(table.read_text(encoding="utf-8")), "lib"):
            if str(value(lib, "name")) == nick:
                uri = str(value(lib, "uri")).replace("${KIPRJMOD}", str(project_dir))
                p = Path(uri) / f"{name}.kicad_mod"
                if p.exists():
                    return p.read_text(encoding="utf-8"), project_dir
    share = kicad_share()
    if share:
        p = share / "footprints" / f"{nick}.pretty" / f"{name}.kicad_mod"
        if p.exists():
            return p.read_text(encoding="utf-8"), project_dir
    return None, None


def model_for(footprint_text, project_dir):
    """The STEP file a footprint's 3D model points at, if it can be found."""
    m = re.search(r'\(model\s+"?([^"\n)]+?)"?\s', footprint_text)
    if not m:
        return None
    raw = m.group(1)
    share = kicad_share()
    raw = re.sub(r"\$\{KICAD\d*_3DMODEL_DIR\}", lambda _: str(share / "3dmodels") if share else "<none>", raw)
    raw = raw.replace("${KIPRJMOD}", str(project_dir))
    p = Path(raw) if Path(raw).is_absolute() else project_dir / raw
    for cand in (p, p.with_suffix(".step"), p.with_suffix(".stp"), p.with_suffix(".STEP")):
        if cand.exists() and cand.suffix.lower() in (".step", ".stp"):
            return cand.read_bytes()
    return None


# ---- passives ------------------------------------------------------------------
def passive_specs(kind, mpn):
    """(tolerance, rating) read from common resistor/capacitor MPNs, or None."""
    m = mpn.upper()
    if kind == "resistor":
        rules = [(r"^RC\d{4}([FJ])R-(07|7W)", lambda g: ("1%" if g[0] == "F" else "5%", "0.125" if g[1] == "07" else "0.25")),
                 (r"^RMCF\d{4}([FJ])", lambda g: ("1%" if g[0] == "F" else "5%", "0.125")),
                 (r"^ERJ-6(GEYJ|ENF|EKF)", lambda g: ("5%" if g[0] == "GEYJ" else "1%", "0.125")),
                 (r"^CRCW0805.{4}([FJ]).*HP", lambda g: ("1%" if g[0] == "F" else "5%", "0.5")),
                 (r"^CRCW0805.{4}([FJ])", lambda g: ("1%" if g[0] == "F" else "5%", "0.125")),
                 (r"^CRG0805([FJ])", lambda g: ("1%" if g[0] == "F" else "5%", "0.125"))]
    else:
        tol = {"B": "0.1pF", "C": "0.25pF", "D": "0.5pF", "F": "1%", "G": "2%", "J": "5%", "K": "10%", "M": "20%", "Z": "+80/-20%"}
        cl = {"A": "25", "B": "50", "C": "100", "O": "16", "P": "10", "Q": "6.3", "L": "35", "R": "4"}
        murata = {"0G": "4", "0J": "6.3", "1A": "10", "1C": "16", "1E": "25", "1V": "35", "1H": "50", "2A": "100",
                  "2E": "250", "2J": "630"}
        kemet = {"9": "6.3", "8": "10", "4": "16", "3": "25", "6": "35", "5": "50", "1": "100"}
        avx = {"6": "6.3", "Z": "10", "Y": "16", "3": "25", "D": "35", "5": "50", "1": "100"}
        rules = [(r"^CL\d\d[A-Z]\d{3}([A-Z])([A-Z])", lambda g: (tol.get(g[0]), cl.get(g[1]))),
                 (r"^CC\d{4}([A-Z])R[A-Z0-9]{3}(\d)", lambda g: (tol.get(g[0]), {"5": "6.3", "6": "10", "7": "16", "8": "25", "9": "50", "0": "100"}.get(g[1]))),
                 (r"^G[RC][MT]\d{2}\w{3}(\d[A-Z])\d{3}([A-Z])", lambda g: (tol.get(g[1]), murata.get(g[0]))),
                 (r"^[ETJ]MK\d{3}\w{2,3}\d{3}([A-Z])", lambda g: (tol.get(g[0]), {"E": "16", "T": "25", "J": "6.3"}.get(m[0]))),
                 (r"^C\d{4}C\d{3}([A-Z])(\d)", lambda g: (tol.get(g[0]), kemet.get(g[1]))),
                 (r"^\d{4}(\w)C\d{3}([A-Z])", lambda g: (tol.get(g[1]), avx.get(g[0])))]
    for pattern, fn in rules:
        g = re.match(pattern, m)
        if g:
            tolerance, rating = fn(g.groups())
            if tolerance and rating:
                return tolerance, rating
    return None


MULT = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "r": 1, "": 1, "k": 1e3, "M": 1e6, "meg": 1e6}


def parse_value(v):
    """'100nF' / '0.1 u' / '4k7' / '390r' / '12K 1%' -> number (farads or ohms), or None."""
    v = re.sub(r"\s+", "", re.sub(r"\s*\d+(\.\d+)?%.*$", "", v.strip()))
    v = re.sub(r"(?i)(ohms?|Ω|f)$", "", v)
    m = re.fullmatch(r"(\d*\.?\d+)(meg|[pnuµmrRkKM]?)", v) or re.fullmatch(r"(\d+)([pnuµrRkKM])(\d+)", v) \
        or re.fullmatch(r"()([rR])(\d+)", v)
    if not m:
        return None
    unit = m.group(2)
    unit = unit if unit in ("M", "meg") else unit.lower()
    num = float((m.group(1) or "0") + ("." + m.group(3) if m.lastindex == 3 else ""))
    return num * MULT[unit]


def mpn_value(kind, mpn):
    """The value encoded in common resistor/capacitor MPNs (farads or ohms), or None."""
    m = mpn.upper()
    if kind == "capacitor":
        g = (re.match(r"^CL\d\d[A-Z](\d{3})", m) or re.match(r"^G[RC][MT]\d\d\w{5}(\d{3})", m)
             or re.match(r"^C\d{4}C(\d{3})", m) or re.match(r"^\d{5}C(\d{3})", m)
             or re.match(r"^CC\d{4}\w{8}(\d{3})", m) or re.match(r"^[ETJ]MK\d{3}\w{2,3}(\d{3})", m))
        if g:
            code = g.group(1)
            return int(code[:2]) * 10 ** int(code[2]) * 1e-12 if code[2] != "9" else int(code[:2]) * 1e-13
        return None
    g = (re.match(r"^R[CT]\d{4}[FJ]R-(?:07|7W)(\d*[RKM]\d*)L", m) or re.match(r"^RMCF\d{4}[FJ][GT](\d*[RKM]\d*)", m)
         or re.match(r"^CRG\d{4}[FJ](\d*[RKM]\d*)", m) or re.match(r"^CRCW\d{4}(\d*[RKM]\d*)[FJ]", m)
         or re.match(r"^CSRN\d{4}[FJ]K(\d*[RKM]\d*)", m))
    if g:
        return parse_value(g.group(1).lower().replace("m", "M"))
    g = re.match(r"^RTO0\d0[FJ](\d{4})(\d)", m)  # Vishay RTO: 4 digits x 10^n
    if g:
        return int(g.group(1)) * 10 ** int(g.group(2))
    g = re.match(r"^ERJ-\w{4,5}?(\d{3,4})V", m)
    if g:
        code = g.group(1)
        return int(code[:-1]) * 10 ** int(code[-1])
    return None


def mpn_size(mpn):
    """The package size (0603, 0805, ...) a passive's MPN encodes, or None."""
    m = mpn.upper()
    for pattern, sizes in ((r"^G[RC][MT](\d\d)", {"15": "0402", "18": "0603", "21": "0805", "31": "1206"}),
                           (r"^CL(\d\d)", {"05": "0402", "10": "0603", "21": "0805", "31": "1206"}),
                           (r"^[ETJ]MK(\d{3})", {"105": "0402", "107": "0603", "212": "0805", "316": "1206"}),
                           (r"^ERJ-(\d)", {"2": "0402", "3": "0603", "6": "0805", "8": "1206"}),
                           (r"^(?:C|CC|RC|RT|RMCF|CRCW|CRG|CSRN|)(0402|0603|0805|1206|2512)", None)):
        g = re.match(pattern, m)
        if g:
            return sizes.get(g.group(1)) if sizes else g.group(1)
    return None


def fmt(x, kind):
    for unit, f in (("M", 1e6), ("k", 1e3), ("", 1), ("m", 1e-3), ("u", 1e-6), ("n", 1e-9), ("p", 1e-12)):
        if x >= f * 0.999:
            return f"{x / f:g}{unit}{'F' if kind == 'capacitor' else 'Ω'}"
    return f"{x:g}"


def clean_value(v):
    v = re.sub(r"\s*\d+(\.\d+)?\s*%.*$", "", v.strip())  # "12K 1%" -> "12K"
    v = re.sub(r"(?<=\d)[rR](?=\d|$)", "R", v)            # "390r" -> "390R"
    v = re.sub(r"(?<=\d)K(?=\d|$)", "k", v)               # "12K" -> "12k"
    return v.replace("ohms", "").replace("ohm", "").replace(" ", "")


# ---- the main run --------------------------------------------------------------
def boards_to_scan(lib):
    data = B.load(lib)
    season = max((b["season"] for b in B.all_boards(lib, data)), default="")
    return [b for b in B.all_boards(lib, data)
            if b["project"] and b["season"] == season and b["key"] not in data["excluded"]], data


def run(lib, cli, add=False, log=print):
    from .importer import ImportSession

    root = B.repo_root(lib)
    boards, data = boards_to_scan(lib)
    report = {}
    groups = {}  # norm MPN -> instances on all boards
    per_board = {}
    for b in boards:
        sch = (root / b["project"]).with_suffix(".kicad_sch")
        try:
            per_board[b["key"]] = placed(sch, cli)
        except ValueError as e:
            report[b["key"]] = dict(error=str(e), placed=0, inLibrary=0, needsMpn=[], problems=[])
            continue
        for i in per_board[b["key"]]:
            i["board"], i["project_dir"], i["pcb"] = b, sch.parent, sch.with_suffix(".kicad_pcb")
            i["mpn"] = field(i["fields"], MPN_FIELDS)
            i["mfr"] = field(i["fields"], MFR_FIELDS)
            if i["mpn"] and not NOT_A_PART.match(i["mpn"]):
                groups.setdefault(norm_mpn(i["mpn"]), []).append(i)

    def by_mpn():
        return {norm_mpn(r["MPN"]): r for r in lib.rows() if r["MPN"]}

    problems = {}  # norm MPN -> reason
    added = []
    for key, inst in sorted(groups.items()):
        if key in by_mpn():
            continue
        first = inst[0]
        mpn = first["mpn"].strip()
        kind = TYPE_BY_REF.get(prefix(first["ref"]), "other")
        values = {parse_value(i["value"]) or clean_value(i["value"]).casefold() for i in inst}
        if COMPANY.search(mpn):
            problems[key] = "The MPN field holds a company name, not a part number"
            continue
        if kind in ("resistor", "capacitor") and len(values) > 1:
            problems[key] = "Same MPN on different values (" + ", ".join(sorted({f"{i['value']} {i['ref']}" for i in inst})) + ")"
            continue
        coded = mpn_value(kind, mpn) if kind in ("resistor", "capacitor") else None
        said = parse_value(first["value"])
        if coded and said and abs(coded - said) > 0.011 * coded:
            problems[key] = f"The MPN is a {fmt(coded, kind)} part but the schematic says {first['value']}"
            continue
        size = re.search(r"(?:R|C)_(0402|0603|0805|1206|2512)_", first["footprint"])
        if kind in ("resistor", "capacitor") and size and mpn_size(mpn) not in (None, size.group(1)):
            problems[key] = f"The MPN is a {mpn_size(mpn)} part but the footprint is {size.group(1)}"
            continue
        mfr = next((i["mfr"] for i in inst if i["mfr"] and not NOT_A_PART.match(i["mfr"])), "") or \
            next((m for p, m in MFR_PREFIX if mpn.upper().startswith(p.upper())), "")
        if not mfr:
            problems[key] = "No manufacturer: add a Manufacturer field next to the MPN"
            continue
        if not add:
            problems[key] = "Will be added to the library automatically after the next push"
            continue
        try:
            reason = _import(lib, ImportSession, inst, mpn, mfr, kind, log)
        except Exception as e:  # one odd part shouldn't stop the rest
            reason = f"Couldn't be added automatically ({type(e).__name__}: {str(e)[:150]}); add it with Add component"
        if reason:
            problems[key] = reason
        else:
            added.append(mpn)

    # tags and the to-do list, from what's placed
    rows = lib.rows()
    ids, mpns = {r["ID"] for r in rows}, by_mpn()
    for pid, per_part in data["usage"].items():
        for b in boards:
            if b["key"] in per_board:
                per_part.pop(b["key"], None)
    for b in boards:
        insts = per_board.get(b["key"])
        if insts is None:
            continue
        tags, needs, probs = {}, {}, {}
        for i in insts:
            pid = i["fields"].get("PartID", "")
            pid = pid if pid in ids and i["fields"].get("LibraryID") == lib.id else ""
            row = mpns.get(norm_mpn(i["mpn"])) if not pid and i["mpn"] else None
            pid = pid or (row["ID"] if row else "")
            if pid:
                tags.setdefault(pid, []).append(i["ref"])
            elif i["mpn"] and not NOT_A_PART.match(i["mpn"]):
                probs.setdefault((i["mpn"].strip(), problems.get(norm_mpn(i["mpn"]), "Not added")), []).append(i)
            else:
                needs.setdefault((i["value"], i["footprint"].split(":")[-1]), []).append(i["ref"])
        for pid, refs in tags.items():
            refs.sort(key=B.natural)
            data["usage"].setdefault(pid, {})[b["key"]] = dict(refs=", ".join(refs), qty=len(refs), source="schematic")
        report[b["key"]] = dict(
            placed=len(insts), inLibrary=sum(len(r) for r in tags.values()),
            needsMpn=[dict(refs=", ".join(sorted(r, key=B.natural)), value=v, footprint=f)
                      for (v, f), r in sorted(needs.items(), key=lambda kv: B.natural(sorted(kv[1], key=B.natural)[0]))],
            problems=[dict(refs=", ".join(sorted((i["ref"] for i in ii), key=B.natural)), value=ii[0]["value"], mpn=m, reason=why)
                      for (m, why), ii in sorted(probs.items())])
    B.save(lib, data)
    old = (lib.root / REPORT).read_bytes() if (lib.root / REPORT).exists() else b""
    new = json_bytes(dict(version=1, boards=report))
    if new != old:
        lib.transaction({REPORT: new}, lib.revision())
    return dict(added=added, boards=report)


def _import(lib, ImportSession, inst, mpn, mfr, kind, log):
    """Add one part through the importer. Returns None, or why it couldn't be added."""
    first = inst[0]
    board = first["board"]
    refs = ", ".join(sorted({i["ref"] for i in inst}, key=B.natural))
    pfx = prefix(first["ref"])
    lib_name = first["lib_id"].split(":", 1)[0]
    category = next((c for pat, c in CATEGORY_BY_LIB if re.search(pat, lib_name)), None)
    part_name = first["lib_id"].split(":", 1)[-1].upper()
    if re.search(r"\bLED", part_name) or (pfx == "D" and "LED" in first["footprint"].upper()):
        category = "LED"
    elif re.search(r"DC-?DC", first["lib_id"].upper()):
        category = "DC-DC Converter"
    category = category or CATEGORY_BY_REF.get(pfx)
    if not category or not (lib.root / "components" / category).is_dir():
        return "No matching library category; add it with Add component"
    part = dict(MPN=mpn, Manufacturer=mfr, Type=kind, Description=first["description"][:200],
                Datasheet=first["datasheet"] if first["datasheet"].startswith(("http://", "https://")) else "",
                Reference=pfx if pfx in ("U", "R", "C", "J", "D", "Q", "K", "SW", "F", "RV", "Y", "L") else "",
                Notes=AUTO_NOTE.format(board=board["name"], refs=refs))
    if kind in ("resistor", "capacitor") and parse_value(first["value"]):
        part["Value"] = clean_value(first["value"])
    s = ImportSession()
    try:
        pkg = re.search(r"(?:R|C)_(0402|0603|0805|1206|2512)_", first["footprint"])
        if kind in ("resistor", "capacitor") and pkg:
            specs = passive_specs(kind, mpn)
            if not specs:
                return "Couldn't read the tolerance/rating from this MPN; add it with Add component"
            part.update(Value=clean_value(first["value"]), Package=pkg.group(1), Tolerance=specs[0])
            part["Power_W" if kind == "resistor" else "Voltage_VDC"] = specs[1]
            draft = dict(mode="generic", part=part)
        else:
            sym = board_symbol(first["project_dir"], first["lib_id"], first["ref"])
            fp = pcb_footprint(first["pcb"], first["ref"])
            if fp is None:
                fp, _ = library_footprint(first["project_dir"], first["footprint"])
            if not sym:
                return "Symbol not found in the schematic"
            if not fp:
                return f"Footprint {first['footprint'] or '(none)'} not found; add it with Add component"
            name = re.sub(r"[^\w.-]+", "_", mpn)
            s.upload(name + ".kicad_sym", sym.encode())
            s.upload(name + ".kicad_mod", fp.encode())
            draft = dict(mode="bespoke", category="components/" + category, part=part)
            for k, a in s.assets.items():
                if a["label"].endswith(".kicad_sym"):
                    draft["symbolAsset"], draft["symbolName"] = k, cad.symbols(a["path"].read_text())[0]
                elif a["label"].endswith(".kicad_mod"):
                    draft["footprintAsset"] = k
            step = model_for(fp, first["project_dir"])
            if step:
                s.upload(name + ".step", step)
                draft["modelAsset"] = next(k for k, a in s.assets.items() if a["label"].endswith(".step"))
            else:
                part["Notes"] += " Needs a 3D model."
            if kind == "connector":
                part["Type"] = "connector"
        try:
            p = s.prepare(lib, draft)
        except ValueError as e:
            msg = str(e)
            return ("The footprint's pads don't match the symbol's pins; add it with Add component"
                    if msg.startswith("PAD_MISMATCH:") else msg)
        s.commit(lib, p["token"])
        log(f"  added {mfr} {mpn} [{category}] from {board['name']} {refs}")
        return None
    finally:
        s.close()


def main():
    """python -m manager.anteater_boardparts <library> [--add]  (used by the GitHub Action)"""
    from .storage import Library
    from .kicad import cli_path

    lib = Library(sys.argv[1])
    cli = os.environ.get("KICAD_CLI") or cli_path()
    if not cli:
        raise SystemExit("kicad-cli not found")
    r = run(lib, cli, add="--add" in sys.argv)
    print(f"Added {len(r['added'])} part(s) to the library.")
    for key, b in r["boards"].items():
        print(f"{key}: {b.get('inLibrary', 0)}/{b.get('placed', 0)} placed parts in the library, "
              f"{len(b.get('needsMpn', []))} need an MPN, {len(b.get('problems', []))} can't be added"
              + (f" ERROR {b['error']}" if b.get("error") else ""))


if __name__ == "__main__":
    main()
