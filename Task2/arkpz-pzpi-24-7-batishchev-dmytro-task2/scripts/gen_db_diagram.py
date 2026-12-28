"""Генерує PlantUML-діаграму структури БД безпосередньо з ORM-метаданих."""
import sys

import app.models  # noqa: F401
from app.core.database import Base
from sqlalchemy.dialects import postgresql


def column_line(column) -> str:
    """Формує рядок опису колонки: маркери ключів, ім'я, тип PostgreSQL, NOT NULL."""
    marks = ("PK " if column.primary_key else "") + ("FK " if column.foreign_keys else "")
    sql_type = column.type.compile(dialect=postgresql.dialect())
    nullable = "" if column.nullable else " NOT NULL"
    name = f"**{column.name}**" if column.primary_key else column.name
    return f"  {{field}} {marks}{name} : {sql_type}{nullable}"


def main(path: str) -> None:
    """Записує діаграму у файл path."""
    lines = ["@startuml db_structure", 'skinparam defaultFontName "DejaVu Sans Mono"',
             "skinparam defaultFontSize 11", "skinparam shadowing false", "skinparam linetype ortho",
             "hide circle", "hide empty methods", "left to right direction"]
    for table in Base.metadata.sorted_tables:
        lines.append(f'entity "{table.name}" as {table.name} {{')
        lines.extend(column_line(c) for c in table.columns)
        lines.append("}")
    for table in Base.metadata.sorted_tables:
        for fk in table.foreign_keys:
            target = fk.column.table.name
            optional = "o" if fk.parent.nullable else "|"
            unique = fk.parent.unique or (fk.parent.primary_key and len(table.primary_key.columns) == 1)
            many = "o|" if unique else "o{"
            lines.append(f"{target} |{optional}--{many} {table.name}")
    lines.append("@enduml")
    with open(path, "w", encoding="utf-8") as file:
        file.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main(sys.argv[1])
