#!/usr/bin/env python3
"""Optimize an action-free combined ANTLR grammar and verify the rewrites."""

import argparse
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass
from itertools import groupby
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
ANTLR_JAR = REPO / 'ANTLRParsers/antlr-4.13.2-complete.jar'
VERIFIER_JAR_ENV = 'BNF2ANTLR_EPFL_JAR'
DEFAULT_PROOF_TIMEOUT = 8
ENTRY_RULE = 'tptp_file'
SEMANTIC_RESTRICTION = re.compile(
    rb'^[ \t]*//[ \t]*(?:line [0-9]+:[ \t]*)?<[A-Za-z0-9_]+>[ \t]*:==[^\r\n]*', re.M)
BNF_RULE_NAME = re.compile(rb'<([A-Za-z0-9_]+)>')


MAX_DEPTH = 7
MAX_ALTERNATIVES = 48
MAX_CANDIDATES = 8
MAX_SCAN_REWRITES_PER_RULE = 3


@dataclass(frozen=True)
class Group:
    alternatives: tuple
    quantifier: str = ''


@dataclass(frozen=True)
class Rule:
    alternatives: tuple
    start: int
    end: int
    has_comment: bool


@dataclass(frozen=True)
class LexerDetails:
    signature: tuple[bytes, ...]
    first_rule_start: int
    implicit_rules: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Rewrite:
    alternatives: tuple
    dependencies: frozenset
    description: str
    preserve_self_reference: bool = False


def run(command, *, cwd=None):
    result = subprocess.run(command, cwd=cwd, capture_output=True, timeout=60)
    if result.returncode:
        diagnostic = (result.stderr or result.stdout).decode('utf-8', errors='replace').strip()
        invocation = ' '.join(command[:2])
        raise RuntimeError(f'{invocation} exited with status {result.returncode}\n{diagnostic}')
    return result.stdout


def decode_alternatives(raw):
    if not isinstance(raw, list) or not raw or any(not isinstance(branch, list) for branch in raw):
        raise ValueError('Expected a nonempty list of alternatives')

    def decode_atom(atom):
        if isinstance(atom, str):
            return atom
        if isinstance(atom, list) and len(atom) == 2 and atom[1] in ('', '?', '*', '+'):
            return Group(decode_alternatives(atom[0]), atom[1])
        raise ValueError('Expected a symbol or an EBNF group')

    return tuple(tuple(decode_atom(atom) for atom in branch) for branch in raw)


def read_rules(reader, path):
    rules = {}
    for line in run([*reader, str(path)]).decode('utf-8').splitlines():
        name, start, end, has_comment, data = line.split('\t', 4)
        rules[name] = Rule(decode_alternatives(json.loads(data)), int(start), int(end),
                           has_comment == 'true')
    return rules


def grammar_reader(jar, work):
    run(['javac', '-J-XX:-UsePerfData', '-cp', str(jar), '-d', str(work),
         str(HERE / 'ReadGrammar.java')])
    return ['java', '-XX:-UsePerfData', '-Dfile.encoding=UTF-8',
            '-cp', f'{work}{os.pathsep}{jar}', 'ReadGrammar']


def lexer_artifacts(jar, path):
    run(['java', '-XX:-UsePerfData', '-jar', str(jar), '-Dlanguage=JavaScript',
         '-no-listener', '-o', 'generated', path.name], cwd=path.parent)
    generated = path.parent / 'generated'
    return ((generated / (path.stem + 'Lexer.js')).read_bytes(),
            (generated / (path.stem + '.tokens')).read_bytes())


def read_lexer_details(reader, path):
    vocabulary = path.parent / 'generated' / f'{path.stem}.tokens'
    *signature, metadata = run([*reader, str(path), str(vocabulary)]).splitlines()
    first_rule_start, rules = json.loads(metadata)
    return LexerDetails(tuple(signature), first_rule_start,
                        tuple((name, literal) for name, literal in rules))


def check_output(jar, path, reader, expected, baseline_artifacts, baseline_signature):
    observed = {name: rule.alternatives for name, rule in read_rules(reader, path).items()}
    if observed != expected:
        raise RuntimeError('The output grammar does not match the verified rule structure')
    if (lexer_artifacts(jar, path) != baseline_artifacts
            and read_lexer_details(reader, path).signature != baseline_signature):
        raise RuntimeError('ANTLR lexer rules, token aliases or literal precedence changed')


