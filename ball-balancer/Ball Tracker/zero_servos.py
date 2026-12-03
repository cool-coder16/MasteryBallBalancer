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
    print("started move")
    while True:
        move_all(0)
except:
    for ch in CHANNELS:
        kit.servo[ch].angle = None
    print("\nstopped")

