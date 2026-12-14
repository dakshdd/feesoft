from flask import Blueprint, request, session, abort, render_template, send_file
from db import school_db as db
from fee_entry import scope, IST
from datetime import datetime
from bson import json_util
from io import BytesIO
import secrets, os, re
from pathlib import Path

backup_bp=Blueprint('backup_bp',__name__)
PAGES={'dashboard':'Dashboard','full':'Full Backup','session':'Session Backup','history':'Backup History','download':'Download Backup','restore':'Restore Backup','settings':'Backup Settings'}
LIMIT=64*1024*1024
@backup_bp.before_request
def guard():
    if not session.get('user') or session.get('role')!='admin': abort(403)
    # Whole database operations require an explicitly designated operator.
    if str(session.get('user'))!=os.getenv('SGN_BACKUP_ADMIN','') or not os.getenv('SGN_BACKUP_ADMIN'): abort(403)
    if request.method=='POST' and not secrets.compare_digest(session.get('backup_csrf','!'),request.form.get('csrf','')): abort(403)

def directory():
    p=Path(os.getenv('SGN_BACKUP_DIR',str(Path.home()/'.sgn_backups'))); p.mkdir(mode=0o700,parents=True,exist_ok=True); return p

def snapshot(k,partial=False):
    data={}
    for name in sorted(db.list_collection_names()):
        if name.startswith('system.') or name=='backup_history': continue
        q={'school_id':k['school_id'],'academic_session':k['academic_session']} if partial else {}
        data[name]=list(db[name].find(q))
    raw=json_util.dumps({'format':'SGN1','database':db.name,'school':k['school_id'],'session':k['academic_session'],'partial':partial,'collections':data}).encode()
    if len(raw)>LIMIT: raise ValueError('Backup exceeds 64 MB; use mongodump instead')
    return raw

def save(raw):
    name='SGN_'+datetime.now(IST).strftime('%Y%m%d_%H%M%S')+'_'+secrets.token_hex(5)+'.json'
    with os.fdopen(os.open(directory()/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as f: f.write(raw)
    return name

@backup_bp.route('/<page>',methods=['GET','POST'])
def view(page):
    if page not in PAGES: abort(404)
    k=scope(); token=session.setdefault('backup_csrf',secrets.token_urlsafe(32)); message=''; error=''
    if request.method=='POST':
        try:
            if page in ('full','session'):
                name=save(snapshot(k,page=='session')); message='Backup saved: '+name
            elif page=='restore':
                if os.getenv('SGN_ALLOW_RESTORE')!='YES' or request.form.get('confirm')!='RESTORE': raise ValueError('Restore requires maintenance mode and RESTORE confirmation')
                f=request.files.get('backup'); raw=f.stream.read(LIMIT+1) if f else b''
                if not raw or len(raw)>LIMIT: raise ValueError('Invalid backup size')
                obj=json_util.loads(raw)
                if not isinstance(obj,dict) or obj.get('format')!='SGN1' or obj.get('database')!=db.name or obj.get('school')!=k['school_id'] or obj.get('partial') is not False: raise ValueError('Only full backup for this school/database accepted')
                data=obj.get('collections'); allowed=set(db.list_collection_names())-{'backup_history'}
                if not isinstance(data,dict) or not data or any(n not in allowed or n.startswith('system.') or not isinstance(rows,list) or any(not isinstance(x,dict) or '_id' not in x for x in rows) for n,rows in data.items()): raise ValueError('Invalid collection data or missing target collection')
                # Merge only, transactional; no deletes and no partial application.
                from pymongo import ReplaceOne
                safety=save(snapshot(k)); message='Safety backup: '+safety
                with db.client.start_session() as mongo_session:
                    with mongo_session.start_transaction():
                        for n,rows in data.items():
                            if rows: db[n].bulk_write([ReplaceOne({'_id':x['_id']},x,upsert=True) for x in rows],session=mongo_session)
                message+=' | Restore merge completed'
            else: abort(405)
        except Exception as e: error=str(e) if isinstance(e,ValueError) else 'Operation failed. Check MongoDB permissions, replica set support and server logs.'
    files=sorted(directory().glob('SGN_*.json'),reverse=True)
    return render_template('backup_restore.html',page=page,title=PAGES[page],token=token,message=message,error=error,files=[(p.name,p.stat().st_size) for p in files],year=k['academic_session'])

@backup_bp.get('/file/<name>')
def download(name):
    if not re.fullmatch(r'SGN_\d{8}_\d{6}_[0-9a-f]{10}\.json',name): abort(404)
    p=directory()/name
    if not p.is_file() or p.is_symlink(): abort(404)
    return send_file(p,as_attachment=True,download_name=name,max_age=0)
