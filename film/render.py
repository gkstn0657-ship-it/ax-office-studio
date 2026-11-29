"""Edit isolated Chromium footage and original narration into the AX Office feature film."""
import argparse
import bisect
import io
import os
import shutil
import tarfile
import json
import math
import re
import subprocess
import sys
import wave
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FILM = Path(__file__).resolve().parent
SITE = FILM.parent / "studio"
HERE = FILM / ".build"
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--capture", type=Path, help="Use a newly captured directory instead of the original screen recording.")
parser.add_argument("--audio", type=Path, default=FILM / "audio", help="Narration folder containing WAV takes and narration.json.")
parser.add_argument("--output", type=Path, default=HERE / "media", help="Directory for the new MP4, VTT and poster.")
parser.add_argument("--stills", action="store_true", help="Render poster, captions and QA frames only.")
args = parser.parse_args()
OUT = args.output
OUT.mkdir(parents=True, exist_ok=True)
HERE.mkdir(exist_ok=True)

# Read the original, versioned camera takes directly from the archive.
# Newly filmed takes use the same relative paths and timeline metadata.
original = {}
if args.capture is None:
    with tarfile.open(FILM / "original-capture.tar.xz", mode="r|xz") as footage:
        for member in footage:
            if member.isfile():
                original[member.name] = footage.extractfile(member).read()

def captured(name):
    if args.capture is None:
        return original[name]
    return (args.capture / name).read_bytes()

W,H,FPS=1280,720,25
DUR=[10.4,9.7,8.8,7.2,10.5,10.7,10.7,5.4]
START=np.cumsum([0]+DUR).tolist(); TOTAL=round(START[-1],1)
keys=['open','setup','fee','clarify','confirm','approve','result','close']
ink=(236,240,251); muted=(171,180,202); lilac=(164,180,255)
fontpath = Path(os.environ['WINDIR']) / 'Fonts'
@lru_cache(maxsize=None)
def font(n,name='kr'):
    return ImageFont.truetype(str(fontpath/{'kr':'malgun.ttf','bold':'malgunbd.ttf','display':'segoeuib.ttf','mono':'consola.ttf'}[name]),n)
def drawtxt(d,pos,value,size,color=ink,which='kr',anchor='lt'):
    d.text(pos,value,font=font(size,which),fill=color,anchor=anchor,stroke_width=0)
def smooth(p):
    p=max(0.,min(1.,p));return p*p*(3-2*p)
def mix(a,b,p):return a+(b-a)*p
def datepart(iso):
    d=datetime.fromisoformat(iso)
    return f'{d.month:02d}.{d.day:02d}   {d.hour:02d}:{d.minute:02d}'
proof = json.loads(captured("capture-proof.json"))
tts = json.loads((args.audio / "narration.json").read_text(encoding="utf-8"))
if [row["key"] for row in tts] != keys:
    raise ValueError("Narration scene order differs from the edit timeline.")
for row, span in zip(tts, DUR):
    if row["voice_duration"] > span - .44:
        raise ValueError("Narration exceeds its chapter: " + row["key"])
sources = {name: json.loads(captured(f"raw/{name}/scene.json"))
           for name in ("open", "setup", "fee", "clarify", "suggest", "confirm", "approve", "result", "readback")}
@lru_cache(maxsize=12)
def jpg(key, src):
    return Image.open(io.BytesIO(captured(f"raw/{key}/{src}.jpg"))).convert("RGB")
def source(key,p):
    info=sources[key];frames=info['frames'];ts=[f['t'] for f in frames]
    t=min(1,max(0,p))*ts[-1];idx=max(0,bisect.bisect_right(ts,t)-1)
    return jpg(key,frames[idx]['id']),info['rects']
def coords(r,key):
    x,y,w,h=r[key];return x+w/2,y+h/2,w,h
