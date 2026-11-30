#!/usr/bin/env python3
"""Pre-6G CPU video compression V2 local smoke, no repository modifications."""
import argparse, csv, json, os, platform, resource, shutil, signal, sqlite3, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WORKLOADS = {
    'S01': dict(source='smptebars', resolution='1280x720', duration=20, codec='libx264', preset='fast'),
    'S02': dict(source='testsrc2', resolution='1920x1080', duration=30, codec='libx265', preset='medium'),
}

def dump(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + '\n')

def cmdout(cmd):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=45)
        return {'argv': cmd, 'returncode': r.returncode, 'output': r.stdout}
    except (OSError, subprocess.TimeoutExpired) as e:
        return {'argv': cmd, 'error': str(e)}

def nsys_path():
    if os.environ.get('NSYS_BIN'):
        return os.environ['NSYS_BIN']
    return shutil.which('nsys')

def topology():
    out=[]
    for c in sorted(os.sched_getaffinity(0)):
        p=Path(f'/sys/devices/system/cpu/cpu{c}/topology')
        row={'cpu':c}
        for k in ['physical_package_id','core_id','core_type','thread_siblings_list']:
            try: row[k]=(p/k).read_text().strip()
            except OSError: pass
        out.append(row)
    return out

def preflight(a):
    a.out.mkdir(parents=True,exist_ok=True)
    nsys=nsys_path()
    commands=[['lscpu'],['lscpu','-e=CPU,CORE,SOCKET,NODE,ONLINE,MAXMHZ'],['ffmpeg','-version'],['ffmpeg','-hide_banner','-encoders'],['ffprobe','-version'],['cat','/proc/sys/kernel/perf_event_paranoid'],['cat','/proc/self/cgroup'],['free','-h'],['df','-h',str(a.out)]]
    if nsys: commands += [[nsys,'--version'],[nsys,'status','--environment'],[nsys,'profile','--cpu-core-events=help'],[nsys,'profile','--help']]
    results=[cmdout(c) for c in commands]
    info={'host':platform.node(),'platform':platform.platform(),'python':sys.version,'nsys':nsys,'topology':topology(),'commands':results}
    dump(a.out/'environment.json',info)
    with (a.out/'preflight.txt').open('w') as f:
        f.write(f'HOST={platform.node()}\nNSYS={nsys}\nALLOWED_CPU_TOPOLOGY={json.dumps(info["topology"])}\n')
        for r in results: f.write('\n===== '+' '.join(r['argv'])+' =====\n'+r.get('output',r.get('error',''))+'\n')
    print('Saved',a.out/'preflight.txt')
    print('Allowed CPU topology:',json.dumps(info['topology']))
    print('Nsight:',nsys)
    if nsys:
        print(next(r.get('output','') for r in results if r['argv']==[nsys,'profile','--cpu-core-events=help']))
    else: print('No nsys found; set NSYS_BIN to actual executable.')

def prepare(a):
    a.inputs.mkdir(parents=True,exist_ok=True)
    import hashlib
    manifest={}
    for wid,w in WORKLOADS.items():
        p=a.inputs/f'{wid}.mp4'
        if not p.exists():
            tmp=a.inputs/f'{wid}.tmp.mp4'
            cmd=['ffmpeg','-y','-hide_banner','-loglevel','error','-f','lavfi','-i',f'{w["source"]}=size={w["resolution"]}:rate=30:duration={w["duration"]}','-an','-c:v','libx264','-threads:v','4','-preset','veryfast','-crf','18','-pix_fmt','yuv420p',str(tmp)]
            subprocess.run(cmd,check=True); tmp.replace(p)
        h=hashlib.sha256()
        with p.open('rb') as f:
            for chunk in iter(lambda:f.read(1<<20),b''): h.update(chunk)
        probe=subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0','-show_entries','stream=width,height,avg_frame_rate,nb_frames,duration','-of','json',str(p)],text=True)
        manifest[wid]={**w,'file':str(p),'sha256':h.hexdigest(),'ffprobe':json.loads(probe)}
        print(wid,p,h.hexdigest())
    dump(a.inputs/'manifest.json',manifest)

