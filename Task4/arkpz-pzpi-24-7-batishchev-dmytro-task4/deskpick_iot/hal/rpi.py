"""Драйвери Raspberry Pi: крокові двигуни (STEP/DIR), кінцеві вимикачі, кнопка аварійної
зупинки, датчик відстані VL53L0X (I²C), камера (picamera2 + OpenCV), вакуумний захоплювач і
сервопривід лотка. Бібліотеки обладнання імпортуються лише під час створення об'єкта, тому
решта коду запускається на будь-якому комп'ютері.
"""
import time
from pathlib import Path

from deskpick_iot.hal.base import CameraFrame, Hardware
from deskpick_iot.logic.motion import StepQuantizer, Vector

# Призначення виводів GPIO (нумерація BCM).
PINS = {"x_step": 17, "x_dir": 27, "y_step": 22, "y_dir": 23, "z_step": 24, "z_dir": 25,
        "x_limit": 5, "y_limit": 6, "z_limit": 13, "estop": 19, "pump": 26, "valve": 16,
        "vacuum_ok": 20, "tray_servo": 12, "enable": 21}
MM_PER_PIXEL = 0.12
HOMING_SPEED_MM_S = 15.0


class RaspberryPiHardware(Hardware):
    """Реалізація HAL для Raspberry Pi 4/5."""

    def __init__(self, steps_per_mm: dict[str, float], **_: object) -> None:
        from gpiozero import AngularServo, Button, DigitalInputDevice, DigitalOutputDevice  # noqa: PLC0415
        import board  # noqa: PLC0415
        import busio  # noqa: PLC0415
        import adafruit_vl53l0x  # noqa: PLC0415

        self.steps_per_mm = dict(steps_per_mm)
        self.quantizers = {a: StepQuantizer(v) for a, v in steps_per_mm.items()}
        self.step = {a: DigitalOutputDevice(PINS[f"{a}_step"]) for a in "xyz"}
        self.direction = {a: DigitalOutputDevice(PINS[f"{a}_dir"]) for a in "xyz"}
        self.limits = {a: Button(PINS[f"{a}_limit"], pull_up=True) for a in "xyz"}
        self.estop = Button(PINS["estop"], pull_up=True)
        self.enable = DigitalOutputDevice(PINS["enable"], active_high=False, initial_value=True)
        self.pump = DigitalOutputDevice(PINS["pump"])
        self.valve = DigitalOutputDevice(PINS["valve"])
        self.vacuum_ok = DigitalInputDevice(PINS["vacuum_ok"])
        self.tray = AngularServo(PINS["tray_servo"], min_angle=0, max_angle=90)
        self.sensor = adafruit_vl53l0x.VL53L0X(busio.I2C(board.SCL, board.SDA))
        self.sensor.measurement_timing_budget = 33000
        self.position: Vector = (0.0, 0.0, 0.0)
        self._camera = None
        self._triggered: str | None = None

    # ---------------------------------------------------------------- рух
    def move_to(self, target: Vector, duration_s: float) -> None:
        """Видає імпульси STEP для трьох осей рівномірно протягом duration_s (алгоритм DDA)."""
        for axis, quantizer in self.quantizers.items():   # кроки/мм могли змінитися після калібрування
            quantizer.steps_per_mm = self.steps_per_mm[axis]
        counts = {a: self.quantizers[a].steps_for(t - p) for a, t, p in zip("xyz", target, self.position)}
        for axis, count in counts.items():
            self.direction[axis].value = count >= 0
        total = max(abs(c) for c in counts.values())
        if total == 0:
            time.sleep(duration_s)
            self.position = target
            return
        period = duration_s / total
        accumulators = dict.fromkeys(counts, 0)
        for _ in range(total):
            if self.estop.is_pressed:
                self.enable.off()
                return
            for axis, count in counts.items():
                accumulators[axis] += abs(count)
                if accumulators[axis] >= total:
                    accumulators[axis] -= total
                    if self.limits[axis].is_pressed and count < 0:
                        self._triggered = axis
                        return
                    self.step[axis].blink(on_time=2e-6, off_time=2e-6, n=1, background=False)
            time.sleep(max(0.0, period - 1e-5))
        self.position = target

    def home(self) -> Vector:
        """Почергово для Z, X, Y рухається до кінцевого вимикача з малою швидкістю."""
        for axis in "zxy":
            self.direction[axis].off()
            delay = 1 / (HOMING_SPEED_MM_S * self.steps_per_mm[axis])
            while not self.limits[axis].is_pressed:
                self.step[axis].blink(on_time=2e-6, off_time=2e-6, n=1, background=False)
                time.sleep(delay)
            self.quantizers[axis] = StepQuantizer(self.steps_per_mm[axis])
        self.position = (0.0, 0.0, 0.0)
        self._triggered = None
        return self.position

    def limit_triggered(self) -> str | None:
        return self._triggered

    def estop_pressed(self) -> bool:
        return self.estop.is_pressed

    # ---------------------------------------------------------------- датчики
    def read_distance_mm(self) -> float:
        return float(self.sensor.range)

    def capture(self) -> CameraFrame:
        """Кадр з камери; QR-мітка розпізнається детектором OpenCV."""
        import cv2  # noqa: PLC0415
        if self._camera is None:
            from picamera2 import Picamera2  # noqa: PLC0415
            self._camera = Picamera2()
            self._camera.configure(self._camera.create_still_configuration(main={"size": (1280, 960)}))
            self._camera.start()
        frame = self._camera.capture_array()
        text, corners, _ = cv2.QRCodeDetector().detectAndDecode(frame)
        ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if not text or corners is None:
            return CameraFrame(None, jpeg=jpeg.tobytes() if ok else None)
        cx, cy = corners[0].mean(axis=0)
        h, w = frame.shape[:2]
        return CameraFrame(text, round((cx - w / 2) * MM_PER_PIXEL, 2), round((cy - h / 2) * MM_PER_PIXEL, 2),
                           jpeg.tobytes() if ok else None)

    def cpu_temperature_c(self) -> float | None:
        path = Path("/sys/class/thermal/thermal_zone0/temp")
        return round(int(path.read_text()) / 1000, 1) if path.exists() else None

    # ---------------------------------------------------------------- захоплювач і лоток
    def grip(self) -> bool:
        self.valve.off()
        self.pump.on()
        time.sleep(0.4)
        return bool(self.vacuum_ok.value)

    def drop_to_tray(self) -> None:
        self.pump.off()
        self.valve.on()
        time.sleep(0.2)
        self.valve.off()

    def unload_tray(self) -> None:
        self.tray.angle = 90
        time.sleep(0.8)
        self.tray.angle = 0

    def close(self) -> None:
        self.enable.off()
        self.pump.off()
        if self._camera is not None:
            self._camera.stop()