def render_sequence(sequence, atom_text=str, empty=''):
    if not sequence:
        return empty
    result = []
    for atom in sequence:
        if isinstance(atom, Group):
            body = ' | '.join(render_sequence(branch, atom_text, empty)
                              for branch in atom.alternatives)
            result.append('(' + body + ')' + atom.quantifier)
        else:
            result.append(atom_text(atom))
    return ' '.join(result)


def render_rule(name, alternatives):
    lines = [name]
    for separator, branch in zip((':',) + ('|',) * (len(alternatives) - 1), alternatives):
        suffix = ' ' + render_sequence(branch) if branch else ''
        lines.append(f'    {separator}{suffix}')
    return '\n'.join([*lines, '    ;'])


def distinct(items):
    return tuple(dict.fromkeys(items))


def factor_prefixes(alternatives, *, preserve_order=False):
    """Factor exact common prefixes, keeping an empty suffix as an optional group."""
    sequences = [tuple(
        Group(factor_prefixes(atom.alternatives, preserve_order=preserve_order), atom.quantifier)
        if isinstance(atom, Group) else atom for atom in sequence
    ) for sequence in alternatives]
    if preserve_order:
        groups = groupby(sequences, key=lambda sequence: sequence[:1])
    else:
        by_prefix = {}
        for sequence in sequences:
            by_prefix.setdefault(sequence[:1], []).append(sequence)
        groups = by_prefix.items()

    result = []
    for key, group in groups:
        sequences = tuple(group)
        if not key or len(sequences) == 1:
            result.extend(sequences)
            continue
        prefix = key
        shortest = min(map(len, sequences))
        while len(prefix) < shortest:
            following = len(prefix) + 1
            candidate = sequences[0][:following]
            if any(sequence[:following] != candidate for sequence in sequences[1:]):
                break
            prefix = candidate
        tails = distinct(sequence[len(prefix):] for sequence in sequences)
        if preserve_order and () in tails[:-1]:
            # A greedy optional group would try the nonempty suffix first.
            endings = factor_prefixes(tails, preserve_order=True)
            result.append(prefix + (Group(endings),))
            continue
        nonempty = factor_prefixes(tuple(tail for tail in tails if tail), preserve_order=preserve_order)
        if nonempty:
            result.append(prefix + (Group(nonempty, '?' if () in tails else ''),))
        else:
            result.append(prefix)
    return tuple(result)


def nullable_rules(grammar):
    def atom_is_nullable(atom, nullable):
        if isinstance(atom, Group):
            return atom.quantifier in ('?', '*') or any(
                all(atom_is_nullable(child, nullable) for child in branch)
                for branch in atom.alternatives
            )
        return atom in nullable

    nullable = set()
    while True:
        updated = {
            name for name, alternatives in grammar.items()
            if any(all(atom_is_nullable(atom, nullable) for atom in branch)
                   for branch in alternatives)
        }
        if updated == nullable:
            return nullable, atom_is_nullable
        nullable = updated


def list_as_loop(name, alternatives, nullable, atom_is_nullable):
    """Recognize a left-recursive list with one or two required elements."""
    if len(alternatives) != 2:
        return None
    for recursive, base in (alternatives, alternatives[::-1]):
        if not base or len(recursive) < 2 or recursive[0] != name:
            continue
        tail = recursive[1:]
        if (all(atom_is_nullable(atom, nullable) for atom in tail)
                or name in references(tail) or name in references(base)):
            continue
        stem = base[:-len(tail)]
        if stem and base[-len(tail):] == tail:
            return (stem + (Group((tail,), '+'),),)
        if tail[-len(base):] == base:
            return (base + (Group((tail,), '*'),),)
    return None


def right_list_as_loop(name, alternatives, nullable, atom_is_nullable):
    """Recognize a right-recursive list, including an already factored ending."""
    if len(alternatives) == 1 and alternatives[0]:
        ending = alternatives[0][-1]
        if isinstance(ending, Group) and ending.quantifier in ('', '?'):
            endings = ending.alternatives + ((),) if ending.quantifier == '?' else ending.alternatives
            alternatives = tuple(alternatives[0][:-1] + branch for branch in endings)
    if len(alternatives) != 2:
        return None

    for recursive, base in (alternatives, alternatives[::-1]):
        if not base or len(recursive) < 2 or recursive[-1] != name:
            continue
        prefix = recursive[:-1]
        if name in references(prefix) or name in references(base):
            continue
        if prefix[:len(base)] == base:
            item, quantifier = base, '*'
        else:
            item = base[len(prefix):]
            if not item or base[:len(prefix)] != prefix or prefix[:len(item)] != item:
                continue
            quantifier = '+'
        tail = prefix[len(item):] + item
        if not all(atom_is_nullable(atom, nullable) for atom in tail):
            return (item + (Group((tail,), quantifier),),)
    return None


