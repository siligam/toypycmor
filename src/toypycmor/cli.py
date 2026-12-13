"""``toypycmor diagnose|cmorize RUN_FILE RULE...``: the run file plus rule files or directories.

The run file's directory is put on ``sys.path``, so model modules kept next to it
(``awiesm3/steps.py``, ``awiesm3/units.py``) are importable by the names the rules use.
Exit status 1 if any rule fails.
"""

import argparse
import sys
from pathlib import Path

from toypycmor.rules import Fragments, Rule, RuleError, load_rule, load_rules, load_run


def _rules(paths: list[str], fragments: Fragments | None) -> list[Rule]:
    out: list[Rule] = []
    for p in map(Path, paths):
        out += load_rules(p, fragments=fragments) if p.is_dir() else [load_rule(p, fragments)]
    return out


def _same_output(rules: list[Rule]) -> list[str]:
    """Rules that would write the same file: refused before anything runs, not after."""
    by_output: dict[str, list[str]] = {}
    for rule in rules:
        by_output.setdefault(str(rule.variable.compound_name), []).append(rule.name)
    return [
        f"rules {', '.join(names)} all write {output}; pick one"
        for output, names in by_output.items()
        if len(names) > 1
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toypycmor", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (
        ("diagnose", "report every stage against the real input; write nothing"),
        ("cmorize", "write checked CMIP7 files"),
    ):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("run_file")
        cmd.add_argument("rules", nargs="+", help="rule files or directories of rule files")
        if name == "cmorize":
            cmd.add_argument("--overwrite", action="store_true")
            cmd.add_argument("--version", help="dataset version, default vYYYYMMDD of today")
    args = parser.parse_args(argv)

    run_file = Path(args.run_file).resolve()
    sys.path.insert(0, str(run_file.parent))
    try:
        config = load_run(run_file)
        rules = _rules(args.rules, config.fragments)
    except RuleError as err:
        print(err, file=sys.stderr)
        return 1

    same = _same_output(rules)
    if same and args.command == "cmorize":
        print("\n".join(same), file=sys.stderr)
        return 1

    failed = 0
    for rule in rules:
        if args.command == "diagnose":
            from toypycmor.diagnose import diagnose

            diagnosis = diagnose(rule, config)
            print(diagnosis, end="\n\n")
            failed += not diagnosis.ok
            continue
        from toypycmor.cmorize import cmorize

        try:
            written = cmorize(rule, config, version=args.version, overwrite=args.overwrite)
        except Exception as err:  # report the rule and go on with the next
            print(f"{rule.name}: FAILED\n{err}\n", file=sys.stderr)
            failed += 1
        else:
            print(f"{rule.name}: {written.path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
