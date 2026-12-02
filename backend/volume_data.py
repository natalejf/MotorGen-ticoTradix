"""Keep unavailable observations separate from genuine zero provider volume."""
import pandas as pd

VOLUME_INDICATORS = {'MFI','OBV','VOLUME','VOLUME_SMA','CMF','VWAP'}


def availability(frame, metadata=None, provenance=None):
    if 'VolumeAvailable' in frame:return frame.VolumeAvailable.fillna(False).astype(bool)
    if provenance is not None:
        return provenance.reindex(frame.index).source.isin(['dukascopy','forexsb','bitstamp'])
    if (metadata or {}).get('volume_kind') in ('mixed_unavailable','unavailable'):
        # Legacy mixed packages have no provenance column attached to the frame.
        return pd.Series(False,index=frame.index)
    return pd.Series(True,index=frame.index)


def usable_window(frame):
    """Latest contiguous run with known volume; never bridge missing observations."""
    known=availability(frame,frame.attrs.get('dataset'))
    if frame.empty or not known.any():return None
    last=known[known].index[-1]
    missing=known.loc[:last][~known.loc[:last]]
    begin=frame.index[0] if missing.empty else frame.index[frame.index.get_loc(missing.index[-1])+1]
    first_day=begin.ceil('D')
    last_day=last.normalize() if last==frame.index[-1] else last.normalize()-pd.Timedelta(days=1)
    return dict(start=str(begin),end=str(last),bars=int(known.loc[begin:last].sum()),
                selection_start=str(first_day.date()),selection_end=str(last_day.date()))


def require_volume(frame):
    known=availability(frame,frame.attrs.get('dataset'))
    if not known.all():
        raise ValueError('El rango seleccionado incluye velas sin volumen de la fuente. Se debe reparar el histórico; no se recorta el período ni se inventa volumen.')
    if not (frame.Volume>0).any():
        raise ValueError('La fuente devuelve volumen cero en todo el rango; los indicadores de volumen no se pueden calcular.')


def prepare_volume_history(frame):
    """Validate the requested range; never shorten it to hide unavailable volume."""
    require_volume(frame)
    frame.attrs['research_start_date']=str(frame.index[0].date())
    frame.attrs['research_end_date']=str(frame.index[-1].date())
    return frame
