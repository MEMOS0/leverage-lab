"""Post-exit counterfactual tracker — standing user mandate:
track losers AND winners after exit, never stop. For every closed trade in LL1-LL5
ledgers, sample price at +4h/+24h/+48h after exit and write counterfactual rows:
what the PnL would have been had the position been held. Runs inside scanloop cadence."""
import json, os, glob, time, subprocess

DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(DIR, '02_RESEARCH', 'postexit-counterfactuals.jsonl')
HORIZONS = [4, 24, 48]

def iso_ts(s):
    for fmt in ('%Y-%m-%dT%H:%M:%S.%f%z', '%Y-%m-%dT%H:%M:%S%z'):
        try:
            from datetime import datetime
            return datetime.strptime(s, fmt).timestamp()
        except Exception:
            pass
    return None

def px(sym):
    try:
        out = subprocess.check_output(['curl', '-s', '--max-time', '8',
            f'https://www.okx.com/api/v5/market/ticker?instId={sym}-USDT-SWAP'], timeout=10).decode()
        return float(json.loads(out)['data'][0]['last'])
    except Exception:
        return None

def load_done():
    done = set()
    if os.path.exists(OUT):
        for l in open(OUT, encoding='utf-8', errors='replace'):
            try:
                r = json.loads(l)
                done.add((r['trade_key'], r['horizon_h']))
            except Exception:
                pass
    return done

def run():
    done = load_done()
    written = 0
    now = time.time()
    for f in sorted(glob.glob(os.path.join(DIR, '01_LEDGERS', 'LL*-ledger.json'))):
        book = os.path.basename(f).split('-')[0]
        try:
            d = json.load(open(f))
        except Exception:
            continue
        for t in d.get('trades', []):
            sym = t.get('sym')
            side = t.get('side', 'long')
            exit_p = t.get('exit') or t.get('exit_price')
            ct = t.get('closed') or t.get('closed_iso') or t.get('close_time') or t.get('closed_at')
            margin = t.get('margin') or 0
            lev = t.get('lev') or t.get('leverage') or 1
            if not (sym and exit_p and ct):
                continue
            cts = iso_ts(str(ct)) if isinstance(ct, str) else ct
            if not cts:
                continue
            tkey = f"{book}:{sym}:{round(cts)}"
            cur = None
            for h in HORIZONS:
                if (tkey, h) in done:
                    continue
                if now - cts < h * 3600:
                    continue
                if cur is None:
                    cur = px(sym)
                if cur is None:
                    break
                move = (cur / exit_p - 1)
                if side == 'short':
                    move = -move
                cf_ret = move * lev
                cf_pnl = margin * cf_ret if margin else None
                rec = {
                    'ts': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                    'trade_key': tkey, 'book': book, 'sym': sym, 'side': side,
                    'exit_price': exit_p, 'horizon_h': h, 'price_now': cur,
                    'cf_move_pct': round(move * 100, 3),
                    'cf_ret_on_margin_pct': round(cf_ret * 100, 2),
                    'cf_pnl': round(cf_pnl, 2) if cf_pnl is not None else None,
                    'realized_net_pnl': t.get('net_pnl'),
                    'close_reason': t.get('close_reason'),
                }
                open(OUT, 'a', encoding='utf-8').write(json.dumps(rec) + '\n')
                done.add((tkey, h))
                written += 1
    print(f'postexit: wrote {written} counterfactual rows')

if __name__ == '__main__':
    run()
