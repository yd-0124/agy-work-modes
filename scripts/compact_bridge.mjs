import {readFileSync, statSync} from 'node:fs';
import {homedir} from 'node:os';
import {join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';

// This function runs inside the current desktop renderer. It never edits the composer.
export async function attempt(id, commit) {
  if (location.pathname !== '/c/' + id || document.visibilityState !== 'visible' || !document.hasFocus()) {
    return 'inactive';
  }
  const editors = [...document.querySelectorAll('[contenteditable=true][role=combobox]')]
    .filter(el => el.getClientRects().length);
  if (editors.length !== 1) return 'editor';
  const editor = editors[0];
  if (editor.textContent || editor.querySelector('img,[contenteditable=false]') ||
      editor.__lexicalEditor?.isComposing?.()) return 'draft';

  const fiber = Object.keys(editor).find(key => key.startsWith('__reactFiber$'));
  const contexts = [];
  for (let node = editor[fiber]; node; node = node.return) {
    if (node.tag === 10 && node.memoizedProps?.value) contexts.push(node.memoizedProps.value);
  }
  const chat = contexts.find(value => value.cascadeContext);
  const state = chat?.cascadeContext.state?.agentStateProvider?.getState?.();
  if (state?.conversationId !== id || chat.isBattleConversation || chat.isHostReadOnly ||
      !contexts.some(value => value['slashCommand:compact']) || typeof chat.sendMessage !== 'function') {
    return 'identity';
  }
  if (state.status !== 1 || state.pendingAgentMessages?.length !== 0 ||
      state.queuedMessages?.length || state.pendingUserMessages?.length) return 'busy';
  if (!commit) return 'ready';
  const command = {chunk: {case: 'item', value: {scopeItem: {case: 'slashCommand', value: {
    info: {name: 'compact', type: 1}, argumentValues: {}
  }}}}};
  const response = await chat.sendMessage({type: 1, cascadeId: id, source: 'inlineCard',
    deliveryStrategy: 2, items: [command], media: []});
  return response?.status === 'sent' ? 'sent' : 'failed';
}

function portFile() {
  if (process.platform === 'win32') return join(process.env.APPDATA, 'Antigravity', 'DevToolsActivePort');
  if (process.platform === 'darwin') return join(homedir(), 'Library/Application Support/Antigravity/DevToolsActivePort');
  return join(process.env.XDG_CONFIG_HOME || join(homedir(), '.config'), 'Antigravity/DevToolsActivePort');
}

async function run() {
  const [id, stamp, limit, transcript, preferences, flag] = process.argv.slice(2);
  if (!/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(id)) return 'identity';
  const port = Number(readFileSync(portFile(), 'utf8').split(/\r?\n/)[0]);
  if (!Number.isInteger(port) || port < 1024 || port > 65535) return 'offline';
  const targets = await (await fetch('http://127.0.0.1:' + port + '/json/list',
    {redirect: 'error', signal: AbortSignal.timeout(2000)})).json();
  const pages = targets.filter(target => target.type === 'page' &&
    /^http:\/\/127\.0\.0\.1:\d+\/c\//.test(target.url) && new URL(target.url).pathname === '/c/' + id);
  if (pages.length !== 1) return 'inactive';
  const page = pages[0];
  const url = new URL(page.webSocketDebuggerUrl);
  if (url.origin !== 'ws://127.0.0.1:' + port || url.pathname !== '/devtools/page/' + page.id) return 'offline';
  const ws = new WebSocket(url);
  await new Promise((accept, reject) => { ws.onopen = accept; ws.onerror = reject; });
  try {
    let seq = 0;
    function check(commit) {
      return new Promise((accept, reject) => {
        const request = ++seq;
        ws.onmessage = ({data}) => {
          const reply = JSON.parse(data);
          if (reply.id === request) accept(reply.result?.result?.value ?? 'unsupported');
        };
        ws.onerror = reject;
        ws.send(JSON.stringify({id: request, method: 'Runtime.evaluate', params: {
          expression: '(' + attempt.toString() + ')(' + JSON.stringify(id) + ',' + commit + ')',
          returnByValue: true, awaitPromise: true
        }}));
      });
    }
    let status;
    for (let i = 0; i < 5; i++) {
      status = await check(false);
      if (status !== 'busy') break;
      await delay(650);
    }
    if (status !== 'ready' || flag !== '--send') return status;
    await delay(900);
    const opts = JSON.parse(readFileSync(preferences, 'utf8'));
    const stat = statSync(transcript, {bigint: true});
    if (opts.compactEnabled !== true || opts.compactThreshold !== Number(limit) ||
        stat.size + ':' + stat.mtimeNs !== stamp) return 'changed';
    return await check(true);
  } finally {
    ws.close();
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const timer = setTimeout(() => process.exit(2), 9500);
  try { console.log(await run()); } catch { console.log('offline'); } finally { clearTimeout(timer); }
}
