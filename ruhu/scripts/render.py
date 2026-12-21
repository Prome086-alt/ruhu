#!/usr/bin/env python3
"""One-command arc-film renderer: shot manifest + music -> beat-snapped H.264 MP4."""
from __future__ import annotations
import argparse, hashlib, json, math, os, shutil, subprocess, sys, tempfile, warnings
from pathlib import Path
from typing import Any
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / 'public' / '.arc-film-cache'
FPS_DEFAULT = 30

def run(cmd: list[str], *, capture: bool = False) -> bytes | str:
    p = subprocess.run(cmd, check=True, stdout=subprocess.PIPE if capture else None, stderr=subprocess.PIPE if capture else None)
    return p.stdout if capture else ''

def decoded_audio(path: Path, sr: int = 22050) -> np.ndarray:
    raw = run(['ffmpeg','-v','error','-i',str(path),'-vn','-ac','1','-ar',str(sr),'-f','f32le','pipe:1'], capture=True)
    audio = np.frombuffer(raw, dtype='<f4').astype(np.float32)
    if len(audio) < sr * 2:
        raise ValueError('Music must contain at least two seconds of decodable audio.')
    return audio

def onset_curve(audio: np.ndarray, sr: int = 22050, win: int = 1024, hop: int = 256) -> tuple[np.ndarray,float,float,float,float]:
    if len(audio) < win:
        audio = np.pad(audio, (0,win-len(audio)))
    frames = np.lib.stride_tricks.sliding_window_view(audio, win)[::hop]
    mag = np.abs(np.fft.rfft(frames * np.hanning(win).astype(np.float32), axis=1))
    logmag = np.log1p(mag)
    diff = np.maximum(0, np.diff(logmag, axis=0))
    # Bass and low-mid transients matter most for edit accents; high bins retain clicks.
    weights = np.ones(diff.shape[1], dtype=np.float32)
    weights[:max(2, int(150/(sr/win)))] *= 1.35
    env = np.sum(diff * weights[None,:], axis=1)
    env = np.convolve(env, np.ones(5,dtype=np.float32)/5, mode='same')
    env -= np.percentile(env, 25)
    env = np.maximum(env, 0)
    peak = float(np.percentile(env, 99.5))
    if peak > 1e-8:
        env = np.clip(env/peak,0,1)
    else:
        env[:] = 0
    dt = hop/sr
    # Estimate the strongest pulse periodicity in a music-tempo range (60–180 BPM).
    centered = env - env.mean()
    size = 1 << (len(centered)*2 - 1).bit_length()
    spec = np.fft.rfft(centered, n=size)
    ac = np.fft.irfft(spec * np.conj(spec))[:len(centered)]
    lo,hi = max(1,round(.333/dt)),min(len(ac)-1,round(1.0/dt))
    if hi <= lo or np.max(ac[lo:hi+1]) <= 0:
        period = .5
    else:
        # Small preference for a moderately brisk tempo; avoid mistaking a half-time
        # snare interval for the main grid when the half-period is also strongly present.
        lags = np.arange(lo,hi+1)
        vals = ac[lags] / np.maximum(ac[0],1e-9)
        vals *= np.where(lags*dt < .39, .95, 1.0)
        # Log-normal tempo prior around 120 BPM: a bar-level or half-time pulse must be much
        # stronger than the beat to win, so 4-on-the-floor scores read as 120, not 60.
        vals *= np.exp(-.5*(np.log2((60/(lags*dt))/120)/1.0)**2)
        lag = int(lags[np.argmax(vals)])
        period = lag*dt
        # If the pulse estimator latched onto every second beat, use the stronger half-grid.
        half = lag//2
        # Backbeats (snare on 2 and 4) make the half-time lag strongest; below ~80 BPM a
        # clearly present half-period is taken as the beat.
        if half >= lo and ac[half] > ac[lag]*(.45 if lag*dt > .75 else .78):
            period = half*dt
    # Choose the beat phase that lands most often on audible transients.
    candidates = max(2, round(period/dt))
    phase_scores=[]
    for phase in range(candidates):
        ids=np.arange(phase,len(env),candidates)
        phase_scores.append(float(env[ids].mean()) if len(ids) else 0)
    phase=int(np.argmax(phase_scores))*dt
    bpm=60/period if period else 120
    return env,dt,period,phase,bpm

