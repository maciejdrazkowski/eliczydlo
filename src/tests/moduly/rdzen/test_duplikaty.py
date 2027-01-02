"""Rozstrzyganie duplikatów dokumentów. Nazwy DU-01 do DU-13 odpowiadają przykładom z opisu kroku N10-1-32.

Zegar stoi na 10.05.2026. Dane są fikcyjne, a NIP-y mają poprawną sumę kontrolną.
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

from eliczydlo.moduly.rdzen import usluga_dokumenty, usluga_duplikaty
from eliczydlo.moduly.rdzen.dane_dokumenty import (
    CelDokumentu,
    CzescDokumentow,
    DodajDokument,
    PokazDokumenty,
    PrzypnijDokument,
    RodzajDokumentu,
)
from eliczydlo.moduly.rdzen.dane_duplikaty import (
    CofnijRozstrzygniecie,
    ParaDokumentow,
    PokazPary,
    PokazRozstrzygniete,
    PowodPary,
    Rozstrzygniecie,
    RozstrzygnijPare,
)
from eliczydlo.moduly.rdzen.operacje_duplikaty import OPERACJE_DUPLIKATOW
from eliczydlo.operacje.deklaracja import CofaOperacja, Skutek
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

ZEGAR_DUPLIKATOW = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
NIP_A = "1122003052"
NIP_B = "1122003218"
_LICZNIK = itertools.count(1)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "duplikaty.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection, tmp_path: Path) -> Kontekst:
    return dataclasses.replace(
        kontekst_testowy(conn),
        zegar=Zegar(ZEGAR_DUPLIKATOW),
        katalog_plikow=tmp_path / "pliki",
    )


def _dodaj(
    k: Kontekst,
    *,
    numer: str | None = None,
    nip: str | None = None,
    kwota: Decimal | None = None,
    data: date | None = None,
    rodzaj: RodzajDokumentu = RodzajDokumentu.INNY,
) -> int:
    # Każdy skan ma inną treść, bo ta sama treść to ten sam plik i program odmowi drugiego dodania.
    plik = Plik(nazwa="skan.pdf", typ_mime="application/pdf", tresc=f"skan {next(_LICZNIK)}".encode())
    wynik = usluga_dokumenty.dodaj_dokument(
        k,
        DodajDokument(
            plik=plik,
            rodzaj=rodzaj,
            numer=numer,
            kontrahent_nip=nip,
            data_dokumentu=data,
            kwota_brutto=kwota,
            cel=None,
            wiersz_id=None,
        ),
    )
    return wynik.id


def _ustaw(conn: sqlite3.Connection, sql: str, parametry: tuple[object, ...]) -> None:
    with transakcja(conn):
        conn.execute(sql, parametry)


def _umowa(conn: sqlite3.Connection, numer: str) -> int:
    with transakcja(conn):
        kursor = conn.execute(
            "INSERT INTO umowa (rodzaj, nazwa, numer, bezterminowa, utworzono) VALUES ('umowa', ?, ?, 1, ?)",
            (f"Umowa {numer}", numer, "2026-05-01T08:00:00.000Z"),
        )
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _przypnij(k: Kontekst, dokument_id: int, umowa_id: int) -> None:
    usluga_dokumenty.przypnij(
        k,
        PrzypnijDokument(dokument_id=dokument_id, cel=CelDokumentu.UMOWA, wiersz_id=umowa_id),
    )


def _pary(k: Kontekst, okres: Okres | None = None) -> tuple[ParaDokumentow, ...]:
    return usluga_duplikaty.pary_duplikatow(k, PokazPary(okres)).wiersze


def _rozstrzygnij(
    k: Kontekst,
    dokument_a_id: int,
    dokument_b_id: int,
    rozstrzygniecie: Rozstrzygniecie = Rozstrzygniecie.DUPLIKAT,
) -> int:
    return usluga_duplikaty.rozstrzygnij(k, RozstrzygnijPare(dokument_a_id, dokument_b_id, rozstrzygniecie)).id


def _wiersze_dokumentow(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    return conn.execute("SELECT * FROM dokument ORDER BY id").fetchall()


def _liczba(conn: sqlite3.Connection, tabela: str) -> int:
    wynik: tuple[int] = conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()
    return wynik[0]


def test_du01_numer_z_innym_zapisem_i_nip_z_prefiksem_to_jedna_para(k: Kontekst) -> None:
    pierwszy = _dodaj(k, numer="FV 1/2026 ", nip="112-200-30-52")
    drugi = _dodaj(k, numer="fv 1/2026", nip="PL1122003052")
    pary = _pary(k)
    assert len(pary) == 1
    assert pary[0].powod is PowodPary.NUMER_I_KONTRAHENT
    assert (pary[0].a.id, pary[0].b.id) == (pierwszy, drugi)
    assert pary[0].id == drugi * 10**9 + pierwszy


def test_du02_trzy_takie_dokumenty_daja_trzy_pary(k: Kontekst) -> None:
    for _ in range(3):
        _dodaj(k, numer="FV/2", nip=NIP_A)
    assert len(_pary(k)) == 3


def test_du03_dokument_i_jego_nowsza_wersja_oraz_puste_pola_nie_tworza_pary(k: Kontekst, conn: sqlite3.Connection) -> None:
    stary = _dodaj(k, numer="FV/9", nip=NIP_A)
    nowy = _dodaj(k, numer="FV/9", nip=NIP_A)
    _ustaw(conn, "UPDATE dokument SET poprzednia_wersja_id = ? WHERE id = ?", (stary, nowy))
    _dodaj(k)
    _dodaj(k)
    assert _pary(k) == ()


def test_du04_duplikat_bez_przypiec_znika_mlodszy_a_wiersze_dokumentu_bez_zmian(
    k: Kontekst, conn: sqlite3.Connection
) -> None:
    starszy = _dodaj(k, numer="FV/4", nip=NIP_A, kwota=Decimal("100.00"), data=date(2026, 5, 4))
    mlodszy = _dodaj(k, numer="FV/4", nip=NIP_A, kwota=Decimal("100.00"), data=date(2026, 5, 4))
    przed = _wiersze_dokumentow(conn)
    _rozstrzygnij(k, starszy, mlodszy)
    assert usluga_duplikaty.ukryte(k) == frozenset({mlodszy})
    assert _pary(k) == ()
    assert _wiersze_dokumentow(conn) == przed


def test_du05_duplikat_z_przypietym_mlodszym_znika_starszy(k: Kontekst, conn: sqlite3.Connection) -> None:
    starszy = _dodaj(k, numer="FV/5", nip=NIP_A)
    mlodszy = _dodaj(k, numer="FV/5", nip=NIP_A)
    _przypnij(k, mlodszy, _umowa(conn, "UM/5"))
    podglad = usluga_duplikaty.podglad_rozstrzygnij(k, RozstrzygnijPare(starszy, mlodszy, Rozstrzygniecie.DUPLIKAT))
    assert podglad.zostaje_id == mlodszy
    assert podglad.do_stornowania is None
    _rozstrzygnij(k, starszy, mlodszy)
    assert usluga_duplikaty.ukryte(k) == frozenset({starszy})


def test_du06_przypiete_oba_nic_nie_znika_a_uwaga_wskazuje_wpis_mlodszego(k: Kontekst, conn: sqlite3.Connection) -> None:
    starszy = _dodaj(k, numer="FV/6", nip=NIP_A)
    mlodszy = _dodaj(k, numer="FV/6", nip=NIP_A)
    _przypnij(k, starszy, _umowa(conn, "UM/6A"))
    _przypnij(k, mlodszy, _umowa(conn, "UM/6B"))
    podglad = usluga_duplikaty.podglad_rozstrzygnij(k, RozstrzygnijPare(starszy, mlodszy, Rozstrzygniecie.DUPLIKAT))
    assert podglad.zostaje_id is None
    assert podglad.do_stornowania == "UM/6B"
    assert podglad.skutki[1] == "Ten sam zakup jest wpisany dwa razy. Wystornuj wpis UM/6B."
    wynik = usluga_duplikaty.rozstrzygnij(k, RozstrzygnijPare(starszy, mlodszy, Rozstrzygniecie.DUPLIKAT))
    assert wynik.uwagi == ("Ten sam zakup jest wpisany dwa razy. Wystornuj wpis UM/6B.",)
    assert usluga_duplikaty.ukryte(k) == frozenset()


def test_du07_nie_duplikat_znika_para_a_oba_dokumenty_zostaja(k: Kontekst, conn: sqlite3.Connection) -> None:
    a = _dodaj(k, numer="FV/7", nip=NIP_A, data=date(2026, 5, 7))
    b = _dodaj(k, numer="FV/7", nip=NIP_A, data=date(2026, 5, 7))
    _rozstrzygnij(k, a, b, Rozstrzygniecie.NIE_DUPLIKAT)
    assert _pary(k) == ()
    assert usluga_duplikaty.ukryte(k) == frozenset()
    zostale = usluga_dokumenty.dokumenty(k, PokazDokumenty(CzescDokumentow.BEZ_WPISU)).wiersze
    assert {dokument.id for dokument in zostale} == {a, b}


def test_du08_cofniecie_duplikatu_przywraca_pare_i_dokument(k: Kontekst) -> None:
    starszy = _dodaj(k, numer="FV/8", nip=NIP_A)
    mlodszy = _dodaj(k, numer="FV/8", nip=NIP_A)
    odpowiedz = usluga_duplikaty.rozstrzygnij(k, RozstrzygnijPare(starszy, mlodszy, Rozstrzygniecie.DUPLIKAT))
    assert usluga_duplikaty.ukryte(k) == frozenset({mlodszy})
    usluga_duplikaty.cofnij_rozstrzygniecie(
        k, CofnijRozstrzygniecie(rozstrzygniecie_id=odpowiedz.id, powod="Pomyłka przy wpisie")
    )
    assert len(_pary(k)) == 1
    assert usluga_duplikaty.ukryte(k) == frozenset()


def test_du09_druga_odpowiedz_dla_pary_odmawia_w_obu_kolejnosciach(k: Kontekst) -> None:
    a = _dodaj(k, numer="FV/9B", nip=NIP_A)
    b = _dodaj(k, numer="FV/9B", nip=NIP_A)
    _rozstrzygnij(k, a, b)
    for pierwszy, drugi in ((a, b), (b, a)):
        with pytest.raises(Odmowa) as blad:
            _rozstrzygnij(k, pierwszy, drugi, Rozstrzygniecie.NIE_DUPLIKAT)
        assert blad.value.kod == "rdzen.duplikat_rozstrzygniety"
        assert blad.value.pole == "dokument_a_id"


def test_du10_ten_sam_numer_dwa_razy_i_cofniecie_nieistniejacej(k: Kontekst) -> None:
    a = _dodaj(k, numer="FV/10", nip=NIP_A)
    with pytest.raises(Odmowa) as blad:
        _rozstrzygnij(k, a, a)
    assert blad.value.kod == "rdzen.duplikat_ten_sam"
    assert blad.value.pole == "dokument_b_id"
    with pytest.raises(Odmowa) as blad_cofniecia:
        usluga_duplikaty.cofnij_rozstrzygniecie(
            k, CofnijRozstrzygniecie(rozstrzygniecie_id=999, powod="Pomyłka")
        )
    assert blad_cofniecia.value.kod == "rdzen.rozstrzygniecia_nie_ma"
    assert blad_cofniecia.value.pole == "rozstrzygniecie_id"


def test_du11_okres_maj_zostawia_pare_z_maja_i_pare_bez_daty(k: Kontekst) -> None:
    for _ in range(2):
        _dodaj(k, numer="M/1", nip=NIP_A, data=date(2026, 5, 5))
    for _ in range(2):
        _dodaj(k, numer="K/1", nip=NIP_A, data=date(2026, 4, 20))
    for _ in range(2):
        _dodaj(k, numer="N/1", nip=NIP_B)
    pary = _pary(k, Okres.miesiac(2026, 5))
    assert {para.pierwszy for para in pary} == {"M/1", "N/1"}
    assert usluga_duplikaty.nierozstrzygniete_pary(k, Okres.miesiac(2026, 5)) == 2


def test_du12_ten_sam_numer_i_kwota_z_jednym_bez_nip_daje_pare_numer_i_kwota(k: Kontekst) -> None:
    _dodaj(k, numer="K/12", nip=NIP_A, kwota=Decimal("120.00"))
    _dodaj(k, numer="K/12", kwota=Decimal("120.00"))
    pary = _pary(k)
    assert len(pary) == 1
    assert pary[0].powod is PowodPary.NUMER_I_KWOTA


def test_du13_bez_numerow_ten_sam_nip_kwota_i_data_daja_pare_kontrahent(k: Kontekst) -> None:
    _dodaj(k, nip=NIP_A, kwota=Decimal("55.50"), data=date(2026, 5, 3))
    _dodaj(k, nip=NIP_A, kwota=Decimal("55.50"), data=date(2026, 5, 3))
    pary = _pary(k)
    assert len(pary) == 1
    assert pary[0].powod is PowodPary.KONTRAHENT_KWOTA_I_DATA


def test_upo_jest_czynnym_dokumentem_i_tworzy_pare(k: Kontekst) -> None:
    faktura = _dodaj(k, numer="FV/P", nip=NIP_A)
    upo = _dodaj(k, numer="FV/P", nip=NIP_A, rodzaj=RodzajDokumentu.UPO)
    (para,) = _pary(k)
    assert (para.a.id, para.b.id) == (faktura, upo)
    assert para.b.rodzaj is RodzajDokumentu.UPO


def test_numer_ksef_ma_pierwszenstwo_przed_numerem_i_nip(k: Kontekst, conn: sqlite3.Connection) -> None:
    a = _dodaj(k, numer="FV/A", nip=NIP_A, kwota=Decimal("10.00"))
    b = _dodaj(k, numer="FV/B", nip=NIP_B, kwota=Decimal("11.00"))
    _ustaw(conn, "UPDATE dokument SET nr_ksef = ? WHERE id IN (?, ?)", ("KSEF-1", a, b))
    pary = _pary(k)
    assert len(pary) == 1
    assert pary[0].powod is PowodPary.NUMER_KSEF
    assert "numer KSeF" in pary[0].zgodne


def test_ten_sam_numer_i_kwota_z_dwoma_nipami_to_nie_para(k: Kontekst) -> None:
    _dodaj(k, numer="FV/C", nip=NIP_A, kwota=Decimal("9.00"))
    _dodaj(k, numer="FV/C", nip=NIP_B, kwota=Decimal("9.00"))
    assert _pary(k) == ()


def test_puste_pola_nigdy_sie_nie_zgadzaja(k: Kontekst) -> None:
    _dodaj(k, numer="FV/D", kwota=Decimal("9.00"), data=date(2026, 5, 2))
    _dodaj(k, numer="FV/E", kwota=Decimal("9.00"), data=date(2026, 5, 2))
    assert _pary(k) == ()


def test_zgodne_i_rozne_pola_pary(k: Kontekst) -> None:
    _dodaj(k, numer="FV/F", nip=NIP_A, kwota=Decimal("100.00"), data=date(2026, 5, 4))
    _dodaj(k, numer="FV/F", nip=NIP_A, kwota=Decimal("120.00"), data=date(2026, 5, 4))
    (para,) = _pary(k)
    assert para.zgodne == ("rodzaj", "numer", "kontrahent", "data", "źródło")
    assert para.rozne == ("kwota",)
    assert para.rozne_tekst == "kwota"


def test_lista_par_niesie_uwage_o_podobienstwie(k: Kontekst) -> None:
    _dodaj(k, numer="FV/G", nip=NIP_A)
    _dodaj(k, numer="FV/G", nip=NIP_A)
    assert usluga_duplikaty.pary_duplikatow(k, PokazPary(None)).uwagi == (
        "Podobieństwo jest wskazówką, nie wyrokiem: ten sam numer mogą mieć faktura i jej korekta.",
    )


def test_dokumentu_nie_ma_wskazuje_pole_z_ktorego_brak(k: Kontekst) -> None:
    a = _dodaj(k, numer="FV/H", nip=NIP_A)
    with pytest.raises(Odmowa) as pierwszy:
        _rozstrzygnij(k, 999, a)
    assert pierwszy.value.kod == "rdzen.dokumentu_nie_ma"
    assert pierwszy.value.pole == "dokument_a_id"
    with pytest.raises(Odmowa) as drugi:
        _rozstrzygnij(k, a, 999)
    assert drugi.value.kod == "rdzen.dokumentu_nie_ma"
    assert drugi.value.pole == "dokument_b_id"


def test_cofniecie_bez_powodu_odmawia(k: Kontekst) -> None:
    a = _dodaj(k, numer="FV/I", nip=NIP_A)
    b = _dodaj(k, numer="FV/I", nip=NIP_A)
    odpowiedz = _rozstrzygnij(k, a, b)
    with pytest.raises(Odmowa) as blad:
        usluga_duplikaty.cofnij_rozstrzygniecie(k, CofnijRozstrzygniecie(rozstrzygniecie_id=odpowiedz, powod="   "))
    assert blad.value.kod == "rdzen.powod_pusty"
    assert blad.value.pole == "powod"


def test_podglad_nie_zapisuje_i_nie_duplikat_zostawia_oba(k: Kontekst, conn: sqlite3.Connection) -> None:
    a = _dodaj(k, numer="FV/J", nip=NIP_A)
    b = _dodaj(k, numer="FV/J", nip=NIP_A)
    podglad = usluga_duplikaty.podglad_rozstrzygnij(k, RozstrzygnijPare(a, b, Rozstrzygniecie.NIE_DUPLIKAT))
    assert podglad.skutki == ("Para znika z listy duplikatów.", "Oba dokumenty zostają w Do załatwienia.")
    assert _liczba(conn, "rozstrzygniecie_duplikatu") == 0


def test_powod_ukrycia_dla_dokumentu_znikajacego(k: Kontekst) -> None:
    starszy = _dodaj(k, numer="FV/K", nip=NIP_A)
    mlodszy = _dodaj(k, numer="FV/K", nip=NIP_A)
    _rozstrzygnij(k, starszy, mlodszy)
    assert usluga_duplikaty.powod_ukrycia(k, mlodszy) is not None
    assert usluga_duplikaty.powod_ukrycia(k, starszy) is None


def test_lista_rozstrzygnietych_pokazuje_czynne_odpowiedzi(k: Kontekst) -> None:
    starszy = _dodaj(k, numer="FV/L", nip=NIP_A)
    mlodszy = _dodaj(k, numer="FV/L", nip=NIP_A)
    _rozstrzygnij(k, starszy, mlodszy)
    wiersze = usluga_duplikaty.rozstrzygniete(k, PokazRozstrzygniete()).wiersze
    assert len(wiersze) == 1
    assert wiersze[0].pierwszy == "FV/L"
    assert wiersze[0].rozstrzygniecie is Rozstrzygniecie.DUPLIKAT


def test_rozstrzygnij_w_transakcji_zwraca_numer_odpowiedzi(k: Kontekst, conn: sqlite3.Connection) -> None:
    a = _dodaj(k, numer="FV/M", nip=NIP_A)
    b = _dodaj(k, numer="FV/M", nip=NIP_A)
    with transakcja(conn):
        numer = usluga_duplikaty.rozstrzygnij_pare_w_transakcji(k, RozstrzygnijPare(a, b, Rozstrzygniecie.DUPLIKAT))
    assert isinstance(numer, int)
    assert _liczba(conn, "rozstrzygniecie_duplikatu") == 1


def test_nierozstrzygniete_pary_liczy_pary_bez_odpowiedzi(k: Kontekst) -> None:
    a = _dodaj(k, numer="FV/N", nip=NIP_A)
    b = _dodaj(k, numer="FV/N", nip=NIP_A)
    _dodaj(k, numer="FV/O", nip=NIP_B)
    _dodaj(k, numer="FV/O", nip=NIP_B)
    assert usluga_duplikaty.nierozstrzygniete_pary(k, Okres.miesiac(2026, 5)) == 2
    _rozstrzygnij(k, a, b)
    assert usluga_duplikaty.nierozstrzygniete_pary(k, Okres.miesiac(2026, 5)) == 1


def test_operacje_maja_klucze_potwierdzenie_i_cofniecie_z_opisu() -> None:
    klucze = {operacja.klucz for operacja in OPERACJE_DUPLIKATOW}
    assert klucze == {
        "rdzen.duplikaty",
        "rdzen.duplikat_rozstrzygnij",
        "rdzen.duplikaty_rozstrzygniete",
        "rdzen.duplikat_cofnij",
    }
    (rozstrzygnij,) = [operacja for operacja in OPERACJE_DUPLIKATOW if operacja.klucz == "rdzen.duplikat_rozstrzygnij"]
    assert rozstrzygnij.skutek is Skutek.ZAPIS
    assert rozstrzygnij.cofa_operacja == CofaOperacja("rdzen.duplikat_cofnij", "rozstrzygniecie_id", "id")
    assert rozstrzygnij.potwierdzenie is not None
    assert rozstrzygnij.potwierdzenie.podglad is usluga_duplikaty.podglad_rozstrzygnij
    (lista,) = [operacja for operacja in OPERACJE_DUPLIKATOW if operacja.klucz == "rdzen.duplikaty"]
    assert lista.wykonaj is usluga_duplikaty.pary_duplikatow
    assert lista.skutek is Skutek.ODCZYT
