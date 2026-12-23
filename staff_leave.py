"""School/session-scoped staff leave entitlement and payroll allocation.

Attendance is the source of truth; balances are derived, not incremented.
All CL/SL/LWP entries represent whole days. HD retains the existing attendance
half-day semantics. Old L entries remain paid legacy leave, outside new quotas.
"""
from datetime import date, datetime, timezone
import re

STAFF_STATUSES = {'P':'Present','A':'Absent','L':'Leave (Legacy / Paid)',
                  'HD':'Half Day','H':'Holiday','CL':'Casual Leave (CL)',
                  'SL':'Sick Leave (SL)','LWP':'Leave Without Pay (LWP)'}
LEAVE_CODES = ('CL','SL','LWP')
DEFAULT_CL = 12
DEFAULT_SL = 12
DEFAULT_EXCESS = 'unpaid'
ABSENT_OR_LEAVE = ('A','L','CL','SL','LWP')


def session_name_for_day(day):
    d=date.fromisoformat(day) if isinstance(day,str) else day
    y=d.year if d.month>=4 else d.year-1
    return f'{y}-{y+1}'


def bounds(year):
    match=re.fullmatch(r'(\d{4})-(\d{4})',str(year))
    if not match or int(match[2])!=int(match[1])+1:
        raise ValueError('Invalid academic session.')
    return f'{match[1]}-04-01',f'{match[2]}-03-31'


def key(scope):
    return {f:scope[f] for f in ('school_id','academic_session')}


def identity(scope,staff=None):
    k=key(scope)
    vals=(k['school_id'],k['academic_session'])
    if staff is not None: vals+= (str(staff),)
    return ':'.join(vals)


def quota(value,label='Leave entitlement'):
    s=str(value if value is not None else '').strip()
    if not re.fullmatch(r'\d{1,3}',s) or not 0<=int(s)<=366:
        raise ValueError(f'{label} must be a whole number from 0 to 366 days.')
    return int(s)


def policy(db,scope):
    sc=key(scope)
    r=db.staff_leave_settings.find_one({'_id':identity(sc),**sc}) or {}
    cl=quota(r.get('cl_days',DEFAULT_CL),'CL')
    sl=quota(r.get('sl_days',DEFAULT_SL),'SL')
    excess=r.get('excess_rule',DEFAULT_EXCESS)
    if excess not in ('unpaid','block'):
        raise ValueError('Invalid leave policy. Review Staff Leave Balance.')
    return {'cl_days':cl,'sl_days':sl,'excess_rule':excess}


def entitlement(db,scope,staff_id,settings=None,overrides=None):
    sc=key(scope)
    settings=settings if settings is not None else policy(db,sc)
    r=(overrides.get(str(staff_id)) if overrides is not None else
       db.staff_leave_entitlements.find_one({'_id':identity(sc,staff_id),**sc,'staff_id':str(staff_id)}))
    if r is None:
        return {'cl_days':settings['cl_days'],'sl_days':settings['sl_days'],'source':'Default'}
    return {'cl_days':quota(r['cl_days'],'CL'),'sl_days':quota(r['sl_days'],'SL'),'source':'Individual'}


def leave_records(db,scope,staff_id=None,through=None):
    sc=key(scope)
    start,end=bounds(sc['academic_session'])
    if through is not None: end=min(end,through)
    if end<start: return []
    q={'school_id':sc['school_id'],'date':{'$gte':start,'$lte':end},
       'status':{'$in':list(LEAVE_CODES)}}
    if staff_id is not None:q['staff_id']=str(staff_id)
    return list(db.staff_attendance.find(q,{'staff_id':1,'date':1,'status':1}))


def breakdown(records,ent,first,last):
    """Chronological allocation; first paid quota days, then excess unpaid.
    Summaries include the consumed balance through last, and usage in first..last.
    """
    if first>last:raise ValueError('Invalid leave report dates.')
    # Existing attendance unique key is school/date/staff. Guard duplicates
    # and conflicting dates instead of double charging an employee.
    daily={}
    for r in records:
        d=str(r.get('date',''))
        code=r.get('status')
        if code not in LEAVE_CODES or not d or d>last:continue
        if d in daily and daily[d]!=code:
            raise ValueError('Conflicting staff leave entries. Review Staff Attendance.')
        daily[d]=code
    ans={}
    for code,field in (('CL','cl'),('SL','sl')):
        limit=quota(ent[field+'_days'],code)
        before=sum(1 for d,c in daily.items() if c==code and d<first)
        taken=sum(1 for d,c in daily.items() if c==code and first<=d<=last)
        paid=min(taken,max(0,limit-before))
        total=before+taken
        ans.update({
            field+'_entitlement':limit,field+'_before':before,field+'_taken':taken,
            field+'_paid':paid,field+'_excess':taken-paid,
            field+'_annual_taken':total,field+'_annual_paid':min(total,limit),
            field+'_annual_excess':max(0,total-limit),field+'_remaining':max(0,limit-total)
        })
    ans['lwp']=sum(1 for d,c in daily.items() if c=='LWP' and first<=d<=last)
    ans['annual_lwp']=sum(1 for c in daily.values() if c=='LWP')
    ans['unpaid_leave_days']=ans['lwp']+ans['cl_excess']+ans['sl_excess']
    ans['annual_unpaid_leave_days']=ans['annual_lwp']+ans['cl_annual_excess']+ans['sl_annual_excess']
    return ans


