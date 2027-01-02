"""Oznaczenie płatności numerem KSeF: reguła art. 108g ust. 1 i usługa składająca dane z faktur zakupu.

Wartości są z treści art. 108g i z opisu kroku N05-1-10. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.bank import usluga_odczyt
from eliczydlo.moduly.bank.dane_oznaczenie import DaneOznaczenia, DokumentPlacony, FakturaPlacona, SposobPlatnosci
from eliczydlo.moduly.bank.reguly_oznaczenie import OZNACZENIE_PLATNOSCI
from eliczydlo.moduly.bank.usluga_oznaczenie import PoliczOznaczenie, oznaczenie
from eliczydlo.moduly.faktury import usluga_odczyt as faktury_odczyt
from eliczydlo.moduly.faktury.dane import SposobWystawienia
from eliczydlo.moduly.faktury.usluga_odczyt import FakturaDoZaplaty
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from tests.moduly.faktury import fabryka_faktur as fab

PRZEPISY = wczytaj()
# Przepis obowiązuje od płatności dokonanych 1.01.2027, a dzień wcześniej jest jeszcze bez obowiązku.
PRZED_WEJSCIEM = date(2026, 12, 31)
PO_WEJSCIU = date(2027, 1, 1)

CZYNNA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
ZWOLNIONA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
NIP = "1234563218"


def _faktura(
    dokument: DokumentPlacony = DokumentPlacony.USTRUKTURYZOWANA,
    nr_ksef: str | None = "KSEF-1",
    *,
    wstrzymana: bool = False,
) -> FakturaPlacona:
    return FakturaPlacona(dokument=dokument, nr_ksef=nr_ksef, wstrzymana_komunikatem=wstrzymana)


def _dane(
    *faktury: FakturaPlacona,
    sposob: SposobPlatnosci = SposobPlatnosci.PRZELEW,
    odbiorca: bool | None = True,
    cudzy: bool | None = None,
    zbiorczy: str | None = None,
) -> DaneOznaczenia:
    return DaneOznaczenia(sposob, faktury, odbiorca, cudzy, zbiorczy)


def _policz(dzien: date, dane: DaneOznaczenia, cechy: Cechy = CZYNNA) -> Obliczenie:
    return policz(OZNACZENIE_PLATNOSCI, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _obowiazek(wynik: Obliczenie) -> bool:
    wartosc = wynik.ustalenie("obowiazek").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


def test_przed_1_stycznia_2027_nie_ma_obowiazku() -> None:
    assert _obowiazek(_policz(PRZED_WEJSCIEM, _dane(_faktura()))) is False


def test_pierwszy_dzien_obowiazku_i_numery_w_kolejnosci_faktur() -> None:
    wynik = _policz(PO_WEJSCIU, _dane(_faktura(nr_ksef="KSEF-1"), _faktura(nr_ksef="KSEF-2")))
    assert _obowiazek(wynik) is True
    assert wynik.ustalenie("oznaczenie").wartosc == "KSEF-1, KSEF-2"


@pytest.mark.parametrize(
    ("dokument", "ma_obowiazek"),
    [
        pytest.param(DokumentPlacony.USTRUKTURYZOWANA, True, id="ustrukturyzowana"),
        pytest.param(DokumentPlacony.OFFLINE24, True, id="offline24"),
        pytest.param(DokumentPlacony.NIEDOSTEPNOSC, True, id="niedostepnosc"),
        # Art. 108g ust. 1 nie wymienia awarii, a poza KSeF nie ma numeru do podania.
        pytest.param(DokumentPlacony.AWARIA, False, id="awaria"),
        pytest.param(DokumentPlacony.POZA_KSEF, False, id="poza_ksef"),
    ],
)
def test_obowiazek_zalezy_od_rodzaju_dokumentu(dokument: DokumentPlacony, ma_obowiazek: bool) -> None:
    assert _obowiazek(_policz(PO_WEJSCIU, _dane(_faktura(dokument)))) is ma_obowiazek


def test_faktura_wstrzymana_komunikatem_nie_ma_obowiazku() -> None:
    faktura = _faktura(DokumentPlacony.OFFLINE24, None, wstrzymana=True)
    assert _obowiazek(_policz(PO_WEJSCIU, _dane(faktura))) is False


def test_brak_numeru_ksef_odmawia_z_polem_faktury() -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(PO_WEJSCIU, _dane(_faktura(nr_ksef="KSEF-1"), _faktura(DokumentPlacony.OFFLINE24, None)))
    assert blad.value.kod == "bank.brak_numeru_ksef"
    assert blad.value.pole == "faktury.1.nr_ksef"


def test_identyfikator_zbiorczy_zastepuje_numery() -> None:
    # Przy identyfikatorze zbiorczym numer każdej faktury nie jest potrzebny, więc brak numeru nie odmawia.
    dane = _dane(_faktura(nr_ksef="KSEF-1"), _faktura(DokumentPlacony.OFFLINE24, None), zbiorczy="ZB-1")
    assert _policz(PO_WEJSCIU, dane).ustalenie("oznaczenie").wartosc == "ZB-1"


def test_przelew_bez_tytulu_nie_ma_obowiazku() -> None:
    assert _obowiazek(_policz(PO_WEJSCIU, _dane(_faktura(), sposob=SposobPlatnosci.BEZ_TYTULU))) is False


def test_polecenie_zaplaty_daje_obowiazek_wystawcy() -> None:
    wynik = _policz(PO_WEJSCIU, _dane(_faktura(), sposob=SposobPlatnosci.POLECENIE_ZAPLATY))
    assert _obowiazek(wynik) is False
    assert wynik.ustalenie("podaje_wystawca").wartosc is True


@pytest.mark.parametrize(
    ("cudzy", "cechy", "ma_obowiazek"),
    [
        pytest.param(False, CZYNNA, False, id="cudzy_nieczynny"),
        pytest.param(True, ZWOLNIONA, True, id="cudzy_czynny_a_firma_zwolniona"),
        pytest.param(None, ZWOLNIONA, False, id="wlasny_zwolniony"),
        pytest.param(None, CZYNNA, True, id="wlasny_czynny"),
    ],
)
def test_status_nabywcy(cudzy: bool | None, cechy: Cechy, ma_obowiazek: bool) -> None:
    assert _obowiazek(_policz(PO_WEJSCIU, _dane(_faktura(), cudzy=cudzy), cechy=cechy)) is ma_obowiazek


def test_brak_wykazu_odmawia_gdy_sa_objete_faktury() -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(PO_WEJSCIU, _dane(_faktura(), odbiorca=None))
    assert blad.value.kod == "bank.brak_statusu_odbiorcy"
    assert blad.value.pole == "odbiorca_czynny"


def test_brak_wykazu_bez_objetych_faktur_nie_odmawia() -> None:
    dane = _dane(_faktura(DokumentPlacony.POZA_KSEF, None), odbiorca=None)
    assert _obowiazek(_policz(PO_WEJSCIU, dane)) is False


def test_sprzedawca_nieczynny_zdejmuje_obowiazek() -> None:
    assert _obowiazek(_policz(PO_WEJSCIU, _dane(_faktura(), odbiorca=False))) is False


# Usługa składa dane z faktur zakupu w bazie. Testy czytają fikcyjną firmę z fabryki, która jest zwolniona z VAT.


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = fab.nowa_baza(tmp_path)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    return fab.kontekst(conn)


def _zakup(
    conn: sqlite3.Connection,
    *,
    numer: str,
    nr_ksef: str | None,
    tryb: str | None = "Online",
    kraj: str = "PL",
    identyfikator: str = f"PL{NIP}",
) -> int:
    # Zatwierdzony zakup nie przyjmuje zmiany trybu ani sprzedawcy, więc najpierw powstaje szkic.
    zakup_id = fab.zakup(conn, numer=numer, data_wystawienia=date(2026, 12, 20), nr_ksef=nr_ksef, zatwierdzony=False)
    conn.execute(
        "UPDATE faktura_zakupu SET tryb_wystawienia = ?, sprzedawca_kraj = ?, sprzedawca_identyfikator = ? WHERE id = ?",
        (tryb, kraj, identyfikator, zakup_id),
    )
    conn.execute("UPDATE faktura_zakupu SET zatwierdzono = ? WHERE id = ?", (fab.CHWILA, zakup_id))
    return zakup_id


def _status_vat(monkeypatch: pytest.MonkeyPatch, wynik: bool | None) -> None:
    monkeypatch.setattr(usluga_odczyt, "status_vat_na_dzien", lambda k, nip, dzien: wynik)


def _p(
    *,
    faktury: tuple[int, ...] = (),
    wstrzymane: tuple[int, ...] = (),
    cudzy: bool | None = True,
    zbiorczy: str | None = None,
) -> PoliczOznaczenie:
    return PoliczOznaczenie(
        dzien=PO_WEJSCIU,
        sposob=SposobPlatnosci.PRZELEW,
        faktury=faktury,
        cudzy_nabywca_czynny=cudzy,
        wstrzymane=wstrzymane,
        identyfikator_zbiorczy=zbiorczy,
    )


def test_do_oznaczenia_mapuje_tryb_numer_i_nip(conn: sqlite3.Connection, k: Kontekst) -> None:
    ksef = _zakup(conn, numer="FZ/1", nr_ksef="KSEF-1", tryb="Online")
    offline = _zakup(conn, numer="FZ/2", nr_ksef="KSEF-2", tryb="Offline")
    poza = _zakup(conn, numer="FZ/3", nr_ksef=None, tryb=None)
    assert faktury_odczyt.do_oznaczenia(k, (offline, ksef, poza)) == (
        FakturaDoZaplaty(offline, SposobWystawienia.OFFLINE24, "KSEF-2", NIP),
        FakturaDoZaplaty(ksef, SposobWystawienia.KSEF, "KSEF-1", NIP),
        FakturaDoZaplaty(poza, None, None, NIP),
    )


def test_zagraniczny_sprzedawca_nie_ma_nip(conn: sqlite3.Connection, k: Kontekst) -> None:
    zakup = _zakup(conn, numer="FZ/4", nr_ksef="KSEF-4", kraj="DE", identyfikator="DE123456789")
    assert faktury_odczyt.do_oznaczenia(k, (zakup,))[0].sprzedawca_nip is None


def test_do_oznaczenia_brak_faktury_to_blad_programu(conn: sqlite3.Connection, k: Kontekst) -> None:
    with pytest.raises(ValueError):
        faktury_odczyt.do_oznaczenia(k, (999,))


def test_do_oznaczenia_powtorzone_id_to_blad(conn: sqlite3.Connection, k: Kontekst) -> None:
    zakup = _zakup(conn, numer="FZ/1", nr_ksef="KSEF-1")
    with pytest.raises(ValueError):
        faktury_odczyt.do_oznaczenia(k, (zakup, zakup))


def test_oznaczenie_sklada_numery_w_kolejnosci_faktur(
    conn: sqlite3.Connection, k: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    _status_vat(monkeypatch, True)
    pierwsza = _zakup(conn, numer="FZ/1", nr_ksef="KSEF-1")
    druga = _zakup(conn, numer="FZ/2", nr_ksef="KSEF-2")
    assert oznaczenie(k, _p(faktury=(druga, pierwsza))).ustalenie("oznaczenie").wartosc == "KSEF-2, KSEF-1"


def test_wstrzymana_faktura_wypada_z_tytulu(
    conn: sqlite3.Connection, k: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    _status_vat(monkeypatch, True)
    pierwsza = _zakup(conn, numer="FZ/1", nr_ksef="KSEF-1")
    wstrzymana = _zakup(conn, numer="FZ/2", nr_ksef=None)
    wynik = oznaczenie(k, _p(faktury=(pierwsza, wstrzymana), wstrzymane=(wstrzymana,)))
    assert wynik.ustalenie("oznaczenie").wartosc == "KSEF-1"


def test_rozni_sprzedawcy_odmawiaja(conn: sqlite3.Connection, k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _status_vat(monkeypatch, True)
    pierwsza = _zakup(conn, numer="FZ/1", nr_ksef="KSEF-1")
    druga = _zakup(conn, numer="FZ/2", nr_ksef="KSEF-2", identyfikator="PL9999999999")
    with pytest.raises(Odmowa) as blad:
        oznaczenie(k, _p(faktury=(pierwsza, druga)))
    assert blad.value.kod == "bank.rozni_sprzedawcy"
    assert blad.value.pole == "faktury"


def test_brak_wyniku_wykazu_odmawia(conn: sqlite3.Connection, k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _status_vat(monkeypatch, None)
    zakup = _zakup(conn, numer="FZ/1", nr_ksef="KSEF-1")
    with pytest.raises(Odmowa) as blad:
        oznaczenie(k, _p(faktury=(zakup,)))
    assert blad.value.kod == "bank.brak_statusu_odbiorcy"


def test_zagraniczny_sprzedawca_nie_pyta_wykazu(
    conn: sqlite3.Connection, k: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Brak NIP daje odbiorcę nieczynnego bez sprawdzania, więc wykaz nie zwraca odmowy.
    _status_vat(monkeypatch, None)
    zakup = _zakup(conn, numer="FZ/1", nr_ksef=None, kraj="DE", identyfikator="DE123456789")
    assert oznaczenie(k, _p(faktury=(zakup,))).ustalenie("obowiazek").wartosc is False


def test_bez_cudzego_nabywcy_liczy_sie_wlasny_status(
    conn: sqlite3.Connection, k: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Firma testowa jest zwolniona z VAT, więc płatność za własną fakturę nie ma obowiązku.
    _status_vat(monkeypatch, True)
    zakup = _zakup(conn, numer="FZ/1", nr_ksef="KSEF-1")
    assert oznaczenie(k, _p(faktury=(zakup,), cudzy=None)).ustalenie("obowiazek").wartosc is False


def test_wstrzymana_spoza_listy_to_blad(k: Kontekst) -> None:
    with pytest.raises(ValueError):
        oznaczenie(k, _p(faktury=(), wstrzymane=(1,)))
