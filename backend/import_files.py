"""Read bounded, value-only transfer and staff-event sheets. No source files are persisted."""
import csv
import io
import re
import zipfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from fastapi import HTTPException
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 1000
MAX_COLUMNS = 40
IST = timezone(timedelta(hours=5, minutes=30))
PAYMENTS = {
    "transaction_id": ["txn_id", "reference", "ref_no", "utr", "transfer_id", "record_id"],
    "sender": ["from_account", "sender_id", "sender_account", "source", "payer", "nameOrig", "debit_account"],
    "recipient": ["to_account", "receiver", "receiver_id", "receiver_account", "beneficiary", "payee", "nameDest", "credit_account"],
    "amount": ["amount_inr", "value", "txn_amount", "transfer_amount", "inr", "amount_rs"],
    "timestamp": ["transaction_time", "date_time", "transfer_time", "date", "transaction_date", "created_at", "txn_date"],
    "channel": ["mode", "payment_mode", "rail"],
    "type": ["txn_type", "transaction_type"],
    "currency": ["ccy"],
    "processed_by": ["employee_id", "employee", "staff_id"],
}
ACTIVITY = {
    "employee_id": ["staff_id", "employee", "agent_id"],
    "account": ["account_id", "entity_ref", "customer_account", "sender_account"],
    "action": ["event", "activity", "event_type"],
    "timestamp": ["event_time", "date_time", "time", "created_at"],
    "assigned": ["assigned_to_employee", "is_assigned", "assigned_account"],
}
ACTION_NAMES = {
    "view": "VIEW", "access": "VIEW", "viewaccount": "VIEW", "accountview": "VIEW",
    "changephone": "CHANGE_PHONE", "updatephone": "CHANGE_PHONE", "phonechange": "CHANGE_PHONE",
    "changeemail": "CHANGE_EMAIL", "updateemail": "CHANGE_EMAIL",
    "addbeneficiary": "ADD_BENEFICIARY", "changepayee": "ADD_BENEFICIARY",
    "changelimit": "CHANGE_LIMIT", "updatelimit": "CHANGE_LIMIT",
}
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@+-]{0,63}")


def key(text):
    return re.sub("[^a-z0-9]", "", text.casefold())


def sheet_rows(name, content):
    if not content or len(content) > MAX_BYTES:
        raise ValueError("Choose a non-empty file up to 2 MB.")
    suffix = Path(name or "").suffix.lower()
    if suffix == ".csv":
        text = content.decode("utf-8-sig")
        if "\x00" in text:
            raise ValueError("Save the CSV as UTF-8.")
        delimiter = max(",;\t", key=text.splitlines()[0].count)
        yield from csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    elif suffix == ".xlsx":
        source = io.BytesIO(content)
        with zipfile.ZipFile(source) as z:
            files = z.infolist()
            if len(files) > 150 or sum(f.file_size for f in files) > 12 * 1024 * 1024:
                raise ValueError("Workbook too large. Export the first sheet to CSV.")
            if any(f.flag_bits & 1 or f.filename.endswith(".bin") for f in files):
                raise ValueError("Use an unencrypted workbook without macros.")
        book = load_workbook(source, read_only=True, data_only=False, keep_links=False)
        try:
            if len(book.worksheets) != 1:
                raise ValueError("Use one worksheet per file.")
            sheet = book.worksheets[0]
            sheet.reset_dimensions()
            for row in sheet.iter_rows(max_row=MAX_ROWS + 2, max_col=MAX_COLUMNS + 1):
                if any(c.data_type in ("f", "e") for c in row):
                    raise ValueError("Replace spreadsheet formulas and error cells with values.")
                values = [c.value for c in row]
                while values and values[-1] is None:
                    values.pop()
                yield values
        finally:
            book.close()
    else:
        raise ValueError("Choose a .csv or .xlsx file.")


