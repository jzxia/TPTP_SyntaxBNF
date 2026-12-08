# TPTP postprocessor and VS Code parser evaluation

These measurements use the [79-edit reference grammar](reference/TPTP_optimized.g4)
produced by the version 1 bridge.

The grammar regenerated from the pulled BNF uses the mandatory parentheses for a mapping type
inside a quantified TFF monotype. Automatic factoring makes the VS Code extension's on-demand
syntax check much faster on several real problems. The result still needs work on THF lookahead
and wide lists for large-file use. Live diagnostics have a bottleneck in the language server
that a grammar change alone cannot address.

## Proposals skipped by the default scan

The scan from `SyntaxBNF-v10.0.0.2` at `bc4955e` logged 86 attempts. It accepted 79 edits and
skipped seven.
[rejected.json](rejected.json) records the exact before and after rules, unfolded dependencies,
and local proof grammars where applicable. The default scan allows eight seconds of proof time
and shares an eleven-second wall-clock budget across attempts on a rule. The isolated retries
below gave each proposal its own JVM and full budget. The reference proof log replayed
successfully across 46 distinct comparisons, and the eight postprocessor tests passed.
[Proof log](reference/TPTP_optimized.proof.jsonl)

| Rule | Shared prefix | Default scan | Isolated, 30 s with testcase heuristic | Isolated, 8 s without testcase heuristic |
| --- | --- | --- | --- | --- |
| `thf_logic_formula` | `thf_atomic_formula` | Unknown | Timer expired | Equivalent in 1.11 s |
| `thf_logic_formula` | `thf_unitary_formula` | Wall timeout | Equivalent in 3.96 s | Equivalent in 0.77 s |
| `tff_logic_formula` | `tff_atomic_formula` | Unknown | Equivalent in 23.92 s | Equivalent in 1.13 s |
| `tff_logic_formula` | `txf_tuple` | Wall timeout | Equivalent in 11.24 s | Equivalent in 0.97 s |
| `tff_term` | `txf_tuple` | Unknown | Timer expired | Equivalent in 2.30 s |
| `tff_term` | `defined_term` | Wall timeout | Timer expired | Equivalent in 2.09 s |
| `thf_formula` | `typeable_atom` | Implicit token order guard | — | — |

