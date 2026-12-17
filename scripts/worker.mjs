import { prepareBackend, workerProcesses, runProcesses } from './runtime.mjs';

const mode = process.argv[2] ?? 'extraction';
const modules = {
  extraction: ['extraction_worker'],
  publisher: ['outbox_publisher'],
  analytics: ['analytics'],
  all: ['outbox_publisher', 'extraction_worker', 'analytics'],
};
if (!Object.hasOwn(modules, mode)) throw new Error('Worker mode must be extraction, publisher, analytics, or all.');
prepareBackend({ workers: true });
runProcesses(workerProcesses(modules[mode]));
