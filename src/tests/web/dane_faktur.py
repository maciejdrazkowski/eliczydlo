"""Dane i pomocniki testów ekranów (faktury, KSeF, kontrahenci).

Zasiewanie idzie SQL-em w piaskownicy (jak `tests/test_gui_faktury_zakup.py`),
a skutki czyta ten sam SQL — testy porównują dane widoku z wynikiem tej samej
funkcji `polecenia.*`, nie z liczbą wpisaną w teście.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from eliczydlo.faktury.fa3 import _NS_MAIN
from eliczydlo.klienci import sesja as sesja_bazy

TOKEN = "token-fala2-0123456789abcdef"


def wstaw_fakture_zakupu(
    conn: sqlite3.Connection,
    *,
    faktura_id: int = 1,
    nr_ksef: str = "KSEF-ZAKUP-1",
    numer: str = "FV/ZAKUP/1",
    netto: str = "1000.00",
    vat: str = "230.00",
    brutto: str = "1230.00",
    data_wystawienia: str = "2026-08-05",
    sprzedawca_nip: str = "1112223344",
    status_xsd: str = "ok",
    waluta: str = "PLN",
) -> int:
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            status_walidacji_xsd
        ) VALUES (?, ?, ?, ?, 'Dostawca Testowy', '1122003017',
                  ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            faktura_id, nr_ksef, numer, sprzedawca_nip,
            data_wystawienia, data_wystawienia, data_wystawienia, data_wystawienia,
            netto, vat, brutto, waluta, f"zakup-{faktura_id}.xml", status_xsd,
        ),
    )
    conn.commit()
    return faktura_id


def zapisz_xml_korekty(katalog: Path, nazwa: str, nr_ksef_oryginalu: str | None) -> str:
    """XML korekty KOR z `DaneFaKorygowanej`. Z numerem KSeF to `NrKSeFFaKorygowanej`; `None` to faktura pierwotna spoza
    KSeF, którą opisuje `NrKSeFN` (bez numeru KSeF, więc program nie zna oryginału). Zwraca ścieżkę zapisanego pliku."""
    wskazanie = (
        f"<NrKSeFFaKorygowanej>{nr_ksef_oryginalu}</NrKSeFFaKorygowanej>"
        if nr_ksef_oryginalu is not None
        else "<NrKSeFN>1</NrKSeFN>"
    )
    sciezka = katalog / f"{nazwa}.xml"
    sciezka.write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="{_NS_MAIN}"><Fa><RodzajFaktury>KOR</RodzajFaktury>'
        f"<DaneFaKorygowanej>{wskazanie}</DaneFaKorygowanej>"
        "<Adnotacje><P_16>2</P_16></Adnotacje></Fa></Faktura>",
        encoding="utf-8",
    )
    return str(sciezka)


def wiersz(ustawienia: Any, sql: str, parametry: tuple[Any, ...] = ()) -> tuple[Any, ...]:
    """Pierwszy wiersz zapytania na bazie podmiotu piaskownicy (świeże połączenie)."""
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        wynik = conn.execute(sql, parametry).fetchone()
        return tuple(wynik) if wynik is not None else ()
    finally:
        conn.close()


def liczba(ustawienia: Any, sql: str, parametry: tuple[Any, ...] = ()) -> int:
    return int(wiersz(ustawienia, sql, parametry)[0])


def wiersze(ustawienia: Any, sql: str, parametry: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    conn = sesja_bazy.otworz_baze(ustawienia.cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    try:
        return [tuple(w) for w in conn.execute(sql, parametry).fetchall()]
    finally:
        conn.close()
