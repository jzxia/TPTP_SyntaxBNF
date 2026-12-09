# Automatic ANTLR grammar optimization

The postprocessor optimizes the parser rules in the combined ANTLR grammar
emitted by `bnf2antlr_meta.py`. EPFL GrammarComparison proves prefix and list
rewrites. Alias inlining substitutes a rule's sole symbol at each call site.
The resulting grammar works with stock ANTLR 4.13.2.

## Rewrite strategies

- **Factor explicit prefixes.** Rewrite alternatives such as `A B | A C` as
  `A (B | C)`. If one alternative ends at the common prefix, make the suffix
  optional, as in `A | A B` becoming `A (B)?`. This also applies inside EBNF
  groups and collapses duplicate alternatives with the same prefix.
- **Factor prefixes shared through rule calls.** Expand leading rule calls
  when they hide a common prefix. The postprocessor can also fold a complete
  set of alternatives back into an existing named rule to expose that rule
  as a prefix. The proof includes the definitions used in either direction.
  This is how the pass factors the overlapping THF and TFF formula heads.
- **Convert left-recursive lists and chains into loops.** Rewrite
  `item | R sep item` in rule `R` as `item (sep item)*`, as in
  `cnf_disjunction`. Use `+` when the base alternative already contains the
  first repetition, as in the homogeneous connective chains.
- **Convert right-recursive lists and chains into loops.** Rewrite
  `item | item sep R` or `item (sep R)?` as `item (sep item)*`. For
  `item sep item | item sep R`, use `item (sep item)+`, as in
  `thf_mapping_type`. ANTLR can consume the list in one invocation of the
  rule, which avoids stack growth with the length of a variable or argument
  list. When building a type AST from the flattened mapping chain, associate
  the arrows to the right.

Every repetition introduced by these strategies must consume input. For
recursive rewrites, the proof compares the recursive rule directly with the
loop and treats unchanged element and separator rules as shared symbols.

After rewriting and inlining, the postprocessor follows parser rule references
from `tptp_file` and any protected semantic rules. It comments out unreachable
parser rules in place, including after focused scans. Declarations removed by
alias inlining get the comment `Parser alias inlined during optimization.`
When inlining or pruning would drop an implicit token or change its priority,
the postprocessor declares the implicit literals as lexer rules to preserve
tokenization. The final pass removes grammar comments by default.

## Checked-in TPTP grammar

The checked-in grammar uses the default whole-grammar pass on
`SyntaxBNF-v10.0.0.2`. The proof log records 88 EPFL-verified rewrites. Alias
inlining removes 35 alias declarations, and 152 parser rules remain active.
Use `--preserve-comments` when generating the grammar to include the 66
`:==` restriction comments and the annotations for removed rules.

### Earlier run without alias inlining

The earlier whole-grammar run used the configuration now available with
`--no-inline-aliases`. The following counts cover the 67 rules rewritten
in both runs. A rule can receive several edits.

| Strategy | Proposed | Accepted |
| --- | ---: | ---: |
| Factor explicit prefixes | 19 | 19 |
| Factor prefixes shared through rule calls | 43 | 43 |
| Convert left-recursive lists and chains | 11 | 11 |
| Convert right-recursive lists and chains | 15 | 15 |
| **Total** | **88** | **88** |

The right-recursive rewrites cover 14 comma-separated lists and the THF
mapping-type chain. They replace earlier prefix-only edits on those same
rules. The CNF disjunction loop accounts for one additional edit in that
run. The final pass comments out 43 unreachable parser rules,
leaving 187 active.

### VS Code syntax checks on the earlier run

On the extension's `tptp/parseWithAntlr` request, the 4.2 MB corpus problem
`HWV064+1.p` overflowed the parser stack on its 32,896-variable list before
the loop rewrite. The regenerated parser checked it in a median of 1.01 s
with zero syntax errors. Both test builds used the same period guard in the
live validator. [Language server harness](evaluation/benchmark.mjs)

A synthetic THF type with 32,768 arrows also went from a stack overflow to
a successful parse. On the 4.0 MB CNF problem `SYN816-1.p`, the median
syntax-check time went from 0.96 s to 0.85 s across three runs per variant.
Rebenchmarking the hand-tuned THF and TFF formula rewrites against that
generic pass gave mixed timings across `ITP290^1.p`,
`ITP232_3.p`, and `SWW766_1.p`. The earlier formula lookahead gains are
covered by the prefix rewrites in the generic pass.

## Build the verifier

Use Git, Bash, Scala CLI, and JDK 17 or later. From the repository root, build
the bridge against the pinned GrammarComparison revision.

The verifier JAR includes GrammarComparison's MIT license and the other
bundled dependencies' license notices. The source and paper are credited in
the [third-party notices](../../third-party/THIRD_PARTY_NOTICES.md).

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

These options apply to the standalone postprocessor and the converter's
`--factor` option.

- **`--inline-aliases`** replaces calls to single-symbol parser rules such as
  `constant : functor`, where the symbol can be a parser rule, token, or literal.
  It follows alias chains and inlines calls inside EBNF groups. The entry rule
  stays available. This pass is enabled by default. Use `--no-inline-aliases`
  to disable it.
- **`--preserve-semantic-rules`** is opt-in. It finds parser rule names on either
  side of `:==` restrictions emitted as comments. It preserves those rules' definitions
  and retains them and their dependencies during pruning. Factoring and alias
  inlining keep their immediate caller contexts as named rules. The verifier
  compares calls to protected contexts as shared symbols, so prefix factoring
  and list rewrites can still operate around them. Prefix factoring preserves
  alternative order when there are protected contexts. Start with the raw
  grammar to preserve the contexts defined by the converter.
- **`--preserve-comments`** keeps ANTLR grammar comments in the optimized output,
  including `:==` restrictions and annotations for removed rules. Semantic rule
  protection reads the input comments in either output mode.

The default pass scans parser rules in source order and can revisit a rule
when an edit exposes another rewrite. To focus on specific rules, repeat
`--rule RULE` or use `--rule RULE=PREFIX` with a parser rule as the prefix.
With a focused scan, alias inlining updates calls in the selected rules.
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
comments in their bodies are skipped during rewriting. Comment removal runs
after those decisions.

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
acceptance through EOF. Parse tree structure outside the protected contexts
and error diagnostics can change.

## Replay the checked-in grammar

The checked-in [optimized grammar](../../ANTLRGrammar/converted_by_meta/TPTP_optimized.g4)
has 88 EPFL-verified edits in its [proof log](../../ANTLRGrammar/converted_by_meta/TPTP_optimized.proof.jsonl).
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

Replay checks the recorded EPFL edits in order. Version 3 logs record the
optimization options so replay can apply the same semantic protection, alias
substitution, and reachability rules before checking the final grammar and
lexer artifacts. Replay also accepts version 1 and 2 logs.
It exits with an error if a proof fails, times out,
or returns an inconclusive result. Its default per-comparison budget is
30 seconds.

Run the postprocessor regression tests with the converter's Python runtime
installed and `BNF2ANTLR_EPFL_JAR` set.

```sh
python3 -m unittest discover -s BNFMetaGrammar/BNF2ANTLR/postprocessor -v
```

The [evaluation](evaluation/README.md) records skipped proposals and measurements
from the VS Code language server.
