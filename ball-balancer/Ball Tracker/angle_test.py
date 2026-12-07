import sys
from adafruit_servokit import ServoKit

ch = int(sys.argv[1]) if len(sys.argv) > 1 else 0
kit = ServoKit(channels=16)
kit.servo[ch].set_pulse_width_range(500, 2500)
try:
    for cmd in (90, 110, 130, 70, 90):
        kit.servo[ch].angle = cmd
        input(f"Command {cmd}: measure the lower arm angle above horizontal, then press Enter...")
finally:
    kit.servo[ch].angle = None