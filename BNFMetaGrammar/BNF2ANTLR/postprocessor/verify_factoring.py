#!/usr/bin/env python3
"""Replay EPFL equivalence proofs for a pair of ANTLR grammars."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile

if __package__:
    from . import factor
else:
    import factor


def replay(grammar: dict[str, tuple], log: Path, verifier: factor.Verifier):
    symbols = {atom
               for alternatives in grammar.values()
               for branch in alternatives
               for atom in factor.references(branch)}
    count = 0
    with log.open(encoding='utf-8') as stream:
        header = json.loads(stream.readline())
        if header not in ({'version': 1}, {'version': 2}):
            raise ValueError('Unsupported proof log version')
        for count, line in enumerate(stream, 1):
            try:
                entry = json.loads(line)
                name: str = entry['rule']
                dependencies: list[str] = entry['dependencies']
                recursive: bool = entry['recursive']
                if (name not in grammar or not isinstance(dependencies, list)
                        or any(dep not in grammar or dep == name for dep in dependencies)
                        or type(recursive) is not bool or recursive and dependencies):
                    raise ValueError('Invalid rule or dependencies')
                alternatives = factor.decode_alternatives(entry['alternatives'])
                if alternatives == grammar[name]:
                    raise ValueError('The edit does not change its rule')
                if any(atom not in symbols for branch in alternatives
                       for atom in factor.references(branch)):
                    raise ValueError('The edit uses symbols absent from the baseline grammar')
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f'Malformed proof log at edit {count}: {error}') from error

            rewrite = factor.Rewrite(alternatives, frozenset(dependencies), 'replay', recursive)
            updated = grammar | {name: alternatives}
            verdict = verifier.check(name, grammar, updated, rewrite)
            print(f'{count}. {name} [{verdict}]', flush=True)
            if verdict != 'equivalent':
                raise RuntimeError(f'EPFL did not prove edit {count} of {name} ({verdict})')
            grammar = updated
    if header['version'] == 2:
        grammar = factor.reachable_parser_rules(grammar)
    return grammar, count


def verify(baseline_p: Path, factored_p: Path, log_p: Path,
           antlr_jar: Path, verifier_jar: Path, timeout: int):
    if baseline_p.name != factored_p.name or baseline_p.suffix != '.g4':
        raise ValueError('Expected the same .g4 filename for the baseline and factored grammar')
    with tempfile.TemporaryDirectory(prefix='verify-antlr-factoring-') as tmpdir:
        tmp = Path(tmpdir)
        tmp_baseline: Path = tmp / 'baseline' / baseline_p.name
        tmp_factored: Path = tmp / 'candidate' / factored_p.name
        for path, original in ((tmp_baseline, baseline_p), (tmp_factored, factored_p)):
            path.parent.mkdir()
            path.write_bytes(original.read_bytes())
        reader = factor.grammar_reader(antlr_jar, tmp)
        baseline_grammar: dict[str, tuple] = {
            name: rule.alternatives
            for name, rule in factor.read_rules(reader, tmp_baseline).items()
        }
        verifier = factor.Verifier.from_jar(verifier_jar, tmp, timeout)
        expected_grammar, count = replay(baseline_grammar, log_p, verifier)
        baseline_artifacts = factor.lexer_artifacts(antlr_jar, tmp_baseline)
        factor.check_output(antlr_jar, tmp_factored, reader, expected_grammar, baseline_artifacts,
                            factor.read_lexer_details(reader, tmp_baseline).signature)
    return count, len(verifier.proofs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('factored', type=Path)
    parser.add_argument('proof_log', type=Path)
    parser.add_argument('--verifier-jar', type=Path,
                        help=f'EPFL verifier JAR (default: ${factor.VERIFIER_JAR_ENV})')
    parser.add_argument('--antlr-jar', type=Path, default=factor.ANTLR_JAR)
    parser.add_argument('--proof-timeout', type=int, default=30, metavar='SECONDS')
    args = parser.parse_args()
    if args.proof_timeout < 1:
        parser.error('--proof-timeout must be positive')
    try:
        count, comparisons = verify(args.baseline, args.factored, args.proof_log,
                                    args.antlr_jar.resolve(),
                                    factor.resolve_verifier_jar(args.verifier_jar), args.proof_timeout)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f'Verification failed: {error}\n')
    print(f'Verified {count} edits with EPFL ({comparisons} distinct comparisons). '
          'The output grammar matches the replay and ANTLR tokenization is equivalent.')


if __name__ == '__main__':
    main()
