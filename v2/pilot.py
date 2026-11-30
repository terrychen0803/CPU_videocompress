#!/usr/bin/env python3
"""Pre6G CPU video V2 pilot. Run as normal user; systemd-run is elevated only to create per-cell cgroups."""
import argparse, fcntl, csv, hashlib, itertools, json, math, os, platform, random, resource, shutil, signal, sqlite3, statistics as st, subprocess, sys, time, urllib.request, urllib.parse
from pathlib import Path
from smoke_reference import proc_sample, node_sample, progress, topology, cmdout
ROOT=Path(__file__).resolve().parent
ASSETS=ROOT/'assets'; RUNS=ROOT/'runs'; SELF=Path(__file__).resolve()
EVENTS={'Reference Cycles':'ref_cycles','CPU Cycles':'cycles','Instructions Retired':'instructions','Cache Misses':'cache_misses','Cache References':'cache_refs','Branch Misses':'branch_misses','Branch Instructions':'branches'}
RES={'720p':(1280,720),'1080p':(1920,1080),'4k':(3840,2160)}
ANCHORS=[('V01','720p','libx264','fast'),('V02','720p','libx265','slow'),('V02','1080p','libx264','slow'),('V01','1080p','libx265','fast'),('V02','4k','libx264','fast'),('V01','4k','libx265','slow')]
SOURCES={'BBB':('Big Buck Bunny, Blender Foundation','https://mirrors.kodi.tv/demo-files/BBB/bbb_sunflower_2160p_30fps_normal.mp4'),'SINTEL':('Sintel, Blender Foundation','https://upload.wikimedia.org/wikipedia/commons/f/f1/Sintel_movie_4K.webm')}
def dump(p,o):
    p=Path(p); p.parent.mkdir(parents=True,exist_ok=True); t=p.with_suffix(p.suffix+'.tmp'); t.write_text(json.dumps(o,indent=2,ensure_ascii=False,allow_nan=False)+'\n'); t.replace(p)
def load(p): return json.loads(Path(p).read_text())
def sha(p):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for x in iter(lambda:f.read(2**20),b''): h.update(x)
    return h.hexdigest()
def runcheck(c,**kw): return subprocess.run([str(x) for x in c],check=True,**kw)
def probe(p):
    return json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0','-show_entries','stream=width,height,avg_frame_rate,nb_frames,duration,codec_name:format=duration','-of','json',str(p)]))
def fetch(a):
    d=ROOT/'sources'; d.mkdir(exist_ok=True)
    for key,(_,url) in SOURCES.items():
        p=d/(key+('.mp4' if key=='BBB' else '.webm'))
        if not p.exists():
            t=p.with_suffix(p.suffix+'.part'); runcheck(['curl','-fL','--retry','3','-C','-','-o',t,url]); t.replace(p)
        print(key,p,flush=True)
def motion(p,start,duration):
    c=['ffmpeg','-v','error','-ss',str(start),'-i',str(p),'-t',str(duration),'-an','-vf','fps=5,scale=160:90,format=gray','-threads:v','1','-f','rawvideo','-pix_fmt','gray','-']
    data=subprocess.check_output(c); size=160*90; frames=[data[i:i+size] for i in range(0,len(data)-size+1,size)]
    if len(frames)<max(2,int(duration*5)-1): raise ValueError(f'Insufficient frames {p} {start}: {len(frames)}')
    diffs=[sum(abs(a-b) for a,b in zip(x,y))/size for x,y in zip(frames,frames[1:])]; return st.mean(diffs)
def configs():
    rows=[]
    for i,(v,r,c,p) in enumerate(itertools.product(['V01','V02'],RES,['libx264','libx265'],['fast','slow']),1):
        base=f'P{i:02d}'; rows.append(dict(id=base+'_N',base=base,video=v,resolution=r,codec=c,preset=p,resource_mode='native',quota=None,physical_cores=None,crf=23,threads='auto'))
    for b in list(rows):
        if (b['video'],b['resolution'],b['codec'],b['preset']) in ANCHORS:
            for mode,n in [('quota',2),('quota',4),('quota',8),('pinned',4)]:
                rows.append(dict(b,id=b['base']+('_Q' if mode=='quota' else '_P')+str(n),resource_mode=mode,quota=n if mode=='quota' else None,physical_cores=n if mode=='pinned' else None))
    assert len(rows)==48; return rows
