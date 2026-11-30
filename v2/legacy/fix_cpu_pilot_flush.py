#!/usr/bin/env python3
"""Local, one-run migration: extend stop grace without changing observation cutoff."""
import argparse, hashlib, json, os, shutil, time
from pathlib import Path

def sha(b): return hashlib.sha256(b).hexdigest()
def atomic(p,b):
    t=p.with_name(p.name+'.flush_patch_tmp'); t.write_bytes(b)
    if p.exists(): os.chmod(t,p.stat().st_mode & 0o777)
    t.replace(p)
def jbytes(o): return (json.dumps(o,indent=2,ensure_ascii=False)+'\n').encode()
def main():
    p=argparse.ArgumentParser(); p.add_argument('--out',type=Path,required=True); a=p.parse_args()
    root=Path.cwd(); src=root/'pilot.py'; out=a.out.resolve(); cfgp=out/'run_config.json'; failed=out/'P24_N/D01/summary.json'
    cfg=json.loads(cfgp.read_text()); s=json.loads(failed.read_text())
    if s.get('forced_kill') is not True or s.get('stop_request_elapsed_ns') is None:
        raise SystemExit('STOP: failure is not a confirmed post-stop forced kill. Inspect summary.json and logs; no files changed.')
    original=src.read_bytes(); old=sha(original)
    if cfg.get('source_code_sha256')!=old: raise SystemExit('STOP: pilot.py hash differs from run_config.json; no files changed.')
    marker=b'if stop is not None and el>=stop+5e9: killed=True; p.kill(); break'
    replacement=b'if stop is not None and el>=stop+30e9: killed=True; p.kill(); break'
    if original.count(marker)!=1: raise SystemExit('STOP: original five-second grace code not found exactly once; no files changed.')
    updated=original.replace(marker,replacement); compile(updated,str(src),'exec'); new=sha(updated)
    tag=str(time.time_ns()); hist=out/'protocol_amendments'/('flush_grace_'+tag); hist.mkdir(parents=True)
    shutil.copy2(src,hist/'pilot_before.py'); shutil.copy2(cfgp,hist/'run_config_before.json')
    accepted=[]
    for f in sorted(out.glob('*/[GD][0-9][0-9]/acceptance.json')):
        if json.loads(f.read_text()).get('pass'): accepted.append(str(f.parent.relative_to(out)))
    record=dict(reason='P24_N/D01 confirmed forced kill after requested stop',old_source_code_sha256=old,new_source_code_sha256=new,old_stop_grace_s=5,new_stop_grace_s=30,observation_limit_s=cfg['seconds'],previously_accepted_cells=accepted,failed_summary=s,utc_unix_ns=time.time_ns())
    atomic(hist/'amendment.json',jbytes(record)); cfg['source_code_sha256']=new
    # Keep accepted cells and failed data unchanged; the collector archives failed cells on retry.
    atomic(src,updated); atomic(cfgp,jbytes(cfg))
    print('PATCH PASS: stop grace 5 -> 30 seconds; observation limit unchanged:',cfg['seconds']); print('Preserved accepted cells:',len(accepted)); print('Provenance:',hist)
if __name__=='__main__': main()
