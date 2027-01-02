"""Umowy i polisy: skan, zmiana, zamknięcie, wycofanie, przypomnienie o końcu i operacje.

Zegar testów stoi na 10.05.2026, jak w tabeli UM-01 do UM-10 z przykładów kroku. Wartości oczekiwane są
przepisane z opisu, a nie liczone funkcjami testowanymi. Skan wpisuje się jako dokument, więc przypięcie
sprawdza się przez usługę dokumentów, a nie przez SQL.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_dokumenty, usluga_umowy
from eliczydlo.moduly.rdzen.dane_dokumenty import CelDokumentu, RodzajDokumentu, ZrodloDokumentu
from eliczydlo.moduly.rdzen.dane_umowy import (
    DodajUmowe,
    OtworzUmowe,
    PokazUmowy,
    PrzywrocUmowe,
    RodzajUmowy,
    Umowa,
    UstawOstrzezenieUmow,
    WycofajUmowe,
    ZamknijUmowe,
    ZmienUmowe,
)
from eliczydlo.moduly.rdzen.operacje_umowy import OPERACJE_UMOW
from eliczydlo.moduly.rdzen.usluga_zapisy import ustawienie_na
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

ZEGAR_UMOW = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
KLUCZ_DNI = "rdzen.umowy_dni_ostrzezenia"
BRAK_PRZYPOMNIENIA = "Nie ustawiono przypomnienia o końcu umów."


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "umowy.sqlite")
    yield polaczenie
    polaczenie.close()


def _kontekst(conn: sqlite3.Connection, tmp_path: Path, zegar: datetime = ZEGAR_UMOW) -> Kontekst:
    return dataclasses.replace(
        kontekst_testowy(conn),
        zegar=Zegar(zegar),
        katalog_plikow=tmp_path / "pliki",
    )


def _skan() -> Plik:
    return Plik(nazwa="polisa.pdf", typ_mime="application/pdf", tresc=b"polisa OC 2026")


def _dodaj(
    k: Kontekst,
    *,
    nazwa: str = "Polisa OC",
    data: date | None = date(2026, 5, 31),
    bezterminowa: bool = False,
    skan: Plik | None = None,
    rodzaj: RodzajUmowy = RodzajUmowy.POLISA,
) -> int:
    return usluga_umowy.dodaj_umowe(
        k,
        DodajUmowe(
            rodzaj=rodzaj,
            nazwa=nazwa,
            kontrahent=None,
            numer=None,
            data_wygasniecia=data,
            bezterminowa=bezterminowa,
            uwagi=None,
            skan=skan,
        ),
    )


def _ustaw_dni(k: Kontekst, dni: int) -> None:
    usluga_umowy.ustaw_ostrzezenie_umow(k, UstawOstrzezenieUmow(dni=dni))


def _lista(k: Kontekst, z_zamknietymi: bool = False) -> tuple[Umowa, ...]:
    return usluga_umowy.lista_umow(k, PokazUmowy(z_zamknietymi=z_zamknietymi)).wiersze


# UM-01: umowa i dokument powiązane w obie strony.
def test_um01_polisa_ze_skanem_jest_powiazana_w_obie_strony(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)

    umowa_id = _dodaj(k, skan=_skan())

    (umowa,) = _lista(k)
    assert umowa.id == umowa_id
    assert umowa.dokument_id is not None
    dokument = usluga_dokumenty.dokument(k, umowa.dokument_id)
    assert dokument.cel is CelDokumentu.UMOWA
    assert dokument.wiersz_id == umowa_id
    assert dokument.rodzaj is RodzajDokumentu.INNY
    assert dokument.zrodlo is ZrodloDokumentu.RECZNIE


def test_dodanie_bez_skanu_nie_tworzy_dokumentu(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)

    _dodaj(k)

    (umowa,) = _lista(k)
    assert umowa.dokument_id is None


# UM-02: bez daty i bez bezterminowej, oraz jedno i drugie.
def test_um02_termin_dokladnie_jeden(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)

    with pytest.raises(Odmowa) as bez_nic:
        _dodaj(k, data=None, bezterminowa=False)
    assert bez_nic.value.kod == "rdzen.umowa_termin"
    assert bez_nic.value.pole == "data_wygasniecia"

    with pytest.raises(Odmowa) as oba:
        _dodaj(k, data=date(2026, 5, 31), bezterminowa=True)
    assert oba.value.kod == "rdzen.umowa_termin"


def test_zmiana_tez_wymaga_dokladnie_jednego_terminu(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    umowa_id = _dodaj(k)

    with pytest.raises(Odmowa) as blad:
        usluga_umowy.zmien_umowe(
            k,
            ZmienUmowe(
                id=umowa_id, nazwa="Polisa OC", kontrahent=None, numer=None,
                data_wygasniecia=date(2026, 6, 1), bezterminowa=True, uwagi=None,
            ),
        )
    assert blad.value.kod == "rdzen.umowa_termin"


def test_bezterminowa_bez_daty_jest_dozwolona(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)

    _dodaj(k, data=None, bezterminowa=True)

    (umowa,) = _lista(k)
    assert umowa.bezterminowa is True
    assert umowa.data_wygasniecia is None


# UM-03: sama spacja jako nazwa.
def test_um03_nazwa_ze_spacji_to_odmowa(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)

    with pytest.raises(Odmowa) as blad:
        _dodaj(k, nazwa=" ")

    assert blad.value.kod == "rdzen.umowa_nazwa"
    assert blad.value.pole == "nazwa"


# UM-04: próg 21 dni i polisa do 31.05.2026 (21 dni od 10.05) daje sprawę; próg 20 dni nie.
def test_um04_prog_21_dni_daje_sprawe_dla_polisy_za_21_dni(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    _dodaj(k, data=date(2026, 5, 31))
    _ustaw_dni(k, 21)

    (sprawa,) = usluga_umowy.sprawy_umow(k)

    assert sprawa.opis == "Wygasa 31.05.2026."
    assert sprawa.pilne is False


def test_um04_prog_20_dni_nie_daje_sprawy(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    _dodaj(k, data=date(2026, 5, 31))
    _ustaw_dni(k, 20)

    assert usluga_umowy.sprawy_umow(k) == ()


# UM-05: umowa do 9.05.2026 jest pilna, bo już wygasła.
def test_um05_wygasla_umowa_jest_pilna(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    umowa_id = _dodaj(k, data=date(2026, 5, 9))
    _ustaw_dni(k, 21)

    (sprawa,) = usluga_umowy.sprawy_umow(k)

    assert sprawa.pilne is True
    assert sprawa.opis == "Wygasła 9.05.2026."
    assert sprawa.klucz == "rdzen.umowa_wygasa"
    assert sprawa.nazwa == "Polisa OC"
    assert sprawa.operacja == "rdzen.umowa_zmien"
    assert sprawa.encja_id == str(umowa_id)


def test_sprawa_bezterminowa_i_zamknieta_nie_wchodza(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    _dodaj(k, data=date(2026, 5, 9))
    _dodaj(k, nazwa="Bez końca", data=None, bezterminowa=True)
    _ustaw_dni(k, 400)
    (zamknieta,) = [u for u in _lista(k) if u.nazwa == "Polisa OC"]
    usluga_umowy.zamknij_umowe(k, ZamknijUmowe(id=zamknieta.id, dzien=date(2026, 5, 10)))

    assert usluga_umowy.sprawy_umow(k) == ()


# UM-06: bez progu brak spraw, a na liście uwaga.
def test_um06_bez_progu_brak_spraw_i_uwaga_na_liscie(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    _dodaj(k, data=date(2026, 5, 9))

    assert usluga_umowy.sprawy_umow(k) == ()
    assert usluga_umowy.lista_umow(k, PokazUmowy(z_zamknietymi=False)).uwagi == (BRAK_PRZYPOMNIENIA,)


def test_ustawiony_prog_znika_z_uwag_i_zapisuje_sie_w_ustawieniach(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)

    _ustaw_dni(k, 21)

    assert usluga_umowy.lista_umow(k, PokazUmowy(z_zamknietymi=False)).uwagi == ()
    assert ustawienie_na(k, KLUCZ_DNI, date(2026, 5, 10)) == "21"


# UM-07: zamknięcie; drugie zamknięcie; otwarcie otwartej.
def test_um07_zamkniecie_zdejmuje_sprawe(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    umowa_id = _dodaj(k, data=date(2026, 5, 31))
    _ustaw_dni(k, 21)
    assert len(usluga_umowy.sprawy_umow(k)) == 1

    usluga_umowy.zamknij_umowe(k, ZamknijUmowe(id=umowa_id, dzien=date(2026, 5, 10)))

    assert usluga_umowy.sprawy_umow(k) == ()
    assert _lista(k) == ()


def test_um07_drugie_zamkniecie_to_odmowa(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    umowa_id = _dodaj(k)
    usluga_umowy.zamknij_umowe(k, ZamknijUmowe(id=umowa_id, dzien=date(2026, 5, 10)))

    with pytest.raises(Odmowa) as blad:
        usluga_umowy.zamknij_umowe(k, ZamknijUmowe(id=umowa_id, dzien=date(2026, 5, 11)))

    assert blad.value.kod == "rdzen.umowa_zamknieta"


def test_um07_otwarcie_otwartej_to_odmowa(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    umowa_id = _dodaj(k)

    with pytest.raises(Odmowa) as blad:
        usluga_umowy.otworz_umowe(k, OtworzUmowe(id=umowa_id))

    assert blad.value.kod == "rdzen.umowa_otwarta"


def test_otwarcie_zamknietej_przywraca_sprawe(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    umowa_id = _dodaj(k, data=date(2026, 5, 31))
    _ustaw_dni(k, 21)
    usluga_umowy.zamknij_umowe(k, ZamknijUmowe(id=umowa_id, dzien=date(2026, 5, 10)))

    usluga_umowy.otworz_umowe(k, OtworzUmowe(id=umowa_id))

    assert len(usluga_umowy.sprawy_umow(k)) == 1


def test_zamknietej_umowy_nie_zmienia_sie_bez_otwarcia(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    umowa_id = _dodaj(k)
    usluga_umowy.zamknij_umowe(k, ZamknijUmowe(id=umowa_id, dzien=date(2026, 5, 10)))

    with pytest.raises(Odmowa) as blad:
        usluga_umowy.zmien_umowe(
            k,
            ZmienUmowe(
                id=umowa_id, nazwa="Nowa", kontrahent=None, numer=None,
                data_wygasniecia=date(2026, 6, 1), bezterminowa=False, uwagi=None,
            ),
        )

    assert blad.value.kod == "rdzen.umowa_zamknieta"


def test_zamknieta_umowa_pokazuje_sie_tylko_na_zadanie(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    umowa_id = _dodaj(k)
    usluga_umowy.zamknij_umowe(k, ZamknijUmowe(id=umowa_id, dzien=date(2026, 5, 10)))

    assert _lista(k, z_zamknietymi=False) == ()
    (umowa,) = _lista(k, z_zamknietymi=True)
    assert umowa.zamknieta_dnia == date(2026, 5, 10)


# UM-08: wycofanie umowy ze skanem i przywrócenie.
def test_um08_wycofanie_odpina_skan_a_przywrocenie_wraca_bez_skanu(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    umowa_id = _dodaj(k, skan=_skan())
    (umowa,) = _lista(k)
    assert umowa.dokument_id is not None
    dokument_id = umowa.dokument_id

    usluga_umowy.wycofaj_umowe(k, WycofajUmowe(id=umowa_id, powod="Pomyłka w terminie"))

    assert _lista(k) == ()
    dokument = usluga_dokumenty.dokument(k, dokument_id)
    assert dokument.cel is None
    assert dokument.wiersz_id is None

    usluga_umowy.przywroc_umowe(k, PrzywrocUmowe(id=umowa_id))

    (przywrocona,) = _lista(k)
    assert przywrocona.id == umowa_id
    assert przywrocona.dokument_id is None


def test_wycofanie_zapisuje_powod_w_dzienniku(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    umowa_id = _dodaj(k)

    usluga_umowy.wycofaj_umowe(k, WycofajUmowe(id=umowa_id, powod="Pomyłka w terminie"))

    (wpis,) = [w for w in dziennik.wpisy_wiersza(conn, "umowa", umowa_id) if w.operacja == "rdzen.umowa_wycofaj"]
    assert wpis.powod == "Pomyłka w terminie"


def test_wycofanie_bez_powodu_to_odmowa(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    umowa_id = _dodaj(k)

    with pytest.raises(Odmowa) as blad:
        usluga_umowy.wycofaj_umowe(k, WycofajUmowe(id=umowa_id, powod="  "))

    assert blad.value.kod == "rdzen.powod_pusty"


def test_przywrocenie_czynnej_umowy_to_odmowa(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    umowa_id = _dodaj(k)

    with pytest.raises(Odmowa) as blad:
        usluga_umowy.przywroc_umowe(k, PrzywrocUmowe(id=umowa_id))

    assert blad.value.kod == "rdzen.umowa_nie_wycofana"


# UM-09: próg 0 i nieistniejąca umowa.
def test_um09_prog_zero_to_odmowa(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)

    with pytest.raises(Odmowa) as blad:
        _ustaw_dni(k, 0)

    assert blad.value.kod == "rdzen.umowy_dni"
    assert blad.value.pole == "dni"


def test_um09_nieistniejaca_umowa_to_odmowa(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)

    with pytest.raises(Odmowa) as blad:
        usluga_umowy.zmien_umowe(
            k,
            ZmienUmowe(
                id=999, nazwa="Nowa", kontrahent=None, numer=None,
                data_wygasniecia=date(2026, 6, 1), bezterminowa=False, uwagi=None,
            ),
        )

    assert blad.value.kod == "rdzen.umowy_nie_ma"
    assert blad.value.pole == "id"


def test_zamkniecie_nieistniejacej_umowy_to_odmowa(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)

    with pytest.raises(Odmowa) as blad:
        usluga_umowy.zamknij_umowe(k, ZamknijUmowe(id=999, dzien=date(2026, 5, 10)))

    assert blad.value.kod == "rdzen.umowy_nie_ma"


# UM-10: polisa do 31.12.2026, zegar 31.12.2026 i 1.01.2027.
def test_um10_obowiazuje_do_dnia_konca_wlacznie(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path, zegar=datetime(2026, 12, 31, 12, 0, tzinfo=UTC))
    _dodaj(k, data=date(2026, 12, 31))

    (w_dniu_konca,) = _lista(k)
    assert w_dniu_konca.obowiazuje is True

    po_koncu = _kontekst(conn, tmp_path, zegar=datetime(2027, 1, 1, 12, 0, tzinfo=UTC))
    (po,) = _lista(po_koncu)
    assert po.obowiazuje is False


def test_zamknieta_umowa_przestaje_obowiazywac_dzien_po_zamknieciu(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    umowa_id = _dodaj(k, data=date(2026, 12, 31))
    usluga_umowy.zamknij_umowe(k, ZamknijUmowe(id=umowa_id, dzien=date(2026, 5, 10)))

    (zamknieta,) = _lista(k, z_zamknietymi=True)
    assert zamknieta.obowiazuje is True

    po_zamknieciu = _kontekst(conn, tmp_path, zegar=datetime(2026, 5, 11, 12, 0, tzinfo=UTC))
    (po,) = _lista(po_zamknieciu, z_zamknietymi=True)
    assert po.obowiazuje is False


# Lista: rosnąco po dacie wygaśnięcia, bezterminowe na końcu.
def test_lista_rosnaco_po_dacie_a_bezterminowe_na_koncu(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    _dodaj(k, nazwa="Późna", data=date(2027, 1, 1))
    _dodaj(k, nazwa="Bez końca", data=None, bezterminowa=True)
    _dodaj(k, nazwa="Wczesna", data=date(2026, 6, 1))

    assert [u.nazwa for u in _lista(k)] == ["Wczesna", "Późna", "Bez końca"]


def test_zmiana_nie_rusza_skanu(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    umowa_id = _dodaj(k, skan=_skan())
    (przed,) = _lista(k)

    usluga_umowy.zmien_umowe(
        k,
        ZmienUmowe(
            id=umowa_id, nazwa="Polisa OC 2", kontrahent="Ubezpieczyciel", numer="OC/1",
            data_wygasniecia=date(2026, 6, 30), bezterminowa=False, uwagi="Nowy termin",
        ),
    )

    (po,) = _lista(k)
    assert po.nazwa == "Polisa OC 2"
    assert po.dokument_id == przed.dokument_id
    assert przed.dokument_id is not None
    assert usluga_dokumenty.dokument(k, przed.dokument_id).wiersz_id == umowa_id


def test_dodanie_zapisuje_dziennik_z_operacja(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)

    umowa_id = _dodaj(k)

    (wpis,) = dziennik.wpisy_wiersza(conn, "umowa", umowa_id)
    assert wpis.operacja == "rdzen.umowa_dodaj"


# Odmowy z opisu: każdy kod ma miejsce w rejestrze usługi.
def test_kody_odmow_z_opisu_sa_w_rejestrze() -> None:
    opisane = {
        "rdzen.umowa_termin",
        "rdzen.umowa_nazwa",
        "rdzen.umowy_nie_ma",
        "rdzen.umowa_zamknieta",
        "rdzen.umowa_otwarta",
        "rdzen.umowy_dni",
    }

    assert opisane <= set(usluga_umowy.KODY_ODMOW)


# Operacje: klucze i cofnięcia z opisu.
def test_operacje_maja_klucze_i_cofniecia_z_opisu() -> None:
    cofniecia = {o.klucz: o.cofniecie for o in OPERACJE_UMOW}

    assert cofniecia == {
        "rdzen.umowy": "",
        "rdzen.umowa_dodaj": "Wycofaj umowę na liście.",
        "rdzen.umowa_zmien": "Zapisz poprzednie dane.",
        "rdzen.umowa_zamknij": "Otwórz umowę na liście.",
        "rdzen.umowa_otworz": "Zamknij umowę.",
        "rdzen.umowa_wycofaj": "Przywróć umowę.",
        "rdzen.umowa_przywroc": "Wycofaj umowę.",
        "rdzen.umowy_ostrzezenie": "Ustaw poprzednią liczbę dni.",
    }


def test_nazwa_pola_wskazuje_plac_dla_umow_o_prace() -> None:
    (operacja,) = [o for o in OPERACJE_UMOW if o.klucz == "rdzen.umowa_dodaj"]
    nazwa = next(p for p in operacja.pola if p.nazwa == "nazwa")

    assert "płace" in nazwa.podpowiedz


def test_ustawienie_klucz_zgodny_z_opisem_ff(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)

    _ustaw_dni(k, 7)

    assert ustawienie_na(k, "rdzen.umowy_dni_ostrzezenia", date(2026, 5, 10)) == "7"


def test_zapis_kartoteki_dopisuje_utworzono(conn: sqlite3.Connection, tmp_path: Path) -> None:
    # Umowa jest kartoteką, a wiersz dostaje czas utworzenia w formacie UTC z końcowym Z.
    k = _kontekst(conn, tmp_path)
    umowa_id = _dodaj(k)

    (utworzono,) = conn.execute("SELECT utworzono FROM umowa WHERE id = ?", (umowa_id,)).fetchone()
    assert utworzono.endswith("Z")
