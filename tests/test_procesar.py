import os, sys, json, base64, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
os.environ["MI_CELULAR"]="900000001"; os.environ.setdefault("GOOGLE_CREDENTIALS_JSON","{}")
os.environ["TELEGRAM_TOKEN"]=""
import email_watcher as ew, sheets
ew.TELEGRAM_TOKEN=None
ew.STATE_FILE=os.path.join(tempfile.mkdtemp(),"estado.json")
json.dump({"baseline_ms":1000,"ops":["111"]},open(ew.STATE_FILE,"w"))
def enc(s): return base64.urlsafe_b64encode(s.encode("latin-1")).decode()
yape=("<p>¡Acabas de yapear exitosamente!</p><p>Monto de yapeo*</p><td>S/</td><td>15.00</td>"
      "<td>Fecha y Hora de la operación</td><td>19 diciembre 2026 - 09:30 p. m.</td>"
      "<td>Nombre del Beneficiario</td><td>RAFAEL J.</td><td>Nº de operación</td><td>8903653</td>")
msgs={
 "a":(2000,"YAPE <notificaciones@yape.pe>",yape,"iso-8859-1"),
 "b":(3000,"BN <comunicaciones_BN@bn.com.pe>","<p>Promo navidad</p>","utf-8"),
 "c":(500,"YAPE <notificaciones@yape.pe>",yape.replace("8903653","1"),"iso-8859-1"),
}
class Req:
    def __init__(s,v): s.v=v
    def execute(s): return s.v
class Msgs:
    def list(s,userId,q,maxResults,pageToken=None): return Req({"messages":[{"id":k} for k in msgs]})
    def get(s,userId,id,format):
        t,fr,h,cs=msgs[id]
        return Req({"internalDate":str(t),"payload":{"mimeType":"text/html","headers":[{"name":"From","value":fr},{"name":"Content-Type","value":f"text/html; charset={cs}"}],"body":{"data":enc(h)}}})
class Svc:
    def users(s): return s
    def messages(s): return Msgs()
reg=[]
sheets.obtener_todos=lambda: []
sheets.registrar_movimiento=lambda *a,**k: reg.append(a) or (len(reg)+1, "abcd1234")
ew.procesar(Svc())
st=json.load(open(ew.STATE_FILE))
print("registrados:",reg); print("estado:",st)
assert len(reg)==1 and reg[0][5]==15.0 and "yape:8903653" in st["ops"] and st["baseline_ms"]==3000
ew.procesar(Svc()); assert len(reg)==1, "duplicó"
print("OK procesar: registra 1, ignora promo y viejo, avanza baseline, no duplica")
