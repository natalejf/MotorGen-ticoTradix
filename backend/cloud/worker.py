import json
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

from backend.cloud.database import Database
from backend.cloud.queue import JobQueue
from backend.cloud.settings import Settings
from backend.cloud.job_runner import atomic

PROJECT=Path(__file__).resolve().parents[2]


class Worker:
    def __init__(self,settings):
        self.settings=settings;self.db=Database(settings.database_url);self.db.initialize()
        self.queue=JobQueue(self.db,settings);self.id=uuid.uuid4().hex;self.running={};self.stopping=False

    def start(self,job):
        directory=self.settings.data_dir.resolve()/'users'/job['user_id']/'jobs'/job['id']
        directory.mkdir(parents=True,exist_ok=True)
        atomic(directory/'input.json',dict(kind=job['kind'],data=job['payload']))
        allowed={'PATH','SYSTEMROOT','WINDIR','COMSPEC','TEMP','TMP','HOME','USERPROFILE','LANG','LC_ALL','NUMBA_CACHE_DIR'}
        env={key:value for key,value in os.environ.items() if key.upper() in allowed}
        env.update(PYTHONPATH=str(PROJECT),STRATIX_HISTORY_DIR=str(self.settings.history_dir),PYTHONNOUSERSITE='1',
            STRATIX_MARKET_CACHE=str(self.settings.history_dir/'cache'),
            OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',NUMBA_NUM_THREADS='1',MKL_NUM_THREADS='1')
        with (directory/'worker.log').open('ab') as log:
            process=subprocess.Popen([sys.executable,'-m','backend.cloud.job_runner',str(directory)],cwd=directory,env=env,
                stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                start_new_session=os.name!='nt',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.running[job['id']]=dict(job=job,process=process,root=directory,started=time.monotonic(),stop_at=None,reason=None)

    @staticmethod
    def read(path):
        if not path.exists() or path.stat().st_size>30_000_000:return None
        try:return json.loads(path.read_text(encoding='utf-8'))
        except (ValueError,OSError):return None

    def tick(self):
        self.queue.heartbeat(self.id)
        for key,entry in list(self.running.items()):
            current=self.queue.get(entry['job']['user_id'],key)
            process=entry['process'];root=entry['root'];now=time.monotonic()
            duration=min(self.settings.max_job_seconds,entry['job']['payload'].get('_limits',{}).get('max_job_seconds',self.settings.max_job_seconds))
            reason='INTERRUPTED' if self.stopping or current['state'] not in ('RUNNING','STOP_REQUESTED') else 'CANCELLED' if current['state']=='STOP_REQUESTED' else 'TIMED_OUT' if now-entry['started']>duration else None
            if reason and entry['stop_at'] is None:
                (root/'STOP').touch();entry.update(stop_at=now,reason=reason)
            if entry['stop_at'] and now-entry['stop_at']>20 and process.poll() is None:
                if os.name=='nt':process.kill()
                else:os.killpg(process.pid,signal.SIGKILL)
            progress=self.read(root/'progress.json')
            if progress:self.queue.update(self.id,key,progress=progress)
            if process.poll() is not None:
                completed=self.read(root/'result.json')
                result=completed or progress or {}
                state=entry['reason'] or ('SUCCEEDED' if process.returncode==0 and completed is not None else 'FAILED')
                self.queue.update(self.id,key,result=result,state=state,error='' if state in ('SUCCEEDED','CANCELLED') else 'Trabajo interrumpido o sin datos válidos. Revisa la configuración y el histórico disponible.')
                del self.running[key]
        while not self.stopping and len(self.running)<self.settings.worker_slots:
            job=self.queue.claim(self.id)
            if not job:break
            try:self.start(job)
            except Exception:self.queue.update(self.id,job['id'],state='FAILED',error='No se pudo iniciar el proceso aislado.')

    def run(self):
        def stop(*args):self.stopping=True
        signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
        try:
            while not self.stopping or self.running:
                self.tick();time.sleep(1)
        finally:
            for entry in self.running.values():
                process=entry['process']
                if process.poll() is None:
                    if os.name=='nt':process.kill()
                    else:
                        try:os.killpg(process.pid,signal.SIGKILL)
                        except ProcessLookupError:pass


if __name__=='__main__':Worker(Settings.from_env()).run()
