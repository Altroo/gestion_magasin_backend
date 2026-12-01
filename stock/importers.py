import csv
import hashlib
import json
import unicodedata
from collections import defaultdict
from decimal import Decimal
from io import BytesIO, StringIO
from pathlib import PurePath
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from django.db import transaction
from django.db.models import Q
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from catalog.models import Product
from stock.models import StockImportBatch, StockMovement
from stock.services import apply_stock_movement


STOCK_IMPORT_HEADERS = ("Code article", "Quantité à ajouter", "Coût unitaire")
IMPORT_FILE_REQUIRED = "Utilisez « Importer stock » depuis la page Stock de MBR SOUTH."


class StockImportRowSerializer(serializers.Serializer):
    reference = serializers.CharField(max_length=80)
    quantity = serializers.DecimalField(max_digits=12, decimal_places=3, min_value=Decimal("0.001"))
    unit_cost = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0"), required=False
    )


def _clean(value):
    return "" if value is None else str(value).strip()


def _header(value):
    decomposed = unicodedata.normalize("NFKD", _clean(value).casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _number(value):
    return _clean(value).replace(",", ".")


def _read_rows(file_obj):
    suffix = PurePath(file_obj.name).suffix.lower()
    if suffix == ".csv":
        try:
            contents = file_obj.read().decode("utf-8-sig")
            first_line = contents.partition("\n")[0]
            delimiter = ";" if ";" in first_line else ","
            yield from csv.reader(StringIO(contents, newline=""), delimiter=delimiter, strict=True)
        except (UnicodeDecodeError, csv.Error) as exc:
            raise ValidationError({"file": ["Enregistrez le fichier au format CSV UTF-8."]}) from exc
    elif suffix == ".xlsx":
        try:
            workbook = load_workbook(file_obj, read_only=True, data_only=True)
            try:
                sheet = workbook["Stock"] if "Stock" in workbook.sheetnames else workbook.active
                yield from sheet.iter_rows(values_only=True)
            finally:
                workbook.close()
        except (BadZipFile, InvalidFileException, ParseError, KeyError, ValueError, AttributeError) as exc:
            raise ValidationError({"file": ["Le fichier Excel est illisible. Utilisez le modèle .xlsx."]}) from exc
    else:
        raise ValidationError({"file": ["Choisissez un fichier Excel (.xlsx) ou CSV (.csv)."]})


def _validated_rows(file_obj):
    rows = _read_rows(file_obj)
    try:
        headers = [_header(cell) for cell in next(rows, ())]
        reference, quantity, unit_cost = map(_header, STOCK_IMPORT_HEADERS)
        headers = [reference if header in {"ref", "reference"} else header for header in headers]
        if headers.count(reference) != 1 or headers.count(quantity) != 1 or headers.count(unit_cost) > 1:
            raise ValidationError({"file": ["Le fichier doit contenir les colonnes Code article et Quantité à ajouter, une seule fois chacune."]})
        index_ref, index_quantity = headers.index(reference), headers.index(quantity)
        index_cost = headers.index(unit_cost) if unit_cost in headers else None
        validated = {}
        for row_number, row in enumerate(rows, start=2):
            if not any(_clean(cell) for cell in row):
                continue
            cells = dict(enumerate(row))
            data = {"reference": _clean(cells.get(index_ref)), "quantity": _number(cells.get(index_quantity))}
            cost = _number(cells.get(index_cost))
            if cost:
                data["unit_cost"] = cost
            serializer = StockImportRowSerializer(data=data)
            if not serializer.is_valid():
                field = next(iter(serializer.errors))
                title = dict(zip(("reference", "quantity", "unit_cost"), STOCK_IMPORT_HEADERS))[field]
                raise ValidationError({"file": [f"Ligne {row_number} - Vérifiez la colonne « {title} »."]})
            item = serializer.validated_data
            if item["reference"] in validated:
                raise ValidationError({"file": [f"Ligne {row_number} - Une seule ligne par article est autorisée."]})
            validated[item["reference"]] = (row_number, item)
        if not validated:
            raise ValidationError({"file": ["Le fichier ne contient aucune entrée de stock."]})
        return validated
    finally:
        rows.close()


def _fingerprint(file_name, rows):
    entries = [
        (ref, str(item["quantity"]), str(item["unit_cost"]) if "unit_cost" in item else None)
        for ref, (_, item) in sorted(rows.items())
    ]
    canonical = json.dumps((file_name.casefold(), entries), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def import_stock_from_workbook(file_obj, *, store, user):
    rows = _validated_rows(file_obj)
    fingerprint = _fingerprint(file_obj.name, rows)
    with transaction.atomic():
        batch, created = StockImportBatch.objects.get_or_create(
            store=store,
            fingerprint=fingerprint,
            defaults={"file_name": file_obj.name, "imported_by": user, "imported_count": len(rows)},
        )
        if not created:
            return batch, False

        products_by_code = defaultdict(list)
        products = Product.objects.filter(Q(reference__in=rows) | Q(barcode__in=rows), is_active=True)
        for product in products:
            for code in {product.reference, product.barcode}.intersection(rows):
                products_by_code[code].append(product)
        entries = {}
        for reference, (row_number, item) in rows.items():
            matches = products_by_code[reference]
            if len(matches) != 1:
                qualifier = "ambigu" if matches else "inconnu ou inactif"
                raise ValidationError({"file": [f"Ligne {row_number} - Code article {qualifier} « {reference} »."]})
            product = matches[0]
            if product.pk in entries:
                raise ValidationError({"file": [f"Ligne {row_number} - Une seule ligne par article est autorisée."]})
            entries[product.pk] = (product, row_number, item)

        for product, row_number, item in (entries[key] for key in sorted(entries)):
            try:
                apply_stock_movement(
                    store=store,
                    product=product,
                    quantity=item["quantity"],
                    movement_type=StockMovement.Types.IMPORT,
                    unit_cost=item.get("unit_cost"),
                    user=user,
                    source_type="stock_import",
                    source_id=batch.pk,
                    note=file_obj.name,
                )
            except ValidationError as exc:
                message = exc.detail["quantity"][0]
                raise ValidationError({"file": [f"Ligne {row_number} - {message}"]}) from exc
        return batch, True
