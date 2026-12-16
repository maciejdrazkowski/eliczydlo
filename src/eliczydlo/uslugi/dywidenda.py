"""Usługa dywidendy, zaliczki i odsetek od pożyczki wspólnika: jedyna droga zapisu dla CLI, okna i strony.

Każda odmowa jest sprawdzana PRZED zapisem wiersza (`podatki.dywidenda.sprawdz_wpis`, daty, kartoteka
CIT). Wpis i dziennik idą w jednej transakcji. Podatek liczy się przy wpisie i zapisuje w wierszu,
żeby późniejsza zmiana stawki nie przepisała wypłaty, która już się odbyła.

Bilans spółki (KSH art. 233 § 1) sprawdza się, gdy są księgi za rok obrotowy wypłaty. Gdy ich nie
ma, wynik niesie komunikat, że warunku nie sprawdzono: brak ksiąg nie jest zgodą na wypłatę."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import art233
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import sprawozdanie as ksiegi_sprawozdanie
from eliczydlo.podatki import dywidenda as podatki_dywidenda
from eliczydlo.podatki import pit8ar
from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi.ksiegi_dokumenty import wymagaj_spolki_wspolnika
from eliczydlo.uslugi.wejscie import operacja

#: Pozycje bilansu pasywów, z których liczy się art. 233 (`ksiegi/zal5` mapowanie).
_POZYCJA_KAPITAL_ZAKLADOWY = "A.I"
_POZYCJA_KAPITAL_ZAPASOWY = "A.II"
_POZYCJA_ZYSK_Z_LAT = "A.V"
_POZYCJA_WYNIK_NETTO = "A.VI"


@dataclass(frozen=True)
class WynikDywidendy:
    """Zapisana dywidenda albo zaliczka: podatek, terminy i ostrzeżenia dla wpisującego."""

    id: int
    rodzaj: str
    wspolnik: str
    kwota: Decimal
    pit: Decimal
    termin_wplaty: date
    termin_pit8ar: date
    wiersz: pit8ar.WierszPit8ar
    ostrzezenia: tuple[str, ...]


@dataclass(frozen=True)
class WynikOdsetek:
    """Zapisane odsetki od pożyczki wspólnika: podatek i termin wpłaty."""

    id: int
    wspolnik: str
    kwota: Decimal
    pit: Decimal
    termin_wplaty: date
    termin_pit8ar: date
    wiersz: pit8ar.WierszPit8ar


def _grosze(kwota: Decimal) -> int:
    return int((kwota * 100).quantize(Decimal("1")))


def _wspolnik(tekst: str) -> str:
    wspolnik = tekst.strip()
    if not wspolnik:
        raise NieprawidloweDaneError("Podaj nazwę wspólnika, której program użyje w zapisie.", kod="dywidenda.wspolnik")
    return wspolnik


def _sprawdz_kartoteke_cit(conn: sqlite3.Connection, data_wyplaty: date | None) -> None:
    """Spółka na ryczałcie: dywidenda z zysku estońskiego wymaga pomniejszenia z art. 30a ust. 19,
    którego program nie liczy. Odmowa zamiast podatku z 19 % bez tego pomniejszenia."""
    if data_wyplaty is None:
        return
    profil = uslugi_cit.profil_lub_brak(conn, na_dzien=data_wyplaty)
    if profil is not None and profil.status_podatnika == "ryczalt":
        raise NieprawidloweDaneError(
            "Kartoteka CIT ma formę ryczałtu od dochodów spółek. Dywidenda z takiego zysku wymaga "
            "pomniejszenia z art. 30a ust. 19 ustawy o PIT, którego program nie liczy: wypłatę "
            "rozlicza się poza programem.",
            kod="dywidenda.ryczalt",
        )


def _ostrzezenia_art233(conn: sqlite3.Connection, rok_obrotowy: int) -> tuple[str, ...]:
    """Ostrzeżenie z bilansu za rok obrotowy, albo komunikat, że bilansu nie ma i nie sprawdzono."""
    okres = ksiegi_model.okres_dla_daty(conn, date(rok_obrotowy, 12, 31))
    if okres is None:
        return (
            f"Brak ksiąg za rok {rok_obrotowy}: ostrzeżenie z KSH art. 233 § 1 nie zostało "
            "sprawdzone z bilansu.",
        )
    sprawozdanie = ksiegi_sprawozdanie.sporzadz(conn, okres=okres)

    def kwota(pozycja: str) -> Decimal:
        return sum((w.kwota for w in sprawozdanie.pasywa if w.pozycja == pozycja), start=Decimal("0"))

    tekst = art233.ostrzezenie(
        kapital_zakladowy=kwota(_POZYCJA_KAPITAL_ZAKLADOWY),
        zapasowy_i_rezerwowe=kwota(_POZYCJA_KAPITAL_ZAPASOWY),
        zysk_lub_strata=kwota(_POZYCJA_ZYSK_Z_LAT) + kwota(_POZYCJA_WYNIK_NETTO),
    )
    return () if tekst is None else (tekst,)


def zapisz_dywidende(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    wspolnik: str,
    rok_obrotowy: int,
    uchwala: date,
    dzien_dywidendy: date | None,
    kwota: Decimal,
    data_wyplaty: date | None,
    podstawa_zaliczki: Decimal | None = None,
) -> WynikDywidendy:
    """Wpis dywidendy albo zaliczki wspólnikowi: podatek 19 % przy wypłacie, termin wpłaty i
    wiersz PIT-8AR. Odmowa, gdy podmiot nie jest spółką z o.o., gdy brakuje daty wypłaty, gdy
    wpis łamie KSH art. 193-195 albo gdy spółka jest na ryczałcie."""
    wymagaj_spolki_wspolnika(cfg)
    wspolnik_n = _wspolnik(wspolnik)
    kwota_g = _grosze(kwota)
    podstawa_g = None if podstawa_zaliczki is None else _grosze(podstawa_zaliczki)
    dzien_wyplaty = podatki_dywidenda.sprawdz_wpis(
        rodzaj=rodzaj,
        uchwala=uchwala,
        dzien_dywidendy=dzien_dywidendy,
        podstawa_zaliczki_grosze=podstawa_g,
        kwota_grosze=kwota_g,
        data_wyplaty=data_wyplaty,
    )
    _sprawdz_kartoteke_cit(conn, dzien_wyplaty)

    stawka = rejestr_regul.wartosc(rejestr_regul.DYWIDENDA_PIT_STAWKA, dzien_wyplaty)
    wiersz = pit8ar.wiersz_pit8ar(przychod=kwota, stawka=stawka)
    termin = terminarz_model.termin_zryczaltowanego_podatku(dzien_wyplaty).data
    termin_8ar = terminarz_model.pit8ar_roczny([dzien_wyplaty.year])[0][0]
    ostrzezenia = _ostrzezenia_art233(conn, rok_obrotowy)

    with operacja(conn, kontekst), transakcja(conn):
        cur = conn.execute(
            """
            INSERT INTO dywidenda (
                rodzaj, rok_obrotowy, wspolnik, uchwala_data, dzien_dywidendy,
                podstawa_zaliczki_grosze, kwota_grosze, data_wyplaty, pit_grosze, termin_wplaty
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rodzaj,
                rok_obrotowy,
                wspolnik_n,
                uchwala.isoformat(),
                None if dzien_dywidendy is None else dzien_dywidendy.isoformat(),
                podstawa_g,
                kwota_g,
                dzien_wyplaty.isoformat(),
                _grosze(wiersz.podatek),
                termin.isoformat(),
            ),
        )
        id_wpisu = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="dywidenda_wpis",
            encja="dywidenda",
            encja_id=id_wpisu,
            dane_po={
                "rodzaj": rodzaj,
                "rok_obrotowy": rok_obrotowy,
                "kwota": str(kwota),
                "pit": str(wiersz.podatek),
                "data_wyplaty": dzien_wyplaty.isoformat(),
                "termin_wplaty": termin.isoformat(),
            },
        )

    return WynikDywidendy(
        id=id_wpisu,
        rodzaj=rodzaj,
        wspolnik=wspolnik_n,
        kwota=kwota,
        pit=wiersz.podatek,
        termin_wplaty=termin,
        termin_pit8ar=termin_8ar,
        wiersz=wiersz,
        ostrzezenia=ostrzezenia,
    )


