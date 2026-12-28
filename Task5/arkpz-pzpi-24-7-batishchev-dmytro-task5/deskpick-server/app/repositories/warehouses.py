"""Репозиторії складів і комірок."""
from string import ascii_uppercase

from sqlalchemy import select

from app.core.errors import ConflictError
from app.models import Cell, Warehouse
from app.repositories.base import Repository
from app.schemas.warehouse import WarehouseCreate


def cell_code(row: int, column: int) -> str:
    """Формує код комірки: літера ряду + номер стовпця (A1, B12 тощо)."""
    return f"{ascii_uppercase[row - 1]}{column}"


def cell_label(warehouse_id: int, row: int, column: int) -> str:
    """Формує вміст QR-мітки комірки, унікальний у межах системи (наприклад, DP1-B3)."""
    return f"DP{warehouse_id}-{cell_code(row, column)}"


def cell_center_mm(row: int, column: int, pitch_mm: int) -> tuple[int, int]:
    """Обчислює координати центру комірки відносно нульової точки робота."""
    x_mm = round((column - 0.5) * pitch_mm)
    y_mm = round((row - 0.5) * pitch_mm)
    return x_mm, y_mm


class WarehouseRepository(Repository[Warehouse]):
    """Доступ до даних складів."""

    model = Warehouse
    entity_name = "Warehouse"
    sortable_fields = {"name": Warehouse.name, "created_at": Warehouse.created_at}
    text_fields = frozenset({"name"})

    def create(self, data: WarehouseCreate) -> Warehouse:
        """Створює склад і генерує сітку комірок grid_rows × grid_columns."""
        self.ensure_unique(Warehouse.name, data.name)
        fields = data.model_dump(exclude={"default_max_weight_g", "default_capacity_units"})
        warehouse = Warehouse(**fields)
        self.session.add(warehouse)
        self.session.flush()  # потрібен ідентифікатор складу для QR-міток комірок
        for row in range(1, data.grid_rows + 1):
            for column in range(1, data.grid_columns + 1):
                x_mm, y_mm = cell_center_mm(row, column, data.cell_pitch_mm)
                warehouse.cells.append(Cell(
                    code=cell_code(row, column), label_code=cell_label(warehouse.id, row, column), row=row, column=column, x_mm=x_mm, y_mm=y_mm,
                    max_weight_g=data.default_max_weight_g,
                    capacity_units=data.default_capacity_units))
        return self.add(warehouse)

    def update_warehouse(self, warehouse: Warehouse, changes: dict) -> Warehouse:
        """Оновлює склад з перевіркою унікальності назви."""
        if "name" in changes:
            self.ensure_unique(Warehouse.name, changes["name"], exclude_id=warehouse.id)
        return self.update(warehouse, changes)

    def delete_warehouse(self, warehouse: Warehouse) -> None:
        """Видаляє склад, якщо в його комірках немає товару."""
        if any(cell.stock is not None and cell.stock.quantity > 0 for cell in warehouse.cells):
            raise ConflictError("cell_has_stock")
        self.delete(warehouse)


class CellRepository(Repository[Cell]):
    """Доступ до даних комірок."""

    model = Cell
    entity_name = "Cell"
    sortable_fields = {"code": Cell.code, "row": Cell.row, "column": Cell.column}

    def find_by_label(self, label_code: str) -> Cell | None:
        """Знаходить комірку за вмістом QR-мітки (без урахування регістру)."""
        return self.session.scalar(select(Cell).where(Cell.label_code == label_code.strip().upper()))

    def list_for_warehouse(self, warehouse_id: int, only_free: bool = False) -> list[Cell]:
        """Повертає комірки складу; за потреби лише вільні (без товару)."""
        cells, _ = self.list(filters=[Cell.warehouse_id == warehouse_id], limit=10_000)
        cells.sort(key=lambda cell: (cell.row, cell.column))
        if only_free:
            return [cell for cell in cells if cell.stock is None or cell.stock.quantity == 0]
        return cells
