import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

from antlr4 import CommonTokenStream, InputStream, Token
from antlr4.error.ErrorListener import ErrorListener

from BNFMetaGrammar.BNF2ANTLR.bnf2antlr_tests import SAMPLE_BNF
from BNFMetaGrammar.BNF2ANTLR.postprocessor.factor import (
    ANTLR_JAR, REPO, VERIFIER_JAR_ENV, Rewrite, Rule, Verifier, factor, factor_rules,
    proof_log, resolve_verifier_jar, run,
)
from BNFMetaGrammar.BNF2ANTLR.postprocessor.verify_factoring import replay, verify


CONVERTER = REPO / 'BNFMetaGrammar/BNF2ANTLR/bnf2antlr_meta.py'
POSTPROCESSOR = Path(__file__).with_name('factor.py')


class SyntaxErrors(ErrorListener):
    def __init__(self):
        self.found = False

    def syntaxError(self, recognizer, offendingSymbol, line, column, msg, e):
        self.found = True


def generated_class(directory, name):
    spec = importlib.util.spec_from_file_location(name, directory / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, name)


def accepts(lexer_class, parser_class, text):
    errors = SyntaxErrors()
    lexer = lexer_class(InputStream(text))
    lexer.removeErrorListeners()
    lexer.addErrorListener(errors)
    tokens = CommonTokenStream(lexer)
    tokens.fill()
    parser = parser_class(tokens)
    parser.buildParseTrees = False
    parser.removeErrorListeners()
    parser.addErrorListener(errors)
    parser.tptp_file()
    return not errors.found and tokens.LA(1) == Token.EOF


def verifier_jar():
    if not os.environ.get(VERIFIER_JAR_ENV):
        raise unittest.SkipTest(f'Set {VERIFIER_JAR_ENV} to the JAR built by build_verifier.sh')
    return resolve_verifier_jar(None)


class FactoringTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)

    def grammar(self, text):
        before = self.directory / 'before' / 'Example.g4'
        after = self.directory / 'after' / before.name
        before.parent.mkdir()
        before.write_text('grammar Example;\n' + text, encoding='utf-8')
        return before, after

    def test_nested_group_retains_empty_suffix_and_utf16_offsets(self):
        before, after = self.grammar(
            "// A Unicode comment 🐾\nentry : ('x' | 'x' 'b') EOF;\n"
            "untouched : 'x' /* keep this comment */ 'b' | 'x';\n"
            "WS : [ \\t]+ -> skip;\n"
        )
        log = self.directory / 'rewrites.jsonl'
        count = factor(before, after, ANTLR_JAR, verifier_jar(), ['entry', 'untouched'], 15,
                       log=log, preserve_comments=True)
        self.assertEqual(1, count)
        self.assertEqual((1, 1), verify(before, after, log, ANTLR_JAR, verifier_jar(), 15))
        text = after.read_text(encoding='utf-8')
        self.assertIn("('x' ('b')?) EOF", text)
        self.assertIn("// A Unicode comment 🐾\n", text)
        self.assertIn("untouched : 'x' /* keep this comment */ 'b' | 'x';\n", text)
        after.write_text(text.replace("('b')?", "('b')"), encoding='utf-8')
        with self.assertRaisesRegex(RuntimeError, 'does not match the verified rule structure'):
            verify(before, after, log, ANTLR_JAR, verifier_jar(), 15)

    def test_comments_unreachable_rules_after_a_focused_rewrite(self):
        before, after = self.grammar(
            "// A Unicode comment 🐾\n"
            "tptp_file : (choice live)* EOF; dead : live dead_again; live : ID;\n"
            "dead_again\n    : live dead\n    | live /* keep this remark */\n    ;\n"
            "choice : helper 'x' | item 'y';\n"
            "helper : item;\n"
            "item : 'a';\n"
            "ID : [a-z]+;\nWS : [ \\t]+ -> skip;\n"
        )
        before.write_bytes(before.read_bytes().replace(b'\n', b'\r\n'))
        log = self.directory / 'reachability.jsonl'
        jar = verifier_jar()
        self.assertEqual(1, factor(before, after, ANTLR_JAR, jar, ['choice=item'], log=log,
                                   inline_aliases=False, preserve_comments=True))
        self.assertEqual((1, 1), verify(before, after, log, ANTLR_JAR, jar, 15))
        text = after.read_text(encoding='utf-8')
        remark = '// Unreachable from tptp_file after optimization.\n'
        self.assertEqual(3, text.count(remark))
        self.assertIn(remark + '// helper : item;\n', text)
        self.assertIn(remark + '// dead : live dead_again;\n live : ID;', text)
        self.assertIn(remark + '// dead_again\n//     : live dead\n'
                      '//     | live /* keep this remark */\n//     ;', text)
        self.assertIn("choice\n    : item ('x' | 'y')", text)
        self.assertIn("item : 'a';", text)
        self.assertNotIn(b'\n', after.read_bytes().replace(b'\r\n', b''))

    def test_semantic_protection_is_opt_in_and_independent_of_alias_inlining(self):
        before, after = self.grammar(
            "tptp_file : branch items trailer EOF;\n"
            "branch : alias_to_hook 'x' | semantic_rule 'y';\n"
            "alias_to_hook : semantic_rule;\n"
            "semantic_rule : named_type;\n"
            "named_type : 'a' | 'a' ID;\n"
            "items : named_type | named_type ',' items;\n"
            "trailer : (punctuation chain)+;\n"
            "punctuation : ':';\n"
            "chain : another_alias;\n"
            "another_alias : (ID);\n"
            "orphan : orphan_leaf;\n"
            "orphan_leaf : 'o';\n"
            "// line 24: <Semantic_rule> :== <named_type> | <orphan> | <semantic_only>\n"
            "ID : [a-z]+;\nWS : [ \\t]+ -> skip;\n"
        )
        log = self.directory / 'protected.jsonl'
        jar = verifier_jar()
        command = [sys.executable, str(POSTPROCESSOR), str(before), '-o', str(after),
                   '--verifier-jar', str(jar), '--preserve-comments']
        run([*command, '--preserve-semantic-rules', '--proof-log', str(log)])
        text = after.read_text(encoding='utf-8')
        for line in ("branch : alias_to_hook 'x' | semantic_rule 'y';",
                     'alias_to_hook : semantic_rule;', 'semantic_rule : named_type;',
                     "named_type : 'a' | 'a' ID;", 'orphan : orphan_leaf;', "orphan_leaf : 'o';"):
            self.assertIn(f'\n{line}\n', text)
        self.assertIn("trailer\n    : (':' ID)+", text)
        self.assertIn("items\n    : named_type (',' named_type)*", text)
        for alias in ('punctuation', 'chain', 'another_alias'):
            self.assertNotRegex(text, rf'(?m)^{alias}\b')
        self.assertIn('// line 24: <Semantic_rule> :== <named_type> | <orphan> | <semantic_only>', text)
        self.assertEqual((1, 1), verify(before, after, log, ANTLR_JAR, jar, 15))

        run([*command, '--preserve-semantic-rules', '--no-inline-aliases'])
        text = after.read_text(encoding='utf-8')
        self.assertIn('\ntrailer : (punctuation chain)+;\n', text)
        self.assertIn('\nsemantic_rule : named_type;\n', text)

        run(command)
        text = after.read_text(encoding='utf-8')
        for rule in ('alias_to_hook', 'semantic_rule', 'orphan'):
            self.assertNotRegex(text, rf'(?m)^{rule}\b')
        self.assertIn("trailer\n    : (':' ID)+", text)
        self.assertIn("// Parser alias inlined during optimization.\n// punctuation : ':';", text)
        self.assertIn("// Unreachable from tptp_file after optimization.\n// orphan_leaf : 'o';", text)

    def test_strips_grammar_comments_by_default(self):
        before, after = self.grammar(
            "// Unicode comment 🐾\n"
            "tptp_file : a/* inline separator */b '//' '/*' '*/' EOF; // trailing comment\n"
            "a : 'x';\n"
            "b : 'y';\n"
            "orphan : 'o';\n"
            "dead : a;\n"
            "// <orphan> :== o\n"
            "/** lexer documentation */\n"
            "SLASH_OR_STAR : [/*]; /* lexer comment */\n"
        )
        before.write_bytes(before.read_bytes().replace(b'\n', b'\r\n'))
        factor(before, after, ANTLR_JAR, verifier_jar(), preserve_semantic_rules=True)
        output = after.read_bytes()
        self.assertNotIn(b'\n', output.replace(b'\r\n', b''))
        self.assertEqual(
            b"grammar Example;\r\ntptp_file : a b '//' '/*' '*/' EOF;\r\n"
            b"a : 'x';\r\nb : 'y';\r\norphan : 'o';\r\n"
            b"SLASH_OR_STAR : [/*];\r\n",
            output,
        )

    def test_alias_inlining_preserves_implicit_literal_priority(self):
        before, after = self.grammar(
            "entry : escaped 'x' EOF | 'A' 'y' EOF;\n"
            "escaped : '\\u0041';\n"
        )
        log = self.directory / 'inlined-literals.jsonl'
        jar = verifier_jar()
        self.assertEqual(0, factor(before, after, ANTLR_JAR, jar, log=log, preserve_comments=True))
        text = after.read_text(encoding='utf-8')
        self.assertIn(": '\\u0041' 'x' EOF", text)
        self.assertIn("// Parser alias inlined during optimization.\n// escaped : '\\u0041';", text)
        self.assertIn("T__1 : 'A' ;\nT__2 : 'y' ;\nT__3 : '\\u0041' ;", text)
        self.assertEqual((0, 0), verify(before, after, log, ANTLR_JAR, jar, 15))

    def test_factoring_keeps_a_semantic_branch_ahead_of_an_overlapping_branch(self):
        before, after = self.grammar(
            "tptp_file : broad 'x' EOF | parent 'y' EOF | broad 'y' EOF;\n"
            "broad : 'p';\n"
            "parent : semantic_rule;\n"
            "semantic_rule : 'p';\n"
            "// <semantic_rule> :== p\n"
        )
        self.assertEqual(0, factor(before, after, ANTLR_JAR, verifier_jar(),
                                   preserve_semantic_rules=True))
        build = after.parent / 'python'
        run(['java', '-XX:-UsePerfData', '-jar', str(ANTLR_JAR), '-Dlanguage=Python3',
             '-no-listener', '-o', str(build), after.name], cwd=after.parent)
        lexer = generated_class(build, 'ExampleLexer')(InputStream('py'))
        parser = generated_class(build, 'ExampleParser')(CommonTokenStream(lexer))
        parent = parser.tptp_file().parent()
        self.assertIsNotNone(parent)
        self.assertEqual('p', parent.semantic_rule().getText())

    def test_pruning_preserves_implicit_lexer_literals_and_their_priority(self):
        before, after = self.grammar(
            "dead : 'reserved' | '\\u0041';\n"
            "tptp_file : (ID | 'A' | '\\u0041') EOF;\n"
            "ID : [a-z]+;\n"
        )
        log = self.directory / 'lexer-literals.jsonl'
        jar = verifier_jar()
        self.assertEqual(0, factor(before, after, ANTLR_JAR, jar, log=log))
        self.assertEqual((0, 0), verify(before, after, log, ANTLR_JAR, jar, 15))
        text = after.read_text(encoding='utf-8')
        self.assertNotIn('dead', text)
        self.assertNotIn('//', text)
        self.assertIn("T__0 : 'reserved' ;\nT__1 : '\\u0041' ;\nT__2 : 'A' ;\n", text)

    def test_dropping_empty_alternative_fails_epfl(self):
        bridge = Verifier(['java', '-cp', str(verifier_jar()), 'VerifyRewrite'], self.directory, 15)
        before = {'entry': ((), ("'x'",))}
        after = {'entry': (("'x'",),)}
        proposal = Rewrite(after['entry'], frozenset(), 'drop epsilon')
        log = self.directory / 'rewrites.jsonl'
        log.write_bytes(proof_log([('entry', proposal)]))
        with self.assertRaisesRegex(RuntimeError, r'did not prove edit 1 of entry \(different\)'):
            replay(before, log, bridge)

    def test_unknown_proof_keeps_source_rule(self):
        body = (("'x'",), ("'x'", "'b'"))
        verifier = Mock()
        verifier.check.return_value = 'unknown'
        updated, count = factor_rules({'entry': Rule(body, 0, 0, False)},
                                      [('entry', None)], verifier)
        verifier.check.assert_called_once()
        self.assertEqual(({'entry': body}, 0), (updated, count))

    def test_converts_homogeneous_lists_to_consuming_loops(self):
        before, after = self.grammar(
            "entry : left_list right_list arrows factored_list EOF;\n"
            "left_list : 'a' | left_list ',' 'a';\n"
            "right_list : 'b' | 'b' ',' right_list;\n"
            "arrows : 'c' '>' 'c' | 'c' '>' arrows;\n"
            "factored_list : 'd' (',' factored_list)?;\n"
            "WS : [ \\t]+ -> skip;\n"
        )
        log = self.directory / 'lists.jsonl'
        jar = verifier_jar()
        self.assertEqual(4, factor(before, after, ANTLR_JAR, jar, log=log))
        text = after.read_text()
        self.assertIn("left_list\n    : 'a' (',' 'a')*", text)
        self.assertIn("right_list\n    : 'b' (',' 'b')*", text)
        self.assertIn("arrows\n    : 'c' ('>' 'c')+", text)
        self.assertIn("factored_list\n    : 'd' (',' 'd')*", text)
        self.assertEqual(4, verify(before, after, log, ANTLR_JAR, jar, 15)[0])

    def test_focused_pass_and_replay_allow_implicit_token_renumbering(self):
        before, after = self.grammar(
            "entry : 'a' 'x' EOF | 'b' 'y' EOF | 'a' 'z' EOF;\n"
            "WS : [ \\t]+ -> skip;\n"
        )
        log = self.directory / 'renumbering.jsonl'
        self.assertEqual(1, factor(before, after, ANTLR_JAR, verifier_jar(), ['entry'], 15, log=log))
        self.assertIn("'a' ('x' EOF | 'z' EOF)", after.read_text())
        self.assertEqual((1, 1), verify(before, after, log, ANTLR_JAR, verifier_jar(), 15))

    def test_default_scans_all_rules_and_allows_implicit_token_renumbering(self):
        before, after = self.grammar(
            "entry : fof_arguments extra risky EOF;\n"
            "fof_arguments : 'p' 'q' | 'p';\n"
            "extra : 'u' 'v' | 'u';\n"
            "risky : 'a' 'x' | 'b' 'y' | 'a' 'z';\n"
        )
        self.assertEqual(3, factor(before, after, ANTLR_JAR, verifier_jar(), [], 15))
        text = after.read_text()
        self.assertIn("fof_arguments\n    : 'p' ('q')?", text)
        self.assertIn("extra\n    : 'u' ('v')?", text)
        self.assertIn("risky\n    : 'a' ('x' | 'z')", text)

    def test_refuses_reordering_literals_that_match_the_same_text(self):
        before, after = self.grammar(
            "entry : 'q' 'x' EOF | 'A' EOF | 'q' '\\u0041' EOF;\n"
            "WS : [ \\t]+ -> skip;\n"
        )
        jar = verifier_jar()
        self.assertEqual(0, factor(before, after, ANTLR_JAR, jar))
        self.assertEqual(before.read_bytes(), after.read_bytes())
        with self.assertRaisesRegex(RuntimeError, 'literal precedence changed'):
            factor(before, after, ANTLR_JAR, jar, ['entry'])
        self.assertEqual(before.read_bytes(), after.read_bytes())

    def test_replay_refuses_an_explicit_lexer_change(self):
        before, after = self.grammar("entry : 'p' EOF;\nWS : [ \\t]+ -> skip;\n")
        after.parent.mkdir()
        after.write_text(before.read_text().replace('-> skip', '-> channel(HIDDEN)'),
                         encoding='utf-8')
        log = self.directory / 'no-parser-edits.jsonl'
        log.write_bytes(proof_log([]))
        with self.assertRaisesRegex(RuntimeError, 'ANTLR lexer rules'):
            verify(before, after, log, ANTLR_JAR, verifier_jar(), 15)

    def test_labeled_alternatives_are_rejected_before_rewriting(self):
        before, after = self.grammar(
            "entry : 'x' EOF # Standalone | 'x' 'b' EOF # Followed;\n"
        )
        with self.assertRaisesRegex(RuntimeError, 'Unsupported grammar construct'):
            factor(before, after, ANTLR_JAR, verifier_jar(), ['entry'], 15)
        self.assertFalse(after.exists())


