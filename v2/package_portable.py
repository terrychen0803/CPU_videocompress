#!/usr/bin/env python3
"""Package current V2 code and the six frozen videos, excluding runs and sources."""
import argparse
import tarfile
from pathlib import Path
from pilot import ROOT, load, sha, configs


def package(assets, output):
    mf=load(ROOT/'assets/manifest.json')
    assert mf['workloads']==configs()
    assert sha(assets/'manifest.json')==sha(ROOT/'assets/manifest.json')
    for name, item in mf['files'].items():
        assert Path(name).name==name and name.endswith('.mp4')
        assert sha(assets/name)==item['sha256'], f'Asset mismatch: {name}'
    code=[p for p in ROOT.glob('*.py')]+list((ROOT/'tests').glob('*.py'))+[ROOT/'legacy/fix_cpu_pilot_flush.py',ROOT/'collect.sh',ROOT/'README.md',ROOT/'assets/manifest.json']
    docs=[ROOT.parent/'docs'/name for name in ['CPU_V2_EXPERIMENT_PROTOCOL.md','CPU_V2_DATA_SCHEMA.md','MULTI_NODE_DEPLOYMENT.md']]+[ROOT.parent/'CHANGELOG.md']
    # Do not overwrite an existing portable artifact.
    output.parent.mkdir(parents=True,exist_ok=True)
    with output.open('xb') as f:
        with tarfile.open(fileobj=f,mode='w:gz') as tar:
            for p in sorted(code): tar.add(p,arcname=str(Path('v2')/p.relative_to(ROOT)),recursive=False)
            for p in docs: tar.add(p,arcname=str(p.relative_to(ROOT.parent)),recursive=False)
            for name in sorted(mf['files']): tar.add(assets/name,arcname='v2/assets/'+name,recursive=False)
    output.with_name(output.name+'.sha256').write_text(sha(output)+'  '+output.name+'\n')
    print(output.name,sha(output))

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--assets-source',type=Path,required=True); p.add_argument('--output',type=Path,required=True); a=p.parse_args(); package(a.assets_source.resolve(),a.output.resolve())
