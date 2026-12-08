"""
auto_cal.py - find MIRROR_X / MIRROR_Y / ALIGN_OFFSET by watching which way the ball rolls.

Run it on the Pi:   python3 auto_cal.py

What it does: the plate starts level. For each direction in turn (az 0, 180, 90, 270, twice) you put the
ball near the middle of the plate, take your hand away and press Enter. The script tilts the plate a few
degrees toward that direction for under a second, watches how the ball accelerates in the camera image,
then levels the plate again. From the four directions it works out how the camera image relates to the
plate, and prints the three settings for ball_tracker.py. Pairs of opposite directions are subtracted,
so a plate that is slightly off-level does not spoil the result.

At the prompts:   Enter = go     s = skip this one     q = quit
"""
import json, math, os, re, sys, time
import cv2
import numpy as np
from picamera2 import Picamera2
from adafruit_servokit import ServoKit
from kinematics import servo_angles

CHANNELS = [0, 1, 2]
BALL_COLOR = np.array([60, 138, 26])      # same ball color as ball_tracker.py
ERRORS = np.array([65, 65, 65])
MIN_AREA, MAX_AREA = 1000, 8000           # loose on purpose: a partly visible ball still counts
SENSOR_MODE = (2304, 1296)                # full-view camera mode, same as ball_tracker.py
KERNEL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))

TILT = 3.5                                # degrees of tilt used for each push
STOP_PX = 50                              # level the plate again once the ball has moved this far
MAX_T = 0.9                               # ... or after this many seconds
START_BOX = (70, 50)                      # the ball must start within +-70 px sideways and +-50 px up/down of the center
EDGE_BOX = (125, 100)                     # level the plate early if the ball gets this far out (it is about to leave the view)
AZS = [0, 180, 90, 270]                   # directions to push toward (plate frame; 90 = toward channel 0's servo)
ROUNDS = 2                                # how many times to go through AZS
BALL_MM = 40.0                            # ping-pong ball diameter
ROLL_FACTOR = 0.6                         # hollow ball: acceleration = 0.6 * g * sin(tilt)

HERE = os.path.dirname(os.path.abspath(__file__))


def wrap(a):
    """Angle in degrees, wrapped to (-180, 180]."""
    a = (a + 180.0) % 360.0 - 180.0
    return 180.0 if a == -180.0 else a


def find_ball(frame):
    """Return (dx, dy, area): ball offset from the target in pixels (x right, y UP), or None."""
    blurred = cv2.medianBlur(frame, 3)
    mask = cv2.inRange(blurred, BALL_COLOR - ERRORS, BALL_COLOR + ERRORS)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, KERNEL)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, KERNEL)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    best = None
    for c in contours:
        a = cv2.contourArea(c)
        if MIN_AREA < a < MAX_AREA and (best is None or a > best[0]):
            best = (a, c)
    if best is None:
        return None
    m = cv2.moments(best[1])
    if m["m00"] == 0:
        return None
    h, w = frame.shape[:2]
    tx, ty = w // 2 - 0.4, h // 2 + 0.85          # same target point as ball_tracker.py
    return m["m10"] / m["m00"] - tx, ty - m["m01"] / m["m00"], best[0]


def fit_accel(ts, xs, ys):
    """Least-squares fit of p(t) = c + v*t + a*t^2/2 on each axis. Returns the acceleration (ax, ay) in px/s^2."""
    t = np.array(ts)
    A = np.stack([np.ones_like(t), t, 0.5 * t ** 2], axis=1)
    cx = np.linalg.lstsq(A, np.array(xs), rcond=None)[0]
    cy = np.linalg.lstsq(A, np.array(ys), rcond=None)[0]
    return np.array([cx[2], cy[2]])


def solve_mapping(acc):
    """acc: {az: acceleration vector in the image (x right, y up)} for az 0, 90, 180, 270.
    Returns a dict with the settings for ball_tracker.py plus quality numbers."""
    m1 = (acc[0] - acc[180]) / 2.0                # image direction the ball rolls when the plate slopes toward az 0
    m2 = (acc[90] - acc[270]) / 2.0               # ... toward az 90
    bias = (acc[0] + acc[180] + acc[90] + acc[270]) / 4.0     # constant push that is there whatever we command
    theta = math.degrees(math.atan2(m1[1], m1[0]))
    det = m1[0] * m2[1] - m1[1] * m2[0]
    mirror_y = det < 0
    offset = wrap(theta if mirror_y else -theta)
    n1, n2 = np.linalg.norm(m1), np.linalg.norm(m2)
    cosang = float(m1 @ m2) / max(n1 * n2, 1e-9)
    return {"mirror_x": False, "mirror_y": bool(mirror_y), "offset": offset,
            "m1": m1, "m2": m2, "bias": bias, "theta": theta,
            "ratio": n1 / max(n2, 1e-9), "angle_between": math.degrees(math.acos(max(-1.0, min(1.0, cosang))))}