def roi(key,p):
    # A virtual camera follows the recorded control, then the real reply. All UI
    # pixels come from the same site's original browser frames.
    if key=='open':
        if p<.42:
            return COVER,724,335,mix(755,725,smooth(p/.42))
        image,r=source('open',.8);x,y,w,h=coords(r,'impacts')
        return image,x,y,max(220,w/1.8)*mix(1.11,.98,smooth(p))
    if key=='setup':
        image,r=source(key,min(1,p*1.24));x,y,w,h=coords(r,'contact');sx,sy,_,_=coords(r,'start')
        end=smooth((p-.28)/.58);return image,x+82,mix(y-30,(y+sy)/2+4,end),mix(297,354,end)
    if key in ('fee','clarify'):
        image,r=source(key,min(1,p/0.72))
        x,y,w,h=coords(r,'form');cx,cy,cw,ch=coords(r,'log')
        pan=smooth((p-.45)/.27);return image,mix(x,cx,pan),mix(y-13,cy+30,pan),mix(331,355,pan)
    if key=='confirm':
        if p<.57:
            q=p/.57;image,r=source('suggest',min(1,q*1.25))
            x,y,w,h=coords(r,'form');cx,cy,_,_=coords(r,'log')
            pan=smooth((q-.56)/.35);return image,x,mix(y-13,cy+30,pan),352
        q=(p-.57)/.43;image,r=source('confirm',min(1,q*1.55))
        x,y,w,h=coords(r,'log');rx,ry,rw,rh=coords(r,'review')
        pan=smooth((q-.62)/.38);return image,mix(x,rx,pan),mix(y+52,ry+45,pan),mix(350,348,pan)
    if key=='approve':
        image,r=source(key,max(0,min(1,(p-.39)/.42)))
        ref=sources['confirm']['rects'];x,y,w,h=coords(ref,'result')
        return image,x-29,y-15,mix(378,421,smooth(p)),
    if key=='result':
        if p<.2:
            image,r=source('approve',1);x,y,w,h=coords(r,'calendar');return image,x-25,y-4,262
        if p<.43:
            image,r=source('result',.04+.48*(p-.2)/.23)
            bar=sources['approve']['rects']['historyBar']
            return image,bar[0]+bar[2]-178,bar[1]+20,253
        image,r=source('readback',smooth((p-.43)/.57))
        x,y,w,h=coords(r,'history');side=r['history'][0]
        ch=mix(346,365,smooth((p-.43)/.57))
        return image,side-2+ch*.958,y-10,ch
    raise KeyError(key)

def gradient():
    yy,xx=np.mgrid[:H,:W]
    radial=np.exp(-((xx-920)/550)**2-((yy-300)/350)**2)
    edge=np.exp(-((xx-110)/430)**2-((yy-675)/245)**2)
    a=np.zeros((H,W,3))
    for c,(v,r,e) in enumerate([(11,16,4),(16,18,3),(29,38,8)]):
        a[:,:,c]=v+r*radial+e*edge+.7*np.sin(xx*.027+yy*.011)
    return Image.fromarray(a.astype('uint8'))
BG=gradient()
HERO=Image.open(SITE/'hero.webp').convert('RGB')
COVER=Image.open(io.BytesIO(captured('site-hero.jpg'))).convert('RGB')
def crop_to(im,cx,cy,h,wsize,hsize,scale=1):
    cx*=scale;cy*=scale;h*=scale; w=h*(wsize/hsize)
    if w>im.width: h*=im.width/w;w=im.width
    if h>im.height:w*=im.height/h;h=im.height
    x=max(0,min(im.width-w,cx-w/2));y=max(0,min(im.height-h,cy-h/2))
    return im.resize((wsize,hsize),Image.Resampling.BICUBIC,(x,y,x+w,y+h))
def roundmask(w,h,r):
    mask=Image.new('L',(w,h));ImageDraw.Draw(mask).rounded_rectangle((0,0,w-1,h-1),r,fill=255);return mask
MASK=roundmask(824,464,14)
HERMASK=roundmask(622,475,20)
def brand(d,x,y):
    for j in range(2):
        for i in range(2):
            d.rounded_rectangle((x+i*10,y+j*10,x+i*10+8,y+j*10+8),2,fill=[(119,142,255),(161,179,255),(97,120,255),(216,223,255)][j*2+i])
    drawtxt(d,(x+32,y-4),'AX Office',23,ink,'display')
def header(im,mode):
    d=ImageDraw.Draw(im);brand(d,55,42)
    d.line((201,41,201,62),fill=(69,79,99),width=1)
    drawtxt(d,(221,46),'PRODUCT FILM',15,(161,174,197),'mono')
    d.ellipse((1075,46,1084,55),fill=(155,180,255))
    drawtxt(d,(1095,41),'공개 시뮬레이션',17,(210,219,239),'bold')
