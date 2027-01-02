"""Leverage engine v2 â€” exchange-realistic perpetual futures paper trading.

Accuracy upgrades over v1:
1. OKX USDT-SWAP perpetual prices: last for execution, MARK price for liquidation.
2. Funding settles ONLY at real settlement timestamps using realized rates
   (funding-rate-history), instrument-specific intervals read from fundingTime deltas.
3. Tiered maintenance margin from OKX position-tiers API (cached 6h);
   liquidation evaluated dynamically: margin + upl <= notional*mmr + liq_fee.
4. Intraminute liquidation detection via 1m candle high/low of swap prices;
   gap recovery replays missed candles after downtime.
5. Gross/net/fees/slippage/funding separated in every trade record.
6. Transactional ledger: lockfile + atomic write.
7. Max leverage enforced per instrument tier.
"""
import json, os, time, datetime, urllib.request, contextlib

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEDGERS = os.path.join(BASE, '01_LEDGERS')
CACHE = os.path.join(BASE, '03_DATA')
os.makedirs(LEDGERS, exist_ok=True)
os.makedirs(CACHE, exist_ok=True)

TAKER_FEE = 0.0005
LIQ_FEE_RATE = 0.0005  # liquidation penalty fee estimate on notional
SLIP_BASE = 0.0002

def nowiso():
    return datetime.datetime.now(datetime.UTC).isoformat()

def httpget(url, retries=3):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    last = None
    for _ in range(retries):
        try:
            return json.loads(urllib.request.urlopen(req, timeout=12).read())
        except Exception as e:
            last = e
            time.sleep(0.6)
    raise last

# ---------- market data (SWAP) ----------
def swap_ticker(sym):
    d = httpget(f'https://www.okx.com/api/v5/market/ticker?instId={sym}-USDT-SWAP')
    return float(d['data'][0]['last'])

def mark_price(sym):
    d = httpget(f'https://www.okx.com/api/v5/public/mark-price?instType=SWAP&instId={sym}-USDT-SWAP')
    return float(d['data'][0]['markPx'])

_candle_cache = {}

def swap_candles(sym, bar='1m', n=100):
    # OKX requires uppercase H/D/W (lowercase silently returns empty!)
    bar = bar.replace('h','H').replace('d','D').replace('w','W') if any(x in bar for x in 'hHdDwW') else bar
    key = (sym, bar, n)
    c = _candle_cache.get(key)
    if c and time.time() - c[0] < 55:
        return c[1]
    d = httpget(f'https://www.okx.com/api/v5/market/candles?instId={sym}-USDT-SWAP&bar={bar}&limit={n}')
    rows = []
    for c in reversed(d['data']):
        rows.append({'ts': int(c[0]), 'o': float(c[1]), 'h': float(c[2]),
                     'l': float(c[3]), 'c': float(c[4]), 'vol': float(c[5])})
    if rows:
        _candle_cache[key] = (time.time(), rows)
    elif c:
        return c[1]
    return rows

def funding_info(sym):
    """returns dict: rate (current forecast), fundingTime, nextFundingTime, interval_h"""
    d = httpget(f'https://www.okx.com/api/v5/public/funding-rate?instId={sym}-USDT-SWAP')
    r = d['data'][0]
    ft = int(r['fundingTime']); nft = int(r['nextFundingTime'])
    return {'rate': float(r['fundingRate']), 'fundingTime': ft, 'nextFundingTime': nft,
            'interval_h': (nft - ft) / 3600000}

def funding_history(sym, limit=10):
    """realized funding settlements, newest first"""
    d = httpget(f'https://www.okx.com/api/v5/public/funding-rate-history?instId={sym}-USDT-SWAP&limit={limit}')
    return [{'rate': float(r['fundingRate']), 'fundingTime': int(r['fundingTime']),
             'realized': float(r.get('realizedRate', r['fundingRate']))} for r in d['data']]