def current_settings():
    """Read MIRROR_X / MIRROR_Y / ALIGN_OFFSET as they are now in ball_tracker.py (None if not found)."""
    try:
        s = open(os.path.join(HERE, "ball_tracker.py")).read()
    except OSError:
        return None
    out = {}
    for name in ("MIRROR_X", "MIRROR_Y", "ALIGN_OFFSET"):
        m = re.search(rf"(?m)^{name}\s*=\s*([^\s#]+)", s)
        out[name] = m.group(1) if m else "?"
    return out


def apply_to_tracker(mirror_y, offset):
    path = os.path.join(HERE, "ball_tracker.py")
    s = open(path).read()
    subs = [(r"(?m)^MIRROR_X\s*=.*$", "MIRROR_X = False"),
            (r"(?m)^MIRROR_Y\s*=.*$", f"MIRROR_Y = {mirror_y}"),
            (r"(?m)^ALIGN_OFFSET\s*=.*$", f"ALIGN_OFFSET = {offset}   # from auto_cal.py")]
    for pat, new in subs:
        s, n = re.subn(pat, lambda m, new=new: new, s)
        if n != 1:
            print(f"Could not find exactly one line matching {pat} in ball_tracker.py. Nothing was changed.")
            return
    os.makedirs(os.path.join(HERE, "Backups"), exist_ok=True)
    backup = os.path.join(HERE, "Backups", "ball_tracker.before_autocal.py")
    with open(path) as f_old, open(backup, "w") as f_bak:
        f_bak.write(f_old.read())
    with open(path, "w") as f:
        f.write(s)
    print(f"ball_tracker.py updated (the old version is saved as {backup}).")


