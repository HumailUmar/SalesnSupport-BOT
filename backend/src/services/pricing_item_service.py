"""Industry-neutral pricing: CRUD, attribute lookup, and a two-step Excel import.

The service behind `PricingItem`. It deliberately knows nothing about what a
price row *means* — no university, no degree, no fixed six-step ladder, and no
named customers in its constants.

Contrast with `PricingService` (which it supersedes), where the domain lived in
the code: `LEICESTER_MODULE_CODES`, `UOE_CANONICAL_UNIVERSITY_NAME`,
`WRITER_MEETING_QUOTE_AED`, a hardcoded `OTHER_SERVICES` catalogue, and an
upload path that required exactly two sheets named "UAE" and "International".
`PricingService` is retained unchanged for the tenant still running on it; new
tenants only ever touch this one.

**Excel import is two steps, not one.** Step 1 (`inspect_excel`) reads the file
and reports what is actually in it — sheets, columns, sample values, and a
suggested split into attributes vs price points based on whether a column's
values parse as numbers. Step 2 (`import_excel`) applies a mapping the admin has
confirmed. The old flow guessed column meanings from a fixed alias list on every
upload, so a tenant whose spreadsheet said "List Price" instead of "Extra
Amount 1" simply got a failed import with no way to correct it.
"""

import logging
import math
from typing import Any, Optional

from src.models_mongo.pricing_item import PricingItem
from src.services.product_config_service import ProductConfigService

logger = logging.getLogger(__name__)

# How many rows of each sheet `inspect_excel` returns so the admin can see what
# they are mapping. Enough to judge a column's meaning, small enough to render.
PREVIEW_ROWS = 5


