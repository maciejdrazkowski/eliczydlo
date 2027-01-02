"""Pozycje miesiąca z dokumentów: skan z numerem i kwotą, pytanie przy dwóch wpisach i para duplikatów.

Dane są fikcyjne. Zakupy dodaje fabryka faktur, skany usługa dokumentów.
"""

from __future__ import annotations

import dataclasses
import itertools
import sqlite3
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_dokument_pozycje as pozycje
from eliczydlo.moduly.rdzen import usluga_dokumenty
from eliczydlo.moduly.rdzen.dane_dokumenty import (
    CelDokumentu,
    DodajDokument,
    RodzajDokumentu,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.propozycja import GrupaPozycji, ParaPozycji, PozycjaMiesiaca, SkutekPozycji, WyborPozycji
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.moduly.faktury import fabryka_faktur as fab

ZEGAR_POZYCJI = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
OKRES = Okres.miesiac(2026, 5)
ZRODLO = "rdzen.dokument"
_LICZNIK = itertools.count(1)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "pozycje.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection, tmp_path: Path) -> Kontekst:
    return dataclasses.replace(
        kontekst_testowy(conn),
        zegar=Zegar(ZEGAR_POZYCJI),
        katalog_plikow=tmp_path / "pliki",
    )


def _skan(
    k: Kontekst,
    *,
    rodzaj: RodzajDokumentu,
    numer: str | None,
    kwota: Decimal | None,
    data: date | None,
) -> int:
    # Każdy skan ma inną treść, bo ta sama treść to ten sam plik i program odmówi drugiego dodania.
    plik = Plik(nazwa="skan.pdf", typ_mime="application/pdf", tresc=f"skan {next(_LICZNIK)}".encode())
    wynik = usluga_dokumenty.dodaj_dokument(
        k,
        DodajDokument(
            plik=plik,
            rodzaj=rodzaj,
            numer=numer,
            kontrahent_nip=None,
            data_dokumentu=data,
            kwota_brutto=kwota,
            cel=None,
            wiersz_id=None,
        ),
    )
    return wynik.id


def _pozycja_skanu(pozycje_miesiaca: tuple[PozycjaMiesiaca, ...], skan_id: int) -> PozycjaMiesiaca:
    for pozycja in pozycje_miesiaca:
        if pozycja.zrodlo == ZRODLO and pozycja.id == str(skan_id):
            return pozycja
    raise AssertionError(f"Brak pozycji skanu {skan_id}.")


def _przyjmij(k: Kontekst, wybory: tuple[WyborPozycji, ...]) -> tuple[SkutekPozycji, ...]:
    with transakcja(k.conn):
        return pozycje.przyjmij_pozycje(k, OKRES, wybory)


def test_skan_z_numerem_i_kwota_jednego_wpisu_daje_propozycje_i_przyjecie_przypina(
    conn: sqlite3.Connection,
    k: Kontekst,
) -> None:
    # Zakup brutto 123,00 zł: netto 100,00 i VAT 23,00.
    zakup_id = fab.zakup(conn, numer="FZ/1", data_wystawienia=date(2026, 5, 5), vat_gr=2300, zatwierdzony=True)
    skan_id = _skan(
        k, rodzaj=RodzajDokumentu.FAKTURA_ZAKUPU, numer="FZ/1", kwota=Decimal("123.00"), data=date(2026, 5, 6),
    )
    pozycja = _pozycja_skanu(pozycje.pozycje_miesiaca(k, OKRES), skan_id)
    assert pozycja.grupa is GrupaPozycji.SPRAWDZ
    assert pozycja.kod == f"przypnij:faktura_zakupu:{zakup_id}"

    skutki = _przyjmij(k, (WyborPozycji(zrodlo=ZRODLO, id=str(skan_id), kod=pozycja.kod),))

    assert [s.opis for s in skutki] == ["Skan przypięty"]
    assert skutki[0].koszt is None
    assert skutki[0].do_przelewu is False
    przypiety = usluga_dokumenty.dokument(k, skan_id)
    assert przypiety.cel is CelDokumentu.FAKTURA_ZAKUPU
    assert przypiety.wiersz_id == zakup_id
    assert pozycje.skutek_trwa(k, ParaPozycji(zrodlo=ZRODLO, id=str(skan_id))) is True


def test_cofniecie_odpina_skan_a_drugi_przypiety_do_zaksiegowanego_zakupu_nie_odpina_sie(
    conn: sqlite3.Connection,
    k: Kontekst,
) -> None:
    zakup_id = fab.zakup(conn, numer="FZ/2", data_wystawienia=date(2026, 5, 5), vat_gr=2300, zatwierdzony=True)
    skan_a = _skan(k, rodzaj=RodzajDokumentu.FAKTURA_ZAKUPU, numer="FZ/2", kwota=Decimal("123.00"), data=date(2026, 5, 6))
    skan_b = _skan(k, rodzaj=RodzajDokumentu.FAKTURA_ZAKUPU, numer="FZ/2", kwota=Decimal("123.00"), data=date(2026, 5, 6))
    wybory = tuple(
        WyborPozycji(zrodlo=ZRODLO, id=str(skan), kod=f"przypnij:faktura_zakupu:{zakup_id}")
        for skan in (skan_a, skan_b)
    )
    _przyjmij(k, wybory)
    assert usluga_dokumenty.dokument(k, skan_a).wiersz_id == zakup_id
    assert usluga_dokumenty.dokument(k, skan_b).wiersz_id == zakup_id

    # Drugi skan jest ostatni przy zaksięgowanym zakupie, więc jego odpięcie zostawiłoby księgę bez podstawy.
    assert pozycje.cofnij_pozycje(k, ParaPozycji(zrodlo=ZRODLO, id=str(skan_a)), "Pomyłka") == ("Skan odpięty.",)
    assert usluga_dokumenty.dokument(k, skan_a).wiersz_id is None
    with pytest.raises(Odmowa) as blad:
        pozycje.cofnij_pozycje(k, ParaPozycji(zrodlo=ZRODLO, id=str(skan_b)), "Pomyłka")
    assert blad.value.kod == "rdzen.dokument_zaksiegowany"


def test_dwa_pasujace_wpisy_daja_pytanie_zamiast_przypiecia(conn: sqlite3.Connection, k: Kontekst) -> None:
    zakup_a = fab.zakup(conn, numer="FZ/3", data_wystawienia=date(2026, 5, 5), vat_gr=2300, zatwierdzony=True)
    zakup_b = fab.zakup(conn, numer="FZ/3", data_wystawienia=date(2026, 5, 7), vat_gr=2300, zatwierdzony=True)
    skan_id = _skan(
        k, rodzaj=RodzajDokumentu.FAKTURA_ZAKUPU, numer="FZ/3", kwota=Decimal("123.00"), data=date(2026, 5, 8),
    )
    pozycja = _pozycja_skanu(pozycje.pozycje_miesiaca(k, OKRES), skan_id)
    assert pozycja.grupa is GrupaPozycji.ODPOWIEDZ
    assert pozycja.kod is None
    assert [w.kod for w in pozycja.warianty] == [
        f"przypnij:faktura_zakupu:{zakup_a}",
        f"przypnij:faktura_zakupu:{zakup_b}",
    ]
    assert usluga_dokumenty.dokument(k, skan_id).wiersz_id is None


def test_zero_wpisow_daje_wariant_wybierz_z_adresem_dokumentow(k: Kontekst) -> None:
    skan_id = _skan(k, rodzaj=RodzajDokumentu.INNY, numer="NIE-ISTNIEJE", kwota=Decimal("10.00"), data=date(2026, 5, 2))
    pozycja = _pozycja_skanu(pozycje.pozycje_miesiaca(k, OKRES), skan_id)
    assert pozycja.grupa is GrupaPozycji.ODPOWIEDZ
    assert [w.kod for w in pozycja.warianty] == ["wybierz"]
    assert pozycja.warianty[0].adres == f"/zakupy/dokumenty?czesc=do_zalatwienia&dokument={skan_id}"
    with pytest.raises(Odmowa) as blad:
        _przyjmij(k, (WyborPozycji(zrodlo=ZRODLO, id=str(skan_id), kod="wybierz"),))
    assert blad.value.kod == "rdzen.pozycja_kod_nieznany"


def test_zakup_bez_zaksiegowania_nie_daje_propozycji_skanu(conn: sqlite3.Connection, k: Kontekst) -> None:
    fab.zakup(conn, numer="FZ/4", data_wystawienia=date(2026, 5, 5), vat_gr=2300, zatwierdzony=False)
    skan_id = _skan(
        k, rodzaj=RodzajDokumentu.FAKTURA_ZAKUPU, numer="FZ/4", kwota=Decimal("123.00"), data=date(2026, 5, 6),
    )
    assert all(p.id != str(skan_id) for p in pozycje.pozycje_miesiaca(k, OKRES))


def test_para_odpowiedziana_duplikat_ma_czynna_decyzje_a_cofniecie_idzie_do_listy_par(k: Kontekst) -> None:
    skan_a = _skan(k, rodzaj=RodzajDokumentu.INNY, numer="DUP-1", kwota=Decimal("50.00"), data=date(2026, 5, 3))
    skan_b = _skan(k, rodzaj=RodzajDokumentu.INNY, numer="DUP-1", kwota=Decimal("50.00"), data=date(2026, 5, 4))
    pare = next(p for p in pozycje.pozycje_miesiaca(k, OKRES) if p.id == f"{skan_a}:{skan_b}")
    assert pare.grupa is GrupaPozycji.ODPOWIEDZ
    assert pare.pytanie == "Czy to ten sam dokument?"
    assert [w.kod for w in pare.warianty] == ["duplikat", "nie_duplikat"]

    skutki = _przyjmij(k, (WyborPozycji(zrodlo=ZRODLO, id=f"{skan_a}:{skan_b}", kod="duplikat"),))

    assert [s.opis for s in skutki] == ["Decyzja o parze zapisana"]
    para = ParaPozycji(zrodlo=ZRODLO, id=f"{skan_a}:{skan_b}")
    assert pozycje.skutek_trwa(k, para) is True
    assert pozycje.adres_pozycji(k, para) == f"/zakupy/dokumenty?czesc=do_zalatwienia&dokument={skan_a}"
    with pytest.raises(Odmowa) as blad:
        pozycje.cofnij_pozycje(k, para, "Pomyłka")
    assert blad.value.kod == "rdzen.duplikat_w_dokumentach"


def test_wybor_spoza_okresu_albo_obcy_kod_jest_odmowa(k: Kontekst) -> None:
    skan_id = _skan(k, rodzaj=RodzajDokumentu.INNY, numer="OBCY-1", kwota=None, data=date(2026, 6, 2))
    with pytest.raises(Odmowa) as blad:
        _przyjmij(k, (WyborPozycji(zrodlo=ZRODLO, id=str(skan_id), kod="przypnij:umowa:1"),))
    assert blad.value.kod == "rdzen.pozycja_kod_nieznany"