def footer(im,idx,total):
    d=ImageDraw.Draw(im)
    d.line((54,646,1226,646),fill=(53,63,83),width=1)
    drawtxt(d,(54,672),'AX OFFICE   /   업무 자동화 시연',16,(150,162,185),'kr')
    x0=417;xmax=1075
    for a,b in zip([0,10.4,20.1,36.1,46.6,57.3],[10.4,20.1,36.1,46.6,57.3,TOTAL]):
        x=x0+round((xmax-x0)*a/TOTAL);xe=x0+round((xmax-x0)*b/TOTAL)-5
        d.rounded_rectangle((x,678,xe,681),2,fill=(49,61,83))
        if total>a:
            stop=round(mix(x,xe,min(1,(total-a)/(b-a))))
            if stop>x:d.rounded_rectangle((x,678,stop,681),2,fill=(143,163,255))
    sec=int(total);drawtxt(d,(1225,672),f'{sec//60:02d}:{sec%60:02d}  /  01:13',17,(209,219,242),'mono','rt')
def titlecard(local,end=False,poster=False):
    im=BG.copy();header(im,0);d=ImageDraw.Draw(im)
    zoom=(1.0 if poster else 1+.025*smooth(local/(DUR[-1] if end else 4.8)))
    hi=HERO.resize((round(750*zoom),round(500*zoom)),Image.Resampling.BICUBIC)
    x=(hi.width-622)//2;y=(hi.height-475)//2
    photo=hi.crop((x,y,x+622,y+475));im.paste(photo,(610,122),HERMASK)
    d=ImageDraw.Draw(im)
    drawtxt(d,(57,142),'루멘 미니    /    출시 연기 대응',19,lilac,'bold')
    line1,line2=('다음 일정은','직접 정해 보세요.') if end else ('전화 한 통으로,','촬영 일정 조율.')
    drawtxt(d,(53,220),line1,62 if end else 64,ink,'bold')
    drawtxt(d,(53,301),line2,59 if end else 64,(158,177,255),'bold')
    d.line((57,422,108,422),fill=(142,164,255),width=3)
    desc=('가상 촬영팀이 되어 시간을 제안하고,','승인 후 결과를 확인해 보세요.') if end else ('가상 통화에서 대체 시간을 고르고','담당자가 승인하는 실제 체험 화면')
    for n,t in enumerate(desc):drawtxt(d,(56,457+n*38),t,23,(197,207,226))
    return im
