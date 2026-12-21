"""Shared arc geometry and pre-caption foreground transition."""
import numpy as np
from _common import ARC_PROFILES

SIZES={'16:9':(1920,1080),'3:2':(1620,1080),'9:16':(1080,1920)}

def settings(board,aspect,shape='mid'):
    w,h=SIZES[aspect]
    apex=float(board.get('apex',.55 if aspect=='3:2' else .5))
    edge=float(board.get('edge',apex+ARC_PROFILES[shape]['edge_y_frac']-.5))
    if not 0<apex<edge<1 or (edge-apex)*h>w/2+1e-6:
        raise ValueError('Invalid arc: require 0 < apex < edge < 1 and rise <= half width')
    return apex,edge

def distance(w,h,apex,edge):
    rise=(edge-apex)*h
    r=((w/2)**2+rise**2)/(2*rise)
    x=np.arange(w,dtype='f')+.5-w/2
    y=np.arange(h,dtype='f')[:,None]+.5-h*apex-r
    return r-np.hypot(x,y)

def ease(t):
    t=np.clip(t,0,1)
    return t*t*(3-2*t)

class Continuity:
    """Blend the previous clean foreground while cutting the subject on beat."""
    def __init__(self,plan):
        w,h=plan['width'],plan['height']
        self.fps=plan['fps']
        self.options=plan['arc']
        d=distance(w,h,self.options['apex'],self.options['edge'])
        self.start=max(0,int(h*self.options['apex'])-2)
        scale=h/1024
        self.mask=ease(d[self.start:]/max(1,4*scale))[...,None]
        self.indices=np.where(abs(d)<19*scale)
        z=d[self.indices][:,None]/scale
        self.band=ease((z+4.4)/2.3)*ease((7.3-z)/2.8)
        self.shade=.14*ease((z+18)/14)*ease((2-z)/4)+.12*ease((z-3)/5)*ease((19-z)/11)
        self.x=(self.indices[1].astype('f')+.5)/w
        self.previous=None
        self.mean=float(np.median([s['luma'] for s in plan['shots']]))
    def apply(self,frame,shot,n):
        if shot['outro'] or not shot['join']:
            self.previous=None
            return
        gain=np.clip((self.mean-shot['luma'])*.28,-10,10)
        if abs(gain)>.1:
            # Bounded midtone correction, anchored blacks and whites.
            frame+=gain*(4/255)*frame*(1-frame/255)
        lower=frame[self.start:]
        count=min(self.options['blendFrames'],shot['duration']-1)
        if self.previous is not None and n<count:
            t=ease((n+1)/(count+1))
            lower+=(self.previous-lower)*self.mask*(1-t)
        if n==shot['duration']-1:
            self.previous=lower.copy()
        if not self.options['rim']:return
        center=.5-.595*np.cos((shot['from']+n)/self.fps*np.pi/5.17)
        g=np.exp(-.5*((self.x-center)/.105)**2)[:,None]*self.options['light']
        a=self.band*(.82+.1*g)
        rgb=np.array([237,227,198],dtype='f')+g*np.array([13,16,34],dtype='f')
        frame[self.indices]=frame[self.indices]*(1-self.shade)*(1-a)+rgb*a


class MotionReader:
    """Interpolate inside one clip. Never use the next shot for lookahead."""
    def __init__(self,cap,shot,fps,flow):
        import cv2
        self.cv=cv2
        self.cap=cap
        self.ratio=(cap.get(cv2.CAP_PROP_FPS) or fps)/fps
        self.shot=shot
        self.flow=flow and self.ratio<1
        self.idx=-1
        self.pair=None
        self.maps=None

    def read(self,n):
        cv=self.cv
        pos=n*self.ratio
        i=int(pos)
        while self.idx<i:
            if self.pair is None:
                ok,self.a=self.cap.read()
                if not ok:raise ValueError(f"Clip too short for shot {self.shot['id']} at frame {n}")
            else:
                self.a=self.pair
                self.pair=None
            self.maps=None
            self.idx+=1
        t=pos-i
        if not self.flow or t<1e-5 or i+1>=self.shot['duration']*self.ratio-1e-6:
            return self.a
        if self.pair is None:
            ok,self.pair=self.cap.read()
            if not ok:return self.a
        if self.maps is None:
            a,b=[cv.cvtColor(m,cv.COLOR_BGR2GRAY) for m in (self.a,self.pair)]
            if cv.absdiff(a,b).mean()>42:
                self.maps=False
            else:
                engine=cv.DISOpticalFlow_create(cv.DISOPTICAL_FLOW_PRESET_FAST)
                grid=np.indices(a.shape,dtype='f')[::-1].transpose(1,2,0)
                self.maps=(grid,engine.calc(a,b,None),engine.calc(b,a,None))
        if self.maps is False:return self.a
        grid,ab,ba=self.maps
        p=cv.remap(self.a,grid-t*ab,None,cv.INTER_LINEAR,borderMode=cv.BORDER_REPLICATE)
        q=cv.remap(self.pair,grid-(1-t)*ba,None,cv.INTER_LINEAR,borderMode=cv.BORDER_REPLICATE)
        return cv.addWeighted(p,1-t,q,t,0)
