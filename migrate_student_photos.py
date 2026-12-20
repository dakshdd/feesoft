"""Copy legacy School-local student photos into shared Mongo storage.

Dry run by default. Use --apply only with the intended live database and backup.
Does not rewrite student records, delete local photos or overwrite Mongo blobs.
"""
import argparse
from pathlib import Path
from io import BytesIO
from datetime import datetime,timezone

def image_bytes(path):
    from PIL import Image,ImageOps
    if path.stat().st_size>5*1024*1024:raise ValueError('File too large')
    with Image.open(path) as image:
        if image.format not in ('JPEG','PNG','WEBP','GIF') or image.width*image.height>20000000:
            raise ValueError('Invalid image')
        image=ImageOps.exif_transpose(image).convert('RGB')
        image.thumbnail((480,480))
        out=BytesIO();image.save(out,format='JPEG',quality=75,optimize=True)
        return out.getvalue()

def migrate(db,school,apply=False):
    from student_photo_store import _legacy_path
    from bson.binary import Binary
    configs=list(db.academic_sessions.find({'school_id':school,'status':'Active'}).limit(2))
    if len(configs)!=1:raise ValueError('Exactly one active school session required.')
    session=configs[0]['session_name']
    photos=db.students_photos
    totals=dict(eligible=0,existing=0,missing=0,ambiguous=0,invalid=0,migrated=0)
    for student in db.student_sessions.find({'school_id':school,'academic_session':session,'status':'Active','photo':{'$nin':['',None]}}):
        adm=student.get('adm_code')
        if not isinstance(adm,str) or not adm or not student.get('photo'):continue
        # Existing collection uses globally unique admissions. Do not guess
        # which school owns a shared or duplicate code.
        if db.student_sessions.find_one({'adm_code':adm,'school_id':{'$ne':school}},{'_id':1}) or db.student_sessions.count_documents({'school_id':school,'academic_session':session,'adm_code':adm,'status':'Active'})!=1:
            totals['ambiguous']+=1;continue
        if photos.find_one({'_id':adm},{'_id':1}):
            totals['existing']+=1;continue
        path=_legacy_path(student)
        if path is None:totals['missing']+=1;continue
        try:data=image_bytes(path)
        except (OSError,ValueError):totals['invalid']+=1;continue
        totals['eligible']+=1
        if apply:
            result=photos.update_one({'_id':adm},{'$setOnInsert':{'adm_code':adm,'photo':Binary(data),'content_type':'image/jpeg','updated_at':datetime.now(timezone.utc),'migration_source':'legacy_school_upload'}},upsert=True)
            totals['migrated']+=int(result.upserted_id is not None)
    return totals

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--school-id',required=True)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    import os
    # No implicit localhost/other DB fallback for a migration.
    from pymongo import MongoClient
    uri=os.environ.get('MONGO_URI')
    if not uri:parser.error('Set MONGO_URI for the intended school database first.')
    database=os.environ.get('SCHOOL_DB','school_db')
    client=MongoClient(uri,serverSelectionTimeoutMS=5000)
    client.admin.command('ping')
    print('Mode:', 'APPLY' if args.apply else 'DRY RUN', '| DB:',database,'| School:',args.school_id)
    print(migrate(client[database],args.school_id,args.apply))
