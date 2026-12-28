"""Модульні тести математичної обробки даних (бізнес-логіки) IoT-клієнта."""
import math
import random

import pytest

from deskpick_iot.logic.calibration import assess, corrected_steps, least_squares
from deskpick_iot.logic.filters import DistancePipeline, Kalman1D, MedianFilter, robust_mean
from deskpick_iot.logic.motion import (StepQuantizer, downsample, path_length, plan_move, sample, trapezoid)
from deskpick_iot.logic.picking import estimate_units, pick_height, verify_pick
from deskpick_iot.logic.safety import (Box, IntrusionDetector, MotionRejected, SafetyMonitor, SafetyState,
                                       WorkZone)


# ------------------------------------------------------------------ фільтри
def test_median_filter_removes_single_outlier():
    median = MedianFilter(5)
    values = [median.update(v) for v in (100, 101, 180, 99, 100)]
    assert values[-1] == 100


def test_kalman_reduces_noise_variance():
    rng = random.Random(1)
    raw = [100 + rng.gauss(0, 3) for _ in range(400)]
    kalman = Kalman1D(q=0.01, r=9)
    filtered = [kalman.update(v) for v in raw][50:]
    variance = sum((v - 100) ** 2 for v in filtered) / len(filtered)
    assert variance < 9 / 4


def test_pipeline_rejects_outliers_and_converges():
    rng = random.Random(2)
    pipeline = DistancePipeline(5, 0.5, 9)
    values = [pipeline.update(80 + (60 if i % 13 == 0 else 0) + rng.gauss(0, 1)) for i in range(40)]
    assert abs(values[-1] - 80) < 2


def test_robust_mean_trims_extremes():
    assert robust_mean([10, 10, 10, 10, 200]) == pytest.approx(10)
    with pytest.raises(ValueError):
        robust_mean([])


# ------------------------------------------------------------------ рух
def test_trapezoid_reaches_cruise_speed():
    profile = trapezoid(300, 100, 400)
    assert profile.t_accel == pytest.approx(0.25)
    assert profile.duration == pytest.approx(0.25 * 2 + (300 - 2 * 12.5) / 100)
    assert profile.position(profile.duration) == pytest.approx(300)


def test_triangle_profile_for_short_move():
    profile = trapezoid(10, 100, 400)
    assert profile.v_peak == pytest.approx(math.sqrt(10 * 400))
    assert profile.position(profile.duration / 2) == pytest.approx(5)


def test_plan_move_synchronises_axes_and_respects_axis_limit():
    move = plan_move((0, 0, 100), (200, 100, 100), 100, 400)
    samples = sample(move, 0.01)
    assert samples[-1][1] == pytest.approx((200, 100, 100))
    for (t1, a), (t2, b) in zip(samples, samples[1:]):
        if t2 > t1:
            assert max(abs(b[i] - a[i]) for i in range(3)) / (t2 - t1) <= 100 + 1e-6
    # Час руху визначається довшою віссю (метрика Чебишова).
    assert move.profile.duration == pytest.approx(trapezoid(200, 100, 400).duration)


def test_step_quantizer_has_no_cumulative_error():
    quantizer = StepQuantizer(80.0123)
    total = sum(quantizer.steps_for(0.1) for _ in range(10_000))
    assert abs(total - 80.0123 * 1000) < 1


def test_downsample_keeps_ends_and_limit():
    points = [(i * 0.1, (float(i), 0.0, 0.0)) for i in range(1000)]
    reduced = downsample(points, 50)
    assert len(reduced) <= 50 and reduced[0] == points[0] and reduced[-1] == points[-1]
    assert path_length([p for _, p in points]) == pytest.approx(999)


# ------------------------------------------------------------------ безпека
def test_segment_box_intersection():
    box = Box((100, 100, 0), (150, 150, 120))
    assert box.intersects_segment((0, 125, 50), (300, 125, 50))
    assert not box.intersects_segment((0, 0, 50), (300, 50, 50))


def test_work_zone_rejects_outside_and_keep_out():
    zone = WorkZone((450, 350, 120), 5, [Box((200, 0, 0), (260, 60, 120))])
    zone.check_segment((10, 10, 100), (100, 100, 100))
    with pytest.raises(MotionRejected, match="outside"):
        zone.check_segment((10, 10, 100), (449, 100, 100))
    with pytest.raises(MotionRejected, match="keep_out_0"):
        zone.check_segment((150, 30, 100), (300, 30, 100))


def test_intrusion_detector_confirmation_and_hysteresis():
    detector = IntrusionDetector(25, 15, 3)
    assert not detector.update(10) and not detector.update(10)
    assert detector.update(10)
    assert detector.update(30)       # 30 < 25 + 15 – тривога ще тримається
    assert not detector.update(45)


def test_safety_monitor_requires_hardware_release():
    monitor = SafetyMonitor()
    assert monitor.trip(SafetyState.EMERGENCY_STOP, "button")
    assert not monitor.trip(SafetyState.INTRUSION, "hand")
    assert not monitor.resume(hardware_estop_released=False)
    assert monitor.resume(hardware_estop_released=True) and monitor.can_move


# ------------------------------------------------------------------ відбір
def test_estimate_units_and_confidence():
    estimate = estimate_units(distance_mm=150 - 3 * 12, floor_distance_mm=150, unit_height_mm=12)
    assert estimate.units == 3 and estimate.confidence == 1
    ambiguous = estimate_units(150 - 18, 150, 12)    # рівно 1.5 одиниці
    assert ambiguous.confidence == 0


def test_verify_pick():
    before, after = estimate_units(114, 150, 12), estimate_units(126, 150, 12)
    result = verify_pick(before, after, 1)
    assert result.ok and result.picked == 1
    assert not verify_pick(before, before, 1).ok


def test_pick_height_is_clamped():
    assert pick_height(115, 100, 2) == 17
    assert pick_height(115, 300, 2) == 0


# ------------------------------------------------------------------ калібрування
def test_least_squares_recovers_scale():
    commanded = [35, 105, 175, 245, 385]
    measured = [0.985 * c + 0.4 for c in commanded]
    fit = least_squares(commanded, measured)
    assert fit.scale == pytest.approx(0.985) and fit.offset == pytest.approx(0.4)
    assert fit.rms_mm == pytest.approx(0, abs=1e-9)
    assert corrected_steps(80, fit) == pytest.approx(80 / 0.985, rel=1e-4)


def test_least_squares_needs_two_points():
    with pytest.raises(ValueError):
        least_squares([1], [1])


def test_assess_rejects_bad_fit():
    good = least_squares([0, 100, 200], [0, 99, 198])
    bad = least_squares([0, 100, 200], [0, 80, 160])
    assert assess({"x": good}).accepted
    assert not assess({"x": bad}).accepted
