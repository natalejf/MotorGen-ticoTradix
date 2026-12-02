"""Publish one coherent H1/H4/D1 revision through an atomic manifest pointer."""
import hashlib
import shutil
import uuid
from pathlib import Path

from backend.historical_data import atomic_frame,atomic_json,resample_closed
from backend.volume_data import availability,usable_window


def publish_snapshot(directory, frame, provenance, meta, end, frames=None):
    directory=Path(directory)
    revision=uuid.uuid4().hex
    snapshot=directory/'snapshots'/revision
    frame=frame.copy();frame['VolumeAvailable']=availability(frame,meta,provenance).to_numpy()
    meta=dict(meta,timeframes={},revision=revision,volume_window=usable_window(frame))
    try:
        outputs=frames if frames is not None else {tf:frame if tf=='1h' else resample_closed(frame,tf,end) for tf in ('1h','4h','1d')}
        for tf,data in outputs.items():
            data=data.copy()
            if 'VolumeAvailable' not in data:data['VolumeAvailable']=availability(data,meta).to_numpy()
            if data.empty:raise ValueError('Insufficient closed bars to publish all timeframes')
            path=snapshot/f'{tf}.parquet';atomic_frame(path,data)
            meta['timeframes'][tf]=dict(file=str(path.relative_to(directory)).replace('\\','/'),
                bars=len(data),start=str(data.index[0]),end=str(data.index[-1]),bytes=path.stat().st_size,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        if provenance is not None:
            path=snapshot/'provenance.parquet';atomic_frame(path,provenance)
            meta['provenance_file']=str(path.relative_to(directory)).replace('\\','/')
        atomic_json(directory/'manifest.json',meta)
    except BaseException:
        snapshot.resolve().relative_to((directory/'snapshots').resolve())
        shutil.rmtree(snapshot,ignore_errors=True)
        raise
    # Keep active and previous revisions. Readers retry if an older revision rotates.
    revisions=sorted((directory/'snapshots').iterdir(),key=lambda p:p.stat().st_mtime_ns,reverse=True)
    for old in revisions[2:]:
        old.resolve().relative_to((directory/'snapshots').resolve())
        if old.is_dir():shutil.rmtree(old,ignore_errors=True)
    for name in ('1h.parquet','4h.parquet','1d.parquet','provenance.parquet'):
        legacy=directory/name
        legacy.resolve().relative_to(directory.resolve())
        if legacy.is_file():
            try:legacy.unlink()
            except PermissionError:pass  # A Windows reader may still hold the old revision.
    return meta