def assign_cut_frames(count: int, total_frames: int, fps: int, env: np.ndarray, dt: float, period: float, phase: float, targets=None) -> list[int]:
    """Place hard cuts on nearby score accents with a decelerating end hold."""
    if count < 2 or total_frames < count*4:
        raise ValueError('Need at least two shots and four frames per shot.')
    raw=np.linspace(1.25,.40,count,dtype=np.float64)
    raw[0]=1.62
    if count > 1: raw[-1]=2.8
    if count > 2: raw[-2]=1.48
    ideal=np.cumsum(raw/raw.sum()*total_frames)[:-1]
    if targets is not None:ideal=np.asarray(targets,dtype=float)
    accent_times=np.arange(len(env))*dt
    strength=np.interp(np.arange(total_frames)/fps,accent_times,env,left=0,right=0)
    min_gap=max(5,round(.16*fps))
    frame_ids=np.arange(total_frames,dtype=np.int32)
    valid_frames=np.arange(1,total_frames,dtype=np.int32)
    dp_prev=np.full(total_frames,np.inf); back=[]
    grid_period=period/2 if period > .40 else period
    grid_distance=np.abs(((frame_ids/fps-phase+grid_period/2)%grid_period)-grid_period/2)/max(grid_period/2,1e-6)
    for k,target in enumerate(ideal):
        timing=((frame_ids-target)/max(fps*.18,1))**2*1.8
        pulse=(grid_distance**2)*.36
        accent=-.88*strength
        local=timing+pulse+accent
        if k==0:
            dp_prev[valid_frames]=local[valid_frames]
            back.append(np.full(total_frames,-1,dtype=np.int32))
            continue
        # Prefix minima implement the minimum inter-cut spacing in O(shots*frames).
        # Recover the best predecessor index for each allowed cut frame.
        pref=np.full(total_frames,np.inf);arg=np.full(total_frames,-1,dtype=np.int32)
        best=np.inf;best_i=-1
        for t in range(total_frames):
            q=t-min_gap
            if q>=0 and dp_prev[q]<best:
                best=float(dp_prev[q]);best_i=q
            pref[t]=best;arg[t]=best_i
        cur=np.full(total_frames,np.inf);cur[valid_frames]=local[valid_frames]+pref[valid_frames]
        back.append(arg);dp_prev=cur
    # Keep the last shot long enough for the final name card.
    last_end=total_frames
    valid=np.arange(total_frames)
    final_cost=dp_prev.copy()
    # A modest endpoint cost preserves the designed final hold without defeating audio sync.
    final_cost += np.maximum(0, fps*1.25-(last_end-valid))**2/(fps**2)*.16
    t=int(np.argmin(final_cost))
    cuts=[t]
    for b in reversed(back[1:]):
        t=int(b[t])
        if t<0: break
        cuts.append(t)
    cuts=list(reversed(cuts))
    if len(cuts)!=count-1:
        # Safe fallback: still accelerate with score-aware local snapping, respecting gaps.
        cuts=[]
        for target in ideal:
            lo=max((cuts[-1]+min_gap) if cuts else 1, round(target-fps*.16))
            hi=min(total_frames-1, round(target+fps*.16))
            if hi<lo: hi=lo
            region=np.arange(lo,hi+1)
            costs=((region-target)/max(fps*.16,1))**2-strength[region]*.45
            cuts.append(int(region[np.argmin(costs)]))
    return [0,*cuts,total_frames]

