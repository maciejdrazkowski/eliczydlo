"""Kalendarz ICS z terminów: stały UID, polskie znaki, zawijanie linii i odmowy zakresu.

Wartości z przykładów kroku N11-3-5. Bajty pliku czyta ten test, a nie kod, który je złożył.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.ordynacja import operacje, operacje_kalendarz, reguly, usluga_kalendarz
from eliczydlo.moduly.ordynacja.kalendarz_ics import Wydarzenie, zbuduj
from eliczydlo.moduly.ordynacja.usluga_kalendarz import PobierzKalendarz, kalendarz
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.operacje.deklaracja import Skutek, WynikPlik
from eliczydlo.silnik.firma import OkresCech
from eliczydlo.silnik.kontekst import Kontekst, ZrodloZobowiazan
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.silnik.zobowiazanie import Zobowiazanie
from tests.atrapy.kontekst import baza_testowa, firma_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 20, 12, 0, tzinfo=WARSZAWA))
RODZAJ_ZALATWIONY = "ordynacja.termin_zalatwiony"


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "kalendarz.sqlite")
    yield polaczenie
    polaczenie.close()


def _kontekst(
    conn: sqlite3.Connection,
    zrodla: tuple[ZrodloZobowiazan, ...] = (),
    *,
    zegar: Zegar = ZEGAR,
) -> Kontekst:
    cechy = firma_testowa().okresy[0].cechy
    firma = replace(firma_testowa(), okresy=(OkresCech(okno=Okno(od=date(2024, 1, 1), do=None), cechy=cechy),))
    return replace(kontekst_testowy(conn), zegar=zegar, firma=firma, zrodla_zobowiazan=zrodla)


def _zobowiazanie(
    *,
    klucz: str = "vat.wplata",
    dzien: date = date(2027, 1, 19),
    ustawowy: date | None = None,
    encja: str = "VAT",
    encja_id: str = "2026-12",
    kwota: Decimal | None = Decimal("1600.00"),
    zostalo: Decimal | None = None,
    powod: Odmowa | None = None,
    nazwa: str = "Zapłata VAT",
) -> Zobowiazanie:
    termin = Termin(
        klucz=klucz,
        nazwa=nazwa,
        najwczesniej=None,
        dzien_ustawowy=dzien if ustawowy is None else ustawowy,
        dzien=dzien,
        podstawy=(),
    )
    return Zobowiazanie(
        klucz=klucz,
        nazwa=nazwa,
        kwota=kwota,
        termin=termin,
        encja=encja,
        encja_id=encja_id,
        zostalo=zostalo,
        zalatwiono=None,
        powod_braku_kwoty=None if powod is None else powod.opis(),
    )


def _zrodlo(obowiazki: tuple[Zobowiazanie, ...], modul: str = "vat") -> ZrodloZobowiazan:
    def zobowiazania(_: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        return tuple(z for z in obowiazki if okres.od <= z.termin.dzien <= okres.do)

    return ZrodloZobowiazan(modul=modul, zobowiazania=zobowiazania)


def _zrodlo_odmowa(modul: str = "pit") -> ZrodloZobowiazan:
    def zobowiazania(_: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
        raise Odmowa(kod="firma.brak_cech", komunikat="Nie da się policzyć.", co_dalej="Uzupełnij dane firmy.")

    return ZrodloZobowiazan(modul=modul, zobowiazania=zobowiazania)


def _kalendarz(k: Kontekst, od: date, do: date, mimo_brakow: bool = False) -> Plik:
    return kalendarz(k, PobierzKalendarz(od=od, do=do, mimo_brakow=mimo_brakow))


def _logiczne(tresc: bytes) -> list[str]:
    # Zwinięte linie RFC 5545 składa się przez usunięcie CRLF i jednej spacji na początku kolejnej części.
    linie: list[str] = []
    for fizyczna in tresc.decode("utf-8").split("\r\n"):
        if fizyczna.startswith(" "):
            linie[-1] += fizyczna[1:]
        elif fizyczna:
            linie.append(fizyczna)
    return linie


def _odescape(tekst: str) -> str:
    wynik: list[str] = []
    znaki = iter(tekst)
    for znak in znaki:
        if znak == "\\":
            nastepny = next(znaki)
            wynik.append("\n" if nastepny == "n" else nastepny)
        else:
            wynik.append(znak)
    return "".join(wynik)


def _wartosci(linie: list[str], prefiks: str) -> list[str]:
    return [linia[len(prefiks) :] for linia in linie if linia.startswith(prefiks)]


def _wydarzenia(linie: list[str]) -> list[list[str]]:
    wydarzenia: list[list[str]] = []
    for linia in linie:
        if linia == "BEGIN:VEVENT":
            wydarzenia.append([])
        elif wydarzenia:
            wydarzenia[-1].append(linia)
    return wydarzenia


def test_dzien_przesuniety_daje_dtstart_dtend_przypomnienie_i_uid_z_dnia_ustawowego(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie(dzien=date(2027, 6, 21), ustawowy=date(2027, 6, 20))
    k = _kontekst(conn, (_zrodlo((z,)),))
    plik = _kalendarz(k, date(2027, 6, 1), date(2027, 6, 30))
    linie = _logiczne(plik.tresc)
    assert "DTSTART;TZID=Europe/Warsaw:20270621T090000" in linie
    assert "DTEND;TZID=Europe/Warsaw:20270621T100000" in linie
    assert "TRIGGER:-P1D" in linie
    assert "TRANSP:TRANSPARENT" in linie
    assert "METHOD:PUBLISH" in linie
    (uid,) = _wartosci(linie, "UID:")
    assert uid.startswith("termin-2027-06-20-")
    assert uid.endswith("@eliczydlo.pl")
    # Pierwszy DESCRIPTION to opis wydarzenia, drugi należy do VALARM z tytułem.
    opisy = [_odescape(v) for v in _wartosci(linie, "DESCRIPTION:")]
    assert opisy[0].endswith("Termin z przepisu: 20.06.2027, przesunięty na dzień roboczy.")
    assert (plik.nazwa, plik.typ_mime) == ("terminy-2027-06-01_2027-06-30.ics", "text/calendar")


def test_ponowny_eksport_ma_ten_sam_uid_mimo_zmiany_nazwy_kwoty_i_znacznika(conn: sqlite3.Connection) -> None:
    pierwszy = _zobowiazanie(nazwa="Zapłata VAT", kwota=Decimal("1600.00"))
    drugi = _zobowiazanie(nazwa="Inna nazwa", kwota=Decimal("900.00"))
    linie_1 = _logiczne(_kalendarz(_kontekst(conn, (_zrodlo((pierwszy,)),)), date(2027, 1, 1), date(2027, 1, 31)).tresc)
    linie_2 = _logiczne(
        _kalendarz(
            _kontekst(conn, (_zrodlo((drugi,)),), zegar=Zegar(datetime(2027, 1, 25, 12, 0, tzinfo=WARSZAWA))),
            date(2027, 1, 1),
            date(2027, 1, 31),
        ).tresc
    )
    assert _wartosci(linie_1, "UID:") == _wartosci(linie_2, "UID:")
    assert _wartosci(linie_1, "DTSTAMP:") == ["20270120T110000Z"]
    assert _wartosci(linie_2, "DTSTAMP:") == ["20270125T110000Z"]


def test_dwa_terminy_tego_samego_dnia_z_roznym_encja_id_maja_rozne_uid(conn: sqlite3.Connection) -> None:
    a = _zobowiazanie(encja_id="2026-11")
    b = _zobowiazanie(encja_id="2026-12")
    linie = _logiczne(_kalendarz(_kontekst(conn, (_zrodlo((a, b)),)), date(2027, 1, 1), date(2027, 1, 31)).tresc)
    uidy = _wartosci(linie, "UID:")
    assert len(uidy) == 2
    assert len(set(uidy)) == 2


def test_dwa_terminy_z_tym_samym_wskazaniem_dostaja_koncowke_minus_dwa(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie()
    linie = _logiczne(_kalendarz(_kontekst(conn, (_zrodlo((z, z)),)), date(2027, 1, 1), date(2027, 1, 31)).tresc)
    skrot = hashlib.sha256("vat.wplata|VAT|2026-12|2027-01-19".encode("utf-8")).hexdigest()[:16]
    assert sorted(_wartosci(linie, "UID:")) == sorted(
        [
            f"termin-2027-01-19-{skrot}@eliczydlo.pl",
            f"termin-2027-01-19-{skrot}-2@eliczydlo.pl",
        ]
    )


def test_termin_wykonany_ma_zrobione_bez_przypomnienia_i_zachowuje_uid(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie()
    k = _kontekst(conn, (_zrodlo((z,)),))
    przed = _logiczne(_kalendarz(k, date(2027, 1, 1), date(2027, 1, 31)).tresc)
    usluga_zapisy.zapisz_oswiadczenie(
        k,
        RODZAJ_ZALATWIONY,
        f"{z.klucz}|{z.encja}|{z.encja_id}",
        Okres(z.termin.dzien_ustawowy, z.termin.dzien_ustawowy),
        "zalatwiony",
        date(2027, 1, 18),
    )
    po = _logiczne(_kalendarz(k, date(2027, 1, 1), date(2027, 1, 31)).tresc)
    assert _wartosci(po, "UID:") == _wartosci(przed, "UID:")
    assert _wartosci(po, "SUMMARY:") == ["Zrobione: Zapłata VAT"]
    assert "TRIGGER:-P1D" not in po
    assert not any(linia.startswith("BEGIN:VALARM") for linia in po)


def test_brak_kwoty_z_powodem_daje_opis_kwota_nieznana(conn: sqlite3.Connection) -> None:
    powod = Odmowa(kod="ordynacja.kwota_nieznana", komunikat="Nie znamy kwoty.", co_dalej="Wpisz kwotę.")
    z = _zobowiazanie(kwota=None, powod=powod)
    linie = _logiczne(_kalendarz(_kontekst(conn, (_zrodlo((z,)),)), date(2027, 1, 1), date(2027, 1, 31)).tresc)
    opisy = [_odescape(v) for v in _wartosci(linie, "DESCRIPTION:")]
    assert opisy[0] == "Kwota nieznana."


def test_polskie_znaki_i_dlugie_linie_wracaja_bez_zmian(conn: sqlite3.Connection) -> None:
    nazwa = "Zapłata, część 1; „Zaliczka” \\ żółć ąęśćńł " * 3
    z = _zobowiazanie(nazwa=nazwa, kwota=None)
    tresc = _kalendarz(_kontekst(conn, (_zrodlo((z,)),)), date(2027, 1, 1), date(2027, 1, 31)).tresc
    fizyczne = tresc.decode("utf-8").split("\r\n")
    assert fizyczne[-1] == ""
    assert all(len(linia.encode("utf-8")) <= 75 for linia in fizyczne[:-1])
    assert any(linia.startswith(" ") for linia in fizyczne)
    linie = _logiczne(tresc)
    (tytul,) = _wartosci(linie, "SUMMARY:")
    assert _odescape(tytul) == nazwa


def test_zbuduj_zawija_linie_po_znakach_a_nie_po_oktetach() -> None:
    tytul = "ą" * 60
    wydarzenie = Wydarzenie(
        uid="termin-2027-01-19-x@eliczydlo.pl",
        dzien=date(2027, 1, 19),
        tytul=tytul,
        opis="",
        przypomnienie=False,
    )
    tresc = zbuduj((wydarzenie,), wytworzono=datetime(2027, 1, 20, 12, 0, tzinfo=WARSZAWA))
    fizyczne = tresc.decode("utf-8").split("\r\n")
    (linia,) = [linia for linia in _logiczne(tresc) if linia.startswith("SUMMARY:")]
    assert linia == f"SUMMARY:{tytul}"
    assert all(len(linia.encode("utf-8")) <= 75 for linia in fizyczne[:-1])


def test_zbuduj_bez_strefy_w_czasie_wytworzenia_to_blad() -> None:
    with pytest.raises(ValueError):
        zbuduj((), wytworzono=datetime(2027, 1, 20, 12, 0))


def test_zbuduj_nie_zalezy_od_kolejnosci_wejscia() -> None:
    a = Wydarzenie(uid="termin-2027-06-20-aaaa@eliczydlo.pl", dzien=date(2027, 6, 21), tytul="A", opis="", przypomnienie=True)
    b = Wydarzenie(uid="termin-2027-03-01-bbbb@eliczydlo.pl", dzien=date(2027, 3, 1), tytul="B", opis="", przypomnienie=True)
    czas = datetime(2027, 1, 20, 12, 0, tzinfo=WARSZAWA)
    assert zbuduj((a, b), wytworzono=czas) == zbuduj((b, a), wytworzono=czas)


def test_brak_terminow_daje_plik_z_sama_strefa(conn: sqlite3.Connection) -> None:
    tresc = _kalendarz(_kontekst(conn), date(2027, 1, 1), date(2027, 1, 31)).tresc
    linie = _logiczne(tresc)
    assert linie[0] == "BEGIN:VCALENDAR"
    assert linie[-1] == "END:VCALENDAR"
    assert "BEGIN:VTIMEZONE" in linie
    assert _wydarzenia(linie) == []


def test_do_przed_od_i_ten_sam_dzien(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    with pytest.raises(Odmowa) as przed:
        _kalendarz(k, date(2027, 1, 20), date(2027, 1, 19))
    assert (przed.value.kod, przed.value.pole) == ("ordynacja.kalendarz_okres", "do")
    assert _kalendarz(k, date(2027, 1, 20), date(2027, 1, 20)).tresc.startswith(b"BEGIN:VCALENDAR")


@pytest.mark.parametrize(
    ("od", "do", "dopuszczony"),
    [
        (date(2027, 12, 14), date(2028, 12, 14), True),
        (date(2027, 12, 14), date(2028, 12, 15), False),
        (date(2028, 2, 29), date(2029, 2, 28), True),
        (date(2028, 2, 29), date(2029, 3, 1), False),
    ],
)
def test_zakres_najwyzej_rok_z_dniem_29_lutego(conn: sqlite3.Connection, od: date, do: date, dopuszczony: bool) -> None:
    k = _kontekst(conn)
    if dopuszczony:
        assert _kalendarz(k, od, do).nazwa == f"terminy-{od.isoformat()}_{do.isoformat()}.ics"
        return
    with pytest.raises(Odmowa) as blad:
        _kalendarz(k, od, do)
    assert (blad.value.kod, blad.value.pole) == ("ordynacja.kalendarz_za_dlugi", "do")


def test_niepelny_zakres_odmawia_bez_mimo_brakow_a_z_nimi_daje_plik_z_reszta(conn: sqlite3.Connection) -> None:
    z = _zobowiazanie()
    k = _kontekst(conn, (_zrodlo((z,)), _zrodlo_odmowa("pit")))
    with pytest.raises(Odmowa) as blad:
        _kalendarz(k, date(2027, 1, 1), date(2027, 1, 31))
    assert (blad.value.kod, blad.value.pole) == ("ordynacja.kalendarz_niepelny", "mimo_brakow")
    assert blad.value.komunikat == "Nie sprawdzono terminów: PIT."
    linie = _logiczne(_kalendarz(k, date(2027, 1, 1), date(2027, 1, 31), mimo_brakow=True).tresc)
    assert len(_wydarzenia(linie)) == 1


def test_operacja_kalendarza_jest_odczytem_pliku_do_ekranu_terminow() -> None:
    (op,) = [op for op in operacje_kalendarz.OPERACJE if op.klucz == "ordynacja.kalendarz_ics"]
    assert op.skutek is Skutek.ODCZYT
    assert isinstance(op.wynik, WynikPlik)
    assert (op.wynik.limit_bajtow, op.ekran, op.menu) == (2_000_000, "/terminy", None)
    assert any(op.klucz == "ordynacja.kalendarz_ics" for op in operacje.OPERACJE)


def test_kody_kalendarza_sa_w_rejestrze_ordynacji() -> None:
    assert set(usluga_kalendarz.KODY_ODMOW) <= set(reguly.KODY_ODMOW)
