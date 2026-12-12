"""Anteater Racing addition: git merge drivers for the parts library.

A plain `git pull` (GitHub Desktop) merges files line by line. For the parts list that
shows a conflict whenever two people touch neighbouring rows, and picking one side there
silently drops the other person's parts. These drivers merge the library files the same
way Publish does, so a pull for PCB changes can't damage the library:

    catalog  appdata/components.csv   merged by part ID, field by field
    boards   appdata/boards.json      board tags merged per part
    table    sym-lib-table, fp-lib-table   entries merged by library name
    derived  other generated files    never conflict (rebuilt on the next save or Publish)

git calls:  python anteater_merge.py <kind> %O %A %B   (base, mine -> result, theirs)
Registered on each PC by install() (the launcher and the app call it); .gitattributes in
"Standard Parts Library" says which files use which driver. Without the registration git
just does its normal merge.
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
KINDS = ("catalog", "boards", "table", "derived")


def _text(path):
    return Path(path).read_text(encoding="utf-8", errors="replace")


def _plain(base, mine, theirs):
    """git's normal three-way merge into `mine`; returns its exit code (0 = clean)."""
    return subprocess.run(["git", "merge-file", "-L", "mine", "-L", "base", "-L", "theirs",
                           mine, base, theirs]).returncode


def _table(base, mine, theirs):
    from manager.sexpr import children, dump, parse, value

    def read(path):
        tree = parse(_text(path))
        return tree, {str(value(lib, "name")): lib for lib in children(tree, "lib")}

    (_, b), (tree, m), (_, t) = read(base), read(mine), read(theirs)
    names = [n for n in m if n in t or n not in b]            # mine, minus what theirs removed
    names += [n for n in t if n not in m and n not in b]      # plus what theirs added
    head = [n for n in tree if not (isinstance(n, list) and n and n[0] == "lib")]
    return dump([*head, *[(t if m.get(n) == b.get(n) and n in t else m)[n] for n in names]]) + "\n"


def merge(kind, base, mine, theirs):
    if kind == "derived":
        # try the normal merge on a copy; if it isn't clean keep mine (it gets rebuilt anyway)
        keep = Path(mine).read_bytes()
        if _plain(base, mine, theirs) != 0:
            Path(mine).write_bytes(keep)
        return 0
    try:
        if kind == "catalog":
            from manager.anteater_publish import _merge_catalog

            merged, _ = _merge_catalog(_text(base), _text(theirs), _text(mine))
        elif kind == "boards":
            from manager.anteater_boards import merge as merge_boards

            merged, _ = merge_boards(_text(base), _text(theirs), _text(mine))
        else:
            merged = _table(base, mine, theirs)
    except Exception as exc:  # anything unexpected: fall back to git's own merge
        print(f"anteater_merge ({kind}): {exc}", file=sys.stderr)
        merged = None
    if merged is None:
        # a real clash (two people changed the same field of the same part): show git's
        # normal conflict; the launcher's repair or Publish asks which version to keep
        return _plain(base, mine, theirs) if kind != "table" else 0
    Path(mine).write_text(merged, encoding="utf-8", newline="")
    return 0


def install(repo):
    """Register the drivers in this clone's git config (idempotent). True if anything changed."""
    changed = False
    script = (HERE / "anteater_merge.py").as_posix()
    python = Path(sys.executable).as_posix()
    for kind in KINDS:
        want = {f"merge.anteater-{kind}.name": f"Anteater parts library ({kind})",
                f"merge.anteater-{kind}.driver": f'"{python}" "{script}" {kind} %O %A %B'}
        for key, val in want.items():
            have = subprocess.run(["git", "config", "--local", "--get", key], cwd=repo,
                                  capture_output=True, text=True).stdout.strip()
            if have != val:
                subprocess.run(["git", "config", "--local", key, val], cwd=repo, check=False)
                changed = True
    return changed


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--install":
        install(sys.argv[2])
        sys.exit(0)
    if len(sys.argv) != 5 or sys.argv[1] not in KINDS:
        sys.exit("usage: anteater_merge.py <catalog|boards|table|derived> %O %A %B")
    sys.exit(merge(*sys.argv[1:]))
