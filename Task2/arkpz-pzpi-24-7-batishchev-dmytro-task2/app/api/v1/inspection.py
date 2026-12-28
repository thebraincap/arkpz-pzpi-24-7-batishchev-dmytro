"""Маршрути мобільного застосунку: сканування місць зберігання, підтвердження, розбіжності."""
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, UploadFile, status
from fastapi.responses import FileResponse

from app.api.deps import CurrentUser, DbSession, ManagerUser, PageParams
from app.core.storage import resolve_media, save_image
from app.models import Discrepancy, OrderItem, ScanRecord
from app.models.enums import DiscrepancyKind, DiscrepancyStatus
from app.repositories.audit import write_audit
from app.repositories.inspection import DiscrepancyRepository, OrderItemRepository, ScanRepository
from app.schemas.common import Page
from app.schemas.inspection import (DiscrepancyRead, DiscrepancyResolve, OrderItemConfirmed, PickConfirm,
                                    ScannedLocation, ScanRead)
from app.schemas.product import StockRead
from app.schemas.warehouse import CellRead

router = APIRouter(tags=["Mobile: scans and picking"])


@router.post("/scans/location", response_model=ScannedLocation, summary="Сканування місця зберігання")
def scan_location(user: CurrentUser, db: DbSession,
                  code: Annotated[str, Query(min_length=1, max_length=60, description="Вміст QR-мітки")],
                  ) -> ScannedLocation:
    """Фіксує сканування мітки й повертає комірку та її вміст."""
    record, cell = ScanRepository(db).scan_by_user(code, user)
    stock = StockRead.model_validate(cell.stock) if cell.stock else None
    return ScannedLocation(scan_id=record.id, cell=CellRead.model_validate(cell), stock=stock)


@router.get("/scans", response_model=Page[ScanRead], summary="Архів сканувань")
def list_scans(user: CurrentUser, db: DbSession, page: PageParams,
               robot_id: Annotated[int | None, Query()] = None,
               cell_id: Annotated[int | None, Query()] = None) -> Page[ScanRead]:
    """Повертає сканування камерою робота та мобільним застосунком (найновіші першими)."""
    filters = []
    if robot_id is not None:
        filters.append(ScanRecord.robot_id == robot_id)
    if cell_id is not None:
        filters.append(ScanRecord.cell_id == cell_id)
    items, total = ScanRepository(db).list(filters=filters, sort=page.sort or "-created_at",
                                           limit=page.limit, offset=page.offset)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.get("/scans/{scan_id}/image", response_class=FileResponse, summary="Кадр камери")
def scan_image(scan_id: int, user: CurrentUser, db: DbSession) -> FileResponse:
    """Повертає кадр, збережений роботом під час сканування."""
    return FileResponse(resolve_media(ScanRepository(db).get(scan_id).image_path))


@router.post("/order-items/{item_id}/confirm", response_model=OrderItemConfirmed,
             summary="Підтвердження фізичної комплектації")
def confirm_item(item_id: int, data: PickConfirm, user: CurrentUser, db: DbSession) -> OrderItem:
    """Фіксує кількість, яку працівник фізично перевірив у зоні пакування."""
    repo = OrderItemRepository(db)
    item = repo.confirm(repo.get(item_id), data.quantity, user)
    write_audit(db, user, "confirm_pick", "order_item", item_id, {"quantity": data.quantity})
    return item


@router.post("/order-items/{item_id}/discrepancies", response_model=DiscrepancyRead,
             status_code=status.HTTP_201_CREATED, summary="Розбіжність із фото")
def report_discrepancy(item_id: int, user: CurrentUser, db: DbSession,
                       kind: Annotated[DiscrepancyKind, Form()],
                       actual_quantity: Annotated[int | None, Form(ge=0, le=1000)] = None,
                       comment: Annotated[str | None, Form(max_length=500)] = None,
                       photo: Annotated[UploadFile | None, File()] = None) -> Discrepancy:
    """Створює розбіжність (нестача, інший товар, пошкодження, кількість) з фото JPEG/PNG."""
    item = OrderItemRepository(db).get(item_id)
    photo_path = save_image(photo, "discrepancies") if photo is not None else None
    discrepancy = DiscrepancyRepository(db).report(item, kind, actual_quantity, comment, photo_path, user)
    write_audit(db, user, "report_discrepancy", "order_item", item_id, {"discrepancy_id": discrepancy.id})
    return discrepancy


@router.get("/discrepancies", response_model=Page[DiscrepancyRead], summary="Список розбіжностей")
def list_discrepancies(user: CurrentUser, db: DbSession, page: PageParams,
                       discrepancy_status: Annotated[DiscrepancyStatus | None, Query(alias="status")] = None,
                       ) -> Page[DiscrepancyRead]:
    """Повертає розбіжності з фільтром за станом."""
    filters = [Discrepancy.status == discrepancy_status] if discrepancy_status else []
    items, total = DiscrepancyRepository(db).list(filters=filters, sort=page.sort or "-created_at",
                                                  limit=page.limit, offset=page.offset)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.get("/discrepancies/{discrepancy_id}/photo", response_class=FileResponse, summary="Фото розбіжності")
def discrepancy_photo(discrepancy_id: int, user: CurrentUser, db: DbSession) -> FileResponse:
    """Повертає фото, додане до розбіжності."""
    return FileResponse(resolve_media(DiscrepancyRepository(db).get(discrepancy_id).photo_path))


@router.post("/discrepancies/{discrepancy_id}/resolve", response_model=DiscrepancyRead,
             summary="Закриття розбіжності")
def resolve_discrepancy(discrepancy_id: int, data: DiscrepancyResolve, user: ManagerUser,
                        db: DbSession) -> Discrepancy:
    """Закриває розбіжність з описом рішення."""
    repo = DiscrepancyRepository(db)
    discrepancy = repo.resolve(repo.get(discrepancy_id), data.resolution)
    write_audit(db, user, "resolve", "discrepancy", discrepancy_id)
    return discrepancy