def prepare(a):
    ASSETS.mkdir(exist_ok=True); mf=ASSETS/'manifest.json'
    if mf.exists(): raise SystemExit('Frozen assets already exist. Use verify; do not regenerate in place.')
    paths=[Path(a.source_a).resolve(),Path(a.source_b).resolve()]; duration=60
    if paths[0]==paths[1] or sha(paths[0])==sha(paths[1]): raise SystemExit('Need two independent source files.')
    candidates=[]
    for i,p in enumerate(paths):
        pr=probe(p); s=pr['streams'][0]; total=float(pr['format']['duration']);
        if s['width']<3840 or s['height']<1700: raise SystemExit(f'Expected native UHD or scope 4K source: {p} {s}')
        offsets=[x for x in [60,120,180,240,300] if x+duration<=total]
        if not offsets: offsets=[0] if total>=duration else []
        if not offsets: raise SystemExit(f'Source shorter than 60s: {p}')
        for x in offsets:
            score=motion(p,x,duration); candidates.append(dict(source_index=i,start_s=x,motion_score=score)); print('Motion candidate',i,x,score,flush=True)
    lo,hi=max(((x,y) for x in candidates for y in candidates if x['source_index']!=y['source_index']),key=lambda xy:xy[1]['motion_score']-xy[0]['motion_score'])
    sources=[dict(file=p.name,sha256=sha(p),probe=probe(p),attribution=attr) for p,attr in zip(paths,[a.attribution_a,a.attribution_b])]
    files={}
    for vid,choice in [('V01',lo),('V02',hi)]:
        src=paths[choice['source_index']]
        for r,(w,h) in RES.items():
            rel=f'{vid}_{r}.mp4'; p=ASSETS/rel; t=ASSETS/(rel+'.tmp.mp4'); vf=f'fps=30,scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1'
            runcheck(['ffmpeg','-y','-v','error','-ss',choice['start_s'],'-i',src,'-map','0:v:0','-an','-vf',vf,'-frames:v','1800','-c:v','libx264','-preset','veryfast','-crf','18','-pix_fmt','yuv420p','-threads:v','4',t]); t.replace(p)
            pr=probe(p); s=pr['streams'][0]; assert int(s['nb_frames'])==1800 and (s['width'],s['height'])==(w,h) and s['avg_frame_rate']=='30/1',pr
            files[rel]=dict(sha256=sha(p),frames=1800,probe=pr,source=choice); print('Asset',rel,flush=True)
    dump(mf,dict(protocol='pre6g_cpu_pilot_v2.1',duration_s=60,fps=30,sources=sources,candidates=candidates,selection={'V01':lo,'V02':hi},files=files,workloads=configs(),generator=cmdout(['ffmpeg','-version'])))
    verify(a)
def verify(a):
    mf=load(ASSETS/'manifest.json'); assert mf['workloads']==configs(),'Manifest config mismatch'
    for name,v in mf['files'].items():
        p=ASSETS/name; assert p.is_file() and sha(p)==v['sha256'],f'Asset hash mismatch: {name}'
    print('ASSET VERIFY: PASS; 6 files, 48 configurations',flush=True)
def cgpath(): return Path('/sys/fs/cgroup')/Path('/proc/self/cgroup').read_text().strip().split(':',2)[2].lstrip('/')
def read(p):
    try: return Path(p).read_text().strip()
    except OSError: return None
def cginfo():
    p=cgpath(); return {'path':str(p),**{n:read(p/n) for n in ['cpuset.cpus','cpuset.cpus.effective','cpu.max','cpu.stat','cpu.pressure','memory.current','memory.peak']},'affinity':sorted(os.sched_getaffinity(0))}
def parse_cpus(s):
    out=set()
    for x in s.split(','):
        if '-' in x:
            lo,hi=map(int,x.split('-')); out.update(range(lo,hi+1))
        elif x: out.add(int(x))
    return out
def resource_check(w,expected):
    cg=cginfo(); allowed=set(cg['affinity']); effective=parse_cpus(cg['cpuset.cpus.effective'] or '')
    if allowed!=set(expected) or effective!=set(expected): raise RuntimeError(f'CPUSET expected {expected}, got {cg}')
    q,period=cg['cpu.max'].split()
    if w['quota'] is None and q!='max': raise RuntimeError(f'Unexpected quota: {cg}')
    if w['quota'] is not None and (q=='max' or abs(int(q)/int(period)-w['quota'])>0.001): raise RuntimeError(f'Quota mismatch: {cg}')
    return cg

