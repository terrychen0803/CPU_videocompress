#!/usr/bin/env python3
"""Offline features v2.2 (interval-aware rebinning). PMU counts are treated as counts per exported [start,end) interval.
No app progress, full run duration or labels in fixed-window feature table.
"""
import argparse,csv,math,sqlite3,statistics as st
from pathlib import Path
from collections import defaultdict
from pilot import EVENTS, load, dump

BIN_NS=500_000_000
MIN_BIN_COVERAGE=0.7
MIN_WINDOW_COVERAGE=0.7
EXTRACTOR_VERSION="2.2_interval_rebin"

def finite(x): return x is not None and math.isfinite(x)
def div(x,y): return x/y if finite(x) and finite(y) and y>0 else None
def stats(out,prefix,vals):
    v=[x for x in vals if finite(x)]
    if not v: return
    v_sorted=sorted(v); n=len(v)
    def quant(q):
        x=(n-1)*q; i=int(x); return v_sorted[i]+(v_sorted[min(i+1,n-1)]-v_sorted[i])*(x-i)
    mu=st.mean(v); sd=st.pstdev(v)
    out.update({prefix+'_mean':mu,prefix+'_std':sd,prefix+'_p10':quant(.1),prefix+'_p50':quant(.5),prefix+'_p90':quant(.9),prefix+'_max':max(v),prefix+'_cv':div(sd,abs(mu)),prefix+'_n':n})
    if n>=3:
        d=[b-a for a,b in zip(v,v[1:])]; out[prefix+'_diff_std']=st.pstdev(d)
        out[prefix+'_lag1_acf']=sum((a-mu)*(b-mu) for a,b in zip(v,v[1:]))/sum((a-mu)**2 for a in v) if sd>0 else None
    # No FFT / periodic feature until sampling jitter & meaningful periodicity have been assessed.
def write_csv(p,rows):
    fields=sorted({k for r in rows for k in r}) if rows else ['id','window_s']
    with p.open('w',newline='') as f:
        w=csv.DictWriter(f,fields); w.writeheader(); w.writerows(rows)
