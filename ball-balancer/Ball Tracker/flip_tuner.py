"""
flip_tuner.py - find and tune the camera direction for the ball balancer.

Run it on the Pi:   python3 flip_tuner.py
Then type commands in the terminal (press Enter after each):
  cal         guided calibration: works out MIRROR_X / MIRROR_Y / ALIGN_OFFSET for you
  x  /  y     toggle MIRROR_X / MIRROR_Y by hand
  o <deg>     set ALIGN_OFFSET, for example:  o 90
  k <value>   set KP          t <value>   set MAX_TILT     d <px>   set DEADBAND
  go / stop   start / stop steering the plate with the ball
  show        print the current settings as lines to paste into ball_tracker.py
  save        write the settings to tuner_config.json
  q           quit
"""
import cv2, math, time, json, threading
import numpy as np
from picamera2 import Picamera2
from adafruit_servokit import ServoKit
from kinematics import servo_angles

CHANNELS = [0, 1, 2]
SERVO_AZ = [90, -30, -150]            # base direction of each servo (same order as CHANNELS)
MIN_BLOB_AREA, MAX_BLOB_AREA = 1500, 10000
BALL_COLOR = np.array([60, 138, 26])  # raw camera colour of the ball
ERRORS = np.array([65, 65, 65])
CONFIG_FILE = "tuner_config.json"

cfg = {"mirror_x": False, "mirror_y": False, "offset": 0.0,
       "kp": 0.03, "max_tilt": 5.0, "deadband": 15.0, "run": False}
latest = {"dx": None, "dy": None, "t": 0.0}
lock = threading.Lock()
quit_flag = threading.Event()


def wrap(a):
    return (a + 180.0) % 360.0 - 180.0


def circmean(vals):
    s = sum(math.sin(math.radians(v)) for v in vals)
    c = sum(math.cos(math.radians(v)) for v in vals)
    return math.degrees(math.atan2(s, c))


def solve_orientation(phis, targets):
    """phis: image angle of the ball over each servo (raw, y up).
    targets: the base direction of those servos.
    Returns (worst error in degrees, mirror_y, offset)."""
    results = []
    for reflect in (False, True):
        ph = [(-p if reflect else p) for p in phis]
        off = circmean([t - p for t, p in zip(targets, ph)])
        err = max(abs(wrap(t - p - off)) for t, p in zip(targets, ph))
        results.append((err, reflect, wrap(off)))
    return min(results)


def plate_command(dx, dy):
    """Same maths as ball_tracker.py. dx: ball right of centre, dy: ball above centre."""
    if cfg["mirror_x"]: dx = -dx
    if cfg["mirror_y"]: dy = -dy
    err = math.hypot(dx, dy)
    if err < cfg["deadband"]:
        return 0.0, 0.0, err
    az = math.degrees(math.atan2(-dy, -dx)) + cfg["offset"]
    return min(cfg["max_tilt"], cfg["kp"] * err), az, err


_OPEN = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))


def find_ball(frame):
    blurred = cv2.medianBlur(frame, 9)
    mask = cv2.inRange(blurred, BALL_COLOR - ERRORS, BALL_COLOR + ERRORS)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, _OPEN)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, _OPEN)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    # contours = [c for c in contours if MIN_BLOB_AREA < cv2.contourArea(c) < MAX_BLOB_AREA]
    if not contours:
        return None
    c = max(contours, key=cv2.contourArea)
    m = cv2.moments(c)
    if m["m00"] == 0:
        return None
    return int(m["m10"] / m["m00"]), int(m["m01"] / m["m00"]), cv2.contourArea(c)


def show_settings():
    print(f"  MIRROR_X = {cfg['mirror_x']}")
    print(f"  MIRROR_Y = {cfg['mirror_y']}")
    print(f"  ALIGN_OFFSET = {cfg['offset']:.0f}")
    print(f"  KP = {cfg['kp']}   MAX_TILT = {cfg['max_tilt']}   DEADBAND = {cfg['deadband']}")
    print(f"  steering the plate: {'ON' if cfg['run'] else 'OFF'}")


