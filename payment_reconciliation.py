"""Verified operator decisions for existing payment references; never debits/refunds funds."""
from datetime import datetime,timezone
import secrets

OPEN={
    'online':('created','superseded','needs_review'),
    'upi':('quoted','pending','needs_review'),
}

def receipt_active(t):
    return not t.get('is_cancelled') and str(t.get('status','')).lower() not in ('cancelled','canceled','void','reversed')

def matching_receipt(record,order,kind,receipt_no):
    reference=order.get('payment_id') if kind=='online' else order.get('utr')
    if not reference or not receipt_no:return None
    for t in record.get('fee_payments',[]):
        if t.get('receipt_no')!=receipt_no or not receipt_active(t):continue
        pd=t.get('payment_details') or {}
        if pd.get('payment_reference')==reference and t.get('paid',0)+t.get('late',0)==order.get('amount'):
            return t
    return None

def resolve(collection,record,order,kind,action,evidence,reason,actor,receipt_no=''):
    if kind not in OPEN or order.get('status') not in OPEN[kind]:
        raise ValueError('Payment request changed; reload.')
    if not isinstance(evidence,str) or not 3<=len(evidence.strip())<=200 or not isinstance(reason,str) or not 3<=len(reason.strip())<=500:
        raise ValueError('Enter a bank/gateway evidence reference and reconciliation reason.')
    now=datetime.now(timezone.utc)
    decision={'decision_id':secrets.token_hex(16),'outcome':action,'evidence':evidence.strip(),'reason':reason.strip(),'actor':actor,'at':now,'from_status':order.get('status')}
    changes={'reconciliation_outcome':action,'reconciled_at':now,'reconciled_by':actor,'reconciliation_reason':reason.strip()}
    if action=='retry_gateway':
        if kind!='online' or order.get('status')!='needs_review':raise ValueError('Retry is available only for online payments needing review.')
        # The Parent service must still fetch the gateway and verify the
        # captured order before attempting to post. This is not approval.
        changes.update(status='created',next_check_at=now,reconciliation_outcome='retry_requested')
    elif action=='receipt_recorded':
        t=matching_receipt(record,order,kind,receipt_no)
        if not t:raise ValueError('Receipt must be active and match the same bank/payment reference and exact gross amount.')
        changes.update(status='posted',receipt_no=t['receipt_no'])
        decision['receipt_no']=t['receipt_no']
    elif action in ('no_debit','refunded'):
        reference=order.get('payment_id') if kind=='online' else order.get('utr')
        token=('razorpay:' if kind=='online' else 'direct-upi:')+order['_id']
        existing=any(receipt_active(t) and (t.get('token')==token or (reference and (t.get('payment_details') or {}).get('payment_reference')==reference)) for t in record.get('fee_payments',[]))
        if existing:raise ValueError('An active matching receipt exists. Link it, or cancel it after bank refund verification before resolving.')
        if action=='no_debit' and kind=='online' and order.get('payment_id'):
            raise ValueError('A captured payment reference exists. Reconcile the actual receipt or verified refund instead.')
        # This records the operator’s bank reconciliation, not a payment,
        # cancellation, gateway refund or new receipt.
        changes.update(status='reconciled')
    else:raise ValueError('Invalid reconciliation decision.')
    query={'_id':order['_id'],'school_id':order['school_id'],'academic_session':order['academic_session'],'student_id':order['student_id'],'status':order['status']}
    result=collection.update_one(query,{'$set':changes,'$push':{'reconciliation_history':decision}})
    if not result.modified_count:raise ValueError('Request changed; reload and check bank settlement.')
    return changes
