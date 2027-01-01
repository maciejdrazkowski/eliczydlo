"""Stałe i pomocniki goldenów z pola (katalog `tests/golden_pole/`).

Stałe opisują fikcyjną firmę kowalski.example: NIP, nazwa i data
rozpoczęcia działalności są te same co w śledzonym `config.toml`. Moduł nie
zawiera nic, czego program miałby sam nie umieć: to dane wejściowe
scenariuszy i ich oczekiwane wyniki.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE as XSD_DIR
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.kpir import model as kpir_model
from tests.stare_fikstury import NIP_TESTOWY

#: NIP firmy kowalski.example: ten sam co `NIP_TESTOWY` w `tests/conftest.py`
#: i co `[firma] nip` w przykładowym `config.toml`.
NIP_FIRMY = NIP_TESTOWY
NAZWA_FIRMY = "kowalski.example Jan Kowalski"

#: Działalność rozpoczęta 14.07.2026 (`[dzialalnosc] data_rozpoczecia`
#: w `config.toml`).
DATA_ROZPOCZECIA = "2026-07-14"
MIESIAC_STARTU = "2026-07"

#: Nabywca pierwszych faktur sprzedaży firmy. Podmiot powiązany, więc jego
#: faktury mają znacznik TP (`rejestr_vat/README.md`).
NIP_POWIAZANY = "1122003023"
NAZWA_POWIAZANY = "P.P.H.U. „Orion” Anna Zielińska"

#: Wzorce w `dane/`: `kpir-2026.csv`, `remanenty.csv` i
#: `dziennik-zdarzen.jsonl` to eksporty po zapisaniu zerowego remanentu
#: początkowego (`test_golden_pole_remanent_2026.py`), a
#: `JPK_V7M_2026-09.xml` to zerowa deklaracja za wrzesień 2026 wytworzona dla
#: zamrożonej chwili (`test_golden_pole_jpk_v7m_09_2026.py`).
DANE = Path(__file__).resolve().parent / "dane"

#: Plik schemy JPK_V7M(3), walidujący deklaracje z `jpk.v7m`.
XSD_JPK_V7M = XSD_DIR / "JPK_V7M(3)_schemat.xsd"


def zapisz_remanent_poczatkowy_2026(conn: sqlite3.Connection) -> int:
    """Remanent początkowy 2026: spis z natury na 14.07.2026 wyszedł 0 zł,
    więc spis nie ma żadnej pozycji."""
    return kpir_model.zapisz_remanent_poczatkowy(
        conn, 2026, date(2026, 7, 14), Decimal("0"), pozycje=[]
    )


def dodaj_fakture_sprzedazy_powiazany(
    conn: sqlite3.Connection,
    *,
    numer: str,
    data_wystawienia: str,
    nr_ksef: str,
    pozycje: tuple[tuple[str, str, str, bool], ...],
    data_sprzedazy: str | None = None,
    koryguje: int | None = None,
    typ_korekty: int | None = None,
) -> int:
    """Zapisuje fakturę sprzedaży (korygującą, gdy podano `koryguje`) w
    tabelach faktur i zwraca jej id.

    Pozycja to `(stawka, netto, vat, wiersz „przed”)`: korekta ma wiersze
    „przed” i „po”. Do rejestru VAT i do nagłówka faktury idzie ich różnica „po minus przed”.

    Faktura trafia do bazy z pominięciem wystawienia w KSeF. Golden sprawdza
    księgę i rejestr VAT, a nie dokument: wystawienie wymaga numeru rachunku
    sprzedawcy, a golden z pola nie przechowuje numerów kont.
    """
    seria = "FK" if koryguje is not None else "FV"
    rok, nr_w_roku = int(numer.split("/")[1]), int(numer.split("/")[2])
    sumy = [Decimal("0"), Decimal("0")]
    for _, netto, vat, stan_przed in pozycje:
        znak = -1 if stan_przed else 1
        sumy[0] += znak * Decimal(netto)
        sumy[1] += znak * Decimal(vat)
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef, seria,
            koryguje_fakture_id, typ_korekty
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Warszawa', 'vat', ?, ?, ?, 'przyjeta', ?, ?, ?, ?)
        """,
        (
            numer,
            rok,
            nr_w_roku,
            data_wystawienia,
            data_sprzedazy or data_wystawienia,
            NIP_FIRMY,
            NIP_POWIAZANY,
            NAZWA_POWIAZANY,
            str(sumy[0]),
            str(sumy[1]),
            str(sumy[0] + sumy[1]),
            nr_ksef,
            seria,
            koryguje,
            typ_korekty,
        ),
    )
    faktura_id = wymagany_lastrowid(cur)
    for lp, (stawka, netto, vat, stan_przed) in enumerate(pozycje, start=1):
        netto_p, vat_p = Decimal(netto), Decimal(vat)
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto, stan_przed
            ) VALUES (?, ?, 'Usługa programistyczna', '1', 'szt', ?, ?, ?, ?, ?, ?)
            """,
            (faktura_id, lp, netto, netto, stawka, vat, str(netto_p + vat_p), stan_przed),
        )
    conn.commit()
    return faktura_id
