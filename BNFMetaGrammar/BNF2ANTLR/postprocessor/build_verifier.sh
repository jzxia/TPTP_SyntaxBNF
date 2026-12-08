#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
    echo "Usage: bash build_verifier.sh GRAMMARCOMPARISON_CHECKOUT OUTPUT.jar" >&2
    exit 2
fi

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd -- "$here/../../.." && pwd)
epfl=$(cd -- "$1" && pwd)

scala-cli --power package --assembly --preamble=false --server=false \
    --scala 2.12.20 --repository https://repo.maven.apache.org/maven2 \
    --dependency commons-lang:commons-lang:2.6 \
    --dependency org.scalactic:scalactic_2.12:3.0.4 \
    --dependency org.scala-lang.modules:scala-parser-combinators_2.12:1.1.2 \
    --dependency org.scala-lang.modules:scala-xml_2.12:2.3.0 \
    --jar "$repo/ANTLRParsers/antlr-4.13.2-complete.jar" \
    --resource-dir "$repo/BNFMetaGrammar/third-party" \
    --main-class VerifyRewrite --output "$2" \
    "$epfl/src/main/scala" "$here/VerifyRewrite.scala"