def references(sequence):
    for atom in sequence:
        if isinstance(atom, Group):
            for branch in atom.alternatives:
                yield from references(branch)
        else:
            yield atom


def reachable_parser_rules(grammar, roots=None):
    if roots is None:
        if ENTRY_RULE not in grammar:
            return grammar
        roots = (ENTRY_RULE,)
    reachable = set()
    pending = list(roots)
    while pending:
        name = pending.pop()
        if name in reachable:
            continue
        reachable.add(name)
        for branch in grammar[name]:
            pending.extend(atom for atom in references(branch) if atom in grammar)
    return {name: body for name, body in grammar.items() if name in reachable}


def head_references(alternatives, grammar):
    for sequence in alternatives:
        if not sequence:
            continue
        atom = sequence[0]
        if isinstance(atom, Group):
            if not atom.quantifier:
                yield from head_references(atom.alternatives, grammar)
        elif atom in grammar:
            yield atom


def recursive_prefixes(owner, grammar):
    """Find prefixes that can lead back to the same decision at a deeper level."""
    callers = {name: set() for name in grammar}
    for name, alternatives in grammar.items():
        for branch in alternatives:
            for atom in references(branch):
                if atom in grammar:
                    callers[atom].add(name)
    pending = [owner]
    seen = set(pending)
    while pending:
        parent = pending.pop()
        added = callers[parent] - seen
        seen.update(added)
        pending.extend(added)
    return seen


def semantic_contexts(source, grammar, preserve):
    """Identify semantic rules and their immediate parse-tree parents."""
    if not preserve:
        return set(), set()
    names = {name.decode('ascii') for line in SEMANTIC_RESTRICTION.findall(source)
             for name in BNF_RULE_NAME.findall(line)}
    # The converter lowercases BNF rule names in parser productions.
    semantic_rules = (names | {name.lower() for name in names}) & grammar.keys()
    callers = {name for name, body in grammar.items() if any(
        symbol in semantic_rules for branch in body for symbol in references(branch)
    )} if semantic_rules else set()
    return semantic_rules, semantic_rules | callers


def single_symbol(alternatives):
    while len(alternatives) == 1 and len(alternatives[0]) == 1:
        atom, = alternatives[0]
        if isinstance(atom, str):
            return atom
        if atom.quantifier:
            break
        alternatives = atom.alternatives
    return None


def inline_parser_aliases(grammar, *, opaque_rules, immutable_rules, alias_callers):
    entry = ENTRY_RULE if ENTRY_RULE in grammar else next(iter(grammar), None)
    aliases = {name: target for name, body in grammar.items()
               if name != entry and name not in opaque_rules
               and (target := single_symbol(body)) is not None}
    resolved = {}

    def inline(atom):
        if isinstance(atom, Group):
            return Group(inline_body(atom.alternatives), atom.quantifier)
        target = atom
        path = set()
        while target in aliases and target not in resolved:
            if target in path:
                raise ValueError(f'Cyclic parser alias: {target}')
            path.add(target)
            target = aliases[target]
        target = resolved.get(target, target)
        for name in path:
            resolved[name] = target
        return target

    def inline_body(alternatives):
        return tuple(tuple(inline(atom) for atom in branch) for branch in alternatives)

    updated = {name: inline_body(body) if name not in immutable_rules
               and (alias_callers is None or name in alias_callers) else body
               for name, body in grammar.items()}
    return updated, set(resolved)


