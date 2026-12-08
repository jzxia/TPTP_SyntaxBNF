#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
    echo "Usage: bash stage_lsp.sh WORK TPTPLUS_DIRECTORY" >&2
    exit 2
fi

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd -- "$here/../../../.." && pwd)
work=$(realpath "$1")
tptplus=$(realpath "$2")
lsp="$work/lsp"
jar="$repo/ANTLRParsers/antlr-4.13.2-complete.jar"

mkdir "$lsp"
mkdir -p "$lsp/build/server"
cp -r "$tptplus/server/src" "$tptplus/server/tsconfig.json" "$lsp/build/server"
cp -r "$tptplus/protocol" "$lsp/build"
ln -s "$tptplus/server/node_modules" "$lsp/build/server/node_modules"
node "$tptplus/server/node_modules/typescript/bin/tsc" -p "$lsp/build/server/tsconfig.json"

for variant in shipped raw automatic lists thf tff all; do
    server="$lsp/$variant/server"
    vendor="$server/parser/vendor/tptp-antlr"
    mkdir -p "$vendor/optimized"
    cp -r "$lsp/build/server/out" "$server"
    cp "$tptplus/server/package.json" "$server"
    ln -s "$tptplus/server/node_modules" "$server/node_modules"
    cp "$tptplus/server/parser/vendor/tptp-antlr/package.json" "$vendor"
    case "$variant" in
        shipped)
            cp "$tptplus/server/parser/vendor/tptp-antlr/optimized/"*.js "$vendor/optimized"
            continue
            ;;
        raw) source="$work/baseline" ;;
        automatic) source="$work/fresh" ;;
        *) source="$work/$variant" ;;
    esac
    generated="$lsp/$variant/generated"
    java -XX:-UsePerfData -jar "$jar" -Dlanguage=JavaScript -no-listener -o "$generated" \
        -Xexact-output-dir "$source/TPTP_optimized.g4"
    cp "$generated/TPTP_optimizedLexer.js" "$vendor/optimized/TPTPLexer.js"
    cp "$generated/TPTP_optimizedParser.js" "$vendor/optimized/TPTPParser.js"
done

# Compile the live-validator change separately for the attribution runs.
patch "$lsp/build/server/src/server.ts" -i "$here/live-validator.patch"
node "$tptplus/server/node_modules/typescript/bin/tsc" -p "$lsp/build/server/tsconfig.json"
for variant in automatic lists tff all; do
    cp -r "$lsp/$variant" "$lsp/live-$variant"
    cp -r "$lsp/build/server/out/." "$lsp/live-$variant/server/out"
done
