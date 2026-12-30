import subprocess, time, os
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
while True:
    try:
        subprocess.run(['git','add','-A'], cwd=BASE, capture_output=True)
        subprocess.run(['git','-c','user.name=leverage-lab','-c','user.email=lab@infinity.local',
                        'commit','-qm','auto: lab state backup'], cwd=BASE, capture_output=True)
        subprocess.run(['git','push','-q','origin','master'], cwd=BASE, capture_output=True, timeout=120)
    except Exception: pass
    time.sleep(7200)
