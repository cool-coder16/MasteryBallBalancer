import cv2, math, sys, time
import numpy as np
from picamera2 import Picamera2
from kinematics import servo_angles
from adafruit_servokit import ServoKit

CHANNELS = [0, 1, 2]
MAX_TILT, DEADBAND = 5, 5         # DEADBAND was 10 at 640x480
SENSOR_MODE = (2304, 1296)        # full-view mode; the default 1536x864 mode is a 67% center crop
ALIGN_OFFSET = -56
MIRROR_X = False
MIRROR_Y = True
MIN_BLOB_AREA = 2250              # were 9000 / 27000 at 640x480 (a 320x240 image has 4x fewer pixels)
MAX_BLOB_AREA = 6800

TARGET_RADIUS = 0
ANGLE_SPEED = 1

KP, KD = 0.06, 0.02              # were 0.03 / 0.006 at 640x480 (2x fewer pixels per mm now)
prev = None

frames = 0
lost = 0
HOLD_FRAMES = 4      # keep the last command this many frames when the ball is not seen
t_fps = time.time()
cap_total = 0.0      # seconds spent waiting for the camera, summed over 30 frames
work_total = 0.0     # seconds spent processing + moving servos, summed over 30 frames
KERNEL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))   # was 11x11 at 640x480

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

def report_camera():
    """Print how much of the sensor the camera is really using (a cropped mode = a narrower view)."""
    try:
        full_w, full_h = pc2.camera_properties["PixelArraySize"]
        x, y, w, h = pc2.capture_metadata()["ScalerCrop"]
        sensor = pc2.camera_configuration().get("sensor", {})
        print(f"camera: sensor mode {sensor.get('output_size')}, using {100 * w / full_w:.0f}% of the sensor width "
              f"and {100 * h / full_h:.0f}% of its height", file=sys.stderr)
        for m in sensor_modes:
            cx, cy, cw, ch = m["crop_limits"]
            full = cw >= 0.95 * full_w and ch >= 0.95 * full_h
            kind = "FULL view" if full else f"CROPPED to {100 * cw / full_w:.0f}% x {100 * ch / full_h:.0f}%"
            print(f"  mode {m['size']}  {m['fps']:.0f} fps  {kind}", file=sys.stderr)
        if h < 0.9 * full_h:
            print("  WARNING: the camera is cropped, so it sees a narrower view than the lens allows. "
                  "Use one of the FULL view modes above.", file=sys.stderr)
        else:
            print("  OK: the full height of the sensor is in use.", file=sys.stderr)
    except Exception as e:
        print("camera check failed:", e, file=sys.stderr)

print("running")

pc2 = Picamera2()
sensor_modes = pc2.sensor_modes      # must be read before the camera starts
pc2.configure(
    pc2.create_preview_configuration(main={"size": (320, 240), "format": "RGB888"},
                                     sensor={"output_size": SENSOR_MODE, "bit_depth": 10},
                                     buffer_count=2, queue=False)   
)
pc2.start()

kit = ServoKit(channels=16)
for ch in CHANNELS:
    kit.servo[ch].set_pulse_width_range(500, 2500)

time.sleep(1)
report_camera()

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
            print(f"fps {30 / (_n - t_fps):.1f}  capture {cap_total / 30 * 1000:.0f} ms  work {work_total / 30 * 1000:.0f} ms", file=sys.stderr)
            t_fps, cap_total, work_total = _n, 0.0, 0.0
        
        _t0 = time.time()
        frame = pc2.capture_array()
        _t1 = time.time()
        cap_total += _t1 - _t0
        
        target = (frame.shape[1] // 2 - 0.4, frame.shape[0] // 2 + 0.85)   # was -0.8 / +1.7 at 640x480
        theta = math.radians((frames * ANGLE_SPEED) % 360)
        offset = (TARGET_RADIUS * math.cos(theta), TARGET_RADIUS * math.sin(theta))
        target = (target[0] + offset[0], target[1] + offset[1])
        
        hsv = frame.copy()
        inrange = hsv.copy()
        blurred = cv2.medianBlur(hsv, 3)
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
                
                cv2.drawContours(display, contours, 0, (0, 0, 255), thickness=5, lineType=cv2.LINE_8)
                cv2.drawMarker(display, center, (0, 0, 255), cv2.MARKER_CROSS, 10, 2, cv2.LINE_4)
                target_px = (int(round(target[0])), int(round(target[1])))   # OpenCV drawing needs ints
                cv2.line(display, center, target_px, (255, 0, 0), 3)
                cv2.drawMarker(display, target_px, (0, 255, 0), cv2.MARKER_STAR, 10, 2, cv2.LINE_4)
                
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
        work_total += time.time() - _t1
except KeyboardInterrupt:
    pass
finally:
    for ch in CHANNELS:
        kit.servo[ch].angle = None
    cv2.destroyAllWindows()
    print("stopped")
