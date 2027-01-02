"""Skróty pozycji i wyciągów. Ten sam wiersz z pliku daje zawsze ten sam skrót, więc ponowne wgranie nic nie dopisuje."""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.bank.numer import znormalizuj


def skrot_pozycji(
    rachunek: str | None,
    data_waluty: date,
    data_ksiegowania: date | None,
    kwota: Decimal,
    saldo_po: Decimal | None,
    opis: str,
    kontrahent_rachunek: str | None,
    referencja: str | None,
    numer: int,
) -> str:
    # `numer` liczy powtórki tych samych pól w jednym pliku. Pierwsze wystąpienie nie ma przyrostka,
    # bo inaczej każda pozycja z powtórzonym wierszem dostałaby skrót inny niż przy pierwszym wgraniu.
    pola = [
        _numer(rachunek),
        data_waluty.isoformat(),
        _data(data_ksiegowania),
        _kwota(kwota),
        "" if saldo_po is None else _kwota(saldo_po),
        _bez_bialych(opis),
        _numer(kontrahent_rachunek),
        _bez_bialych(referencja or ""),
    ]
    if numer > 1:
        pola.append(str(numer))
    return _skrot(pola)


def skrot_wyciagu(
    rachunek: str | None,
    numer: str | None,
    data_otwarcia: date | None,
    saldo_otwarcia: Decimal | None,
    data_zamkniecia: date | None,
    saldo_zamkniecia: Decimal | None,
    skroty_pozycji: tuple[str, ...],
) -> str:
    if saldo_otwarcia is not None:
        return _skrot(
            [
                "mt940",
                rachunek or "",
                numer or "",
                _data(data_otwarcia),
                _kwota(saldo_otwarcia),
                _data(data_zamkniecia),
                "" if saldo_zamkniecia is None else _kwota(saldo_zamkniecia),
            ]
        )
    # Bez salda otwarcia wyciąg nie ma własnej tożsamości, więc opisują go jego pozycje.
    return _skrot(["csv", rachunek or "", *skroty_pozycji])


def _skrot(pola: list[str]) -> str:
    return hashlib.sha256("|".join(pola).encode("utf-8")).hexdigest()


def _kwota(kwota: Decimal) -> str:
    return f"{kwota:.2f}"


def _data(dzien: date | None) -> str:
    return "" if dzien is None else dzien.isoformat()


def _numer(numer: str | None) -> str:
    return "" if numer is None else znormalizuj(numer)


def _bez_bialych(tekst: str) -> str:
    return "".join(tekst.split())