def finish_rewrites(grammar, *, inline_aliases, semantic_rules, opaque_rules,
                    commented_rules, alias_callers):
    roots = semantic_rules | {ENTRY_RULE} if ENTRY_RULE in grammar else None
    inlined = set()
    if inline_aliases:
        before_inlining = reachable_parser_rules(grammar, roots)
        # Keep a semantic node's own context and its immediate parent context.
        grammar, inlined = inline_parser_aliases(
            grammar, opaque_rules=opaque_rules, alias_callers=alias_callers,
            immutable_rules=semantic_rules | commented_rules,
        )
        # A rule already unreachable before inlining was removed by pruning.
        inlined &= before_inlining.keys()
    if roots is None:
        # Without the TPTP entry point, retain all rules except aliases that
        # have been replaced and are no longer called by any retained rule.
        roots = grammar.keys() - inlined
    return grammar, reachable_parser_rules(grammar, roots), inlined


def left_corner_distances(alternatives, grammar, excluded, opaque_rules):
    queue = deque((ref, 0) for ref in head_references(alternatives, grammar))
    distances = {}
    while queue:
        ref, depth = queue.popleft()
        if ref in distances or ref in excluded or depth > MAX_DEPTH:
            continue
        distances[ref] = depth
        if ref not in opaque_rules:
            queue.extend((child, depth + 1) for child in head_references(grammar[ref], grammar))
    return distances


def fold_alternatives(alternatives, prefix, grammar, *, preserve_order=False):
    """Use a named rule when all its alternatives occur as complete branches."""
    branches = grammar[prefix]
    if (len(branches) < 2 or () in branches or len(set(branches)) != len(branches)
            or not set(branches).issubset(alternatives)):
        return alternatives
    output = list(alternatives)
    first = min(output.index(branch) for branch in branches)
    if preserve_order and alternatives[first:first + len(branches)] != branches:
        return alternatives
    output = [branch for branch in output if branch not in branches]
    output.insert(first, (prefix,))
    return tuple(output)


class ExpansionLimit(ValueError):
    pass


def reveal_prefix(owner, alternatives, prefix, grammar, nullable, atom_is_nullable, opaque_rules):
    dependencies = set()
    expanded = []

    def expand(sequence, depth, visiting):
        if len(expanded) >= MAX_ALTERNATIVES:
            raise ExpansionLimit()
        if not sequence or sequence[0] == prefix:
            expanded.append(sequence)
            return
        atom, *rest = sequence
        suffix = tuple(rest)
        if isinstance(atom, Group):
            if atom.quantifier or prefix not in left_corner_distances(
                    atom.alternatives, grammar, visiting, opaque_rules):
                expanded.append(sequence)
                return
            branches = atom.alternatives
        elif atom in grammar and atom not in opaque_rules and prefix in left_corner_distances(
                grammar[atom], grammar, visiting | {atom}, opaque_rules):
            if atom in visiting:
                raise ExpansionLimit()
            dependencies.add(atom)
            branches = list_as_loop(atom, grammar[atom], nullable, atom_is_nullable)
            if branches is None:
                branches = grammar[atom]
                if any(branch and branch[0] == atom for branch in branches):
                    raise ExpansionLimit()
            visiting = visiting | {atom}
        else:
            expanded.append(sequence)
            return

        if depth >= MAX_DEPTH:
            raise ExpansionLimit()
        for branch in branches:
            expand(branch + suffix, depth + 1, visiting)

    folded = (alternatives if prefix in opaque_rules else
              fold_alternatives(alternatives, prefix, grammar, preserve_order=bool(opaque_rules)))
    if folded != alternatives:
        dependencies.add(prefix)
    try:
        for sequence in folded:
            expand(sequence, 0, {owner})
    except ExpansionLimit:
        return None
    if opaque_rules:
        result = []
        factored_any = False
        for matches, group in groupby(expanded, key=lambda branch: branch[:1] == (prefix,)):
            branches = tuple(group)
            if matches and len(branches) > 1:
                branches = factor_prefixes(branches, preserve_order=True)
                factored_any = True
            result.extend(branches)
        if factored_any:
            return Rewrite(tuple(result), frozenset(dependencies), f'factor shared {prefix}')
        return None

    if sum(bool(branch) and branch[0] == prefix for branch in expanded) < 2:
        return None
    # Limit this rewrite to the chosen prefix. Other branches retain their order.
    matching = tuple(branch for branch in expanded if branch and branch[0] == prefix)
    factored = factor_prefixes(matching)
    result = []
    for sequence in expanded:
        if sequence and sequence[0] == prefix:
            if factored:
                result.extend(factored)
                factored = ()
        else:
            result.append(sequence)
    return Rewrite(tuple(result), frozenset(dependencies), f'factor shared {prefix}')


