from flask import session, abort
from db import master_collection

def academic_scope():
    if not session.get('user') or session.get('role') not in ('admin','teacher','clerk'):
        abort(403)
    sid = session.get('school_id') or 'SCHOOL001'
    db = master_collection.database
    rows = list(db.academic_sessions.find({'school_id':sid,'status':'Active'}).limit(2))
    if len(rows)!=1 or not isinstance(rows[0].get('start_year'),int) or rows[0]['start_year']<2027 or rows[0].get('session_name')!=f"{rows[0]['start_year']}-{rows[0]['start_year']+1}":
        abort(409, description='Configure one active academic session in Management.')
    return {'school_id':sid,'academic_session':rows[0]['session_name']}

def roster_scope():
    return {**academic_scope(),'status':'Active'}
