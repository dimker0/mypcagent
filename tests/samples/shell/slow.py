import sys
import time

for i in range(4):
    print(i, flush=True)
    time.sleep(0.4)
print("err-line", file=sys.stderr, flush=True)