class TPTPIntegrationTest(unittest.TestCase):
    def test_strict_selection_precedes_factoring_and_proof_replay(self):
        jar = verifier_jar()
        with tempfile.TemporaryDirectory() as scratch:
            work = Path(scratch)
            bnf = work / 'example.bnf'
            bnf.write_text(
                "<TPTP_file> ::= <item> <tail>\n"
                "<item> ::= broad\n"
                "<item> :== <helper>\n"
                "<helper> :== x | x y\n"
                "<tail> ::= a | a b\n"
                "<tail> :== <missing>\n", encoding='utf-8',
            )
            original = work / 'raw' / 'Example.g4'
            factored = work / 'factored' / original.name
            log = work / 'edits.jsonl'
            convert = [sys.executable, str(CONVERTER), str(bnf), '--strict',
                       '--output-grammar-name', 'Example']
            run([*convert, '-o', str(original)])
            run([*convert, '-o', str(factored), '--factor', '--verifier-jar', str(jar),
                 '--preserve-semantic-rules', '--proof-log', str(log)])
            grammar = factored.read_text(encoding='utf-8')
            self.assertIn("item\n    : helper\n", grammar)
            self.assertIn("helper\n    : 'x'\n    | 'x' 'y'\n", grammar)
            # Semantic protection keeps the shorter alternative first.
            self.assertIn("tail\n    : 'a' ( | 'b')", grammar)
            self.assertNotIn('broad', grammar)
            self.assertNotIn('missing', grammar)
            self.assertEqual((1, 1), verify(original, factored, log, ANTLR_JAR, jar, 15))

    def test_factors_previously_timed_out_tuple_prefix(self):
        jar = verifier_jar()
        reference = Path(__file__).parent / 'evaluation/reference/TPTP_optimized.g4'
        with tempfile.TemporaryDirectory() as scratch:
            output = Path(scratch) / reference.name
            count = factor(reference, output, ANTLR_JAR, jar, ['tff_term=txf_tuple'],
                           inline_aliases=False, preserve_semantic_rules=False)
            self.assertEqual(1, count)

    def test_converter_factors_custom_output_and_records_replayable_proof(self):
        jar = verifier_jar()
        with tempfile.TemporaryDirectory() as scratch:
            work = Path(scratch)
            bnf = work / 'example.bnf'
            bnf.write_text("<TPTP_file> ::= <item>\n<item> ::= x | x y\n<item> :== x\n",
                           encoding='utf-8')
            original = work / 'raw' / 'Example.g4'
            factored = work / 'factored' / original.name
            log = work / 'edits.jsonl'
            convert = [sys.executable, str(CONVERTER), str(bnf), '--output-grammar-name', 'Example']
            run([*convert, '-o', str(original)])
            output = run([*convert, '-o', str(factored), '--factor', '--verifier-jar', str(jar),
                          '--proof-log', str(log)])
            self.assertIn(b'1 EPFL-verified rewrite', output)
            self.assertIn("item\n    : 'x' ('y')?", factored.read_text(encoding='utf-8'))
            self.assertNotIn(b'//', factored.read_bytes())
            self.assertEqual((1, 1), verify(original, factored, log, ANTLR_JAR, jar, 15))

            protected = work / 'protected' / original.name
            run([*convert, '-o', str(protected), '--factor', '--verifier-jar', str(jar),
                 '--preserve-semantic-rules', '--preserve-comments'])
            self.assertEqual(original.read_bytes(), protected.read_bytes())

            prior = factored.read_bytes()
            failure = subprocess.run(
                [*convert, '-o', str(factored), '--factor', '--verifier-jar', str(work / 'missing.jar')],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(1, failure.returncode)
            self.assertIn('EPFL verifier JAR not found', failure.stderr)
            self.assertEqual(prior, factored.read_bytes())

    def test_factored_grammar_accepts_same_fof_and_txf_cases(self):
        factored = REPO / 'BNFMetaGrammar/ANTLRGrammar/converted_by_meta/TPTP_optimized.g4'
        with tempfile.TemporaryDirectory() as scratch:
            work = Path(scratch)
            original = work / 'original' / factored.name
            run([sys.executable, str(CONVERTER), str(SAMPLE_BNF), '-o', str(original),
                 '--output-grammar-name', original.stem])
            parsers = []
            for version, grammar in [('original', original), ('factored', factored)]:
                build = work / version / 'python'
                run(['java', '-XX:-UsePerfData', '-jar', str(ANTLR_JAR), '-Dlanguage=Python3',
                     '-no-listener', '-o', str(build), grammar.name], cwd=grammar.parent)
                parsers.append((
                    version, generated_class(build, grammar.stem + 'Lexer'),
                    generated_class(build, grammar.stem + 'Parser'),
                ))
            cases = {
                'fof': {
                    'p': True, '((p => q) => r)': True, 'p & q & r': True,
                    'p | q | r': True, 'p & q | r': False, 'p => q => r': False,
                    'p(f(f(a)),g(a,b))': True, 'p(a,)': False, '[p] --> [q]': True,
                    '! [X] : p(X) & q': True, 'X = f(a)': True, 'X': False,
                },
                'tff': {
                    'p': True, '1': False, '1 = 2': True, '[p]': False, '[] --> []': True,
                    '[p] --> [q]': True, '[[p] --> [q]] --> [q]': True,
                    '[[p]] --> [q]': True, '[p,] --> [q]': False, '[p] -->': False,
                    '[p] --> [q] & r': False, '([p] --> [q]) & r': True,
                    '[p] = [q] & r': True, 'p([a,b],f(c),42)': True,
                    '[p] == [q]': False, 'p == [q]': True, '~p = q': False,
                    '! [X:$i] : (p(X) & q)': True, 'p : $i': True,
                },
            }
            for dialect, formulas in cases.items():
                for body, expected in formulas.items():
                    for version, lexer, parser in parsers:
                        with self.subTest(dialect=dialect, body=body, version=version):
                            self.assertEqual(expected, accepts(lexer, parser,
                                                               f'{dialect}(a,axiom,{body}).'))


if __name__ == '__main__':
    unittest.main()
