import { createHash } from 'node:crypto';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { existsSync } from 'node:fs';
import { mkdir, mkdtemp, readFile, realpath, rename, rm, writeFile } from 'node:fs/promises';
import { join, dirname } from 'node:path';
import { pathToFileURL } from 'node:url';
import { createRequire } from 'node:module';

const revision = 'a678dd2a9a63a701b5b6de41af6f2fc021310947';
const digest = '15387579b7952ac97cadec5837b4d5cc2c0c2ec0e9201dc0f8f825200920c7a1';
const hash = data => createHash('sha256').update(data).digest('hex');
const run = promisify(execFile);

// A local checkout can have its own profiles, credentials, plugins and line endings.
// Reuse only the exact library files needed by this adapter, never its configuration.
const library = {
    'LICENSE': '99339f9e44831c87361c7e191743e8196b5321fd59f5949f1c55e7844e2941eb',
    'package.json': 'cf8538690d92c6634dca5c4901647b08c1a10c99a96744f91d8e5528021988da',
    'src/agent/settings.js': '84728ac1e4608826a27c59e6c13408aa3f6481fab9c46fea653969c307866fcd',
    'src/utils/mcdata.js': '81e88efd518ce3cbf93e9f44aeed58bd74166b9cdecdca8f2fd2f485cbb1366a',
    'src/agent/library/world.js': 'c7ac22e4bcfa9ae729393a6593b5471f358b2c3e939ce447bc6ee653cad34daa',
    'src/agent/library/mobs.js': 'efef6274c87aab95ee1e8f5ad4a66ed3ea452bb0ce81b9e29700df15704f7377',
    'src/utils/tick.js': '6ef9a53c05c328bb4217ee1fedeb432f9ada2ed540e2c44f8c2711cdf454708e',
};

async function localSource(home, cwd) {
    const root = process.env.NEWAI_ROOT || process.cwd();
    for (const folder of [home, root, dirname(root)]) {
        const files = [];
        try {
            for (const [name, expected] of Object.entries(library)) {
                const raw = (await readFile(join(folder, 'mindcraft', name), 'utf8')).replaceAll('\r\n', '\n');
                if (hash(raw) !== expected) break;
                files.push([name, raw]);
            }
        } catch { continue; }
        if (files.length !== Object.keys(library).length) continue;
        for (const [name, raw] of files) {
            const file = join(cwd, 'source', name);
            await mkdir(dirname(file), { recursive: true });
            await writeFile(file, raw);
        }
        return true;
    }
    return false;
}

// Keep the original checkout separate from the small set of locked play dependencies.
export async function install(home, report, signal) {
    const lock = await readFile(new URL('./mindcraft-lock.json', import.meta.url));
    const target = join(home, `mindcraft-${revision.slice(0, 10)}-${hash(lock).slice(0, 10)}`);
    if (existsSync(join(target, 'ready'))) return target;
    await mkdir(home, { recursive: true });
    const cwd = await mkdtemp(join(home, '.install-'));
    const env = { ...process.env };
    delete env.NEWAI_SERVICE_TICKET;
    const options = { cwd, env, signal, windowsHide: true, timeout: 300000 };
    try {
        if (!await localSource(home, cwd)) {
            report('download');
            const response = await fetch(`https://codeload.github.com/mindcraft-bots/mindcraft/tar.gz/${revision}`,
                { signal: AbortSignal.any([signal, AbortSignal.timeout(60000)]) });
            if (!response.ok) throw Error('download');
            const data = Buffer.from(await response.arrayBuffer());
            if (hash(data) !== digest) throw Error('archive');
            await writeFile(join(cwd, 'source.tgz'), data);
            await run('tar', ['-xzf', 'source.tgz'], options);
            await rename(join(cwd, `mindcraft-${revision}`), join(cwd, 'source'));
            await rm(join(cwd, 'source.tgz'));
        }
        report('install');
        const { name, dependencies } = JSON.parse(lock).packages[''];
        await writeFile(join(cwd, 'package.json'), JSON.stringify({ name, private: true, dependencies }));
        await writeFile(join(cwd, 'package-lock.json'), lock);
        const bin = dirname(process.execPath);
        const npm = process.platform === 'win32' ? join(bin, 'node_modules/npm/bin/npm-cli.js') : await realpath(join(bin, 'npm'));
        await run(process.execPath, [npm, 'ci', '--ignore-scripts', '--no-fund', '--no-audit'], options);
        await writeFile(join(cwd, 'ready'), revision);
        if (!existsSync(join(target, 'ready'))) await rename(cwd, target);
        return target;
    } finally { await rm(cwd, { recursive: true, force: true }); }
}

export async function modules(root, port) {
    const load = file => import(pathToFileURL(join(root, 'source/src', file)));
    const { setSettings } = await load('agent/settings.js');
    setSettings({ host: '127.0.0.1', port, auth: 'offline', minecraft_version: 'auto', bot_view_distance: 4 });
    const mc = await load('utils/mcdata.js');
    const world = await load('agent/library/world.js');
    const pf = createRequire(join(root, 'package.json'))('mineflayer-pathfinder');
    return { mc, world, pf };
}
