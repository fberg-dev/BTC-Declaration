"""Read transaction tables independently of producer and column position."""
import re,unicodedata,hashlib
from datetime import datetime
from decimal import Decimal,ROUND_HALF_UP
from io import BytesIO
from zipfile import ZipFile
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from ledger import SAT,TZ
from preset import ImportIssue

fields={
'date':('Datum','datum|tid|date|datetime|timestamp|transaktionsdatum|datumtid'),
'type':('Händelse','typ|type|handelse|transactiontype|transaktionstyp|action'),
'qty':('Antal BTC','btc|antalbtc|beloppbtc|amountbtc|btcamount|quantity|antal|amount'),
'buy':('In BTC','koptmottagetbtc|inkoptbtc|kopbtc|koptbtc|inbtc|btcin|receivedbtc|inamount'),
'sell':('Ut BTC','saltskickatbtc|saltbtc|saljbtc|avyttratbtc|utbtc|btcut|sentbtc|outamount'),
'fee':('Avgift BTC','natverksavgiftbtc|avgiftbtc|btcfee|feebtc|btcavgift'),
'cost':('Köpesumma SEK','kopbeloppsekinklavg|kopbeloppsekinklavgift|kopbeloppsekinklavgifter|kopsek|kostnadsek|costsek|inkopsprissek'),
'price':('Försäljning SEK','forsaljningsprissek|bruttosek|saljsek|proceedssek'),
'value':('Värde SEK','sek|vardesek|amountsek|beloppsek|totalsek|summasek'),
'charge':('Avgift SEK','avgiftsek|feesek|natverksavgiftsek'),
'asset':('Valuta','valuta|asset|currency|coin|tillgang'),
'id':('Transaktions-ID','txid|hash|transactionid|transaktionsid')}
def norm(v):
    return re.sub('[^a-z0-9]','',unicodedata.normalize('NFKD',str(v).lower()))
def guess(row):
    return {k:str(i) for i,x in enumerate(row) for k,(_,a) in fields.items() if norm(x) in a.replace(' ','').split('|') or (k=='cost' and norm(x).startswith('kopbeloppsek'))}
def table(raw,form):
    with ZipFile(BytesIO(raw)) as z:
        if sum(x.file_size for x in z.infolist())>30000000:raise ImportIssue('För stor fil.')
    with BytesIO(raw) as stream:
        w=load_workbook(stream,data_only=True,read_only=True,keep_links=False)
        try:
            sheets=w.sheetnames
            def rank(r):
                m=guess(r)
                return len(m)+5*('date' in m)+4*bool({'qty','buy','sell'}&m.keys())
            choices=[]
            for sheet in w:
                if form.get('sheet') and sheet.title!=form['sheet']:continue
                for i,r in enumerate(sheet.iter_rows(max_row=40,max_col=80,values_only=True),1):
                    choices.append((rank(r)+int(norm(sheet.title)=='btc'),sheet.title,i))
            _,name,h=max(choices,key=lambda x:x[0])
            h=int(form.get('header') or (form.get('previous_header') if form.get('action') in ('preview','apply') else None) or h)
            if not 1<=h<=500:raise ImportIssue('Välj rubrikrad 1–500.')
            sheet=w[name]
            if (sheet.max_row or 0)>50000 or (sheet.max_column or 0)>250:raise ImportIssue('För stort kalkylblad.')
            it=sheet.iter_rows(min_row=h,values_only=True)
            head=next(it)
            rows=list(it)
            cols=[(str(i),get_column_letter(i+1)+' · '+str(x or '—')[:45]) for i,x in enumerate(head)]
            mapping={k:form.get(k,'') for k in fields} if form.get('action') in ('preview','apply') else guess(head)
            return dict(sheet=name,sheets=sheets,header=h,cols=cols,m=mapping,fields=fields,rows=rows)
        finally:w.close()

