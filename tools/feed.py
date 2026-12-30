"""Independent price feed — OKX public API."""
import urllib.request, json

SYMS = ['BTC','ETH','SOL','TAO','STRK','ZEC','NEAR','ALGO','ADA','DOT','DOGE','PEPE','SUI','XRP']

def prices(syms=None):
    out={}
    for s in (syms or SYMS):
        try:
            u=f'https://www.okx.com/api/v5/market/ticker?instId={s}-USDT'
            d=json.loads(urllib.request.urlopen(urllib.request.Request(u,headers={'User-Agent':'Mozilla/5.0'}),timeout=8).read())
            out[s]=float(d['data'][0]['last'])
        except Exception: pass
    return out

def candles(sym, bar='1m', n=30):
    try:
        u=f'https://www.okx.com/api/v5/market/candles?instId={sym}-USDT&bar={bar}&limit={n}'
        d=json.loads(urllib.request.urlopen(urllib.request.Request(u,headers={'User-Agent':'Mozilla/5.0'}),timeout=10).read())
        rows=[]
        for c in reversed(d['data']):
            rows.append({'ts':int(c[0]),'o':float(c[1]),'h':float(c[2]),'l':float(c[3]),'c':float(c[4]),'vol':float(c[5])})
        return rows
    except Exception:
        return []