def payroll_leave(db,scope,staff_id,first,last):
    ent=entitlement(db,scope,staff_id)
    return breakdown(leave_records(db,scope,staff_id,through=last),ent,first,last)


def quota_changes_snapshot(snapshot,cl,sl):
    """Changing an entitlement must not reclassify frozen generated salary."""
    if not isinstance(snapshot,dict):return False
    for field,new in (('cl',cl),('sl',sl)):
        if field+'_taken' not in snapshot: continue
        hypothetical=min(snapshot[field+'_taken'],max(0,new-snapshot[field+'_before']))
        if hypothetical!=snapshot[field+'_paid']:return True
    return False


def assert_quota_change_safe(db,scope,cl,sl,staff_id=None,skip_staff=()):
    scoped=key(scope)
    query={**scoped,'leave_snapshot':{'$exists':True}}
    if staff_id is not None:query['staff_id']=str(staff_id)
    skip=set(skip_staff)
    for r in db.payroll_monthly.find(query,{'staff_id':1,'month':1,'leave_snapshot':1}):
        if r.get('staff_id') in skip:continue
        if quota_changes_snapshot(r.get('leave_snapshot'),cl,sl):
            raise ValueError('This entitlement change would alter paid/unpaid leave in an already generated salary. Existing salary is locked. Review payroll before changing the entitlement.')


def validate_attendance_leave_changes(db,school,day,entries):
    """Preflight before writes; changes only to the new leave codes are guarded."""
    sc={'school_id':school,'academic_session':session_name_for_day(day)}
    previous={str(r['staff_id']):r.get('status','') for r in
              db.staff_attendance.find({'school_id':school,'date':day,'staff_id':{'$in':list(entries)}},
                                       {'staff_id':1,'status':1})}
    changes=[(sid,previous.get(sid,''),v) for sid,v in entries.items()
             if previous.get(sid,'')!=v and (previous.get(sid) in LEAVE_CODES or v in LEAVE_CODES)]
    if not changes:return
    settings=policy(db,sc)
    start,end=bounds(sc['academic_session'])
    for sid,old,new in changes:
        # CL/SL can affect later salary months; LWP only affects the month itself.
        affected_month={'$gte':day[:7]} if old in ('CL','SL') or new in ('CL','SL') else day[:7]
        if db.payroll_monthly.find_one({**sc,'staff_id':sid,'month':affected_month},{'_id':1}):
            raise ValueError('Leave cannot be changed for an employee whose affected salary month is already generated.')
        if new in ('CL','SL') and settings['excess_rule']=='block':
            ent=entitlement(db,sc,sid,settings)
            records=[r for r in leave_records(db,sc,sid) if r.get('date')!=day]
            used=sum(1 for r in records if r.get('status')==new)
            if used>=ent[new.lower()+'_days']:
                raise ValueError(f'Insufficient {new} balance. Mark Leave Without Pay or update entitlement.')


def save_defaults(db,scope,cl,sl,excess,user):
    sc=key(scope)
    cl,sl=quota(cl,'CL'),quota(sl,'SL')
    if excess not in ('unpaid','block'):raise ValueError('Select a valid excess leave rule.')
    overrides={r['staff_id'] for r in db.staff_leave_entitlements.find(sc,{'staff_id':1})}
    assert_quota_change_safe(db,sc,cl,sl,skip_staff=overrides)
    db.staff_leave_settings.update_one({'_id':identity(sc),**sc},{'$set':{**sc,'cl_days':cl,
        'sl_days':sl,'excess_rule':excess,'updated_by':user,'updated_at':datetime.now(timezone.utc)}},upsert=True)


def save_entitlement(db,scope,staff,cl,sl,user):
    sc=key(scope)
    cl,sl=quota(cl,'CL'),quota(sl,'SL')
    assert_quota_change_safe(db,sc,cl,sl,staff_id=staff)
    db.staff_leave_entitlements.update_one({'_id':identity(sc,staff),**sc,'staff_id':str(staff)},
        {'$set':{**sc,'staff_id':str(staff),'cl_days':cl,'sl_days':sl,'updated_by':user,
                 'updated_at':datetime.now(timezone.utc)}},upsert=True)


def reset_entitlement(db,scope,staff):
    sc=key(scope)
    p=policy(db,sc)
    assert_quota_change_safe(db,sc,p['cl_days'],p['sl_days'],staff_id=staff)
    db.staff_leave_entitlements.delete_one({'_id':identity(sc,staff),**sc,'staff_id':str(staff)})
