// Exercise the extension's actual server and fresh parser worker through LSP.
import { fork } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const [build, tptpRoot, casesFile, repeatCount = '3', ...variants] = process.argv.slice(2);
if (!build || !tptpRoot || !casesFile || !variants.length) {
  throw new Error('Usage: node benchmark.mjs BUILD TPTP_ROOT CASES.json REPEATS VARIANT...');
}
const cases = JSON.parse(readFileSync(casesFile, 'utf8'));
const require = createRequire(path.resolve(build, variants[0], 'server/package.json'));
const { createMessageConnection, IPCMessageReader, IPCMessageWriter, CancellationTokenSource } =
  require('vscode-jsonrpc/node');
const antlrPackage = path.resolve(path.dirname(require.resolve('antlr4')), '../package.json');
const antlrVersion = JSON.parse(readFileSync(antlrPackage, 'utf8')).version;

function deadline(promise, ms, message, cancel = () => {}) {
  let timer;
  const expiry = new Promise((_, reject) => {
    timer = setTimeout(() => {
      cancel();
      reject(new Error(message));
    }, ms);
  });
  return Promise.race([promise, expiry]).finally(() => clearTimeout(timer));
}

function peakRssMiB(pid) {
  try {
    const status = readFileSync(`/proc/${pid}/status`, 'utf8');
    const match = status.match(/^VmHWM:\s+(\d+) kB/m);
    return match && Math.round(Number(match[1]) / 1024);
  } catch {
    return undefined;
  }
}

function positionAt(text, offset) {
  const lines = text.slice(0, offset).split('\n');
  return { line: lines.length - 1, character: lines.at(-1).length };
}

async function run(variant, input, text, trial) {
  const entry = path.resolve(build, variant, 'server/out/server.js');
  const child = fork(entry, ['--node-ipc'], { silent: true });
  const exited = once(child, 'exit');
  let stderr = '';
  child.stderr.on('data', chunk => { stderr += chunk; });
  const rpc = createMessageConnection(new IPCMessageReader(child), new IPCMessageWriter(child));
  const uri = pathToFileURL(input.file).href;
  let deliverDiagnostics;
  rpc.onNotification('textDocument/publishDiagnostics', params => {
    if (params.uri === uri) deliverDiagnostics?.(params.diagnostics.length);
  });
  rpc.listen();

  async function publish(method, params, version) {
    const start = performance.now();
    const received = new Promise(resolve => { deliverDiagnostics = resolve; });
    await rpc.sendNotification(method, params);
    const diagnostics = await deadline(received, input.openTimeoutMs, `Live diagnostics timed out on ${method}`);
    const diagnosticsMs = Math.round(performance.now() - start);
    const startedRanges = performance.now();
    const ranges = await deadline(rpc.sendRequest('tptp/formulaRanges', { uri, version }),
      15_000, 'Formula range request timed out');
    return {
      ranges,
      timings: { diagnosticsMs, diagnostics, rangesMs: Math.round(performance.now() - startedRanges) },
    };
  }

  async function syntaxCheck() {
    const cancel = new CancellationTokenSource();
    const start = performance.now();
    try {
      const result = await deadline(rpc.sendRequest('tptp/parseWithAntlr', {
        uri, useOptimizedGrammar: true,
      }, cancel.token), input.timeoutMs, 'Syntax check timed out', () => cancel.cancel());
      const diagnostic = result.diagnostics[0];
      return {
        outcome: result.ok ? 'ok' : diagnostic?.message.startsWith('Unable to run') ? 'runtime error' : 'syntax errors',
        wallMs: Math.round(performance.now() - start),
        workerMs: result.summary.elapsedMs,
        errorCount: result.summary.syntaxErrorCount,
        ...(diagnostic && { firstDiagnostic: { range: diagnostic.range, message: diagnostic.message.slice(0, 240) } }),
        peakRssMiB: peakRssMiB(child.pid),
      };
    } catch (error) {
      if (!cancel.token.isCancellationRequested) throw error;
      return { outcome: 'timeout', wallMs: Math.round(performance.now() - start), peakRssMiB: peakRssMiB(child.pid) };
    } finally {
      cancel.dispose();
    }
  }

  try {
    await deadline(rpc.sendRequest('initialize', { processId: process.pid, rootUri: null, capabilities: {} }),
      5_000, 'Server initialize timed out');
    await rpc.sendNotification('initialized', {});
    const { ranges, timings } = await publish('textDocument/didOpen', {
      textDocument: { uri, languageId: 'tptp', version: 1, text },
    }, 1);
    const syntax = await syntaxCheck();
    const result = { open: timings, statements: ranges.length, syntax };

    if (input.edit && trial === 1 && syntax.outcome === 'ok') {
      const statement = ranges[Math.floor(ranges.length / 2)];
      const period = statement.end - 1;
      if (!statement.complete || text[period] !== '.') throw new Error('Expected a complete statement');
      const { timings: editTimings } = await publish('textDocument/didChange', {
        textDocument: { uri, version: 2 },
        contentChanges: [{ range: { start: positionAt(text, period), end: positionAt(text, period + 1) }, text: '' }],
      }, 2);
      result.edit = { ...editTimings, removedPeriod: positionAt(text, period), syntax: await syntaxCheck() };
    }
    return result;
  } catch (error) {
    if (error.message === 'Live diagnostics timed out on textDocument/didOpen') {
      return { blocked: { reason: error.message, timeoutMs: input.openTimeoutMs, peakRssMiB: peakRssMiB(child.pid) } };
    }
    throw new Error(`${variant} ${input.file}: ${error.message} ${stderr}`.trim(), { cause: error });
  } finally {
    rpc.dispose();
    child.kill();
    await exited;
  }
}

console.log(JSON.stringify({
  node: process.version, antlr: antlrVersion, cpu: os.cpus()[0].model,
  os: `${os.platform()} ${os.release()}`, repeats: Number(repeatCount), variants,
}));
for (const item of cases) {
  const input = {
    timeoutMs: 10_000, openTimeoutMs: 15_000, ...item, file: path.resolve(tptpRoot, item.file),
  };
  const source = readFileSync(input.file);
  const text = source.toString('utf8');
  const sha256 = createHash('sha256').update(source).digest('hex');
  const stopped = new Set();
  for (let trial = 1; trial <= Number(repeatCount); trial++) {
    for (let offset = 0; offset < variants.length; offset++) {
      const variant = variants[(trial - 1 + offset) % variants.length];
      if (stopped.has(variant)) continue;
      const result = await run(variant, input, text, trial);
      if (result.blocked || result.syntax?.outcome === 'timeout') stopped.add(variant);
      console.log(JSON.stringify({
        variant, trial, file: item.file, bytes: source.length, sha256, timeoutMs: input.timeoutMs, ...result,
      }));
    }
  }
}
