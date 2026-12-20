"""Read pending payment reservations before accepting School manual collection."""
from datetime import datetime, timedelta, timezone

def owner(record):
    return {k:record[k] for k in ('school_id','academic_session','adm_code')} | {'student_id':record['_id']}

def overlaps(old,new):
    # Unrecognised legacy allocation must be reconciled, not silently ignored.
    if not isinstance(old,dict) or not old or not isinstance(new,dict):return True
    for month,heads in old.items():
        if not isinstance(heads,dict) or not heads:return True
        for head,amount in heads.items():
            if type(amount) is not int or amount<0:return True
            if amount>0 and new.get(month,{}).get(head,0)>0:return True
    return False

def conflict(db,record,allocation):
    identity=owner(record)
    review=db.parent_payment_orders.find_one({**identity,'status':'needs_review'})
    if review:return 'An earlier Razorpay payment needs review. Use Security > Payment Reconciliation before collecting.'
    recent=datetime.now(timezone.utc)-timedelta(days=1)
    for order in db.parent_payment_orders.find({**identity,'$or':[{'status':'created'},{'status':'superseded','superseded_at':{'$gte':recent}}]}):
        if overlaps(order.get('allocation'),allocation):
            return 'Parent online checkout is open for these fees. Confirm the bank outcome in Payment Reconciliation first.'
    for order in db.direct_upi_requests.find({**identity,'status':{'$in':['quoted','pending','needs_review']}}):
        if overlaps(order.get('allocation'),allocation):
            return 'A Parent UPI reference exists for these fees. Verify or reconcile it before manual receipt entry.'
    return None
