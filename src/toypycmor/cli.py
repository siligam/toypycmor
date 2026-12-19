"""``toypycmor diagnose|cmorize|periods RUN_FILE [RULE...]``: a run file and rule names.

Model code (``awiesm3.steps``, ``awiesm3.units``) is an installed package, imported by the names
the rules use; nothing is added to ``sys.path``.
``cmorize --years FIRST LAST`` runs only those years of the run (for one task of a job array);
``periods`` lists the ``rule<TAB>first<TAB>last`` pieces that ``output.years_per_file`` makes.
Exit status 1 if any rule fails. ``diagnose --json`` prints one JSON document instead of text:
``{"format": "toypycmor.diagnose/2", "ok": ..., "rules": [...]}``, each rule as
``Diagnosis.as_dict`` gives it, or ``{..., "ok": false, "error": ..., "problems": [...]}`` when the
run file or the rule names are wrong.
"""

import argparse
import json
import sys
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path

from toypycmor.rules import Rule, RuleError, RunConfig, load_run, pick_rules

DEFAULT_THREADS = 8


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


def _limit_threads(threads: int | None) -> AbstractContextManager:
    """Dask threads bound the memory: ``--threads``, else ``DASK_NUM_WORKERS``, else 8."""
    import dask

    if threads is None:
        if dask.config.get("num_workers", None) is not None:
            return nullcontext()
        threads = DEFAULT_THREADS
    return dask.config.set(num_workers=threads)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toypycmor", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (
        ("diagnose", "report every stage against the real input; write nothing"),
        ("cmorize", "write checked CMIP7 files"),
        ("periods", "list the periods (one file each) of every rule, tab separated"),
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
            cmd.add_argument(
                "--years",
                nargs=2,
                type=int,
                metavar=("FIRST", "LAST"),
                help="only these years of the run (inside input.years); still split by "
                "output.years_per_file",
            )
            cmd.add_argument(
                "--threads",
                type=int,
                help=f"Dask threads, which bound the memory (default {DEFAULT_THREADS}; "
                "the DASK_NUM_WORKERS environment variable is used when this is not given)",
            )
    args = parser.parse_args(argv)

    run_file = Path(args.run_file).resolve()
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

    if args.command == "periods":
        from toypycmor.cmorize import file_periods

        try:
            chosen = file_periods(config)
            if not chosen:
                raise RuleError(
                    f"run file {run_file}",
                    ["input.years: unknown; set it or model.finished_config"],
                )
        except RuleError as err:
            print(err, file=sys.stderr)
            return 1
        for rule in rules:
            for first, last in chosen:
                print(f"{rule.name}\t{first}\t{last}")
        return 0

    years = (args.years[0], args.years[1]) if getattr(args, "years", None) else None
    if args.command == "cmorize":
        from toypycmor.cmorize import file_periods

        try:
            file_periods(config, years)
        except RuleError as err:
            print(err, file=sys.stderr)
            return 1
        if args.threads is not None and args.threads < 1:
            print("--threads must be a positive integer", file=sys.stderr)
            return 1
    threads = _limit_threads(args.threads) if args.command == "cmorize" else nullcontext()
    with threads:
        return _run_rules(args, config, rules, years)


def _run_rules(
    args: argparse.Namespace,
    config: RunConfig,
    rules: list[Rule],
    years: tuple[int, int] | None,
) -> int:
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
            files = cmorize(
                rule, config, version=args.version, overwrite=args.overwrite, years=years
            )
        except Exception as err:  # report the rule and go on with the next
            notes = "".join(f"\n{n}" for n in getattr(err, "__notes__", ()))
            print(f"{rule.name}: FAILED\n{err}{notes}\n", file=sys.stderr)
            failed += 1
        else:
            for written in files:
                print(f"{rule.name}: {written.path}")
                if written.values is not None:
                    print(f"  {written.values}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
