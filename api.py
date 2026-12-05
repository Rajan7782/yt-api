import os, uuid, tempfile, threading, time, re, secrets, shutil, subprocess, json
from fastapi.responses import FileResponse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse
import requests
import yt_dlp
from fastapi import FastAPI, HTTPException, Depends, Header
from pydantic import BaseModel
from typing import Literal

app = FastAPI(title='Goldynx Media API')
KEY=os.environ['API_KEY']
TOKEN=os.getenv('BOT_TOKEN','')
if not KEY: raise RuntimeError('API_KEY must not be empty')
STORE=Path(tempfile.mkdtemp(prefix='goldynx-'))
TTL=3600
LIMIT=49_000_000
pool=ThreadPoolExecutor(max_workers=int(os.getenv('WORKERS','2')))
lock=threading.Lock()
jobs={}
class Job(BaseModel):
    url:str
    chat_id:int | None = None
    mode:Literal['video','image']='video'
    format_id:str | None = None
    quality:Literal['best','144','240','360','480','720','1080','1440','2160','mp3']='best'

def auth(x_api_key:str=Header(default='')):
    if not secrets.compare_digest(x_api_key,KEY): raise HTTPException(401,'Invalid API key')

def update(jid,**kw):
    with lock: jobs[jid].update(kw)

