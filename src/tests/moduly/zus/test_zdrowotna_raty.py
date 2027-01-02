"""Składki zapłacone w ratach ZUS_DRA i składka zdrowotna z rat na bazie z migracjami.

Podział, cofnięcie, brak podziału, część płatnika, przeniesiona składka ręczna i rata składki jedynego wspólnika.

Zegar stoi na 2.01.2027. Dane są fikcyjne. Oczekiwane wartości są z opisu kroku N07-3-1a, a podział wpłaty raty
z przykładu N11-1-10a: rata 1 050 zł z 50 zł odsetek, wpłata 30.04.2026.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.ordynacja import baza_raty, usluga_decyzja, usluga_raty, usluga_raty_dra
from eliczydlo.moduly.ordynacja.dane_decyzja import NosicielRat, NowaRata, Zobowiazanie67a, ZapiszDecyzje
from eliczydlo.moduly.ordynacja.dane_raty import CofnijWplateRaty, WplataRaty, ZaplacRate
from eliczydlo.moduly.ordynacja.dane_raty_dra import CzescDra, CzescWplatyDra
from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi
from eliczydlo.moduly.rdzen import baza as rdzen_baza
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus import usluga_raty as usluga_raty_zus
from eliczydlo.moduly.zus import usluga_wplaty
from eliczydlo.moduly.zus.dane_kartoteka import RodzajSkladki
from eliczydlo.moduly.zus.dane_zdrowotna import PytanieWplat, SkladkaZaplacona
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
PRZEPISY = wczytaj()
NIP_PODMIOTU = "5260250274"
PESEL_WLASCICIELA = "85030700009"
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.ZWOLNIONY
)
DZIEN_WPLATY = date(2026, 4, 30)
KWIECIEN = Okres.miesiac(2026, 4)
MARZEC = Okres.miesiac(2026, 3)
PODZIAL_WPLATY = (
    CzescWplatyDra(rodzaj=CzescDra.SPOLECZNE, kwota=Decimal("700")),
    CzescWplatyDra(rodzaj=CzescDra.ZDROWOTNA, kwota=Decimal("250")),
    CzescWplatyDra(rodzaj=CzescDra.FP_FS, kwota=Decimal("50")),
)


def _firma(cechy: Cechy) -> Firma:
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=cechy),),
    )


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "raty_zus.sqlite")
    with transakcja(conn):
        rdzen_baza.wstaw_podmiot(conn, NIP_PODMIOTU, date(2020, 1, 1), ZEGAR.teraz())
    kontekst = replace(kontekst_testowy(conn), przepisy=PRZEPISY, zegar=ZEGAR, firma=_firma(JDG))
    _osoba(kontekst, "Jan", PESEL_WLASCICIELA, Rola.WLASCICIEL)
    yield kontekst
    conn.close()


def _osoba(k: Kontekst, imie: str, pesel: str, rola: Rola) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowa",
            pesel=pesel,
            data_urodzenia=None,
            kobieta=None,
            nip=None,
            rola=rola,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _osoba_wspolnika(conn: sqlite3.Connection, imie: str) -> int:
    # Zapis wspólnika przez usługę wymaga całej spółki, więc osobę i okno wstawia się wprost.
    kursor = conn.execute(
        "INSERT INTO osoba (imie, nazwisko, rola, data_urodzenia, kobieta, utworzono) "
        "VALUES (?, 'Testowa', 'wspolnik', '1980-05-01', 0, '2026-01-01T00:00:00.000Z')",
        (imie,),
    )
    return int(kursor.lastrowid or 0)


def _okno_wspolnika(conn: sqlite3.Connection, osoba_id: int, licznik: int, mianownik: int, od: date) -> int:
    kursor = conn.execute(
        'INSERT INTO wspolnik (nazwa, udzial_licznik, udzial_mianownik, forma, od, "do", utworzono, osoba_id) '
        "VALUES ('Spółka testowa', ?, ?, 'SKALA', ?, NULL, '2026-01-01T00:00:00.000Z', ?)",
        (licznik, mianownik, od.isoformat(), osoba_id),
    )
    return int(kursor.lastrowid or 0)


def _reczna(conn: sqlite3.Connection, wspolnik_id: int, miesiac: str, rodzaj: str, kwota_gr: int) -> None:
    # Składka ręczna wspólnika to wiersz bez osoby, z oknem wspólnika, jak zapisuje ją N07-1-7.
    conn.execute(
        "INSERT INTO skladka_reczna (osoba_id, wspolnik_id, miesiac, rodzaj, kwota_gr, utworzono) "
        "VALUES (NULL, ?, ?, ?, ?, '2026-01-01T00:00:00.000Z')",
        (wspolnik_id, miesiac, rodzaj, kwota_gr),
    )


def _zus_dra(k: Kontekst, wspolnik_id: str | None = None) -> int:
    """Decyzja ZUS DRA za 2026-03: trzy raty po 1 050 zł, w każdej 50 zł odsetek. Zwraca numer pierwszej raty."""
    terminy = (date(2026, 4, 20), date(2026, 5, 20), date(2026, 6, 22))
    decyzja_id = usluga_decyzja.zapisz_decyzje(
        k,
        ZapiszDecyzje(
            zobowiazanie=Zobowiazanie67a.ZUS_DRA,
            okres="2026-03",
            wspolnik_id=wspolnik_id,
            rodzaj=RodzajUlgi.SKLADKA,
            wniosek=None,
            data_decyzji=date(2026, 4, 1),
            doreczono=None,
            kwota=Decimal("3150"),
            oplata_prolongacyjna=None,
            termin_pierwotny=date(2026, 4, 20),
            raty=tuple(
                NowaRata(nr=nr, termin_podany=termin, kwota=Decimal("1050"), w_tym_odsetki=Decimal("50"))
                for nr, termin in enumerate(terminy, start=1)
            ),
            uwagi=None,
        ),
    )
    return usluga_decyzja.raty(k, NosicielRat.DECYZJA_ORGANU, decyzja_id)[0].id


def _zaplac(
    k: Kontekst, rata_id: int, kwota: str, skladki: tuple[CzescWplatyDra, ...] = ()
) -> WplataRaty:
    return usluga_raty.zaplac_rate(
        k,
        ZaplacRate(rata_id=rata_id, data=DZIEN_WPLATY, kwota=Decimal(kwota), mimo_wplaty=False, skladki=skladki),
    )


def _skladki(
    k: Kontekst, zaplacone: Okres | None = None, naleznosc: Okres | None = None
) -> tuple[SkladkaZaplacona, ...]:
    return usluga_wplaty.skladki_zaplacone(k, PytanieWplat(wspolnik_id=None, zaplacone=zaplacone, naleznosc=naleznosc))


def test_przyjecie_rata_zus_dra_daje_trzy_skladki_za_marzec(k: Kontekst) -> None:
    rata_id = _zus_dra(k)
    _zaplac(k, rata_id, "1050", PODZIAL_WPLATY)
    oczekiwane = (
        SkladkaZaplacona(
            rodzaj=RodzajSkladki.SPOLECZNE,
            data=DZIEN_WPLATY,
            okres_naleznosci=MARZEC,
            kwota=Decimal("700"),
            osoba_id=None,
        ),
        SkladkaZaplacona(
            rodzaj=RodzajSkladki.ZDROWOTNA,
            data=DZIEN_WPLATY,
            okres_naleznosci=MARZEC,
            kwota=Decimal("250"),
            osoba_id=None,
        ),
        SkladkaZaplacona(
            rodzaj=RodzajSkladki.FP_FS,
            data=DZIEN_WPLATY,
            okres_naleznosci=MARZEC,
            kwota=Decimal("50"),
            osoba_id=None,
        ),
    )

    assert _skladki(k, zaplacone=KWIECIEN) == oczekiwane
    assert _skladki(k, naleznosc=MARZEC) == oczekiwane
    assert _skladki(k, zaplacone=MARZEC) == ()


def test_czesc_platnika_nie_wchodzi_do_skladek(k: Kontekst) -> None:
    rata_id = _zus_dra(k)
    podzial = (
        CzescWplatyDra(rodzaj=CzescDra.SPOLECZNE, kwota=Decimal("600")),
        CzescWplatyDra(rodzaj=CzescDra.PLATNIKA, kwota=Decimal("100")),
        CzescWplatyDra(rodzaj=CzescDra.ZDROWOTNA, kwota=Decimal("250")),
        CzescWplatyDra(rodzaj=CzescDra.FP_FS, kwota=Decimal("50")),
    )
    _zaplac(k, rata_id, "1050", podzial)

    z_rat = usluga_raty_dra.skladki_z_rat(k, zaplacone=KWIECIEN, naleznosc=None)
    assert [czesc.rodzaj for czesc in z_rat.skladki] == [
        CzescDra.SPOLECZNE,
        CzescDra.PLATNIKA,
        CzescDra.ZDROWOTNA,
        CzescDra.FP_FS,
    ]
    wynik = _skladki(k, zaplacone=KWIECIEN)
    assert [s.rodzaj for s in wynik] == [RodzajSkladki.SPOLECZNE, RodzajSkladki.ZDROWOTNA, RodzajSkladki.FP_FS]
    assert sum((s.kwota for s in wynik), Decimal(0)) == Decimal("900")


def test_cofniecie_wplaty_raty_usuwa_skladki(k: Kontekst) -> None:
    rata_id = _zus_dra(k)
    wplata = _zaplac(k, rata_id, "1050", PODZIAL_WPLATY)
    usluga_raty.cofnij_wplate_raty(k, CofnijWplateRaty(wplata_id=wplata.id, powod="Pomyłka w przelewie."))

    assert _skladki(k, zaplacone=KWIECIEN) == ()
    assert _skladki(k, naleznosc=MARZEC) == ()


def test_wplata_raty_bez_podzialu_to_odmowa_zus(k: Kontekst) -> None:
    rata_id = _zus_dra(k)
    # Usługa raty takiej wpłaty nie przyjmuje, więc zostaje tylko zapis sprzed podziału.
    with transakcja(k.conn):
        baza_raty.dodaj_wplate(k.conn, rata_id, DZIEN_WPLATY, Decimal("1050"), datetime(2026, 4, 30, 12, tzinfo=UTC))

    with pytest.raises(Odmowa) as blad:
        _skladki(k, zaplacone=KWIECIEN)

    assert blad.value.kod == "zus.wplata_bez_podzialu"
    assert blad.value.pole == "wplata_id"
    assert blad.value.komunikat == "Wpłata do ZUS z dnia 30.04.2026 nie ma podziału na składki."


def test_rata_i_reczna_z_tego_samego_miesiaca_nie_daja_odmowy(k: Kontekst) -> None:
    conn = k.conn
    osoba = _osoba_wspolnika(conn, "Ewa")
    okno = _okno_wspolnika(conn, osoba, 1, 2, date(2026, 1, 1))
    _reczna(conn, okno, "2026-03", "zdrowotna", 30000)
    rata_id = _zus_dra(k, wspolnik_id=str(okno))
    _zaplac(k, rata_id, "1050", PODZIAL_WPLATY)

    wynik = usluga_wplaty.skladki_zaplacone(
        k,
        PytanieWplat(
            wspolnik_id=str(okno),
            zaplacone=Okres(date(2026, 3, 1), date(2026, 4, 30)),
            naleznosc=None,
        ),
    )

    # Przeniesiona składka ręczna za marzec ma dzień ostatniego dnia miesiąca i nie ma okresu należności.
    assert wynik == (
        SkladkaZaplacona(
            rodzaj=RodzajSkladki.ZDROWOTNA,
            data=date(2026, 3, 31),
            okres_naleznosci=None,
            kwota=Decimal("300"),
            osoba_id=None,
        ),
        SkladkaZaplacona(
            rodzaj=RodzajSkladki.SPOLECZNE,
            data=DZIEN_WPLATY,
            okres_naleznosci=MARZEC,
            kwota=Decimal("700"),
            osoba_id=None,
        ),
        SkladkaZaplacona(
            rodzaj=RodzajSkladki.ZDROWOTNA,
            data=DZIEN_WPLATY,
            okres_naleznosci=MARZEC,
            kwota=Decimal("250"),
            osoba_id=None,
        ),
        SkladkaZaplacona(
            rodzaj=RodzajSkladki.FP_FS,
            data=DZIEN_WPLATY,
            okres_naleznosci=MARZEC,
            kwota=Decimal("50"),
            osoba_id=None,
        ),
    )


def test_rata_skladki_zdrowotnej_jedynego_wspolnika_wraca_po_osobie(k: Kontekst) -> None:
    spolka = replace(k, firma=_firma(SPOLKA_ZOO))
    osoba = _osoba_wspolnika(k.conn, "Ewa")
    decyzja_id = usluga_decyzja.zapisz_decyzje(
        spolka,
        ZapiszDecyzje(
            zobowiazanie=Zobowiazanie67a.SKLADKA_ZDROWOTNA,
            okres="2026-03",
            wspolnik_id=None,
            rodzaj=RodzajUlgi.SKLADKA,
            wniosek=None,
            data_decyzji=date(2026, 4, 1),
            doreczono=None,
            kwota=Decimal("1000"),
            oplata_prolongacyjna=None,
            termin_pierwotny=date(2026, 4, 20),
            raty=(NowaRata(nr=1, termin_podany=date(2026, 4, 20), kwota=Decimal("1000")),),
            uwagi=None,
            osoba_id=osoba,
        ),
    )
    rata_id = usluga_decyzja.raty(spolka, NosicielRat.DECYZJA_ORGANU, decyzja_id)[0].id
    _zaplac(spolka, rata_id, "1000")

    zaplacona = usluga_raty_zus.zdrowotna_zaplacona_ratami(spolka, None, Okres.miesiac(2026, 3), osoba_id=osoba)
    assert zaplacona == Decimal("1000")
    # Składka zdrowotna z decyzji składkowej nie ma wierszy podziału ZUS_DRA, więc nie wchodzi do składek z rat.
    assert (
        usluga_wplaty.skladki_zaplacone(spolka, PytanieWplat(wspolnik_id=None, zaplacone=None, naleznosc=MARZEC))
        == ()
    )
