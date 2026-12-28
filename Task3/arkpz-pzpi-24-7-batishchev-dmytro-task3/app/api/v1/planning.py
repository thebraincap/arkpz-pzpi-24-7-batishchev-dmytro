"""Маршрути бізнес-логіки: черга, планування рейсів, аналітика та пояснення LLM."""
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.api.deps import CurrentUser, DbSession, Locale, ManagerUser
from app.models.enums import UnitSystem
from app.repositories.audit import write_audit
from app.repositories.orders import OrderRepository
from app.repositories.robots import RobotRepository
from app.repositories.tasks import TaskRepository
from app.repositories.warehouses import WarehouseRepository
from app.schemas.common import validate_time_zone
from app.schemas.planning import (AbcItemRead, AbcReport, ExplanationRead, KpiRead, LocaleInfo, PlanRead,
                                  PlanRequest, QueueEntryRead, RobotUtilizationRead, ScoreRead, SlottingRead)
from app.schemas.tasks import TaskRead
from app.services.analytics import AnalyticsService
from app.services.explanations import Explainer, failure_facts, shortage_facts
from app.services.formatting import BABEL_LOCALES, TEXT_DIRECTION, Formatter
from app.services.planner import PlanningService, PlanResult
from app.services.settings import load_settings

router = APIRouter(tags=["Planning & analytics"])

UnitsQuery = Annotated[UnitSystem | None, Query(description="metric або imperial; за замовчуванням – з профілю")]
TimeZoneQuery = Annotated[str | None, Query(alias="tz", description="IANA, напр. Europe/Kyiv; за замовчуванням – з профілю")]


def _formatter(user, locale: str, units: UnitSystem | None, time_zone: str | None) -> Formatter:
    """Створює форматувальник за налаштуваннями користувача з можливістю перевизначення."""
    zone = validate_time_zone(time_zone) or user.time_zone
    return Formatter(locale, zone, units or user.unit_system)


def _plan_response(result: PlanResult, fmt: Formatter) -> PlanRead:
    """Перетворює результат планування на схему відповіді."""
    saving = (1 - result.optimized_travel_s / result.baseline_travel_s) if result.baseline_travel_s else 0.0
    return PlanRead(
        order_id=result.order.id, robot_id=result.robot.id if result.robot else None,
        trips=len(result.tasks), lower_bound_trips=result.lower_bound_trips,
        total_distance_mm=result.total_distance_mm, total_duration_s=result.total_duration_s,
        baseline_travel_s=result.baseline_travel_s, optimized_travel_s=result.optimized_travel_s,
        travel_saving_pct=round(saving * 100, 1),
        display={"total_distance": fmt.length(result.total_distance_mm),
                 "total_duration": fmt.duration(result.total_duration_s),
                 "payload": ", ".join(fmt.mass(t.payload_g or 0) for t in result.tasks)},
        tasks=[TaskRead.model_validate(task) for task in result.tasks])


# ---------------------------------------------------------------- черга та планування
@router.get("/warehouses/{warehouse_id}/queue", response_model=list[QueueEntryRead],
            summary="Черга замовлень з оцінкою пріоритету")
def get_queue(warehouse_id: int, user: CurrentUser, db: DbSession, locale: Locale,
              time_zone: TimeZoneQuery = None) -> list[QueueEntryRead]:
    """Обчислює S = w1·P + w2·U + w3·A для незапланованих замовлень і повертає їх у порядку обробки."""
    WarehouseRepository(db).get(warehouse_id)
    fmt = _formatter(user, locale, None, time_zone)
    entries = PlanningService(db).queue(warehouse_id)
    return [QueueEntryRead(position=index, order_id=e.order.id, external_ref=e.order.external_ref,
                           priority=e.order.priority, deadline_at=e.order.deadline_at,
                           deadline_local=fmt.datetime(e.order.deadline_at), status=e.order.status,
                           stock_ok=e.stock_ok, missing=e.missing,
                           components=ScoreRead(**e.breakdown.__dict__))
            for index, e in enumerate(entries, start=1)]


@router.post("/orders/{order_id}/plan", response_model=PlanRead, status_code=status.HTTP_201_CREATED,
             summary="Планування замовлення (рейси, маршрут, робот)")
def plan_order(order_id: int, data: PlanRequest, user: ManagerUser, db: DbSession, locale: Locale) -> PlanRead:
    """Резервує товар, ділить відбір на рейси (FFD), оптимізує маршрут (NN + 2-opt) і призначає робота."""
    order = OrderRepository(db).get(order_id)
    robot = RobotRepository(db).get(data.robot_id) if data.robot_id is not None else None
    result = PlanningService(db).plan_order(order, user, robot)
    write_audit(db, user, "plan", "order", order_id,
                {"tasks": [t.id for t in result.tasks], "robot_id": result.robot.id if result.robot else None})
    return _plan_response(result, _formatter(user, locale, None, None))


@router.post("/warehouses/{warehouse_id}/plan-next", response_model=PlanRead,
             responses={204: {"description": "Немає замовлень, готових до планування"}},
             summary="Планування наступного замовлення з черги")
