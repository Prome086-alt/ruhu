"""Compile one board into geometry, prompts and an Arc Film manifest."""
from pathlib import Path
import argparse,json,subprocess,sys
from make_guides import render_circle_guide
from continuity import SIZES,settings,distance
from PIL import Image
import numpy as np
p=argparse.ArgumentParser()
p.add_argument('board',type=Path)
p.add_argument('--city',action='store_true')
a=p.parse_args()
b=json.loads(a.board.read_text('utf-8-sig'))
root=a.board.resolve().parent
aspect=b.get('aspect','16:9')
if aspect not in SIZES:p.error('unknown aspect')
w,h=SIZES[aspect]
style=b.get('transition','classic')
if style not in ('classic','soft','real','dynamic'):p.error('invalid transition')
locked=style!='classic'
if a.city and ('apex' in b or 'edge' in b):p.error('city grids use fixed geometry')
config=None
if a.city and aspect!='16:9':p.error('city grid requires 16:9')
shots=[]; prompts=[]; ids=set(); materials=[]; videos=[]
for s in b['shots']:
    k=str(s['id'])
    if k in ids:p.error('duplicate id '+k)
    ids.add(k)
    mode=s.get('shape','mid')
    if a.city and mode!='mid':p.error('city grid uses mid')
    if mode not in ['flat','mid','steep','circle']:p.error('invalid shape')
    join=s.get('join',True) and not s.get('outro',False)
    if locked and join and (mode=='circle' or s.get('camera','locked')!='locked'):
        p.error('matched shots need a locked camera and an arc')
    suffix=''
    if mode!='circle':
        top,end=settings(b,aspect,mode)
        suffix=f'-{top:g}-{end:g}'
        if locked and join:
            if config and (config['apex'],config['edge'])!=(top,end):p.error('arc geometry must match')
            config=dict(apex=top,edge=end,blendFrames=int(b.get('blendFrames',round(b.get('fps',60)*.1) if style=='soft' else 0)),rim=style=='soft',light=float(b.get('light',.55)))
            if not 0<=config['light']<=1 or not 0<=config['blendFrames']<=24:p.error('invalid light or blendFrames')
    guide=f'{mode}-{w}x{h}{suffix}.png'
    if not (root/guide).exists():
        img=render_circle_guide(w,h,.58*min(w,h)/h) if mode=='circle' else Image.fromarray(np.clip(216-146*np.clip(distance(w,h,top,end)/1.5+.5,0,1),0,255).astype('uint8')).convert('RGB')
        img.save(root/guide)
    geo='center the circle at (50%,50%), diameter 58% of short side' if mode=='circle' else f'place crest at (50%,{top*100:g}%), both edges at {end*100:g}% height from the top, horizontal tangent. Use the real silhouette, no drawn outline or halo'
    prompts.append(dict(id=k,guide=guide,prompt=f"{aspect}, {b.get('style','cinematic natural light')}. {s['subject']} Match guide, {geo}. Locked camera, no lettering. Motion: {s.get('motion','subtle light change')}"))
    label=s.get('titleStyle',b.get('titleStyle','straight'))
    if label not in ('straight','arc') or (mode=='circle' and label=='arc'):p.error('invalid titleStyle for shape')
    ink=s.get('ink',b.get('ink','auto' if label=='arc' else 'light'))
    if ink not in ('light','dark','auto'):p.error('invalid ink')
    geom=[top,end] if mode!='circle' else None
    src=s.get('src','media/'+k+'.png')
    if label=='arc' and s.get('camera','locked')!='locked':p.error('arc captions require a locked camera')
    clip=s.get('clip')
    materials.append(dict(id=k,source=src,clip=clip,kind=s.get('kind','待核'),reference=s.get('reference',''),viewpoint=s.get('viewpoint',''),features=s.get('features',[]),rights=s.get('rights','待核')))
    action=s.get('motion','保持静止')
    videos.append(dict(id=k,src=src,prompt=f"固定机位，保持构图、弧线和曝光不变。{s['subject']}。只做一个动作：{action}。禁止推拉摇移、字幕和额外闪光。"))
    if clip:
        if not (root/clip).is_file():p.error('missing explicit clip: '+clip)
        src=clip
    video=Path(src).suffix.lower() in ['.mp4','.mov','.mkv','.webm']
    shots.append(dict(id=k,titleStyle=label,ink=ink,geometry=geom,join=join,outro=s.get('outro',False),title=s.get('title',s.get('name','')),source=dict(type='video' if video else 'image',src=src,**{'from':s.get('start',0)}),motion=s.get('camera','locked')))
def save(name,data):
    (root/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),'utf8')
if a.city:subprocess.run([sys.executable,str(Path(__file__).with_name('build_prompts.py')),str(a.board),'-o',str(root/'city-grid.json')],check=True)
save('prompts.json',prompts)
save('prompts_video.json',videos)
save('materials.generated.json',materials)

save('shots.json',dict(aspect=aspect,referenceVideo=b.get('referenceVideo'),arc=config,flow=b.get("flow",style=="dynamic"),transition=style,cutFrames=b.get('cutFrames'),music=b.get('music','music.wav'),durationSeconds=b.get('durationSeconds',22),fps=b.get('fps',60),shots=shots))
