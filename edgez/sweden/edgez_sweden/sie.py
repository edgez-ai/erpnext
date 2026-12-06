"""SIE 4i voucher interchange, SIE 4C specification (2025-08-06).

Not a type 4E annual ledger export. No tax calculation or ledger mutation.
"""
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
import re


def quoted(value):
    value = str(value)
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Control characters are not permitted in SIE text")
    # Reject backslashes rather than create ambiguous escaping in recipient parsers.
    if "\\" in value:
        raise ValueError("Backslashes in SIE text require manual normalization")
    return '"' + value.replace('"', '\\"') + '"'


def amount(value):
    try:
        result = Decimal(str(value))
        if not result.is_finite() or result != result.quantize(Decimal("0.01")):
            raise ValueError("SIE amounts must be finite and have at most two decimals")
        return result
    except InvalidOperation as error:
        raise ValueError("Invalid SIE decimal amount") from error


def render(company, orgnr, start, end, accounts, rows, generated=None):
    start, end = date.fromisoformat(str(start)), date.fromisoformat(str(end))
    if start > end:
        raise ValueError("Start must precede end")
    if not re.fullmatch(r"\d{6}-?\d{4}", orgnr):
        raise ValueError("A Swedish organization/person number is required")
    used, groups, objects = {}, defaultdict(list), {1: set(), 6: set()}
    for row in rows:
        day = date.fromisoformat(str(row["posting_date"]))
        if not start <= day <= end:
            raise ValueError("Transaction outside export period")
        account = accounts[row["account"]]
        code = str(account["account_number"] or "")
        if not re.fullmatch(r"[1-9]\d{3}", code):
            raise ValueError("Every exported account needs a four-digit BAS account number")
        if code in used and used[code][0] != row["account"]:
            raise ValueError("Duplicate BAS account numbers")
        used[code] = (row["account"], account["account_name"])
        debit, credit = amount(row["debit"]), amount(row["credit"])
        dims = []
        for number, field in ((1, "cost_center"), (6, "project")):
            if row.get(field):
                objects[number].add(row[field])
                dims.extend([str(number), quoted(row[field])])
        groups[(day, row["voucher_type"], row["voucher_no"])].append(
            (code, debit - credit, " ".join(dims)))
    lines = ["#FLAGGA 0", '#PROGRAM "EdgeZ Sweden" "0.1.0"', "#FORMAT PC8",
             f"#GEN {(generated or date.today()):%Y%m%d}", "#SIETYP 4",
             f"#FNAMN {quoted(company)}", f"#ORGNR {orgnr}", '#VALUTA SEK',
             f'#PROSA "SIE 4i transactions {start} to {end}; no annual balances"']
    for code, (_, name) in sorted(used.items()):
        lines.append(f"#KONTO {code} {quoted(name)}")
    for number, name in ((1, "Kostnadsställe"), (6, "Projekt")):
        if objects[number]:
            lines.append(f"#DIM {number} {quoted(name)}")
            for obj in sorted(objects[number]):
                lines.append(f"#OBJEKT {number} {quoted(obj)} {quoted(obj)}")
    for (day, kind, reference), entries in sorted(groups.items()):
        if sum((value for _, value, _ in entries), Decimal(0)) != 0:
            raise ValueError(f"Unbalanced voucher: {kind} {reference} on {day}")
        # Importing accounting system assigns its own series/number, permitted for 4i.
        lines.extend([f'#VER "" "" {day:%Y%m%d} {quoted(kind + " " + reference)}', "{"])
        for code, value, dims in entries:
            lines.append(f"#TRANS {code} {{{dims}}} {value:.2f}")
        lines.append("}")
    # Never silently replace unsupported characters in names or voucher identifiers.
    return ("\r\n".join(lines) + "\r\n").encode("cp437", errors="strict")
