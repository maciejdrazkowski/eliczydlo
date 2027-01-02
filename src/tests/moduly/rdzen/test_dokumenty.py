"""Dokumenty: skan z datą, przypięcie do wpisu, odpięcie, wycofanie, części listy i szukanie wpisu.

Zegar testów stoi na 10.05.2026. Wpisy faktur i wyciągu czytają cudze moduły,
więc tam, gdzie chodzi o zaksięgowanie, wpis zastępuje atrapa. Wpłaty i umowy są prawdziwe, bo czyta je rdzen.
"""

from __future__ import annotations

import dataclasses
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.moduly.rdzen import baza_zapisy, usluga_dokument_szukaj, usluga_dokumenty
from eliczydlo.moduly.rdzen.dane_dokumenty import (
    CelDokumentu,
    CzescDokumentow,
    DodajDokument,
    OdepnijDokument,
    PokazDokumenty,
    PrzypnijDokument,
    RodzajDokumentu,
    SzukajWpisu,
    TrafienieWpisu,
    UstawDateDokumentu,
    WycofajDokument,
    ZrodloDokumentu,
)
from eliczydlo.moduly.rdzen.operacje_dokumenty import OPERACJE_DOKUMENTOW
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

ZEGAR_DOKUMENTOW = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "dokumenty.sqlite")
    yield polaczenie
    polaczenie.close()


def _kontekst(conn: sqlite3.Connection, tmp_path: Path) -> Kontekst:
    return dataclasses.replace(
        kontekst_testowy(conn),
        zegar=Zegar(ZEGAR_DOKUMENTOW),
        katalog_plikow=tmp_path / "pliki",
    )


def _dodaj(
    rodzaj: RodzajDokumentu = RodzajDokumentu.INNY,
    *,
    tresc: bytes = b"skan 1",
    numer: str | None = "DOK/1",
    nip: str | None = None,
    data: date | None = None,
    kwota: Decimal | None = None,
    cel: CelDokumentu | None = None,
    wiersz_id: int | None = None,
) -> DodajDokument:
    plik = Plik(nazwa="skan.pdf", typ_mime="application/pdf", tresc=tresc)
    return DodajDokument(
        plik=plik,
        rodzaj=rodzaj,
        numer=numer,
        kontrahent_nip=nip,
        data_dokumentu=data,
        kwota_brutto=kwota,
        cel=cel,
        wiersz_id=wiersz_id,
    )


def _wplata(conn: sqlite3.Connection, k: Kontekst, kwota_gr: int = 10000) -> int:
    with transakcja(conn):
        return baza_zapisy.wstaw_wplate(
            conn, k.zegar.teraz(), "pit_zaliczka", date(2026, 4, 20), "2026-04", kwota_gr, None, None, None
        )


def _umowa(conn: sqlite3.Connection, numer: str) -> int:
    with transakcja(conn):
        kursor = conn.execute(
            "INSERT INTO umowa (rodzaj, nazwa, numer, bezterminowa, utworzono) VALUES ('umowa', ?, ?, 1, ?)",
            (f"Umowa {numer}", numer, "2026-05-01T08:00:00.000Z"),
        )
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _zmien_dokument(conn: sqlite3.Connection, dokument_id: int, ustawienie: str, wartosc: str | int) -> None:
    # Kolumny spoza zwykłej ścieżki (źródło KSeF, przeniesiona tabela) ustawia się wprost, jak robi to przeniesienie.
    with transakcja(conn):
        conn.execute(f"UPDATE dokument SET {ustawienie} = ? WHERE id = ?", (wartosc, dokument_id))


def _liczba(conn: sqlite3.Connection, tabela: str) -> int:
    wynik: tuple[int] = conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()
    return wynik[0]


def _ids(k: Kontekst, czesc: CzescDokumentow) -> set[int]:
    return {w.id for w in usluga_dokumenty.dokumenty(k, PokazDokumenty(czesc)).wiersze}


