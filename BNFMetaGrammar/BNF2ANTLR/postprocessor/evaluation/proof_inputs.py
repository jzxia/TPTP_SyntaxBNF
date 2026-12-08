#!/usr/bin/env python3
"""Export local EPFL comparisons for the experimental rewrites."""

import argparse
from functools import lru_cache
from itertools import product
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import factor


TFF = frozenset({
    "tff_unit_formula", "txf_definition", "txf_sequent", "tff_logic_suffix",
    "tff_infix_suffix", "tff_formula_head", "tff_atomic_suffix", "tff_tuple_suffix",
})
SCOPE = {
    "thf_logic_formula": frozenset({
        "thf_unit_formula", "thf_binary_type", "thf_unitary_type", "thf_unitary_formula",
        "thf_definition", "thf_sequent", "thf_atomic_formula", "thf_non_tuple_atomic_formula",
        "thf_logic_suffix", "thf_type_suffix", "thf_term_suffix",
    }),
    "thf_atomic_formula": frozenset({"thf_non_tuple_atomic_formula"}),
    "tff_logic_formula": TFF,
    "tff_term": TFF,
}


def patterns(rule, grammar, scope):
    """Distribute finite choices, including optionals, over concatenation.

    A repetition remains a single atom with a normalized body. Calls outside
    the comparison are arbitrary shared symbols. This check covers the
    acyclic helper expansions of these formula rewrites.
    """
    @lru_cache(maxsize=None)
    def expand_call(name):
        return expand(grammar[name])

    def expand_atom(atom):
        if isinstance(atom, factor.Group):
            body = expand(atom.alternatives)
            if atom.quantifier == "?":
                return body | {()}
            if not atom.quantifier:
                return body
            group = factor.Group(tuple(sorted(body, key=repr)), atom.quantifier)
            return {(group,)}
        if atom in scope:
            return expand_call(atom)
        return {(atom,)}

    def expand(alternatives):
        return {
            sum(parts, ())
            for branch in alternatives
            for parts in product(*(expand_atom(atom) for atom in branch))
        }

    return expand_call(rule)


def export(baseline, candidate, directory):
    with tempfile.TemporaryDirectory(prefix="tptp-proof-inputs-") as work:
        reader = factor.grammar_reader(factor.ANTLR_JAR, Path(work))
        before, after = [
            {name: rule.alternatives for name, rule in factor.read_rules(reader, grammar).items()}
            for grammar in (baseline, candidate)
        ]

    directory.mkdir(parents=True, exist_ok=True)
    for rule, branches in before.items():
        if after[rule] == branches:
            continue
        comparison_before = before
        if rule == "tff_term":
            # Inline the top-level call only. Parenthesized recursive calls to
            # tff_logic_formula are shared, opaque symbols in both grammars.
            if branches[0] != ("tff_logic_formula",):
                raise ValueError("Expected tff_term to start with tff_logic_formula")
            comparison_before = before | {rule: before["tff_logic_formula"] + branches[1:]}
        rewrite = factor.Rewrite(after[rule], SCOPE.get(rule, frozenset()), "evaluation",
                                 preserve_self_reference=rule not in SCOPE)
        rule_names, terminal_names = {}, {}
        old_cfg, old_symbols = factor.proof_grammar(
            rule, comparison_before, rewrite, rule_names, terminal_names)
        new_cfg, new_symbols = factor.proof_grammar(
            rule, after, rewrite, rule_names, terminal_names)
        if old_symbols != new_symbols:
            raise ValueError(f"The local proof alphabets differ in {rule}")
        (directory / f"{rule}.before.gram").write_text(old_cfg)
        (directory / f"{rule}.after.gram").write_text(new_cfg)
        if rule in SCOPE:
            old_patterns = patterns(rule, comparison_before, SCOPE[rule])
            new_patterns = patterns(rule, after, SCOPE[rule])
            if old_patterns != new_patterns:
                raise ValueError(f"The expanded patterns differ in {rule}")
            print(f"{rule}: {len(old_patterns)} identical patterns")
        else:
            print(rule)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    export(args.baseline, args.candidate, args.directory)