def zapisz_odsetki_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wspolnik: str,
    kwota: Decimal,
    data_wyplaty: date | None,
) -> WynikOdsetek:
    """Wpis odsetek, które spółka wypłaca wspólnikowi od jego pożyczki: 19 % przy wypłacie
    (PIT art. 30a ust. 1 pkt 1). Odmowa, gdy podmiot nie jest spółką z o.o., i bez daty wypłaty,
    bo od niej liczy się termin wpłaty."""
    wymagaj_spolki_wspolnika(cfg)
    wspolnik_n = _wspolnik(wspolnik)
    kwota_g = _grosze(kwota)
    if kwota_g <= 0:
        raise NieprawidloweDaneError("Kwota odsetek musi być dodatnia.", kod="dywidenda.kwota")
    if data_wyplaty is None:
        raise NieprawidloweDaneError(
            "Brak daty wypłaty odsetek: bez niej nie ma podatku ani terminu wpłaty.",
            kod="dywidenda.brak_daty_wyplaty",
        )

    stawka = rejestr_regul.wartosc(rejestr_regul.ODSETKI_POZYCZKA_PIT_STAWKA, data_wyplaty)
    wiersz = pit8ar.wiersz_pit8ar(przychod=kwota, stawka=stawka)
    termin = terminarz_model.termin_zryczaltowanego_podatku(data_wyplaty).data
    termin_8ar = terminarz_model.pit8ar_roczny([data_wyplaty.year])[0][0]

    with operacja(conn, kontekst), transakcja(conn):
        cur = conn.execute(
            """
            INSERT INTO odsetki_wspolnika (wspolnik, kwota_grosze, data_wyplaty, pit_grosze, termin_wplaty)
            VALUES (?, ?, ?, ?, ?)
            """,
            (wspolnik_n, kwota_g, data_wyplaty.isoformat(), _grosze(wiersz.podatek), termin.isoformat()),
        )
        id_wpisu = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="odsetki_wspolnika_wpis",
            encja="odsetki_wspolnika",
            encja_id=id_wpisu,
            dane_po={
                "kwota": str(kwota),
                "pit": str(wiersz.podatek),
                "data_wyplaty": data_wyplaty.isoformat(),
                "termin_wplaty": termin.isoformat(),
            },
        )

    return WynikOdsetek(
        id=id_wpisu,
        wspolnik=wspolnik_n,
        kwota=kwota,
        pit=wiersz.podatek,
        termin_wplaty=termin,
        termin_pit8ar=termin_8ar,
        wiersz=wiersz,
    )
