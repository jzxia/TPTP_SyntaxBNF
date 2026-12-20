"""Tests for the metagrammar-driven BNF to ANTLR converter."""

from BNFMetaGrammar.BNF2ANTLR.bnf2antlr_meta import REPOSITORY_ROOT


# Pass an explicit fixture to the converter when several versions coexist.
SYNTAX_BNF_FILES = sorted(path for path in REPOSITORY_ROOT.glob("SyntaxBNF-v*") if path.is_file())
SAMPLE_BNF = SYNTAX_BNF_FILES[-1]