def image_brightness(image: Image.Image, area: list[float] | None = None) -> float:
    image=image.convert('RGB')
    w,h=image.size
    x,y,cw,ch=area or [.22,.10,.56,.23]
    crop=image.crop((int(x*w),int(y*h),int((x+cw)*w),int((y+ch)*h))).convert('RGB').resize((40,24))
    arr=np.asarray(crop,dtype=np.float32)/255
    lum=.2126*arr[:,:,0]+.7152*arr[:,:,1]+.0722*arr[:,:,2]
    return float(np.percentile(lum,82))

def scrim_opacity(brightness: float) -> float:
    """Map a bright title-zone reading to a stronger dark title scrim."""
    return float(np.clip(.20 + (brightness-.28)*.90, .18, .86))

def frame_for_video(path: Path, seconds: float) -> Image.Image:
    raw=run(['ffmpeg','-v','error','-ss',str(max(0,seconds)),'-i',str(path),'-frames:v','1','-f','image2pipe','-vcodec','png','pipe:1'],capture=True)
    from io import BytesIO
    return Image.open(BytesIO(raw)).convert('RGB')

def materialize(src: Path, public_cache: Path, crop: list[float] | None, output_size: tuple[int,int], superres: str | None) -> tuple[str, int, int]:
    digest=hashlib.sha1((str(src.resolve())+str(src.stat().st_mtime_ns)+str(crop)+str(output_size)+str(superres)+'v2').encode()).hexdigest()[:12]
    ext=src.suffix.lower() or '.bin'
    target=public_cache/f'{digest}{ext}'
    if target.exists():
        if ext in ['.jpg','.jpeg','.png','.webp']:
            with Image.open(target) as im:return str(target.resolve()),im.width,im.height
        return str(target.resolve()),0,0
    if ext in ['.jpg','.jpeg','.png','.webp']:
        with Image.open(src) as original:
            im=original.convert('RGB')
            if crop:
                if len(crop)!=4 or any(v<0 or v>1 for v in crop) or crop[0]+crop[2]>1 or crop[1]+crop[3]>1:
                    raise ValueError(f'Invalid normalized crop for {src}: {crop}')
                w,h=im.size;x,y,cw,ch=crop
                im=im.crop((round(x*w),round(y*h),round((x+cw)*w),round((y+ch)*h)))
                tw,th=output_size
                # Crop first at source resolution. Optional AI SR can restore edges; the
                # deterministic fallback uses Lanczos + restrained unsharp masking.
                if superres:
                    tmp=public_cache/f'{digest}.crop.png';im.save(tmp)
                    up=public_cache/f'{digest}.sr.png'
                    subprocess.run([superres,'-i',str(tmp),'-o',str(up),'-n','realesrgan-x4plus','-s','2'],check=True)
                    im=Image.open(up).convert('RGB')
                else:
                    scale=min(2.0,max(1.0,min(tw/im.width,th/im.height)))
                    if scale>1.01:
                        im=im.resize((round(im.width*scale),round(im.height*scale)),Image.Resampling.LANCZOS)
                        im=im.filter(ImageFilter.UnsharpMask(radius=1.15,percent=115,threshold=3))
            im.save(target,quality=96,subsampling=0,optimize=True)
        with Image.open(target) as im:return str(target.resolve()),im.width,im.height
    target.parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(src,target)
    return str(target.resolve()),0,0

