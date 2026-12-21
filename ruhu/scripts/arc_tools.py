"""Arc inspection, caption mapping and reference timing for 入弧."""
import math
import re
import subprocess
import cv2
import numpy as np
from PIL import Image, ImageDraw


def geometry(w,h,apex,edge):
    rise=h*(edge-apex)
    if not (0 < apex < edge < 1 and rise <= w/2+1e-5):
        raise ValueError('Invalid arc endpoints')
    r=((w/2)**2+rise**2)/(2*rise)
    return r,h*apex+r


def curve(w,h,apex,edge):
    r,cy=geometry(w,h,apex,edge)
    x=np.arange(w,dtype=float)+.5-w/2
    return cy-np.sqrt(np.maximum(0,r*r-x*x))-.5


def inspect_arc(rgb,apex,edge):
    """Measure signed vertical errors of local edges, rejecting ambiguous peaks."""
    h,w=rgb.shape[:2]
    xs=np.linspace(1,w-2,101).round().astype(int)
    target=curve(w,h,apex,edge)[xs]
    blurred=cv2.GaussianBlur(rgb,(5,5),1)
    grad=np.max(np.abs(cv2.Sobel(blurred,cv2.CV_32F,0,1,ksize=3)),axis=2)/4
    span=max(5,round(.045*h))
    offsets=np.arange(-span,span+1)[:,None]
    rows=target.round().astype(int)+offsets
    vals=grad[rows.clip(0,h-1),xs]
    idx=np.argmax(vals,axis=0)
    peak=vals[idx,np.arange(len(xs))]
    rival=np.where(abs(offsets-(idx-span))>max(3,h*.005),vals,0).max(axis=0)
    good=(peak>12)&(peak>rival*1.12)&(idx>0)&(idx<2*span)
    delta=(target.round()+idx-span-target)
    err=np.abs(delta[good])
    limit=max(2,.005*h)
    return dict(coverage=round(float(good.mean()),3),
                median_px=round(float(np.median(err)),2) if err.size else None,
                p95_px=round(float(np.percentile(err,95)),2) if err.size else None,
                review=bool(good.mean()<.75 or not err.size or np.percentile(err,95)>limit),
                offsets_px=[round(float(v),2) if ok else None for v,ok in zip(delta,good)])


def reference_cuts(path,threshold=.24):
    """Detect source hard cuts in presentation time, including variable-rate clips."""
    if not 0<threshold<1:raise ValueError('scene threshold must be between 0 and 1')
    args=['ffmpeg','-hide_banner','-nostdin','-v','info','-i',str(path),'-an',
          '-vf',f"setpts=PTS-STARTPTS,scale=256:144,select='gt(scene,{threshold})',showinfo",
          '-fps_mode','passthrough','-f','null','-']
    proc=subprocess.run(args,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,encoding='utf8',errors='replace',check=True)
    stamps=[float(x) for x in re.findall(r'pts_time:\s*([0-9.eE+-]+)',proc.stderr)]
    raw=subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0',
        '-show_entries','stream=duration','-of','csv=p=0',str(path)],text=True).strip()
    if not raw or raw=='N/A':
        raw=subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0',str(path)],text=True)
    duration=float(raw)
    if not math.isfinite(duration) or duration<=0:raise ValueError('Cannot determine reference duration')
    return duration,sorted(set(t for t in stamps if 0<t<duration))


def caption(shot,lang,w,h,font_for,locate_font):
    """Lay out a straight strip then map it onto a circle at output resolution."""
    top,end=shot['geometry']
    radius,cy=geometry(w,h,top,end)
    lines=[]
    if lang!='en' and shot['titleZh']:lines.append((shot['titleZh'],True))
    if lang!='zh' and shot['titleEn'] and (not lines or shot['titleEn']!=lines[0][0]):
        lines.append((shot['titleEn'],False))
    out=Image.new('RGBA',(w,h))
    light=shot['ink']=='light'
    fg=(255,248,229,255) if light else (19,30,37,255)
    border=(6,12,23,184) if light else (255,251,237,180)
    unit=min(w/16,h/9)
    for index,(label,cjk) in enumerate(lines):
        path=locate_font('Noto Serif CJK SC','/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc') if cjk else locate_font('Inter','/usr/share/fonts/opentype/inter/Inter-Medium.otf')
        rad=radius-unit*(.68+.56*index)
        if rad<=0:raise ValueError('Arc too steep for curved caption')
        available=2*rad*math.asin(min(.84,.41*w/rad))
        size=max(9,round(unit*(.44 if not index else .29)))
        font=font_for(path,size,cjk)
        size=int(size*min(1,available/max(1,font.getlength(label))))
        if size<max(7,unit*.16):raise ValueError('Shorten curved caption: '+label)
        font=font_for(path,size,cjk)
        stroke=max(1,round(unit*.012))
        box=font.getbbox(label,stroke_width=stroke)
        sw,sh=box[2]-box[0]+8,box[3]-box[1]+8
        strip=Image.new('RGBA',(sw,sh))
        ImageDraw.Draw(strip).text((4-box[0],4-box[1]),label,font=font,fill=fg,stroke_width=stroke,stroke_fill=border)
        angle=sw/(2*rad)
        x0=max(0,int(w/2-(rad+sh/2)*math.sin(angle))-2)
        y0=int(cy-rad-sh/2)-2
        y1=math.ceil(cy-(rad-sh/2)*math.cos(angle))+2
        if y0<0 or y1>h:raise ValueError('Move the arc higher or shorten curved caption')
        x=np.arange(x0,w-x0,dtype='f')[None,:]+.5-w/2
        y=cy-np.arange(y0,y1,dtype='f')[:,None]-.5
        mx=rad*np.arctan2(x,y)+(sw-1)/2
        my=rad-np.hypot(x,y)+(sh-1)/2
        warped=cv2.remap(np.asarray(strip.convert('RGBa')),mx.astype('f'),my.astype('f'),cv2.INTER_CUBIC)
        out.alpha_composite(Image.fromarray(warped,'RGBa').convert('RGBA'),(x0,y0))
    return out


def choose_ink(still,w,h,geo,style):
    from PIL import ImageOps
    if style=='straight':
        x,y,cw,ch=(.18,.14,.64,.20)
        pic=ImageOps.fit(still.convert('L'),(320,180))
        values=np.asarray(pic)[round(y*180):round((y+ch)*180),round(x*320):round((x+cw)*320)]
    else:
        unit=min(w/16,h/9)
        r,cy=geometry(w,h,*geo)
        pic=ImageOps.fit(still.convert('L'),(max(1,w//4),max(1,h//4)))
        a=np.linspace(-min(.58,.23*w/r),min(.58,.23*w/r),100)
        rad=r-unit*np.linspace(.48,1.35,16)[:,None]
        xx=((w/2+rad*np.sin(a))/4).astype(int).clip(0,pic.width-1)
        yy=((cy-rad*np.cos(a))/4).astype(int).clip(0,pic.height-1)
        values=np.asarray(pic)[yy,xx]
    return 'dark' if np.median(values)>=152 else 'light'
