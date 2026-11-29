"""Reuse WAV validation while file identity and timestamps stay unchanged."""
import json
import os
import tempfile
import wave


class WaveIndex:
    def __init__(self, folder, cache):
        self.folder = folder.absolute()
        self.cache = cache
        try:
            data = json.loads(cache.read_text(encoding='utf8'))
            self.previous = data['files'] if data['folder'] == str(self.folder) else {}
        except (OSError, ValueError, KeyError, TypeError):
            self.previous = {}
        self.files = {}
        try:
            with os.scandir(self.folder) as entries:
                for entry in entries:
                    if not entry.name.endswith('.wav'):
                        continue
                    try:
                        stat = entry.stat()
                    except FileNotFoundError:
                        continue
                    self.files[entry.name[:-4]] = [stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino]
        except FileNotFoundError:
            pass
        self.current = {k: v for k, v in self.previous.items() if k in self.files and v[0] == self.files[k]}

    def check(self, key):
        if key not in self.files:
            return None, None
        path = str(self.folder / (key + '.wav'))
        if key not in self.current:
            try:
                with wave.open(path, 'rb') as audio:
                    if not audio.getnframes() or audio.getsampwidth() != 2:
                        raise ValueError('empty or not PCM16')
            except (OSError, EOFError, ValueError, wave.Error) as exc:
                return None, str(exc) or type(exc).__name__
            self.current[key] = [self.files[key]]
        return path, None

    def save(self):
        if self.current == self.previous:
            return
        try:
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf8', dir=self.cache.parent, delete=False) as file:
                temporary = file.name
                json.dump(dict(folder=str(self.folder), files=self.current), file)
            try:
                os.replace(temporary, self.cache)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        except OSError:
            pass