def render_plan(manifest_path: Path,args: argparse.Namespace) -> dict[str,Any]:
    data=json.loads(manifest_path.read_text(encoding='utf-8'))
    shots=data.get('shots',[])
    if len(shots)<2: raise ValueError('The shot list needs at least two shots.')
    if len(shots)>120: raise ValueError('Maximum 120 shots per film.')
    audio_src=(manifest_path.parent/data['music']).resolve()
    if not audio_src.is_file(): raise FileNotFoundError(f'Music not found: {audio_src}')
    audio,delt,period,phase,bpm=onset_curve(decoded_audio(audio_src))
    duration=float(args.duration or data.get('durationSeconds',20))
    if not 3<=duration<=180: raise ValueError('Film duration must be between 3 and 180 seconds.')
    fps=args.fps or int(data.get('fps',FPS_DEFAULT));total=round(duration*fps)
    if not 1<=fps<=240:raise ValueError("Invalid frame rate")
    from continuity import SIZES
    args.aspect=args.aspect or data.get('aspect','16:9')
    if data.get('arc') and args.aspect!=data.get('aspect'):raise ValueError('Recompile the board for this aspect')
    width,height=SIZES[args.aspect]
    if args.uhd:
        if args.preview:raise ValueError('Choose --preview or --uhd')
        width,height=2*width,2*height
    if args.preview: width,height=width//3,height//3
    public_cache=CACHE;public_cache.mkdir(parents=True,exist_ok=True)
    audio_rel,_,_=materialize(audio_src,public_cache,None,(width,height),None)
    boundaries=data.get('cutFrames')
    from arc_tools import reference_cuts,choose_ink
    reference=args.reference or data.get('referenceVideo')
    detected=None;targets=None
    if boundaries is None:
        if reference:
            ref_path=Path(args.reference).resolve() if args.reference else manifest_path.parent/reference
            length,detected=reference_cuts(ref_path,args.scene_threshold)
            if not detected:raise ValueError('No hard cuts detected. Lower --scene-threshold or omit the reference.')
            targets=np.interp(np.arange(1,len(shots))/len(shots),np.linspace(0,1,len(detected)+2),[0,*detected,length])/length*total
        boundaries=assign_cut_frames(len(shots),total,fps,audio,delt,period,phase,targets)
    elif (len(boundaries)!=len(shots)+1 or any(type(n)!=int for n in boundaries)
          or boundaries[0]!=0 or boundaries[-1]!=total or any(a>=b for a,b in zip(boundaries,boundaries[1:]))):
        raise ValueError('cutFrames must contain increasing frame numbers including 0 and the total frame count')
    if any(b<=a for a,b in zip(boundaries,boundaries[1:])):raise ValueError('Invalid shot spacing')
    plan=[];undersized=[]
    for i,s in enumerate(shots):
        srcinfo=s.get('source',{})
        if isinstance(srcinfo,str):srcinfo={'type':'image','src':srcinfo}
        source_type=srcinfo.get('type','image')
        # Portrait-specific sources prevent a severe landscape-center crop.
        name=srcinfo.get('src') or srcinfo.get('source')
        vertical=srcinfo.get('sourceVertical') or s.get('sourceVertical')
        if args.aspect=='9:16' and vertical:name=vertical
        source_path=(manifest_path.parent/name).resolve()
        if not source_path.is_file():raise FileNotFoundError(f"Shot {s.get('id',i+1)} source not found: {source_path}")
        crop=srcinfo.get('crop') if name==srcinfo.get('src') else None
        asset,w0,h0=materialize(source_path,public_cache,crop,(width,height),args.superres)
        if source_type=='image' and w0 and h0:
            need_w=width if args.aspect=='16:9' else width
            # Flag sources too small for the frame (enlarged grid cells look soft).
            if w0<need_w*.70 or h0<height*.70:
                undersized.append(f"{s.get('id',i+1)} ({w0}×{h0})")
        start,end=boundaries[i],boundaries[i+1]
        if source_type=='video':
            still=frame_for_video(source_path,float(srcinfo.get('from',0))+(end-start)/(fps*2))
        else:
            with Image.open(source_path) as im:
                if crop:
                    w,h=im.size;x,y,cw,ch=crop;im=im.crop((round(x*w),round(y*h),round((x+cw)*w),round((y+ch)*h)))
                still=im.convert('RGB')
        if source_type=='video' and (still.width<width*.70 or still.height<height*.70):
            undersized.append(f"{s.get('id',i+1)} ({still.width}×{still.height})")
        brightness=image_brightness(still,s.get('title_area'))
        # Optional static analysis override can be used after art direction review.
        contrast=scrim_opacity(brightness)
        title=s.get('title',{})
        if isinstance(title,str):title={'zh':title,'en':title}
        style=s.get('titleStyle','straight')
        geo=s.get('geometry') or [.5,.65]
        ink=s.get('ink','light')
        if ink=='auto':ink=choose_ink(still,width,height,geo,style)
        plan.append({'ink':ink,'geometry':geo,'titleStyle':style,'join':s.get('join',True),'luma':float(still.convert('L').resize((1,1)).getpixel((0,0))),'id':str(s.get('id',i+1)),'from':start,'duration':end-start,'sourceType':source_type,
          'asset':asset,'videoFrom':round(float(srcinfo.get('from',0))*fps),'titleZh':title.get('zh',''),'titleEn':title.get('en',''),
          'motion':s.get('motion','push-in' if i%2==0 else 'drift-left'),'contrast':contrast,'outro':bool(s.get('outro',False))})
    if undersized:
        short=', '.join(undersized[:8]) + ('…' if len(undersized)>8 else '')
        print(f"Warning: {len(undersized)} source(s) are small for {args.aspect}: {short}. Use higher-resolution sources.",file=sys.stderr)
    return {'flow':data.get('flow',False),'arc':data.get('arc'),'shots':plan,'audio':audio_rel,'width':width,'height':height,'fps':fps,'frames':total,'language':args.language,
            'analysis':{'referenceSeconds':detected,'targetFrames':targets.tolist() if targets is not None else None,'inks':[s['ink'] for s in plan],'estimatedBpm':round(bpm,2),'beatPeriodSeconds':round(period,4),'phaseSeconds':round(phase,4),'cutFrames':boundaries}}