class PricingItemService:
    """Manages `PricingItem` rows for one tenant/bot."""

    # ------------------------------------------------------------------
    # Lookup
    # ------------------------------------------------------------------

    async def find_item(
        self,
        tenant_id: str,
        bot_id: Optional[str],
        attributes: dict[str, str],
        segment: Optional[str] = None,
    ) -> Optional[PricingItem]:
        """Find the active row whose attributes match everything asked for.

        Matching is *subset* matching: a query of `{"model": "Corolla"}` matches
        a row carrying `{"make": "Toyota", "model": "Corolla"}`. This lets a
        caller identify a row by whatever it happens to know, instead of the old
        engine's requirement that university + degree + task_name all be present
        and exact.

        When several rows match, the most specific one wins (most attributes),
        so a row for a particular model beats a catch-all row for the make.
        """
        candidates = await self.list_items(tenant_id, bot_id, segment=segment, active_only=True)

        matches = [
            item
            for item in candidates
            if all(
                self._values_equal(item.attributes.get(key), value)
                for key, value in attributes.items()
            )
        ]
        if not matches:
            return None

        return max(matches, key=lambda item: len(item.attributes))

    @staticmethod
    def _values_equal(left: Optional[str], right: Optional[str]) -> bool:
        """Case- and whitespace-insensitive comparison. Admins type these by
        hand and paste them from spreadsheets; "  Toyota" and "toyota" are the
        same attribute value in every business."""
        if left is None or right is None:
            return False
        return str(left).strip().casefold() == str(right).strip().casefold()

    async def find_by_name(
        self, tenant_id: str, bot_id: Optional[str], name: str
    ) -> Optional[PricingItem]:
        """Find an active row by its human label."""
        for item in await self.list_items(tenant_id, bot_id, active_only=True):
            if self._values_equal(item.name, name):
                return item
        return None

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    async def list_items(
        self,
        tenant_id: str,
        bot_id: Optional[str],
        segment: Optional[str] = None,
        active_only: bool = True,
    ) -> list[PricingItem]:
        query: dict[str, Any] = {"tenant_id": tenant_id}
        # Null bot_id means the tenant's original bot, never "every bot" --
        # same convention as PricingRule, and the reason commit 135e7de exists.
        query["bot_id"] = bot_id
        if segment is not None:
            query["segment"] = segment
        if active_only:
            query["is_active"] = True

        return await PricingItem.find(query).to_list()

    async def create_item(
        self,
        tenant_id: str,
        bot_id: Optional[str],
        *,
        name: str,
        attributes: Optional[dict[str, str]] = None,
        price_points: Optional[dict[str, float]] = None,
        segment: Optional[str] = None,
        floor_price_point: Optional[str] = None,
        currency: str = "AED",
        vat_rate: float = 0.05,
        transaction_fee_rate: float = 0.04,
    ) -> PricingItem:
        item = PricingItem(
            tenant_id=tenant_id,
            bot_id=bot_id,
            name=name,
            segment=segment,
            attributes=attributes or {},
            price_points=price_points or {},
            floor_price_point=floor_price_point,
            currency=currency,
            vat_rate=vat_rate,
            transaction_fee_rate=transaction_fee_rate,
        )
        await item.insert()
        return item

    async def update_item(
        self, item_id: str, tenant_id: str, bot_id: Optional[str], updates: dict[str, Any]
    ) -> Optional[PricingItem]:
        item = await self._owned_item(item_id, tenant_id, bot_id)
        if not item:
            return None

        editable = {
            "name",
            "segment",
            "attributes",
            "price_points",
            "floor_price_point",
            "currency",
            "vat_rate",
            "transaction_fee_rate",
            "is_active",
        }
        for key, value in updates.items():
            if key in editable and value is not None:
                setattr(item, key, value)

        await item.save()
        return item

    async def delete_item(self, item_id: str, tenant_id: str, bot_id: Optional[str]) -> bool:
        item = await self._owned_item(item_id, tenant_id, bot_id)
        if not item:
            return False
        await item.delete()
        return True

    async def _owned_item(
        self, item_id: str, tenant_id: str, bot_id: Optional[str]
    ) -> Optional[PricingItem]:
        """Fetch a row only if it belongs to this tenant AND this bot. Both
        checks matter: tenant alone would let one tenant's bots read each
        other's pricing."""
        try:
            item = await PricingItem.get(item_id)
        except Exception:
            return None
        if not item or item.tenant_id != tenant_id or item.bot_id != bot_id:
            return None
        return item

    # ------------------------------------------------------------------
    # Schema discovery — what this bot's pricing actually looks like
    # ------------------------------------------------------------------

    async def describe_schema(self, tenant_id: str, bot_id: Optional[str]) -> dict[str, Any]:
        """The attribute and price-point keys this bot actually uses.

        Drives the dynamic admin table, the add-item form, and the negotiation
        stage editor's price-point dropdown. Everything downstream renders from
        this instead of from a fixed field list, which is what makes the UI
        industry-neutral rather than academic-shaped.

        ACTIVE rows only — deliberately. Import-with-replace deactivates the
        previous table rather than deleting it (kept as a rollback path), and
        this method originally unioned those dead rows too. The result: every
        column from every upload ever made haunted the table forever — a car
        sheet's MAKE/MODEL sat empty next to an academic sheet's UNIVERSITY,
        and the item count included rows no longer in use.
        """
        items = await self.list_items(tenant_id, bot_id, active_only=True)

        attribute_keys: set[str] = set()
        price_point_keys: set[str] = set()
        segments: set[str] = set()
        for item in items:
            attribute_keys.update(item.attributes.keys())
            price_point_keys.update(item.price_points.keys())
            if item.segment:
                segments.add(item.segment)

        return {
            "attribute_keys": sorted(attribute_keys),
            "price_point_keys": sorted(price_point_keys),
            "segments": sorted(segments),
            "item_count": len(items),
        }

    # ------------------------------------------------------------------
    # Excel import, step 1 — inspect
    # ------------------------------------------------------------------

    def _read_workbook(self, file_obj: Any) -> dict[str, Any]:
        """Read a spreadsheet however it actually arrives.

        Real-world "excel files" are frequently not clean .xlsx: CSV exports
        renamed to .xlsx, genuine .csv files, legacy .xls, sheets with a title
        row above the headers, duplicate or missing column names. The first
        version of this importer choked on all of those with an unhelpful
        pandas error; this reads them.

        Returns {sheet_name: DataFrame} with proper header rows promoted.
        """
        import io

        import pandas as pd

        raw = file_obj.read() if hasattr(file_obj, "read") else file_obj

        # Excel first (openpyxl for .xlsx, xlrd for .xls — engine auto-picked
        # from the bytes, not the filename, so a mislabelled file still works
        # when its content is genuine). Header detection is done by us below,
        # so read raw with header=None.
        sheets: dict[str, Any] = {}
        excel_error: Optional[Exception] = None
        try:
            sheets = pd.read_excel(io.BytesIO(raw), sheet_name=None, header=None)
        except Exception as e:
            excel_error = e

        if not sheets:
            # CSV fallback — covers real .csv uploads AND csv bytes renamed to
            # .xlsx, which is the single most common "random excel file".
            # sep=None + engine="python" sniffs comma/semicolon/tab delimiters.
            try:
                frame = pd.read_csv(io.BytesIO(raw), header=None, sep=None, engine="python")
                sheets = {"Sheet1": frame}
            except Exception:
                raise ValueError(
                    "Could not read this file as Excel or CSV. If it came from "
                    "another program, re-save it as .xlsx or .csv and try again. "
                    f"(Excel reader said: {excel_error})"
                )

        cleaned: dict[str, Any] = {}
        for name, frame in sheets.items():
            frame = frame.dropna(how="all").dropna(axis=1, how="all")
            if frame.empty:
                continue

            # Find the real header row: the first row (searching the top ten)
            # with at least two non-empty cells. Skips title banners and blank
            # padding rows that would otherwise become the column names.
            rows = frame.values.tolist()
            header_index = 0
            for i, row in enumerate(rows[:10]):
                filled = sum(1 for cell in row if self._cell_to_str(cell))
                if filled >= 2:
                    header_index = i
                    break

            header_cells = [self._cell_to_str(c) for c in rows[header_index]]
            # Name the unnamed, and de-duplicate: "Price", "Price" -> "Price",
            # "Price (2)" — a dict of columns can't hold two identical keys.
            names: list[str] = []
            seen: dict[str, int] = {}
            for i, cell in enumerate(header_cells):
                base = cell or f"Column {i + 1}"
                seen[base] = seen.get(base, 0) + 1
                names.append(base if seen[base] == 1 else f"{base} ({seen[base]})")

            body = frame.iloc[header_index + 1:].copy()
            if body.empty:
                continue
            body.columns = names
            cleaned[str(name)] = body.reset_index(drop=True)

        if not cleaned:
            raise ValueError(
                "The file was readable but contains no data rows — every sheet "
                "is empty or holds only a header."
            )
        return cleaned

    def inspect_excel(self, file_obj: Any) -> dict[str, Any]:
        """Read the workbook and report what's in it, without importing anything.

        Every sheet is accepted, whatever it's called. A sheet's name becomes
        the `segment` for its rows, which is how the old hardcoded
        "UAE"/"International" requirement generalizes: those two sheets still
        work, they're just no longer mandatory or special.
        """
        sheets = self._read_workbook(file_obj)

        described = []
        for sheet_name, frame in sheets.items():
            frame = frame.dropna(how="all")
            columns = []
            for column in frame.columns:
                values = frame[column].dropna().tolist()
                columns.append(
                    {
                        "name": str(column),
                        "suggested_role": self._suggest_role(values),
                        "sample_values": [self._cell_to_str(v) for v in values[:3]],
                    }
                )

            described.append(
                {
                    "sheet_name": str(sheet_name),
                    "row_count": int(len(frame)),
                    "columns": columns,
                    "preview": [
                        {str(k): self._cell_to_str(v) for k, v in record.items()}
                        for record in frame.head(PREVIEW_ROWS).to_dict("records")
                    ],
                }
            )

        return {"sheets": described}

    @staticmethod
    def _suggest_role(values: list[Any]) -> str:
        """Guess whether a column is a price point or an attribute.

        Purely a starting suggestion for the admin to correct — nothing imports
        on the strength of it. The rule is just "do the values parse as
        numbers", which is a property of the data rather than of any particular
        industry's column names.
        """
        if not values:
            return "attribute"

        numeric = 0
        for value in values[:20]:
            try:
                number = float(str(value).replace(",", "").strip())
            except (TypeError, ValueError):
                continue
            if not math.isnan(number):
                numeric += 1

        sampled = min(len(values), 20)
        return "price_point" if numeric >= sampled * 0.8 else "attribute"

    @staticmethod
    def _cell_to_str(value: Any) -> str:
        if value is None:
            return ""
        text = str(value).strip()
        return "" if text.lower() == "nan" else text

    # ------------------------------------------------------------------
    # Excel import, step 2 — apply a confirmed mapping
    # ------------------------------------------------------------------

    async def import_excel(
        self,
        tenant_id: str,
        bot_id: Optional[str],
        file_obj: Any,
        mapping: dict[str, Any],
        *,
        replace_existing: bool = True,
        currency: str = "AED",
        vat_rate: float = 0.05,
        transaction_fee_rate: float = 0.04,
        save_mapping: bool = True,
    ) -> dict[str, Any]:
        """Import rows using an admin-confirmed column mapping.

        `mapping` shape:
            name_column:          which column holds the row's human label
            attribute_columns:    columns to store as `attributes`
            price_point_columns:  {excel column: price point key}
            floor_price_point:    which price point key is the floor (optional)

        There is deliberately **no ordering or floor validation** here. The old
        importer hardcoded `opening >= second >= third` and
        `break_even < third_offer`, which assumed both the number of tiers and
        their relationship. A tenant with a single list price, or with tiers
        that ascend, is not doing anything wrong.
        """
        name_column = mapping.get("name_column")
        attribute_columns = list(mapping.get("attribute_columns") or [])
        price_point_columns = dict(mapping.get("price_point_columns") or {})
        floor_price_point = mapping.get("floor_price_point")

        if not name_column:
            raise ValueError("mapping.name_column is required — pick the column holding each row's name.")
        if not price_point_columns:
            raise ValueError("mapping.price_point_columns is required — at least one price column must be mapped.")
        if floor_price_point and floor_price_point not in price_point_columns.values():
            raise ValueError(
                f"floor_price_point '{floor_price_point}' is not one of the mapped price points "
                f"({sorted(set(price_point_columns.values()))})."
            )

        sheets = self._read_workbook(file_obj)

        if replace_existing:
            # Deactivate rather than delete: the previous table stays recoverable,
            # and anything still referencing an old row by id keeps resolving.
            existing = await self.list_items(tenant_id, bot_id, active_only=True)
            for item in existing:
                item.is_active = False
                await item.save()
            logger.info("Deactivated %d existing pricing item(s) before import", len(existing))

        created = 0
        per_sheet: dict[str, int] = {}
        errors: list[str] = []

        for sheet_name, frame in sheets.items():
            sheet_created = 0

            for position, record in enumerate(frame.to_dict("records"), start=2):
                try:
                    name = self._cell_to_str(record.get(name_column))
                    if not name:
                        continue

                    price_points: dict[str, float] = {}
                    for column, key in price_point_columns.items():
                        number = self._to_number(record.get(column))
                        if number is not None:
                            price_points[key] = number

                    if not price_points:
                        errors.append(f"{sheet_name} row {position}: no usable price values, skipped")
                        continue

                    attributes = {}
                    for column in attribute_columns:
                        value = self._cell_to_str(record.get(column))
                        if value:
                            attributes[str(column)] = value

                    await self.create_item(
                        tenant_id,
                        bot_id,
                        name=name,
                        attributes=attributes,
                        price_points=price_points,
                        # The sheet's own name is the segment — this is what
                        # replaces the mandatory UAE/International sheet names.
                        segment=str(sheet_name),
                        floor_price_point=floor_price_point,
                        currency=currency,
                        vat_rate=vat_rate,
                        transaction_fee_rate=transaction_fee_rate,
                    )
                    sheet_created += 1
                except Exception as e:
                    errors.append(f"{sheet_name} row {position}: {e}")

            per_sheet[str(sheet_name)] = sheet_created
            created += sheet_created

        if save_mapping and created:
            await self._save_mapping(tenant_id, bot_id, mapping)

        return {
            "success": created > 0,
            "items_created": created,
            "per_sheet": per_sheet,
            "errors": errors,
        }

    @staticmethod
    def _to_number(value: Any) -> Optional[float]:
        """Parse a spreadsheet cell as a price. Tolerates thousands separators
        and currency symbols, which admins routinely leave in."""
        if value is None:
            return None
        text = str(value).strip().replace(",", "")
        for symbol in ("AED", "USD", "$", "£", "€"):
            text = text.replace(symbol, "")
        text = text.strip()
        if not text:
            return None
        try:
            number = float(text)
        except (TypeError, ValueError):
            return None
        return None if math.isnan(number) else number

    async def _save_mapping(
        self, tenant_id: str, bot_id: Optional[str], mapping: dict[str, Any]
    ) -> None:
        """Remember this bot's column mapping so the next upload of the same
        spreadsheet shape doesn't have to be re-mapped by hand."""
        config_service = ProductConfigService()
        product_id = bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
        updated = await config_service.update_config(
            tenant_id, product_id, {"pricing_column_mapping": mapping}
        )
        if not updated:
            await config_service.create_config(
                tenant_id=tenant_id, product_id=product_id, pricing_column_mapping=mapping
            )

    async def get_saved_mapping(
        self, tenant_id: str, bot_id: Optional[str]
    ) -> Optional[dict[str, Any]]:
        config = await ProductConfigService().get_config(
            tenant_id, bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
        )
        return config.pricing_column_mapping if config else None
