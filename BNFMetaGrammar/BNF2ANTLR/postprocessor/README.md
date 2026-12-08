# Automatic ANTLR grammar factoring

The postprocessor finds common parser prefixes in the combined ANTLR grammar
emitted by `bnf2antlr_meta.py`. It factors explicit alternatives, exposes
shared prefixes through rule calls, and can turn homogeneous left-recursive
lists into repetitions. Each accepted edit requires an equivalence proof from
EPFL GrammarComparison. The resulting grammar works with stock ANTLR 4.13.2.

## Build the verifier

Use Git, Bash, Scala CLI, and JDK 17 or later. From the repository root, build
the bridge against the pinned GrammarComparison revision.

```sh
work=$(mktemp -d)
postprocessor=BNFMetaGrammar/BNF2ANTLR/postprocessor
git clone https://github.com/epfl-lara/GrammarComparison.git "$work/GrammarComparison"
git -C "$work/GrammarComparison" checkout --detach 8a1188a8d709b2b9a4e9390489b258d0287a0519
bash "$postprocessor/build_verifier.sh" "$work/GrammarComparison" "$work/epfl.jar"
export BNF2ANTLR_EPFL_JAR="$work/epfl.jar"
```

Running the postprocessor or replaying proofs requires Python 3.9 or later and
the JDK.
Both commands accept `--verifier-jar` to override `BNF2ANTLR_EPFL_JAR` and
`--antlr-jar` to select an ANTLR JAR. The default ANTLR JAR is the repository
copy. The converter requires Python 3.10 or later and the runtime in
[`requirements.txt`](../requirements.txt).

Use a JAR built with version 2 of `VerifyRewrite`. Rebuild previously packaged
version 1 JARs with the command above.

## Factor a grammar

Add `--factor` to the converter command. Use `--proof-log` to save a replayable
record of the edits.

```sh
python3 BNFMetaGrammar/BNF2ANTLR/bnf2antlr_meta.py --factor \
  -o "$work/factored/TPTP.g4" --proof-log "$work/factored/TPTP.proof.jsonl"
```

To factor an existing grammar, use `factor.py` with the same filename in a
separate output directory.

```sh
python3 "$postprocessor/factor.py" \
  BNFMetaGrammar/ANTLRGrammar/converted_by_meta/TPTP.g4 \
  -o "$work/factored/TPTP.g4" --proof-log "$work/factored/TPTP.proof.jsonl"
```

The default pass scans parser rules in source order and can revisit a rule
when an edit exposes another prefix. To focus on specific rules, repeat
`--rule RULE` or use `--rule RULE=PREFIX` with a parser rule as the prefix.
`--proof-timeout` sets the per-comparison budget (eight seconds by default).
During a whole-grammar pass, proposals for a rule share that budget plus
three seconds for startup. The time budget can affect which edits are reached.

The bridge starts with EPFL proof search with testcase simplification disabled.
If EPFL returns an inconclusive result and time remains, the bridge retries
with the testcase heuristic enabled. The first search gets half the interval
rounded down, with a minimum of one second. Both searches share the configured
budget, and Python enforces the existing wall-clock deadline.

With the previous lexer check, two alternating runs of
`bnf2antlr_meta.py --factor --proof-log` on `SyntaxBNF-v10.0.0.2` at `bc4955e`
gave the following wall-clock times.
The runs used JDK 25 on a Ryzen 5 7530U under WSL2 and included conversion,
verification, and ANTLR's lexer and vocabulary checks.

| Verifier bridge | Run 1 | Run 2 | Accepted edits |
| --- | ---: | ---: | ---: |
| Version 1 | 74.66 s | 77.39 s | 79 |
| Version 2 | 36.39 s | 39.12 s | 86 |

Version 2 proved all six formerly inconclusive comparisons on their recorded
inputs. In the full scan it proved the two atomic-prefix proposals and the
tuple-prefix proposal for `tff_term`. Each accepted edit changes the rule
used to generate subsequent proposals, so the other alternatives are
superseded in that scan. Both version 2 runs produced identical output and
proof logs. [Original comparison inputs](evaluation/rejected.json)

The grammar reader uses ANTLR's own AST. It supports the parser syntax
emitted by the converter and rejects constructs such as grammar imports,
parser actions, semantic predicates, and labeled alternatives. Rules with
comments in their bodies are skipped to preserve the comments.

## What the checks cover

EPFL compares the original and proposed rule as local context-free grammars.
The comparison includes definitions used to unfold or fold alternatives.
Calls outside that region are represented by shared symbols, so an equivalent
local expansion can reuse the same subtrees at those positions. A fresh end
marker makes an empty derivation observable. A proposal without a positive
proof is skipped.

Before publishing, the postprocessor reparses the output and compares the
rule structure with the verified edits. It also compiles both grammars with
ANTLR to check that tokenization is equivalent. Numeric token IDs may change.
The check compares the ordered explicit lexer rules and the groups of names
and literals that share a token type. It preserves the relative priority of
implicit literals that decode to the same text, and requires stable numbers
when lexer code or grammar references can depend on them. Generate and use
the lexer and parser as a pair from the same grammar.

With this check the `thf_formula` rewrite passes EPFL. It moves the implicit
`':'` token from ID 16 to ID 12 and shifts the IDs for `'&'`, `'@'`, `'['`,
and `']'` by one. The regenerated JavaScript parser accepted 123 TPTP files
and eight focused THF examples. The token streams agreed on token aliases,
text, channels, and source positions after accounting for the new IDs.

Each output file is replaced atomically. Factoring preserves syntactic
acceptance through EOF. Parse tree shape and error diagnostics can change.

## Replay the checked-in grammar

The checked-in [optimized grammar](../../ANTLRGrammar/converted_by_meta/TPTP_optimized.g4)
has 87 verified edits in its [proof log](../../ANTLRGrammar/converted_by_meta/TPTP_optimized.proof.jsonl).
Generate a baseline under the same grammar name so ANTLR embeds the same
class and file names in both lexers.

```sh
python3 BNFMetaGrammar/BNF2ANTLR/bnf2antlr_meta.py \
  --output-grammar-name TPTP_optimized -o "$work/baseline/TPTP_optimized.g4"
python3 "$postprocessor/verify_factoring.py" \
  "$work/baseline/TPTP_optimized.g4" \
  BNFMetaGrammar/ANTLRGrammar/converted_by_meta/TPTP_optimized.g4 \
  BNFMetaGrammar/ANTLRGrammar/converted_by_meta/TPTP_optimized.proof.jsonl
```

Replay checks the recorded edits in order, then checks the final grammar
and lexer artifacts. It exits with an error if a proof fails, times out,
or returns an inconclusive result. Its default per-comparison budget is
30 seconds.

Run the postprocessor regression tests with the converter's Python runtime
installed and `BNF2ANTLR_EPFL_JAR` set.

```sh
python3 -m unittest discover -s BNFMetaGrammar/BNF2ANTLR/postprocessor -v
```

The [evaluation](evaluation/README.md) records skipped proposals and measurements
from the VS Code language server.
