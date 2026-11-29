"""External FMOD player. All files stay under this project; attachment is memory-only."""
import sys,os,json,time,threading,subprocess,wave,collections
from pathlib import Path
ROOT=Path(__file__).resolve().parent
DATA=ROOT/'Config/player';DATA.mkdir(exist_ok=True)
class RuntimePlayer:
 def __init__(self,notify=lambda text:None):
  self.notify=notify;self.session=None;self.script=None;self.lock=threading.RLock();self.count=0;self.story_ready=False;self.story_error=None
 @property
 def connected(self):return self.session is not None
 def message(self,message,data=None):
  payload=message.get('payload',message)
  with (DATA/'runtime-events.jsonl').open('a',encoding='utf8') as f:f.write(json.dumps(dict(time=time.time(),message=payload),ensure_ascii=False)+'\n')
  kind=payload.get('type')
  if kind=='replaced':self.notify('中文播放：'+payload['event'])
  elif kind=='story_dialogue' and not payload.get('matched'):self.notify('本句未匹配中文：'+payload.get('scene','')+' · '+payload.get('content','')[:32])
  elif kind in ('fatal','fallback','warning'):self.notify('保留原声：'+payload.get('message',''))
 def detached(self,*args):
  self.story_ready=False
  self.session=None;self.script=None;self.notify('游戏连接已断开，使用原声')
 def connect(self):
  with self.lock:
   if self.connected:return self.count
   self.story_ready=False;self.story_error=None
   sys.path.insert(0,str(ROOT/'tools/runtime-player'))
   temp=DATA/'tmp';temp.mkdir(exist_ok=True);os.environ['TMP']=str(temp);os.environ['TEMP']=str(temp)
   import frida
   device=frida.get_local_device();matches=[p for p in device.enumerate_processes() if p.name.lower()=='limbuscompany.exe']
   if len(matches)!=1:raise RuntimeError('请先打开一个《边狱巴士》游戏窗口，再连接游戏。')
   # Event names are read from the installed game's current string bank.
   from studio_event_cache import valid
   import studio_project
   if not valid(DATA,studio_project.game()):
    self.notify('正在更新游戏语音事件表')
    try:result=subprocess.run([sys.executable,'-I','-u',str(ROOT/'tools/player/export_events.py')],cwd=str(ROOT),stdin=subprocess.DEVNULL,capture_output=True,timeout=45,creationflags=0x08000000)
    except subprocess.TimeoutExpired as exc:
     trace=(exc.stdout or b'').decode('utf8',errors='replace');(DATA/'export-timeout.log').write_text(trace,encoding='utf8');raise RuntimeError('游戏事件表导出超时，阶段日志：'+str(DATA/'export-timeout.log'))
    if result.returncode:raise RuntimeError('读取游戏事件表失败：'+result.stderr.decode(errors='replace')[-500:])
    if not valid(DATA,studio_project.game()):raise RuntimeError('游戏事件表校验失败，请重新连接。')
   mapping,report=build_mapping();(DATA/'runtime-map-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
   session=device.attach(matches[0].pid)
   try:
    source=(ROOT/'tools/player/runtime_audio.js').read_text(encoding='utf-8-sig')
    from studio_story_player import story_bootstrap,build_story_mapping
    story_rows=[];story_count=0;story_available=False
    try:
     source+='\n'+story_bootstrap();story_available=True;story_rows,story_report=build_story_mapping()
     (DATA/'story-map-report.json').write_text(json.dumps(story_report,ensure_ascii=False,indent=2),encoding='utf8')
    except Exception as e:
     message='但丁/旁白暂未接入：'+str(e);self.notify(message);(DATA/'story-connection-error.log').write_text(message,encoding='utf8')
    script=session.create_script(source);script.on('message',self.message);script.load();script.exports_sync.configure(mapping)
    for _ in range(80):
     state=script.exports_sync.status()
     if state['ready']:break
     time.sleep(.1)
    if story_available:
     try:
      story_state=script.exports_sync.configurestory(story_rows)
      if not story_state.get('ready'):raise RuntimeError('剧情接口未就绪')
      story_count=len(story_rows)
      self.story_ready=True
      (DATA/'story-connection-error.log').unlink(missing_ok=True)
     except Exception as e:self.notify('但丁/旁白接入失败：'+str(e))
    if not state['ready']:raise RuntimeError('未找到兼容的 FMOD 接口，已取消接入；原声保持不变。')
   except Exception:
    try:script.exports_sync.shutdown()
    except Exception:pass
    session.detach();raise
   self.session=session;self.script=script;self.count=len(mapping)+story_count;session.on('detached',self.detached)
   self.notify(f'已连接游戏 · {self.count} 条可替换中文');return self.count
 def refresh(self):
  with self.lock:
   if not self.script:return
   mapping,report=build_mapping();self.count=self.script.exports_sync.configure(mapping)
   if not self.story_ready:return
   try:
    from studio_story_player import build_story_mapping
    rows,story_report=build_story_mapping()
    state=self.script.exports_sync.configurestory(rows)
    if not state.get('ready'):raise RuntimeError('剧情接口未就绪')
    self.count+=len(rows);self.story_error=None
    (DATA/'story-map-report.json').write_text(json.dumps(story_report,ensure_ascii=False,indent=2),encoding='utf8')
   except Exception as e:
    message=str(e)
    with (DATA/'story-refresh-errors.jsonl').open('a',encoding='utf8') as f:f.write(json.dumps(dict(time=time.time(),error=message),ensure_ascii=False)+'\n')
    if message!=self.story_error:self.notify('剧情映射刷新失败：'+message)
    self.story_error=message
 def disconnect(self):
  with self.lock:
   self.story_ready=False
   script,session=self.script,self.session;self.script=None;self.session=None
   try:
    if script:script.exports_sync.shutdown()
   finally:
    if session:session.detach()
   self.notify('已断开游戏，恢复原声')
def build_mapping():
 import studio_library as library
 events=set(json.loads((DATA/'events.json').read_text(encoding='utf8')))
 from studio_wave_index import WaveIndex
 audio=WaveIndex(ROOT.parent/'ChineseAudio',ROOT/'Config/player/wave-index.json')
 rows=library.rows();by=collections.defaultdict(list)
 sample_events=collections.defaultdict(list)
 for event in events:sample_events[event.rsplit('/',1)[-1]].append(event)
 story_events=collections.defaultdict(list)
 for event in events:
  if event.startswith('event:/Voice_Story/'):
   story_events[event.rsplit('/',1)[-1]].append(event)
 for row in rows:
  if not row.get('asset'):continue
  if row.get('playback_key'):continue
  sample=row.get('sample_key',row['key'])
  # UI classification does not decide which native event plays this sample.
  asset_scene=Path(row['asset']).name.removesuffix('.assets.bank')
  native_event='event:/Voice_Story/'+asset_scene+'/'+sample
  if row.get('source_type')!='剧情' and native_event in events:
   by[native_event].append(row);continue
  event='event:/Voice_Story/'+row['scene']+'/'+sample if row['tab']=='剧情' or row.get('source_type')=='剧情' else 'event:/Voice/'+sample
  if row['tab']=='剧情' or row.get('source_type')=='剧情':
   # Match the exact native voice key across every scene event that reuses it.
   for actual in story_events.get(sample,[]):by[actual].append(row)
  elif row.get('source_type')=='播报':
   actuals=[e for e in sample_events.get(sample,[]) if e.startswith('event:/BattleAnnouncer/')]
   if len(actuals)==1:by[actuals[0]].append(row)
  elif event in events:by[event].append(row)
 mapping={};ambiguous=[];invalid=[];missing=0
 # A repeated voice name may identify different audio in different scenes.
 # Prefer native occurrences in the event's own scene before cross-scene reuse.
 import studio_project as project
 occurrence_keys=collections.defaultdict(set)
 for occurrence in project.load(project.DATA/'story-occurrences.json',[]):
  occurrence_keys[occurrence['scene']].add(occurrence['key'])
 duplicate_assets={r['asset'] for event,choices in by.items() if not event.startswith('event:/Voice_Story/') and len({r['key'] for r in choices})>1 for r in choices}
 owner_paths={};owner_errors=[]
 if duplicate_assets:
  from studio_event_owners import owners
  try:owner_paths=owners(duplicate_assets)
  except Exception as exc:owner_errors.append(str(exc))
 for event,choices in by.items():
  if event.startswith('event:/Voice_Story/'):
   scene=event.rsplit('/',2)[-2]
   local=[r for r in choices if r['key'] in occurrence_keys.get(scene,set())]
   if local:choices=local
  elif len({r['key'] for r in choices})>1:
   owned=[r for r in choices if event in owner_paths.get(str(Path(r['asset']).with_name(Path(r['asset']).name.replace('.assets.bank','.bank'))),[])]
   if owned:choices=owned
  keys={r['key'] for r in choices}
  if len(keys)!=1:ambiguous.append(dict(event=event,keys=sorted(keys)));continue
  path,error=audio.check(choices[0]['key'])
  if error:invalid.append(dict(key=choices[0]['key'],error=error));continue
  if not path:missing+=1;continue
  mapping[event]=path
 audio.save()
 return mapping,dict(mapped=len(mapping),exact_events=len(by),missing_audio=missing,ambiguous=ambiguous,invalid=invalid,owner_errors=owner_errors,unvoiced_not_supported=sum(not r.get('asset') for r in rows))
