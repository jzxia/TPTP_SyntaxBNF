// Compare syntax acceptance on a deterministic sample and targeted edge cases.
import { createHash } from 'node:crypto';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';

const [build, corpus] = process.argv.slice(2);
if (!build || !corpus) throw new Error('Usage: node validate.mjs BUILD TPTP_V9_2_1');
const require = createRequire(import.meta.url);
const parsers = Object.fromEntries(['shipped', 'raw', 'automatic', 'all'].map(variant => [
  variant, require(path.resolve(build, variant, 'server/out/parser/tptpAntlrParser.js')).parseTptpDocument,
]));

const focused = [
  ['thf-connective-term', 'thf(a,axiom,((~) @ p)).', true],
  ['thf-negation-in-parentheses', 'thf(a,axiom,(~ p)).', true],
  ['thf-definition', 'thf(a,axiom,f == (^ [X:$i] : X)).', true],
  ['thf-binary-type', 'thf(a,axiom,($i > $i > $o)).', true],
  ['thf-product', 'thf(a,axiom,($i * $i * $o)).', true],
  ['thf-union', 'thf(a,axiom,($i + $i + $o)).', true],
  ['thf-sequent', 'thf(a,axiom,[p,q] --> [q]).', true],
  ['thf-tuple-definition', 'thf(a,axiom,[] == [p]).', true],
  ['thf-sequent-without-parentheses', 'thf(a,axiom,[p] --> [q] & r).', false],
  ['thf-mixed-connectives', 'thf(a,axiom,p & q | r).', false],
  ['thf-chained-implications', 'thf(a,axiom,p => q => r).', false],
  ['tff-definition', 'tff(a,axiom,f == [1, a]).', true],
  ['tff-tuple-equality', 'tff(a,axiom,[1] = [2] & p).', true],
  ['tff-nested-sequent', 'tff(a,axiom,([p] --> [q]) & r).', true],
  ['tff-sequent-without-parentheses', 'tff(a,axiom,[p] --> [q] & r).', false],
  ['tff-tuple-as-argument', 'tff(a,axiom,p([1], f(2), 3)).', true],
  ['tff-standalone-number', 'tff(a,axiom,1).', false],
  ['tff-numeric-equality', 'tff(a,axiom,1 = 2).', true],
  ['tff-tuple-definition', 'tff(a,axiom,[1] == [2]).', false],
  ['tff-double-comma', 'tff(a,axiom,f(a,b,,c)).', false],
  ['tff-left-unary-equality', 'tff(a,axiom,~p = q).', false],
  ['fof-variable-list', 'fof(a,axiom,! [X,Y] : p(X,Y)).', true],
  ['fof-variable-list-trailing-comma', 'fof(a,axiom,! [X,] : p(X)).', false],
  ['include-selection', "include('Axioms/F.ax', [a,b]).", true],
  ['include-selection-trailing-comma', "include('Axioms/F.ax', [a,]).", false],
  ['parenthesized-mapping-monotype', 'tff(n,type,f: !>[A:$tType] : (A > $o)).', true, true],
  ['unparenthesized-mapping-monotype', 'tff(n,type,f: !>[A:$tType] : A > $o).', false, true],
];

let failed = false;
for (const [name, text, expected, testShipped] of focused) {
  const variants = testShipped ? Object.keys(parsers) : ['raw', 'automatic', 'all'];
  const outcomes = {};
  for (const variant of variants) {
    const result = await parsers[variant](text);
    outcomes[variant] = result.ok;
    if (result.diagnostics[0]?.message.startsWith('Unable to run') || result.ok !== expected) failed = true;
  }
  console.log(JSON.stringify({ name, expected, outcomes }));
}

const problems = path.resolve(corpus, 'Problems');
const files = readdirSync(problems, { recursive: true })
  .filter(file => /[+_^\-].*\.p$/.test(file))
  .map(file => [createHash('sha256').update(file).digest('hex'), file])
  .sort(([a], [b]) => a.localeCompare(b))
  .map(([, file]) => file);
const sample = ['+', '-', '^', '_'].flatMap(marker => files.filter(file =>
  path.basename(file).includes(marker) && statSync(path.join(problems, file)).size <= 50_000).slice(0, 30));

for (const file of sample) {
  const text = readFileSync(path.join(problems, file), 'utf8');
  const results = {};
  for (const variant of ['raw', 'automatic', 'all']) {
    const result = await parsers[variant](text);
    const runtimeError = result.diagnostics[0]?.message.startsWith('Unable to run') ?? false;
    results[variant] = { ok: result.ok, errors: result.summary.syntaxErrorCount, runtimeError };
    if (runtimeError || result.ok !== results.raw.ok) failed = true;
  }
  console.log(JSON.stringify({ file, results }));
}
process.exitCode = failed ? 1 : 0;
