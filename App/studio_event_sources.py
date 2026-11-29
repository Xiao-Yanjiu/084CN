"""Resolve event/sample aliases offline, keeping playback event IDs intact."""
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path


def resolve(game, data, banks, requests, log):
    from studio_event_cache import inputs, signature

    bank_folder = inputs(game)[0].parent
    event_files = [(str(path), path.stat().st_size, path.stat().st_mtime_ns)
                   for path in sorted(bank_folder.glob('*.bank'))]
    fingerprint = hashlib.sha256(json.dumps(
        [signature(game), event_files, {name: entry['stat'] for name, entry in banks.items()}],
        sort_keys=True).encode()).hexdigest()
    target = data / 'event-source-cache.json'
    try:
        cached = json.loads(target.read_text(encoding='utf8'))
    except (OSError, ValueError):
        cached = {}
    entries = cached.get('entries', {}) if cached.get('schema') == 4 and cached.get('signature') == fingerprint else {}
    pending = [r for r in requests if r['scene'] + '|' + r['voice'] not in entries]
    if pending:
        log('正在解析原声事件引用：' + str(len(pending)) + ' 条')
        root = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory(prefix='event-sources-', dir=data) as temporary:
            request = Path(temporary) / 'request.json'
            result = Path(temporary) / 'result.json'
            request.write_text(json.dumps(dict(game=str(game), requests=pending, banks=banks)), encoding='utf8')
            process = subprocess.run(
                [sys.executable, '-I', '-u', str(root / 'tools/player/resolve_event_sources.py'), str(request), str(result)],
                cwd=root, stdin=subprocess.DEVNULL, capture_output=True,
                timeout=max(90, len(pending) * 3), creationflags=0x08000000)
            if process.returncode:
                raise RuntimeError('原声事件解析失败：' + process.stderr.decode('utf8', errors='replace')[-600:])
            resolved = json.loads(result.read_text(encoding='utf8'))
            entries.update(resolved)
        temporary = target.with_suffix('.tmp')
        temporary.write_text(json.dumps(dict(schema=4, signature=fingerprint, entries=entries), ensure_ascii=False), encoding='utf8')
        temporary.replace(target)
    return entries


def render(game, data, row, target):
    root = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix='event-render-', dir=data) as temporary:
        request = Path(temporary) / 'request.json'
        result = Path(temporary) / 'result.json'
        banks = json.loads((data / 'bank-index.json').read_text(encoding='utf8'))
        voice = row['sample_key']
        request.write_text(json.dumps(dict(game=str(game), banks=banks, render=str(target),
            requests=[dict(scene=row['scene'], voice=voice,event=row['source_event'])])), encoding='utf8')
        process = subprocess.run(
            [sys.executable, '-I', '-u', str(root / 'tools/player/resolve_event_sources.py'), str(request), str(result)],
            cwd=root, stdin=subprocess.DEVNULL, capture_output=True, timeout=60, creationflags=0x08000000)
        if process.returncode:
            raise RuntimeError('原声事件解码失败：' + process.stderr.decode('utf8', errors='replace')[-600:])
        entry = json.loads(result.read_text(encoding='utf8'))[row['scene'] + '|' + voice]
        if entry.get('status') != 'composite' or entry.get('samples') != row['source_samples']:
            raise ValueError('原声事件引用发生变化，请重新扫描')
