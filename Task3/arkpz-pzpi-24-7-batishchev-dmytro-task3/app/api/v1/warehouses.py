"""Маршрути складів, комірок і залишків."""
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, DbSession, Locale, ManagerUser, PageParams
from app.core.errors import NotFoundError
from app.models import Cell, StockItem, Warehouse
from app.repositories.audit import write_audit
from app.repositories.products import ProductRepository, StockRepository
from app.repositories.warehouses import CellRepository, WarehouseRepository
from app.schemas.common import Page
from app.schemas.product import StockRead, StockSet, StockSummary
from app.schemas.warehouse import CellRead, CellUpdate, WarehouseCreate, WarehouseRead, WarehouseUpdate

router = APIRouter(tags=["Warehouses"])


@router.post("/warehouses", response_model=WarehouseRead, status_code=status.HTTP_201_CREATED,
             summary="Створення складу")
def create_warehouse(data: WarehouseCreate, user: ManagerUser, db: DbSession) -> Warehouse:
    """Створює склад і автоматично генерує сітку комірок з координатами."""
    warehouse = WarehouseRepository(db).create(data)
    write_audit(db, user, "create", "warehouse", warehouse.id)
    return warehouse


@router.get("/warehouses", response_model=Page[WarehouseRead], summary="Список складів")
def list_warehouses(user: CurrentUser, db: DbSession, locale: Locale, page: PageParams) -> Page[WarehouseRead]:
    """Повертає склади з пагінацією; назви сортуються за правилами мови запиту."""
    items, total = WarehouseRepository(db, locale).list(sort=page.sort, limit=page.limit, offset=page.offset)
    return Page(items=items, total=total, limit=page.limit, offset=page.offset)


@router.get("/warehouses/{warehouse_id}", response_model=WarehouseRead, summary="Склад")
def get_warehouse(warehouse_id: int, user: CurrentUser, db: DbSession) -> Warehouse:
    """Повертає склад за ідентифікатором."""
    return WarehouseRepository(db).get(warehouse_id)


@router.patch("/warehouses/{warehouse_id}", response_model=WarehouseRead, summary="Зміна складу")
def update_warehouse(warehouse_id: int, data: WarehouseUpdate, user: ManagerUser, db: DbSession) -> Warehouse:
    """Змінює назву, опис, часовий пояс або координати зони пакування."""
    repo = WarehouseRepository(db)
    warehouse = repo.update_warehouse(repo.get(warehouse_id), data.model_dump(exclude_unset=True))
    write_audit(db, user, "update", "warehouse", warehouse_id)
    return warehouse


@router.delete("/warehouses/{warehouse_id}", status_code=status.HTTP_204_NO_CONTENT,
               summary="Видалення складу")
def delete_warehouse(warehouse_id: int, user: ManagerUser, db: DbSession) -> None:
    """Видаляє склад разом із порожніми комірками."""
    repo = WarehouseRepository(db)
    repo.delete_warehouse(repo.get(warehouse_id))
    write_audit(db, user, "delete", "warehouse", warehouse_id)


@router.get("/warehouses/{warehouse_id}/cells", response_model=list[CellRead], summary="Комірки складу")
def list_cells(warehouse_id: int, user: CurrentUser, db: DbSession,
               only_free: Annotated[bool, Query()] = False) -> list[Cell]:
    """Повертає всі комірки складу або лише вільні."""
    WarehouseRepository(db).get(warehouse_id)
    return CellRepository(db).list_for_warehouse(warehouse_id, only_free)


@router.get("/warehouses/{warehouse_id}/stock", response_model=list[StockSummary],
            summary="Зведені залишки складу")
def stock_summary(warehouse_id: int, user: CurrentUser, db: DbSession) -> list[StockSummary]:
    """Повертає сумарні, зарезервовані та доступні залишки за кожним товаром."""
    WarehouseRepository(db).get(warehouse_id)
    return StockRepository(db).summary_for_warehouse(warehouse_id)


@router.patch("/cells/{cell_id}", response_model=CellRead, summary="Зміна комірки")
def update_cell(cell_id: int, data: CellUpdate, user: ManagerUser, db: DbSession) -> Cell:
    """Змінює граничну масу, місткість або активність комірки."""
    repo = CellRepository(db)
    cell = repo.update(repo.get(cell_id), data.model_dump(exclude_unset=True))
    write_audit(db, user, "update", "cell", cell_id)
    return cell


@router.get("/cells/{cell_id}/stock", response_model=StockRead | None, summary="Залишок у комірці")
def get_cell_stock(cell_id: int, user: CurrentUser, db: DbSession) -> StockItem | None:
    """Повертає вміст комірки або null, якщо комірка порожня."""
    return CellRepository(db).get(cell_id).stock


@router.put("/cells/{cell_id}/stock", response_model=StockRead, summary="Розміщення товару в комірці")
def set_cell_stock(cell_id: int, data: StockSet, user: CurrentUser, db: DbSession) -> StockItem:
    """Розміщує товар у комірці або змінює його кількість (поповнення, інвентаризація)."""
    cell = CellRepository(db).get(cell_id)
    product = ProductRepository(db).get(data.product_id)
    stock = StockRepository(db).set_cell_stock(cell, product, data.quantity)
    write_audit(db, user, "set_stock", "cell", cell_id,
                {"product_id": product.id, "quantity": data.quantity})
    return stock


@router.delete("/cells/{cell_id}/stock", status_code=status.HTTP_204_NO_CONTENT, summary="Звільнення комірки")
def clear_cell_stock(cell_id: int, user: CurrentUser, db: DbSession) -> None:
    """Видаляє запис залишку з комірки."""
    cell = CellRepository(db).get(cell_id)
    if cell.stock is None:
        raise NotFoundError("Stock", cell_id)
    StockRepository(db).clear_cell(cell)
    write_audit(db, user, "clear_stock", "cell", cell_id)
