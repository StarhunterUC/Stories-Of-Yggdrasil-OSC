"""Generate offline patched files. Never writes into the input source tree."""
from pathlib import Path
import argparse
import ast
import shutil

HERE = Path(__file__).resolve().parent

def replace_once(source, old, new):
    if source.count(old) != 1:
        raise ValueError("Unexpected source anchor: " + old[:100])
    return source.replace(old, new, 1)

def patch_standard(source):
    if 'osc_physical_recast_v1' in source or 'reserve_physical(attacker)' in source:
        raise ValueError('Physical recast already present; use an unmodified snapshot.')
    start = source.index("def _osc_ia_commit_player_contact(source,target,action,*,pvp_scope=None):")
    end = source.index("\ndef _osc24_audit_status_v1934", start)
    segment = source[start:end]
    anchor = '            a_stats=_osc24_player_stats_v52554(_copy.deepcopy(attacker))'
    segment = replace_once(segment, anchor,
        '            if action["kind"]=="physical":\n'
        '                from core.osc_physical_recast_v1 import reserve_physical\n'
        '                reserve_physical(attacker)\n' + anchor)
    return source[:start] + segment + source[end:]

def patch_mixed(source):
    if 'osc_physical_recast_v1' in source or 'reserve_physical(attacker)' in source:
        raise ValueError('Physical recast already present; use an unmodified snapshot.')
    anchor = '        astats=bridge._combat_stats_snapshot(attacker) if an else namespace["_osc24_player_stats_v52554"](copy.deepcopy(attacker))'
    return replace_once(source, anchor,
        '        from core.osc_physical_recast_v1 import reserve_physical\n'
        '        reserve_physical(attacker)\n' + anchor)

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    source, out = a.source.resolve(), a.output.resolve()
    if out == source or source in out.parents or out in source.parents or out.exists():
        raise SystemExit("Choose a new separate offline output directory.")
    files = {
        "admin_server.py": patch_standard((source/"admin_server.py").read_text(encoding="utf-8")),
        "core/osc_mixed_runtime_v1.py": patch_mixed((source/"core/osc_mixed_runtime_v1.py").read_text(encoding="utf-8")),
        "core/osc_physical_recast_v1.py": (HERE/"osc_physical_recast_v1.py").read_text(encoding="utf-8"),
    }
    for path, code in files.items():
        ast.parse(code, filename=path)
    for path, code in files.items():
        dest=out/path
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_text(code,encoding="utf-8")
    print("Offline patch generated; no live changes. Not deployment approval.")

if __name__=="__main__":
    main()