class Body:
    def __init__(self,path,job,jid):
        self.path=path; self.jid=jid; self.size=path.stat().st_size
        self.boundary=uuid.uuid4().hex
        field='audio' if job.quality=='mp3' else ('video' if path.suffix=='.mp4' else 'document')
        fields={'chat_id':job.chat_id,'caption':f'Download ID: {jid}\nCreator: @Goldynx','reply_markup':'{"inline_keyboard":[[{"text":"Creator: @Goldynx","url":"https://t.me/Goldynx"}]]}'}
        self.prefix=(''.join(f'--{self.boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k,v in fields.items())+f'--{self.boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="media{path.suffix}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
        self.suffix=f'\r\n--{self.boundary}--\r\n'.encode()
    def __len__(self): return len(self.prefix)+self.size+len(self.suffix)
    def __iter__(self):
        yield self.prefix
        sent=0
        with self.path.open('rb') as f:
            while chunk:=f.read(65536):
                yield chunk; sent+=len(chunk)
                update(self.jid,upload_percent=min(99,int(sent*100/self.size)))
        yield self.suffix

def deliver(jid,job,path):
    body=Body(path,job,jid)
    method='sendAudio' if job.quality=='mp3' else ('sendVideo' if path.suffix=='.mp4' else 'sendDocument')
    r=requests.post(f'https://api.telegram.org/bot{TOKEN}/{method}',data=body,headers={'Content-Type':f'multipart/form-data; boundary={body.boundary}','Content-Length':str(len(body))},timeout=(30,300),allow_redirects=False)
    if not r.ok or not r.json().get('ok'): raise RuntimeError('Telegram upload failed')
    return r.json()['result']['message_id']

def run(jid,job):
    try:
        with tempfile.TemporaryDirectory() as folder:
            def hook(d):
                n=d.get('downloaded_bytes',0); total=d.get('total_bytes') or d.get('total_bytes_estimate')
                if n>LIMIT: raise RuntimeError('File too large')
                if d['status']=='downloading': update(jid,status='downloading',download_percent=min(99,int(n*100/total)) if total else None)
            if job.mode=='image':
                update(jid,status='downloading')
                subprocess.run(['gallery-dl','--ignore-config','-D',folder,job.url],check=True,timeout=300,capture_output=True)
                files=[p for p in Path(folder).rglob('*') if p.is_file()]
                if not files or sum(p.stat().st_size for p in files)>LIMIT: raise RuntimeError('Gallery too large or empty')
                archive=shutil.make_archive(str(STORE/jid),'zip',folder)
                if Path(archive).stat().st_size>LIMIT: raise RuntimeError('Gallery too large')
                update(jid,status='completed',download_percent=100,files=[f'/jobs/{jid}/file'],size=Path(archive).stat().st_size)
                return
            q=job.quality
            fmt='ba/b' if q=='mp3' else ('b[ext=mp4]/b' if q=='best' else f'bv[height<={q}][ext=mp4][vcodec^=avc1]+ba[ext=m4a]/b[height<={q}][ext=mp4]')
            if job.format_id: fmt=job.format_id
            opts={'format':fmt,'outtmpl':folder+'/media.%(ext)s','noplaylist':True,'max_filesize':LIMIT,'socket_timeout':30,'retries':3,'fragment_retries':3,'progress_hooks':[hook],'quiet':True,'merge_output_format':'mp4','postprocessors':[{'key':'FFmpegExtractAudio','preferredcodec':'mp3'}] if q=='mp3' else [],'js_runtimes':{'node':{}}}
            update(jid,status='downloading')
            with yt_dlp.YoutubeDL(opts) as ydl: info=ydl.extract_info(job.url,download=True)
            files=[p for p in Path(folder).iterdir() if p.suffix in ('.mp4','.mp3','.webm','.mkv') and p.is_file()]
            if len(files)!=1 or files[0].stat().st_size>LIMIT: raise RuntimeError('No usable file or file exceeds limit')
            path=files[0]; update(jid,status='uploading',download_percent=100,title=info.get('title'),duration=info.get('duration'),thumbnail=info.get('thumbnail'),size=path.stat().st_size,height=info.get('height'))
            if job.chat_id is None:
                target=STORE/(jid+path.suffix)
                shutil.copyfile(path,target)
                update(jid,status='completed',upload_percent=None,files=[f'/jobs/{jid}/file'])
            else:
                mid=deliver(jid,job,path)
                update(jid,status='completed',upload_percent=100,message_id=mid)
    except Exception:
        update(jid,status='failed',error='Download or upload failed; check source availability and file size.')
    finally: update(jid,finished=time.time())

@app.get('/health')
def health(): return {'ok':True}
@app.post('/jobs',dependencies=[Depends(auth)],status_code=202)
def create(job:Job):
    validate_url(job.url)
    if job.chat_id is not None and not TOKEN: raise HTTPException(400,'BOT_TOKEN not configured')
    if job.mode=='image' and (job.chat_id is not None or job.quality=='mp3' or job.format_id): raise HTTPException(400,'Gallery supports file delivery only')
    if job.format_id and (job.quality=='mp3' or not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}(?:\+[A-Za-z0-9_.-]{1,80})?',job.format_id)): raise HTTPException(400,'Invalid format ID')
    with lock:
        for k in list(jobs):
            if jobs[k].get('finished',time.time())<time.time()-TTL:
                for f in STORE.glob(k+'.*'): f.unlink(missing_ok=True)
                del jobs[k]
        if sum(v['status'] not in ('completed','failed') for v in jobs.values())>=50: raise HTTPException(429,'Queue full')
        jid=uuid.uuid4().hex; jobs[jid]={'id':jid,'status':'queued','download_percent':0,'upload_percent':0}
    pool.submit(run,jid,job)
    return {'id':jid,'status':'queued'}
@app.get('/jobs/{jid}',dependencies=[Depends(auth)])
def status(jid:str):
    with lock:
        if jid not in jobs: raise HTTPException(404,'Job not found')
        return dict(jobs[jid])


def validate_url(url):
    try:
        u=urlparse(url)
        port=u.port
    except ValueError: raise HTTPException(400,'Invalid URL')
    if u.scheme!='https' or u.hostname not in {'youtube.com','www.youtube.com','m.youtube.com','youtu.be','www.instagram.com','instagram.com','www.tiktok.com','tiktok.com','vm.tiktok.com','vt.tiktok.com','twitter.com','www.twitter.com','x.com','www.x.com','bsky.app','www.bsky.app','youtube-nocookie.com','www.youtube-nocookie.com'} or u.username or u.password or port not in (None,443): raise HTTPException(400,'Unsupported URL')

class Inspect(BaseModel):
    url:str

@app.post('/formats',dependencies=[Depends(auth)])
def formats(body:Inspect):
    validate_url(body.url)
    try:
        with yt_dlp.YoutubeDL({'quiet':True,'noplaylist':True,'socket_timeout':20,'js_runtimes':{'node':{}}}) as ydl:
            i=ydl.extract_info(body.url,download=False)
        return {'title':i.get('title'),'duration':i.get('duration'),'thumbnail':i.get('thumbnail'),'formats':[{k:f.get(k) for k in ('format_id','ext','height','width','filesize','filesize_approx','vcodec','acodec')} for f in i.get('formats',[])]}
    except Exception: raise HTTPException(502,'Metadata extraction failed')

@app.get('/jobs/{jid}/file',dependencies=[Depends(auth)])
def file(jid:str):
    if not re.fullmatch('[a-f0-9]{32}',jid): raise HTTPException(404,'Not found')
    with lock:
        j=jobs.get(jid)
        if not j or j['status']!='completed' or not j.get('files') or time.time()-j.get('finished',time.time())>TTL: raise HTTPException(404,'File unavailable')
        paths=list(STORE.glob(jid+'.*'))
    if not paths: raise HTTPException(404,'File unavailable')
    return FileResponse(paths[0],filename=paths[0].name)

def cleanup_loop():
    while True:
        time.sleep(60)
        with lock:
            for k in list(jobs):
                if jobs[k].get('finished',time.time())<time.time()-TTL:
                    for f in STORE.glob(k+'.*'): f.unlink(missing_ok=True)
                    del jobs[k]
threading.Thread(target=cleanup_loop,daemon=True).start()
