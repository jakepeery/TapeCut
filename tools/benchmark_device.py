import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))  # the program's modules
import json
from mobileclip import CACHE, cases, speed_test, np, sp, ff
if __name__=='__main__':
    _,info,_=next(cases())
    cmd=ff('-v','error','-ss',info['start'],'-i',info['path'],'-an','-frames:v',96,
           '-vf','fps=1,scale=342:256,crop=256:256','-pix_fmt','rgb24','-f','rawvideo','pipe:1')
    x=np.frombuffer(sp.check_output(cmd),np.uint8).reshape(-1,256,256,3)
    result=speed_test(x,8)
    (CACHE/'mobileclip-speed.json').write_text(json.dumps(result,indent=2))