def node_extra():
    return {'cpu_pressure':read('/proc/pressure/cpu'),'memory_pressure':read('/proc/pressure/memory'),'cpu_stat':read('/proc/stat'),'frequency_khz':{str(c):read(f'/sys/devices/system/cpu/cpu{c}/cpufreq/scaling_cur_freq') for c in sorted(os.sched_getaffinity(0))}}
def worker(a):
    w=load(a.out/'cell.json')['workload']; expected=load(a.out/'cell.json')['expected_cpus']; cg0=resource_check(w,expected)
    inp=ASSETS/f'{w["video"]}_{w["resolution"]}.mp4'; pr=a.out/'audit_progress.txt'
    cmd=['ffmpeg','-hide_banner','-nostdin','-nostats','-loglevel','warning','-stats_period','1','-progress',str(pr),'-i',str(inp),'-map','0:v:0','-an','-c:v',w['codec'],'-preset',w['preset'],'-crf',str(w['crf']),'-pix_fmt','yuv420p','-f','null','-']
    started=time.monotonic_ns(); utc0=time.time_ns(); stop=None; killed=False; rows=0; node_rows=0
    with (a.out/'ffmpeg.log').open('w') as log:
        p=subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=log)
        def live(stage):
            dump(a.out/'worker_state.json',dict(stage=stage,pid=p.pid,worker_pid=os.getpid(),start_monotonic_ns=started,start_unix_ns=utc0,stop_request_elapsed_ns=stop,updated_unix_ns=time.time_ns()))
        live('encoding')
        if a.mode=='G': rc=p.wait()
        else:
            with (a.out/'process_metrics.csv').open('w',newline='') as f,(a.out/'node_metrics.jsonl').open('w') as nf:
                wr=csv.writer(f); wr.writerow(['unix_ns','elapsed_ns','utime_ticks','stime_ticks','minor_faults','major_faults','threads','rss_bytes','vmhwm_bytes','main_thread_voluntary_ctxsw','main_thread_involuntary_ctxsw']); next_node=0
                while p.poll() is None:
                    now=time.monotonic_ns(); el=now-started; utc=time.time_ns()
                    if stop is None and el>=a.seconds*1e9:
                        stop=el; live('encoder_flush'); p.send_signal(signal.SIGINT)
                    if stop is not None and el>=stop+300e9: killed=True; p.kill(); break
                    s=proc_sample(p.pid)
                    if s is not None: wr.writerow([utc,el,*s]); rows+=1
                    if now>=next_node:
                        nf.write(json.dumps({'unix_ns':utc,'elapsed_ns':el,'cgroup':cginfo(),'node':node_extra()})+'\n'); node_rows+=1; next_node=now+10**9
                    time.sleep(.1)
                rc=p.wait()
    end=time.monotonic_ns(); utc1=time.time_ns(); wall=(end-started)/1e9; ru=resource.getrusage(resource.RUSAGE_CHILDREN); cpu=ru.ru_utime+ru.ru_stime; pg=progress(pr); frames=int(pg.get('frame','0')); complete=rc==0 and stop is None and pg.get('progress')=='end' and frames==1800
    status='complete' if complete else 'planned_stop' if a.mode=='D' and stop is not None and not killed and rc in (0,255,-2,130) and rows else 'failed'
    cap=w['quota'] or len(expected); coreok=cpu/wall<=cap+max(.1,.1/wall) # quota bursts and timing tolerance
    dump(a.out/'summary.json',dict(workload=w,mode=a.mode,status=status,returncode=rc,command=cmd,pid=p.pid,start_unix_ns=utc0,end_unix_ns=utc1,start_monotonic_ns=started,end_monotonic_ns=end,wall_s=wall,encoded_frames_audit=frames,encoding_fps_ground_truth=frames/wall if a.mode=='G' and complete else None,cpu_time_s=cpu,mean_cpu_cores=cpu/wall,peak_rss_bytes=ru.ru_maxrss*1024,clock_ticks_per_sec=os.sysconf('SC_CLK_TCK'),process_rows=rows,node_rows=node_rows,stop_request_elapsed_ns=stop,forced_kill=killed,cgroup_before=cg0,cgroup_after=cginfo(),core_limit_check=coreok))
    live('worker_finished')
    return 0 if status!='failed' and coreok else 1

