#!/usr/bin/env python3
"""Offline conditional acceptance of post-stop SIGKILL D01; no raw data or collector edits."""
import argparse, json, math, sqlite3, time
from pathlib import Path
from pilot import load, dump, sha, inspect_db, parse_cpus
from extract_v22 import extract_cell

WINDOWS=[2,5,10,20,30]
def require(ok, msg):
    if not ok: raise ValueError(msg)

def check(root,d,cfg,apply):
    ap=d/'acceptance.json'; old=load(ap); s=load(d/'summary.json'); c=load(d/'cell.json'); w=c['workload']; wid=d.parent.name
    require(not old['pass'] and old['mode']=='D' and d.name=='D01','not a failed D01')
    require(w['id']==wid and s['workload']==w and s['mode']=='D' and c['mode']=='D','workload/mode mismatch')
    require(s['status']=='failed' and s['returncode']==-9 and s['forced_kill'] is True and old['returncode']==1,'not confirmed worker post-stop forced kill')
    stop=s['stop_request_elapsed_ns']; wall=s['end_monotonic_ns']-s['start_monotonic_ns']; deadline=float(cfg['seconds'])*1e9
    require(stop is not None and deadline<=stop<wall and wall-stop>=29.9e9,'stop/grace timing inconsistent')
    require(stop>=30e9 and s['core_limit_check'] is True,'insufficient cutoff or failed core limit')
    expected=set(c['expected_cpus']); require(bool(expected),'empty CPU set')
    for key in ('cgroup_before','cgroup_after'):
        cg=s[key]; require(set(cg['affinity'])==expected and parse_cpus(cg['cpuset.cpus.effective'])==expected,'CPU set mismatch')
        q,p=cg['cpu.max'].split(); require((q=='max') if w['quota'] is None else (q!='max' and abs(int(q)/int(p)-w['quota'])<.001),'quota mismatch')
    for i in range(1,int(cfg['ground_repeats'])+1):
        g=d.parent/f'G{i:02d}'; gs=load(g/'summary.json'); ga=load(g/'acceptance.json')
        require(ga['pass'] and gs['mode']=='G' and gs['status']=='complete' and gs['returncode']==0 and gs['encoded_frames_audit']==1800 and gs['workload']==w and gs['core_limit_check'],'invalid Ground Truth '+g.name)
    for name in ('profile.sqlite','profile.nsys-rep','process_metrics.csv','node_metrics.jsonl','launcher.log'):
        require((d/name).is_file() and (d/name).stat().st_size>0,'missing artifact '+name)
    with sqlite3.connect((d/'profile.sqlite').resolve().as_uri()+'?mode=ro',uri=True) as db:
        require(db.execute('PRAGMA quick_check').fetchall()==[('ok',)],'SQLite quick_check failed')
    inv=inspect_db(d/'profile.sqlite',expected); require(inv['pass_check'],'missing PMU streams: '+str(inv['missing_allocated']))
    rows,audit=extract_cell(d,WINDOWS)
    for a in audit:
        q=a.get('quality',{}); print(wid,a['window_s'],'s', 'usable=',a.get('usable'), 'allocated=',q.get('allocated',{}).get('coverage_fraction'),'system=',q.get('system',{}).get('coverage_fraction'),'process_rows=',q.get('process_rows'),flush=True)
    require(len(rows)==len(WINDOWS) and all(a.get('usable') for a in audit),'one or more fixed windows failed V2.2 acceptance')
    require(all(a['quality']['process_rows']>=math.ceil(a['window_s']*10*.7) for a in audit),'process telemetry below 70% nominal sample count')
    if apply:
        stamp=time.time_ns(); hist=root/'protocol_amendments'/f'conditional_dryrun_{wid}_{stamp}'; hist.mkdir(parents=True)
        dump(hist/'acceptance_original.json',old)
        dump(hist/'decision.json',dict(id=wid,cell='D01',rule='post_stop_forced_kill_valid_prefix_v1',decision='conditional_accept',original_status=s['status'],forced_kill=True,summary_sha256=sha(d/'summary.json'),sqlite_sha256=sha(d/'profile.sqlite'),cutoff_ns=stop,windows=audit,utc_unix_ns=stamp))
        dump(d/'pmu_inventory.json',inv)
        new=dict(old,pass_check=True,pmu_rows=inv['raw_rows'],pmu_error=None,acceptance_type='conditional_post_stop_forced_kill',original_pass=False,forced_kill=True,provenance=str(hist.relative_to(root)))
        new['pass']=True # downstream collector and extractor gate; original status and rc remain failed/1
        dump(ap,new)
    print(wid, 'CONDITIONAL_ACCEPT' if apply else 'ELIGIBLE (no changes)',flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--out',required=True,type=Path); p.add_argument('--only',nargs='+'); p.add_argument('--apply',action='store_true'); p.add_argument('--collector-source',type=Path,default=Path(__file__).resolve().parent/'pilot.py',help='Exact archived collector for historical datasets'); a=p.parse_args(); root=a.out.resolve(); cfg=load(root/'run_config.json'); require(cfg['source_code_sha256']==sha(a.collector_source),'collector hash mismatch'); require(cfg['seconds']==35 and cfg['ground_repeats']==3,'unexpected experiment protocol')
    failed=0; checked=0
    for d in sorted(root.glob('*/D01')):
        if a.only and d.parent.name not in a.only: continue
        if not (d/'acceptance.json').exists() or load(d/'acceptance.json')['pass']: continue
        checked+=1
        try: check(root,d,cfg,a.apply)
        except Exception as e: failed+=1; print(d.parent.name,'NOT ACCEPTED:',e,flush=True)
    print('checked=',checked,'rejected=',failed,'apply=',a.apply)
    return int(failed>0 or checked==0)
if __name__=='__main__': raise SystemExit(main())
