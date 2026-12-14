"""Step order: the declarations must be complete enough that order can't change the result silently.

``validate`` accepts every list in which each step's ``requires`` hold. If a step needs something
it doesn't declare, some accepted orders run to the end and write a different file. So: for each
example rule, run a seeded sample of the orders ``validate`` accepts on the same input. Each one
must either stop with a ``RunError`` or give exactly the file the written order gives. A failure
here means a step's declarations are missing something; fix the declarations, not this test.
"""

import random

import pytest
from conftest import EXAMPLES, FRAGMENTS, IDENTITY, MODEL
from test_steps import CASES, inputs

from toypycmor.checks import CHECKS
from toypycmor.pipeline import BoundStep, Pipeline, validate
from toypycmor.rules import Rule, StepCall, load_rule
from toypycmor.run import RunError, run

SAMPLE = 40


def accepted_orders(p: Pipeline) -> list[tuple[BoundStep, ...]]:
    """Every order of ``p``'s steps that ``validate`` would accept."""
    target = {n for n, c in CHECKS.items() if c.scope == "output"} - p.not_applicable
    found: list[tuple[BoundStep, ...]] = []

    def walk(rest: tuple[BoundStep, ...], holds: frozenset, broken: frozenset, done: tuple) -> None:
        if not rest:
            if not broken & target:
                found.append(done)
            return
        for i, s in enumerate(rest):
            if s.step.requires <= holds:
                walk(
                    rest[:i] + rest[i + 1 :],
                    (holds - s.step.invalidates) | s.step.provides,
                    (broken | s.step.invalidates) - s.step.provides,
                    (*done, s),
                )

    walk(p.steps, frozenset(p.assumed | p.not_applicable), frozenset(), ())
    return found


def in_order(rule: Rule, order: tuple[BoundStep, ...]) -> list[StepCall]:
    """The rule's own step calls in ``order``, numbered again from 1."""
    by_position = {c.position: c for c in rule.steps}
    return [
        StepCall(by_position[s.position].name, by_position[s.position].params, i)
        for i, s in enumerate(order, start=1)
    ]


@pytest.mark.usefixtures("awiesm3_steps")
@pytest.mark.parametrize("name", CASES)
def test_no_accepted_order_changes_the_result_silently(name, make_xios):
    rule = load_rule(EXAMPLES / "rules" / f"{name}.toml", FRAGMENTS)
    contract = rule.contract(IDENTITY, MODEL)
    written = validate(contract, rule.steps)
    raw = inputs(name, make_xios)
    expected = run(written, raw).dataset.load()

    orders = accepted_orders(written)
    assert written.steps in orders
    silent = []
    for order in random.Random(name).sample(orders, min(SAMPLE, len(orders))):
        try:
            got = run(validate(contract, in_order(rule, order)), raw).dataset.load()
        except RunError:
            continue  # loud: diagnose names the step and suggests a move
        if not got.identical(expected):
            silent.append(" -> ".join(s.step.name for s in order))
    assert not silent, f"{len(silent)} accepted orders write a different file, e.g. {silent[0]}"


@pytest.mark.usefixtures("awiesm3_steps")
@pytest.mark.parametrize("name", CASES)
def test_the_examples_get_no_order_advice(name):
    rule = load_rule(EXAMPLES / "rules" / f"{name}.toml", FRAGMENTS)
    assert validate(rule.contract(IDENTITY, MODEL), rule.steps).advice == ()