def inspect_db(p,expected):
    with sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True) as db:
        if db.execute('PRAGMA quick_check').fetchall()!=[('ok',)]: raise ValueError('SQLite integrity check failed')
        db.row_factory=sqlite3.Row
        meta={r['id']:r['name'] for r in db.execute('select id,name from TARGET_INFO_PERF_METRIC')}; comps={r['componentId']:r['instance'] for r in db.execute("select componentId,instance from TARGET_INFO_COMPONENT where name='Core'")}
        coverage=[dict(r) for r in db.execute('select eventId,componentId,count(*) n,count(count) valid,min(count) minimum,max(count) maximum,avg(end-start) interval_ns from PERF_EVENT_SOC_OR_CPU_RAW_EVENT group by eventId,componentId')]
        valid={(meta.get(r['eventId']),comps.get(r['componentId'])) for r in coverage if r['valid']==r['n'] and r['n']>0 and r['minimum']>=0 and r['interval_ns']>0}
        missing=[(m,c) for m in EVENTS for c in expected if (m,c) not in valid]
        diag=[dict(r) for r in db.execute('select severity,text from DIAGNOSTIC_EVENT')]
        return dict(metrics=meta,components=comps,coverage=coverage,missing_allocated=missing,diagnostics=diag,pass_check=not missing,raw_rows=sum(r['n'] for r in coverage))
def get_json(url):
    with urllib.request.urlopen(url,timeout=3) as r: return json.load(r)
def netdata(out,s,url):
    if not url: return
    report={'base_url':url,'charts':{},'errors':{}}
    try:
        charts=get_json(url.rstrip('/')+'/api/v1/charts')['charts']; ids=[k for k in charts if k in ['system.cpu','system.ram','system.load','system.io','system.swap','system.uptime'] or k.startswith(('cpu.cpu','cpu.cpufreq','cpu.pressure','system.cpu_pressure','sensors.'))]
        after=s['start_unix_ns']//10**9-2; before=s['end_unix_ns']//10**9+1
        for k in ids:
            try: report['charts'][k]=get_json(url.rstrip('/')+'/api/v1/data?'+urllib.parse.urlencode(dict(chart=k,after=after,before=before,points=max(1,before-after+1),group='average',format='json')))
            except Exception as e: report['errors'][k]=str(e)
    except Exception as e: report['errors']['discovery']=str(e)
    dump(out/'netdata.json',report)
def pinned(n):
    seen=set(); cpus=[]
    for x in topology():
        key=(x.get('physical_package_id'),x.get('core_id'))
        if None in key: raise RuntimeError('Physical CPU topology unavailable; refuse to guess P4 CPUs')
        if key not in seen: seen.add(key); cpus.append(x['cpu'])
    if len(cpus)<n: raise RuntimeError('Not enough distinct physical cores')
    return cpus[:n]
def preflight(a):
    """Read-only discovery. Does not encode a video or change kernel settings."""
    a.out.mkdir(parents=True,exist_ok=True)
    nsys=os.environ.get('NSYS_BIN') or shutil.which('nsys')
    required=['ffmpeg','ffprobe','systemd-run','sudo']
    missing=[x for x in required if not shutil.which(x)]
    if not nsys: missing.append('nsys (or NSYS_BIN)')
    if missing: raise SystemExit('Missing dependencies: '+', '.join(missing))
    enc=cmdout(['ffmpeg','-hide_banner','-encoders'])
    errors=[]
    if enc.get('returncode')!=0 or any(x not in enc.get('output','').split() for x in ['libx264','libx265']): errors.append('FFmpeg requires libx264 and libx265')
    if not Path('/sys/fs/cgroup/cgroup.controllers').exists(): errors.append('cgroup v2 required')
    if not Path('/run/systemd/system').exists(): errors.append('systemd system manager required')
    option='--cpu-core-events=help' if a.pmu_api=='legacy' else '--cpu-metrics=help'
    commands=[enc]+[cmdout(c) for c in [['lscpu'],[nsys,'--version'],[nsys,'status','--environment'],[nsys,'profile',option],[nsys,'profile','--help']]]
    if commands[2].get('returncode')!=0: errors.append('Nsight version query failed')
    topo=topology()
    if not topo: errors.append('No allowed logical CPUs')
    info=dict(architecture=platform.machine(),topology=topo,commands=commands,errors=errors,pmu_semantics='manual discovery required; first formal D01 verifies all seven named streams on allocated CPUs')
    dump(a.out/'discovery.json',info)
    (a.out/'discovery.txt').write_text('\n\n'.join(' '.join(c['argv'])+'\n'+c.get('output',c.get('error','')) for c in commands))
    if errors: raise SystemExit('; '.join(errors))
    print('Preflight saved. Inspect seven PMU event IDs/names in discovery.txt; run first formal P01_N cells, then resume native.',flush=True)

