"""Bundle KiCad's stock 0805 parts as selectable standard packages (symbol + footprint + STEP).

Run once from the Library Manager folder with KiCad 10 installed:
    python scripts/add_0805_packages.py ["C:/Program Files/KiCad/10.0/share/kicad"]
Files are copied unchanged from the KiCad libraries (CC BY-SA 4.0 with the KiCad exception).
"""
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager import cad  # noqa: E402
from manager.sexpr import dump  # noqa: E402

KICAD = Path(sys.argv[1] if len(sys.argv) > 1 else "C:/Program Files/KiCad/10.0/share/kicad")
ROOT = Path(__file__).resolve().parents[1] / "resources/generic_models/standard_packages"
# id, label, KiCad symbol, footprint library, footprint, 3D model folder
PACKAGES = [
    ("0805-R", "0805 · resistor", "R", "Resistor_SMD", "R_0805_2012Metric", "Resistor_SMD"),
    ("0805-C", "0805 · capacitor", "C", "Capacitor_SMD", "C_0805_2012Metric", "Capacitor_SMD"),
    ("0805-LED", "0805 · LED", "LED", "LED_SMD", "LED_0805_2012Metric", "LED_SMD"),
    ("0805-D", "0805 · diode", "D", "Diode_SMD", "D_0805_2012Metric", "Diode_SMD"),
    ("0805-L", "0805 · inductor", "L", "Inductor_SMD", "L_0805_2012Metric", "Inductor_SMD"),
    ("0805-FB", "0805 · ferrite bead", "FerriteBead", "Inductor_SMD", "L_0805_2012Metric", "Inductor_SMD"),
    ("0805-F", "0805 · fuse", "Fuse", "Fuse", "Fuse_0805_2012Metric", "Fuse"),
]
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()

device = (KICAD / "symbols/Device.kicad_sym").read_text(encoding="utf-8")
symbols = [cad.flatten_symbol(device, sym) for sym in dict.fromkeys(p[2] for p in PACKAGES)]
sym_file = ROOT / "StandardPackages.kicad_sym"
sym_file.write_text(dump(["kicad_symbol_lib", ["version", "20241209"], ["generator", "kicad_library_manager"], *symbols]) + "\n", encoding="utf-8")

others = [e for e in json.loads((ROOT / "inventory.json").read_text()) if not e["id"].startswith("0805-")]
inventory = []  # the 0805 set is listed first
for ident, label, sym, fplib, fp, models in PACKAGES:
    src_fp = KICAD / f"footprints/{fplib}.pretty/{fp}.kicad_mod"
    src_model = KICAD / f"3dmodels/{models}.3dshapes/{fp}.step"
    dst_fp, dst_model = ROOT / f"StandardPackages.pretty/{fp}.kicad_mod", ROOT / f"models-3d/{fp}.step"
    dst_fp.write_bytes(src_fp.read_bytes())
    dst_model.write_bytes(src_model.read_bytes())
    inventory.append(dict(
        id=ident, label=label, source=f"{fplib}:{fp}", symbolSource=f"Device:{sym}",
        symbol="StandardPackages.kicad_sym", symbolName=sym, symbolSHA256=sha(sym_file),
        footprint=f"StandardPackages.pretty/{fp}.kicad_mod", footprintSHA256=sha(dst_fp),
        model=f"models-3d/{fp}.step", modelSHA256=sha(dst_model),
    ))
(ROOT / "inventory.json").write_text(json.dumps(inventory + others, indent=2) + "\n")
print("bundled", ", ".join(p[0] for p in PACKAGES))
