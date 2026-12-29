"""Read-only local dataset inventory. Actual use revalidates every file hash."""
from pathlib import Path
import json
from datetime import date, datetime
from engine import IST
from universe import SYMBOLS, ETF_SYMBOLS
FILES={s+'.json' for s in SYMBOLS+ETF_SYMBOLS+['^NSEI']}

def _json(p):
    try:
        x=json.loads(p.read_text())
        return x if isinstance(x,dict) else {}
    except (OSError,ValueError):return {}

def _describe(folder,kind,meta,root):
    present=set();size=0
    for name in FILES:
        p=folder/name
        try:
            if p.is_file():
                present.add(name);size+=p.stat().st_size
        except OSError:pass
    complete=len(present)==len(FILES)
    if not meta.get('available_through') and '^NSEI.json' in present:
        try:
            bench=_json(folder/'^NSEI.json')
            meta=dict(meta,available_through=datetime.fromtimestamp(max(bench['timestamp']),IST).date().isoformat(),download_through=bench.get('_paper_cache_asof'))
        except (KeyError,ValueError,TypeError,OSError):pass
    if kind=='Full historical cache':
        hashes=meta.get('files')
        ready=complete and isinstance(hashes,dict) and set(hashes)==FILES and bool(meta.get('available_through'))
        status='Saved · verified manifest' if ready else 'Partial / needs verification'
    elif kind=='Optional frozen snapshot':
        ready=complete and bool(meta.get('verified_at'))
        status='Saved · verified import' if ready else 'Partial / needs verification'
    else:
        ready=False
        status='Saved · original rolling window' if complete else 'Partial rolling window'
    try:relative=str(folder.relative_to(root))
    except ValueError:relative=str(folder)
    return {'kind':kind,'folder':relative,'files':len(present),'expected':len(FILES),'bytes':size,
            'available_through':meta.get('available_through'),'download_through':meta.get('download_through'),
            'verified_at':meta.get('verified_at'),'ready':ready,'status':status}

def inventory(root:Path,ui:Path,runtime:Path):
    records=[]
    full=ui/'history_full'
    for folder in sorted(full.glob('*'),reverse=True):
        if not folder.is_dir() or folder.is_symlink():continue
        try:date.fromisoformat(folder.name)
        except ValueError:continue
        meta=_json(folder/'_verified.json')
        records.append(_describe(folder,'Full historical cache',meta,root))
    snap=ui/'training_input'
    if (snap/'history').is_dir():
        meta=_json(snap/'verified.json')
        # The optional import marker only knows hashes derived from the original manifest.
        records.append(_describe(snap/'history','Optional frozen snapshot',meta,root))
    rolled=runtime/'history'
    if rolled.is_dir():
        records.append(_describe(rolled,'Live-paper rolling cache',{},root))
    return {'folder':str(full),'records':records,'size_bytes':sum(x['bytes'] for x in records),
            'expected_files':len(FILES),'ready_count':sum(bool(x['ready']) for x in records),
            'latest_available':max((x['available_through'] for x in records if x['ready'] and x['available_through']),default=None)}