def run(a):
    verify(a); mf=load(ASSETS/'manifest.json'); nsys=os.environ.get('NSYS_BIN') or shutil.which('nsys'); assert nsys,'nsys missing'; assert os.geteuid()!=0,'Run as normal user, not sudo python'; assert read('/proc/sys/kernel/perf_event_paranoid') in ('0','-1'),'Set temporary PMU permission first'
    out=a.out.resolve(); out.mkdir(parents=True,exist_ok=True); allcpu=sorted(os.sched_getaffinity(0)); selection=[w for w in mf['workloads'] if a.phase=='all' or (w['resource_mode']=='native')==(a.phase=='native')]; selection=[w for w in selection if not a.only or w['id'] in a.only]; assert selection,'No matching configurations'
    if a.only and set(a.only)-{w['id'] for w in mf['workloads']}: raise SystemExit('Unknown workload ID in --only')
    cfg=dict(protocol=mf['protocol'],host=platform.node(),assets_manifest_sha256=sha(ASSETS/'manifest.json'),source_code_sha256=sha(SELF),cpus=allcpu,events=a.events,pmu_api=a.pmu_api,seconds=a.seconds,ground_repeats=a.repeats,profile_repeats=1,seed=a.seed,nsys=nsys,netdata=a.netdata)
    if a.seconds!=35 or a.repeats!=3: raise SystemExit('Formal V2 requires --seconds 35 and --repeats 3')
    if not a.events: raise SystemExit('Explicit --events required; run preflight and verify event meanings on this CPU')
    if platform.machine().lower() not in ('x86_64','amd64') and a.pmu_api=='legacy': raise SystemExit('Legacy x86 event IDs are disabled on this architecture; discover native metrics first')
    # Lock is shared across all output directories for this launching user.
    lock=open(Path('/tmp')/f'pre6g-cpu-v2-{os.getuid()}.lock','a')
    try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError: raise SystemExit('Another V2 collector is active for this user')
    cfg['support_code_sha256']={name:sha(ROOT/name) for name in ['smoke_reference.py','collect.sh']}
    cfg['encoder_flush_grace_s']=300
    cfg['nsys_version']=cmdout([nsys,'--version'])
    cf=out/'run_config.json'
    if cf.exists(): assert load(cf)==cfg,'Run config mismatch: use new output directory'
    else:
        preflight(argparse.Namespace(out=out/'preflight',pmu_api=a.pmu_api))
        dump(cf,cfg); dump(out/'environment.json',{'topology':topology(),'commands':[cmdout(c) for c in [['lscpu'],['ffmpeg','-version'],['ffprobe','-version'],[nsys,'--version'],['free','-h'],['cat','/proc/self/cgroup']]]})
    def state(stage,**extra):
        dump(out/'collector_state.json',dict(stage=stage,collector_pid=os.getpid(),updated_unix_ns=time.time_ns(),**extra))
    random.Random(a.seed).shuffle(selection)
    for w in selection:
        expected=pinned(w['physical_cores']) if w['resource_mode']=='pinned' else allcpu
        for mode,rep in [('G',i) for i in range(1,a.repeats+1)]+[('D',1)]:
            d=out/w['id']/f'{mode}{rep:02d}'; done=d/'acceptance.json'
            if done.exists() and load(done).get('pass'): print('SKIP',d.relative_to(out),flush=True); continue
            if d.exists(): d.rename(d.with_name(d.name+f'.failed_{time.time_ns()}'))
            state('collecting',id=w['id'],cell=f'{mode}{rep:02d}',total_cells=len(mf['workloads'])*4)
            d.mkdir(parents=True); dump(d/'cell.json',dict(workload=w,expected_cpus=expected,mode=mode,repeat=rep)); inner=[sys.executable,str(SELF),'_worker','--out',str(d),'--mode',mode,'--seconds',str(a.seconds)]
            if mode=='D':
                opt=f'--cpu-core-events={a.events}' if a.pmu_api=='legacy' else f'--cpu-metrics={a.events}'
                inner=[nsys,'profile','--force-overwrite=true','--trace=none','--sample=none','--cpuctxsw=process-tree','--show-source-info=false','--export=sqlite','-o',str(d/'profile'),'--event-sample=system-wide',opt,'--event-sampling-interval=100']+inner
            command=['sudo','-n','systemd-run','--unit=pre6g-cpu-'+str(time.time_ns()),'--wait','--pipe','--collect','--uid='+str(os.getuid()),'--working-directory='+str(ROOT),'--property=CPUAccounting=yes','--property=AllowedCPUs='+','.join(map(str,expected)),'--setenv=HOME='+str(Path.home()),'--setenv=DEBUGINFOD_URLS=']
            if w['quota'] is not None: command+=['--property=CPUQuota='+str(w['quota']*100)+'%']
            command+=inner; dump(d/'launcher.json',{'command':command}); t=time.monotonic()
            with (d/'launcher.log').open('w') as log: rc=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT).returncode
            elapsed=time.monotonic()-t; s=load(d/'summary.json') if (d/'summary.json').exists() else {}; ok=rc==0 and s.get('core_limit_check') and s.get('status') in (['complete'] if mode=='G' else ['complete','planned_stop']); info={}
            if mode=='D' and ok:
                try:
                    info=inspect_db(d/'profile.sqlite',expected); dump(d/'pmu_inventory.json',info); ok=info['pass_check'] and (d/'profile.nsys-rep').stat().st_size>0 and s['process_rows']>0
                except Exception as e: info={'error':str(e)}; ok=False
            if mode=='D' and s: netdata(d,s,a.netdata)
            result=dict(pass_check=bool(ok),**{'pass':bool(ok)},mode=mode,returncode=rc,wall_s=s.get('wall_s'),fps=s.get('encoding_fps_ground_truth'),status=s.get('status'),mean_cpu_cores=s.get('mean_cpu_cores'),launcher_wall_s=elapsed,pmu_rows=info.get('raw_rows'),pmu_error=info.get('error'))
            dump(done,result); print(w['id'],mode,rep,json.dumps(result),flush=True)
            if not ok:
                state('failed',id=w['id'],cell=d.name)
                raise SystemExit(f'Cell failed: {d}; inspect launcher.log; rerun same command to resume')
            time.sleep(a.cooldown)
    state('selection_complete')
    summarize(a)
