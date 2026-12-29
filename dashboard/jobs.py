"""One explicit background job at a time keeps core caches and state consistent."""
import ipaddress, json, math, os, subprocess, sys, threading, time, signal, hashlib, zipfile, shutil
from pathlib import Path
from datetime import date
from dashboard.data import ROOT, RUNTIME, UI, SYMS, read_json, atomic, now_ist, market_status

class Manager:
    def __init__(self):
        self.lock=threading.RLock();self.proc=None;self.job={'kind':None,'state':'Idle','started_at':None,'finished_at':None,'progress':None,'logs':[]}
        self.secrets=[]
    def view(self):
        with self.lock:return json.loads(json.dumps(self.job))
    def busy(self):
        with self.lock:return self.proc is not None
    def add_log(self,line):
        # Never allow credentials from a request to surface in UI/logs.
        with self.lock:
            for s in self.secrets:
                if s:line=line.replace(s,'[redacted]')
            self.job['logs'].append({'time':now_ist().isoformat(),'message':line[:1500]})
            self.job['logs']=self.job['logs'][-180:]
            import re
            m=re.search(r'history: (\d+)/517',line)
            if m:self.job['progress']={'label':'Downloading existing universe','done':int(m[1]),'total':517}
            elif 'Fitting original models' in line:self.job['progress']={'label':'Fitting existing models','done':None,'total':None}
            else:
                m=re.search(r'Replay: (\d+)/(\d+) sessions completed',line)
                if m:self.job['progress']={'label':'Replaying historical sessions','done':int(m[1]),'total':int(m[2])}
                elif 'preparing original daily features' in line:self.job['progress']={'label':'Calculating original historical features','done':None,'total':None}

    def start(self,kind,body):
        with self.lock:
            if self.busy():raise RuntimeError('Another task is running. Stop it or wait for it to finish.')
            req={'kind':kind}
            if kind=='history':
                req['through']=date.fromisoformat(str(body.get('through') or now_ist().date())).isoformat()
                if date.fromisoformat(req['through'])>now_ist().date():raise ValueError('History date cannot be in the future.')
            elif kind=='training':
                req['cutoff']=date.fromisoformat(str(body.get('cutoff') or now_ist().date())).isoformat()
                if date.fromisoformat(req['cutoff'])>now_ist().date():raise ValueError('Training date cannot be in the future.')
            elif kind=='prediction':
                if body.get('asof'):
                    req['asof']=date.fromisoformat(str(body['asof'])).isoformat()
                    if date.fromisoformat(req['asof'])>now_ist().date():raise ValueError('Prediction date cannot be in the future.')
                model=str(body.get('model') or 'original')
                if model!='original':
                    model=date.fromisoformat(model).isoformat()
                    if not (UI/'dated_models'/(model+'.json')).is_file() or not (UI/'dated_models'/(model+'.joblib')).is_file():
                        raise ValueError('Train the selected dated model first.')
                req['model']=model
                mode=body.get('mode','legacy')
                if mode not in ('legacy','research','live'):raise ValueError('Unknown prediction mode.')
                if mode=='live' and (model!='original' or req.get('asof')):raise ValueError('Live paper preparation requires the original model and latest session.')
                req['mode']=mode
            elif kind=='replay':
                start=date.fromisoformat(str(body.get('start_date','')))
                end=date.fromisoformat(str(body.get('end_date') or now_ist().date()))
                if start>end or end>now_ist().date():raise ValueError('Choose a historical date range ending on or before today.')
                capital=float(body.get('capital'))
                if not math.isfinite(capital) or capital<=0:raise ValueError('Enter positive virtual capital.')
                req.update(start_date=start.isoformat(),end_date=end.isoformat(),capital=capital)
            elif kind in ('quotes','bot'):
                auth=body.get('auth',{})
                allowed=('api_key','public_ip','jwt','client_code','pin','totp','local_ip')
                auth={k:str(auth.get(k,'')).strip() for k in allowed}
                if not auth['api_key'] or not auth['public_ip']:raise ValueError('Enter your SmartAPI key and public IP locally.')
                ipaddress.ip_address(auth['public_ip'])
                if auth['local_ip']:ipaddress.ip_address(auth['local_ip'])
                if not auth['jwt'] and not(auth['client_code'] and auth['pin'] and len(auth['totp'])==6 and auth['totp'].isdigit()):
                    raise ValueError('Provide a current JWT, or client code, PIN and six-digit TOTP.')
                req['auth']=auth
                if kind=='quotes':
                    syms=list(dict.fromkeys(str(s).upper() for s in body.get('symbols',[])))
                    if not syms or len(syms)>50 or any(s not in SYMS for s in syms):raise ValueError('Select 1–50 symbols from the existing stock/ETF universe.')
                    req['symbols']=syms
                else:
                    status=market_status()
                    if status['state']!='Open':raise RuntimeError('Core paper-trading window is not open. You can prepare a prediction or check quotes instead.')
                    # Refuse to burn a short-lived OTP downloading 517 files. Original run still validates signal/date.
                    from trade import expected_session,get_sessions
                    prev=expected_session(now_ist().date(),get_sessions()).isoformat()
                    if not (RUNTIME/'signals'/(prev+'.json')).exists():raise RuntimeError('Run Prediction first to prepare the preceding completed session, then start paper trading.')
                    cap=float(body.get('capital'))
                    if not math.isfinite(cap) or cap<=0:raise ValueError('Enter a positive virtual capital amount.')
                    req.update(capital=cap,poll=15)
            else:raise ValueError('Unknown job.')
            UI.mkdir(exist_ok=True)
            self.secrets=[v for k,v in req.get('auth',{}).items() if k in ('api_key','jwt','client_code','pin','totp') and v]
            self.job={'kind':kind,'state':'Running','started_at':now_ist().isoformat(),'finished_at':None,'progress':{'label':'Starting','done':None,'total':None},'logs':[]}
            env=dict(os.environ,PYTHONUNBUFFERED='1',OPENBLAS_NUM_THREADS='2',OMP_NUM_THREADS='2')
            for var in ('ANGEL_API_KEY','ANGEL_JWT','ANGEL_PUBLIC_IP'):env.pop(var,None)
            self.proc=subprocess.Popen([sys.executable,'-m','dashboard.worker'],cwd=ROOT,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,start_new_session=True,bufsize=1)
            proc=self.proc
            proc.stdin.write(json.dumps(req)+'\n');proc.stdin.close()
            threading.Thread(target=self._read,args=(proc,),daemon=True).start()
            return self.view()
    def _read(self,proc):
        try:
            for line in proc.stdout:self.add_log(line.rstrip())
            code=proc.wait()
        except Exception:code=1
        with self.lock:
            if self.proc is not proc:return
            stopped=self.job['state']=='Stopping'
            self.job.update(state='Stopped' if stopped else 'Complete' if code==0 else 'Failed',finished_at=now_ist().isoformat(),progress=None)
            self.secrets=[];self.proc=None
            try:atomic(UI/'last_job.json',self.job)
            except OSError:pass
    def stop(self):
        with self.lock:
            if not self.busy():return self.view()
            self.job['state']='Stopping'
            try:os.killpg(self.proc.pid,signal.SIGINT)
            except ProcessLookupError:pass
            return self.view()
    def import_snapshot(self,path):
        with self.lock:
            if self.busy():raise RuntimeError('Wait for the running task to finish.')
            manifest=read_json(ROOT/'training_manifest.json')
            expected=manifest['files']
            dest=UI/'training_input';temp=UI/'training_import_tmp'
            shutil.rmtree(temp,ignore_errors=True);(temp/'history').mkdir(parents=True)
            try:
                with zipfile.ZipFile(path) as z:
                    names={x.filename:x for x in z.infolist()}
                    if sum(i.file_size for i in z.infolist())>220_000_000:raise ValueError('Snapshot is unexpectedly large.')
                    for name,sha in expected.items():
                        if '/' in name or '..' in name:raise ValueError('Invalid manifest.')
                        member='history/'+name
                        if member not in names:raise ValueError('ZIP is missing '+name)
                        raw=z.read(names[member])
                        if hashlib.sha256(raw).hexdigest()!=sha:raise ValueError('Snapshot checksum mismatch: '+name)
                        (temp/'history'/name).write_bytes(raw)
                atomic(temp/'verified.json',{'files':len(expected),'verified_at':now_ist().isoformat()})
                shutil.rmtree(dest,ignore_errors=True);temp.replace(dest)
                return {'files':len(expected),'message':'All original training file checksums verified.'}
            finally:shutil.rmtree(temp,ignore_errors=True)
MANAGER=Manager()
