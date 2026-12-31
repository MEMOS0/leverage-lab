"""Monitor daemon v2 — per-minute cycle:
- swap last + mark prices
- funding settlement at real timestamps
- liquidation detection on MARK price with intraminute high/low scan
- gap recovery: on startup, replay 1m candles since last cycle for liq events
- equity breakdown snapshot (gross/net/fees separated)
"""
import sys, os, json, time, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import leverage_engine_v2 as le

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOOKS = ['LL1','LL2','LL3','LL4','LL5']
SYMS = ['BTC','ETH','SOL','TAO','STRK','ZEC','NEAR','ALGO','ADA','DOT','DOGE','PEPE','SUI','XRP']
STATEF = os.path.join(BASE,'03_DATA','monitor-state.json')

def log_ev(entry):
    with open(os.path.join(BASE,'02_RESEARCH','evidence-log.jsonl'),'a') as f:
        f.write(json.dumps(entry)+'\n')

def load_state():
    if os.path.exists(STATEF):
        try: return json.load(open(STATEF))
        except Exception: pass
    return {'last_cycle_ms': 0}

def save_state(s):
    json.dump(s, open(STATEF,'w'))

def prices_marks(syms):
    px, mk = {}, {}
    for s in syms:
        try: px[s] = le.swap_ticker(s)
        except Exception: pass
        try: mk[s] = le.mark_price(s)
        except Exception: pass
    return px, mk

def check_liquidations_candles(led, since_ms):
    """intraminute + gap recovery: scan 1m candles since timestamp, liquidate
    any position whose liq was breached by candle high/low. Uses swap candles as
    mark-price proxy (documented approximation)."""
    events = []
    syms = set(p['sym'] for p in led['positions'])
    for sym in syms:
        candles = le.swap_candles(sym, '1m', 100)
        relevant = [c for c in candles if c['ts'] >= since_ms - 60000]
        for pos in list(led['positions']):
            if pos['sym'] != sym: continue
            for c in relevant:
                breach = (pos['side']=='long' and c['l'] <= le.est_liq_price(pos)) or \
                         (pos['side']=='short' and c['h'] >= le.est_liq_price(pos))
                # verify with dynamic check at the extreme
                extreme = c['l'] if pos['side']=='long' else c['h']
                if le.liquidation_check(pos, extreme):
                    mark = le.est_liq_price(pos)
                    rec = le.liquidate_position(led, pos, mark, datetime.datetime.fromtimestamp(c['ts']/1000, datetime.UTC).isoformat())
                    ev = {'ts': le.nowiso(), 'type': 'liquidation-v2', 'book': led['book'], 'sym': sym,
                          'side': pos['side'], 'leverage': pos['leverage'], 'margin_lost': rec['margin_lost'],
                          'candle_ts': c['ts'], 'liq_mark': round(mark,6), 'reason': pos.get('reason','')}
                    log_ev(ev)
                    events.append(ev)
                    break
    return events

def cycle(gap_recovery=False):
    st = load_state()
    since = st.get('last_cycle_ms', 0)
    now_ms = time.time()*1000
    syms_needed = set()
    ledgers = {}
    for b in BOOKS:
        with le.ledger_lock(b):
            led = le.migrate_v1(le.load_ledger(b))
            ledgers[b] = led
            for p in led['positions']:
                syms_needed.add(p['sym'])
    px, mk = prices_marks(sorted(syms_needed) or ['BTC'])
    state = {'ts': le.nowiso(), 'books': {}}
    for b in BOOKS:
      try:
        with le.ledger_lock(b):
            led = le.migrate_v1(le.load_ledger(b))
            # funding settlement at real timestamps
            fev = le.settle_funding(led)
            for e in fev:
                log_ev({'ts': le.nowiso(), 'type': 'funding-settlement', 'book': b, **e})
            # liquidation: dynamic check at current mark
            for pos in list(led['positions']):
                m = mk.get(pos['sym'])
                if m and le.liquidation_check(pos, m):
                    rec = le.liquidate_position(led, pos, le.est_liq_price(pos))
                    log_ev({'ts': le.nowiso(), 'type': 'liquidation-v2', 'book': b, 'sym': pos['sym'],
                            'margin_lost': rec['margin_lost'], 'mode': 'mark-check'})
            # gap recovery + intraminute scan
            if since and now_ms - since > 90000:
                check_liquidations_candles(led, since)
            eq = le.equity_breakdown(led, px)
            state['books'][b] = {**eq, 'open': len(led['positions']),
                                 'liqs': len(led['liquidations']), 'trades': len(led['trades']),
                                 'totals': led['totals']}
            le.save_ledger(b, led)
      except Exception as e:
        print('book err', b, type(e).__name__, str(e)[:80], flush=True)
    state['total_equity'] = round(sum(v['total'] for v in state['books'].values()), 2)
    state['total_net_pnl'] = round(sum(v['totals']['net_pnl'] for v in state['books'].values()), 2)
    # artifact-adjusted view (sidecar registry; history never rewritten)
    try:
        reg = json.load(open(os.path.join(BASE,'01_LEDGERS','artifact-registry.json')))
        excess = sum(a.get('excess',0) for a in reg.get('artifacts',[]))
        state['artifact_excess'] = round(excess,2)
        state['total_equity_ex_artifact'] = round(state['total_equity'] - excess, 2)
    except Exception:
        pass
    state['total_fees'] = round(sum(v['totals']['fees'] for v in state['books'].values()), 2)
    state['total_funding'] = round(sum(v['totals']['funding'] for v in state['books'].values()), 2)
    json.dump(state, open(os.path.join(BASE,'04_DASHBOARD','state.json'),'w'), indent=1)
    with open(os.path.join(BASE,'03_DATA','equity-timeseries.jsonl'),'a') as f:
        f.write(json.dumps(state)+'\n')
    st['last_cycle_ms'] = now_ms
    save_state(st)

if __name__ == '__main__':
    if len(sys.argv)>1 and sys.argv[1]=='loop':
        while True:
            try: cycle()
            except Exception as e:
                print('cycle err', type(e).__name__, str(e)[:100])
            time.sleep(60)
    else:
        cycle()
        print('v2 cycle done')