labels={
 'open':('01   /   상황 파악',['출시일이','바뀌었습니다.'],['영업 시연은 유지하고','촬영 일정은 다시 잡습니다.'],'루멘 미니 · 출시 연기 대응'),
 'setup':('02   /   통화 시작',['상대와 발주를','선택합니다.'],['가상 업체명을 입력한 뒤','해당 촬영 발주서를 고릅니다.'],'AX-PO-1128'),
 'fee':('03   /   조건 문의',['변경 수수료','12만 원'],['발주서에 따라 다른 비용을','대화에서 먼저 확인합니다.'],'가상 촬영팀과의 대화'),
 'clarify':('03   /   조건 문의',['“오후에','가능해요.”'],['날짜와 시각이 충분하지 않으면','비서가 한 번 더 묻습니다.'],'대화 중 · 변경안 생성 전'),
 'confirm':('04   /   후보 재확인',['날짜와 시각을','다시 읽습니다.'],['상대방이 시간을 확인하면','담당자에게 변경안이 올라갑니다.'],'후보 확인 → 승인 대기'),
 'approve':('05   /   담당자 승인',['원문과 비용을','확인하고 승인.'],['선택한 발주서와 촬영 시각을','한 화면에서 검토합니다.'],'모의 승인 · 실제 결제 없음'),
 'result':('06   /   처리 결과',['하나의 일정,','바뀐 시각.'],['같은 촬영 일정의 변경 이력이','새로고침 뒤에도 유지됩니다.'],'캘린더 · 처리 기록'),
}
def stageframe(key,i,t):
    p=t/DUR[i]
    if key=='open' and t<4.45:return titlecard(t)
    if key=='close':return titlecard(t,True)
    if key=='open':p=(t-4.45)/(DUR[0]-4.45)
    im=BG.copy();header(im,i);d=ImageDraw.Draw(im)
    label,lines,desc,tag=labels[key]
    drawtxt(d,(54,143),label,17,lilac,'bold')
    disp=round(10*(1-smooth(min(1,p/.13))))
    for j,tx in enumerate(lines):
        size=47 if key not in ('confirm','approve') else 42
        drawtxt(d,(51,230+j*66+disp),tx,size,(ink if j==0 else lilac),'bold')
    d.line((55,392,96,392),fill=(121,145,255),width=3)
    if key=='result':
        drawtxt(d,(55,424),'기존',15,muted);drawtxt(d,(105,422),datepart(proof['before']),21,(186,199,220),'mono')
        drawtxt(d,(55,463),'변경',15,lilac);drawtxt(d,(105,460),datepart(proof['after']),21,ink,'mono')
    else:
        for j,tx in enumerate(desc):drawtxt(d,(54,426+j*32),tx,19,(192,203,224))
    width=math.ceil(d.textlength(tag,font=font(15)))+29
    d.rounded_rectangle((54,555,54+width,589),17,fill=(31,41,65),outline=(59,72,109),width=1)
    drawtxt(d,(68,564),tag,15,(186,202,249))
    src,cx,cy,h=roi(key,p);out=crop_to(src,cx,cy,h,824,430,1.25)
    panel=Image.new('RGB',(824,464),(235,238,245));panel.paste(out,(0,34));dd=ImageDraw.Draw(panel)
    for j,col in enumerate([(147,160,184),(174,184,201),(194,203,216)]):
        dd.ellipse((15+j*12,14,21+j*12,20),fill=col)
    drawtxt(dd,(64,9),'AX Office   /   체험 페이지',14,(70,84,107),'bold')
    drawtxt(dd,(807,10),'실제 화면',12,(91,103,123),'kr','rt')
    dd.line((0,33,824,33),fill=(206,214,227))
    im.paste(panel,(402,138),MASK)
    return im
def frame(i,t):
    key=keys[i];im=stageframe(key,i,t)
    footer(im,i,START[i]+t)
    # Breath-length cross-dissolves, retaining sharp state changes inside each chapter.
    if i and t<.26:
        prev=stageframe(keys[i-1],i-1,DUR[i-1]-.08)
        footer(prev,i-1,START[i]-.08)
        im=Image.blend(prev,im,smooth(t/.26))
    if key=='open' and 4.45<=t<4.73:
        prev=titlecard(4.45);footer(prev,0,t);im=Image.blend(prev,im,smooth((t-4.45)/.28))
    return im

def make_audio():
    sr=44100; audio=np.zeros((int(TOTAL*sr),2),dtype=np.float32)
    for i,row in enumerate(tts):
        with wave.open(str(args.audio/(row['key']+'.wav'))) as w:
            src=np.frombuffer(w.readframes(w.getnframes()),dtype='<i2').astype(np.float32)/32768
            rate=w.getframerate()
        dst=np.interp(np.arange(round(len(src)*sr/rate))*rate/sr,np.arange(len(src)),src)
        peak=np.max(np.abs(dst));rms=np.sqrt(np.mean(dst[abs(dst)>.025]**2))
        dst*=min(.88/max(peak,.01),.173/max(rms,.01))
        begin=round((START[i]+.44)*sr)
        audio[begin:begin+len(dst)] += dst[:,None]
    # An original sparse score: a low pad, a clean bell at chapter boundaries.
    a=np.arange(len(audio),dtype=np.float32)/sr
    score=np.zeros(len(audio),dtype=np.float32)
    for i in range(4):
        beg=i*18; f0=[146.83,164.81,123.47,146.83][i]
        env=np.clip((a-beg)/2.7,0,1)*np.clip((beg+20-a)/3.5,0,1)
        score+=env*(.008*np.sin(2*np.pi*f0*a)+.006*np.sin(2*np.pi*1.5*f0*a+.3))
    for n,at in enumerate([.12,4.46,10.4,20.1,28.9,36.1,46.6,57.3,68.0,69.5]):
        delta=a-at;env=np.where((delta>=0)&(delta<1.8),np.exp(-6*np.abs(delta))*np.clip(delta/.012,0,1),0)
        note=[587.33,440.,493.88][n%3];score+=env*(.047*np.sin(2*np.pi*note*delta)+.012*np.sin(2*np.pi*note*2*delta))
    fade=np.clip(a/.3,0,1)*np.clip((TOTAL-a)/1.3,0,1)
    audio[:,0]+=score*fade;audio[:,1]+=np.roll(score,90)*fade
    with wave.open(str(HERE/'mix.wav'),'wb') as w:
        w.setparams((2,2,sr,0,'NONE','not compressed'));w.writeframes((np.clip(audio,-.975,.975)*32767).astype('<i2').tobytes())
