#!/usr/bin/env python3
"""Recompute the RTX3090 final acceptance from immutable local experiment inputs.
Only allowlisted aggregate fields are published; all SQLite access is read-only.
"""
import argparse
import csv
from collections import Counter
from pathlib import Path
import statistics as st
from pilot import load, dump, sha, configs, EVENTS, parse_cpus
from extract_v22 import extract_cell, write_csv

WINDOWS=[2,5,10,20,30]
RECOVERY={'P12_Q2','P12_Q4','P18_Q2'}

def audit(source, dest):
    required=['pilot.py','pilot_recovery.py','collect.sh','collect_recovery.sh',
              'smoke_reference.py','extract.py','extract_v22.py','accept_cpu_dryrun.py',
              'fix_cpu_pilot_flush.py','README.md','assets/manifest.json']
    for name in required:
        assert (source/name).is_file(), f'Missing source: {name}'
    mf=load(source/'assets/manifest.json')
    assert mf['workloads']==configs() and len(mf['workloads'])==48
    assert len(mf['files'])==6
    for name, item in mf['files'].items():
        assert sha(source/'assets'/name)==item['sha256'], f'Asset mismatch: {name}'
        stream=item['probe']['streams'][0]
        assert item['frames']==1800 and stream['avg_frame_rate']=='30/1'
    roots={n:source/'runs'/n for n in ['RTX3090_pilot_v21','RTX3090_pilot_recovery_01','RTX3090_pilot_final']}
    original=roots['RTX3090_pilot_v21']; recovery=roots['RTX3090_pilot_recovery_01']; final=roots['RTX3090_pilot_final']
    source_hashes={name:sha(source/name) for name in required if name.endswith(('.py','.sh'))}
    config_hashes={n:sha(r/'run_config.json') for n,r in roots.items()}
    for n, r in roots.items():
        cfg=load(r/'run_config.json')
        collector='pilot_recovery.py' if n=='RTX3090_pilot_recovery_01' else 'pilot.py'
        assert cfg['source_code_sha256']==source_hashes[collector], f'Collector hash mismatch: {n}'
        assert cfg['assets_manifest_sha256']==sha(source/'assets/manifest.json')
        assert cfg['seconds']==35 and cfg['ground_repeats']==3 and cfg['profile_repeats']==1
    integ=load(final/'integration_manifest.json')
    assert set(integ['replaced_profiles'])==RECOVERY and integ['analysis_dataset_only']
    assert integ['recovery_run_config']==load(recovery/'run_config.json')
    cells=list(final.glob('*/[GD][0-9][0-9]/acceptance.json'))
    assert len(cells)==192
    assert {p.parent.parent.name for p in cells}=={w['id'] for w in mf['workloads']}
    features=[]; labels=[]; coverage=[]; counts=Counter(); forced=conditional=0
    for w in mf['workloads']:
        wid=w['id']; gs=[]
        for cell in ['G01','G02','G03','D01']:
            d=final/wid/cell; a=load(d/'acceptance.json'); s=load(d/'summary.json'); c=load(d/'cell.json')
            assert a['pass'] and a['pass_check'] and a['returncode']==0, (wid,cell,'acceptance')
            assert s['workload']==c['workload']==w and c['mode']==s['mode']==cell[0]
            assert s['core_limit_check']
            expected=set(c['expected_cpus'])
            for key in ['cgroup_before','cgroup_after']:
                cg=s[key]; assert set(cg['affinity'])==expected==parse_cpus(cg['cpuset.cpus.effective'])
                quota,period=cg['cpu.max'].split()
                assert (quota=='max') if w['quota'] is None else quota!='max' and abs(int(quota)/int(period)-w['quota'])<.001
            adopted=recovery if cell=='D01' and wid in RECOVERY else original
            # Prove the final selection against original/recovery, including raw telemetry.
            artifacts=['summary.json','acceptance.json','cell.json','audit_progress.txt']
            if cell=='D01': artifacts+=['profile.sqlite','profile.nsys-rep','process_metrics.csv','node_metrics.jsonl','netdata.json']
            for name in artifacts:
                assert sha(d/name)==sha(adopted/wid/cell/name), (wid,cell,name,'provenance')
            forced+=int(bool(s['forced_kill']))
            conditional+=int(str(a.get('acceptance_type','')).startswith('conditional'))
            if cell[0]=='G':
                assert s['status']=='complete' and s['returncode']==0 and s['encoded_frames_audit']==1800
                assert s['stop_request_elapsed_ns'] is None
                gs.append(s); counts['ground_truth_runs']+=1
            else:
                assert s['status'] in ('complete','planned_stop') and not s['forced_kill']
                inv=load(d/'pmu_inventory.json'); assert inv['pass_check'] and not inv['missing_allocated']
                counts['dry_runs']+=1
        labels.append(dict(id=wid,video=w['video'],resolution=w['resolution'],codec=w['codec'],preset=w['preset'],resource_mode=w['resource_mode'],quota=w['quota'],physical_cores=w['physical_cores'],frames=1800,ground_repeats=3,runtime_s=st.median(x['wall_s'] for x in gs),encoding_fps=st.median(x['encoding_fps_ground_truth'] for x in gs),cpu_time_s=st.median(x['cpu_time_s'] for x in gs),peak_rss_bytes=st.median(x['peak_rss_bytes'] for x in gs)))
        rows, audit_rows=extract_cell(final/wid/'D01',WINDOWS)
        features+=rows
        for a in audit_rows:
            q=a.get('quality',{})
            coverage.append(dict(id=wid,window_s=a['window_s'],available=a['available'],usable=a.get('usable',False),reason=a.get('reason','accepted' if a.get('usable') else 'coverage_below_threshold'),allocated_pmu_coverage=q.get('allocated',{}).get('coverage_fraction'),system_pmu_coverage=q.get('system',{}).get('coverage_fraction'),process_rows=q.get('process_rows')))
        print(wid,'usable windows',len(rows),flush=True)
    window_counts={str(w):sum(x['window_s']==w for x in features) for w in WINDOWS}
    actual=dict(configurations=len(labels),ground_truth_runs=counts['ground_truth_runs'],dry_runs=counts['dry_runs'],total_cells=len(cells),runtime_labels=len(labels),valid_feature_windows=len(features),windows=window_counts,forced_kill=forced,conditional_acceptance=conditional)
    expected=dict(configurations=48,ground_truth_runs=144,dry_runs=48,total_cells=192,runtime_labels=48,valid_feature_windows=203,windows={'2':48,'5':47,'10':41,'20':35,'30':32},forced_kill=0,conditional_acceptance=0)
    assert actual==expected, f'Actual dataset differs from acceptance targets: {actual}'
    # Compare recomputation against existing derived data without modifying it.
    with (final/'labels.csv').open() as f: old_labels=list(csv.DictReader(f))
    with (final/'features_fixed_windows.csv').open() as f: old_features=list(csv.DictReader(f))
    assert {x['id']:float(x['runtime_s']) for x in old_labels}=={x['id']:x['runtime_s'] for x in labels}
    assert {(x['id'],float(x['window_s'])) for x in old_features}=={(x['id'],x['window_s']) for x in features}
    dest.mkdir(parents=True,exist_ok=True)
    write_csv(dest/'labels.csv',labels); write_csv(dest/'window_coverage.csv',coverage)
    summary=dict(dataset='RTX3090_pilot_final',**actual,resource_modes=dict(Counter(w['id'].split('_')[1] for w in mf['workloads'])),pmu_sampling_ms=100,rebin_ms=500,min_pmu_coverage=.7,asset_manifest_sha256=sha(source/'assets/manifest.json'),source_sha256=source_hashes,run_config_sha256=config_hashes,recovery_profiles=sorted(RECOVERY),ground_truth_reused=True,provenance_verified=True,recomputed_from_read_only_sqlite=True,public_export='allowlisted aggregate fields only',runtime_s=dict(min=min(x['runtime_s'] for x in labels),median=st.median(x['runtime_s'] for x in labels),max=max(x['runtime_s'] for x in labels)))
    dump(dest/'summary.json',summary)
    print('PASS',actual,flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--source',type=Path,required=True); p.add_argument('--dest',type=Path,required=True); a=p.parse_args(); audit(a.source.resolve(),a.dest.resolve())