def locate_font(family: str, fallback: str) -> str:
    # 1) explicit override, 2) a font dropped into fonts/, 3) fontconfig, 4) common system paths.
    cjk=family.startswith('Noto')
    override=os.environ.get('ARC_FILM_CJK_FONT' if cjk else 'ARC_FILM_LATIN_FONT')
    if override:
        if Path(override).is_file():return override
        raise FileNotFoundError(f'Font override not found: {override}')
    keys=('serif','cjk','sc','song','ming') if cjk else ('inter','sans','helvetica','arial')
    for f in sorted((ROOT/'fonts').glob('*')):
        if f.suffix.lower() in ('.ttf','.otf','.ttc','.otc') and any(k in f.name.lower() for k in keys):
            return str(f)
    if shutil.which('fc-match'):
        try:
            found=subprocess.check_output(['fc-match','-f','%{file}',family],text=True).strip()
            if found and Path(found).is_file():return found
        except subprocess.CalledProcessError:
            pass
    candidates=[fallback]
    if family.startswith('Noto'):
        candidates += [
            '/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc',
            '/usr/share/fonts/noto-cjk/NotoSerifCJK-Regular.ttc',
            '/System/Library/Fonts/Supplemental/Songti.ttc',
            '/Library/Fonts/NotoSerifCJK-Regular.ttc',
            'C:/Windows/Fonts/NotoSerifCJK-Regular.ttc',
            'C:/Windows/Fonts/simsun.ttc',
        ]
    else:
        candidates += [
            '/usr/share/fonts/truetype/inter/Inter-Medium.ttf',
            '/Library/Fonts/Inter.ttc',
            '/Library/Fonts/Inter-Regular.otf',
            '/System/Library/Fonts/Helvetica.ttc',
            '/System/Library/Fonts/Supplemental/Arial.ttf',
            '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
            'C:/Windows/Fonts/Inter-Regular.otf',
            'C:/Windows/Fonts/arial.ttf',
        ]
    for candidate in candidates:
        if Path(candidate).is_file():return candidate
    raise FileNotFoundError(f'Could not find a font for {family}. Install Noto Serif CJK and Inter, put the files in fonts/, '
                            'or set ARC_FILM_CJK_FONT / ARC_FILM_LATIN_FONT.')