def vtt_stamp(seconds):
    ms=round(seconds*1000);return f'{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02}.{ms%1000:03}'
def captions():
    cues=['WEBVTT','']
    for i,row in enumerate(tts):
        parts=[s+'.' for s in row['text'].split('. ')];parts[-1]=parts[-1].rstrip('.')+'.'
        if len(parts)>1:
            with wave.open(str(args.audio/(row['key']+'.wav'))) as w:
                sr=w.getframerate();src=np.frombuffer(w.readframes(w.getnframes()),dtype='<i2').astype(np.float32)
            band=src[:len(src)//220*220].reshape(-1,220);rms=np.sqrt((band*band).mean(axis=1));quiet=rms<135
            low=len(parts[0])/sum(map(len,parts));expected=low*row['voice_duration'];runs=[]
            for m in re.finditer('1{9,}',''.join('1' if b else '0' for b in quiet)):
                mid=(m.start()+m.end())*.5*220/sr
                if row['voice_duration']*.22<mid<row['voice_duration']*.82:runs.append(mid)
            split=min(runs,key=lambda t:abs(expected-t)) if runs else expected
            times=[0.,split,row['voice_duration']]
        else:times=[0.,row['voice_duration']]
        for n,line in enumerate(parts):
            start=START[i]+.44+times[n];end=START[i]+.44+times[n+1]-.02
            cues.extend([vtt_stamp(start)+' --> '+vtt_stamp(end),line.strip(),''])
    (OUT/'demo.ko.vtt').write_text('\n'.join(cues)+'\n',encoding='utf-8')
def render():
    poster=titlecard(2.0,poster=True);footer(poster,0,0);poster.save(OUT/'poster.webp','WEBP',quality=92,method=5)
    make_audio();captions()
    sample=Image.new('RGB',(960,720))
    for n,(i,t) in enumerate([(0,2),(0,8),(1,4),(2,6),(3,5.5),(4,8.5),(5,6),(6,7),(7,3)]):
        shot=frame(i,t);sample.paste(shot.resize((320,180),Image.Resampling.LANCZOS),((n%3)*320,(n//3)*240))
        shot.save(HERE/f'frame-{i}-{int(t)}.jpg',quality=91)
    sample.save(HERE/'contact-sheet.jpg',quality=90)
    if args.stills:return
    tmp=HERE/'master-working.mp4'
    encoder = shutil.which(os.environ.get("AX_FILM_FFMPEG", "ffmpeg"))
    if not encoder:
        raise SystemExit("FFmpeg with H.264/AAC is required. Add ffmpeg to PATH or set AX_FILM_FFMPEG.")
    cmd=[encoder,'-hide_banner','-loglevel','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s','1280x720','-r',str(FPS),'-i','pipe:0','-i',str(HERE/'mix.wav'),'-c:v','libx264','-preset','veryfast','-crf','19','-maxrate','1800k','-bufsize','4000k','-pix_fmt','yuv420p','-g','50','-c:a','aac','-b:a','112k','-movflags','+faststart','-metadata','title=AX Office | Korean product walkthrough','-metadata:s:a:0','language=kor','-threads','4',str(tmp)]
    proc=subprocess.Popen(cmd,stdin=subprocess.PIPE)
    with proc.stdin:
        for n in range(round(TOTAL*FPS)):
            t=n/FPS;i=min(7,bisect.bisect_right(START,t+1e-7)-1)
            data=frame(i,t-START[i]);proc.stdin.write(data.tobytes())
            if n%250==0:print('Frame',n,flush=True)
    if proc.wait()!=0:raise RuntimeError('H.264/AAC encoding failed')
    shutil.copyfile(tmp,OUT/'ax-office-demo.mp4')
    print('Released',TOTAL,(OUT/'ax-office-demo.mp4').stat().st_size)
if __name__=='__main__':render()