def parse(ctx):
    m=ctx['m']
    assigned=[v for v in m.values() if v!='']
    if len(set(assigned))!=len(assigned):raise ImportIssue('Välj varje kolumn högst en gång.')
    if not m.get('date') or not any(m.get(k) for k in ['qty','buy','sell']):raise ImportIssue('Välj datum och antal BTC eller in/ut.')
    if re.search(r'\b(sol|eth|ltc|doge)\b',ctx['sheet'],re.I):raise ImportIssue('Välj ett BTC-blad. Andra valutor ska hållas separat.')
    out=[];warnings=[];seen={}
    for i,r in enumerate(ctx['rows'],ctx['header']+1):
        def read(k):return r[int(m[k])] if m.get(k) else None
        def num(k,scale):
            s=str(read(k) or 0).replace(' ','').replace('\xa0','').replace(',','.')
            x=Decimal(s)*scale
            if not x.is_finite() or abs(x)>21000000*SAT:raise ValueError()
            n=int(x.to_integral_value(rounding=ROUND_HALF_UP))
            if abs(x-n)>Decimal('0.000001'):warnings.append(f'Rad {i}: {read(k)} avrundas till {n/scale:.8f}.')
            return n
        try:
            if read('asset') and norm(read('asset')) not in ('btc','bitcoin','xbt'):continue
            if not read('date') and not read('type') and not any(read(k) for k in ('qty','buy','sell','fee')):continue
            date=str(read('date')).strip()
            if re.fullmatch(r'\d{4}-\d{2}',date):
                warnings.append('Månadsdatum visas utan påhittad dag. Rader i samma månad följer filens ordning när dag saknas.')
            else:
                try:d=datetime.fromisoformat(date)
                except ValueError:d=datetime.strptime(date,'%d/%m/%Y')
                if d.tzinfo:d=d.astimezone(TZ).replace(tzinfo=None)
                date=d.isoformat(timespec='seconds')
            if not 2009<=int(date[:4])<2100 or not 1<=int(date[5:7])<=12:raise ValueError()
            b,s,q,f=[num(k,SAT) for k in ('buy','sell','qty','fee')]
            if sum(bool(x) for x in (b,s,q))>1:raise ValueError()
            q=q or abs(b) or -abs(s)
            f=abs(f)
            if not q and not f:raise ValueError()
            typ=norm(read('type') or '')
            a=abs(num('charge',100))
            v=abs(num('value',100))
            if typ in ('kop','buy','purchase','startsaldo'):
                k='Startsaldo' if typ=='startsaldo' else 'Köp'
                v=abs(num('cost',100)) or v
                if f or not v or q<=0:raise ValueError()
            elif typ in ('salj','sell','betalning','betalningsalj','forsaljning','payment','sale'):
                q=-abs(q);v=abs(num('price',100)) or v
                k='Betalning/sälj'
                if not q or not v or a>v:raise ValueError()
                if f and not a:warnings.append('Avgift utan separat SEK-värde räknas ihop med avyttrad BTC enligt filen.')
            elif typ=='justering' and f and not q and not a:
                k='Justering'
                warnings.append('Justering minskar innehav och omkostnad utan resultat. Kontrollera underlaget före deklaration.')
            elif typ in ('egenflytt','transfer','overforing') and (not f or a):k='Egen flytt'
            else:
                k=''
                warnings.append('Okända typer markeras för granskning och stoppar K4-beräkningen.')
            ident=str(read('id') or '').strip().lower()
            fingerprint=str((date,q,f,k,v,a))
            seen[fingerprint]=seen.get(fingerprint,0)+1
            key=ident if re.fullmatch('[a-f0-9]{64}',ident) else 'xlsx-'+hashlib.sha256((fingerprint+str(seen[fingerprint])).encode()).hexdigest()[:32]
            out.append([key,date,q,f,k,v,a])
        except Exception as e:raise ImportIssue(f'Rad {i}: kontrollera datum, BTC, SEK och kolumnval. Formler behöver sparade resultat.') from e
    if not out:raise ImportIssue('Inga BTC-poster hittades.')
    if len(set(x[0] for x in out))!=len(out):raise ImportIssue('Dubbla transaktions-ID i bladet.')
    return out,list(dict.fromkeys(warnings))
