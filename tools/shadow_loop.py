import time, subprocess, sys, os
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(BASE)
while True:
    try:
        r = subprocess.run([sys.executable, 'tools/shadow_simple.py'], capture_output=True, text=True, timeout=120)
        print(time.strftime('%H:%M', time.gmtime()), (r.stdout.strip().splitlines() or ['?'])[-1], flush=True)
    except Exception as e:
        print('err', str(e)[:80], flush=True)
    try:
        r2 = subprocess.run([sys.executable, 'tools/postexit_tracker.py'], capture_output=True, text=True, timeout=120)
        print(time.strftime('%H:%M', time.gmtime()), (r2.stdout.strip().splitlines() or ['?'])[-1], flush=True)
    except Exception as e:
        print('err2', str(e)[:80], flush=True)
    try:
        r3 = subprocess.run([sys.executable, 'tools/shadow_leg2.py'], capture_output=True, text=True, timeout=120)
        print(time.strftime('%H:%M', time.gmtime()), (r3.stdout.strip().splitlines() or ['?'])[-1], flush=True)
    except Exception as e:
        print('err3', str(e)[:80], flush=True)
    time.sleep(900)
