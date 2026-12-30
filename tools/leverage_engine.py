"""Leverage engine: realistic perpetual futures paper trading.
Isolated margin. Liquidation when equity in position <= maintenance margin.
Fees taker 0.05% per side on notional. Slippage scaled by leverage and size.
Funding applied hourly pro-rata using real OKX funding rates (bp per 8h).
"""
import json, os, time, datetime

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEDGERS = os.path.join(BASE, '01_LEDGERS')

TAKER_FEE = 0.0005       # 5bp per side on notional
MMR = 0.005              # maintenance margin ratio 0.5% (large caps; simplified)
SLIP_BASE = 0.0002       # 2bp base slippage
FUNDING_FILE = os.path.join(BASE, '..', 'PROJECT_INFINITY', '03_MARKET_INTELLIGENCE', 'timeseries', 'derivatives.jsonl')

def nowiso():
    return datetime.datetime.now(datetime.UTC).isoformat()

def load_ledger(book):
    p = os.path.join(LEDGERS, f'{book}-ledger.json')
    if os.path.exists(p):
        with open(p) as f: return json.load(f)
    return {'book': book, 'cash': 2000.0, 'start': 2000.0, 'positions': [], 'trades': [],
            'liquidations': [], 'created': nowiso()}

def save_ledger(book, led):
    p = os.path.join(LEDGERS, f'{book}-ledger.json')
    tmp = p + '.tmp'
    with open(tmp, 'w') as f: json.dump(led, f, indent=1)
    os.replace(tmp, p)

def latest_funding():
    """symbol -> funding_bp per 8h from main project's derivatives collector (read-only)"""
    out = {}
    try:
        with open(FUNDING_FILE) as f:
            rows = [json.loads(l) for l in f]
        r = rows[-1]
        for s, d in r.items():
            if isinstance(d, dict) and 'funding_bp' in d:
                out[s] = d['funding_bp']
    except Exception:
        pass
    return out

def slippage(leverage, notional):
    # slippage grows mildly with leverage (market impact of larger position)
    return SLIP_BASE * (1 + 0.1 * min(leverage, 50) / 10)

def liq_price(entry, leverage, side):
    # isolated margin: liquidation when loss% ~= (1/leverage - MMR)
    # long: entry*(1 - 1/leverage + MMR); short: entry*(1 + 1/leverage - MMR)
    buf = 1.0/leverage - MMR
    if buf <= 0: buf = 0.001
    if side == 'long':
        return entry * (1 - buf)
    return entry * (1 + buf)

def open_position(led, sym, side, leverage, margin_usd, price, reason=''):
    notional = margin_usd * leverage
    slip = slippage(leverage, notional)
    fill = price * (1 + slip) if side == 'long' else price * (1 - slip)
    fee = notional * TAKER_FEE
    if fee > led['cash'] - margin_usd:
        return None, 'insufficient cash for fee'
    led['cash'] -= margin_usd + fee
    pos = {'id': f"{led['book']}-{len(led['trades'])+len(led['positions'])+1}",
           'sym': sym, 'side': side, 'leverage': leverage, 'margin': margin_usd,
           'notional': notional, 'entry': fill, 'liq': liq_price(fill, leverage, side),
           'opened': nowiso(), 'fees_paid': fee, 'funding_paid': 0.0, 'reason': reason,
           'last_funding_ts': time.time()}
    led['positions'].append(pos)
    return pos, 'ok'

def pos_pnl(pos, price):
    ret = (price/pos['entry'] - 1) * (1 if pos['side']=='long' else -1)
    return pos['notional'] * ret

def check_liquidations(led, prices):
    liquidated = []
    for pos in list(led['positions']):
        p = prices.get(pos['sym'])
        if p is None: continue
        hit = (pos['side']=='long' and p <= pos['liq']) or (pos['side']=='short' and p >= pos['liq'])
        if hit:
            led['positions'].remove(pos)
            rec = dict(pos); rec['liquidated_at'] = nowiso(); rec['liq_price_mark'] = p
            rec['loss'] = pos['margin']
            led['liquidations'].append(rec)
            liquidated.append(pos)
    return liquidated

def apply_funding(led, funding_map):
    """hourly pro-rata funding. positive funding: longs pay shorts."""
    now = time.time()
    for pos in led['positions']:
        fb = funding_map.get(pos['sym'], 0.0)  # bp per 8h
        hours = (now - pos['last_funding_ts']) / 3600
        if hours < 0.5: continue
        rate = fb / 10000 / 8 * hours  # fraction of notional
        pay = pos['notional'] * rate
        if pos['side'] == 'short': pay = -pay
        pos['funding_paid'] += pay
        pos['last_funding_ts'] = now

def close_position(led, pos_id, price, reason=''):
    for pos in list(led['positions']):
        if pos['id'] == pos_id:
            slip = slippage(pos['leverage'], pos['notional'])
            fill = price * (1 - slip) if pos['side']=='long' else price * (1 + slip)
            pnl = pos_pnl_raw(pos, fill)
            fee = pos['notional'] * TAKER_FEE
            ret = pos['margin'] + pnl - fee - pos['funding_paid']
            led['cash'] += max(ret, 0)
            led['positions'].remove(pos)
            tr = dict(pos); tr.update({'closed': nowiso(), 'exit': fill, 'pnl': pnl - fee - pos['funding_paid'],
                                       'close_reason': reason, 'exit_fee': fee})
            led['trades'].append(tr)
            return tr
    return None

def pos_pnl_raw(pos, price):
    ret = (price/pos['entry'] - 1) * (1 if pos['side']=='long' else -1)
    return pos['notional'] * ret

def equity(led, prices):
    eq = led['cash']
    for pos in led['positions']:
        p = prices.get(pos['sym'])
        if p: eq += pos['margin'] + pos_pnl_raw(pos, p) - pos['funding_paid']
    return eq
