"""SHADOW leg-2 fade portfolio — measurement-only paper shadow of the up-print fade leg.
Up-print detected -> small-slice SHORT alt + LONG BTC-perp hedge (1:1 notional), 3x,
12h time-stop. PnL is sign-flipped xs: fade profits when the up-print reverts down.
Completely separate ledger from the down-print shadow book."""
import json, os, time, subprocess

DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEDGER = os.path.join(DIR, '01_LEDGERS', 'SHADOW-leg2-ledger.json')
PRINTS = 'C:/Users/Administrator/repos/PROJECT_INFINITY/03_MARKET_INTELLIGENCE/timeseries/violence-prints.jsonl'
BETAS = 'C:/Users/Administrator/repos/PROJECT_INFINITY/03_MARKET_INTELLIGENCE/timeseries/beta-snapshots.jsonl'
SLICE = 200.0
LEV = 3
CAP = 10
COST_PCT = 0.018
HOLD_H = 12

def now():
    return time.time()

def load():
    if os.path.exists(LEDGER):
        return json.load(open(LEDGER))
    return {'book': 'SHADOW-leg2-fade', 'start': 10000.0, 'equity': 10000.0,
            'positions': [], 'closed': [], 'created': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}

def save(l):
    json.dump(l, open(LEDGER, 'w'), indent=1)

def px(sym):
    try:
        out = subprocess.check_output(['curl','-s','--max-time','8',f'https://www.okx.com/api/v5/market/ticker?instId={sym}-USDT-SWAP'], timeout=10).decode()
        return float(json.loads(out)['data'][0]['last'])
    except Exception:
        return None

def latest_beta(sym):
    if not os.path.exists(BETAS):
        return 1.0
    rows = [json.loads(l) for l in open(BETAS, encoding='utf-8', errors='replace')]
    if not rows:
        return 1.0
    return rows[-1].get('betas', {}).get(sym, {}).get('beta', 1.0)

def run():
    led = load()
    seen = {p['print_id'] for p in led['positions']} | {c['print_id'] for c in led['closed']}
    t = now()
    for p in list(led['positions']):
        if t - p['open_ts'] >= HOLD_H * 3600:
            cur = px(p['sym'])
            btc_now = px('BTC')
            if cur and btc_now:
                xs_raw = ((cur/p['entry']) / (btc_now/p['btc_entry']) - 1)
                xs = -xs_raw  # sign-flipped: fade wins when print reverts
                ret = xs * LEV - COST_PCT
                pnl = SLICE * ret
                led['equity'] += pnl
                led['closed'].append({**p, 'exit': cur, 'btc_exit': btc_now, 'close_ts': t,
                                      'xs_fade': round(xs*100, 3), 'ret_on_margin': round(ret*100, 2),
                                      'pnl': round(pnl, 2), 'closed_iso': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())})
                led['positions'].remove(p)
    if os.path.exists(PRINTS):
        for line in open(PRINTS, encoding='utf-8', errors='replace'):
            try:
                pr = json.loads(line)
            except Exception:
                continue
            if pr.get('direction') != 'up':
                continue
            pid = f"{pr['sym']}-{pr['candle_time']}"
            if pid in seen:
                continue
            pts_ms = pr.get('candle_ts')
            if not pts_ms:
                continue
            age_h = (t*1000 - pts_ms - 3600000) / 3600000
            if age_h > 2 or age_h < 0:
                continue
            if len(led['positions']) >= CAP:
                continue
            cur = px(pr['sym'])
            btc_now = px('BTC')
            if not cur or not btc_now:
                continue
            pos = {'print_id': pid, 'sym': pr['sym'], 'entry': cur, 'btc_entry': btc_now,
                   'open_ts': t, 'opened': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                   'beta': latest_beta(pr['sym']), 'print_close': pr.get('close'), 'slice': SLICE, 'lev': LEV,
                   'leg': 'fade-short'}
            led['positions'].append(pos)
            seen.add(pid)
            print('SHADOW-leg2 fade entry', pr['sym'], 'at', cur)
    save(led)
    closed_n = len(led['closed'])
    pos_n = sum(1 for c in led['closed'] if c['pnl'] > 0)
    print(f"shadow-leg2: eq {led['equity']:.1f} open {len(led['positions'])} closed {closed_n} pos {pos_n}")

if __name__ == '__main__':
    run()
