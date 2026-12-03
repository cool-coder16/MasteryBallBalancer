import time
from adafruit_servokit import ServoKit

CHANNELS = [0, 1, 2]
kit = ServoKit(channels=16)

for ch in CHANNELS:
    kit.servo[ch].set_pulse_width_range(500, 2500)
    
def move_all(angle):
    for ch in CHANNELS:
        kit.servo[ch].angle = angle

try:
    while True:
        move_all(0)
        time.sleep(1)
        move_all(180)
        time.sleep(1)
        print("cycle done")
except:
    for ch in CHANNELS:
        kit.servo[ch].angle = None
    print("\nstopped")
