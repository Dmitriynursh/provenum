"""Проверка собранной папки ядра: служба отвечает, местный шаг считается в закрытом процессе.

    uv run python scripts/pack/service_smoke.py <папка ядра>

Данные и секреты кладутся во временную папку, хранилище Windows не трогается.
"""

import json,subprocess,sys,os,threading,queue,time,pathlib,tempfile
sys.stdout.reconfigure(encoding="utf-8")  # встроенный Python не читает PYTHONUTF8: иначе вывод в кодовой странице Windows
core=pathlib.Path(sys.argv[1]); t=pathlib.Path(tempfile.mkdtemp())
env={k:v for k,v in os.environ.items() if k.upper() in("SYSTEMROOT","PATH","TEMP","TMP","USERPROFILE","LOCALAPPDATA","APPDATA","USERNAME")}
env.update(PROVENUM_APPDATA=str(t/"a"),PROVENUM_DOCUMENTS=str(t/"d"),PROVENUM_TEST_SECRETS=str(t/"s.json"))
t0=time.time(); p=subprocess.Popen([str(core/"python/python.exe"),"-m","analyst.service"],stdin=-1,stdout=-1,stderr=open(t/"err","wb"),env=env,cwd=t)
q=queue.Queue(); threading.Thread(target=lambda:[q.put(json.loads(l)) for l in p.stdout],daemon=True).start(); n=0
def call(m,**a):
    global n; n+=1; p.stdin.write((json.dumps({"jsonrpc":"2.0","id":n,"method":m,"params":a})+"\n").encode()); p.stdin.flush()
    while True:
        r=q.get(timeout=120)
        if r.get("id")==n: return r.get("result",r.get("error"))
i=call("app.info"); print("первый ответ",round(time.time()-t0,2),"с",str(i)[:120])
pr=call("project.create",name="Проба",opId="1"); 
if "path" not in pr: pr=call("project.create",name="Проба",timezone="Asia/Almaty",opId="1b")
a=call("analysis.create",project=pr["path"],title="x",opId="2")
s=call("step.save",project=pr["path"],analysis=a["id"],step={"kind":"sql","title":"Один","source":"local","sql":"select 1 as x, 2.50::decimal(9,2) as y"},opId="3")
t1=time.time(); j=call("step.run",project=pr["path"],analysis=a["id"],opId="4")
while True:
    e=q.get(timeout=120)
    if e.get("params",{}).get("type")=="job.done": print("задание",round(time.time()-t1,2),"с",str(e["params"])[:300]); break
st=call("analysis.get",project=pr["path"],analysis=a["id"])["steps"][0]; print("шаг",st["state"],st.get("error"),st["findings"][:12] and [(f["id"],f["result"]) for f in st["findings"]],st["result"] and st["result"]["rows"])
p.stdin.close(); print("выход",p.wait(20)); print(open(t/"err",encoding="utf-8",errors="replace").read()[-600:])
