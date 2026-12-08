import cv2, math, sys, time
import numpy as np
from datetime import datetime
from picamera2 import Picamera2
from kinematics import servo_angles
from adafruit_servokit import ServoKit

CHANNELS = [0, 1, 2]
MAX_TILT, DEADBAND = 5, 15
ALIGN_OFFSET = -114
MIRROR_X = False
MIRROR_Y = False
MIN_BLOB_AREA = 20000
MAX_BLOB_AREA = 60000

KP, KD = 0.02, 0.004
prev = None

frames = 0
lost = 0
HOLD_FRAMES = 4      # keep the last command this many frames when the ball is not seen
t_fps = time.time()
KERNEL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))

def get_color(event, x, y, flags, param):
    global hsv, ret_color
    if event == cv2.EVENT_LBUTTONDOWN:
        ret_color = hsv[y, x] 
        print(ret_color)

def change_error(val):
    global errors
    errors = (val, val, val)

def move_servos(angles):
    for i in range(len(CHANNELS)):
        kit.servo[CHANNELS[i]].angle = angles[i]

print("running")

pc2 = Picamera2()
pc2.configure(
    pc2.create_preview_configuration(main={"size": (640, 480), "format": "RGB888"}, buffer_count=2, queue=False)   
)
pc2.start()

kit = ServoKit(channels=16)
for ch in CHANNELS:
    kit.servo[ch].set_pulse_width_range(500, 2500)

time.sleep(1)

ret_color = np.array([60, 138, 26])
# window = cv2.namedWindow("Camera")
errors = (65, 65, 65)
# cv2.setMouseCallback("Camera", get_color)
# error_tb = cv2.createTrackbar("error", "Camera", errors[0], 255, change_error)
display = None
move_servos(servo_angles(0, 0))
print("t,dx,dy,area,tilt,az")      # log header (stdout); fps goes to stderr

try:
    while True:
        frames += 1
        if frames % 30 == 0:
            _n = time.time()
            print(f"fps {30 / (_n - t_fps):.1f}", file=sys.stderr)
            t_fps = _n
        
        frame = pc2.capture_array()
        target = (frame.shape[1] // 2 - 1.2, frame.shape[0] // 2 + 2.5)
        
        hsv = frame.copy()
        inrange = hsv.copy()
        blurred = cv2.medianBlur(hsv, 5)
        display = inrange.copy()
        if ret_color is not None:
            low = ret_color - np.array(errors)
            high = ret_color + np.array(errors)
            inrange = cv2.inRange(blurred, low, high)
            
            inrange = cv2.morphologyEx(inrange, cv2.MORPH_OPEN, KERNEL)
            inrange = cv2.morphologyEx(inrange, cv2.MORPH_CLOSE, KERNEL)
            
            # bgr = cv2.cvtColor(inrange, cv2.COLOR_GRAY2BGR)
            display = hsv.copy()
            contours, hierarchy = cv2.findContours(inrange, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            
            contours = [c for c in contours if cv2.contourArea(c) > MIN_BLOB_AREA and cv2.contourArea(c) < MAX_BLOB_AREA]
            if not contours:
                lost += 1
                prev = None                      # forget the old position so the speed is not stale
                if lost > HOLD_FRAMES:
                    move_servos(servo_angles(0, 0))
                print(f"{time.time():.3f},,,,,")
            else:
                lost = 0
                contours = sorted(contours, key=lambda c: cv2.contourArea(c), reverse=True)
                c = contours[0]
                moment = cv2.moments(c)
                
                center = (moment['m10'] / moment['m00'], moment['m01'] / moment['m00'])
                center = (int(center[0]), int(center[1]))
                
                cv2.drawContours(display, contours, 0, (0, 0, 255), thickness=10, lineType=cv2.LINE_8)
                cv2.drawMarker(display, center, (0, 0, 255), cv2.MARKER_CROSS, 20, 4, cv2.LINE_4)
                target_px = (int(round(target[0])), int(round(target[1])))   # OpenCV drawing needs ints
                cv2.line(display, center, target_px, (255, 0, 0), 5)
                cv2.drawMarker(display, target_px, (0, 255, 0), cv2.MARKER_STAR, 20, 4, cv2.LINE_4)
                
                dx = center[0] - target[0]
                dy = target[1] - center[1]
                if MIRROR_X: dx *= -1
                if MIRROR_Y: dy *= -1
                
                now = time.time()
                if prev is not None:
                    dt = max(now - prev_t, 1e-3)
                    vx, vy = (dx - prev[0]) / dt, (dy - prev[1]) / dt
                else:
                    vx = vy = 0
                prev, prev_t = (dx, dy), now
                ex, ey = KP * dx + KD * vx, KP * dy + KD * vy
                
                error = math.hypot(dx, dy)
                if error < DEADBAND:
                    tilt, az = 0, 0
                else:
                    az = math.degrees(math.atan2(-ey, -ex)) + ALIGN_OFFSET
                    tilt = min(MAX_TILT, math.hypot(ex, ey))
                
                try: move_servos(servo_angles(tilt, az))
                except ValueError: move_servos(servo_angles(0, 0))
                print(f"{time.time():.3f},{dx:.0f},{dy:.0f},{cv2.contourArea(c):.0f},{tilt:.2f},{az:.0f}")
            
            
        if frames % 15 == 0: cv2.imwrite("Frame.jpg", display)

finally:
    for ch in CHANNELS:
        kit.servo[ch].angle = None
    cv2.destroyAllWindows()
