"""Strategy daemon — independent entry/exit logic per book. Runs every minute.
All decisions logged with reasoning. Losses never hidden.
"""
import sys, os, json, time, statistics
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import leverage_engine_v2 as le
import feed

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOOKS = ['LL1','LL2','LL3','LL4','LL5']

def log_ev(entry):
    with open(os.path.join(BASE,'02_RESEARCH','evidence-log.jsonl'),'a') as f:
        f.write(json.dumps(entry)+'\n')

def r(candles_n, n):
    if len(candles_n) < n+1: return 0
    return (candles_n[-1]['c']/candles_n[-1-n]['c']-1)*100

def manage_exits(led, px, book):
    """per-book exit logic: time stops, profit targets, trailing rules"""
    out=[]
    for pos in list(led['positions']):
        p = px.get(pos['sym'])
        if p is None: continue
        ret_pct = (p/pos['entry']-1)*100*(1 if pos['side']=='long' else -1)
        age_h = (time.time() - datetime_ts(pos['opened']))/3600
        reason=None
        if book=='LL1':
            if ret_pct >= 2.0: reason='tp +2%'
            elif ret_pct <= -2.5: reason='sl -2.5%'
            elif age_h >= 2: reason='time-stop 2h'
        elif book=='LL2':
            if ret_pct >= 1.5: reason='tp +1.5%'
            elif ret_pct <= -1.5: reason='sl -1.5%'
            elif age_h >= 1: reason='time-stop 1h'
        elif book=='LL3':
            if ret_pct <= -6: reason='sl -6% carry-gone-wrong'
            elif age_h >= 48: reason='time-stop 48h'
        elif book=='LL4':
            if ret_pct >= 1.0: reason='tp +1% (100x: +100% margin)'
            elif age_h >= 0.5: reason='time-stop 30min'
        elif book=='LL5':
            if ret_pct >= 3.0: reason='tp +3%'
            elif ret_pct <= -3.0: reason='sl -3%'
            elif age_h >= 8: reason='time-stop 8h'
        if reason:
            tr = le.close_position(led, pos['id'], p, reason)
            if tr: out.append(tr)
    return out

def datetime_ts(iso):
    import datetime as dt
    return dt.datetime.fromisoformat(iso.replace('Z','+00:00')).timestamp()

def scan_entries(book, led, px, ctx):
    """return list of (sym, side, leverage, margin, reason)"""
    sig=[]
    if len(led['positions']) >= 3: return sig
    if book=='LL1':
        # momentum-scalp: 15m move > 0.8% -> follow, 10x, $150 margin
        for s in ['BTC','ETH','SOL','ZEC','NEAR']:
            c = ctx['c15'].get(s)
            if not c: continue
            move = r(c, 15)
            if move > 0.8: sig.append((s,'long',10,150,f'mom15 +{round(move,2)}%'))
            elif move < -0.8: sig.append((s,'short',10,150,f'mom15 {round(move,2)}%'))
    elif book=='LL2':
        # liquidation-cascade fade: 5m violent drop <= -1.2% -> long 15x $120
        for s in ['BTC','ETH','SOL','TAO','STRK']:
            c = ctx['c15'].get(s)
            if not c: continue
            move = r(c, 5)
            if move <= -1.2: sig.append((s,'long',15,120,f'cascade-fade {round(move,2)}%/5m'))
    elif book=='LL3':
        # funding harvest: long negative-funding assets, 3x, $400 margin
        fmap = {}
        for s in ['TAO','ALGO','STRK','ADA','DOT','NEAR','ZEC']:
            try: fmap[s] = le.funding_info(s)['rate']*10000*8/ (le.funding_info(s)['interval_h'] or 8)
            except Exception: pass
        neg = sorted([(v,s) for s,v in fmap.items() if v < -2])
        if neg and not led['positions']:
            v,s = neg[0]
            if s in px: sig.append((s,'long',3,400,f'funding-carry {round(v,1)}bp/8h'))
    elif book=='LL4':
        # degen probe: 3m burst > 0.5% -> 100x $20 tuition
        for s in ['BTC','ETH','SOL']:
            c = ctx['c15'].get(s)
            if not c: continue
            move = r(c, 3)
            if abs(move) > 0.5:
                side = 'long' if move>0 else 'short'
                sig.append((s,side,100,20,f'degen-burst {round(move,2)}%/3m'))
    elif book=='LL5':
        # reversal: hourly violence <= -2% in positive-r24 asset -> long 8x $150
        for s in ['BTC','ETH','SOL','TAO','STRK','ZEC','NEAR','ALGO']:
            h = ctx['h1'].get(s)
            if not h or len(h) < 26: continue
            last = h[-2] if len(h)>1 else h[-1]
            r1 = (last['c']/last['o']-1)*100
            r24 = (last['c']/h[-25]['o']-1)*100
            if r1 <= -2.0 and r24 > 0:
                # execution-quality guards (bugfix, not strategy change):
                # 1) freshness: enter only within 20min of the violence candle close
                # 2) no chasing: skip if price already reverted >1% above print close (edge gone)
                close_ms = last['ts'] + 3600000
                fresh = (time.time()*1000 - close_ms) <= 1200000
                cur = px.get(s)
                not_chasing = cur is not None and cur <= last['c']*1.01
                if fresh and not_chasing:
                    sig.append((s,'long',8,150,f'violence-revert r1 {round(r1,2)} r24 +{round(r24,1)}'))
    return sig

def cycle():
    px = {}
    for s in feed.SYMS:
        try: px[s] = le.swap_ticker(s)
        except Exception: pass
    if not px: return
    ctx = {'c15': {}, 'h1': {}}
    for s in feed.SYMS:
        ctx['c15'][s] = le.swap_candles(s,'1m',20)
        ctx['h1'][s] = le.swap_candles(s,'1h',30)
    for b in BOOKS:
        led = le.load_ledger(b)
        closed = manage_exits(led, px, b)
        for tr in closed:
            log_ev({'ts': le.nowiso(), 'type':'close', 'book': b, 'sym': tr['sym'],
                    'net_pnl': round(tr['net_pnl'],2), 'reason': tr['close_reason'], 'ret_pct_margin': round(tr['net_pnl']/tr['margin']*100,1)})
        sigs = scan_entries(b, led, px, ctx)
        for (s,side,lvl,margin,reason) in sigs[:1]:  # max 1 entry per cycle per book
            if s not in px: continue
            # no duplicate same-sym position
            if any(p['sym']==s for p in led['positions']): continue
            if led['cash'] < margin*1.2: continue
            pos,msg = le.open_position(led, s, side, lvl, margin, px[s], reason)
            if pos:
                log_ev({'ts': le.nowiso(), 'type':'open', 'book': b, 'sym': s, 'side': side,
                        'leverage': lvl, 'margin': margin, 'entry': round(pos['entry'],6),
                        'liq_est': round(le.est_liq_price(pos),6), 'reason': reason})
        le.save_ledger(b, led)

if __name__ == '__main__':
    if len(sys.argv)>1 and sys.argv[1]=='loop':
        while True:
            try: cycle()
            except Exception as e: print('strat err', e)
            time.sleep(60)
    else:
        cycle()
        print('strat cycle done')
