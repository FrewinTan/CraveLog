import { createRequire } from 'node:module';
import path from 'node:path';
import { root, prepareBackend, backendProcess, workerProcesses, runProcesses } from './runtime.mjs';

const workers = process.argv.includes('--workers');
const backendOnly = process.argv.includes('--backend-only');
prepareBackend({ workers });
const processes = [backendProcess()];
if (!backendOnly) {
  const require = createRequire(import.meta.url);
  const vite = path.join(path.dirname(require.resolve('vite/package.json')), 'bin/vite.js');
  processes.push({ command: process.execPath, args: [vite, '--host', '127.0.0.1', '--strictPort'], cwd: path.join(root, 'frontend') });
}
if (workers) processes.push(...workerProcesses(['outbox_publisher', 'extraction_worker', 'analytics']));
runProcesses(processes);
