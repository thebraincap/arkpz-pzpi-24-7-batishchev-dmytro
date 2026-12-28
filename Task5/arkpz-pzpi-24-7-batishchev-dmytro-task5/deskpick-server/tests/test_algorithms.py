"""Модульні тести математичних методів бізнес-логіки (без БД)."""
from datetime import datetime, timedelta, timezone

import pytest

from app.models.enums import UnitSystem
from app.services.analytics import abc_classes
from app.services.certificates import certificate_status
from app.services.formatting import Formatter, convert_length, convert_mass
from app.services.packing import ItemTooHeavyError, PickLine, first_fit_decreasing, lower_bound
from app.services.routing import nearest_neighbour, optimize_route, route_time_s, travel_time_s
from app.services.scoring import age_component, priority_component, score_order, urgency_component
from app.services.settings import SystemSettings

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


def test_priority_component_normalizes_range():
    assert [priority_component(p) for p in (1, 3, 5)] == [0.0, 0.5, 1.0]


def test_urgency_grows_as_deadline_approaches():
    far, _ = urgency_component(NOW + timedelta(hours=5), NOW, 60, 1800)
    near, _ = urgency_component(NOW + timedelta(minutes=10), NOW, 60, 1800)
    overdue, slack = urgency_component(NOW - timedelta(minutes=1), NOW, 60, 1800)
    assert far < near < overdue == 1.0
    assert slack < 0
    assert urgency_component(None, NOW, 60, 1800) == (0.0, None)


def test_age_component_saturates():
    assert age_component(NOW - timedelta(minutes=30), NOW, 3600) == 0.5
    assert age_component(NOW - timedelta(hours=3), NOW, 3600) == 1.0


def test_old_low_priority_order_overtakes_new_one():
    config = SystemSettings()
    fresh = score_order(3, None, NOW, NOW, 60, config)
    old = score_order(2, None, NOW - timedelta(hours=2), NOW, 60, config)
    assert old.score > fresh.score  # «старіння» запобігає голодуванню


def test_settings_reject_weights_not_summing_to_one():
    with pytest.raises(ValueError):
        SystemSettings(queue_weight_priority=0.9)


def test_ffd_respects_capacity_and_splits_lines():
    lines = [PickLine("a", 80, 5), PickLine("b", 25, 4), PickLine("c", 150, 1)]
    trips = first_fit_decreasing(lines, 200)
    assert all(t.load_g <= 200 for t in trips)
    assert sum(q for t in trips for k, q in t.lines if k == "a") == 5
    assert len(trips) >= lower_bound(lines, 200) == 4


def test_ffd_rejects_unit_heavier_than_payload():
    with pytest.raises(ItemTooHeavyError):
        first_fit_decreasing([PickLine("x", 250, 1)], 200)


def test_chebyshev_travel_time():
    assert travel_time_s((0, 0), (300, 100), 100) == 3.0


def test_two_opt_never_worse_than_nearest_neighbour():
    start = (0.0, 0.0)
    points = [(35.0, 315.0), (385.0, 35.0), (35.0, 35.0), (385.0, 315.0), (210.0, 175.0), (105.0, 245.0)]
    nn = nearest_neighbour(start, points, 100)
    plan = optimize_route(start, points, 100)
    assert sorted(plan.order) == list(range(len(points)))
    assert plan.travel_time_s <= route_time_s(start, points, nn, 100) + 1e-9
    assert plan.travel_time_s <= plan.baseline_time_s


def test_abc_classification_pareto():
    ranked = abc_classes({1: 700, 2: 150, 3: 100, 4: 50, 5: 0})
    classes = {pid: cls for pid, _, _, _, cls in ranked}
    assert classes == {1: "A", 2: "B", 3: "B", 4: "C", 5: "C"}
    assert ranked[-1][3] == 1.0


def test_unit_conversion_and_localized_format():
    assert convert_mass(453.59237, UnitSystem.IMPERIAL) == (1.0, "lb")
    assert convert_length(25.4, UnitSystem.IMPERIAL) == (1.0, "in")
    assert convert_mass(1500, UnitSystem.METRIC) == (1.5, "kg")
    uk = Formatter("uk", "Europe/Kyiv", UnitSystem.METRIC)
    en = Formatter("en", "America/New_York", UnitSystem.IMPERIAL)
    assert uk.number(1234.5) == "1\xa0234,5"
    assert en.number(1234.5) == "1,234.5"
    assert "14:00" in uk.datetime(NOW)          # UTC+2 взимку
    assert "7:00" in en.datetime(NOW)           # UTC−5


def test_certificate_status_thresholds():
    start = NOW - timedelta(days=100)
    assert certificate_status(start, NOW + timedelta(days=200), 30, NOW)[0] == "valid"
    assert certificate_status(start, NOW + timedelta(days=10), 30, NOW) == ("expiring", 10)
    assert certificate_status(start, NOW - timedelta(days=1), 30, NOW)[0] == "expired"
