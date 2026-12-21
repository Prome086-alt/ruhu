"""Prepare offline API workflow copies for MiniMax H3. Never enqueue jobs."""
from pathlib import Path
import argparse,json,copy,math
from PIL import Image


def main():
    p=argparse.ArgumentParser()
    p.add_argument('board',type=Path)
    p.add_argument('--workflow',required=True,type=Path,help='Existing single-image H3 workflow, API JSON')
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--ids',nargs='+')
    p.add_argument('--source-fps',type=float,default=24)
    p.add_argument('--width',type=int,default=768)
    a=p.parse_args()
    def load(file):
        return json.loads(file.read_text('utf-8-sig'))
    root=a.board.resolve().parent
    board=load(a.board)
    compiled=load(root/'shots.json')
    shots=board['shots']
    rows=load(root/'prompts_video.json')
    if [row['id'] for row in rows]!=[str(s['id']) for s in shots]:p.error('Recompile the board')
    if a.out.exists():p.error('Choose a fresh output directory')
    if a.width<64 or a.width%16 or not 1<=a.source_fps<=120:p.error('Invalid width or source frame rate')
    workflow=load(a.workflow)
    graph=workflow.get('prompt',workflow)
    if not isinstance(graph,dict):p.error('Use API JSON, not the visual editor format')
    def one(cls):
        nodes=[node for node in graph.values() if isinstance(node,dict) and node.get('class_type')==cls]
        if len(nodes)!=1:p.error('Expected one '+cls+' node in API workflow')
        return nodes[0]['inputs']
    h3=one('MiniMaxH3ImageToVideo')
    inp=one('LoadImage')
    save=one('SaveImage')
    first=h3.get('first_frame')
    if not first or graph.get(str(first[0]),{}).get('inputs') is not inp:p.error('Connect LoadImage directly to first_frame')
    rate=compiled['fps']
    cuts=compiled.get('cutFrames')
    if not cuts:
        timing=load(root/'timing.json')
        cuts=timing['cutFrames']
    if len(cuts)!=len(rows)+1 or cuts[0]!=0 or cuts[-1]!=round(compiled['durationSeconds']*rate) or any(y<=x for x,y in zip(cuts,cuts[1:])):
        p.error('Refresh timing using render.py --dry-run at the board frame rate')
    selected=set(a.ids or [row['id'] for row in rows])
    if selected-{row['id'] for row in rows}:p.error('Unknown shot ID')
    jobs=[]
    index=[]
    for i,(s,row) in enumerate(zip(shots,rows)):
        if row['id'] not in selected or s.get('clip') or compiled['shots'][i]['source']['type']=='video':continue
        src=root/row['src']
        with Image.open(src) as im:
            w,h=im.size
        aw,ah=map(int,compiled['aspect'].split(':'))
        if abs(w/h/(aw/ah)-1)>.02:p.error('Align the first frame to the project aspect: '+str(src))
        stem=f'ruhu_{i+1:03}'
        inp['image']=stem+'.png'
        h3.update(prompt=row['prompt'],width=a.width,height=16*round(a.width*h/w/16),
                  length=max(2,math.ceil(((cuts[i+1]-cuts[i])/rate+float(s.get('start',0)))*a.source_fps)))
        save['filename_prefix']=stem+'/'+stem
        jobs.append((src,stem,copy.deepcopy(graph)))
        index.append(dict(id=row['id'],workflow=stem+'.json',firstFrame=inp['image'],prefix=save['filename_prefix'],frames=h3['length'],fps=a.source_fps,clip='clips/'+stem+'.mp4'))
    if not jobs:p.error('No stills selected')
    a.out.mkdir(parents=True)
    (a.out/'input').mkdir()
    for src,stem,data in jobs:
        with Image.open(src) as im:im.convert('RGB').save(a.out/'input'/(stem+'.png'))
        (a.out/(stem+'.json')).write_text(json.dumps(data,ensure_ascii=False,indent=2),'utf8')
    (a.out/'jobs.json').write_text(json.dumps(index,ensure_ascii=False,indent=2),'utf8')
    print(f'Prepared {len(jobs)} local workflows. No jobs submitted.')


if __name__=='__main__':main()
