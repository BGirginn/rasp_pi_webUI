import { useState } from 'react';
import { api } from '../services/api';
import { useAuth } from '../hooks/useAuth';

const button = 'rounded border border-current/20 px-3 py-1.5 text-sm disabled:opacity-40';
const input = 'min-w-0 flex-1 rounded border border-current/20 bg-transparent px-2 py-1.5 text-sm';

export function GitIdentity() {
  const [key, setKey] = useState('');
  const [host, setHost] = useState('');
  const [scan, setScan] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function request(operation) {
    setBusy(true);
    setError('');
    try {
      if (operation === 'key') {
        setKey((await api.post('/projects/git/ssh-key', {})).data.public_key);
      } else {
        setScan((await api.post('/projects/git/ssh-host', {
          host, fingerprint: operation === 'confirm' ? scan.fingerprint : '',
        })).data);
      }
    } catch (e) { setError(e.response?.data?.detail || e.message); }
    finally { setBusy(false); }
  }
  return <details className="rounded-lg border border-current/15 p-4">
    <summary className="cursor-pointer font-medium">Git SSH settings</summary>
    <div className="mt-3 space-y-3">
      <button className={button} disabled={busy} onClick={() => request('key')}>Get or create shared public key</button>
      {key && <pre className="whitespace-pre-wrap break-all text-xs">{key}</pre>}
      <form className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); request('scan'); }}>
        <input className={input} required aria-label="SSH host" placeholder="SSH host" value={host} onChange={(e) => { setHost(e.target.value); setScan(null); }} disabled={busy} />
        <button className={button} disabled={busy}>Check fingerprint</button>
      </form>
      {scan && <div className="space-y-2 text-sm"><p className="break-all">{scan.host} · {scan.fingerprint}</p>
        {scan.confirmed ? <p>Fingerprint confirmed</p> : <><p>Compare this fingerprint with the one published by your Git host before confirming.</p>
          <button className={button} disabled={busy} onClick={() => request('confirm')}>Confirm fingerprint</button></>}
      </div>}
      {error && <p role="alert" className="text-sm text-red-500">{error}</p>}
    </div>
  </details>;
}

export function ProjectGit({ project }) {
  const { isAdmin, isOperator } = useAuth();
  const [opened, setOpened] = useState(false);
  const [repo, setRepo] = useState(null);
  const [branches, setBranches] = useState([]);
  const [branch, setBranch] = useState('');
  const [message, setMessage] = useState('');
  const [url, setUrl] = useState('');
  const [output, setOutput] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const base = `/projects/${project.id}/git/`;
  const get = async (operation) => (await api.get(base + operation, { cache: false })).data;

  async function refresh() {
    const state = await get('open');
    setRepo(state);
    if (state.repository) {
      setUrl(state.origin || '');
      setBranches((await get('branches')).branches);
    }
  }
  async function act(operation, value = '') {
    setBusy(true);
    setError('');
    try {
      if (operation === 'open') await refresh();
      else if (['diff', 'staged-diff', 'history'].includes(operation)) {
        const result = await get(operation + (value ? '?path=' + encodeURIComponent(value) : ''));
        setOutput({ label: { diff: 'Working tree diff', 'staged-diff': 'Staged diff', history: 'Commit history' }[operation], text: result.text });
      } else {
        await api.post(base + operation, { value });
        setOutput(null);
        if (operation === 'commit') setMessage('');
        if (operation === 'create-branch') setBranch('');
        await refresh();
      }
    } catch (e) { setError(e.response?.data?.detail || e.message); }
    finally { setBusy(false); }
  }

  return <div className="border-b border-current/10 p-4">
    <button className={button} aria-expanded={opened} onClick={() => { setOpened(!opened); if (!opened) act('open'); }}>Git workspace</button>
    {opened && <fieldset disabled={busy} className="mt-4 space-y-3">
      {error && <p role="alert" className="text-sm text-red-500">{error}</p>}
      <button className={button} onClick={() => act('open')}>Refresh status</button>
      {repo && !repo.repository && <div className="space-y-2"><p className="text-sm">This directory has no Git repository.</p>
        {isOperator && <button className={button} onClick={() => act('init')}>Initialize repository</button>}
        {isAdmin && <div className="flex flex-wrap gap-2"><input className={input} aria-label="Clone URL" placeholder="Repository URL" value={url} onChange={(e) => setUrl(e.target.value)} />
          <button className={button} disabled={!url} onClick={() => act('clone', url)}>Clone into empty directory</button></div>}
      </div>}
      {repo?.repository && <>
        <div className="flex flex-wrap items-center gap-2"><strong>{repo.branch || 'Detached HEAD'}</strong>
          <button className={button} onClick={() => act('history')}>Commit history</button>
          <button className={button} onClick={() => act('diff')}>Working tree diff</button>
          <button className={button} onClick={() => act('staged-diff')}>Staged diff</button></div>
        {repo.files.length === 0 && <p className="text-sm">Working tree clean</p>}
        {repo.files.map((file) => <div key={file.path} className="flex flex-wrap items-center gap-2 text-sm">
          <code className="min-w-0 flex-1 break-all">{file.path}</code>
          {file.index !== ' ' && file.index !== '?' && <><button className={button} onClick={() => act('staged-diff', file.path)}>Staged {file.index}</button>
            {isOperator && <button className={button} onClick={() => act('unstage', file.path)}>Unstage</button>}</>}
          {file.worktree !== ' ' && <>{file.worktree === '?' ? <span>Untracked</span> : <button className={button} onClick={() => act('diff', file.path)}>Changed {file.worktree}</button>}
            {isOperator && <button className={button} onClick={() => act('stage', file.path)}>Stage</button>}</>}
        </div>)}
        {isOperator && <><div className="flex flex-wrap gap-2"><input className={input} aria-label="Commit message" placeholder="Commit message" value={message} onChange={(e) => setMessage(e.target.value)} />
          <button className={button} disabled={!message.trim()} onClick={() => act('commit', message)}>Commit staged changes</button></div>
          <div className="flex flex-wrap gap-2"><select className={input} aria-label="Switch branch" value={repo.branch || ''} onChange={(e) => act('switch', e.target.value)}>
            {!branches.includes(repo.branch) && <option value={repo.branch || ''}>{repo.branch || 'Detached HEAD'}</option>}
            {branches.map((name) => <option key={name}>{name}</option>)}</select>
            <input className={input} aria-label="New branch" placeholder="New branch" value={branch} onChange={(e) => setBranch(e.target.value)} />
            <button className={button} disabled={!branch} onClick={() => act('create-branch', branch)}>Create and switch</button></div></>}
        {isAdmin && <div className="flex flex-wrap gap-2"><input className={input} aria-label="Origin URL" value={url} placeholder="Origin URL" onChange={(e) => setUrl(e.target.value)} />
          <button className={button} disabled={!url || url === repo.origin} onClick={() => act('set-origin', url)}>Save origin</button></div>}
        {repo.origin && isOperator && <div className="flex flex-wrap gap-2"><button className={button} onClick={() => act('fetch')}>Fetch</button>
          <button className={button} onClick={() => act('pull')}>Pull fast-forward only</button>
          {isAdmin && <button className={button} onClick={() => act('push')}>Push current branch</button>}</div>}
        {output && <div><h3 className="text-sm font-medium">{output.label}</h3><pre className="mt-2 max-h-96 overflow-auto rounded bg-black/10 p-3 text-xs">{output.text || 'No entries'}</pre></div>}
      </>}
    </fieldset>}
  </div>;
}