def proc_sample(pid):
    try:
        s=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
        st={}
        for line in Path(f'/proc/{pid}/status').read_text().splitlines():
            if ':' in line:
                k,v=line.split(':',1); st[k]=v.strip()
        return [int(s[11]),int(s[12]),int(s[7]),int(s[9]),int(s[17]),int(s[21])*os.sysconf('SC_PAGE_SIZE'),int(st.get('VmHWM','0 kB').split()[0])*1024,int(st.get('voluntary_ctxt_switches','0')),int(st.get('nonvoluntary_ctxt_switches','0'))]
    except (OSError,ValueError,IndexError): return None

def node_sample():
    try:
        cpu=Path('/proc/stat').read_text().splitlines()[0].split()[1:9]
        mem={x.split(':')[0]:x.split(':')[1].strip().split()[0] for x in Path('/proc/meminfo').read_text().splitlines() if ':' in x}
        return [*cpu,mem.get('MemAvailable'),mem.get('SwapFree')]
    except OSError: return None

def progress(path):
    d={}
    if path.exists():
        for l in path.read_text(errors='replace').splitlines():
            if '=' in l:
                k,v=l.split('=',1); d[k.strip()]=v.strip()
    return d

def worker(a):
    w=WORKLOADS[a.only]; out=a.out; out.mkdir(parents=True,exist_ok=True)
    inp=a.inputs/f'{a.only}.mp4'; assert inp.is_file(),inp
    pr=out/'audit_progress.txt'
    cmd=['taskset','-c',a.cores,'ffmpeg','-hide_banner','-nostdin','-nostats','-loglevel','warning','-stats_period','1','-progress',str(pr),'-threads','4','-i',str(inp),'-map','0:v:0','-an','-c:v',w['codec'],'-threads:v','4','-preset',w['preset'],'-crf','23','-pix_fmt','yuv420p','-f','null','-']
    start_utc=time.time_ns(); start=time.monotonic_ns(); stopped=False; killed=False; stop_request_utc=None; stop_request_elapsed=None; proc_rows=0; node_rows=0; cgroup=None
    with (out/'ffmpeg.log').open('w') as log:
        p=subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=log)
        try: cgroup=Path(f'/proc/{p.pid}/cgroup').read_text()
        except OSError: pass
        if a.mode=='G':
            rc=p.wait()
        else:
            with (out/'process_metrics.csv').open('w',newline='') as pf,(out/'node_metrics.csv').open('w',newline='') as nf:
                pw=csv.writer(pf); nw=csv.writer(nf)
                pw.writerow(['unix_ns','elapsed_ns','utime_ticks','stime_ticks','minor_faults','major_faults','threads','rss_bytes','vmhwm_bytes','main_thread_voluntary_ctxsw','main_thread_involuntary_ctxsw'])
                nw.writerow(['unix_ns','elapsed_ns','user_ticks','nice_ticks','system_ticks','idle_ticks','iowait_ticks','irq_ticks','softirq_ticks','steal_ticks','mem_available_kib','swap_free_kib'])
                next_node=0; deadline=start+int(a.seconds*1e9)
                while p.poll() is None:
                    now=time.monotonic_ns(); elapsed=now-start; utc=time.time_ns()
                    if not stopped and now>=deadline:
                        stopped=True; stop_request_utc=utc; stop_request_elapsed=elapsed; p.send_signal(signal.SIGINT)
                    if stopped and now>=deadline+5_000_000_000:
                        killed=True; p.kill(); break
                    s=proc_sample(p.pid)
                    if s is not None: pw.writerow([utc,elapsed,*s]); proc_rows+=1
                    if now>=next_node:
                        s=node_sample()
                        if s is not None: nw.writerow([utc,elapsed,*s]); node_rows+=1
                        next_node=now+1_000_000_000
                    time.sleep(.1)
                rc=p.wait()
    end=time.monotonic_ns(); end_utc=time.time_ns(); ru=resource.getrusage(resource.RUSAGE_CHILDREN); pg=progress(pr)
    try: frames=int(pg['frame'])
    except (KeyError,ValueError): frames=None
    wall=(end-start)/1e9; cpu=ru.ru_utime+ru.ru_stime
    # A planned early stop is not a successful complete encode; it is an acceptable profile only.
    complete=rc==0 and not stopped and pg.get('progress')=='end' and frames is not None and frames>0
    status='complete' if complete else 'planned_stop' if a.mode=='D' and stopped and not killed and rc in (0,255,-2,130) and proc_rows>0 else 'failed'
    obj={'workload_id':a.only,'mode':a.mode,'status':status,'returncode':rc,'pid':p.pid,'cpu_affinity':a.cores,'command':cmd,'start_unix_ns':start_utc,'end_unix_ns':end_utc,'start_monotonic_ns':start,'end_monotonic_ns':end,'wall_s':wall,'encoded_frames_audit':frames,'progress_end':pg.get('progress'),'encoding_fps_ground_truth':frames/wall if a.mode=='G' and complete else None,'cpu_time_s':cpu,'mean_cpu_cores':cpu/wall,'peak_rss_bytes':ru.ru_maxrss*1024,'clock_ticks_per_sec':os.sysconf('SC_CLK_TCK'),'process_rows':proc_rows,'node_rows':node_rows,'cgroup_membership':cgroup,'input_looped':False,'profile_enabled':a.mode=='D','intentional_stop':stopped,'stop_request_unix_ns':stop_request_utc,'stop_request_elapsed_ns':stop_request_elapsed,'forced_kill':killed,'audit_note':'FFmpeg progress is audit/label only; excluded from hardware-only features. D runtime includes profiling overhead.'}
    dump(out/'summary.json',obj)
    print(a.only,a.mode,status,'wall_s',round(wall,3),'frames',frames,'rows',proc_rows)
    return 0 if status!='failed' else 1

