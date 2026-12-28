"""Subprocess adapter. Core functions are invoked unchanged.
Credential UI and quote telemetry are the only instrumentation.
"""
import builtins, hashlib, json, os, sys, signal
from datetime import datetime
from pathlib import Path
from dashboard.data import ROOT, UI, atomic, now_ist

def main():
    request=json.loads(sys.stdin.readline())
    kind=request['kind']
    if kind=='prediction':
        import trade
        sys.argv=['trade.py','prepare']+(['--asof',request['asof']] if request.get('asof') else []);trade.main();return
    if kind=='training':
        from signals import train
        from dashboard.data import SYMS,read_json
        archive=UI/'training_input';manifest=read_json(ROOT/'training_manifest.json')
        for name,want in manifest['files'].items():
            p=archive/'history'/name
            if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=want:
                raise RuntimeError("Training input integrity check failed; reimport the original snapshot.")
        if hashlib.sha256((ROOT/'models.joblib').read_bytes()).hexdigest()!=manifest['model_sha256']:
            raise RuntimeError("Supplied model checksum mismatch.")
        print("Verified original frozen training inputs. Fitting original models (progress percentage not exposed).",flush=True)
        path=UI/'retrained.joblib';tmp=UI/'retrained.tmp.joblib'
        train(archive/'history',tmp)
        tmp.replace(path)
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        atomic(UI/'training_status.json',{'finished_at':now_ist().isoformat(),'artifact':'dashboard_data/retrained.joblib','sha256':digest,'identical_to_original':digest==manifest['model_sha256'],'status':'Complete','active_model':'Original frozen models.joblib; retrained artifact is separate'})
        print("Training complete. Original model unchanged; retrained artifact saved separately.",flush=True)
        return
    if kind not in ('quotes','bot'):raise RuntimeError('Unknown operation.')
    import angel_feed, trade
    from engine import IST
    auth=request.get('auth',{})
    for key,name in [('api_key','ANGEL_API_KEY'),('public_ip','ANGEL_PUBLIC_IP'),('jwt','ANGEL_JWT')]:
        if auth.get(key):os.environ[name]=auth[key]
        else:os.environ.pop(name,None)
    original_input=builtins.input
    def local_input(prompt=''):
        # Known existing prompts only; no arbitrary interactive command execution.
        for term,name in [('client code','client_code'),('Local IP','local_ip'),('public IP','public_ip')]:
            if term.lower() in prompt.lower() and auth.get(name):return auth[name]
        raise RuntimeError("Missing required input in local broker settings.")
    def local_hidden(prompt=''):
        if 'PIN' in prompt:return auth.get('pin') or ''
        if 'TOTP' in prompt:return auth.get('totp') or ''
        if 'key' in prompt:return auth.get('api_key') or ''
        raise RuntimeError('Unexpected credential prompt.')
    builtins.input=local_input;angel_feed.getpass=local_hidden
    CoreFeed=angel_feed.AngelFeed
    def telemetry(value):
        try:atomic(UI/'quotes.json',value)
        except (OSError,ValueError,TypeError):pass
    class ObservedFeed(CoreFeed):
        """Transparent read-only telemetry, returns the exact original quote objects."""
        def __init__(self):
            telemetry({'status':'Connecting','checked_at':now_ist().isoformat(),'quotes':{}})
            try:super().__init__()
            except Exception:
                telemetry({'status':'Connection failed','checked_at':now_ist().isoformat(),'quotes':{}})
                raise
            telemetry({'status':'Authenticated; awaiting quotes','checked_at':now_ist().isoformat(),'quotes':{}})
        def quotes(self,symbols):
            try:result=super().quotes(symbols)
            except Exception:
                telemetry({'status':'Quote request failed','checked_at':now_ist().isoformat(),'quotes':{}})
                raise
            stamp=now_ist()
            # A telemetry file failure must never change the original engine result.
            try:
                out={s:{'ltp':q.ltp,'bid':q.bid,'ask':q.ask,'feed_time':q.time.isoformat(),'trade_time':q.trade_time.isoformat(),'valid':q.valid(stamp)} for s,q in result.items()}
                telemetry({'status':'Quotes received' if result else 'No usable quotes','checked_at':stamp.isoformat(),'quotes':out})
            except (OSError,ValueError,TypeError):pass
            return result
    angel_feed.AngelFeed=ObservedFeed
    try:
        if kind=='quotes':sys.argv=['trade.py','quotes',*request['symbols']]
        else:sys.argv=['trade.py','run','--capital',str(request['capital']),'--poll',str(request.get('poll',15))]
        trade.main()
    finally:
        builtins.input=original_input
        # Credential strings never persisted and this short-lived worker now exits.
if __name__=='__main__':
    try:main()
    except KeyboardInterrupt:print('Stopped. Existing saved state remains.',flush=True)
    except Exception as exc:
        # Core error strings use generic status/errors. Do not log arbitrary exception contents for auth workflows.
        if isinstance(exc,(RuntimeError,ValueError,KeyError)):print('Stopped safely:',str(exc),flush=True)
        else:print('Stopped safely:',type(exc).__name__,flush=True)
        sys.exit(1)
