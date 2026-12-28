"""Репозиторій сканувань, підтвердження комплектації та розбіжностей."""
from datetime import datetime, timezone

from sqlalchemy import select

from app.core.errors import AppError, NotFoundError
from app.models import Cell, Discrepancy, OrderItem, Robot, RobotTask, ScanRecord, TaskStep, User
from app.models.enums import DiscrepancyKind, DiscrepancyStatus, ScanSource
from app.repositories.base import Repository
from app.repositories.warehouses import CellRepository


class ScanRepository(Repository[ScanRecord]):
    """Доступ до архіву сканувань."""

    model = ScanRecord
    entity_name = "Scan"
    sortable_fields = {"created_at": ScanRecord.created_at}

    def scan_by_user(self, code: str, user: User) -> tuple[ScanRecord, Cell]:
        """Фіксує сканування QR-мітки мобільним застосунком і повертає знайдену комірку."""
        cell = CellRepository(self.session).find_by_label(code)
        record = self.add(ScanRecord(source=ScanSource.MOBILE, user_id=user.id, scanned_code=code,
                                     cell_id=cell.id if cell else None, matched=cell is not None))
        if cell is None:
            raise NotFoundError("Cell", code)
        return record, cell

    def scan_by_robot(self, robot: Robot, code: str, task_id: int | None, distance_mm: float | None,
                      image_path: str | None) -> ScanRecord:
        """Фіксує сканування камерою робота.

        Сканування вважається збігом, якщо мітка належить комірці складу робота і, коли вказано
        завдання, ця комірка є одним із кроків завдання.
        """
        cell = CellRepository(self.session).find_by_label(code)
        matched = cell is not None and cell.warehouse_id == robot.warehouse_id
        if matched and task_id is not None:
            matched = self.session.scalar(select(TaskStep.id).where(
                TaskStep.task_id == task_id, TaskStep.cell_id == cell.id)) is not None
        if task_id is not None and self.session.get(RobotTask, task_id) is None:
            raise NotFoundError("Robot task", task_id)
        return self.add(ScanRecord(source=ScanSource.ROBOT_CAMERA, robot_id=robot.id, task_id=task_id,
                                   cell_id=cell.id if cell else None, scanned_code=code, matched=matched,
                                   distance_mm=distance_mm, image_path=image_path))


class OrderItemRepository(Repository[OrderItem]):
    """Підтвердження фізичної комплектації позицій."""

    model = OrderItem
    entity_name = "Order item"

    def confirm(self, item: OrderItem, quantity: int, user: User) -> OrderItem:
        """Фіксує кількість, фізично підтверджену працівником."""
        return self.update(item, {"confirmed_quantity": quantity, "confirmed_by_id": user.id,
                                  "confirmed_at": datetime.now(timezone.utc)})


class DiscrepancyRepository(Repository[Discrepancy]):
    """Доступ до розбіжностей комплектації."""

    model = Discrepancy
    entity_name = "Discrepancy"
    sortable_fields = {"created_at": Discrepancy.created_at, "status": Discrepancy.status}

    def report(self, item: OrderItem, kind: DiscrepancyKind, actual_quantity: int | None,
               comment: str | None, photo_path: str | None, user: User) -> Discrepancy:
        """Створює розбіжність з очікуваною кількістю з позиції замовлення."""
        return self.add(Discrepancy(order_item_id=item.id, reported_by_id=user.id, kind=kind,
                                    expected_quantity=item.quantity, actual_quantity=actual_quantity,
                                    comment=comment, photo_path=photo_path))

    def resolve(self, discrepancy: Discrepancy, resolution: str) -> Discrepancy:
        """Закриває розбіжність із описом прийнятого рішення."""
        if discrepancy.status == DiscrepancyStatus.RESOLVED:
            raise AppError("discrepancy_resolved")
        return self.update(discrepancy, {"status": DiscrepancyStatus.RESOLVED, "resolution": resolution,
                                         "resolved_at": datetime.now(timezone.utc)})
