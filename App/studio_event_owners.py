"""Offline bank ownership lookup; cached and isolated from the game process."""
import json,sys,subprocess,hashlib
from pathlib import Path

def owners(assets):
 import studio_project as p
 from studio_event_cache import signature
 banks=sorted({str(Path(a).with_name(Path(a).name.replace('.assets.bank','.bank'))) for a in assets})
 stamp=[]
 for name in banks:
  f=Path(name)
  if f.is_file():stamp.append([name,f.stat().st_size,f.stat().st_mtime_ns])
 fingerprint=hashlib.sha256(json.dumps([signature(p.game()),stamp]).encode()).hexdigest()
 cache=p.DATA/'player'/('bank-owners-'+fingerprint+'.json')
 if cache.is_file():return p.load(cache,{})
 request=json.dumps(dict(game=str(p.game()),banks=[s[0] for s in stamp]))
 result=subprocess.run([sys.executable,'-I',str(Path(__file__).resolve())],input=request,capture_output=True,text=True,encoding='utf8',timeout=20,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
 result.check_returncode();data=json.loads(result.stdout)
 cache.parent.mkdir(parents=True,exist_ok=True)
 temp=cache.with_suffix('.tmp');temp.write_text(json.dumps(data),encoding='utf8');temp.replace(cache)
 return data

def export(request):
 import ctypes as c
 from studio_event_cache import inputs
 strings,dll=inputs(Path(request['game']));library=c.CDLL(str(dll));P=c.c_void_p
 def call(name,types,*args):
  fn=getattr(library,name);fn.argtypes=types;fn.restype=c.c_int
  code=fn(*args)
  if code:raise RuntimeError((name,code))
 s=P();call('FMOD_Studio_System_Create',[c.POINTER(P),c.c_uint],c.byref(s),0x20200)
 def load(path):
  b=P();call('FMOD_Studio_System_LoadBankFile',[P,c.c_char_p,c.c_uint,c.POINTER(P)],s,str(path).encode('utf8'),0,c.byref(b));return b
 output={}
 try:
  core=P();call('FMOD_Studio_System_GetCoreSystem',[P,c.POINTER(P)],s,c.byref(core))
  call('FMOD_System_SetOutput',[P,c.c_int],core,2)
  call('FMOD_Studio_System_Initialize',[P,c.c_int,c.c_uint,c.c_uint,P],s,64,4,0,None)
  load(strings.parent/'Master.bank');load(strings)
  for name in request['banks']:
   b=load(name);count=c.c_int()
   call('FMOD_Studio_Bank_GetEventCount',[P,c.POINTER(c.c_int)],b,c.byref(count))
   events=(P*count.value)()
   call('FMOD_Studio_Bank_GetEventList',[P,c.POINTER(P),c.c_int,c.POINTER(c.c_int)],b,events,count.value,c.byref(count))
   paths=[]
   for event in events:
    buffer=c.create_string_buffer(4096);n=c.c_int()
    call('FMOD_Studio_EventDescription_GetPath',[P,P,c.c_int,c.POINTER(c.c_int)],event,buffer,len(buffer),c.byref(n));paths.append(buffer.value.decode('utf8'))
   output[name]=paths;call('FMOD_Studio_Bank_Unload',[P],b)
 finally:call('FMOD_Studio_System_Release',[P],s)
 return output

if __name__=='__main__':
 sys.path.insert(0,str(Path(__file__).resolve().parent))
 print(json.dumps(export(json.load(sys.stdin))))