def plan_next(warehouse_id: int, user: ManagerUser, db: DbSession, locale: Locale) -> PlanRead | Response:
    """Обирає замовлення з найвищою оцінкою, для якого достатньо залишків, і планує його."""
    WarehouseRepository(db).get(warehouse_id)
    result = PlanningService(db).plan_next(warehouse_id, user)
    if result is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    write_audit(db, user, "plan", "order", result.order.id, {"tasks": [t.id for t in result.tasks]})
    return _plan_response(result, _formatter(user, locale, None, None))


# ---------------------------------------------------------------- пояснення (LLM)
@router.post("/orders/{order_id}/explain-shortage", response_model=ExplanationRead,
             summary="Пояснення нестачі товару (LLM)")
def explain_shortage(order_id: int, user: ManagerUser, db: DbSession, locale: Locale) -> ExplanationRead:
    """Збирає факти про залишки й резерви та формує пояснення мовою запиту."""
    order = OrderRepository(db).get(order_id)
    explanation = Explainer(load_settings(db)).explain(shortage_facts(db, order), locale)
    return ExplanationRead(**explanation.__dict__)


@router.post("/executions/{execution_id}/explain", response_model=ExplanationRead,
             summary="Пояснення невдалого комплектування (LLM)")
def explain_execution(execution_id: int, user: ManagerUser, db: DbSession, locale: Locale) -> ExplanationRead:
    """Аналізує код помилки, події безпеки, телеметрію й розбіжності; зберігає пояснення в архіві."""
    execution = TaskRepository(db).get_execution(execution_id)
    explanation = Explainer(load_settings(db)).explain(failure_facts(db, execution), locale)
    execution.explanation = explanation.text
    db.commit()
    return ExplanationRead(**explanation.__dict__)


# ---------------------------------------------------------------- аналітика
@router.get("/warehouses/{warehouse_id}/kpi", response_model=KpiRead, summary="Ключові показники (KPI)")
def get_kpi(warehouse_id: int, user: CurrentUser, db: DbSession, locale: Locale,
            period_from: Annotated[datetime | None, Query(alias="from")] = None,
            period_to: Annotated[datetime | None, Query(alias="to")] = None,
            units: UnitsQuery = None, time_zone: TimeZoneQuery = None) -> KpiRead:
    """Пропускна здатність, тривалість циклу, частка вчасних замовлень і помилок, завантаженість роботів."""
    warehouse = WarehouseRepository(db).get(warehouse_id)
    report = AnalyticsService(db).kpi(warehouse, period_from, period_to)
    fmt = _formatter(user, locale, units, time_zone)
    data = {k: v for k, v in report.__dict__.items() if k != "robots"}
    return KpiRead(
        warehouse_id=warehouse_id, **data,
        robots=[RobotUtilizationRead(**r.__dict__) for r in report.robots],
        locale=locale, time_zone=str(fmt.zone), unit_system=fmt.units.value,
        display={"period_from": fmt.datetime(report.period_from), "period_to": fmt.datetime(report.period_to),
                 "throughput": f"{fmt.number(report.throughput_per_hour, 2)} / h",
                 "average_cycle": fmt.duration(report.average_cycle_s),
                 "on_time_rate": fmt.percent(report.on_time_rate),
                 "error_rate": fmt.percent(report.error_rate),
                 "picked_mass": fmt.mass(report.picked_mass_g),
                 "route_efficiency": fmt.percent(report.route_efficiency)})


@router.get("/warehouses/{warehouse_id}/abc-analysis", response_model=AbcReport,
            summary="ABC-аналіз і рекомендації розміщення")
def get_abc(warehouse_id: int, user: CurrentUser, db: DbSession,
            period_from: Annotated[datetime | None, Query(alias="from")] = None,
            period_to: Annotated[datetime | None, Query(alias="to")] = None) -> AbcReport:
    """Класифікує товари за часткою відбору (80/15/5 %) і пропонує перемістити товари A ближче до пакування."""
    warehouse = WarehouseRepository(db).get(warehouse_id)
    service = AnalyticsService(db)
    start, end = service.period(period_from, period_to)
    items, recommendations = service.abc(warehouse, start, end)
    return AbcReport(warehouse_id=warehouse_id, period_from=start, period_to=end,
                     items=[AbcItemRead(**i.__dict__) for i in items],
                     recommendations=[SlottingRead(**r.__dict__) for r in recommendations])


@router.get("/meta/locales", response_model=list[LocaleInfo], summary="Підтримувані мови та формати")
def get_locales() -> list[LocaleInfo]:
    """Повертає мови інтерфейсу з напрямком тексту та прикладами форматів дати й чисел."""
    sample = datetime(2026, 12, 22, 14, 30, tzinfo=timezone.utc)
    names = {"uk": "Українська", "en": "English"}
    result = []
    for code in BABEL_LOCALES:
        fmt = Formatter(code, "UTC", UnitSystem.METRIC)
        result.append(LocaleInfo(code=code, name=names[code], direction=TEXT_DIRECTION[code],
                                 date_example=fmt.datetime(sample), number_example=fmt.number(1234567.891)))
    return result