def read_table(upload, kind, overrides):
    schema = PAYMENTS if kind == "payments" else ACTIVITY
    try:
        content = upload.file.read(MAX_BYTES + 1)
        iterator = sheet_rows(upload.filename, content)
        header = [str(v or "").strip() for v in next(iterator, [])]
        if not header or len(header) > MAX_COLUMNS or not all(header):
            raise ValueError("Use 1–40 columns with non-empty headings in the first row.")
        if len(set(header)) != len(header) or any(len(c) > 100 for c in header):
            raise ValueError("Use unique headings up to 100 characters.")
        rows = []
        for number, raw in enumerate(iterator, 2):
            if number > MAX_ROWS + 1:
                raise ValueError(f"Limit the sheet to {MAX_ROWS} data rows.")
            values = [str(v).strip() if v is not None else "" for v in raw]
            if not any(values):
                continue
            if len(values) > len(header) or any(len(v) > 512 for v in values):
                raise ValueError(f"Row {number} has extra cells or a value over 512 characters.")
            rows.append((number, dict(zip(header, values))))
        if not rows:
            raise ValueError("No data rows found.")
    except (ValueError, csv.Error) as exc:
        raise HTTPException(422, f"{kind.title()} — {exc}") from exc
    except (OSError, TypeError, IndexError, KeyError, InvalidFileException, zipfile.BadZipFile, RuntimeError) as exc:
        raise HTTPException(422, f"Cannot read {kind}. Check the file format.") from exc
    except Exception as exc:
        # XML parser exceptions vary across openpyxl backends. Never echo file contents.
        raise HTTPException(422, f"Invalid {kind} workbook.") from exc
    mapping = {}
    for field, aliases in schema.items():
        names = {key(s) for s in [field, *aliases]}
        matches = [column for column in header if key(column) in names]
        choice = overrides.get(field, matches[0] if len(matches) == 1 else "")
        if choice and choice not in header:
            raise HTTPException(422, "A selected column is missing. Check the mapping.")
        mapping[field] = choice
    required = list(schema)[:5]
    public = {"columns": header, "mapping": mapping, "required": required, "count": len(rows),
              "preview": [[row.get(h, "")[:55] for h in header] for _, row in rows[:3]]}
    mapped = [v for v in mapping.values() if v]
    if any(not mapping[c] for c in required) or len(mapped) != len(set(mapped)):
        return public, [], [{"file": kind, "row": 1, "issue": "Map each required field to a distinct column."}]
    records, errors, seen = [], [], set()
    for number, row in rows:
        try:
            data = {f: row.get(column, "") for f, column in mapping.items()}
            parsed = payment(data) if kind == "payments" else activity(data)
            identity = parsed["transaction_id"] if kind == "payments" else tuple(parsed.values())
            if identity in seen:
                raise ValueError("Duplicate transaction ID." if kind == "payments" else "Duplicate employee event.")
            seen.add(identity)
            records.append(parsed)
        except ValueError as exc:
            errors.append({"file": kind, "row": number, "issue": str(exc)})
    return public, records, errors


def identifier(value, field):
    if not IDENTIFIER.fullmatch(value):
        raise ValueError(f"Check {field}. Use a short anonymised ID without spaces.")
    return value


def timestamp(value):
    try:
        if len(value) <= 10 or not re.search(r"\d:\d\d", value):
            raise ValueError()
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST)
        utc = dt.astimezone(timezone.utc)
        if not 1900 <= utc.year <= 2100:
            raise ValueError()
        return utc.isoformat(timespec="milliseconds")
    except (OverflowError, ValueError):
        raise ValueError("Use YYYY-MM-DD HH:MM (1900–2100) with an optional time zone. Default is IST.") from None


def payment(row):
    sender = identifier(row["sender"], "sender")
    recipient = identifier(row["recipient"], "recipient")
    if sender == recipient:
        raise ValueError("Sender and recipient must differ.")
    if row["currency"].upper() not in ("", "INR"):
        raise ValueError("Only INR payments are supported.")
    amount = row["amount"].removeprefix("₹").strip()
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{2})*,[0-9]{3}|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,2})?", amount):
        raise ValueError("Use a positive INR amount with up to two decimal places.")
    amount = Decimal(amount.replace(",", ""))
    if not 0 < amount <= 10**10:
        raise ValueError("Amount must be positive and at most 10 billion INR.")
    kind = (row["type"] or "TRANSFER").upper().replace(" ", "_")
    if kind not in {"TRANSFER", "PAYMENT", "CASH_IN", "CASH_OUT", "DEBIT"}:
        raise ValueError("Use TRANSFER, PAYMENT, CASH_IN, CASH_OUT or DEBIT, or unmap type.")
    return dict(transaction_id=identifier(row["transaction_id"], "transaction ID"),
                sender_account=sender, receiver_account=recipient, amount=float(amount),
                timestamp=timestamp(row["timestamp"]), type=kind,
                channel=identifier(row["channel"] or "OTHER", "channel").upper(),
                processed_by=identifier(row["processed_by"], "employee ID") if row["processed_by"] else None)


def activity(row):
    action = ACTION_NAMES.get(key(row["action"]))
    if not action:
        raise ValueError("Use VIEW, CHANGE_PHONE, CHANGE_EMAIL, CHANGE_LIMIT or ADD_BENEFICIARY.")
    flag = row["assigned"].casefold()
    if flag not in {"yes", "no", "true", "false", "0", "1"}:
        raise ValueError("Assigned must be yes or no.")
    return dict(employee_id=identifier(row["employee_id"], "employee ID"),
                entity_ref=identifier(row["account"], "account ID"), action=action,
                timestamp=timestamp(row["timestamp"]), assigned=flag in ("yes", "true", "1"))
