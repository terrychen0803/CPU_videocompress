#!/usr/bin/env python3
"""Observe any active V2 cell using /proc and per-cell state/progress files."""
import argparse
import json
import os
import time
from pathlib import Path
from pilot import load
from smoke_reference import proc_sample, progress


def alive(pid):
    try:
        os.kill(int(pid),0)
        # A zombie is no longer doing work.
        return Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[0]!='Z'
    except (OSError,ValueError,TypeError,IndexError): return False


def read_json(p):
    try: return load(p)
    except (OSError,ValueError): return {}


def processes(root):
    ffmpeg=[]; profilers=[]
    for p in Path('/proc').iterdir():
        if not p.name.isdigit(): continue
        try: args=(p/'cmdline').read_bytes().decode(errors='replace').split('\0')
        except OSError: continue
        if not args or not args[0]: continue
        name=Path(args[0]).name
        if name=='ffmpeg' and '-progress' in args:
            try: target=Path(args[args.index('-progress')+1]).resolve(); target.relative_to(root)
            except (ValueError,IndexError): continue
            ffmpeg.append((int(p.name),target.parent))
        elif 'nsys' in name and any(str(root) in arg for arg in args):
            profilers.append(int(p.name))
    return ffmpeg,profilers


def snapshot(root, previous=None):
    state=read_json(root/'collector_state.json'); active,profilers=processes(root)
    accepted=sum(bool(read_json(p).get('pass')) for p in root.glob('*/[GD][0-9][0-9]/acceptance.json'))
    cfg=read_json(root/'run_config.json'); total=48*(int(cfg.get('ground_repeats',3))+1)
    result=dict(stage='stopped',completed_cells=accepted,remaining_cells=max(0,total-accepted),total_cells=total,id=None,cell=None,pid=None,frame_count=None,encoding_fps=None,cpu_percent=None,elapsed_s=None,estimated_remaining_s=None)
    pid=None; d=None
    if active:
        pid,d=active[0]; result['active_ffmpeg_processes']=len(active)
    elif state.get('id') and state.get('cell'):
        d=root/state['id']/state['cell']
    if d:
        result.update(id=d.parent.name,cell=d.name)
        ws=read_json(d/'worker_state.json'); pg=progress(d/'audit_progress.txt'); summary=read_json(d/'summary.json')
        if pid and alive(pid):
            result.update(stage='encoder_flush' if ws.get('stage')=='encoder_flush' else 'ffmpeg_encoding',pid=pid)
            start=ws.get('start_monotonic_ns')
            if start: result['elapsed_s']=max(0,(time.monotonic_ns()-start)/1e9)
            try:
                result['frame_count']=int(pg.get('frame',0)); result['encoding_fps']=float(pg.get('fps',0))
            except ValueError: pass
            sample=proc_sample(pid); now=time.monotonic()
            if sample:
                ticks=sample[0]+sample[1]
                if previous and previous.get('pid')==pid and now>previous.get('_sample_time',now):
                    result['cpu_percent']=100*(ticks-previous['_cpu_ticks'])/os.sysconf('SC_CLK_TCK')/(now-previous['_sample_time'])
                result.update(_sample_time=now,_cpu_ticks=ticks)
            fps=result['encoding_fps']
            if result['stage']=='ffmpeg_encoding' and fps and fps>0:
                eta=max(0,(1800-result['frame_count'])/fps)
                if d.name.startswith('D') and result['elapsed_s'] is not None:
                    eta=min(eta,max(0,float(cfg.get('seconds',35))-result['elapsed_s']))
                result['estimated_remaining_s']=eta
        elif summary and profilers:
            result['stage']='nsight_export'
        elif alive(state.get('collector_pid')):
            if state.get('stage')=='collecting': result['stage']='cell_setup_or_acceptance'
            elif state.get('stage')=='failed': result['stage']='failed'
            else: result['stage']='selection_complete'
        elif state.get('stage')=='failed': result['stage']='failed'
    elif alive(state.get('collector_pid')):
        result['stage']=state.get('stage','starting')
    if not active and not profilers and state.get('stage')=='selection_complete': result['stage']='selection_complete'
    if accepted==total: result['stage']='complete'
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--out',type=Path,required=True); p.add_argument('--interval',type=float,default=2); p.add_argument('--once',action='store_true'); a=p.parse_args()
    if a.interval<=0: p.error('--interval must be positive')
    root=a.out.resolve()
    if not root.is_dir(): p.error('--out must be an existing run directory')
    last=None
    try:
        while True:
            last=snapshot(root,last)
            print(json.dumps({k:(round(v,2) if isinstance(v,float) else v) for k,v in last.items() if not k.startswith('_')},ensure_ascii=False),flush=True)
            if a.once: break
            time.sleep(a.interval)
    except KeyboardInterrupt: pass

if __name__=='__main__': main()