def _wpis_zaksiegowany(monkeypatch: pytest.MonkeyPatch, wiersz_id: int) -> None:
    """Atrapa wpisu faktury, który jest w księdze. Zaksięgowanie liczy moduł faktur, a jego testy są osobno."""

    def wpis(k: Kontekst, cel: CelDokumentu, numer_wiersza: int) -> TrafienieWpisu | None:
        if numer_wiersza != wiersz_id:
            return None
        return TrafienieWpisu(
            cel=cel,
            wiersz_id=numer_wiersza,
            numer="FZ/5",
            opis="Dostawca",
            dzien=date(2026, 4, 1),
            kwota=Decimal("123.00"),
            zaksiegowany=True,
        )

    monkeypatch.setattr(usluga_dokument_szukaj, "wpis_dokumentu", wpis)


def test_skan_dodany_od_razu_do_wpisu_jest_przypiety_i_ma_plik_na_dysku(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    k = _kontekst(conn, tmp_path)
    wplata = _wplata(conn, k)
    wynik = usluga_dokumenty.dodaj_dokument(k, _dodaj(cel=CelDokumentu.WPLATA, wiersz_id=wplata))
    dok = usluga_dokumenty.dokument(k, wynik.id)
    assert dok.cel is CelDokumentu.WPLATA
    assert dok.wiersz_id == wplata
    assert (tmp_path / "pliki" / dok.klucz_pliku).read_bytes() == b"skan 1"


def test_odmowa_przy_nieistniejacym_wpisie_nie_zostawia_wiersza_ani_pliku(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    k = _kontekst(conn, tmp_path)
    with pytest.raises(Odmowa) as blad:
        usluga_dokumenty.dodaj_dokument(k, _dodaj(cel=CelDokumentu.WPLATA, wiersz_id=999))
    assert blad.value.kod == "rdzen.dokument_wpisu_nie_ma"
    assert _liczba(conn, "dokument") == 0
    assert _liczba(conn, "plik") == 0
    assert not (tmp_path / "pliki").exists()


def test_ten_sam_plik_jest_juz_w_programie_a_wycofany_wraca_z_nowymi_danymi(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    k = _kontekst(conn, tmp_path)
    pierwszy = usluga_dokumenty.dodaj_dokument(k, _dodaj(numer="DOK/1")).id
    with pytest.raises(Odmowa) as blad:
        usluga_dokumenty.dodaj_dokument(k, _dodaj(numer="DOK/1"))
    assert blad.value.kod == "rdzen.dokument_juz_jest"
    usluga_dokumenty.wycofaj(k, WycofajDokument(dokument_id=pierwszy, powod="Zły skan."))
    wynik = usluga_dokumenty.dodaj_dokument(k, _dodaj(numer="DOK/2"))
    assert wynik.id == pierwszy
    assert usluga_dokumenty.dokument(k, pierwszy).numer_dokumentu == "DOK/2"


def test_cel_i_wpis_podaje_sie_razem(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    for polecenie in (_dodaj(cel=CelDokumentu.WPLATA), _dodaj(wiersz_id=3)):
        with pytest.raises(Odmowa) as blad:
            usluga_dokumenty.dodaj_dokument(k, polecenie)
        assert blad.value.kod == "rdzen.dokument_cel_niepelny"


def test_faktura_sprzedazy_nie_przypnie_sie_do_zakupu(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    with pytest.raises(Odmowa) as blad:
        usluga_dokumenty.dodaj_dokument(
            k,
            _dodaj(RodzajDokumentu.FAKTURA_SPRZEDAZY, cel=CelDokumentu.FAKTURA_ZAKUPU, wiersz_id=5),
        )
    assert blad.value.kod == "rdzen.dokument_zla_para"


def test_dokument_bez_daty_przechodzi_do_czesci_bez_wpisu_po_dacie(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    dokument_id = usluga_dokumenty.dodaj_dokument(k, _dodaj()).id
    assert dokument_id in _ids(k, CzescDokumentow.BEZ_DATY)
    usluga_dokumenty.ustaw_date(k, UstawDateDokumentu(dokument_id=dokument_id, data_dokumentu=date(2026, 5, 5)))
    assert dokument_id not in _ids(k, CzescDokumentow.BEZ_DATY)
    assert dokument_id in _ids(k, CzescDokumentow.BEZ_WPISU)


def test_data_z_przyszlosci_odmawia(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    dokument_id = usluga_dokumenty.dodaj_dokument(k, _dodaj()).id
    with pytest.raises(Odmowa) as blad:
        usluga_dokumenty.ustaw_date(k, UstawDateDokumentu(dokument_id=dokument_id, data_dokumentu=date(2026, 5, 11)))
    assert blad.value.kod == "rdzen.dokument_data"


def test_przypiecie_przypietego_i_odpiecie_nieprzypietego_odmawiaja(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    wplata = _wplata(conn, k)
    przypiety = usluga_dokumenty.dodaj_dokument(k, _dodaj(cel=CelDokumentu.WPLATA, wiersz_id=wplata)).id
    with pytest.raises(Odmowa) as blad:
        usluga_dokumenty.przypnij(
            k, PrzypnijDokument(dokument_id=przypiety, cel=CelDokumentu.WPLATA, wiersz_id=wplata)
        )
    assert blad.value.kod == "rdzen.dokument_przypiety"
    wolny = usluga_dokumenty.dodaj_dokument(k, _dodaj(tresc=b"skan 2")).id
    with pytest.raises(Odmowa) as blad:
        usluga_dokumenty.odepnij(k, OdepnijDokument(dokument_id=wolny, powod="Test."))
    assert blad.value.kod == "rdzen.dokument_nieprzypiety"


def test_odpiecie_wraca_do_bez_wpisu_i_zapisuje_powod_w_dzienniku(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    wplata = _wplata(conn, k)
    dokument_id = usluga_dokumenty.dodaj_dokument(
        k, _dodaj(data=date(2026, 4, 1), cel=CelDokumentu.WPLATA, wiersz_id=wplata)
    ).id
    usluga_dokumenty.odepnij(k, OdepnijDokument(dokument_id=dokument_id, powod="Zły wpis."))
    assert dokument_id in _ids(k, CzescDokumentow.BEZ_WPISU)
    assert dziennik.wpisy_wiersza(conn, "dokument", dokument_id)[-1].powod == "Zły wpis."


def test_odpiecie_jedynego_dokumentu_zaksiegowanego_wpisu_odmawia(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _kontekst(conn, tmp_path)
    _wpis_zaksiegowany(monkeypatch, wiersz_id=5)
    pierwszy = usluga_dokumenty.dodaj_dokument(
        k, _dodaj(RodzajDokumentu.FAKTURA_ZAKUPU, cel=CelDokumentu.FAKTURA_ZAKUPU, wiersz_id=5)
    ).id
    drugi = usluga_dokumenty.dodaj_dokument(
        k, _dodaj(RodzajDokumentu.FAKTURA_ZAKUPU, tresc=b"skan 2", cel=CelDokumentu.FAKTURA_ZAKUPU, wiersz_id=5)
    ).id
    usluga_dokumenty.odepnij(k, OdepnijDokument(dokument_id=pierwszy, powod="Drugi skan jest właściwy."))
    with pytest.raises(Odmowa) as blad:
        usluga_dokumenty.odepnij(k, OdepnijDokument(dokument_id=drugi, powod="Test."))
    assert blad.value.kod == "rdzen.dokument_zaksiegowany"


def test_zaksiegowany_wpis_blokuje_zmiane_daty(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Dokument przypięty do zaksięgowanego wpisu nie zmienia daty.
    k = _kontekst(conn, tmp_path)
    _wpis_zaksiegowany(monkeypatch, wiersz_id=5)
    dokument_id = usluga_dokumenty.dodaj_dokument(
        k, _dodaj(RodzajDokumentu.FAKTURA_ZAKUPU, cel=CelDokumentu.FAKTURA_ZAKUPU, wiersz_id=5)
    ).id
    with pytest.raises(Odmowa) as blad:
        usluga_dokumenty.ustaw_date(k, UstawDateDokumentu(dokument_id=dokument_id, data_dokumentu=date(2026, 5, 5)))
    assert blad.value.kod == "rdzen.dokument_zaksiegowany"


def test_dokument_z_ksef_nie_odpina_sie(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    wplata = _wplata(conn, k)
    dokument_id = usluga_dokumenty.dodaj_dokument(k, _dodaj(cel=CelDokumentu.WPLATA, wiersz_id=wplata)).id
    _zmien_dokument(conn, dokument_id, "zrodlo", ZrodloDokumentu.KSEF.value)
    with pytest.raises(Odmowa) as blad:
        usluga_dokumenty.odepnij(k, OdepnijDokument(dokument_id=dokument_id, powod="Test."))
    assert blad.value.kod == "rdzen.dokument_zrodlowy"


def test_szukanie_numeru_zwraca_najwyzej_dwadziescia_z_uwaga(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    for i in range(25):
        _umowa(conn, f"UM/{2000 + i}/01")
    szerokie = usluga_dokument_szukaj.wpis_szukaj(
        k, SzukajWpisu(cel=CelDokumentu.UMOWA, tekst="UM/", kwota=None, dzien=None)
    )
    assert len(szerokie.wiersze) == 20
    assert len(szerokie.uwagi) == 1
    dokladny = usluga_dokument_szukaj.wpis_szukaj(
        k, SzukajWpisu(cel=CelDokumentu.UMOWA, tekst="UM/2012/01", kwota=None, dzien=None)
    )
    assert dokladny.wiersze[0].numer == "UM/2012/01"


def test_kwota_najblizsza_idzie_pierwsza(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    _wplata(conn, k, kwota_gr=9900)
    blizsza = _wplata(conn, k, kwota_gr=10000)
    trafienia = usluga_dokument_szukaj.szukaj_wpisu(
        k, SzukajWpisu(cel=CelDokumentu.WPLATA, tekst=None, kwota=Decimal("100.00"), dzien=None)
    )
    assert trafienia[0].wiersz_id == blizsza


def test_puste_kryteria_i_brak_dokumentu_odmawiaja(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    with pytest.raises(Odmowa) as blad:
        usluga_dokument_szukaj.szukaj_wpisu(
            k, SzukajWpisu(cel=CelDokumentu.WPLATA, tekst="  ", kwota=None, dzien=None)
        )
    assert blad.value.kod == "rdzen.szukaj_puste"
    with pytest.raises(Odmowa) as blad:
        usluga_dokumenty.dokument(k, 999)
    assert blad.value.kod == "rdzen.dokumentu_nie_ma"


def test_upo_bez_wpisu_nie_jest_do_zalatwienia(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    bez_daty = usluga_dokumenty.dodaj_dokument(k, _dodaj(RodzajDokumentu.UPO, tresc=b"upo 1")).id
    z_data = usluga_dokumenty.dodaj_dokument(
        k, _dodaj(RodzajDokumentu.UPO, tresc=b"upo 2", data=date(2026, 4, 1))
    ).id
    assert bez_daty not in _ids(k, CzescDokumentow.BEZ_DATY)
    assert z_data not in _ids(k, CzescDokumentow.BEZ_WPISU)


def test_usluga_rdzenia_nie_ladowuje_cudzych_modulow() -> None:
    kod = (
        "import sys\n"
        "import eliczydlo.moduly.rdzen.usluga\n"
        "zabronione = [m for m in ('eliczydlo.moduly.faktury', 'eliczydlo.moduly.bank', "
        "'eliczydlo.moduly.kpir') if m in sys.modules]\n"
        "print(zabronione)\n"
    )
    wynik = subprocess.run(
        [sys.executable, "-c", kod],
        capture_output=True,
        text=True,
        check=True,
        cwd=Path(eliczydlo.__file__).resolve().parents[1],
    )
    assert wynik.stdout.strip() == "[]"


def test_przeniesiony_dokument_liczy_sie_jako_przypisany_bez_celu(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    dokument_id = usluga_dokumenty.dodaj_dokument(k, _dodaj()).id
    _zmien_dokument(conn, dokument_id, "tabela", "zaplata")
    _zmien_dokument(conn, dokument_id, "wiersz_id", 7)
    wiersze = usluga_dokumenty.dokumenty(k, PokazDokumenty(CzescDokumentow.PRZYPISANE)).wiersze
    dok = next(w for w in wiersze if w.id == dokument_id)
    assert dok.cel is None
    assert dok.wiersz_id == 7


def test_dokument_zwraca_pola_i_normalizuje_nip(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    dokument_id = usluga_dokumenty.dodaj_dokument(
        k, _dodaj(nip="PL 123-456-32-18", numer="FV/1/2026", data=date(2026, 4, 1), kwota=Decimal("123.45"))
    ).id
    dok = usluga_dokumenty.dokument(k, dokument_id)
    assert dok.kontrahent_nip == "1234563218"
    assert dok.numer_dokumentu == "FV/1/2026"
    assert dok.kwota_brutto == Decimal("123.45")
    assert dok.zrodlo is ZrodloDokumentu.RECZNIE
    assert dok.dodano.tzinfo is not None


def test_nip_z_zla_suma_kontrolna_odmawia(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    with pytest.raises(Odmowa) as blad:
        usluga_dokumenty.dodaj_dokument(k, _dodaj(nip="1234563219"))
    assert blad.value.kod == "rdzen.nip_bledny"


def test_kwota_z_ulamkiem_grosza_odmawia(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    with pytest.raises(Odmowa) as blad:
        usluga_dokumenty.dodaj_dokument(k, _dodaj(kwota=Decimal("10.005")))
    assert blad.value.kod == "rdzen.kwota_grosze"


def test_wycofanie_przypietego_i_zrodlowego_odmawia(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    wplata = _wplata(conn, k)
    przypiety = usluga_dokumenty.dodaj_dokument(k, _dodaj(cel=CelDokumentu.WPLATA, wiersz_id=wplata)).id
    with pytest.raises(Odmowa) as blad:
        usluga_dokumenty.wycofaj(k, WycofajDokument(dokument_id=przypiety, powod="Test."))
    assert blad.value.kod == "rdzen.dokument_przypiety"
    zrodlowy = usluga_dokumenty.dodaj_dokument(k, _dodaj(tresc=b"skan 2")).id
    _zmien_dokument(conn, zrodlowy, "zrodlo", ZrodloDokumentu.WYSTAWIENIE.value)
    with pytest.raises(Odmowa) as blad:
        usluga_dokumenty.wycofaj(k, WycofajDokument(dokument_id=zrodlowy, powod="Test."))
    assert blad.value.kod == "rdzen.dokument_zrodlowy"


def test_srodek_trwaly_odmawia_do_czasu_kpir(conn: sqlite3.Connection, tmp_path: Path) -> None:
    k = _kontekst(conn, tmp_path)
    with pytest.raises(Odmowa) as blad:
        usluga_dokumenty.dodaj_dokument(
            k, _dodaj(RodzajDokumentu.INNY, cel=CelDokumentu.SRODEK_TRWALY, wiersz_id=3)
        )
    assert blad.value.kod == "rdzen.cel_niedostepny"


def test_operacje_dokumentow_maja_zamkniety_zestaw_kluczy() -> None:
    klucze = {operacja.klucz for operacja in OPERACJE_DOKUMENTOW}
    assert klucze == {
        "rdzen.dokumenty",
        "rdzen.dokument_dodaj",
        "rdzen.dokument_data",
        "rdzen.dokument_przypnij",
        "rdzen.dokument_odepnij",
        "rdzen.dokument_wycofaj",
        "rdzen.wpis_szukaj",
    }
