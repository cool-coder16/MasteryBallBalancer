import time
from adafruit_servokit import ServoKit
from kinematics import servo_angles

CHANNELS = [0, 1, 2]          # channel 0 = servo at 90 deg, 1 = -30 deg, 2 = -150 deg
TILT = 5                      # degrees of tilt for the test
HOLD = 3                      # seconds to hold each pose

kit = ServoKit(channels=16)
for ch in CHANNELS:
    kit.servo[ch].set_pulse_width_range(500, 2500)

def move_servos(angles):
    for i, ch in enumerate(CHANNELS):
        kit.servo[ch].angle = angles[i]

try:
    # 1. Level pose. Check the plate is flat (use a phone level app).
    angles = servo_angles(0, 0)
    print("level:", [round(a, 1) for a in angles])
    move_servos(angles)
    input("Plate should be level. Press Enter to continue...")

    # 2. Tilt toward four directions. The LOW side of the plate should face 'az'.
    #    az 90 = toward the servo on channel 0.
    for az in (90, 0, 180, 270):
        angles = servo_angles(TILT, az)
        print(f"az {az}: ", [round(a, 1) for a in angles])
        move_servos(angles)
        time.sleep(HOLD)

    # 3. Back to level.
    move_servos(servo_angles(0, 0))
    print("done")

except KeyboardInterrupt:
    print("\nstopped")

finally:
    # Release the servos so they go limp.
    for ch in CHANNELS:
        kit.servo[ch].angle = None