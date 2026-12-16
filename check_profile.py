"""Small fixture checks for quoting, missingness, events, dates, IDs and arrays."""
from pathlib import Path
import importlib.util
import json
import tempfile
import numpy as np

spec = importlib.util.spec_from_file_location('profile_script', Path(__file__).with_name('explore_kuailive.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
    root=Path(tmp)
    for name in ['data/raw','data/processed','outputs']:
        (root/name).mkdir(parents=True)
    (root/'data/raw/click.csv').write_text('user_id,live_id,streamer_id,timestamp,watch_live_time,note\n1,2,3,1746374400022,2852,"a,b"\n1,4,3,1746374401022,0,\n',encoding='utf-8')
    (root/'data/raw/user.csv').write_text('user_id,reg_timestamp,follow_num\n1,2023-05-03,10-100\n5,2024-01-01,0-10\n',encoding='utf-8')
    (root/'outputs/download_manifest.json').write_text(json.dumps({'md5':'fixture','zip_bytes':0,'crc':'fixture'}))
    np.savez_compressed(root/'data/raw/test.npz',vectors=np.array([[1.,float('nan')],[0.,2.]]))
    m.ROOT=root; m.OUT=root/'outputs'
    m.main()
    result=json.loads((root/'outputs/data_profile.json').read_text(encoding='utf-8'))
    assert result['click.csv']['rows']==2
    assert result['click.csv']['missing']['note']==1
    assert result['_global_unique']=={'user_id':2,'streamer_id':1,'live_id':2}
    assert result['_positive_events']==2
    assert result['test.npz:vectors.npy']['nonfinite']==1
    assert 'UTC' in (root/'outputs/data_profile.md').read_text(encoding='utf-8')
print('All fixture checks passed.')