def validate_cores(spec):
    cores=[int(x) for x in spec.split(',')]
    topo={x['cpu']:x for x in topology()}
    if len(cores)!=4 or len(set(cores))!=4 or not set(cores)<=set(topo): raise SystemExit('Choose four distinct allowed CPU IDs, comma separated.')
    keys=[(topo[c].get('physical_package_id'),topo[c].get('core_id')) for c in cores]
    if None in {k for row in keys for k in row} or len(set(keys))!=4: raise SystemExit('Choose four distinct physical cores (not SMT siblings).')
    if len({k[0] for k in keys})!=1: raise SystemExit('Choose cores within one socket for smoke.')

def run(a):
    validate_cores(a.cores)
    nsys=nsys_path()
    if not a.ground_only and not nsys: raise SystemExit('Set NSYS_BIN or install Nsight first.')
    if not a.ground_only and not a.no_pmu and not a.events: raise SystemExit('Supply verified event IDs using --events; see preflight. --no-pmu diagnostic only.')
    if not (a.inputs/'manifest.json').exists(): raise SystemExit('Run prepare first.')
    a.out.mkdir(parents=True,exist_ok=True)
    if (a.out/'run_config.json').exists(): raise SystemExit('Output already used; choose a new --out directory.')
    dump(a.out/'run_config.json',{'node':platform.node(),'inputs':json.loads((a.inputs/'manifest.json').read_text()),'cores':a.cores,'events':a.events,'no_pmu':a.no_pmu,'seconds':a.seconds,'ground_only':a.ground_only,'nsys':nsys,'workloads':a.only or list(WORKLOADS)})
    rows=[]; failed=False
    for wid in a.only or WORKLOADS:
        for mode in ['G'] if a.ground_only else ['G','D']:
            out=a.out/wid/mode; out.mkdir(parents=True,exist_ok=True)
            inner=[sys.executable,str(Path(__file__).resolve()),'_worker','--only',wid,'--mode',mode,'--inputs',str(a.inputs),'--out',str(out),'--cores',a.cores,'--seconds',str(a.seconds)]
            command=inner
            if mode=='D':
                command=[nsys,'profile','--force-overwrite=true','--trace=none','--sample=none','--cpuctxsw=process-tree','--show-source-info=false','--export=sqlite','-o',str(out/'profile')]
                if not a.no_pmu: command+=['--event-sample=system-wide',f'--cpu-core-events={a.events}','--event-sampling-interval=100']
                command+=inner
            dump(out/'launcher.json',{'command':command})
            with (out/'launcher.log').open('w') as f: rc=subprocess.run(command,stdout=f,stderr=subprocess.STDOUT).returncode
            s=json.loads((out/'summary.json').read_text()) if (out/'summary.json').exists() else {}
            row={'workload':wid,'mode':mode,'launcher_rc':rc,'status':s.get('status','missing_summary'),'wall_s':s.get('wall_s'),'frames':s.get('encoded_frames_audit'),'fps':s.get('encoding_fps_ground_truth'),'process_rows':s.get('process_rows')}
            if mode=='D':
                rep=out/'profile.nsys-rep'; db=out/'profile.sqlite'; row['report_bytes']=rep.stat().st_size if rep.exists() else 0; row['sqlite_bytes']=db.stat().st_size if db.exists() else 0
                if row['sqlite_bytes']:
                    try:
                        with sqlite3.connect(f'{db.as_uri()}?mode=ro',uri=True) as c:
                            tables=[t[0] for t in c.execute("select name from sqlite_master where type='table'")]
                            candidates={t:c.execute('SELECT COUNT(*) FROM "'+t.replace('"','""')+'"').fetchone()[0] for t in tables if any(k in t.upper() for k in ['CPU','SCHED','PMU','EVENT','SAMPLE','CONTEXT'])}
                        dump(out/'sqlite_inventory.json',{'tables':tables,'candidate_table_counts':candidates})
                        row['sqlite_inventory']='ok'
                    except Exception as e: row['sqlite_inventory']=str(e)
                row['pmu_requested']=not a.no_pmu
                row['pmu_semantic_verification']='pending_manual_inventory_review' if not a.no_pmu else 'disabled_diagnostic'
                row['artifact_check']=bool(row['report_bytes'] and row['sqlite_bytes'] and row.get('sqlite_inventory')=='ok' and (row.get('process_rows') or 0)>0)
            else:
                expected=int(json.loads((a.inputs/'manifest.json').read_text())[wid]['ffprobe']['streams'][0]['nb_frames'])
                row['expected_frames']=expected; row['frame_check']=row['frames']==expected
            row['pass']=rc==0 and (row['status']=='complete' and row['frame_check'] if mode=='G' else row['status'] in ('complete','planned_stop') and row['artifact_check'])
            failed |= not row['pass']; rows.append(row); dump(a.out/'smoke_summary.json',rows); print(json.dumps(row,ensure_ascii=False),flush=True)
            if not row['pass']: return 1
    return int(failed)