# ---------- margin tiers ----------
def get_tiers(sym):
    cache_f = os.path.join(CACHE, f'tiers-{sym}.json')
    if os.path.exists(cache_f):
        try:
            c = json.load(open(cache_f))
            if time.time() - c['fetched'] < 21600:
                return c['tiers']
        except Exception: pass
    d = httpget(f'https://www.okx.com/api/v5/public/position-tiers?instType=SWAP&instFamily={sym}-USDT&tdMode=isolated')
    tiers = [{'tier': int(t['tier']), 'maxSz': float(t['maxSz']), 'mmr': float(t['mmr']),
              'imr': float(t['imr']), 'maxLever': float(t['maxLever'])} for t in d['data']]
    json.dump({'fetched': time.time(), 'tiers': tiers}, open(cache_f, 'w'))
    return tiers

def tier_for(sym, contracts):
    tiers = get_tiers(sym)
    for t in tiers:
        if contracts <= t['maxSz']:
            return t
    return tiers[-1]

def max_leverage(sym, contracts):
    return tier_for(sym, contracts)['maxLever']

# ---------- ledger ----------
@contextlib.contextmanager
def ledger_lock(book):
    lockp = os.path.join(LEDGERS, f'{book}.lock')
    for _ in range(50):
        try:
            fd = os.open(lockp, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            break
        except FileExistsError:
            time.sleep(0.05)
    else:
        # stale lock older than 60s: break it
        try:
            if time.time() - os.path.getmtime(lockp) > 60:
                os.remove(lockp)
        except Exception: pass
    try:
        yield
    finally:
        try: os.remove(lockp)
        except Exception: pass

def load_ledger(book):
    p = os.path.join(LEDGERS, f'{book}-ledger.json')
    if os.path.exists(p):
        try:
            with open(p) as f:
                data = json.load(f)
            # rotating backup of last-good
            try:
                with open(p + '.lastgood', 'w') as bf:
                    json.dump(data, bf)
            except Exception:
                pass
            return data
        except Exception:
            bak = p + '.lastgood'
            if os.path.exists(bak):
                with open(bak) as f:
                    return json.load(f)
            raise
    return {'book': book, 'cash': 2000.0, 'start': 2000.0, 'positions': [], 'trades': [],
            'liquidations': [], 'created': nowiso(), 'engine': 'v2',
            'totals': {'fees': 0.0, 'funding': 0.0, 'slippage': 0.0, 'gross_pnl': 0.0, 'net_pnl': 0.0}}

def migrate_v1(led):
    if led.get('engine') == 'v2': return led
    led['engine'] = 'v2-migrated'
    led.setdefault('totals', {'fees': 0.0, 'funding': 0.0, 'slippage': 0.0, 'gross_pnl': 0.0, 'net_pnl': 0.0})
    for pos in led['positions']:
        pos.setdefault('funding_settled', pos.get('funding_paid', 0.0))
        pos.setdefault('engine_version', 'v1-opened')
        if 'base_sz' not in pos:
            pos['base_sz'] = pos['notional'] / pos['entry']
        pos.setdefault('fees_open', pos.get('fees_paid', 0.0))
        pos.setdefault('slippage_open', 0.0)
        if 'mmr_at_open' not in pos:
            try:
                t = tier_for(pos['sym'], pos['base_sz'])
                pos['mmr_at_open'] = t['mmr']
                pos['tier_at_open'] = t['tier']
            except Exception:
                pos['mmr_at_open'] = 0.0065
                pos['tier_at_open'] = 1
        if 'open_ts' not in pos:
            try:
                pos['open_ts'] = datetime.datetime.fromisoformat(pos['opened']).timestamp()
            except Exception:
                pos['open_ts'] = time.time()
        if 'next_funding_time' not in pos:
            try:
                fi = funding_info(pos['sym'])
                interval_ms = fi['interval_h'] * 3600000
                # anchor to first settlement strictly AFTER position open, so that
                # any settlements between open and now are caught up by the settle loop
                open_ms = pos.get('open_ts', time.time()) * 1000
                nft = fi['nextFundingTime']
                while nft - interval_ms > open_ms:
                    nft -= interval_ms
                pos['next_funding_time'] = nft
                pos['funding_interval_h'] = fi['interval_h']
            except Exception:
                pos['next_funding_time'] = None
    return led

def save_ledger(book, led):
    p = os.path.join(LEDGERS, f'{book}-ledger.json')
    tmp = p + '.tmp'
    with open(tmp, 'w') as f: json.dump(led, f, indent=1)
    os.replace(tmp, p)

# ---------- position mechanics ----------
def contracts_for(sym, notional, price):
    """number of contracts. ctVal varies; approximate notional/price in base units.
    For simulation simplicity we track base-currency size directly."""
    return notional / price

def slippage_rate(leverage):
    return SLIP_BASE * (1 + 0.1 * min(leverage, 50) / 10)

def open_position(led, sym, side, leverage, margin_usd, price, reason=''):
    notional = margin_usd * leverage
    base_sz = notional / price
    t = tier_for(sym, base_sz)
    if leverage > t['maxLever']:
        return None, f"leverage {leverage}x exceeds tier max {t['maxLever']}x for size"
    slip = slippage_rate(leverage)
    fill = price * (1 + slip) if side == 'long' else price * (1 - slip)
    slip_cost = notional * slip
    fee = notional * TAKER_FEE
    if margin_usd + fee > led['cash']:
        return None, 'insufficient cash'
    led['cash'] -= margin_usd + fee
    led['totals']['fees'] += fee
    led['totals']['slippage'] += slip_cost
    fi = None
    try: fi = funding_info(sym)
    except Exception: pass
    pos = {'id': f"{led['book']}-{len(led['trades'])+len(led['positions'])+len(led['liquidations'])+1}",
           'sym': sym, 'side': side, 'leverage': leverage, 'margin': margin_usd,
           'notional': notional, 'base_sz': base_sz, 'entry': fill,
           'opened': nowiso(), 'open_ts': time.time(),
           'fees_open': fee, 'slippage_open': slip_cost,
           'funding_settled': 0.0, 'reason': reason, 'engine_version': 'v2',
           'mmr_at_open': t['mmr'], 'tier_at_open': t['tier'],
           'next_funding_time': fi['nextFundingTime'] if fi else None,
           'funding_interval_h': fi['interval_h'] if fi else 8.0}
    led['positions'].append(pos)
    return pos, 'ok'

def upl(pos, price):
    sign = 1 if pos['side'] == 'long' else -1
    return pos['notional'] * (price / pos['entry'] - 1) * sign

def liquidation_check(pos, mark):
    """dynamic: liquidated when margin + upl <= notional_now*mmr + liq_fee"""
    u = upl(pos, mark)
    notional_now = pos['base_sz'] * mark
    try:
        t = tier_for(pos['sym'], pos['base_sz'])
        mmr = t['mmr']
    except Exception:
        mmr = pos.get('mmr_at_open', 0.005)
    maint = notional_now * mmr + notional_now * LIQ_FEE_RATE
    equity = pos['margin'] + u - pos.get('funding_settled', 0.0) * 0  # funding already cash-settled
    return equity <= maint

def est_liq_price(pos):
    """approximate static liq price for display (assumes constant mmr)"""
    mmr = pos.get('mmr_at_open', 0.005)
    buf = 1.0 / pos['leverage'] - mmr - LIQ_FEE_RATE
    if buf <= 0:
        buf = 0.0005
    if pos['side'] == 'long':
        return pos['entry'] * (1 - buf)
    return pos['entry'] * (1 + buf)


def settle_funding(led):
    """settle funding at real settlement timestamps using realized rates.
    positive rate: longs pay shorts."""
    events = []
    now_ms = time.time() * 1000
    for pos in led['positions']:
        nft = pos.get('next_funding_time')
        if not nft:
            continue
        if now_ms >= nft:
            try:
                hist = funding_history(pos['sym'], 5)
                row = None
                for h in hist:
                    if abs(h['fundingTime'] - nft) < 60000:
                        row = h
                        break
                if row is None and hist:
                    row = hist[0]
                interval_ms = pos.get('funding_interval_h', 8.0) * 3600000
                while pos['next_funding_time'] <= now_ms:
                    try:
                        hist2 = funding_history(pos['sym'], 10)
                        rowx = None
                        for h in hist2:
                            if abs(h['fundingTime'] - pos['next_funding_time']) < 60000:
                                rowx = h
                                break
                        if rowx is None:
                            # realized-rate row not yet published for this settlement;
                            # do not advance next_funding_time — retry next loop iteration
                            break
                        if rowx is not None:
                            rate = rowx['realized']
                            pay = pos['notional'] * rate
                            if pos['side'] == 'short':
                                pay = -pay
                            pos['funding_settled'] += pay
                            pos['margin'] -= pay
                            led['totals']['funding'] += pay
                            ev = {'pos': pos['id'], 'sym': pos['sym'], 'rate': rate,
                                  'paid': round(pay, 4), 'settle_ts': pos['next_funding_time'],
                                  'ts': nowiso()}
                            events.append(ev)
                            led.setdefault('funding_events', []).append(ev)
                            # advance only on successful settlement; exceptions retry next loop
                            pos['next_funding_time'] += interval_ms
                    except Exception:
                        pass
            except Exception:
                pass
    return events


def close_position(led, pos_id, price, reason=''):
    for pos in list(led['positions']):
        if pos['id'] != pos_id:
            continue
        slip = slippage_rate(pos['leverage'])
        fill = price * (1 - slip) if pos['side'] == 'long' else price * (1 + slip)
        gross = upl(pos, fill)
        slip_cost = pos['notional'] * slip
        fee_close = pos['notional'] * TAKER_FEE
        net = gross - fee_close - pos['fees_open'] - pos['funding_settled']  # slippage embedded in slipped fills (inside gross)
        ret_cash = pos['margin'] + gross - fee_close  # funding inside margin via settle; slippage inside gross via fills
        led['cash'] += max(ret_cash, 0)
        led['totals']['fees'] += fee_close
        led['totals']['slippage'] += slip_cost
        led['totals']['gross_pnl'] += gross
        led['totals']['net_pnl'] += net
        led['positions'].remove(pos)
        tr = dict(pos)
        tr.update({'closed': nowiso(), 'exit': fill, 'gross_pnl': round(gross, 4),
                   'net_pnl': round(net, 4), 'fees_total': round(pos['fees_open'] + fee_close, 4),
                   'slippage_total': round(pos['slippage_open'] + slip_cost, 4),
                   'funding_total': round(pos['funding_settled'], 4),
                   'close_reason': reason})
        led['trades'].append(tr)
        return tr
    return None


def liquidate_position(led, pos, mark, when=None):
    led['positions'].remove(pos)
    u = upl(pos, mark)
    notional_now = pos['base_sz'] * mark
    liq_fee = notional_now * LIQ_FEE_RATE
    loss = pos['margin']
    led['totals']['gross_pnl'] += u
    residual_est = max(pos['margin'] + u - liq_fee, 0)
    led['totals']['net_pnl'] += residual_est - pos['margin']  # economic net of liquidation: what comes back minus what was put in
    rec = dict(pos)
    rec.update({'liquidated_at': when or nowiso(), 'liq_mark': mark,
                'margin_lost': round(loss, 4), 'upl_at_liq': round(u, 4),
                'liq_fee': round(liq_fee, 4), 'funding_total': round(pos['funding_settled'], 4)})
    led['liquidations'].append(rec)
    residual = pos['margin'] + u - liq_fee  # funding already inside margin via settle
    if residual > 0:
        led['cash'] += residual
    return rec


def equity_breakdown(led, prices, marks=None):
    cash = led['cash']
    pos_equity = 0.0
    unrealized = 0.0
    for pos in led['positions']:
        p = prices.get(pos['sym'])
        if p:
            u = upl(pos, p)
            unrealized += u
            pos_equity += pos['margin'] + u - pos['funding_settled']
    return {'cash': round(cash, 2), 'position_equity': round(pos_equity, 2),
            'total': round(cash + pos_equity, 2), 'unrealized': round(unrealized, 2),
            'immediately_realizable': round(cash + pos_equity, 2)}
