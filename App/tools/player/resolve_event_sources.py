"""Read actual FMOD sound callbacks in an isolated, silent offline process."""
import collections
import ctypes as c
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio_event_cache import inputs

P = c.c_void_p
CALLBACK = c.CFUNCTYPE(c.c_int, c.c_uint, P, P)


def run(request):
    strings, dll = inputs(Path(request['game']))
    library = c.CDLL(str(dll))

    def call(name, types, *args):
        function = getattr(library, name)
        function.argtypes = types
        function.restype = c.c_int
        result = function(*args)
        if result:
            raise RuntimeError(name + ': ' + str(result))

    system = P()
    call('FMOD_Studio_System_Create', [c.POINTER(P), c.c_uint], c.byref(system), 0x00020200)
    scene_banks = []
    results = {}
    observed = set()
    sound_lengths = {}
    nested_sounds = set()
    active_instance = None
    callback_errors = []

    @CALLBACK
    def sound_played(kind, instance, sound):
        try:
            name = c.create_string_buffer(4096)
            call('FMOD_Sound_GetName', [P, P, c.c_int], sound, name, len(name))
            sample = name.value.decode('utf8')
            observed.add(sample)
            duration = c.c_uint()
            call('FMOD_Sound_GetLength', [P, c.POINTER(c.c_uint), c.c_uint], sound, c.byref(duration), 1)
            sound_lengths[sample] = max(duration.value, sound_lengths.get(sample, 0))
            if instance != active_instance:
                nested_sounds.add(sample)
        except Exception as exc:
            callback_errors.append(str(exc))
        return 0

    def load_bank(path):
        handle = P()
        call('FMOD_Studio_System_LoadBankFile', [P, c.c_char_p, c.c_uint, c.POINTER(P)],
             system, str(path).encode('utf8'), 0, c.byref(handle))
        return handle

    try:
        core = P()
        call('FMOD_Studio_System_GetCoreSystem', [P, c.POINTER(P)], system, c.byref(core))
        # NOSOUND_NRT advances the mixer without opening a speaker or waiting in real time.
        render = request.get('render')
        if render and len(request['requests']) != 1:
            raise ValueError('Rendering requires exactly one event')
        call('FMOD_System_SetOutput', [P, c.c_int], core, 5 if render else 4)
        call('FMOD_System_SetSoftwareFormat', [P, c.c_int, c.c_int, c.c_int], core, 22050, 2, 0)
        output_path = c.create_string_buffer(str(render).encode('utf8')) if render else None
        # Synchronous Studio updates and loading avoid racing sample data during fast offline mixing.
        call('FMOD_Studio_System_Initialize', [P, c.c_int, c.c_uint, c.c_uint, P], system, 128, 0x14, 1, output_path)
        load_bank(strings.parent / 'Master.bank')
        load_bank(strings)
        grouped = collections.defaultdict(list)
        explicit_events = {(row['scene'], row['voice']): row['event'] for row in request['requests'] if row.get('event')}
        for row in request['requests']:
            grouped[row['scene']].append(row['voice'])
        for scene, voices in grouped.items():
            for handle in scene_banks:
                call('FMOD_Studio_Bank_Unload', [P], handle)
            scene_banks = []
            asset = strings.parent / (scene + '.assets.bank')
            bank_keys = next((v['keys'] for k, v in request['banks'].items() if Path(k) == asset), [])
            try:
                if asset.is_file():
                    scene_banks.append(load_bank(asset))
                scene_banks.append(load_bank(strings.parent / (scene + '.bank')))
                # Nested events create their own instances. Observe their sound callbacks too.
                for handle in scene_banks:
                    count = c.c_int()
                    call('FMOD_Studio_Bank_GetEventCount', [P, c.POINTER(c.c_int)], handle, c.byref(count))
                    if count.value:
                        descriptions = (P * count.value)()
                        call('FMOD_Studio_Bank_GetEventList', [P, c.POINTER(P), c.c_int, c.POINTER(c.c_int)],
                             handle, descriptions, len(descriptions), c.byref(count))
                        for description in descriptions[:count.value]:
                            call('FMOD_Studio_EventDescription_SetCallback', [P, CALLBACK, c.c_uint], description, sound_played, 0x2000)
            except Exception as exc:
                for voice in voices:
                    results[scene + '|' + voice] = dict(status='error', error=str(exc))
                continue
            for voice in voices:
                key = scene + '|' + voice
                instance = P()
                observed.clear()
                sound_lengths.clear()
                nested_sounds.clear()
                callback_errors.clear()
                try:
                    description = P()
                    event = explicit_events.get((scene, voice), 'event:/Voice_Story/' + scene + '/' + voice)
                    call('FMOD_Studio_System_GetEvent', [P, c.c_char_p, c.POINTER(P)], system, event.encode('utf8'), c.byref(description))
                    length = c.c_int()
                    parameters = c.c_int()
                    call('FMOD_Studio_EventDescription_GetLength', [P, c.POINTER(c.c_int)], description, c.byref(length))
                    call('FMOD_Studio_EventDescription_GetParameterDescriptionCount', [P, c.POINTER(c.c_int)], description, c.byref(parameters))
                    call('FMOD_Studio_EventDescription_LoadSampleData', [P], description)
                    call('FMOD_Studio_System_FlushCommands', [P], system)
                    call('FMOD_Studio_System_FlushSampleLoading', [P], system)
                    call('FMOD_Studio_EventDescription_CreateInstance', [P, c.POINTER(P)], description, c.byref(instance))
                    active_instance = instance.value
                    call('FMOD_Studio_EventInstance_SetCallback', [P, CALLBACK, c.c_uint], instance, sound_played, 0x2000)
                    call('FMOD_Studio_EventInstance_Start', [P], instance)
                    state = c.c_int()
                    deadline = time.monotonic() + 10
                    for tick in range(6000):
                        time.sleep(0.001)
                        call('FMOD_Studio_System_Update', [P], system)
                        call('FMOD_System_Update', [P], core)
                        call('FMOD_Studio_EventInstance_GetPlaybackState', [P, c.POINTER(c.c_int)], instance, c.byref(state))
                        if state.value == 2 or time.monotonic() > deadline:
                            break
                    call('FMOD_Studio_System_FlushCommands', [P], system)
                    call('FMOD_Studio_System_Update', [P], system)
                    candidates = [name for name in observed if name in bank_keys]
                    result = dict(status='unresolved', sounds=sorted(observed), length_ms=length.value,
                                  parameters=parameters.value, stopped=state.value == 2)
                    if callback_errors:
                        result.update(status='error', error='; '.join(callback_errors))
                    elif state.value == 2 and len(candidates) == 1 and bank_keys.count(candidates[0]) == 1 and not nested_sounds and sound_lengths[candidates[0]] <= length.value + 100 and parameters.value == 0:
                        result.update(status='resolved', sample=candidates[0], asset=str(asset))
                    elif state.value == 2 and candidates and parameters.value == 0:
                        result.update(status='composite', samples=sorted(candidates), asset=str(asset), event=event)
                    elif state.value == 2 and not observed and length.value == 0 and parameters.value == 0:
                        result['status'] = 'empty'
                    results[key] = result
                except Exception as exc:
                    results[key] = dict(status='error', error=str(exc))
                finally:
                    if instance:
                        call('FMOD_Studio_EventInstance_Stop', [P, c.c_int], instance, 1)
                        call('FMOD_Studio_EventInstance_Release', [P], instance)
                    call('FMOD_Studio_System_FlushCommands', [P], system)
    finally:
        call('FMOD_Studio_System_Release', [P], system)
    return results


if __name__ == '__main__':
    request = json.loads(Path(sys.argv[1]).read_text(encoding='utf8'))
    result = run(request)
    Path(sys.argv[2]).write_text(json.dumps(result, ensure_ascii=False), encoding='utf8')