def main():
    pc2 = Picamera2()
    pc2.configure(pc2.create_preview_configuration(
        main={"size": (320, 240), "format": "RGB888"},
        sensor={"output_size": SENSOR_MODE, "bit_depth": 10},
        buffer_count=2, queue=False))
    pc2.start()
    kit = ServoKit(channels=16)
    for ch in CHANNELS:
        kit.servo[ch].set_pulse_width_range(500, 2500)

    def move(angles):
        for i, ch in enumerate(CHANNELS):
            kit.servo[ch].angle = angles[i]

    def grab():
        frame = pc2.capture_array()
        return time.time(), find_ball(frame)

    def wait_ready(max_s=8.0):
        """Wait until the ball has been seen in 5 frames in a row without jumping (i.e. your hand is away).
        It does NOT need to be standing still: a plate that is slightly off-level makes the ball drift, and
        the fit below measures that drift and removes it. Returns the last position, or None."""
        pts, t0 = [], time.time()
        while time.time() - t0 < max_s:
            _, b = grab()
            if b is None:
                pts = []
                continue
            if pts and math.hypot(b[0] - pts[-1][0], b[1] - pts[-1][1]) > 12:
                pts = []                              # it jumped: probably still being moved by hand
            pts = (pts + [(b[0], b[1])])[-5:]
            if len(pts) == 5:
                return pts[-1]
        return None

    def trial(az):
        move(servo_angles(0, 0))
        p0 = wait_ready()
        if p0 is None:
            return None, "I can't see the ball. Is it on the plate and in view of the camera?"
        if abs(p0[0]) > START_BOX[0] or abs(p0[1]) > START_BOX[1]:
            side = ("right" if p0[0] > 0 else "left") if abs(p0[0]) > START_BOX[0] else ("up" if p0[1] > 0 else "down")
            return None, (f"The ball is at ({p0[0]:.0f}, {p0[1]:.0f}) px from the center of the camera view. "
                          f"It needs to be within +-{START_BOX[0]} px sideways and +-{START_BOX[1]} px up/down "
                          f"(about 4 cm by 3 cm). Move it toward the {'left' if side == 'right' else 'right' if side == 'left' else 'bottom' if side == 'up' else 'top'} "
                          f"of the view.")
        t0 = time.time()
        move(servo_angles(TILT, az))
        ts, xs, ys, areas, misses = [], [], [], [], 0
        while True:
            t, b = grab()
            if t - t0 > MAX_T:
                break
            if b is None:
                misses += 1
                if misses >= 2:
                    break
                continue
            ts.append(t - t0); xs.append(b[0]); ys.append(b[1]); areas.append(b[2])
            if (math.hypot(b[0] - p0[0], b[1] - p0[1]) > STOP_PX
                    or abs(b[0]) > EDGE_BOX[0] or abs(b[1]) > EDGE_BOX[1]):
                break
        move(servo_angles(0, 0))
        if len(ts) < 5:
            return None, f"only {len(ts)} camera frames were usable (need 5). Try again."
        moved = math.hypot(xs[-1] - p0[0], ys[-1] - p0[1])
        if moved < 8:
            return None, f"the ball barely moved ({moved:.0f} px). Is it stuck, or is the plate not tilting?"
        a = fit_accel(ts, xs, ys)
        print(f"  ball moved {moved:.0f} px in {ts[-1]:.2f} s ({len(ts)} frames); "
              f"acceleration ({a[0]:.0f}, {a[1]:.0f}) px/s^2")
        return (a, float(np.median(areas))), None

    results, areas_all = {az: [] for az in AZS}, []
    total, k = len(AZS) * ROUNDS, 0
    print(__doc__)
    try:
        move(servo_angles(0, 0))
        quit_now = False
        for rnd in range(ROUNDS):
            for az in AZS:
                k += 1
                while True:
                    ans = input(f"\nTrial {k} of {total}: plate will slope toward az {az}.\n"
                                f"  Put the ball near the middle of the plate, take your hand away, press Enter... ").strip().lower()
                    if ans == "q":
                        quit_now = True
                        break
                    if ans == "s":
                        break
                    out, err = trial(az)
                    if err:
                        print("  Problem:", err)
                        continue
                    results[az].append(out[0]); areas_all.append(out[1])
                    break
                if quit_now:
                    break
            if quit_now:
                break

        if any(len(v) == 0 for v in results.values()):
            print("\nI need at least one good trial for each of the four directions. Run the script again.")
            return
        acc = {az: np.mean(v, axis=0) for az, v in results.items()}
        r = solve_mapping(acc)

        px_per_mm = 2 * math.sqrt(float(np.median(areas_all)) / math.pi) / BALL_MM
        k_acc = ROLL_FACTOR * 9.81 * 1000 * px_per_mm          # px/s^2 per unit sin(tilt)
        tilt_eff = math.degrees(math.asin(min(1.0, 0.5 * (np.linalg.norm(r["m1"]) + np.linalg.norm(r["m2"])) / k_acc)))
        bias_tilt = math.degrees(math.asin(min(1.0, np.linalg.norm(r["bias"]) / k_acc)))

        print("\n================ RESULT ================")
        print(f"  MIRROR_X = False")
        print(f"  MIRROR_Y = {r['mirror_y']}")
        print(f"  ALIGN_OFFSET = {r['offset']:.0f}")
        cur = current_settings()
        if cur:
            print(f"  (ball_tracker.py now has MIRROR_X = {cur['MIRROR_X']}, MIRROR_Y = {cur['MIRROR_Y']}, "
                  f"ALIGN_OFFSET = {cur['ALIGN_OFFSET']})")
        good = 0.6 < r["ratio"] < 1.67 and 65 < r["angle_between"] < 115
        print(f"\n  Quality: the two directions are {r['angle_between']:.0f} deg apart (should be about 90) and "
              f"their strengths differ by x{r['ratio']:.2f} (should be about 1).")
        print("  " + ("This looks consistent." if good else
                      "WARNING: this is not consistent. Check the ball was near the middle and still, then run it again."))
        print(f"  Rough check of the plate: a command of {TILT:.0f} deg looks like about {tilt_eff:.1f} deg of real tilt "
              f"(assumes a 40 mm hollow ball).")
        if bias_tilt >= 0.3:
            u = np.linalg.solve(np.array([[r["m1"][0], r["m2"][0]], [r["m1"][1], r["m2"][1]]]), r["bias"])
            az_low = math.degrees(math.atan2(u[1], u[0]))
            print(f"  Plate level: with no command it is about {bias_tilt:.1f} deg low toward plate az {az_low:.0f}. "
                  f"Tilting it {bias_tilt:.1f} deg toward az {wrap(az_low + 180):.0f} would level it.")
        json.dump({"mirror_x": False, "mirror_y": r["mirror_y"], "offset": round(r["offset"], 1),
                   "quality_ok": bool(good), "tilt_effective_deg": round(tilt_eff, 2),
                   "bias_tilt_deg": round(bias_tilt, 2)},
                  open(os.path.join(HERE, "auto_cal_result.json"), "w"), indent=2)
        print("  (saved to auto_cal_result.json)")

        if good and input("\nWrite these three settings into ball_tracker.py now? (y/n) ").strip().lower() == "y":
            apply_to_tracker(r["mirror_y"], int(round(r["offset"])))
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        try:
            move(servo_angles(0, 0))
            time.sleep(0.3)
        except Exception:
            pass
        for ch in CHANNELS:
            kit.servo[ch].angle = None
        print("servos released (the plate is limp now)")


if __name__ == "__main__":
    main()
