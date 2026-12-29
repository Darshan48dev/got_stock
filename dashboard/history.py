"""Broker-free historical data and date-limited model training.

The original signals module, estimator settings, target, and sampling are unchanged.
Historical vendor prices and the fixed project universe are reconstructed rather than
point-in-time (today's membership and retrospective corporate actions are a limitation).
A later-listed stock may require a longer data download; no features or forward labels
after the selected completed NSE session enter the fit.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

import signals as core
from engine import IST
from universe import ETF_SYMBOLS, SYMBOLS

SYMBOL_FILES = tuple(s + '.json' for s in SYMBOLS + ETF_SYMBOLS + ['^NSEI'])
START = date(2015, 1, 1)


def _date(value: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except (ValueError, TypeError):
        raise ValueError("Select a valid calendar date (YYYY-MM-DD).") from None


def _latest_allowed(now=None) -> date:
    now = now or datetime.now(IST)
    # Same conservative completed-daily-candle boundary as trade.asof_for_next().
    return now.date() if now.time().replace(tzinfo=None) >= time(18) else now.date() - timedelta(days=1)


def _validate_request(value: str, now=None) -> date:
    d = _date(value)
    if d < START:
        raise ValueError("Historical data begins in January 2015.")
    now = now or datetime.now(IST)
    if d > now.date():
        raise ValueError("Select today or an earlier calendar date; future dates aren't allowed.")
    # An unfinished current session resolves to the preceding eligible calendar
    # day; _calendar then resolves weekends and NSE holidays from actual history.
    return min(d, _latest_allowed(now))


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _atomic_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(data, handle, indent=2, allow_nan=False)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _calendar(root: Path, cache: Path, requested: date) -> tuple[str, str]:
    market = core.read_price(cache / '^NSEI.json')
    if market.empty:
        raise RuntimeError("Nifty historical prices are unavailable.")
    first, last = market.index[0].date(), market.index[-1].date()
    if first > START + timedelta(days=7):
        raise RuntimeError("Full training history from January 2015 is missing.")
    eligible = market.index[market.index <= pd.Timestamp(requested)]
    if not len(eligible):
        raise RuntimeError("No completed Nifty trading session at or before this date.")
    actual = eligible[-1].date()
    # The project's verified schedule covers recent/future sessions. Don't silently
    # mistake a stale Yahoo response for a holiday when that schedule says otherwise.
    path = root / 'sessions.csv'
    if path.exists():
        with path.open() as handle:
            known = sorted(_date(row['date']) for row in csv.DictReader(handle)
                           if row['regular_session'] == '1')
        if known and known[0] <= requested <= known[-1]:
            expected = max(d for d in known if d <= requested)
            if actual != expected:
                raise RuntimeError(f"Nifty data is missing the completed scheduled session {expected}; retry later.")
    if (requested - actual).days > 7:
        raise RuntimeError("Nifty historical data is stale or incomplete for the selected date.")
    return actual.isoformat(), last.isoformat()


def _covers_requested(root: Path, horizon: str, requested: date) -> bool:
    if _date(horizon)>=requested:
        return True
    try:
        with (root/'sessions.csv').open() as handle:
            known=sorted(_date(row['date']) for row in csv.DictReader(handle) if row['regular_session']=='1')
        if known and known[0]<=requested<=known[-1]:
            return max(d for d in known if d<=requested)<=_date(horizon)
    except (OSError,ValueError,KeyError):
        pass
    return False


def _check_hashes(cache: Path, wanted: dict) -> None:
    if set(wanted) != set(SYMBOL_FILES):
        raise RuntimeError("Historical manifest does not match the existing stock/ETF universe.")
    for name in SYMBOL_FILES:
        if not (cache/name).is_file() or _sha(cache/name) != wanted[name]:
            raise RuntimeError(f"Historical cache integrity check failed for {name}.")


def _snapshot(root: Path, requested: date):
    imported = root/'dashboard_data'/'training_input'
    cache = imported/'history'
    if not (imported/'verified.json').is_file():
        return None
    try:
        actual, last = _calendar(root, cache, requested)
        if not _covers_requested(root,last,requested):
            return None
        manifest = json.loads((root/'training_manifest.json').read_text())
        _check_hashes(cache, manifest['files'])
        return cache, actual, "Verified reconstructed Yahoo historical snapshot"
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        # The frozen archive is optional. A failed verification should never lead
        # to fitting it; use a clean public download instead.
        print("Imported historical archive cannot be used for this date; checking downloadable history.", flush=True)
        return None


def _validate_download(cache: Path, horizon: str) -> dict:
    hashes = {}
    for name in SYMBOL_FILES:
        p = cache/name
        try:
            raw = p.read_bytes()
            d = json.loads(raw)
            t = d['timestamp']
            q = d['indicators']['quote'][0]
            ac = d['indicators']['adjclose'][0]['adjclose']
            if (d.get('_paper_cache_asof') != horizon or not d.get('_paper_cache_full')
                or not t or len(ac) != len(t) or any(len(q[k]) != len(t) for k in ('open','high','low','close','volume'))
                or datetime.fromtimestamp(max(t),IST).date() > _date(horizon)):
                raise ValueError('bad historical response')
        except (OSError, KeyError, IndexError, ValueError, TypeError):
            # A truncated file may otherwise be accepted by the original download
            # cache's light presence check. Discard that single invalid response.
            p.unlink(missing_ok=True)
            raise RuntimeError(f"Historical data for {name} is incomplete. Retry the download.") from None
        hashes[name] = hashlib.sha256(raw).hexdigest()
    return hashes


def ensure_history(root: Path, through: str) -> tuple[Path,str,str]:
    """Get full original-format Yahoo daily history covering a completed cutoff.

    Returns (directory, actual session <= selected date, source). Reuses only a
    complete SHA-verified cache or snapshot, otherwise auto-downloads all instruments.
    The download can extend beyond the cutoff so post-cutoff IPO files exist; model
    features and forward labels are always truncated separately at the selected date.
    """
    root = Path(root).resolve()
    requested = _validate_request(through)
    snap = _snapshot(root, requested)
    if snap:
        print('Reusing verified imported historical data; no download needed.',flush=True)
        return snap
    base = root/'dashboard_data'/'history_full'
    base.mkdir(parents=True, exist_ok=True)
    # Prefer a complete already-downloaded horizon covering the requested calendar
    # day. Each folder is immutable after verification unless integrity fails.
    # This permits replay to download once then train many earlier cutoffs.
    for cache in sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True):
        try:
            meta = json.loads((cache/'_verified.json').read_text())
            horizon = meta['download_through']
            if not _covers_requested(root,horizon,requested) or _date(horizon) > _latest_allowed():
                continue
            _check_hashes(cache, meta['files'])
            actual, last = _calendar(root, cache, requested)
            if last != meta['available_through'] or last > horizon:
                continue
            print(f"Reusing {len(SYMBOL_FILES)} verified cached histories through {last}; no download needed.",flush=True)
            return cache, actual, "Cached Yahoo Finance daily history (full universe; retrospective)"
        except (OSError, ValueError, KeyError, RuntimeError, TypeError):
            continue
    # A cutoff well before today must still be able to represent later-listed
    # members of the fixed original universe (whose requested-period response is
    # empty). Download the latest completed vendor range, then cut the fit at X.
    horizon = _latest_allowed().isoformat()
    cache = base/horizon
    cache.mkdir(exist_ok=True)
    # If an older verified version of this same horizon was corrupted, do
    # not let the core downloader's metadata-only reuse check bless its bytes.
    marker = cache/'_verified.json'
    if marker.exists():
        try:
            old = json.loads(marker.read_text())['files']
            for name in SYMBOL_FILES:
                p = cache/name
                if p.is_file() and _sha(p) != old.get(name):
                    p.unlink()
        except (OSError, ValueError, KeyError, TypeError):
            # Corrupt provenance cannot certify any existing response.
            for name in SYMBOL_FILES:
                (cache/name).unlink(missing_ok=True)
    marker.unlink(missing_ok=True)
    print(f"Downloading full Yahoo Finance daily histories for {len(SYMBOL_FILES)} instruments; "
          f"requested model/test cutoff {requested.isoformat()}. No Angel One or ZIP required.", flush=True)
    core.fetch_history(cache, horizon, full=True)
    hashes = _validate_download(cache, horizon)
    try:
        actual, last = _calendar(root, cache, requested)
        if last > horizon:
            raise RuntimeError("Historical provider returned future dates; refusing to use the cache.")
    except RuntimeError:
        # If Yahoo is still publishing the latest completed session, a retry
        # must request a fresh response rather than indefinitely reuse stale
        # per-file cache markers for that same calendar day.
        if (_date(horizon)-requested).days <= 7:
            for name in SYMBOL_FILES:
                (cache/name).unlink(missing_ok=True)
        raise
    _atomic_json(cache/'_verified.json', {'download_through':horizon, 'available_through':last,
                                         'source':'Yahoo Finance', 'files':hashes,
                                         'verified_at':datetime.now(IST).isoformat()})
    return cache, actual, "Yahoo Finance daily history (auto-downloaded; retrospective)"


def prepare_history(root: Path, requested: str, full: bool = True) -> tuple[Path,str]:
    """Return history path and resolved last session (always full for date-based use).

    The legacy 600-day core downloader remains intact for conventional predictions.
    The full cache is intentional here to cover older tests, post-cutoff IPOs, and
    stable feature warm-up. This adapter does not change the legacy workflow.
    """
    cache, actual, _ = ensure_history(root, requested)
    return cache, actual


def resolve_asof(root: Path, requested: str) -> str:
    return ensure_history(root, requested)[1]


def _fit_cutoff(cache: Path, actual: str, output: Path) -> dict:
    """Exact original modelling recipe, with its fixed 2024 cutoff parameterized.

    The label uses next session's open to the open 10 trading sessions later.
    At row i, that final label price is i+11. A row may train only if i+11 is
    at/before the actual selected cutoff, even when the directory has later rows.
    """
    f = core.features(cache, actual)
    X, o, valid, calendar = (f[k] for k in ('X','o','valid','calendar'))
    D, N, F = X.shape
    if not D or pd.Timestamp(actual) != calendar[-1]:
        raise RuntimeError("Historical features do not end at the selected NSE session.")
    y = o.shift(-11)/o.shift(-1)-1
    row = np.arange(D)[:,None]
    # When actual == 2024-12-31, D is exactly original begin, so this
    # reproduces train_mask byte-for-byte (same lower bound and parity).
    train_mask = (valid & y.notna().to_numpy()
        & (row >= int(calendar.searchsorted("2016-01-01")))
        & (row < D-11) & (row % 2 == 0))
    rows = np.flatnonzero(np.any(train_mask,axis=1))
    if not len(rows) or int(train_mask.sum()) < 800:
        raise RuntimeError("Not enough matured historical training samples before the selected cutoff. Choose a later date.")
    models = {}
    for kind, names in [('regressor',core.IND_FEATURES),('classifier',list(f['feature_dict']))]:
        ind = [list(f['feature_dict']).index(k) for k in names]
        XX = np.ascontiguousarray(X[:,:,ind])
        common = dict(max_leaf_nodes=15,min_samples_leaf=400,l2_regularization=30.,
                      learning_rate=.075,random_state=42)
        if kind == 'classifier':
            labels = (y.rank(axis=1,pct=True)>.75).to_numpy()
            if np.unique(labels[train_mask]).size < 2:
                raise RuntimeError("Insufficient mature positive and negative classifier labels.")
            estimator = HistGradientBoostingClassifier(max_iter=50,**common)
            estimator.fit(XX[train_mask],labels[train_mask])
        else:
            labels = y.sub(y.median(axis=1),axis=0).clip(-.35,.35).to_numpy(dtype=np.float32)
            estimator = HistGradientBoostingRegressor(max_iter=45,**common)
            mask = train_mask & np.isfinite(labels)
            if not mask.any():
                raise RuntimeError("No mature regression labels.")
            estimator.fit(XX[mask],labels[mask])
        models[kind] = (estimator,ind)
    joblib.dump(models,output,compress=3)
    return {'training_latest_feature':calendar[rows[-1]].date().isoformat(),
            'training_latest_label':calendar[rows[-1]+11].date().isoformat(),
            'training_first_feature':calendar[rows[0]].date().isoformat(),
            'training_samples':int(train_mask.sum())}


def train_asof(root: Path, cutoff: str, *, cache: Path | None = None, source: str | None = None) -> dict:
    """Train original architectures without post-cutoff supervised information.

    Saves a separate dated artifact and SHA/provenance record. Never overwrites
    the original frozen models.joblib or invokes a broker.
    """
    root = Path(root).resolve()
    lookup = _validate_request(cutoff)
    requested = _date(cutoff).isoformat()
    if requested < '2016-01-01':
        raise ValueError("Training samples begin in 2016; choose a later historical date.")
    if cache is None:
        cache, actual, source = ensure_history(root, requested)
    else:
        # Historical replay can explicitly reuse the same validated full history
        # used for its later daily observations, avoiding any snapshot mismatch.
        cache = Path(cache)
        snap = root/'dashboard_data'/'training_input'/'history'
        if cache.resolve() == snap.resolve():
            verified = _snapshot(root, lookup)
            if verified is None:
                raise RuntimeError("Replay's imported historical snapshot is not verified for this cutoff.")
            _, actual, verified_source = verified
        elif cache.resolve().parent == (root/'dashboard_data'/'history_full').resolve():
            saved = json.loads((cache/'_verified.json').read_text())
            if _date(saved['download_through']) < lookup or _date(saved['download_through']) > _latest_allowed():
                raise RuntimeError("Replay history lacks the selected training cutoff.")
            _check_hashes(cache,saved['files'])
            actual,last = _calendar(root,cache,lookup)
            if last != saved['available_through']:
                raise RuntimeError("Replay history does not match its verified coverage.")
            verified_source = "Verified Yahoo Finance daily history (same cache as replay)"
        else:
            raise RuntimeError("Replay must use this project's verified historical data cache.")
        source = source or verified_source
    dest = root/'dashboard_data'/'dated_models'
    dest.mkdir(parents=True,exist_ok=True)
    path = dest/(actual+'.joblib')
    fd, name = tempfile.mkstemp(prefix=actual+'.', suffix='.tmp.joblib', dir=dest)
    os.close(fd)
    tmp = Path(name)
    print(f"Fitting original models using only completed labels through {actual}. "
          "Training progress percentage is not exposed.",flush=True)
    try:
        stats = _fit_cutoff(cache,actual,tmp)
        digest = _sha(tmp)
        original = root/'models.joblib'
        meta = dict(requested_cutoff=requested, actual_cutoff=actual, trained_through=actual,
                    latest_label_date=stats['training_latest_label'], artifact=str(path.relative_to(root)),
                    model_path=str(path.relative_to(root)), finished_at=datetime.now(IST).isoformat(),
                    source=source, sha256=digest, status='Complete',
                    identical_to_original=original.is_file() and digest == _sha(original),
                    active_model="Original frozen models.joblib unchanged; select this dated model explicitly",
                    data_caveat="Current original universe and retrospectively adjusted Yahoo histories; not a point-in-time membership archive.",
                    **stats)
        tmp.replace(path)
        _atomic_json(path.with_suffix('.json'),meta)
    finally:
        tmp.unlink(missing_ok=True)
    print(f"Training complete: cutoff {actual}; last realized training label {meta['latest_label_date']}. "
          "Original active model unchanged.",flush=True)
    return meta