def font_for(path: str, size: int, cjk: bool, weight: int = 500) -> ImageFont.FreeTypeFont:
    if cjk and path.lower().endswith(('.ttc','.otc')):
        try:font=ImageFont.truetype(path,size,index=2)
        except OSError:font=ImageFont.truetype(path,size,index=0)
    else:
        font=ImageFont.truetype(path,size)
    # Variable fonts open at their default instance, often ExtraLight: pin a readable weight.
    try:
        axes=font.get_variation_axes()
        values=[]
        for ax in axes:
            name=ax.get('name',b'');name=name.decode('latin-1') if isinstance(name,bytes) else str(name)
            lo,hi=ax.get('minimum',0),ax.get('maximum',0)
            values.append(max(lo,min(hi,weight)) if 'weight' in name.lower() else ax.get('default',lo))
        if values:font.set_variation_by_axes(values)
    except (OSError,AttributeError,KeyError):
        pass
    return font

def title_overlay(shot: dict[str,Any], language: str, width: int, height: int) -> Image.Image:
    overlay=Image.new('RGBA',(width,height),(0,0,0,0));draw=ImageDraw.Draw(overlay)
    if min(width,height)==360:return title_overlay(shot,language,width*3,height*3).resize((width,height),Image.Resampling.LANCZOS)
    if not shot['titleZh'] and not shot['titleEn']:return overlay
    if shot.get('titleStyle')=='arc':
        from arc_tools import caption
        return caption(shot,language,width,height,font_for,locate_font)
    scale=min(width,height)/1080
    top=.155 if height>width else .205
    is_final=shot['outro']; top=.185 if height>width and is_final else (.19 if is_final else top)
    title_en=shot['titleEn'];title_zh=shot['titleZh']
    if language=='en':primary,primary_cjk=title_en,False
    else:primary,primary_cjk=title_zh,True
    bilingual=language=='both'
    secondary,secondary_cjk=(title_en,False) if language!='en' else (title_zh,True)
    en_size=88 if height>width and is_final else (67 if height>width else (80 if is_final else 57))
    zh_size=80 if height>width and is_final else (61 if height>width else (74 if is_final else 54))
    zh_size,en_size=round(zh_size*scale),round(en_size*scale)
    primary_size=zh_size if primary_cjk else en_size
    font_path=locate_font('Noto Serif CJK SC','/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc') if primary_cjk else locate_font('Inter','/usr/share/fonts/opentype/inter/Inter-Medium.otf')
    primary_font=font_for(font_path,primary_size,primary_cjk)
    y=round(top*height)
    line_width=round(width*(.054 if height>width else .046))
    center=width//2
    dot_y=y-round(22*scale);dot_r=round(3*scale)
    draw.line((center-line_width//2,dot_y,center+line_width//2,dot_y),fill=(255,196,119,230),width=round(2*scale))
    draw.ellipse((center-dot_r,dot_y-dot_r,center+dot_r,dot_y+dot_r),fill=(255,196,119,235))
    dark=shot.get('ink')=='dark'
    outline=(245,248,248,195) if dark else (3,8,17,220)
    draw.text((center,y),primary,font=primary_font,fill=(21,31,39,255) if dark else (241,246,250,255),anchor='mt',
              stroke_width=round(2*scale),stroke_fill=outline)
    if bilingual:
        secondary_size=zh_size if secondary_cjk else en_size
        second_path=locate_font('Noto Serif CJK SC','/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc') if secondary_cjk else locate_font('Inter','/usr/share/fonts/opentype/inter/Inter-Medium.otf')
        second_font=font_for(second_path,secondary_size,secondary_cjk)
        bbox=draw.textbbox((center,y),primary,font=primary_font,anchor='mt',stroke_width=2)
        sy=bbox[3]+(14 if height>width else 10)
        draw.text((center,sy),secondary,font=second_font,fill=(27,39,49,255) if dark else (212,226,237,255),anchor='mt',
                  stroke_width=round(2*scale),stroke_fill=outline)
    return overlay

def cover_frame(source: Image.Image, width: int, height: int, zoom: float, pan_x: float) -> np.ndarray:
    source=source.convert('RGB')
    sw,sh=source.size
    scale=max(width/sw,height/sh)*zoom
    rw,rh=max(width,round(sw*scale)),max(height,round(sh*scale))
    resized=source.resize((rw,rh),Image.Resampling.LANCZOS)
    max_x,max_y=rw-width,rh-height
    cx=max(0,min(max_x,round(max_x*.5+pan_x*max_x)))
    cy=max(0,min(max_y,round(max_y*.5)))
    return np.asarray(resized.crop((cx,cy,cx+width,cy+height)),dtype=np.float32)

def render_mp4(plan: dict[str,Any], output: Path, crf: int=18) -> None:
    try:import cv2
    except ImportError as exc:raise RuntimeError('Install project requirements with: python3 -m pip install -r requirements.txt') from exc
    width,height,fps=plan['width'],plan['height'],plan['fps']
    total=plan['frames'];duration=total/fps
    cmd=['ffmpeg','-y','-v','error','-f','rawvideo','-pix_fmt','bgr24','-s',f'{width}x{height}','-r',str(fps),'-i','pipe:0',
         '-i',plan['audio'],'-map','0:v:0','-map','1:a:0','-af','apad','-t',f'{duration:.6f}',
         '-c:v','libx264','-preset','medium','-crf',str(crf),'-pix_fmt','yuv420p','-c:a','aac','-b:a','192k',
         '-movflags','+faststart',str(output)]
    encoder=subprocess.Popen(cmd,stdin=subprocess.PIPE)
    assert encoder.stdin is not None
    # Vignette is a fixed optical falloff. Bright-title scrim is independently
    # calibrated per shot below from its sampled luminance.
    yy,xx=np.mgrid[0:height,0:width].astype(np.float32)
    radius=np.sqrt(((xx-width/2)/(width*.72))**2+((yy-height/2)/(height*.78))**2)
    vignette=np.clip(1-.22*np.clip((radius-.42)/.75,0,1)**2, .76,1)[...,None]
    from continuity import Continuity,MotionReader
    arc=Continuity(plan) if plan.get('arc') else None
    scene_start=0
    try:
        for shot in plan['shots']:
            still=shot['sourceType']=='image'
            if still:
                base=Image.open(shot['asset']).convert('RGB')
                capture=None
            else:
                base=None;capture=cv2.VideoCapture(shot['asset'])
                if not capture.isOpened():raise RuntimeError(f"Could not decode video source {shot['asset']}")
                capture.set(cv2.CAP_PROP_POS_MSEC,shot['videoFrom']/fps*1000)
                reader=MotionReader(capture,shot,fps,plan['flow'])
            overlay=np.asarray(title_overlay(shot,plan['language'],width,height),dtype=np.float32)
            title_rgb=overlay[:,:,:3];title_alpha=overlay[:,:,3:4]/255
            has_title=bool(title_alpha.max())
            scrim=np.clip(shot['contrast'],.18,.86)
            y=np.arange(height,dtype=np.float32)/height
            # Smoothstep falloff: full backing behind the title, no visible edge on flat colour fields.
            a,b=(.20,.50) if height>width else (.24,.60)
            ramp=np.clip((y-a)/(b-a),0,1);fade=1-ramp*ramp*(3-2*ramp)
            alpha=(scrim*fade)[:,None,None]
            cache=None
            locked=still and shot['motion']=='locked'
            fixed=cover_frame(base,width,height,1,0) if locked else None
            for local in range(shot['duration']):
                if cache is not None:
                    encoder.stdin.write(cache)
                    continue
                progress=local/max(1,shot['duration']-1)
                if shot['motion']=='drift-left':direction=-1
                elif shot['motion']=='drift-right':direction=1
                else:direction=-.35 if scene_start%2 else .35
                if still:
                    zoom=(1.035+(.095 if height>width else .072)*progress) if height>width else 1.018+.072*progress
                    pan=direction*(progress-.5)*.12
                    if shot['motion']=='locked':zoom,pan=1,0
                    frame=fixed.copy() if locked else cover_frame(base,width,height,zoom,pan)
                else:
                    last_video_frame=cv2.cvtColor(reader.read(local),cv2.COLOR_BGR2RGB)
                    frame=cover_frame(Image.fromarray(last_video_frame),width,height,1,0)
                frame*=vignette
                if shot['titleStyle']=='straight' and shot['ink']=='light' and (not arc or has_title):frame*=1-alpha
                if arc:arc.apply(frame,shot,local)
                if has_title:frame=frame*(1-title_alpha)+title_rgb*title_alpha
                packet=cv2.cvtColor(np.clip(frame,0,255).astype(np.uint8),cv2.COLOR_RGB2BGR).tobytes()
                encoder.stdin.write(packet)
                if locked and not arc:cache=packet
            if capture is not None:capture.release()
            if base is not None:base.close()
            scene_start+=shot['duration']
            print(f"Rendered shot {shot['id']} ({scene_start}/{total} frames)",flush=True)
        encoder.stdin.close()
        code=encoder.wait()
        if code:raise subprocess.CalledProcessError(code,cmd)
    except BaseException:
        try:encoder.stdin.close()
        except Exception:pass
        encoder.kill();encoder.wait()
        raise

def main() -> int:
    p=argparse.ArgumentParser(description='Beat-sync, animate and render an arc-motif film.')
    p.add_argument('--shots',default=str(ROOT/'examples'/'demo'/'shots.json'),help='Path to a shot-list JSON file (default: the code-generated demo; run scripts/make_demo.py first).')
    p.add_argument('--aspect',choices=['16:9','9:16','3:2'],default=None)
    p.add_argument('--language',choices=['zh','en','both'],default='zh')
    p.add_argument('--duration',type=float,help='3–180 seconds; defaults to the manifest.')
    p.add_argument('--fps',type=int,default=0)
    p.add_argument('--out',help='Output MP4 path.')
    p.add_argument('--superres',help='Optional realesrgan-ncnn-vulkan executable; crops contact sheets before upscaling.')
    p.add_argument('--crf',type=int,default=18,help='H.264 CRF; lower is larger/higher quality (default 18).')
    p.add_argument('--dry-run',action='store_true',help='Analyze beats and validate all sources without rendering.')
    p.add_argument('--reference',help='Reference video; normalized cuts guide beat selection')
    p.add_argument('--scene-threshold',type=float,default=.24)
    p.add_argument('--uhd',action='store_true',help='Render directly at twice the base canvas dimensions')
    p.add_argument('--preview',action='store_true')
    args=p.parse_args()
    global CACHE
    CACHE=Path(args.shots).resolve().parent/'.ruhu-cache'
    manifest=Path(args.shots).expanduser().resolve()
    try:
        plan=render_plan(manifest,args)
        CACHE.mkdir(parents=True,exist_ok=True)
        plan_path=CACHE/'render-plan.json';plan_path.write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf-8')
        analysis_path=manifest.parent/'timing.json';analysis_path.write_text(json.dumps(plan['analysis'],indent=2),encoding='utf-8')
        print(f"Audio grid ≈ {plan['analysis']['estimatedBpm']:.1f} BPM; {len(plan['analysis']['cutFrames'])-2} beat-aware cuts; {plan['frames']/plan['fps']:.2f}s; {args.aspect}; {args.language}.")
        if args.dry_run:return 0
        default_out=manifest.parent/'outputs'/f"{manifest.parent.name}-{args.language}-{args.aspect.replace(':','x')}.mp4"
        if args.uhd:default_out=default_out.with_name(default_out.stem+'-uhd.mp4')
        output=Path(args.out).expanduser().resolve() if args.out else default_out.resolve()
        output.parent.mkdir(parents=True,exist_ok=True)
        print('Rendering:',output)
        render_mp4(plan,output,args.crf)
        return 0
    except (ValueError,FileNotFoundError,subprocess.CalledProcessError,KeyError) as e:
        print(f'arc-film: {e}',file=sys.stderr)
        if isinstance(e,FileNotFoundError) and manifest.parent==(ROOT/'examples'/'demo').resolve():
            print('arc-film: the demo frames and score are generated locally; run  python3 scripts/make_demo.py  first.',file=sys.stderr)
        return 2

if __name__=='__main__':
    raise SystemExit(main())
