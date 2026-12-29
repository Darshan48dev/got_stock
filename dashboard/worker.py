"""Subprocess adapter. Core functions are invoked unchanged.
Credential UI and quote telemetry are the only instrumentation.
"""
import builtins, hashlib, json, os, sys, signal
from datetime import datetime, date
from pathlib import Path
from dashboard.data import ROOT, UI, atomic, now_ist

def main():
    request=json.loads(sys.stdin.readline())
    kind=request['kind']
    if kind=='history':
        from dashboard.history import ensure_history
        cache, actual, source=ensure_history(ROOT,request['through'])
        print('Verified 517 historical data files through',actual,flush=True)
        print('Saved in',str(cache.relative_to(ROOT)),flush=True)
        print('Source:',source,flush=True)
        return
    if kind=='prediction':
        from dashboard.data import read_json
        import trade
        model=request.get('model','original')
        asof=request.get('asof')
        if model=='original' and not asof and request.get('mode','legacy')!='research':
            sys.argv=['trade.py','prepare'];trade.main()
            (UI/'research_signal.json').unlink(missing_ok=True)
            return
        from dashboard.history import ensure_history
        from signals import signals
        requested=asof or now_ist().date().isoformat()
        trained_through='2024-12-31' if model=='original' else model
        if requested<trained_through:raise ValueError('Selected model was trained after the requested date. Train an earlier dated model first.')
        cache,actual,source=ensure_history(ROOT,requested)
        if actual<trained_through:raise ValueError('Completed data precedes the selected model cutoff. Train an earlier model.')
        if model=='original':
            path=ROOT/'models.joblib'
            meta=read_json(ROOT/'training_manifest.json') or {}
            expected=meta.get('model_sha256')
        else:
            meta=read_json(UI/'dated_models'/(model+'.json')) or {}
            path=UI/'dated_models'/(model+'.joblib')
            expected=meta.get('sha256')
        if not expected or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:raise RuntimeError('Model checksum mismatch; retrain or restore the supplied model.')
        print('Ranking stocks and ETFs using original prediction functions.',flush=True)
        result=signals(cache,path,actual)
        result.update(source=source,model_cutoff=trained_through,requested_asof=requested,generated_at=now_ist().isoformat())
        atomic(UI/'research_signal.json',result)
        print('Research ranking saved:',actual,'model trained through',trained_through,flush=True)
        return
    if kind=='training':
        from dashboard.history import train_asof
        metadata=train_asof(ROOT,request['cutoff'])
        atomic(UI/'training_status.json',metadata)
        print('Training complete. New dated model saved separately; live paper bot model unchanged.',flush=True)
        return
    if kind=='replay':
        from dashboard.replay import run
        run(ROOT,request['start_date'],request['end_date'],request['capital'])
        print('Historical replay complete. No live paper account or broker orders were changed.',flush=True)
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
