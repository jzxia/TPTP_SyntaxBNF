# Third-party acknowledgements and licenses

## EPFL GrammarComparison

The optional ANTLR postprocessor uses GrammarComparison from EPFL's Laboratory
for Automated Reasoning and Analysis to prove equivalence of grammar rewrites.
The documented verifier build uses GrammarComparison revision
`8a1188a8d709b2b9a4e9390489b258d0287a0519`, which EPFL distributes under the
MIT license.
[Upstream source](https://github.com/epfl-lara/GrammarComparison/tree/8a1188a8d709b2b9a4e9390489b258d0287a0519)
[Upstream license](https://github.com/epfl-lara/GrammarComparison/blob/8a1188a8d709b2b9a4e9390489b258d0287a0519/LICENSE)
[License copy](GrammarComparison-LICENSE.txt)

GrammarComparison is described in *Automating Grammar Comparison* by
Ravichandhran Madhavan, Mikaël Mayer, Sumit Gulwani, and Viktor Kuncak,
OOPSLA 2015, pp. 183–200. [Paper](https://doi.org/10.1145/2814270.2814304)

## ANTLR and verifier libraries

The metagrammar and converter use the ANTLR 4.13.2 tool and Python runtime.
The verifier JAR also includes the Java libraries listed below.

| Component | License and notices |
| --- | --- |
| ANTLR 4.13.2 tool and runtimes | [BSD-3-Clause](ANTLR4-LICENSE.txt) · [Upstream license](https://github.com/antlr/antlr4/blob/4.13.2/LICENSE.txt) |
| ANTLR 3.5.3 Java runtime | [BSD-3-Clause source notices](ANTLR3-LICENSE.txt) · [Release sources](https://repo.maven.apache.org/maven2/org/antlr/antlr-runtime/3.5.3/antlr-runtime-3.5.3-sources.jar) |
| StringTemplate 4.3.4 | [BSD-3-Clause](StringTemplate4-LICENSE.txt) · [Upstream license](https://github.com/antlr/stringtemplate4/blob/ST4-4.3.4/LICENSE.txt) |
| abego TreeLayout 1.0.3 | [BSD-3-Clause](abego-TreeLayout-LICENSE.txt) · [Release sources](https://repo.maven.apache.org/maven2/org/abego/treelayout/org.abego.treelayout.core/1.0.3/org.abego.treelayout.core-1.0.3-sources.jar) |
| Apache Commons Lang 2.6 | [Apache-2.0](Apache-2.0.txt) · [Commons Lang notice](Apache-Commons-Lang-NOTICE.txt) |
| Scala standard library and reflection 2.12.20 | [Apache-2.0](Apache-2.0.txt) · [Scala notice](Scala-NOTICE.txt) |
| Scala Parser Combinators 1.1.2 | [Apache-2.0](Apache-2.0.txt) · [Parser Combinators notice](Scala-Parser-Combinators-NOTICE.txt) |
| Scala XML 2.3.0 | [Apache-2.0](Apache-2.0.txt) · [Scala XML notice](Scala-XML-NOTICE.txt) |
| Scalactic 3.0.4 | [Apache-2.0](Apache-2.0.txt) · [ScalaTest and Scalactic notice](Scalactic-NOTICE.txt) |
