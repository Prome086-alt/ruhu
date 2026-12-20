"""Compile one board into geometry, prompts and an Arc Film manifest."""
from pathlib import Path
import argparse,json,subprocess,sys
from make_guides import render_arc_guide,render_circle_guide
p=argparse.ArgumentParser()
p.add_argument('board',type=Path)
p.add_argument('--city',action='store_true')
a=p.parse_args()
b=json.loads(a.board.read_text('utf-8-sig'))
root=a.board.resolve().parent
aspect=b.get('aspect','16:9')
if aspect not in ['16:9','9:16']:p.error('aspect must be 16:9 or 9:16')
w,h=(1920,1080) if aspect=='16:9' else (1080,1920)
if a.city and aspect!='16:9':p.error('city grid requires 16:9')
shots=[]; prompts=[]; ids=set()
for s in b['shots']:
    k=str(s['id'])
    if k in ids:p.error('duplicate id '+k)
    ids.add(k)
    mode=s.get('shape','mid')
    if a.city and mode!='mid':p.error('city grid uses mid')
    if mode not in ['flat','mid','steep','circle']:p.error('invalid shape')
    guide=f'{mode}-{w}x{h}.png'
    if not (root/guide).exists():
        img=render_circle_guide(w,h,.58*min(w,h)/h) if mode=='circle' else render_arc_guide(w,h,mode)
        img.save(root/guide)
    geo='center the circle at (50%,50%), diameter 58% of short side' if mode=='circle' else 'align arc crest at (50%,50%) with horizontal tangent'
    prompts.append(dict(id=k,guide=guide,prompt=f"{aspect}, {b.get('style','cinematic natural light')}. {s['subject']} Match guide, {geo}. Locked camera, no lettering. Motion: {s.get('motion','subtle light change')}"))
    src=s.get('src','media/'+k+'.png')
    video=Path(src).suffix.lower() in ['.mp4','.mov','.mkv','.webm']
    shots.append(dict(id=k,title=s.get('title',s.get('name','')),source=dict(type='video' if video else 'image',src=src,**{'from':s.get('start',0)}),motion=s.get('camera','locked')))
def save(name,data):
    (root/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),'utf8')
if a.city:subprocess.run([sys.executable,str(Path(__file__).with_name('build_prompts.py')),str(a.board),'-o',str(root/'city-grid.json')],check=True)
save('prompts.json',prompts)
save('shots.json',dict(music=b.get('music','music.wav'),durationSeconds=b.get('durationSeconds',22),fps=b.get('fps',60),shots=shots))