def rebin(streams, cpus, lim):
    """Rebin interval counts into a common task-relative 500 ms grid.

    Discard intervals crossing the prefix edges (no post-window lookahead).
    Split interior intervals proportionally to overlap: uniform rate assumption.
    Missing samples are not zero-filled. Normalize by observed time per stream.
    """
    keys=[(c,k) for c in sorted(cpus) for k in EVENTS.values()]
    nbin=lim//BIN_NS
    if not keys or not nbin:
        return {}, dict(bins=0,coverage_fraction=0.0,grid_bins=nbin)
    accum={k: [[0.0,0] for _ in range(nbin)] for k in keys}
    accepted_rows=0
    for k in keys:
        previous=None
        for a,b,n in streams.get(k,[]):
            if previous is not None and a<previous:
                raise ValueError(f'Overlapping or duplicate PMU intervals: {k} at {a}')
            previous=b
            if a<0 or b>lim:
                continue
            accepted_rows+=1
            for j in range(a//BIN_NS,min((b-1)//BIN_NS+1,nbin)):
                overlap=min(b,(j+1)*BIN_NS)-max(a,j*BIN_NS)
                if overlap>0:
                    accum[k][j][0]+=n*overlap/(b-a)
                    accum[k][j][1]+=overlap
    series=defaultdict(list); accepted=0; duration=0; valid_bins=[]
    for j in range(nbin):
        coverage=min(accum[k][j][1] for k in keys)
        if coverage<MIN_BIN_COVERAGE*BIN_NS:
            continue
        accepted+=1; duration+=coverage; valid_bins.append(j)
        rates={metric:sum(accum[(c,metric)][j][0]*1e9/accum[(c,metric)][j][1] for c in cpus) for metric in EVENTS.values()}
        for k,x in rates.items(): series[k+'_per_s'].append(x)
        for k,num,den,mul in [('ipc','instructions','cycles',1),('relative_frequency','cycles','ref_cycles',1),('cache_mpki','cache_misses','instructions',1000),('cache_miss_rate','cache_misses','cache_refs',1),('branch_mpki','branch_misses','instructions',1000),('branch_miss_rate','branch_misses','branches',1)]:
            ratio=div(rates[num],rates[den]); series[k].append(None if ratio is None else ratio*mul)
    return series,dict(bins=accepted,grid_bins=nbin,coverage_fraction=duration/lim,accepted_raw_rows=accepted_rows,bin_ms=BIN_NS/1e6,valid_bin_indices=valid_bins)

def extract_cell(d,windows):
    s=load(d/'summary.json'); expected=set(s['cgroup_before']['affinity']); cutoff=s['stop_request_elapsed_ns'] if s['stop_request_elapsed_ns'] is not None else s['end_monotonic_ns']-s['start_monotonic_ns']; out=[]; audit=[]
    with sqlite3.connect((d/'profile.sqlite').resolve().as_uri()+'?mode=ro',uri=True) as db:
        session,clock=db.execute('select utcEpochNs,systemClockNs from TARGET_INFO_SESSION_START_TIME').fetchone()
        offset=s['start_unix_ns']-session; alt=s['start_monotonic_ns']-clock if clock is not None else None
        if alt is not None and abs(alt-offset)>20_000_000: raise ValueError(f'Time mapping differs by >20ms: {offset} vs {alt}')
        metrics={i:EVENTS[n] for i,n in db.execute('select id,name from TARGET_INFO_PERF_METRIC') if n in EVENTS}; comps=dict(db.execute("select componentId,instance from TARGET_INFO_COMPONENT where name='Core'")); allcpus=set(comps.values())
        if not expected<=allcpus: raise ValueError('CPU map missing allocated CPUs')
        if set(metrics.values())!=set(EVENTS.values()): raise ValueError('Required PMU metric names missing')
        if len(allcpus)!=len(comps) or None in allcpus: raise ValueError('Ambiguous CPU component mapping')
        streams=defaultdict(list); old_groups=defaultdict(set); raw_rows=0
        for a,b,c,e,n in db.execute('select start,end,componentId,eventId,count from PERF_EVENT_SOC_OR_CPU_RAW_EVENT order by start,end'):
            if c in comps and e in metrics and n is not None and b>a and n>=0:
                k=(comps[c],metrics[e]); a-=offset; b-=offset
                streams[k].append((a,b,n)); old_groups[(a,b)].add(k); raw_rows+=1
        if not raw_rows: raise ValueError('No valid raw PMU intervals')
        old_complete=sum(len(v)==len(allcpus)*len(EVENTS) for v in old_groups.values())
        alignment=dict(extractor_version=EXTRACTOR_VERSION,utc_offset_ns=offset,monotonic_offset_ns=alt,raw_rows=raw_rows,distinct_exact_intervals=len(old_groups),old_exact_complete_intervals=old_complete,raw_relative_start_ns=min(v[0][0] for v in streams.values()),raw_relative_end_ns=max(v[-1][1] for v in streams.values()),cutoff_ns=cutoff)
    with (d/'process_metrics.csv').open() as f: procs=[{k:int(v) for k,v in r.items()} for r in csv.DictReader(f)]
    # Every feature is strictly limited to a fixed prefix; shorter jobs have no such row.
    for win in windows:
        lim=int(win*1e9)
        if cutoff<lim:
            audit.append(dict(window_s=win,available=False,reason='job_ended_before_window',alignment=alignment)); continue
        row={'id':d.parent.name,'window_s':win}; quality={}
        for label,cpus in [('allocated',expected),('system',allcpus)]:
            series,quality[label]=rebin(streams,cpus,lim)
            indices=quality[label]['valid_bin_indices']
            contiguous=all(b==a+1 for a,b in zip(indices,indices[1:]))
            for k,v in series.items():
                prefix=label+'_'+k; stats(row,prefix,v)
                # Do not treat gaps or undefined ratios as adjacent time samples.
                if not contiguous or any(not finite(x) for x in v):
                    row.pop(prefix+'_diff_std',None); row.pop(prefix+'_lag1_acf',None)
        ps=[r for r in procs if 0<=r['elapsed_ns']<=lim]; hz=s['clock_ticks_per_sec']; cores=[]; fault=[]
        for a,b in zip(ps,ps[1:]):
            dt=(b['elapsed_ns']-a['elapsed_ns'])/1e9
            if dt>0:
                cores.append(((b['utime_ticks']+b['stime_ticks'])-(a['utime_ticks']+a['stime_ticks']))/hz/dt)
                fault.append((b['minor_faults']-a['minor_faults'])/dt)
        for k,v in [('process_effective_cores',cores),('process_minor_fault_rate',fault),('process_rss_bytes',[r['rss_bytes'] for r in ps]),('process_threads',[r['threads'] for r in ps])]: stats(row,k,v)
        quality['process_rows']=len(ps); good=quality['allocated']['coverage_fraction']>=MIN_WINDOW_COVERAGE and quality['system']['coverage_fraction']>=MIN_WINDOW_COVERAGE and len(ps)>=2
        audit.append(dict(window_s=win,available=True,usable=good,quality=quality,alignment=alignment))
        if good: out.append(row)
    return out,audit

def main():
    p=argparse.ArgumentParser(); p.add_argument('--out',type=Path,required=True); p.add_argument('--windows',nargs='+',type=float,default=[2,5,10,20,30]); p.add_argument('--dest',type=Path,help='Separate derived-output directory (raw input stays read-only)'); a=p.parse_args();
    if any(w<=0 or abs(w*1e9/BIN_NS-round(w*1e9/BIN_NS))>1e-8 for w in a.windows): p.error('windows must be positive multiples of 0.5 s')
    root=a.out.resolve(); dest=(a.dest or a.out).resolve(); dest.mkdir(parents=True,exist_ok=True); features=[]; labels=[]; audit={}; errors={}
    for w in sorted(root.iterdir()):
        if not w.is_dir(): continue
        d=w/'D01'; accept=d/'acceptance.json'
        if not accept.exists() or not load(accept)['pass']: continue
        g=[]
        for q in sorted(w.glob('G[0-9][0-9]/acceptance.json')):
            if load(q)['pass']: g.append(load(q.parent/'summary.json'))
        if len(g)!=3 or any(x.get('mode')!='G' or x.get('status')!='complete' or x.get('returncode')!=0 or x.get('encoded_frames_audit')!=1800 for x in g):
            errors[w.name]='Expected three successful complete Ground Truth runs'; audit[w.name]={'error':errors[w.name]}; continue
        wmeta=load(d/'cell.json')['workload']; labels.append(dict(id=w.name,video=wmeta['video'],resolution=wmeta['resolution'],codec=wmeta['codec'],preset=wmeta['preset'],resource_mode=wmeta['resource_mode'],quota=wmeta['quota'],physical_cores=wmeta['physical_cores'],frames=1800,ground_repeats=len(g),runtime_s=st.median(x['wall_s'] for x in g),encoding_fps=st.median(x['encoding_fps_ground_truth'] for x in g),cpu_time_s=st.median(x['cpu_time_s'] for x in g),peak_rss_bytes=st.median(x['peak_rss_bytes'] for x in g)))
        try:
            rows,qa=extract_cell(d,a.windows); features+=rows; audit[w.name]=qa
        except Exception as e: audit[w.name]={'error':str(e)}; errors[w.name]=str(e)
    write_csv(dest/'features_fixed_windows.csv',features); write_csv(dest/'labels.csv',labels); dump(dest/'feature_audit.json',audit)
    print(f'labels={len(labels)} usable_fixed_windows={len(features)}; see feature_audit.json')
    if errors: raise SystemExit(f'Extraction errors in {len(errors)} cells; inspect feature_audit.json')
if __name__=='__main__': main()
