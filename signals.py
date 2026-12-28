"""Feature and model definitions from the delivered notebooks."""
import json, datetime, time, os, urllib.request, urllib.parse
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd
import joblib
from sklearn.ensemble import HistGradientBoostingRegressor, HistGradientBoostingClassifier
from universe import SYMBOLS, INDUSTRIES, ETF_SYMBOLS
IND_FEATURES=['sector','rel1','r5','r20','r63','r126','r252','risk63','sd63','dist63','ma200']

def read_price(path):
    data = json.loads(path.read_text())
    q = data["indicators"]["quote"][0]
    adjusted = np.array(data["indicators"]["adjclose"][0]["adjclose"], dtype=float)
    t = pd.to_datetime(data["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata").tz_localize(None).normalize()
    frame = pd.DataFrame({k:np.array(q[k],dtype=float) for k in ["open","high","low","close"]},index=t)
    factor = adjusted/frame.close
    frame = frame.mul(factor,axis=0).dropna().sort_index()
    frame = frame[~frame.index.duplicated()]
    frame = frame[(frame>0).all(axis=1)&(frame.high>=frame[["open","close"]].max(axis=1)-1e-6)&(frame.low<=frame[["open","close"]].min(axis=1)+1e-6)]
    return frame


def features(DATA_DIR, asof):
    market=read_price(DATA_DIR/"^NSEI.json").close.loc[:asof]
    calendar=market.index.sort_values().unique()
    assets=[]; prices=[]; prevs=[]; liquid=[]; volumes=[]; stock_frames=[]
    for symbol in SYMBOLS:
        path=DATA_DIR/(symbol+".json")
        z=read_price(path).loc[:asof]
        d=json.loads(path.read_text()); q=d["indicators"]["quote"][0]
        ts=pd.to_datetime(d["timestamp"],unit="s",utc=True).tz_convert("Asia/Kolkata").tz_localize(None).normalize()
        v=pd.Series(np.array(q["volume"],float),index=ts).sort_index()
        v=v[~v.index.duplicated()]
        turnover=pd.Series(np.array(q["close"],float)*np.array(q["volume"],float),index=ts).sort_index()
        turnover=turnover[~turnover.index.duplicated()].rolling(20,min_periods=15).median()
        assets.append(symbol)
        prices.append(z.reindex(calendar).to_numpy())
        prevs.append(z.close.shift(1).reindex(calendar).to_numpy())
        liquid.append(turnover.reindex(z.index).shift(1).reindex(calendar).to_numpy()>=1e8)
        volumes.append(v.reindex(calendar).to_numpy())
        stock_frames.append(z)

    # Price arrays are asset × date × OHLC; use only prior-close information to screen orders.
    A=np.array(prices)
    P=np.array(prevs)
    L=np.array(liquid)
    V=pd.DataFrame(np.array(volumes).T,index=calendar,columns=assets)
    close=pd.DataFrame(A[:,:,3].T,index=calendar,columns=assets)
    high=pd.DataFrame(A[:,:,1].T,index=calendar,columns=assets)
    low=pd.DataFrame(A[:,:,2].T,index=calendar,columns=assets)
    daily_return=close.pct_change(fill_method=None)
    print(f"{len(assets)} stocks, {len(calendar)} NIFTY sessions")
    mg=market.reindex(calendar)
    mr=mg.pct_change(fill_method=None)
    marketup=mg>mg.rolling(200).mean()

    A=np.ascontiguousarray(A.transpose(1,0,2),dtype=np.float64)
    P=np.ascontiguousarray(P.T,dtype=np.float64); L=np.ascontiguousarray(L.T,dtype=np.uint8)
    asset=assets; o=pd.DataFrame(A[:,:,0],index=calendar,columns=asset)
    hi=pd.DataFrame(A[:,:,1],index=calendar,columns=asset);lo=pd.DataFrame(A[:,:,2],index=calendar,columns=asset)
    close=pd.DataFrame(A[:,:,3],index=calendar,columns=asset)
    ret=close.pct_change(fill_method=None);r5=close.pct_change(5,fill_method=None);r20=close.pct_change(20,fill_method=None);r63=close.pct_change(63,fill_method=None);r126=close.pct_change(126,fill_method=None)
    rv=V/V.rolling(20,min_periods=15).median().shift(1);ma50=close.rolling(50).mean();ma200=close.rolling(200).mean();up=close>ma200
    CLV=(close-lo)/(hi-lo).replace(0,np.nan)
    resid=ret.sub(mr,axis=0);zscore=(resid-resid.rolling(60).mean().shift(1))/resid.rolling(60).std().shift(1)
    tr=pd.DataFrame(np.maximum((hi-lo).to_numpy(),np.maximum((hi-close.shift(1)).abs().to_numpy(),(lo-close.shift(1)).abs().to_numpy())),index=calendar,columns=asset)
    atr=tr.rolling(14).mean().shift(1)
    r20rel=r20.sub(mg.pct_change(20,fill_method=None),axis=0)
    r126rel=r126.sub(mg.pct_change(126,fill_method=None),axis=0)
    r10range=(hi.rolling(10).max()-lo.rolling(10).min())/close
    M=np.ascontiguousarray((calendar.year-2015)*12+calendar.month-1,dtype=np.int32);nmonths=int(M.max())+1
    r3=close.pct_change(3,fill_method=None);r10=close.pct_change(10,fill_method=None);r42=close.pct_change(42,fill_method=None);r252=close.pct_change(252,fill_method=None)
    sd20=ret.rolling(20).std();sd63=ret.rolling(63).std();sd126=ret.rolling(126).std()
    dist52=close/hi.rolling(252).max();dist20=close/hi.shift(1).rolling(20).max();dist63=close/hi.shift(1).rolling(63).max()
    ma20=close.rolling(20).mean()
    rank=lambda d:d.rank(axis=1,pct=True)
    sector_rel=pd.DataFrame(np.nan,index=calendar,columns=asset)
    industry=pd.Series(INDUSTRIES).reindex(asset)
    for sec in industry.dropna().unique():
     members=industry[ industry==sec].index
     if len(members)<4:continue
     sector_rel[members]=r63[members].sub(r63[members].mean(axis=1),axis=0)
    feature_dict={
     'r1':ret,'r3':r3,'r5':r5,'r10':r10,'r20':r20,'r42':r42,'r63':r63,'r126':r126,'r252':r252,
     'sd20':sd20,'sd63':sd63,'sd126':sd126,'volume':rv,'candle':CLV,'atr':atr/close,
     'dist20':dist20,'dist63':dist63,'dist252':dist52,'ema':close/ma20,'ma50':close/ma50,'ma200':close/ma200,
     'sector':sector_rel,'rel1':resid,'volumeacc':(np.sign(ret)*V).rolling(20).sum()/V.rolling(20).sum(),'gap':o/close.shift(1)-1,'risk63':r63/sd63,'mom_accel':r20-r20.shift(20)
    }
    X=np.stack([((x.rank(axis=1,pct=True).fillna(.5)-.5)*2).to_numpy(dtype=np.float32) for x in feature_dict.values()],axis=-1)
    D,N,F=X.shape
    valid=close.notna().to_numpy()
    M=np.ascontiguousarray((calendar.year-2015)*12+calendar.month-1,dtype=np.int32)
    if calendar[-1] != pd.Timestamp(asof): raise RuntimeError("Nifty history missing expected signal session")
    return locals()

def train(cache, output):
    f=features(Path(cache), "2024-12-31")
    X, o, valid, calendar = (f[k] for k in ('X','o','valid','calendar'))
    D,N,F=X.shape
    y=o.shift(-11)/o.shift(-1)-1
    begin=int(calendar.searchsorted("2025-01-01"))
    train_mask=(valid & y.notna().to_numpy() & (np.arange(D)[:,None]>=int(calendar.searchsorted("2016-01-01"))) & (np.arange(D)[:,None]<begin-11) & (np.arange(D)[:,None]%2==0))
    models={}
    for kind,names in [('regressor',IND_FEATURES),('classifier',list(f['feature_dict']))]:
        ind=[list(f['feature_dict']).index(k) for k in names]
        XX=np.ascontiguousarray(X[:,:,ind])
        common=dict(max_leaf_nodes=15,min_samples_leaf=400,l2_regularization=30.,learning_rate=.075,random_state=42)
        if kind=='classifier':
            labels=(y.rank(axis=1,pct=True)>.75).to_numpy()
            estimator=HistGradientBoostingClassifier(max_iter=50,**common)
            estimator.fit(XX[train_mask],labels[train_mask])
        else:
            labels=y.sub(y.median(axis=1),axis=0).clip(-.35,.35).to_numpy(dtype=np.float32)
            estimator=HistGradientBoostingRegressor(max_iter=45,**common)
            mask=train_mask & np.isfinite(labels)
            estimator.fit(XX[mask],labels[mask])
        models[kind]=(estimator,ind)
    joblib.dump(models,output,compress=3)

def turnover_and_close(cache,symbol,asof):
    d=json.loads((Path(cache)/(symbol+'.json')).read_text())
    q=d['indicators']['quote'][0]
    t=pd.to_datetime(d['timestamp'],unit='s',utc=True).tz_convert('Asia/Kolkata').tz_localize(None).normalize()
    raw=pd.DataFrame({'close':q['close'],'volume':q['volume']},index=t).sort_index()
    raw=raw[~raw.index.duplicated(keep='last')].loc[:asof]
    if pd.Timestamp(asof) not in raw.index or not np.isfinite(raw.loc[asof,'close']) or raw.loc[asof,'close']<=0:
        return np.nan,np.nan
    return float((raw.close*raw.volume).rolling(20,min_periods=15).median().iloc[-1]),float(raw.loc[asof,'close'])

def signals(cache,model_path,asof):
    cache=Path(cache); f=features(cache,asof)
    models=joblib.load(model_path) # Only load the supplied, locally created model.
    bull=bool(f['marketup'].iloc[-1])
    model,ind=models['regressor' if bull else 'classifier']
    XX=f['X'][-1][:,ind]
    scores=model.predict(XX) if bull else model.predict_proba(XX)[:,1]
    liquidity={}; raw={}
    for s in SYMBOLS+ETF_SYMBOLS:
        liquidity[s],raw[s]=turnover_and_close(cache,s,asof)
    liquid=f['valid'][-1] & np.array([liquidity[s]>=1e8 for s in SYMBOLS]) & np.isfinite(scores)
    ranked=np.argsort(-np.where(liquid,scores,-np.inf))
    ok=liquid & (f['r63'].iloc[-1].to_numpy()>0)
    stock=[SYMBOLS[i] for i in ranked if ok[i]]
    etfs=[]
    for s in ETF_SYMBOLS:
        p=read_price(cache/(s+'.json')).loc[:asof].close.reindex(f['calendar'])
        score=p.pct_change(3,fill_method=None).iloc[-1]
        if pd.notna(score) and p.iloc[-1]>p.rolling(50).mean().iloc[-1] and liquidity[s]>=1e7:
            etfs.append(float(score))
        else:etfs.append(-np.inf)
    etf=[ETF_SYMBOLS[i] for i in np.argsort(-np.array(etfs)) if np.isfinite(etfs[i])]
    if len(stock)<10 or not etf: raise RuntimeError("Insufficient ranked candidates; no new entries")
    coverage=sum(np.isfinite(raw[s]) for s in SYMBOLS+ETF_SYMBOLS)/len(raw)
    if coverage<.98: raise RuntimeError(f"Only {coverage:.1%} latest-date coverage; refusing to rank incomplete universe")
    return dict(asof=asof,regime="bull / industry" if bull else "bear / classifier",
                stocks=stock,etfs=etf,raw_closes={s:v for s,v in raw.items() if np.isfinite(v)},coverage=coverage)

def fetch_history(cache,asof,full=False):
    """Refresh each full rolling window; do not splice incompatible adjustments."""
    cache=Path(cache); cache.mkdir(parents=True,exist_ok=True)
    end=pd.Timestamp(asof)+pd.Timedelta(days=1)
    start=pd.Timestamp("2015-01-01") if full else end-pd.Timedelta(days=600)
    def get(s):
        p=cache/(s+'.json'); ticker=s if s=='^NSEI' else s+'.NS'
        if p.exists():
            try:
                prior=json.loads(p.read_text())
                if prior.get("_paper_cache_asof")==asof and prior.get("_paper_cache_full")==full and prior.get("timestamp"):
                    return s,None
            except (OSError,ValueError): pass
        url=f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker,safe='')}?period1={int(start.tz_localize('UTC').timestamp())}&period2={int(end.tz_localize('UTC').timestamp())}&interval=1d&includeAdjustedClose=true&events=history"
        for n in range(3):
            try:
                req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0'})
                with urllib.request.urlopen(req,timeout=25) as rsp: d=json.load(rsp)['chart']['result'][0]
                if not d.get('timestamp'): raise ValueError('Empty data')
                d['_paper_cache_asof']=asof;d['_paper_cache_full']=full
                tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(d));tmp.replace(p)
                return s,None
            except Exception as e:
                time.sleep(1+n)
        return s,"download failed"
    result=[]
    with ThreadPoolExecutor(max_workers=6) as pool:
        for i,item in enumerate(pool.map(get,SYMBOLS+ETF_SYMBOLS+['^NSEI']),1):
            result.append(item)
            if i%50==0:print(f'  history: {i}/517 completed',flush=True)
    fail=[s for s,e in result if e]
    if fail: raise RuntimeError(f"History refresh incomplete ({len(fail)}): {', '.join(fail[:15])}; retry, no new orders")