Five isolated comparisons with the default testcase heuristic expired EPFL's internal
eight-second timer. The remaining `thf_unitary_formula` comparison proved equivalent in 2.76 s
with its own eight-second budget. The postprocessor maps an EPFL `None` to `unknown`. It reports
`timeout` when Python terminates the JVM, which can happen earlier for a later attempt on the
same rule.
EPFL can retry an inconclusive subproof with the testcase heuristic disabled, but that retry
shares its existing timer. Starting with the heuristic disabled proved all six original
comparisons. The proposed follow-up for the verifier is to try proof search without testcase
simplification first, with a budgeted fallback. The experiment covered these six comparisons.
[Pinned EPFL implementation](https://github.com/epfl-lara/GrammarComparison/blob/8a1188a8d709b2b9a4e9390489b258d0287a0519/src/main/scala/grammarcomp/equivalence/EquivalenceVerifier.scala)

The `thf_formula` proposal moves the first use of `':'` ahead of `'&'`, `'@'`, `'['`, and `']'`.
ANTLR assigns implicit token IDs in that order, so the previous check skipped the candidate
before EPFL. The current postprocessor compares tokenization up to numeric IDs, and the
rewrite passes EPFL in the current pipeline. [Postprocessor checks](../README.md#what-the-checks-cover)

## Grammar inspection and candidate rewrites

- `tptp_file` already uses a loop followed by EOF. The automatic pass also loops over homogeneous
  connective chains. Several expanded rules, including `thf_binary_formula` and
  `tff_binary_formula`, are unreachable from `tptp_file` after factoring. The active THF
  `thf_logic_formula` still makes ANTLR predict among alternatives that share long prefixes.
  On `ITP290^1.p`, a separate run with JavaScript prediction instrumentation attributed
  7.98 s of a 9.02 s parse to the main adaptive decision in that rule.
- Consume the common THF formula head before choosing a logical, type, definition, or
  sequent suffix. Keep mapping/product/union suffixes on their original unitary heads, and keep
  the sequent suffix on tuples. This retains the restrictions on unparenthesized mixed or
  repeated nonassociative connectives.
- Turn 14 instances of `R : item (',' R)?` into `R : item (',' item)*`, including
  FOF variables and arguments, typed variable lists, and include selections. The required first
  item and the comma before every further item are preserved. The longest variable list in
  `HWV064+1.p` has 32,896 entries. Its existing generated parser overflows in
  `fof_variable_list` even with parse trees disabled.
- Consume the shared TFF head before choosing equality, definition, sequent, or logic
  suffixes. Require a suffix for numbers and tuples when they are used as formulas, and allow
  them as terms. Retain the atomic left-hand side of a TFF definition.

[proposals.py](proposals.py) builds each variant and checks ANTLR's generated lexer and token
files against the matching baseline. EPFL with the testcase heuristic disabled proved the
14 list rewrites and both THF rewrites. It returned `Some(false)` for the two larger TFF
comparisons at a derived inclusion check without an input witness. Expanding the named
acyclic helpers, distributing finite choices, and keeping repetitions over the same bodies
gave exactly equal local patterns in [proof_inputs.py](proof_inputs.py). This produced 272
patterns for `tff_logic_formula` and 274 for `tff_term`. The TFF candidate has that
independent structural check and the differential tests below.

## Compatibility with the shipped extension

The extension checkout at `4b12000` ships a TFF-focused optimization built from
`SyntaxBNF-v10.0.0.1`. Upstream commit `8a2ce94` restored mandatory parentheses around
the mapping type in [`tff_monotype`](../../../../SyntaxBNF-v10.0.0.2). The shipped, fresh raw,
automatic, and proposed parsers accept the first example below and reject the second.

```tptp
tff(n,type,f: !>[A:$tType] : (A > $o)).
tff(n,type,f: !>[A:$tType] : A > $o).
```

The regenerated grammar retains the parenthesized `tff_monotype` rule directly. The old
proof-log entry for the unparenthesized rule dropped out of the automatic scan. The shipped,
automatic, and proposed parsers accepted all 213 statements in the local expanded
`ITP006_7.p`.

The raw, automatic, and proposed JavaScript parsers accepted all 120 files in a deterministic
sample from TPTP v9.2.1. They matched the expected outcome on 27 targeted positive and
negative examples, including the mapping-type examples above. The goal of the comparison was
acceptance through EOF. A rewrite can change error recovery and diagnostic wording.
[Validation results](validation.jsonl)

## Language server measurements

The harness compiles the extension's TypeScript server in a temporary directory and uses its
Node IPC transport. It sends `didOpen`, waits for the existing live diagnostics, requests
formula ranges, and calls the same `tptp/parseWithAntlr` request as the **S** button. The
syntax timing starts with that last request and includes the worker's startup, module imports,
lexing, parsing, and diagnostics. Each trial uses a fresh server and parser worker. Measurements
below are medians of three trials where the request completed. A timeout ends that file and
variant's trials. Includes are parsed as directives in the opened document. The `.ax` sample
was opened with the TPTP language ID.

The test ran on Node 24.12.0 and ANTLR 4.13.2 on a Ryzen 5 7530U under WSL2. The shipped arm
uses the vendored parser. Raw, automatic, and proposed use the same current BNF and the
JavaScript target with listener generation disabled. The server sets `buildParseTrees = false`
for every arm. This exercise covers the actual LSP request and worker through IPC.

The **S** command launches the ANTLR worker. Live diagnostics run the handwritten
`TPTPValidator` on every document change, and a debounced index lexes the document for
formula ranges. The parser grammar affects the command latency. The live validator scanned
the entire accumulated formula after each nonempty continuation line. The
[live-validator patch](live-validator.patch) defers that scan until the trimmed line ends
with a period, the same condition the accumulated buffer needs to complete a statement.
This preserves the existing completeness test and diagnostic checks. The guarded stage was
used in the `live-*` runs.

The patch includes context from the TPTP+ server at `4b12000`.
[Extension source](https://github.com/TPTPWorld/VSCodeExtension)
[TPTP+ MIT license](TPTPlus-LICENSE.txt)

| File | Shipped | Raw | Automatic | Proposed |
| --- | ---: | ---: | ---: | ---: |
| `DAT334_19.p` | 0.21 s | 0.78 s | 0.21 s | 0.20 s |
| `test3.s` | 0.19 s | 0.18 s | 0.16 s | 0.16 s |
| `ITP020^5.p` | >5 s | >5 s | 0.49 s | 0.23 s |
| `ITP047^4.ax` | >5 s | >5 s | 1.29 s | 0.26 s |
| `SEU774^1.p` | >5 s | >5 s | 3.07 s | 0.47 s |
| `ITP006_7.p` | 0.45 s | >5 s | 0.39 s | 0.31 s |
| `SCT166+1.p` | 3.98 s | 3.94 s | 0.22 s | 0.24 s |
| `ITP232_3.p` | 2.02 s, 5 errors | >7 s | 1.75 s, 5 errors | 0.93 s, 5 errors |
| `SYN816-1.p` | 0.94 s | 0.93 s | 0.91 s | 0.83 s |
| `ITP290^1.p` | >12 s | >12 s | 8.12 s | 0.86 s |
| `HWV064+1.p` | Open >5 s | Open >5 s | Open >5 s | Open >5 s |
| `SWW766_1.p` | Open >5 s | Open >5 s | Open >5 s | Open >5 s |

The 4.1 MB THF problem `ITP290^1.p` has 11,448 statements. The proposed grammar reduced
median peak server RSS, including the range index and parser worker, from 1,044 to 481 MiB
there. A run with the THF rewrite alone reduced the syntax check from 8.01 s to 0.89 s.
The small TFF problem, CNF problem, and solution fixture saw modest changes from the
automatic grammar.

With the period guard, the 4.2 MB `HWV064+1.p` published live diagnostics in about 0.15 s
and returned its formula ranges in about 0.42 s. The automatic grammar then failed with
a stack overflow, while the list rewrite alone completed the syntax check in 0.88 s.
The list variant reached EOF with zero errors across all three trials.

The guard also brought live diagnostics on the 7.0 MB `SWW766_1.p` to 0.16 s. From that
point the TFF rewrite alone reduced the command time from 0.68 s to 0.61 s. It had a
larger effect on `ITP232_3.p`, reducing the command time from 1.45 s to 0.82 s.
Both variants reported five diagnostics there.

The edit probe removes the period from the middle statement. On `SEU774^1.p`, the fresh
syntax check after that edit took 2.31 s with automatic factoring and 0.33 s with the
proposed grammar. Both reported one syntax error. On `ITP232_3.p`, the five diagnostics
already appear in the shipped parser. The first points to the same `!=` token after
the rewrites, with different recovery wording. [Per-trial measurements](measurements.jsonl)

For editing, the THF and list rewrites are the priority grammar changes. The period guard
addresses the separate live-validator bottleneck. For on-change ANTLR diagnostics on large
documents, use document versions and a worker to validate changed statements, with a
whole-document fallback when an edit invalidates statement or lexer boundaries. The current
formula-range index and ANTLR request still scan the entire open document.

## Reproduce

Run from the SyntaxBNF checkout root with ANTLR and the pinned verifier from the
[postprocessor README](../README.md). Use a Python environment with the converter's
dependencies and point `BNF2ANTLR_EPFL_JAR` at the built bridge.

```sh
work=$(mktemp -d)
post=BNFMetaGrammar/BNF2ANTLR/postprocessor
study="$post/evaluation"
python3 BNFMetaGrammar/BNF2ANTLR/bnf2antlr_meta.py SyntaxBNF-v10.0.0.2 \
  --output-grammar-name TPTP_optimized -o "$work/baseline/TPTP_optimized.g4"
mkdir "$work/fresh"
cp "$study/reference/TPTP_optimized.g4" "$work/fresh/"
python3 "$post/verify_factoring.py" "$work/baseline/TPTP_optimized.g4" \
  "$work/fresh/TPTP_optimized.g4" "$study/reference/TPTP_optimized.proof.jsonl"
for variant in lists thf tff; do
  python3 "$study/proposals.py" "$work/fresh/TPTP_optimized.g4" \
    "$work/$variant/TPTP_optimized.g4" "$variant"
done
python3 "$study/proposals.py" "$work/fresh/TPTP_optimized.g4" \
  "$work/all/TPTP_optimized.g4" lists thf tff
python3 "$study/proof_inputs.py" "$work/fresh/TPTP_optimized.g4" \
  "$work/all/TPTP_optimized.g4" "$work/proofs"
```

Save the two `epfl` strings in each rejection record as `.gram` files for the original
comparisons. [InspectProof.scala](InspectProof.scala) accepts the before and after paths,
a timeout in seconds, and a boolean for the testcase heuristic. Compile it against the
verifier JAR with Scala 2.12.20. The evaluation used a 512 MiB JVM heap and an 8 MiB stack,
matching the postprocessor. With Scala CLI, run the compiler and probe together.

```sh
scala-cli run --server=false --scala 2.12.20 --jar "$BNF2ANTLR_EPFL_JAR" \
  --java-opt -Xmx512m --java-opt -Xss8m \
  "$study/InspectProof.scala" -- before.gram after.gram 8 false
```

Stage temporary copies of the compiler output and language server. The extension checkout
needs its usual `server/node_modules` installed.

```sh
tptp="$HOME/_TPTP"
bash "$study/stage_lsp.sh" "$work" "$tptp/tptp_ide/tptplus"
node "$study/benchmark.mjs" "$work/lsp" "$tptp" "$study/cases.json" \
  3 shipped raw automatic all
node "$study/validate.mjs" "$work/lsp" "$tptp/TPTP-v9.2.1"
```

To rerun the attribution batches, pass a JSON array with the relevant
[case records](cases.json). The variant lists
were `live-automatic live-lists live-all` for `HWV064+1.p`, `automatic thf` for
`SEU774^1.p` and `ITP290^1.p`, `automatic tff` for `ITP232_3.p`, and
`live-automatic live-tff live-all` for `SWW766_1.p`.