def candidates(name, grammar, preferred=None, *, opaque_rules=frozenset()):
    alternatives = grammar[name]
    preserve_order = bool(opaque_rules)
    nullable, atom_is_nullable = nullable_rules(grammar)
    loop = list_as_loop(name, alternatives, nullable, atom_is_nullable)
    if loop is not None:
        yield Rewrite(loop, frozenset(), 'factor homogeneous left-recursive list', True)
        return
    if any(name in head_references((branch,), grammar) for branch in alternatives):
        return

    if preferred is None:
        loop = right_list_as_loop(name, alternatives, nullable, atom_is_nullable)
        if loop is not None:
            yield Rewrite(loop, frozenset(), 'convert homogeneous right-recursive list to a loop', True)
        direct = factor_prefixes(alternatives, preserve_order=preserve_order)
        if direct != alternatives:
            yield Rewrite(direct, frozenset(), 'factor explicit prefixes')

    per_branch = [left_corner_distances((branch,), grammar, {name}, opaque_rules)
                  for branch in alternatives]
    prefixes = distinct(prefix for distances in per_branch for prefix in distances)
    recursive = recursive_prefixes(name, grammar)
    score = {}
    for prefix in prefixes:
        hits = [distances[prefix] for distances in per_branch if prefix in distances]
        foldable = (prefix not in opaque_rules
                    and fold_alternatives(alternatives, prefix, grammar,
                                          preserve_order=preserve_order) != alternatives)
        if len(hits) >= 2 or (hits and foldable):
            score[prefix] = (not foldable, prefix not in recursive, -len(hits), sum(hits))
    ranked = sorted(score, key=score.get)[:MAX_CANDIDATES] if preferred is None else [preferred]
    for prefix in ranked:
        proposed = reveal_prefix(name, alternatives, prefix, grammar, nullable, atom_is_nullable,
                                 opaque_rules)
        if proposed is not None and proposed.alternatives != alternatives:
            yield proposed


def proof_grammar(owner, grammar, rewrite, rule_names, terminal_names):
    """Build a local CFG over actual tokens and placeholders for unchanged calls."""
    included = rewrite.dependencies | {owner}
    opaque_owner = not rewrite.preserve_self_reference
    alphabet = set()

    def rule_symbol(name):
        return 'rule_' + str(rule_names.setdefault(name, len(rule_names)))

    def encode(atom):
        if atom in included and not (atom == owner and opaque_owner):
            return rule_symbol(atom)
        terminal = 'atom_' + str(terminal_names.setdefault(atom, len(terminal_names)))
        alphabet.add(terminal)
        return terminal

    # A fresh final token makes an empty derivation observable to the verifier.
    work = [owner]
    seen = set()
    lines = [f'proof_start -> {rule_symbol(owner)} proof_end']
    while work:
        name = work.pop()
        if name in seen:
            continue
        seen.add(name)
        alternatives = grammar[name]
        body = ' | '.join(render_sequence(branch, encode, empty='""') for branch in alternatives)
        lines.append(f'{rule_symbol(name)} -> ' + body)
        for branch in alternatives:
            for atom in references(branch):
                if atom in included and not (atom == owner and opaque_owner):
                    work.append(atom)
    return '\n'.join(lines) + '\n', alphabet