def summarize(a):
    out=a.out.resolve(); rows=[]
    for p in sorted(out.glob('*/[GD][0-9][0-9]/acceptance.json')):
        r=load(p); rows.append(dict(id=p.parent.parent.name,cell=p.parent.name,**r))
    dump(out/'collection_summary.json',rows); print('PASS',sum(x['pass'] for x in rows),'/',len(rows),flush=True)
def main():
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest='action',required=True)
    q=sub.add_parser('fetch'); q.set_defaults(fn=fetch)
    q=sub.add_parser('prepare'); q.add_argument('--source-a',default=str(ROOT/'sources/BBB.mp4')); q.add_argument('--source-b',default=str(ROOT/'sources/SINTEL.webm')); q.add_argument('--attribution-a',default='Big Buck Bunny / Blender Foundation / CC BY; https://peach.blender.org/download/'); q.add_argument('--attribution-b',default='Sintel / Blender Foundation / CC BY; https://durian.blender.org/download/'); q.set_defaults(fn=prepare)
    q=sub.add_parser('preflight'); q.add_argument('--out',type=Path,required=True); q.add_argument('--pmu-api',choices=['legacy','metrics'],default='legacy'); q.set_defaults(fn=preflight)
    q=sub.add_parser('verify'); q.set_defaults(fn=verify)
    q=sub.add_parser('plan'); q.set_defaults(fn=lambda a:print(json.dumps(configs(),indent=2)))
    q=sub.add_parser('run'); q.add_argument('--phase',choices=['native','scaling','all'],default='native'); q.add_argument('--only',nargs='+'); q.add_argument('--out',type=Path,required=True); q.add_argument('--seconds',type=float,default=35); q.add_argument('--repeats',type=int,default=3); q.add_argument('--cooldown',type=float,default=3); q.add_argument('--seed',type=int,default=20261129); q.add_argument('--events',required=True); q.add_argument('--pmu-api',choices=['legacy','metrics'],default='legacy'); q.add_argument('--netdata',default='http://127.0.0.1:19999'); q.set_defaults(fn=run)
    q=sub.add_parser('summary'); q.add_argument('--out',type=Path,required=True); q.set_defaults(fn=summarize)
    q=sub.add_parser('_worker'); q.add_argument('--out',type=Path,required=True); q.add_argument('--mode',choices=['G','D'],required=True); q.add_argument('--seconds',type=float,required=True); q.set_defaults(fn=worker)
    a=p.parse_args(); return a.fn(a) or 0
if __name__=='__main__': sys.exit(main())
