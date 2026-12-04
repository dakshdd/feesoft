import os, re, requests

def phone_number(value):
    n=re.sub(r'[^0-9]','',str(value or ''))
    if len(n)==10: n='91'+n
    return n if re.fullmatch(r'91[6-9][0-9]{9}',n) else ''

def configured():
    return all(os.getenv(k) for k in ('WHATSAPP_ACCESS_TOKEN','WHATSAPP_PHONE_NUMBER_ID','WHATSAPP_API_VERSION','WHATSAPP_REMINDER_TEMPLATE'))

def send_template(r,month):
    params=[r['name'],str(r['cls'])+'-'+str(r['sec']),month,f"{r['current']:.2f}",f"{r['previous']:.2f}",f"{r['total']:.2f}"]
    payload={'messaging_product':'whatsapp','to':r['phone'],'type':'template','template':{'name':os.environ['WHATSAPP_REMINDER_TEMPLATE'],'language':{'code':os.getenv('WHATSAPP_TEMPLATE_LANGUAGE','en_US')},'components':[{'type':'body','parameters':[{'type':'text','text':x} for x in params]}]}}
    try:
        res=requests.post('https://graph.facebook.com/'+os.environ['WHATSAPP_API_VERSION']+'/'+os.environ['WHATSAPP_PHONE_NUMBER_ID']+'/messages',headers={'Authorization':'Bearer '+os.environ['WHATSAPP_ACCESS_TOKEN']},json=payload,timeout=15)
        data=res.json(); return bool(res.ok and data.get('messages')), str(data.get('messages') or data.get('error',{}).get('code','Unknown'))[:300]
    except (requests.RequestException,ValueError): return False,'Network or response error; verify provider before retry'