class Verifier:
    @classmethod
    def from_jar(cls, jar, directory, timeout):
        return cls(['java', '-XX:-UsePerfData', '-Xmx512m', '-Xss8m', '-cp',
                    str(jar.resolve()), 'VerifyRewrite'], directory, timeout)

    def __init__(self, command, directory, timeout):
        self.command = command
        self.directory = directory
        self.timeout = timeout
        self.proofs = {}
        if run([*command, '--version']).strip() != b'EPFL GrammarComparison bridge 2':
            raise ValueError('Expected VerifyRewrite bridge 2. Rebuild the verifier JAR with '
                             'postprocessor/build_verifier.sh')

    def check(self, name, before, after, rewrite, *, deadline=None):
        # Identical local grammars up to renaming have the same proof.
        rule_names, terminal_names = {}, {}
        before_text, before_alphabet = proof_grammar(
            name, before, rewrite, rule_names, terminal_names)
        after_text, after_alphabet = proof_grammar(
            name, after, rewrite, rule_names, terminal_names)
        if before_alphabet != after_alphabet:
            return 'different proof alphabets'
        key = before_text, after_text
        if key in self.proofs:
            return self.proofs[key]

        wall_timeout = self.timeout + 3
        if deadline is not None:
            wall_timeout = min(wall_timeout, deadline - time.monotonic())
            if wall_timeout <= 0:
                return 'timeout'
        verdict = self.prove(before_text, after_text, wall_timeout)
        if verdict != 'timeout' or wall_timeout == self.timeout + 3:
            self.proofs[key] = verdict
        return verdict

    def prove(self, before, after, wall_timeout):
        old = self.directory / 'before.gram'
        new = self.directory / 'after.gram'
        old.write_text(before, encoding='utf-8')
        new.write_text(after, encoding='utf-8')
        try:
            result = subprocess.run([*self.command, str(old), str(new), str(self.timeout)],
                                    cwd=self.directory, capture_output=True, text=True,
                                    timeout=wall_timeout, check=False)
        except subprocess.TimeoutExpired:
            return 'timeout'
        if result.returncode:
            diagnostic = (result.stderr or result.stdout).strip().splitlines()
            return 'verifier error' + (f' ({diagnostic[0]})' if diagnostic else '')
        last_line = result.stdout.strip().splitlines()[-1:]
        return {
            'EPFL: equivalent': 'equivalent',
            'EPFL: different': 'different',
            'EPFL: unknown': 'unknown',
        }.get(last_line[0] if last_line else '', 'unexpected verifier response')


def literal_order(grammar, literals):
    return distinct(atom for alternatives in grammar.values() for branch in alternatives
                    for atom in references(branch) if atom in literals)


def preserves_literal_order(order, fixed_orders):
    return all(tuple(literal for literal in order if literal in group) == group
               for group in fixed_orders)


def factor_rules(rules, selected, verifier, *, whole_grammar=False, fixed_orders=(), edits=None,
                 semantic_rules=frozenset(), opaque_rules=frozenset()):
    grammar = {name: rule.alternatives for name, rule in rules.items()}
    fixed_literals = {literal for group in fixed_orders for literal in group}
    proof_count = 0
    for name, preferred in selected:
        if name in semantic_rules:
            continue
        if rules[name].has_comment:
            print(f'{name}: skipped rule containing a comment', file=sys.stderr)
            continue
        tried = set()
        visits = MAX_SCAN_REWRITES_PER_RULE if whole_grammar else 1
        deadline = time.monotonic() + verifier.timeout + 3 if whole_grammar else None
        for _ in range(visits):
            accepted = None
            for proposal in candidates(name, grammar, preferred, opaque_rules=opaque_rules):
                attempt = grammar[name], proposal
                if attempt in tried:
                    continue
                if whole_grammar and (len(tried) >= MAX_CANDIDATES
                                      or time.monotonic() >= deadline):
                    break
                tried.add(attempt)
                updated = grammar | {name: proposal.alternatives}
                order = literal_order(updated, fixed_literals) if fixed_literals else ()
                if not preserves_literal_order(order, fixed_orders):
                    verdict = 'lexically significant literal order would change'
                else:
                    verdict = verifier.check(name, grammar, updated, proposal, deadline=deadline)
                print(f'{name}: {proposal.description} [{verdict}]', file=sys.stderr)
                if verdict == 'equivalent':
                    accepted = updated
                    break
            if accepted is None:
                break
            grammar = accepted
            proof_count += 1
            if edits is not None:
                edits.append((name, proposal))
    return grammar, proof_count


