import json, os, urllib.request
API=os.environ['BH_API']; TOK=os.environ['BH_TOKEN']
def get(path):
    r=urllib.request.Request(API+path, headers={'Authorization':'Bearer '+TOK})
    return json.load(urllib.request.urlopen(r))
def all_(kind):
    out=[];p=1
    while True:
        d=get(f'/{kind}?page={p}&page_size=50'); out+=d['data']
        if len(d['data'])<50: break
        p+=1
    return out, {k:v for k,v in d.items() if k!='data'}
for k in ['accounts','contacts']:
    rows,meta=all_(k); json.dump(rows,open(f'raw/{k}.json','w'),indent=1)
    print(k,len(rows),meta)
