"""Pydantic schemas, data validation and dataframe export."""

from __future__ import annotations

import tempfile
from pathlib import Path

from sqlsymphony_orm import (
    BooleanField,
    CharField,
    FloatField,
    Model,
    configure,
    to_arrow_table,
    to_pandas,
    to_polars,
)
from sqlsymphony_orm.integration import dump_model, model_to_pydantic, validate_model_data


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        configure(f"sqlite:///{Path(directory) / 'export.db'}")

        class Product(Model):
            name = CharField(max_length=80, null=False)
            price = FloatField(default=0.0)
            in_stock = BooleanField(default=True)

        Product.create_table()
        Product.objects.bulk_create(
            [
                Product(name="Keyboard", price=79.0),
                Product(name="Mouse", price=29.5, in_stock=False),
            ]
        )

        # JSON-serialisable dict for an API response.
        first = Product.objects.first()
        print("dump:", dump_model(first))

        # Pydantic model generated from the ORM model.
        schema = model_to_pydantic(Product)
        print("pydantic fields:", sorted(schema.model_fields))
        print(
            "validated:", validate_model_data(Product, {"id": 3, "name": "Monitor", "price": 189.0})
        )

        # Dataframes (pandas / polars / pyarrow extras).
        rows = Product.objects.all()
        frame = to_pandas(rows)
        print("pandas shape:", frame.shape)
        print("polars rows:", to_polars(rows).height)
        table = to_arrow_table(rows)
        print("arrow rows:", table.num_rows)


if __name__ == "__main__":
    main()
