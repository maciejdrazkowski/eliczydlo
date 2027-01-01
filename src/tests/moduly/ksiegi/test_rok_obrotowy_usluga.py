"""Usługa roku obrotowego na prawdziwej bazie: skracanie z luką, usuwanie, ciągłość, odmowy i wyzwalacze.

Przykłady 1.23 do 1.25 z opisu kroku są tu jako testy po treści, bez numerów, bo opis łączy je w jednym akapicie.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_okres import (
    OtworzOkres,
    PodstawaZamkniecia,
    PokazOkresy,
    RodzajOkresu,
    UsunOkres,
    ZakonczOkres,
)
from eliczydlo.moduly.ksiegi.operacje import OPERACJE
from eliczydlo.silnik import dziennik
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
KPIR = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)


def _firma(*okresy: OkresCech) -> Firma:
    return Firma(id="firma-zoo", nazwa="Spółka testowa", okresy=okresy)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    try:
        firma = _firma(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_ZOO))
        yield dataclasses.replace(kontekst_testowy(conn), firma=firma, przepisy=PRZEPISY)
    finally:
        conn.close()


def _otworz(
    k: Kontekst,
    nazwa: str,
    od: date,
    do: date,
    rodzaj: RodzajOkresu = RodzajOkresu.ZWYKLY,
    przyjety: date | None = None,
    podstawa: PodstawaZamkniecia | None = None,
):
    return usluga.otworz_okres(k, OtworzOkres(nazwa, od, do, rodzaj, przyjety, podstawa))


def _zamknij_handlowe(conn: sqlite3.Connection, od: date, do: date) -> None:
    # Zamknięcie ksiąg wpisuje rdzeń. Tu wystarczy wiersz, bo usługa czyta tylko księgę i daty.
    conn.execute(
        "INSERT INTO zamkniecie (ksiega, od, \"do\", utworzono) VALUES ('handlowe', ?, ?, '2027-12-31T00:00:00.000Z')",
        (od.isoformat(), do.isoformat()),
    )


def test_otwarcie_roku_zapisuje_wiersz_i_wpis_w_dzienniku(k: Kontekst) -> None:
    wynik = _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))

    assert wynik.okres == Okres(date(2027, 1, 1), date(2027, 12, 31))
    assert wynik.rodzaj is RodzajOkresu.ZWYKLY
    assert wynik.zamkniety is False
    wpisy = dziennik.wpisy_polecenia(k.conn, ID_POLECENIA_TESTOWY)
    assert [w.operacja for w in wpisy] == ["ksiegi.okres_otworz"]


def test_nowy_rok_bez_przylegania_odmowa_okres_nie_przylega(k: Kontekst) -> None:
    _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))

    with pytest.raises(Odmowa) as blad:
        _otworz(k, "luka", date(2028, 2, 1), date(2029, 1, 31))
    assert blad.value.kod == "ksiegi.okres_nie_przylega"
    assert blad.value.pole == "od"


def test_kolejny_rok_po_ostatnim_przechodzi(k: Kontekst) -> None:
    _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))
    _otworz(k, "2028", date(2028, 1, 1), date(2028, 12, 31))

    assert [o.nazwa for o in usluga.okresy_obrotowe(k)] == ["2027", "2028"]


def test_skrocenie_roku_przy_likwidacji_z_luka_i_nowym_rokiem(k: Kontekst) -> None:
    rok_2027 = _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))
    _otworz(k, "2028", date(2028, 1, 1), date(2028, 12, 31))

    with transakcja(k.conn):
        skrocony = usluga.zakoncz_okres_w_transakcji(
            k,
            ZakonczOkres(rok_2027.id, date(2027, 12, 27), PodstawaZamkniecia.OTWARCIE_LIKWIDACJI),
        )
        luka = usluga.otworz_okres_w_transakcji(
            k,
            OtworzOkres(
                "2027 po likwidacji",
                date(2027, 12, 28),
                date(2027, 12, 31),
                RodzajOkresu.PIERWSZY,
                date(2027, 1, 1),
                None,
            ),
        )

    assert skrocony.okres == Okres(date(2027, 1, 1), date(2027, 12, 27))
    assert skrocony.rodzaj is RodzajOkresu.KONIEC_KSIAG
    assert luka.okres == Okres(date(2027, 12, 28), date(2027, 12, 31))
    assert luka.rodzaj is RodzajOkresu.PIERWSZY


def test_operacja_zakonczenia_odmawia_roku_przed_ostatnim(k: Kontekst) -> None:
    rok_2027 = _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))
    _otworz(k, "2028", date(2028, 1, 1), date(2028, 12, 31))

    with pytest.raises(Odmowa) as blad:
        usluga.zakoncz_okres(
            k,
            ZakonczOkres(rok_2027.id, date(2027, 12, 27), PodstawaZamkniecia.OTWARCIE_LIKWIDACJI),
        )
    assert blad.value.kod == "ksiegi.okres_nie_ostatni"
    assert blad.value.pole == "okres_obrotowy_id"


def test_zakonczenie_ostatniego_roku_skraca_go_i_zapisuje_dziennik(k: Kontekst) -> None:
    rok = _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))

    wynik = usluga.zakoncz_okres(
        k,
        ZakonczOkres(rok.id, date(2027, 5, 14), PodstawaZamkniecia.OTWARCIE_LIKWIDACJI),
    )

    assert wynik.okres.do == date(2027, 5, 14)
    assert wynik.rodzaj is RodzajOkresu.KONIEC_KSIAG
    assert [w.operacja for w in dziennik.wpisy_polecenia(k.conn, ID_POLECENIA_TESTOWY)] == [
        "ksiegi.okres_otworz",
        "ksiegi.okres_zakoncz",
    ]


def test_zakonczenie_za_pierwotny_koniec_odmowa_zle_granice(k: Kontekst) -> None:
    rok = _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))

    with pytest.raises(Odmowa) as blad:
        usluga.zakoncz_okres(
            k,
            ZakonczOkres(rok.id, date(2028, 1, 1), PodstawaZamkniecia.OTWARCIE_LIKWIDACJI),
        )
    assert blad.value.kod == "ksiegi.zle_granice_roku"


def test_miesiac_zamkniety_po_pieczeci_roku_i_bez_roku_falsz(k: Kontekst) -> None:
    _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))
    _zamknij_handlowe(k.conn, date(2027, 1, 1), date(2027, 12, 31))

    assert usluga.miesiac_zamkniety(k, Okres(date(2027, 12, 1), date(2027, 12, 31))) is True
    assert usluga.miesiac_zamkniety(k, Okres(date(2030, 5, 1), date(2030, 5, 31))) is False


def test_dzien_bez_roku_brak_okresu_obrotowego(k: Kontekst) -> None:
    _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))

    with pytest.raises(Odmowa) as blad:
        usluga.okres_obrotowy_na_dzien(k, date(2030, 5, 5))
    assert blad.value.kod == "ksiegi.brak_okresu_obrotowego"


def test_usuniecie_pustego_ostatniego_roku_przechodzi(k: Kontekst) -> None:
    _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))
    ostatni = _otworz(k, "2028", date(2028, 1, 1), date(2028, 12, 31))

    usluga.usun_okres(k, UsunOkres(ostatni.id))

    assert [o.nazwa for o in usluga.okresy_obrotowe(k)] == ["2027"]


def test_usuniecie_roku_przed_ostatnim_odmowa(k: Kontekst) -> None:
    rok_2027 = _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))
    _otworz(k, "2028", date(2028, 1, 1), date(2028, 12, 31))

    with pytest.raises(Odmowa) as blad:
        usluga.usun_okres(k, UsunOkres(rok_2027.id))
    assert blad.value.kod == "ksiegi.okres_nie_do_usuniecia"


def test_usuniecie_zamknietego_roku_odmowa(k: Kontekst) -> None:
    rok = _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))
    _zamknij_handlowe(k.conn, date(2027, 1, 1), date(2027, 12, 31))

    with pytest.raises(Odmowa) as blad:
        usluga.usun_okres(k, UsunOkres(rok.id))
    assert blad.value.kod == "ksiegi.okres_nie_do_usuniecia"


def test_firma_kpir_nie_otwiera_roku_nie_prowadzi_ksiag(k: Kontekst) -> None:
    kpir_k = dataclasses.replace(
        k, firma=_firma(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=KPIR))
    )

    with pytest.raises(Odmowa) as blad:
        _otworz(kpir_k, "2027", date(2027, 1, 1), date(2027, 12, 31))
    assert blad.value.kod == "ksiegi.nie_prowadzi_ksiag"


def test_proponuj_po_zwyklym_roku_nastepny_kalendarzowy(k: Kontekst) -> None:
    _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))

    propozycja = usluga.proponuj_okres(k, date(2028, 1, 1))

    assert propozycja is not None
    assert propozycja.nazwa == "2028"
    assert propozycja.od == date(2028, 1, 1)
    assert propozycja.do == date(2028, 12, 31)
    assert propozycja.wymaga_dat is False


def test_proponuj_po_dwunastu_miesiacach_od_lipca_nazwa_dwa_lata(k: Kontekst) -> None:
    _otworz(k, "2027/2028", date(2027, 7, 1), date(2028, 6, 30))

    propozycja = usluga.proponuj_okres(k, date(2028, 7, 1))

    assert propozycja is not None
    assert propozycja.nazwa == "2028/2029"
    assert propozycja.do == date(2029, 6, 30)


def test_proponuj_po_pierwszym_roku_wymaga_dat(k: Kontekst) -> None:
    _otworz(
        k,
        "pierwszy",
        date(2027, 3, 15),
        date(2027, 12, 31),
        rodzaj=RodzajOkresu.PIERWSZY,
        przyjety=date(2027, 1, 1),
    )

    propozycja = usluga.proponuj_okres(k, date(2028, 1, 1))

    assert propozycja is not None
    assert propozycja.wymaga_dat is True
    assert propozycja.od == date(2028, 1, 1)


def test_proponuj_nic_po_koncu_ksiag(k: Kontekst) -> None:
    rok = _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))
    usluga.zakoncz_okres(
        k, ZakonczOkres(rok.id, date(2027, 5, 14), PodstawaZamkniecia.OTWARCIE_LIKWIDACJI)
    )

    assert usluga.proponuj_okres(k, date(2027, 6, 1)) is None


def test_poczatek_okresu_po_ksiegach_z_kpir(k: Kontekst) -> None:
    kpir_przed = dataclasses.replace(
        k,
        firma=_firma(
            OkresCech(okno=Okno(od=date(2026, 1, 1), do=date(2026, 12, 31)), cechy=KPIR),
            OkresCech(okno=Okno(od=date(2027, 1, 1), do=None), cechy=SPOLKA_ZOO),
        ),
    )
    rok = _otworz(kpir_przed, "2027", date(2027, 1, 1), date(2027, 12, 31))

    assert usluga.poczatek_okresu(kpir_przed, rok.id).name == "KSIEGI"


def test_poczatek_okresu_dzialalnosc_bez_cech_dzien_wczesniej(k: Kontekst) -> None:
    dzialalnosc = dataclasses.replace(
        k, firma=_firma(OkresCech(okno=Okno(od=date(2027, 1, 1), do=None), cechy=SPOLKA_ZOO))
    )
    rok = _otworz(dzialalnosc, "2027", date(2027, 1, 1), date(2027, 12, 31))

    assert usluga.poczatek_okresu(dzialalnosc, rok.id).name == "DZIALALNOSC"


def test_poczatek_okresu_ksiegi_bez_zmiany(k: Kontekst) -> None:
    rok = _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))

    assert usluga.poczatek_okresu(k, rok.id).name == "BRAK"


def test_pokaz_okresy_zwraca_liste_i_uwage(k: Kontekst) -> None:
    _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))

    wynik = usluga.pokaz_okresy(k, PokazOkresy())

    assert [w.nazwa for w in wynik.wiersze] == ["2027"]
    # Kolejny rok po ostatnim jest podpowiedziany w uwadze, bo lista pokazuje też, co można otworzyć.
    assert wynik.uwagi == ("Można otworzyć rok 2028 od 01.01.2028 do 31.12.2028.",)


def test_baza_odrzuca_naklajace_sie_okna(k: Kontekst) -> None:
    _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))

    with pytest.raises(sqlite3.IntegrityError, match="baza.okno_naklada_sie"):
        k.conn.execute(
            'INSERT INTO okres_obrotowy (nazwa, od, "do", rodzaj, przyjety_od, podstawa_zamkniecia, utworzono) '
            "VALUES ('zakladka', '2027-06-01', '2027-12-31', 'ZWYKLY', NULL, NULL, '2027-06-01T00:00:00')"
        )


def test_baza_odrzuca_rok_w_zamknietych_ksiegach(k: Kontekst) -> None:
    _zamknij_handlowe(k.conn, date(2027, 1, 1), date(2027, 12, 31))

    with pytest.raises(sqlite3.IntegrityError, match="baza.okres_zamkniety"):
        k.conn.execute(
            'INSERT INTO okres_obrotowy (nazwa, od, "do", rodzaj, przyjety_od, podstawa_zamkniecia, utworzono) '
            "VALUES ('2027', '2027-06-01', '2027-12-31', 'ZWYKLY', NULL, NULL, '2027-06-01T00:00:00')"
        )


def test_operacje_modulu_maja_klucze_z_przestrzeni_ksiegi() -> None:
    klucze = [operacja.klucz for operacja in OPERACJE]
    assert all(klucz.startswith("ksiegi.") for klucz in klucze)
    assert len(klucze) == len(set(klucze))


