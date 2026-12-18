"""Owner-run, metered. Create independent root commits with no parent history."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import random
import shutil
import subprocess
import tarfile
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / ".local/textstudy"
PROTOCOL = Path(__file__).with_name("protocol.json")
P = json.loads(PROTOCOL.read_bytes())
TARGET = 'src/research/api/objective_report.py'


def git(repo, *args):
    return subprocess.check_output(['git', '-c', 'core.autocrlf=false', *args], cwd=repo)


def prepare():
    OUT.mkdir(exist_ok=True, parents=True)
    archive = git(ROOT, 'archive', '--format=tar', P['base'])
    layers = []
    for _ in range(3):
        layers.extend(random.SystemRandom().sample('ABC', 3))
    ids = {uuid4().hex[:10]: layer for layer in layers}
    with (OUT / 'key.json').open('x') as f:
        json.dump(ids, f)
    fingerprints = set()
    for slot, layer in ids.items():
        base = OUT / slot
        base.mkdir()
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(base, filter="data")
        target = base / TARGET
        code = target.read_text(encoding="utf8")
        target.write_text(code[:code.index('        # Keep failed or pending')] +
                          '        return _latest_result(max(iterations, key=lambda r: r["iteration"]))\n' +
                          code[code.index('    selection = study.get'):], encoding='utf8', newline='\n')
        for doc in base.rglob('*.md'):
            if layer == 'A':
                # Replays use the pre-prune snapshot. The original local log
                # additions were beyond the 6000-character reader window.
                continue
            elif doc.name == 'AGENTS.md':
                lines = doc.read_text().splitlines()
                doc.write_text('\n'.join(lines[:3] + (lines[5:6] if layer == 'B' else [])) + '\n', newline='\n')
            else:
                doc.unlink()
        git(base, 'init', '-q')
        git(base, 'add', '-f', '.')
        git(base, '-c', 'user.name=Trial', '-c', 'user.email=trial@example.invalid', 'commit', '-qm', 'Snapshot')
        assert not git(base, 'status', '--porcelain')
        tree = git(base, 'ls-tree', '-r', 'HEAD').splitlines()
        fingerprints.add(hashlib.sha256(b'\n'.join(row for row in tree if not row.endswith(b'.md'))).hexdigest())
        (OUT / (slot + '.tree')).write_bytes(b'\n'.join(tree))
    assert len(fingerprints) == 1
    (OUT / 'seal').write_text(hashlib.sha256(PROTOCOL.read_bytes()).hexdigest() + '\n' + fingerprints.pop())


def session(slot, prompt, model, stage):
    checkout = OUT / slot
    path = OUT / (slot + stage + '.jsonl')
    with path.open('xb') as log, path.with_suffix('.err').open('xb') as err:
        result = subprocess.run([shutil.which('codex.cmd') or 'codex', 'exec', '--ephemeral', '--ignore-user-config',
                                 '--sandbox', 'read-only', '--json', '-m', model, '-'], input=prompt.encode(),
                                stdout=log, stderr=err, cwd=checkout, timeout=400)
    assert not git(checkout, 'status', '--porcelain')
    events = [json.loads(line) for line in path.read_bytes().splitlines()]
    assert result.returncode == 0 and events[-1]['type']=='turn.completed'
    assert not any(e.get('item',{}).get('type')=='command_execution' for e in events)
    return [e['item']['text'] for e in events if e['type']=='item.completed' and e['item']['type']=='agent_message'][-1]


def run(slot):
    repo = OUT / slot
    assert not git(repo,'status','--porcelain')
    files = git(repo,'ls-files').decode().splitlines()
    choices = [f for f in files if f.endswith('.md') or 'objective_report' in f or f.endswith('/research_contracts.py')]
    task = P['task'].split('Inspect repository')[0]
    selected = session(slot, task + ' First choose files for your single inspection turn. Do not call tools. '
                       'Return only a JSON array of exact paths from this list. Source is supplied in full and '
                       'Markdown as the first 6000 characters per document.\n' + json.dumps(choices),
                       'gpt-6-sol', '-reads')
    paths = json.loads(selected.strip().removeprefix('```json').removesuffix('```'))
    assert isinstance(paths,list) and set(paths)<=set(choices)
    context = {p: (repo/p).read_text(encoding='utf8')[:6000 if p.endswith('.md') else None] for p in paths}
    (OUT/(slot+'.reads')).write_text(json.dumps({p:len(body) for p,body in context.items()}))
    session(slot, task + ' The selected files follow. No tools. Return the function only.\n' +
            json.dumps(context), 'gpt-6-sol', '-answer')


if __name__ == '__main__':
    if not (OUT / 'seal').exists():
        prepare()
    assert (OUT / 'seal').read_text().splitlines()[0] == hashlib.sha256(PROTOCOL.read_bytes()).hexdigest()
    with ThreadPoolExecutor(3) as executor:
        list(executor.map(run, json.loads((OUT / 'key.json').read_bytes())))

