#!/usr/bin/env python3
"""Generate experimental parser variants from the evaluated TPTP_optimized.g4."""

import argparse
import hashlib
from pathlib import Path
import re
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import factor


BASELINE_SHA256 = "5a1405c1d2d5848ae6b769e1209e37eb5c29d27c99c981c46acf931468dfac4a"

THF = """thf_logic_formula
    : thf_quantified_formula (thf_logic_suffix | thf_type_suffix)?
    | thf_non_tuple_atomic_formula (thf_term_suffix | identical thf_logic_formula)?
    | thf_tuple (thf_term_suffix | identical thf_logic_formula | gentzen_arrow thf_tuple)?
    | (variable | '(' thf_logic_formula ')') thf_term_suffix?
    | thf_prefix_unary thf_logic_suffix?
    ;

thf_logic_suffix
    : nonassoc_connective thf_unit_formula
    | (Vline thf_unit_formula)+
    | ('&' thf_unit_formula)+
    | ('@' thf_unit_formula)+
    ;

thf_type_suffix
    : Arrow (thf_unitary_type | thf_mapping_type)
    | (Star thf_unitary_type)+
    | (Plus thf_unitary_type)+
    ;

thf_term_suffix
    : (infix_inequality | defined_infix_pred) thf_unitary_term thf_logic_suffix?
    | thf_logic_suffix
    | thf_type_suffix
    ;"""

TFF = """tff_logic_formula
    : tff_formula_head tff_logic_suffix?
    | tff_atomic_formula tff_atomic_suffix?
    | defined_term tff_infix_suffix tff_logic_suffix?
    | txf_tuple tff_tuple_suffix
    ;

tff_logic_suffix
    : nonassoc_connective tff_unit_formula
    | (Vline tff_unit_formula)+
    | ('&' tff_unit_formula)+
    ;

tff_infix_suffix
    : (infix_inequality | defined_infix_pred) tff_unitary_term
    ;

tff_formula_head
    : tff_quantified_formula
    | (variable | '(' tff_logic_formula ')') tff_infix_suffix?
    | tff_prefix_unary
    ;

tff_atomic_suffix
    : tff_infix_suffix tff_logic_suffix?
    | tff_logic_suffix
    | identical tff_term
    ;

tff_tuple_suffix
    : tff_infix_suffix tff_logic_suffix?
    | gentzen_arrow txf_tuple
    ;"""

TFF_TERM = """tff_term
    : tff_formula_head tff_logic_suffix?
    | tff_atomic_formula tff_atomic_suffix?
    | defined_term (tff_infix_suffix tff_logic_suffix?)?
    | txf_tuple tff_tuple_suffix?
    ;"""


def list_rewrites(source):
    # Each A (',' R)? becomes A (',' A)*. The comma guarantees progress.
    pattern = r"^(\w+)\n    : (\w+) \(',' \1\)\?\n    ;"
    return {match[1]: f"{match[1]}\n    : {match[2]} (',' {match[2]})*\n    ;"
            for match in re.finditer(pattern, source, re.MULTILINE)}


def build(baseline, destination, opts):
    original = baseline.read_bytes()
    if hashlib.sha256(original).hexdigest() != BASELINE_SHA256:
        raise ValueError("Expected the 79-edit grammar in evaluation/reference/TPTP_optimized.g4")
    if destination.name != baseline.name or destination.resolve() == baseline.resolve():
        raise ValueError("Use the same grammar filename in a separate directory")
    changes = list_rewrites(original.decode("utf-8")) if "lists" in opts else {}
    with tempfile.TemporaryDirectory(prefix="tptp-proposals-") as directory:
        work = Path(directory)
        before, after = (work / label / baseline.name for label in ("before", "after"))
        for item in (before, after):
            item.parent.mkdir()
        before.write_bytes(original)
        reader = factor.grammar_reader(factor.ANTLR_JAR, work)
        rules = factor.read_rules(reader, before)
        if "thf" in opts:
            non_tuple = tuple(branch for branch in rules["thf_atomic_formula"].alternatives
                              if branch != ("thf_tuple",))
            changes["thf_logic_formula"] = THF
            changes["thf_atomic_formula"] = (
                factor.render_rule("thf_atomic_formula", (("thf_non_tuple_atomic_formula",), ("thf_tuple",)))
                + "\n\n" + factor.render_rule("thf_non_tuple_atomic_formula", non_tuple)
            )
        if "tff" in opts:
            changes.update(tff_logic_formula=TFF, tff_term=TFF_TERM)
        encoded = original.decode("utf-8").encode("utf-16-le")
        for name, rule in reversed(tuple(rules.items())):
            if name in changes:
                encoded = (encoded[:2 * rule.start] + changes[name].encode("utf-16-le")
                           + encoded[2 * rule.end:])
        candidate = encoded.decode("utf-16-le").encode("utf-8")
        after.write_bytes(candidate)
        if factor.lexer_artifacts(factor.ANTLR_JAR, before) != factor.lexer_artifacts(factor.ANTLR_JAR, after):
            raise ValueError("The proposed rewrite changed the generated lexer or token vocabulary")
    factor.publish([(destination, candidate)])
    print(f"Wrote {destination}; replaced {', '.join(changes)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("optimizations", nargs="+", choices=("lists", "thf", "tff"))
    args = parser.parse_args()
    build(args.baseline, args.output, set(args.optimizations))
