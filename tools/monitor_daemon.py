"""Leverage Lab monitor daemon — runs every minute:
- fetches prices
- checks liquidations across all books
- applies funding
- snapshots equity to dashboard
- logs liquidation events to evidence
"""
import sys, os, json, time, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import leverage_engine as le
import feed

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOOKS = ['LL1','LL2','LL3','LL4','LL5']

def log_evidence(entry):
    p = os.path.join(BASE,'02_RESEARCH','evidence-log.jsonl')
    with open(p,'a') as f: f.write(json.dumps(entry)+'\n')

def cycle():
    px = feed.prices()
    if not px: return
    fmap = le.latest_funding()
    state = {'ts': le.nowiso(), 'books': {}}
    for b in BOOKS:
        led = le.load_ledger(b)
        le.apply_funding(led, fmap)
        liqs = le.check_liquidations(led, px)
        for pos in liqs:
            log_evidence({'ts': le.nowiso(), 'type': 'liquidation', 'book': b, 'sym': pos['sym'],
                          'side': pos['side'], 'leverage': pos['leverage'], 'margin_lost': pos['margin'],
                          'liq_mark': pos.get('liq_price_mark'), 'entry': pos['entry'], 'reason': pos.get('reason','')})
        eq = le.equity(led, px)
        state['books'][b] = {'equity': round(eq,2), 'cash': round(led['cash'],2),
                             'open': len(led['positions']), 'liqs': len(led['liquidations']),
                             'trades': len(led['trades'])}
        le.save_ledger(b, led)
    state['total_equity'] = round(sum(v['equity'] for v in state['books'].values()),2)
    outp = os.path.join(BASE,'04_DASHBOARD','state.json')
    with open(outp,'w') as f: json.dump(state,f,indent=1)
    with open(os.path.join(BASE,'03_DATA','equity-timeseries.jsonl'),'a') as f:
        f.write(json.dumps(state)+'\n')

if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'loop':
        while True:
            try: cycle()
            except Exception as e: print('cycle err', e)
            time.sleep(60)
    else:
        cycle()
        print('cycle done')
