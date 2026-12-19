"""``toypycmor diagnose|cmorize RUN_FILE [RULE...]``: a run file and the names of rules to run.

The run file's directory is put on ``sys.path``, so model modules kept next to it
(``awiesm3/steps.py``, ``awiesm3/units.py``) are importable by the names the rules use.
Exit status 1 if any rule fails. ``diagnose --json`` prints one JSON document instead of text:
``{"format": "toypycmor.diagnose/2", "ok": ..., "rules": [...]}``, each rule as
``Diagnosis.as_dict`` gives it, or ``{..., "ok": false, "error": ..., "problems": [...]}`` when the
run file or the rule names are wrong.
"""

import argparse
import json
import sys
from pathlib import Path

from toypycmor.rules import Rule, RuleError, load_run, pick_rules


def _same_output(rules: list[Rule]) -> list[str]:
    """Rules that would write the same file: refused before anything runs, not after."""
    by_output: dict[str, list[str]] = {}
    for rule in rules:
        by_output.setdefault(str(rule.variable.compound_name), []).append(rule.name)
    return [
        f"rules {', '.join(names)} all write {output}; name one of them"
        for output, names in by_output.items()
        if len(names) > 1
    ]


def _print_json(report: dict) -> None:
    print(json.dumps({"format": "toypycmor.diagnose/2", **report}, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toypycmor", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (
        ("diagnose", "report every stage against the real input; write nothing"),
        ("cmorize", "write checked CMIP7 files"),
    ):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("run_file")
        cmd.add_argument(
            "rules",
            nargs="*",
            help="names of the rules to run (default: the run file's select, else all)",
        )
        if name == "diagnose":
            cmd.add_argument("--json", action="store_true", help="one JSON document, not text")
        if name == "cmorize":
            cmd.add_argument("--overwrite", action="store_true")
            cmd.add_argument("--version", help="dataset version, default vYYYYMMDD of today")
    args = parser.parse_args(argv)

    run_file = Path(args.run_file).resolve()
    sys.path.insert(0, str(run_file.parent))
    try:
        config = load_run(run_file)
        rules = pick_rules(config, args.rules)
    except RuleError as err:
        if getattr(args, "json", False):
            _print_json({"ok": False, "error": err.what, "problems": err.problems})
        else:
            print(err, file=sys.stderr)
        return 1

    same = _same_output(rules)
    if same and args.command == "cmorize":
        print("\n".join(same), file=sys.stderr)
        return 1

    if args.command == "diagnose" and args.json:
        from toypycmor.diagnose import diagnose

        reports = [diagnose(rule, config).as_dict() for rule in rules]
        ok = all(r["ok"] for r in reports)
        _print_json({"ok": ok, "rules": reports})
        return 0 if ok else 1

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
            if written.values is not None:
                print(f"  {written.values}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
