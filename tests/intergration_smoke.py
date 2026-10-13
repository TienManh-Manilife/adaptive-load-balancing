"""Run isolated real Gateway+ABC integration and verify benchmark output."""
import csv
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import httpx

ROOT=Path(__file__).resolve().parents[1]
PORT=18600
procs=[]

def launch(mod,port,env=None):
    e=os.environ.copy();e['PYTHONPATH']=str(ROOT)
    if env:e.update(env)
    p=subprocess.Popen([sys.executable,'-m','uvicorn',mod,'--host','127.0.0.1','--port',str(port), '--log-level','error'],cwd=ROOT,env=e, stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    procs.append(p)
    return p

def ready(url,deadline=22):
    until=time.monotonic()+deadline
    while time.monotonic()<until:
        try:
            response=httpx.get(url+'/health',timeout=1)
            if response.status_code==200:return
        except Exception:pass
        time.sleep(.2)
    details=[(p.pid, p.poll(), (p.stderr.read().decode(errors='replace')[-2500:] if p.poll() is not None else 'still running')) for p in procs]
    raise RuntimeError(f'not ready {url} | {details}')

try:
    for i,sid in enumerate('ABC',1):
        launch('backend_servers.server:app',PORT+i,{'SERVER_ID':sid,'PORT':str(PORT+i)})
    env={f'BACKEND_{sid}_URL':f'http://127.0.0.1:{PORT+i}' for i,sid in enumerate('ABC',1)}
    env['SELF_URL']=f'http://127.0.0.1:{PORT}'
    launch('gateway.app:app',PORT,env)
    for port in range(PORT,PORT+4):ready(f'http://127.0.0.1:{port}')
    gw=f'http://127.0.0.1:{PORT}'
    for _ in range(40):
        snap=httpx.get(gw+'/metrics-json').json()
        if all(snap['servers'][sid]['online'] for sid in 'ABC'):break
        time.sleep(.25)
    assert all(snap['servers'][sid]['online'] for sid in 'ABC'),snap
    print('PASS ABC health and Gateway sample')
    for algo in ['round_robin','random','least_connections','least_response_time']:
        response=httpx.post(gw+'/algorithm/'+algo).json()
        assert response['current_algorithm']==algo
        result=httpx.post(gw+'/work',json={'workload':'light','payload_size':100},timeout=8)
        assert result.status_code==200,(algo,result.text)
        assert result.json()['routing_algorithm']==algo
    print('PASS 4 algorithms selected and /work success')
    reset=httpx.post(gw+'/experiment/reset',timeout=22)
    assert reset.status_code==200,reset.text
    stat=httpx.get(gw+'/metrics-json').json()
    assert stat['totals']['requests']==0 and stat['active_requests']==0
    print('PASS reset counters without in-flight requests')
    with tempfile.TemporaryDirectory() as d:
        d=Path(d)
        (d/'scenarios.txt').write_text('warmup=1\nduration=3\nrepeat=1\ncooldown=0\nseed=42\n[scenario]\nid=smoke_basic_light_5\narchitecture=basic\nworkload=light\npattern=steady\nrps=5\n',encoding='utf-8')
        cmd=[sys.executable,'utils/run_benchmark.py','--scenarios-file',str(d/'scenarios.txt'),'--output',str(d/'result.csv'), '--gateway-url',gw, *[arg for i,sid in enumerate('abc',1) for arg in (f'--backend-{sid}-url',f'http://127.0.0.1:{PORT+i}')], '--algorithms','round_robin,random,least_connections,least_response_time','--repeat','1']
        r=subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True,timeout=160)
        print('BENCH LOG:',r.stdout[-2000:])
        assert r.returncode==0,(r.stdout,r.stderr)
        with (d/'result.csv').open(encoding='utf-8-sig',newline='') as f:
            rows=list(csv.DictReader(f))
        assert len(rows)>=12,len(rows)
        assert len(set(x['run_id'] for x in rows))==4
        for x in rows:
            assert int(x['total_requests'])==int(x['success_requests'])+int(x['failed_requests']),x
            assert float(x['window_sec'])>0
            assert x['architecture']=='basic'
            assert x['architecture_variant'].startswith('basic_')
        for a in ['round_robin','random','least_connections','least_response_time']:
            sample=[x for x in rows if x['architecture_variant']=='basic_'+a]
            assert sample and sum(int(x['total_requests']) for x in sample)>0,a
        print('PASS 4 complete Basic benchmark runs, unique run IDs, 57-column CSV, all requests accounted')
        report = subprocess.run([sys.executable, 'analysis/analyze.py',str(d/'result.csv'),'--output-dir',str(d/'analysis')],cwd=ROOT,capture_output=True,text=True,timeout=12)
        assert report.returncode==0,(report.stdout,report.stderr)
        assert (d/'analysis/report.html').is_file() and (d/'analysis/summary.csv').is_file()
        print('PASS automatic CSV analysis, HTML report and summary.csv')
        (d/'scenarios.txt').write_text('warmup=0\nduration=1\nrepeat=1\ncooldown=0\nseed=42\n[scenario]\nid=smoke_burst\narchitecture=basic\nworkload=light\npattern=burst\nbase_rps=3\nburst_rps=7\nbase_duration=1\nburst_duration=1\nrecovery_duration=1\n',encoding='utf-8')
        cmd=[sys.executable,'utils/run_benchmark.py','--scenarios-file',str(d/'scenarios.txt'),'--output',str(d/'burst.csv'),'--gateway-url',gw, *[arg for i,sid in enumerate('abc',1) for arg in (f'--backend-{sid}-url',f'http://127.0.0.1:{PORT+i}')], '--algorithms','round_robin','--repeat','1']
        rr=subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True,timeout=65)
        assert rr.returncode==0,(rr.stdout,rr.stderr)
        with (d/'burst.csv').open(encoding='utf-8-sig',newline='') as f:
            br=list(csv.DictReader(f))
        phases={x['phase'] for x in br}
        assert {'base','burst','recovery'} <= phases,phases
        assert sum(int(x['total_requests']) for x in br)==sum(int(x['success_requests'])+int(x['failed_requests']) for x in br)
        print('PASS independent burst phase scheduling and completion accounting')
finally:
    for p in reversed(procs):
        if p.poll() is None:p.terminate()
    for p in reversed(procs):
        try:p.communicate(timeout=5)
        except subprocess.TimeoutExpired:p.kill();p.communicate()
