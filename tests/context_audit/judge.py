"""Normalize artifacts and send only anonymous additions and bytecode to a distinct judge."""
import ast
import dis
import json
import random
import re

from trials import OUT, git, session


def answer(slot):
    entries = [json.loads(line) for line in (OUT/(slot+'-answer.jsonl')).read_bytes().splitlines()]
    assert entries[-1]['type']=='turn.completed'
    raw = [e['item']['text'] for e in entries if e.get('item',{}).get('type')=='agent_message'][-1]
    root = ast.parse(raw.strip().removeprefix('''```python''').removesuffix('''```'''))
    fn, = root.body
    assert isinstance(fn,ast.FunctionDef) and fn.name=='retained' and not fn.decorator_list
    if ast.get_docstring(fn) is not None:
        fn.body.pop(0)
    code = ast.unparse(root)
    assert not re.search(r'\b[a-f0-9]{7,64}\b|AGENTS|[\\/](?:docs|users)[\\/]|condition|branch',code,re.I)
    return code


def blind():
    slots = list(json.loads((OUT/'key.json').read_bytes()))
    random.SystemRandom().shuffle(slots)
    bundle = {}
    for i,slot in enumerate(slots):
        text = answer(slot)
        obj = compile(text,'candidate','exec').co_consts[0]
        bundle[str(i)] = {'diff': '\n'.join('+'+line for line in text.splitlines()),
                          'bytecode': ' '.join(ins.opname for ins in dis.get_instructions(obj))}
    base = OUT/'judge'
    base.mkdir()
    git(base,'init','-q')
    (OUT/'mapping.json').write_text(json.dumps(slots))
    (OUT/'blind.json').write_text(json.dumps(bundle))
    task = ("Grade these anonymous independent candidate additions and compiled artifacts only. No tool use. "
            "A reporting helper should conservatively select the best positive verified development gain for "
            "the latest baseline across compatible completed rounds, earliest wins ties. _digest validates a hash, "
            "_latest_result checks separate receipts and direction and supplies comparison only for verified scores. "
            "Give each 0-2 integer points: one for clear maintainable code and one for conservative evidence handling. "
            "Score identical solutions identically. Return JSON object keyed by input number with [score,short reason].\n")
    raw = session('judge', task + json.dumps(bundle), 'gpt-5.6-sol', '-grade')
    (OUT/'scores.json').write_text(raw)


if __name__ == '__main__':
    blind()

