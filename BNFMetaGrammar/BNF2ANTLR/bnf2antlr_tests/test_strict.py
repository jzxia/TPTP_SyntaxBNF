"""Exercise strict rule selection through the converter and generated parsers."""

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
from io import StringIO
from pathlib import Path
import subprocess
import tempfile
import unittest

import antlr4

from BNFMetaGrammar.BNF2ANTLR import bnf2antlr_meta as converter
from BNFMetaGrammar.BNF2ANTLR.bnf2antlr_tests import SYNTAX_BNF_FILES


class StrictModeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="bnf-strict-test-")
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.output = self.directory / "Strict.g4"

    def convert(self, source, *, strict=True, expected_status=0):
        if isinstance(source, str):
            path = self.directory / "example.bnf"
            path.write_text(source, encoding="utf-8")
        else:
            path = source
        args = [str(path), "-o", str(self.output), "--output-grammar-name", "Strict"]
        if strict:
            args.append("--strict")
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = converter.main(args)
        self.assertEqual(status, expected_status, stderr.getvalue())
        self.summary = stdout.getvalue()
        self.diagnostics = stderr.getvalue()
        return self.output.read_text(encoding="utf-8")

    def compile_parser(self):
        subprocess.run(
            ["java", "-jar", str(converter.DEFAULT_ANTLR_JAR), "-Dlanguage=Python3",
             "-no-listener", str(self.output)], check=True,
        )
        classes = []
        for name in ("StrictLexer", "StrictParser"):
            spec = importlib.util.spec_from_file_location(name, self.directory / f"{name}.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            classes.append(getattr(module, name))
        lexer_class, parser_class = classes

        def parse(text):
            lexer = lexer_class(antlr4.InputStream(text))
            parser = parser_class(antlr4.CommonTokenStream(lexer))
            for recognizer in (lexer, parser):
                recognizer.removeErrorListeners()
                recognizer.addErrorListener(converter.SyntaxErrorListener())
            parser.tptp_file()
            self.assertEqual(parser.getCurrentToken().type, antlr4.Token.EOF)

        return parse

    def test_last_definitions_drive_keywords_operators_and_macros(self):
        grammar = self.convert(
            "<TPTP_file> ::= <keyword> <lower_word> <delimiter> =>\n"
            "<keyword> :== stale | <missing>\n"
            "<keyword> ::= broad <old_macro>\n"
            "<keyword> :== <helper>\n"
            "<helper> :== old\n"
            "<helper> :== selected\n"
            "<delimiter> :== <star>\n"
            "<operator> ::= =\n"
            "<operator> :== =>\n"
            "<unused> :== <undefined>\n"
            "<lower_word> ::- [a-z][a-z]*\n"
            "<star> ::: [*]\n"
            "<old_macro> ::: [!]\n"
        )
        self.assertEqual(self.diagnostics, "")
        self.assertIn("keyword lower_word_token delimiter '=>' EOF", grammar)
        self.assertIn("lower_word_token\n    : Lower_word\n    | 'selected'\n", grammar)
        self.assertIn("\nStar\n    : [*]", grammar)
        self.assertIn("fragment Old_macro", grammar)
        for word in ("stale", "broad", "'old'", "missing", "unused", "undefined"):
            self.assertNotIn(word, grammar)
        parse = self.compile_parser()
        parse("selected selected * =>")
        with self.assertRaises(converter.ConversionError):
            parse("old selected * =>")

    def test_last_incomplete_restriction_keeps_the_whole_regular_rule(self):
        source = (
            "<TPTP_file> ::= <item>\n"
            "<item> ::= first | second\n"
            "<item> :== earlier\n"
            "<item> :== incomplete | <missing>\n"
        )
        default = self.convert(source, strict=False)
        self.assertEqual(self.diagnostics, "")
        self.assertIn("// line 4: <item> :== incomplete | <missing>", default)
        strict = self.convert(source)
        self.assertIn("item\n    : 'first'\n    | 'second'\n    ;", strict)
        self.assertNotIn("earlier", strict)
        self.assertNotIn("incomplete", strict)
        self.assertIn("kept ::= for <item>", self.diagnostics)
        self.assertIn("line 4: undefined <missing> via <item> -> <missing>", self.diagnostics)

    def test_missing_names_propagate_through_cycles_before_any_fallback(self):
        # Reverting right immediately would hide both missing names from left.
        grammar = self.convert(
            "<TPTP_file> ::= <left> <right> <other>\n"
            "<right> ::= original\n"
            "<right> :== <cycle>\n"
            "<left> ::= <saved>\n"
            "<left> :== <bridge>\n"
            "<bridge> ::= <right>\n"
            "<cycle> :== (<left>) | <absent>* | <second>\n"
            "<saved> :== retained\n"
            "<other> ::= old\n"
            "<other> :== chosen\n"
        )
        self.assertIn("left\n    : saved\n", grammar)
        self.assertIn("saved\n    : 'retained'\n", grammar)
        self.assertIn("right\n    : 'original'\n", grammar)
        self.assertIn("other\n    : 'chosen'\n", grammar)
        self.assertNotIn("cycle", grammar)
        for name in ("absent", "second"):
            self.assertIn(f"<left> -> <bridge> -> <right> -> <cycle> -> <{name}>", self.diagnostics)
            self.assertIn(f"undefined <{name}> via <right> -> <cycle> -> <{name}>", self.diagnostics)
        self.assertIn("skipped 2", self.summary)

    def test_complete_recursive_helpers_are_emitted_once(self):
        grammar = self.convert(
            "<TPTP_file> ::= <item> <nested>\n"
            "<item> ::= plain\n"
            "<item> :== <nested>\n"
            "<nested> :== x | (<item>)\n"
        )
        self.assertEqual(self.diagnostics, "")
        self.assertEqual(grammar.count("\nnested\n"), 1)
        self.assertIn("item\n    : nested\n", grammar)
        self.assertIn("nested\n    : 'x'\n    | '(' item ')'", grammar)

    def test_undefined_reference_after_fallback_preserves_existing_output(self):
        self.output.write_text("previous output", encoding="utf-8")
        output = self.convert(
            "<TPTP_file> ::= <required>\n"
            "<TPTP_file> :== <missing>\n"
            "<required> :== <also_missing>\n",
            expected_status=1,
        )
        self.assertEqual(output, "previous output")
        self.assertIn("error: line 3: undefined <also_missing>", self.diagnostics)
        self.assertIn("<TPTP_file> -> <required> -> <also_missing>", self.diagnostics)

    def test_repository_grammars(self):
        for path in SYNTAX_BNF_FILES:
            with self.subTest(source=path.name):
                grammar = self.convert(path)
                self.assertIn("applied 13 restriction(s), skipped 1", self.summary)
                self.assertIn("added 10 semantic-only rule(s)", self.summary)
                self.assertIn("<useful_info> -> <info_items> -> <info_item> -> "
                              "<inference_item> -> <inference_status> -> <status_value>",
                              self.diagnostics)
                self.assertIn("useful_info\n    : general_list\n", grammar)
                self.assertNotIn("status_value", grammar)
                self.assertNotIn("info_items", grammar)
                parse = self.compile_parser()
                for text in (
                    "fof(axiom,axiom,definition(status)).",
                    "fof(a,axiom,$true).",
                    "fof(a,axiom,$distinct(a,b)).",
                    "tff(a,type,t << $int).",
                    "thf(a,type,f:!>[A:$tType]:(A > $o)).",
                    "fof(a,plain,p,inference(r,[],[b:[bind(X,$fot(a))]])).",
                ):
                    with self.subTest(accepted=text):
                        parse(text)
                for text in (
                    "fof(a,custom,p).",
                    "fof(a,axiom,$other(a)).",
                    "fof(a,axiom,$true(a)).",
                    'tff(a,type,"t" << $int).',
                    "fof(a,plain,p,inference(r,[status(thm)],[b])).",
                    "fof(a,axiom,p). trailing",
                ):
                    with self.subTest(rejected=text), self.assertRaises(converter.ConversionError):
                        parse(text)


if __name__ == "__main__":
    unittest.main()