def main():
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest='sub',required=True)
    q=sub.add_parser('preflight'); q.add_argument('--out',type=Path,default=ROOT/'preflight'); q.set_defaults(fn=preflight)
    q=sub.add_parser('prepare'); q.add_argument('--inputs',type=Path,default=ROOT/'inputs'); q.set_defaults(fn=prepare)
    for name in ['run','_worker']:
        q=sub.add_parser(name); q.add_argument('--inputs',type=Path,default=ROOT/'inputs'); q.add_argument('--out',type=Path,required=True); q.add_argument('--cores',required=True); q.add_argument('--seconds',type=float,default=35)
        if name=='run':
            q.add_argument('--only',choices=WORKLOADS,nargs='+'); q.add_argument('--events'); q.add_argument('--no-pmu',action='store_true'); q.add_argument('--ground-only',action='store_true'); q.set_defaults(fn=run)
        else:
            q.add_argument('--only',choices=WORKLOADS,required=True); q.add_argument('--mode',choices=['G','D'],required=True); q.set_defaults(fn=worker)
    a=p.parse_args()
    for k in ['out','inputs']:
        if hasattr(a,k): setattr(a,k,getattr(a,k).resolve())
    if hasattr(a,'seconds') and a.seconds<=0: p.error('--seconds must be positive')
    return a.fn(a) or 0
if __name__=='__main__': sys.exit(main())