def render_edits(original, rules, updated, reachable, baseline_lexer, fixed_orders, *,
                 inlined_aliases=frozenset()):
    # The ANTLR tool's source ranges count UTF-16 code units.
    source = original.decode('utf-8').encode('utf-16-le')
    newline = '\r\n' if b'\r\n' in original else '\n'
    for name, span in reversed(tuple(rules.items())):
        if name in reachable and span.alternatives == updated[name]:
            continue
        start, end = 2 * span.start, 2 * span.end
        prefix, suffix = source[:start], source[end:]
        if span.alternatives != updated[name]:
            body = render_rule(name, updated[name]).replace('\n', newline)
        else:
            body = source[start:end].decode('utf-16-le')
        if name not in reachable:
            body = ''.join('// ' + line if line.strip() else line
                           for line in body.splitlines(keepends=True))
            reason = ('Parser alias inlined during optimization.' if name in inlined_aliases
                      else f'Unreachable from {ENTRY_RULE} after optimization.')
            body = f'// {reason}' + newline + body
            # Keep any other declaration or text on the same source line active.
            previous_line = prefix.decode('utf-16-le').rsplit('\n', 1)[-1].rsplit('\r', 1)[-1]
            if previous_line.strip():
                body = newline + body
            if suffix and not suffix.startswith((b'\n\x00', b'\r\x00')):
                body += newline
        source = prefix + body.encode('utf-16-le') + suffix

    if inlined_aliases or reachable.keys() != updated.keys():
        implicit_literals = {literal for _, literal in baseline_lexer.implicit_rules}
        order = literal_order(reachable, implicit_literals)
        if len(order) != len(implicit_literals) or not preserves_literal_order(order, fixed_orders):
            # Preserve implicit tokens and their priorities after inlining or pruning.
            position = 2 * baseline_lexer.first_rule_start
            lines = [f'{name} : {literal} ;' for name, literal in baseline_lexer.implicit_rules]
            declarations = newline.join(['', '// Lexer literals retained after pruning.', *lines, ''])
            source = source[:position] + declarations.encode('utf-16-le') + source[position:]
    return source.decode('utf-16-le').encode('utf-8')


def select_rules(specifications, rules):
    if not specifications:
        return [(name, None) for name in rules]
    selected = []
    for specification in specifications:
        name, _, prefix = specification.partition('=')
        if name not in rules or prefix and (prefix not in rules or prefix == name):
            raise ValueError(f'Unknown or invalid rule selection: {specification}')
        selected.append((name, prefix or None))
    return selected


def encode_group(group):
    return group.alternatives, group.quantifier


def proof_log(edits, *, prune_unreachable=False, inline_aliases=False,
              preserve_semantic_rules=False, alias_callers=None):
    if inline_aliases or preserve_semantic_rules:
        header = {'version': 3, 'inline_aliases': inline_aliases,
                  'preserve_semantic_rules': preserve_semantic_rules, 'alias_callers': alias_callers}
    else:
        header = {'version': 2 if prune_unreachable else 1}
    lines = [json.dumps(header)]
    for name, rewrite in edits:
        lines.append(json.dumps({
            'rule': name,
            'dependencies': sorted(rewrite.dependencies),
            'recursive': rewrite.preserve_self_reference,
            'alternatives': rewrite.alternatives,
        }, default=encode_group))
    return ('\n'.join(lines) + '\n').encode('utf-8')


def publish(outputs):
    with ExitStack() as stack:
        staged = []
        for destination, data in outputs:
            if destination.is_dir():
                raise IsADirectoryError(f'Expected an output file: {destination}')
            destination.parent.mkdir(parents=True, exist_ok=True)
            scratch = stack.enter_context(
                tempfile.TemporaryDirectory(prefix='.factored-', dir=destination.parent))
            candidate = Path(scratch) / destination.name
            candidate.write_bytes(data)
            staged.append((candidate, destination))
        for candidate, destination in staged:
            candidate.replace(destination)


def resolve_verifier_jar(path):
    if path is None:
        configured = os.environ.get(VERIFIER_JAR_ENV)
        if not configured:
            raise ValueError(f'Pass --verifier-jar or set {VERIFIER_JAR_ENV} to the JAR '
                             'built by postprocessor/build_verifier.sh')
        path = Path(configured)
    path = path.resolve()
    if not path.is_file():
        raise FileNotFoundError(f'EPFL verifier JAR not found: {path}')
    return path


