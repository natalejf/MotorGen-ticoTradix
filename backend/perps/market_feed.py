"""Official MFP market feed, one persistent multiplexed socket per connection."""
import asyncio
import itertools
import json
import time

import aiohttp
import pandas as pd

from backend.execution_contract import TF_SECONDS
from backend.historical_data import COLUMNS, validate


def candle_frame(events, provider, symbol, timeframe, now_ms=None):
    now_ms = now_ms or int(time.time()*1000)
    rows = {}
    for item in events:
        if item.get('provider') != provider or item.get('symbol') != symbol or item.get('interval') != timeframe:
            continue
        # Explicit finality AND elapsed closing time; never infer a final bar from its price.
        if item.get('isFinal') is not True or int(item['closeTime']) > now_ms:
            continue
        stamp = int(item['openTime'])
        rows[stamp] = [float(item[k]) for k in ('open','high','low','close','volume')]
    if len(rows) < 200:
        raise ValueError(f'MFP: {len(rows)} velas cerradas disponibles; se requieren al menos 200.')
    frame = pd.DataFrame.from_dict(rows,orient='index',columns=COLUMNS).sort_index()
    frame.index = pd.DatetimeIndex(pd.to_datetime(frame.index,unit='ms',utc=True),name='Date')
    frame = validate(frame)
    close = frame.index[-1] + pd.Timedelta(seconds=TF_SECONDS[timeframe])
    if (pd.Timestamp(now_ms, unit='ms',tz='UTC')-close).total_seconds() > TF_SECONDS[timeframe]+120:
        raise ValueError('MFP: histórico desactualizado. Se bloquean señales con datos viejos.')
    return frame


class MFPMarketFeed:
    def __init__(self, key):
        self.key = key
        self.session = None
        self.ws = None
        self.reader = None
        self.ids = itertools.count(1)
        self.pending = {}
        self.cache = {}

    async def connect(self):
        if self.ws and not self.ws.closed:
            return
        await self.close()
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
        try:
            self.ws = await self.session.ws_connect('wss://api-stream.myfundedperpetuals.com/v1/market-data',
                headers={'Authorization':f'Bearer {self.key}'},compress=15,heartbeat=25,max_msg_size=16*1024*1024)
            self.reader = asyncio.create_task(self._read())
        except Exception:
            await self.close()
            raise RuntimeError('No se pudo autenticar/conectar al feed oficial MFP.') from None

    async def _read(self):
        try:
            async for message in self.ws:
                if message.type == aiohttp.WSMsgType.TEXT:
                    frame = json.loads(message.data)
                    future = self.pending.get(frame.get('id'))
                    if future and not future.done():
                        if frame.get('op') == 'res':
                            future.set_result(frame['result'])
                        elif frame.get('op') == 'err':
                            future.set_exception(RuntimeError('MFP market feed: '+str(frame.get('error',{}).get('code','error'))))
                elif message.type in (aiohttp.WSMsgType.ERROR,aiohttp.WSMsgType.CLOSED):
                    break
        finally:
            for future in list(self.pending.values()):
                if not future.done():
                    future.set_exception(RuntimeError('Feed MFP desconectado; no se ejecuta una señal almacenada.'))

    async def request(self, method, payload):
        await self.connect()
        key = next(self.ids)
        future = asyncio.get_running_loop().create_future()
        self.pending[key] = future
        try:
            await self.ws.send_json({'op':'req','id':key,'method':method,'payload':payload})
            return await asyncio.wait_for(future,20)
        finally:
            self.pending.pop(key,None)

    async def bars(self, market, timeframe):
        cache_key=(market['market_id'],timeframe)
        old=self.cache.get(cache_key)
        boundary=int(time.time())//TF_SECONDS[timeframe]
        # A response just after rollover can still omit the newly finalized bar.
        # Do not cache that delayed response for an entire H4/D1 interval.
        if old and old[0]==boundary and int(old[2].index[-1].timestamp())//TF_SECONDS[timeframe]+1==boundary:
            return old[2]
        result=await self.request('candles.history',{'provider':market['provider'],'symbol':market['coin'],
            'interval':timeframe,'limit':1000})
        if not isinstance(result,list):
            raise ValueError('MFP devolvió un historial de velas desconocido.')
        frame=candle_frame(result,market['provider'],market['coin'],timeframe)
        self.cache[cache_key]=(boundary,time.monotonic(),frame)
        return frame

    async def close(self):
        if self.reader:
            self.reader.cancel()
            try:
                await self.reader
            except asyncio.CancelledError:
                pass
            self.reader=None
        if self.ws:
            await self.ws.close()
            self.ws=None
        if self.session:
            await self.session.close()
            self.session=None
