import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

export const root = fileURLToPath(new URL('..', import.meta.url));
export const python = path.join(root, 'backend', '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');

export function prepareBackend({ workers = false } = {}) {
  const envFile = path.join(root, '.env');
  if (existsSync(envFile)) process.loadEnvFile(envFile);
  if (!existsSync(python)) {
    throw new Error('Backend setup needed. Run: python3 -m venv backend/.venv\nThen: backend/.venv/bin/python -m pip install -r backend/requirements.txt');
  }
  if (workers && !process.env.SUPABASE_WORKER_KEY?.startsWith('sb_secret_')) {
    throw new Error('Set SUPABASE_WORKER_KEY in the root .env before starting the background workers.');
  }
  if (workers) {
    if (!process.env.JAVA_HOME) {
      for (const candidate of [
        '/opt/homebrew/opt/openjdk/libexec/openjdk.jdk/Contents/Home',
        '/usr/local/opt/openjdk/libexec/openjdk.jdk/Contents/Home',
      ]) {
        if (existsSync(candidate)) {
          process.env.JAVA_HOME = candidate;
          break;
        }
      }
    }
    process.env.SPARK_LOCAL_IP ??= '127.0.0.1';
    process.env.CRAVELOG_SPARK_CHECKPOINT ??= path.join(root, 'logs', 'spark-checkpoint');
  }
}

export function backendProcess() {
  return { command: python, args: ['-m', 'uvicorn', 'backend.app:app', '--host', '127.0.0.1', '--port', '8000'] };
}

export function workerProcesses(modules) {
  return modules.map((name) => (
    name === 'analytics'
      ? { command: python, args: ['-m', 'backend.analytics.job', '--watch'] }
      : { command: python, args: ['-m', `backend.kafka.${name}`] }
  ));
}

// Each launcher owns and cleans up only the children it started.
export function runProcesses(specs) {
  const children = [];
  let stopping = false;
  function stop(code = 0) {
    if (stopping) return;
    stopping = true;
    for (const child of children) child.kill('SIGTERM');
    process.exitCode = code;
  }
  for (const { command, args, cwd = root } of specs) {
    const child = spawn(command, args, { cwd, stdio: 'inherit' });
    children.push(child);
    child.on('error', (error) => { console.error(error.message); stop(1); });
    child.on('exit', (code) => stop(code ?? 1));
  }
  process.on('SIGINT', () => stop());
  process.on('SIGTERM', () => stop());
}
