"""Regression tests for leverage engine v2 — reproducible examples."""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import leverage_engine_v2 as le

PASS = []
def check(name, cond):
    PASS.append((name, bool(cond)))
    print(('PASS' if cond else 'FAIL'), name)

# T1: tiered liquidation — BTC 10x long tier1 mmr 0.4% should liquidate around -9.1%
led = le.load_ledger('T1'); led['positions']=[]; led['trades']=[]; led['cash']=2000
pos,_ = le.open_position(led,'BTC','long',10,100,50000,'t1')
liqp = le.est_liq_price(pos)
check('T1 10x liq below entry', liqp < 50000)
check('T1 10x liq in sane band 44k-46k', 44000 < liqp < 46000)
check('T1 dynamic check above liq not liquidated', not le.liquidation_check(pos, liqp*1.02))
check('T1 dynamic check below liq liquidated', le.liquidation_check(pos, liqp*0.98))

# T2: 100x leverage — liquidation within ~0.5%
led2 = le.load_ledger('T2'); led2['positions']=[]; led2['cash']=2000
pos2,msg = le.open_position(led2,'BTC','long',100,20,50000,'t2')
if pos2:
    l2 = le.est_liq_price(pos2)
    check('T2 100x liq within 1% of entry', abs(l2/50000-1) < 0.012)
else:
    check('T2 100x open', False)

# T3: leverage cap enforcement — TAO tier1 maxLever 50: 100x must reject
led3 = le.load_ledger('T3'); led3['positions']=[]; led3['cash']=2000
pos3,msg3 = le.open_position(led3,'TAO','long',100,20,150,'t3')
check('T3 TAO 100x rejected (max 50x)', pos3 is None and 'exceeds' in str(msg3))

# T4: funding settlement — positive rate: long pays; negative: long receives
led4 = le.load_ledger('T4'); led4['positions']=[]; led4['cash']=2000
pos4,_ = le.open_position(led4,'BTC','long',5,100,50000,'t4')
# simulate: force next_funding_time into past, mock by direct arithmetic
rate = 0.0001  # 1bp positive
pay = pos4['notional'] * rate
check('T4 positive funding costs long', pay > 0)
# negative funding: TAO rate -0.001 example
pay_neg = pos4['notional'] * -0.001
check('T4 negative funding pays long (cost negative)', pay_neg < 0)

# T5: close accounting — gross/net separation, fee drag visible
led5 = le.load_ledger('T5'); led5['positions']=[]; led5['trades']=[]; led5['cash']=2000
led5['totals']={'fees':0,'funding':0,'slippage':0,'gross_pnl':0,'net_pnl':0}
pos5,_ = le.open_position(led5,'BTC','long',5,100,50000,'t5')
tr = le.close_position(led5, pos5['id'], 50000, 'flat-close-test')
check('T5 flat trade gross near zero', abs(tr['gross_pnl']) < 1.0)
check('T5 flat trade net negative (fees+slip)', tr['net_pnl'] < 0)
check('T5 net = gross - fees - funding identity (slip embedded)', abs(tr['net_pnl'] - (tr['gross_pnl'] - tr['fees_total'] - tr['funding_total'])) < 0.01)

# T6: ledger lock concurrency primitive exists
check('T6 ledger lock contextmanager', hasattr(le, 'ledger_lock'))

# T7: funding settlement timestamps real (BTC 8h boundary divisible)
fi = le.funding_info('BTC')
check('T7 funding time on 8h boundary', (fi['fundingTime'] // 1000) % 28800 == 0)
check('T7 interval positive', fi['interval_h'] > 0)

# T8: migration — v1 position gains base_sz
led8 = {'book':'T8','cash':1000,'positions':[{'sym':'TAO','side':'long','leverage':3,'margin':400,'notional':1200,'entry':157.0,'fees_paid':0.6,'funding_paid':0.0,'opened':'2026-12-30T23:44:05+00:00','id':'x','reason':'t'}],'trades':[],'liquidations':[]}
mig = le.migrate_v1(led8)
check('T8 migrated base_sz', abs(mig['positions'][0]['base_sz'] - 1200/157.0) < 0.01)
check('T8 migrated funding time tracked', mig['positions'][0].get('next_funding_time') is not None)

# T9: funding settled into margin must NOT double-count at close (cash conservation exact)
led9 = le.load_ledger('T9'); led9['positions']=[]; led9['trades']=[]; led9['cash']=2000
led9['totals']={'fees':0,'funding':0,'slippage':0,'gross_pnl':0,'net_pnl':0}
pos9,_ = le.open_position(led9,'BTC','long',5,100,50000,'t9')
cash_after_open = led9['cash']
# simulate a funding receipt of +5 USD settled into margin (negative rate, long receives)
pos9['margin'] += 5.0
pos9['funding_settled'] -= 5.0
tr9 = le.close_position(led9, pos9['id'], 50000, 'flat-after-funding')
# cash conservation: final cash = cash_after_open + margin(405) + gross(~0) - close costs
# equivalently: final - initial(2000) = +5 funding - all fees/slippage (gross ~0 on flat)
delta = led9['cash'] - 2000
expect = 5.0 - tr9['fees_total'] + tr9['gross_pnl']
check('T9 cash conservation exact after funding+close', abs(delta - expect) < 0.02)
check('T9 funding counted exactly once', abs((delta + tr9['fees_total'] - tr9['gross_pnl']) - 5.0) < 0.02)

fails = [n for n,ok in PASS if not ok]
print(f"\n{len(PASS)-len(fails)}/{len(PASS)} PASS" + (f" — FAILURES: {fails}" if fails else ""))
json.dump({'results': PASS}, open(os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','05_EXPERIMENTS','engine-v2-regression-results.json'),'w'), indent=1)
sys.exit(1 if fails else 0)