def run_calibration():
    cfg["run"] = False
    phis = []
    for ch, az in zip(CHANNELS, SERVO_AZ):
        input(f"\nPut the ball on the plate over the side of the servo on channel {ch} "
              f"(near the edge), then press Enter... ")
        pts = []
        t0 = time.time()
        while time.time() - t0 < 1.5:
            with lock:
                if latest["dx"] is not None and time.time() - latest["t"] < 0.3:
                    pts.append((latest["dx"], latest["dy"]))
            time.sleep(0.05)
        if len(pts) < 5:
            print("The camera didn't see the ball. Type 'cal' to try again.")
            return
        dx = float(np.median([p[0] for p in pts]))
        dy = float(np.median([p[1] for p in pts]))
        if math.hypot(dx, dy) < 40:
            print("The ball is too close to the centre. Put it near the edge. Type 'cal' to retry.")
            return
        phi = math.degrees(math.atan2(dy, dx))
        phis.append(phi)
        print(f"  saw the ball at dx={dx:.0f}, dy={dy:.0f} (image angle {phi:.0f} deg)")
    err, reflect, off = solve_orientation(phis, SERVO_AZ)
    cfg["mirror_x"], cfg["mirror_y"], cfg["offset"] = False, reflect, off
    print("\nResult:")
    show_settings()
    print(f"  (worst fit error {err:.0f} deg)")
    if err > 25:
        print("  The fit is poor. Check the ball was over the right servos, or run 'cal' again.")


def command_loop():
    print(__doc__)
    while not quit_flag.is_set():
        try:
            parts = input("> ").strip().split()
        except EOFError:
            break
        if not parts:
            continue
        c = parts[0].lower()
        try:
            if c == "cal": run_calibration()
            elif c == "x": cfg["mirror_x"] = not cfg["mirror_x"]; show_settings()
            elif c == "y": cfg["mirror_y"] = not cfg["mirror_y"]; show_settings()
            elif c == "o": cfg["offset"] = float(parts[1]); show_settings()
            elif c == "k": cfg["kp"] = float(parts[1]); show_settings()
            elif c == "t": cfg["max_tilt"] = float(parts[1]); show_settings()
            elif c == "d": cfg["deadband"] = float(parts[1]); show_settings()
            elif c == "go": cfg["run"] = True; show_settings()
            elif c == "stop": cfg["run"] = False; show_settings()
            elif c == "show": show_settings()
            elif c == "save":
                json.dump(cfg, open(CONFIG_FILE, "w"), indent=2); print("saved to", CONFIG_FILE)
            elif c in ("q", "quit"): quit_flag.set()
            else: print("unknown command")
        except (IndexError, ValueError):
            print("that command needs a number, for example:  o 90")


def main():
    pc2 = Picamera2()
    pc2.configure(pc2.create_preview_configuration(main={"size": (640, 480), "format": "RGB888"}))
    pc2.start()
    kit = ServoKit(channels=16)
    for ch in CHANNELS:
        kit.servo[ch].set_pulse_width_range(500, 2500)

    def move(angles):
        for i, ch in enumerate(CHANNELS):
            kit.servo[ch].angle = angles[i]

    time.sleep(1)
    move(servo_angles(0, 0))
    threading.Thread(target=command_loop, daemon=True).start()

    n, was_running = 0, False
    try:
        while not quit_flag.is_set():
            frame = pc2.capture_array()
            h, w = frame.shape[:2]
            display = frame.copy()
            cv2.drawMarker(display, (w // 2, h // 2), (0, 255, 0), cv2.MARKER_STAR, 20, 3)
            ball = find_ball(frame)

            if cfg["run"] != was_running and not cfg["run"]:
                move(servo_angles(0, 0))          # 'stop' levels the plate
            was_running = cfg["run"]

            if ball is None:
                with lock:
                    latest["dx"] = None
                if cfg["run"]:
                    move(servo_angles(0, 0))
            else:
                cx, cy, _ = ball
                dx, dy = cx - w // 2, h // 2 - cy
                with lock:
                    latest.update(dx=dx, dy=dy, t=time.time())
                cv2.drawMarker(display, (cx, cy), (0, 0, 255), cv2.MARKER_CROSS, 20, 3)
                cv2.line(display, (cx, cy), (w // 2, h // 2), (255, 0, 0), 3)
                if cfg["run"]:
                    tilt, az, _ = plate_command(dx, dy)
                    try:
                        move(servo_angles(tilt, az))
                    except ValueError:
                        move(servo_angles(0, 0))

            n += 1
            if n % 3 == 0:
                label = (f"MX={cfg['mirror_x']} MY={cfg['mirror_y']} OFF={cfg['offset']:.0f} "
                         f"{'RUN' if cfg['run'] else 'HOLD'}")
                cv2.putText(display, label, (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
                cv2.imwrite("Frame.jpg", display)
    finally:
        for ch in CHANNELS:
            kit.servo[ch].angle = None


if __name__ == "__main__":
    main()