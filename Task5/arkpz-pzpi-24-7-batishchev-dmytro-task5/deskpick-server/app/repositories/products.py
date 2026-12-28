"""Репозиторії товарів і залишків."""
from decimal import Decimal

from sqlalchemy import exists, func, or_, select

from app.core.errors import AppError, ConflictError
from app.models import Cell, OrderItem, Product, StockItem
from app.repositories.base import Repository
from app.schemas.product import ProductCreate, StockSummary


class ProductRepository(Repository[Product]):
    """Доступ до даних товарів."""

    model = Product
    entity_name = "Product"
    sortable_fields = {"sku": Product.sku, "name": Product.name,
                       "unit_weight_g": Product.unit_weight_g, "created_at": Product.created_at}
    text_fields = frozenset({"name"})

    @staticmethod
    def search_filter(query: str | None):
        """Повертає умову пошуку за SKU або назвою (без урахування регістру)."""
        if not query:
            return []
        pattern = f"%{query}%"
        return [or_(Product.sku.ilike(pattern), Product.name.ilike(pattern))]

    def create(self, data: ProductCreate) -> Product:
        """Створює товар з унікальним SKU."""
        self.ensure_unique(Product.sku, data.sku)
        return self.add(Product(**data.model_dump()))

    def delete_product(self, product: Product) -> None:
        """Видаляє товар, якщо на нього немає посилань у залишках чи замовленнях."""
        in_use = self.session.scalar(select(
            exists().where(StockItem.product_id == product.id)
            | exists().where(OrderItem.product_id == product.id)))
        if in_use:
            raise ConflictError("product_in_use")
        self.delete(product)


class StockRepository(Repository[StockItem]):
    """Доступ до залишків у комірках."""

    model = StockItem
    entity_name = "Stock"

    def set_cell_stock(self, cell: Cell, product: Product, quantity: int) -> StockItem:
        """Розміщує товар у комірці або змінює кількість з перевіркою обмежень комірки."""
        self._check_cell_limits(cell, product, quantity)
        stock = cell.stock
        if stock is None:
            stock = StockItem(cell_id=cell.id, product_id=product.id, quantity=quantity)
            return self.add(stock)
        if stock.product_id != product.id:
            # Одна комірка містить лише один SKU: заміна дозволена тільки для порожньої комірки.
            if stock.quantity > 0:
                raise ConflictError("already_exists", entity="Cell stock", value=cell.code)
            stock.reserved_quantity = 0
        if quantity < stock.reserved_quantity:
            raise AppError("quantity_below_reserved", reserved=stock.reserved_quantity)
        return self.update(stock, {"product_id": product.id, "quantity": quantity})

    @staticmethod
    def _check_cell_limits(cell: Cell, product: Product, quantity: int) -> None:
        """Перевіряє місткість комірки в одиницях і максимальну масу."""
        if quantity > cell.capacity_units:
            raise AppError("cell_capacity_exceeded", quantity=quantity, capacity=cell.capacity_units)
        total_weight = Decimal(product.unit_weight_g) * quantity
        if total_weight > cell.max_weight_g:
            raise AppError("cell_weight_exceeded", weight=f"{total_weight:.0f}", limit=cell.max_weight_g)

    def clear_cell(self, cell: Cell) -> None:
        """Звільняє комірку, якщо в ній немає зарезервованих одиниць."""
        if cell.stock is None:
            return
        if cell.stock.reserved_quantity > 0:
            raise AppError("quantity_below_reserved", reserved=cell.stock.reserved_quantity)
        self.delete(cell.stock)

    def summary_for_warehouse(self, warehouse_id: int) -> list[StockSummary]:
        """Агрегує залишки складу за товарами (сума по всіх комірках)."""
        query = (select(Product.id, Product.sku, Product.name,
                        func.sum(StockItem.quantity), func.sum(StockItem.reserved_quantity),
                        func.array_agg(Cell.code))
                 .join(StockItem, StockItem.product_id == Product.id)
                 .join(Cell, Cell.id == StockItem.cell_id)
                 .where(Cell.warehouse_id == warehouse_id)
                 .group_by(Product.id).order_by(Product.sku))
        return [StockSummary(product_id=pid, sku=sku, name=name, quantity=qty, reserved_quantity=res,
                             available_quantity=qty - res, cells=sorted(codes))
                for pid, sku, name, qty, res, codes in self.session.execute(query)]
