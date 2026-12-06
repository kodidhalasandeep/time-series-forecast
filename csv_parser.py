import csv
import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple
import yaml
from src.models.canonical import CanonicalTransaction, Direction


@dataclass
class ParseResult:
    file_name: str
    file_sha256: str
    bank_code: str
    valid_records: List[CanonicalTransaction] = field(default_factory=list)
    malformed_rows: List[Tuple[int, Dict[str, str], str]] = field(default_factory=list)


class StreamingCSVParser:
    def __init__(self, config_path: str | Path) -> None:
        with open(config_path, "r", encoding="utf-8") as f:
            self.config = yaml.safe_load(f)
        self.bank_code: str = self.config["bank_code"]
        self.col_map: Dict[str, str] = self.config["columns"]

    @staticmethod
    def compute_sha256(file_path: Path) -> str:
        sha256 = hashlib.sha256()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                sha256.update(chunk)
        return sha256.hexdigest()

    def parse_file(self, file_path: str | Path) -> ParseResult:
        path = Path(file_path)
        file_hash = self.compute_sha256(path)
        result = ParseResult(file_name=path.name, file_sha256=file_hash, bank_code=self.bank_code)

        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            headers = next(reader, None)
            if not headers:
                return result
            if len(headers) != len(set(headers)):
                result.malformed_rows.append((1, {}, "Duplicate column headers detected"))
                return result

            dict_reader = csv.DictReader(f, fieldnames=headers)
            for row_num, row in enumerate(dict_reader, start=2):
                if None in row or any(v is None for v in row.values()):
                    result.malformed_rows.append((row_num, dict(row), "Truncated or extra columns"))
                    continue
                txn, error = self._parse_row(row)
                if error or txn is None:
                    result.malformed_rows.append((row_num, row, error or "Unknown error"))
                else:
                    result.valid_records.append(txn)
        return result

    def _parse_row(self, row: Dict[str, str]) -> Tuple[Optional[CanonicalTransaction], Optional[str]]:
        try:
            txn_id = row[self.col_map["txn_id"]].strip()
            if not txn_id:
                return None, "Missing txn_id"

            raw_amount = row[self.col_map["amount"]].replace(",", "").strip()
            amount = Decimal(raw_amount)
            if amount <= Decimal("0"):
                return None, "Amount must be positive"

            txn_date = datetime.strptime(
                row[self.col_map["txn_date"]].strip(), self.config["date_format"]
            )
            settlement_date = datetime.strptime(
                row[self.col_map["settlement_date"]].strip(), self.config["settlement_date_format"]
            ).date()

            direction = Direction(row[self.col_map["direction"]].strip().upper())

            return CanonicalTransaction(
                txn_id=txn_id,
                txn_date=txn_date,
                amount=amount,
                currency=row[self.col_map["currency"]],
                direction=direction,
                counterparty_name=row.get(self.col_map["counterparty_name"], "").strip() or None,
                counterparty_account=row.get(self.col_map["counterparty_account"], "").strip() or None,
                bank_ref=row.get(self.col_map["bank_ref"], "").strip() or None,
                narration=row.get(self.col_map["narration"], "").strip() or None,
                settlement_date=settlement_date,
            ), None
        except (KeyError, ValueError, InvalidOperation) as exc:
            return None, str(exc)