import sys
from adafruit_servokit import ServoKit
from kinematics import servo_angles, LEVEL_ARM_DEG

CHANNELS = [0, 1, 2]

kit = ServoKit(channels=16)
for ch in CHANNELS:
    kit.servo[ch].set_pulse_width_range(500, 2500)

if len(sys.argv) > 1 and sys.argv[1] == "release":
    for ch in CHANNELS:
        kit.servo[ch].angle = None
    print("servos released (they are limp now)")
else:
    angles = servo_angles(0, 0)
    for ch, a in zip(CHANNELS, angles):
        kit.servo[ch].angle = a
    print(f"level pose, lower arms at {LEVEL_ARM_DEG} degrees")
    print("servo commands:", [round(a, 1) for a in angles])
    print("The servos keep holding after this script ends. Run 'python3 level_plate.py release' to let go.")