def factor(source, destination, jar, verifier_jar, specifications=(),
           timeout=DEFAULT_PROOF_TIMEOUT, *, log=None, inline_aliases=True,
           preserve_semantic_rules=False, preserve_comments=False):
    source = source.resolve()
    jar = jar.resolve()
    verifier_jar = resolve_verifier_jar(verifier_jar)
    if source == destination.resolve() or source.suffix != '.g4' or source.name != destination.name:
        raise ValueError('Use the same .g4 filename in a separate output directory')
    if destination.resolve() in (jar, verifier_jar):
        raise ValueError('Use a separate file for the output grammar')
    if log is not None and log.resolve() in (source, destination.resolve(), jar, verifier_jar):
        raise ValueError('Use a separate file for the proof log')
    if not jar.is_file():
        raise FileNotFoundError(f'ANTLR JAR not found: {jar}')

    original = source.read_bytes()
    with tempfile.TemporaryDirectory(prefix='automatic-factoring-') as scratch:
        work = Path(scratch)
        before = work / 'baseline' / source.name
        after = work / 'candidate' / source.name
        before.parent.mkdir()
        after.parent.mkdir()
        before.write_bytes(original)
        reader = grammar_reader(jar, work)
        rules = read_rules(reader, before)
        baseline_artifacts = lexer_artifacts(jar, before)
        baseline_lexer = read_lexer_details(reader, before)
        # The signature starts with the implicit literals whose relative order matters.
        fixed_orders = tuple(tuple(group) for group in json.loads(baseline_lexer.signature[0]))
        verifier = Verifier.from_jar(verifier_jar, work, timeout)
        edits = [] if log is not None else None
        selected = select_rules(specifications, rules)
        alias_callers = {name for name, _ in selected} if specifications else None
        baseline = {name: rule.alternatives for name, rule in rules.items()}
        semantic_rules, opaque_rules = semantic_contexts(original, baseline, preserve_semantic_rules)
        grammar, count = factor_rules(
            rules, selected, verifier,
            whole_grammar=not specifications, fixed_orders=fixed_orders if not specifications else (),
            edits=edits, semantic_rules=semantic_rules, opaque_rules=opaque_rules,
        )
        grammar, reachable, inlined_aliases = finish_rewrites(
            grammar, inline_aliases=inline_aliases, semantic_rules=semantic_rules,
            opaque_rules=opaque_rules, alias_callers=alias_callers,
            commented_rules={name for name, rule in rules.items() if rule.has_comment},
        )
        output = render_edits(original, rules, grammar, reachable, baseline_lexer, fixed_orders,
                              inlined_aliases=inlined_aliases)
        after.write_bytes(output)
        if not preserve_comments:
            output = run([*reader, str(after), '--strip-comments'])
            after.write_bytes(output)
        check_output(jar, after, reader, reachable, baseline_artifacts, baseline_lexer.signature)

    outputs = []
    if log is not None:
        outputs.append((log, proof_log(
            edits, prune_unreachable=ENTRY_RULE in grammar, inline_aliases=inline_aliases,
            preserve_semantic_rules=preserve_semantic_rules,
            alias_callers=sorted(alias_callers) if alias_callers is not None else None)))
    publish([*outputs, (destination, output)])
    return count


def add_rewrite_options(parser, *, use_defaults=True):
    parser.add_argument('--inline-aliases', action=argparse.BooleanOptionalAction,
                        default=True if use_defaults else None,
                        help='inline single-symbol parser rules (default: enabled)')
    parser.add_argument('--preserve-semantic-rules', action=argparse.BooleanOptionalAction,
                        default=False if use_defaults else None,
                        help='retain rules named in :== restrictions and their '
                        'immediate parse-tree parents (default: disabled)')
    parser.add_argument('--preserve-comments', action=argparse.BooleanOptionalAction,
                        default=False if use_defaults else None,
                        help='keep grammar comments in the optimized output (default: disabled)')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('-o', '--output', type=Path, required=True)
    parser.add_argument('--verifier-jar', type=Path,
                        help=f'EPFL verifier JAR (default: ${VERIFIER_JAR_ENV})')
    parser.add_argument('--antlr-jar', type=Path, default=ANTLR_JAR)
    parser.add_argument('--proof-log', type=Path, metavar='FILE',
                        help='record accepted edits for verify_factoring.py')
    parser.add_argument('--rule', action='append', default=[], metavar='RULE[=PREFIX]',
                        help='focus on selected rules (default: scan every parser rule)')
    parser.add_argument('--proof-timeout', type=int, default=DEFAULT_PROOF_TIMEOUT, metavar='SECONDS')
    add_rewrite_options(parser)
    args = parser.parse_args()
    if args.proof_timeout < 1:
        parser.error('--proof-timeout must be positive')
    try:
        count = factor(args.input, args.output, args.antlr_jar,
                       args.verifier_jar, args.rule, args.proof_timeout,
                       log=args.proof_log, inline_aliases=args.inline_aliases,
                       preserve_semantic_rules=args.preserve_semantic_rules,
                       preserve_comments=args.preserve_comments)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f'Factoring failed: {error}\n')
    print(f'Wrote {args.output} with {count} EPFL-verified rewrite(s) and equivalent tokenization.')


if __name__ == '__main__':
    main()
