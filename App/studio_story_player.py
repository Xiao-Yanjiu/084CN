"""Strict native-dialogue identities for Dante/narrator. No fuzzy text matching."""
import collections, json, wave, hashlib, re
from pathlib import Path
ROOT=Path(__file__).resolve().parent


def native_rows(records, idx):
 import studio_project as p
 if idx<=-1000000:
  position=-idx-1000000
  if not 0<=position<len(records):return []
  original_id=p.dialogue_id(records[position])
  if original_id is None or sum(p.dialogue_id(r)==original_id for r in records)>1:return [records[position]]
  return []
 return [r for r in records if p.dialogue_id(r)==idx]

def build_story_mapping():
 import studio_library as library
 import studio_project as p
 from studio_wave_index import WaveIndex
 audio=WaveIndex(ROOT.parent/'ChineseAudio',ROOT/'Config/player/wave-index.json')
 rows=library.rows()
 variants=collections.defaultdict(set)
 for r in rows:
  if r.get('asset') and r.get('source_type')=='剧情':variants[r.get('sample_key',r['key'])].add(r['key'])
 conflicts={voice for voice,texts in variants.items() if len(texts)>1}
 with p.connection() as c:
  identities={r['key']:(r['scene'],r['line_id']) for r in c.execute('select * from native_sources')}
 result=[]; rejected=[]; files={}
 for row in rows:
  if row.get('source_type')!='剧情':continue
  if row.get('asset') and row.get('sample_key',row['key']) not in conflicts and row.get('speaker') not in ('__dante__','__narrator__'):continue
  path,error=audio.check(row['key'])
  if error:rejected.append(row['key']);continue
  if not path:continue
  identity=identities.get(row['key'])
  if not identity or identity[0]!=row['scene']:rejected.append(row['key']);continue
  scene,idx=identity
  if scene not in files:
   src=p.game()/'Assets/Resources_moved/Localize/kr/StoryData'/('KR_'+scene+'.json')
   files[scene]=p.load(src,{}).get('dataList',[])
  native=native_rows(files[scene],idx)
  if len(native)!=1:rejected.append(row['key']);continue
  n=native[0];model=n.get('model') or '';teller=n.get('teller') or ''
  speaker='__dante__' if any(re.fullmatch(r'(?:프롤로그)?단테\d*', name) for name in (model,teller)) else '__narrator__' if not model and not teller else ''
  voiced=bool(row.get('asset'))
  if not voiced and speaker!=row['speaker']:rejected.append(row['key']);continue
  result.append(dict(scene=scene,id=idx,key=row['key'],speaker=speaker,model=model,teller=teller,text=row['text'],korean=n.get('content') or '',voice=row.get('sample_key',row['key']) if voiced else '',file=path))
 # Expand exact native occurrences; UI classification never limits playback lookup.
 bykey={r['key']:r for r in result};seen={(r['scene'],r['id'],r['key']) for r in result}
 for occurrence in p.load(p.DATA/'story-occurrences.json',[]):
  base=bykey.get(occurrence['key']);identity=(occurrence['scene'],occurrence['id'],occurrence['key'])
  if not base or identity in seen:continue
  scene,idx=occurrence['scene'],occurrence['id']
  if scene not in files:
   files[scene]=p.load(p.game()/'Assets/Resources_moved/Localize/kr/StoryData'/('KR_'+scene+'.json'),{}).get('dataList',[])
  records=files[scene]
  matches=native_rows(records,idx)
  if len(matches)!=1:continue
  n=matches[0]
  if (n.get('model') or '')!=base['model'] or (n.get('teller') or '')!=base['teller']:continue
  result.append(dict(base,scene=scene,id=idx,korean=n.get('content') or ''));seen.add(identity)
 audio.save()
 return result,dict(mapped=len(result),rejected=rejected)

def story_bootstrap():
 import studio_project as p
 mapping=p.load(ROOT/'Config/player/il2cpp-api-map.json',{})
 player=p.game().parent/'UnityPlayer.dll'
 # Standard exports are resolved from the running game on every connection.
 # Obfuscated legacy names are trusted only for their verified binary version.
 legacy=mapping.get('symbols',{}) if mapping.get('unity_sha256')==hashlib.sha256(player.read_bytes()).hexdigest() else {}
 return 'const storyApiNames='+json.dumps(legacy)+';\n'+(ROOT/'tools/player/runtime_story.js').read_text(encoding='utf-8-sig')
