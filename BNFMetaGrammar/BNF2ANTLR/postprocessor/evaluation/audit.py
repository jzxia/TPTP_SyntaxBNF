#!/usr/bin/env python3
"""Recover full proposal bodies from a factoring run's stderr and accepted proof log."""

import argparse
import json
from pathlib import Path
import re
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import factor


def implicit_literals(tokens):
    entries = [line.rpartition("=") for line in tokens.decode("utf-8").splitlines()]
    implicit_ids = {number for name, delimiter, number in entries
                    if delimiter and name.startswith("T__") and name[3:].isdigit()}
    return {name for name, delimiter, number in entries
            if delimiter and name.startswith("'") and number in implicit_ids}


def audit(baseline, attempts, accepted_log):
    recorded = accepted_log.read_bytes()
    header = json.loads(recorded.splitlines()[0])
    options = ({key: header[key] for key in ("inline_aliases", "preserve_semantic_rules", "alias_callers")}
               if header["version"] == 3 else {})
    original = baseline.read_bytes()
    with tempfile.TemporaryDirectory(prefix="factoring-audit-") as directory:
        work = Path(directory)
        source = work / baseline.name
        source.write_bytes(original)
        reader = factor.grammar_reader(factor.ANTLR_JAR, work)
        grammar = {name: rule.alternatives
                   for name, rule in factor.read_rules(reader, source).items()}
        _, tokens = factor.lexer_artifacts(factor.ANTLR_JAR, source)
    implicit = implicit_literals(tokens)
    _, opaque_rules = factor.semantic_contexts(original, grammar, options.get("preserve_semantic_rules"))
    rejected, accepted = [], []
    for line in attempts.read_text().splitlines():
        if line.endswith(": skipped rule containing a comment"):
            continue
        match = re.fullmatch(r"(\w+): (.+?) \[(.+)\]", line)
        if match is None:
            raise ValueError(f"Unexpected attempt record: {line}")
        name, description, verdict = match.groups()
        proposal, = (p for p in factor.candidates(name, grammar, opaque_rules=opaque_rules)
                     if p.description == description)
        updated = grammar | {name: proposal.alternatives}
        if verdict == "equivalent":
            grammar = updated
            accepted.append((name, proposal))
            continue
        record = {
            "rule": name,
            "proposal": description,
            "verdict": verdict,
            "before": factor.render_rule(name, grammar[name]),
            "after": factor.render_rule(name, updated[name]),
            "dependencies": {dep: factor.render_rule(dep, grammar[dep])
                             for dep in sorted(proposal.dependencies)},
        }
        if verdict == "implicit token order would change":
            old_order = {token: i for i, token in enumerate(factor.literal_order(grammar, implicit))}
            new_order = {token: i for i, token in enumerate(factor.literal_order(updated, implicit))}
            record["implicit_order"] = {
                "before": [token for token, i in old_order.items() if i != new_order.get(token)],
                "after": [token for token, i in new_order.items() if i != old_order.get(token)],
            }
        else:
            rule_names, token_names = {}, {}
            before, _ = factor.proof_grammar(name, grammar, proposal, rule_names, token_names)
            after, _ = factor.proof_grammar(name, updated, proposal, rule_names, token_names)
            record["epfl"] = {
                "before": before,
                "after": after,
                "symbols": {f"rule_{i}": rule for rule, i in rule_names.items()} |
                           {f"atom_{i}": atom for atom, i in token_names.items()},
            }
        rejected.append(record)
    prune_unreachable = header == {"version": 2} and factor.ENTRY_RULE in grammar
    if factor.proof_log(accepted, prune_unreachable=prune_unreachable, **options) != recorded:
        raise ValueError("Accepted attempts did not reproduce the proof log")
    return rejected


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("attempts", type=Path, help="stderr captured from factor.py")
    parser.add_argument("accepted_log", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.baseline, args.attempts, args.accepted_log), indent=2))
