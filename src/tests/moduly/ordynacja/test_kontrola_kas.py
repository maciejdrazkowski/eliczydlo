"""Korekta w kontroli celno-skarbowej: przykłady 12-01 do 12-23 z N11-1-12 i usługa kontroli. Oczekiwane wartości są z przykładów, nie z kodu."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.ordynacja import usluga_kontrola_kas as usluga
from eliczydlo.moduly.ordynacja import usluga_postepowania
from eliczydlo.moduly.ordynacja.dane_kontrola_kas import (
    DaneKorektyKas,
    KontrolaKas,
    KoniecKontroliKas,
    PokazKontroleKas,
    UzupelnijKontroleKas,
    WycofajKontroleKas,
    ZakonczKontroleKas,
    ZapiszKontroleKas,
)
from eliczydlo.moduly.ordynacja.dane_postepowania import DodajPostepowanie, PodatekPostepowania, RodzajPostepowania
from eliczydlo.moduly.ordynacja.podstawy import KAS_83_1C
from eliczydlo.moduly.ordynacja.reguly_kontrola_kas import PRAWO_DO_KOREKTY_KAS
from eliczydlo.moduly.ordynacja.usluga_korekta import sprawdz_korekte
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
PRZEPISY = wczytaj()
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
PIT = PodatekPostepowania.PIT
OKRES = Okres.miesiac(2026, 10)
WYNIK = KoniecKontroliKas.WYNIK
ZAWIADOMIENIE = KoniecKontroliKas.ZAWIADOMIENIE


def _kontrola(
    *,
    doreczono: date = date(2026, 11, 2),
    zakonczono: date | None = None,
    koniec: KoniecKontroliKas | None = None,
    nieprawidlowosci: bool | None = None,
    uwzgledniono: date | None = None,
    przeksztalcono: date | None = None,
) -> KontrolaKas:
    return KontrolaKas(
        id=1,
        podatek=PIT,
        okres=OKRES,
        doreczono_upowaznienie=doreczono,
        zakonczono=zakonczono,
        koniec=koniec,
        nieprawidlowosci=nieprawidlowosci,
        uwzgledniono=uwzgledniono,
        przeksztalcono=przeksztalcono,
    )


def _wynik(
    nieprawidlowosci: bool | None = True,
    *,
    uwzgledniono: date | None = None,
    przeksztalcono: date | None = None,
) -> KontrolaKas:
    # Wynik doręczono 1.12.2026, upoważnienie 2.11.2026.
    return _kontrola(
        zakonczono=date(2026, 12, 1),
        koniec=WYNIK,
        nieprawidlowosci=nieprawidlowosci,
        uwzgledniono=uwzgledniono,
        przeksztalcono=przeksztalcono,
    )


def _licz(dzien: date, kontrola: KontrolaKas) -> tuple[bool, str, bool, bool]:
    obliczenie = policz(
        PRAWO_DO_KOREKTY_KAS,
        DaneKorektyKas(dzien=dzien, kontrola=kontrola),
        cechy=JDG,
        na_dzien=dzien,
        przepisy=PRZEPISY,
    )
    wolno = obliczenie.ustalenie("wolno").wartosc
    przyczyna = obliczenie.ustalenie("przyczyna").wartosc
    nie_cofa = obliczenie.ustalenie("nie_cofa_ustalen").wartosc
    zgodna = obliczenie.ustalenie("zgodna_z_wynikiem").wartosc
    assert isinstance(wolno, bool)
    assert isinstance(przyczyna, str)
    assert isinstance(nie_cofa, bool)
    assert isinstance(zgodna, bool)
    return wolno, przyczyna, nie_cofa, zgodna


# (dzień korekty, kontrola, oczekiwane: wolno, przyczyna, nie cofa ustaleń, zgodna z wynikiem)
@pytest.mark.parametrize(
    ("dzien", "kontrola", "oczekiwane"),
    [
        pytest.param(date(2026, 11, 1), _kontrola(), (True, "BRAK", False, False), id="12-01-przed-upowaznieniem"),
        pytest.param(date(2026, 11, 2), _kontrola(), (True, "BRAK", False, False), id="12-01-dzien-doreczenia"),
        pytest.param(date(2026, 11, 16), _kontrola(), (True, "BRAK", False, False), id="12-01-ostatni-dzien"),
        pytest.param(
            date(2026, 11, 17), _kontrola(), (False, "PO_TERMINIE_KAS", False, False), id="12-01-po-terminie"
        ),
        pytest.param(
            date(2026, 11, 16),
            _kontrola(doreczono=date(2026, 10, 31)),
            (True, "BRAK", False, False),
            id="12-02-sobota-przesunieta",
        ),
        pytest.param(
            date(2026, 11, 17),
            _kontrola(doreczono=date(2026, 10, 31)),
            (False, "PO_TERMINIE_KAS", False, False),
            id="12-02-po-przesunieciu",
        ),
        pytest.param(date(2026, 12, 1), _wynik(), (True, "BRAK", True, True), id="12-03-pierwszy-dzien"),
        pytest.param(date(2026, 12, 15), _wynik(), (True, "BRAK", True, True), id="12-03-ostatni-dzien"),
        pytest.param(
            date(2026, 12, 16), _wynik(), (False, "PO_TERMINIE_KAS", True, False), id="12-03-po-terminie"
        ),
        pytest.param(date(2026, 12, 16), _wynik(False), (True, "BRAK", False, False), id="12-04-bez-nieprawidlowosci"),
        pytest.param(
            date(2026, 12, 17),
            _wynik(uwzgledniono=date(2026, 12, 18)),
            (False, "PO_TERMINIE_KAS", True, False),
            id="12-05-przed-uwzglednieniem",
        ),
        pytest.param(
            date(2026, 12, 18),
            _wynik(uwzgledniono=date(2026, 12, 18)),
            (True, "BRAK", True, False),
            id="12-05-uwzglednienie",
        ),
        pytest.param(
            date(2027, 1, 19),
            _wynik(przeksztalcono=date(2027, 1, 20)),
            (False, "PO_TERMINIE_KAS", True, False),
            id="12-06-przed-przeksztalceniem",
        ),
        pytest.param(
            date(2027, 1, 20),
            _wynik(przeksztalcono=date(2027, 1, 20)),
            (True, "PRZEKSZTALCONA", False, False),
            id="12-07-przeksztalcona",
        ),
        pytest.param(
            date(2026, 11, 23),
            _kontrola(zakonczono=date(2026, 11, 20), koniec=ZAWIADOMIENIE),
            (True, "BRAK", True, False),
            id="12-08-zawiadomienie",
        ),
    ],
)
def test_przyklady_prawa_do_korekty_kas(
    dzien: date, kontrola: KontrolaKas, oczekiwane: tuple[bool, str, bool, bool]
) -> None:
    assert _licz(dzien, kontrola) == oczekiwane


# Przykład 12-22 (korekta 20.01.2027 w dniu przekształcenia): korekta jest już w postępowaniu, nie w kontroli.
# Art. 83 ust. 3 KAS: przekształcenie następuje z dniem doręczenia postanowienia; art. 83 ust. 1c: ustalenia nie są cofane.
def test_przekształcenie_z_dniem_korekty_wyklucza_korekte_w_kontroli() -> None:
    kontrola = _kontrola(
        zakonczono=date(2026, 12, 1), koniec=WYNIK, nieprawidlowosci=True, przeksztalcono=date(2027, 1, 20),
    )
    assert _licz(date(2027, 1, 20), kontrola) == (False, "PRZEKSZTALCONA", True, False)


# Korekta 10.12.2026, w 14 dniach od wyniku i przed przekształceniem, zostaje w kontroli: wolno ja złożyć, bez cofnięcia ustaleń.
def test_korekta_przed_przeksztalceniem_zostaje_w_kontroli() -> None:
    kontrola = _kontrola(
        zakonczono=date(2026, 12, 1), koniec=WYNIK, nieprawidlowosci=True, przeksztalcono=date(2027, 1, 20),
    )
    assert _licz(date(2026, 12, 10), kontrola) == (True, "BRAK", True, True)


def test_przyklad_12_02_termin_wypada_w_poniedzialek() -> None:
    # Upoważnienie 31.10.2026 daje 14 dni na 14.11.2026, czyli sobotę; termin przechodzi na 16.11.2026.
    obliczenie = policz(
        PRAWO_DO_KOREKTY_KAS,
        DaneKorektyKas(dzien=date(2026, 11, 16), kontrola=_kontrola(doreczono=date(2026, 10, 31))),
        cechy=JDG,
        na_dzien=date(2026, 11, 16),
        przepisy=PRZEPISY,
    )
    termin = obliczenie.termin("termin_kontroli")
    assert termin is not None
    assert termin.dzien == date(2026, 11, 16)


def test_przyklad_12_09_wynik_bez_odpowiedzi_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(date(2026, 12, 1), _wynik(None))
    assert blad.value.kod == "ordynacja.brak_wyniku_kas"
    assert blad.value.pole == "nieprawidlowosci"


def test_przyklad_12_10_korekta_przed_21_10_2026_odmawia_brakiem_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(date(2026, 10, 20), _kontrola())
    assert blad.value.kod == "przepisy.brak_reguly"


def test_przyklad_12_03_nie_cofa_ustalen_cytuje_art_83_ust_1c() -> None:
    # Art. 83 ust. 1c: po wyniku z nieprawidłowościami korekta nie cofa ustaleń, w terminie i po terminie.
    for dzien in (date(2026, 12, 15), date(2026, 12, 16)):
        obliczenie = policz(
            PRAWO_DO_KOREKTY_KAS,
            DaneKorektyKas(dzien=dzien, kontrola=_wynik()),
            cechy=JDG,
            na_dzien=dzien,
            przepisy=PRZEPISY,
        )
        assert KAS_83_1C in obliczenie.ustalenie("nie_cofa_ustalen").przepisy


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "kontrola_kas.sqlite")
    yield polaczenie
    polaczenie.close()


def _kontekst(conn: sqlite3.Connection) -> Kontekst:
    # Dzisiaj jest po wszystkich datach przykładów, więc wpisy nie wypadają z przyszłości.
    zegar = Zegar(datetime(2027, 1, 25, 12, 0, tzinfo=WARSZAWA))
    return replace(kontekst_testowy(conn), zegar=zegar, przepisy=PRZEPISY)


def _zapisz(k: Kontekst, podatek: PodatekPostepowania = PIT, doreczono: date = date(2026, 11, 2)) -> int:
    wynik = usluga.zapisz(
        k,
        ZapiszKontroleKas(
            podatek=podatek,
            od_miesiaca="2026-10",
            do_miesiaca="2026-10",
            organ="Urząd testowy",
            doreczono_upowaznienie=doreczono,
        ),
    )
    return wynik.id


def _zakoncz_wynik(k: Kontekst, kontrola_id: int) -> None:
    usluga.zakoncz(
        k,
        ZakonczKontroleKas(
            kontrola_id=kontrola_id,
            zakonczono=date(2026, 12, 1),
            koniec=WYNIK,
            nieprawidlowosci=True,
        ),
    )


def test_przyklad_12_20_sprawdz_korekte_przechodzi_do_terminu_i_odmawia_po_nim(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    _zapisz(k)
    sprawdz_korekte(k, PIT, OKRES, date(2026, 11, 16), ())
    with pytest.raises(Odmowa) as blad:
        sprawdz_korekte(k, PIT, OKRES, date(2026, 11, 17), ())
    assert blad.value.kod == "ordynacja.korekta_kas_po_terminie"
    assert blad.value.pole == "dzien"


def test_przyklad_12_21_przeksztalcona_bez_wpisu_postepowania_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    kontrola_id = _zapisz(k)
    _zakoncz_wynik(k, kontrola_id)
    usluga.uzupelnij(
        k,
        UzupelnijKontroleKas(kontrola_id=kontrola_id, uwzgledniono=None, przeksztalcono=date(2027, 1, 20)),
    )
    with pytest.raises(Odmowa) as blad:
        sprawdz_korekte(k, PIT, OKRES, date(2027, 1, 20), ())
    assert blad.value.kod == "ordynacja.kontrola_kas_bez_postepowania"
    assert blad.value.pole == "okres"


def test_przyklad_12_21_z_wpisem_postepowania_zawiesza_korekte(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    kontrola_id = _zapisz(k)
    _zakoncz_wynik(k, kontrola_id)
    usluga.uzupelnij(
        k,
        UzupelnijKontroleKas(kontrola_id=kontrola_id, uwzgledniono=None, przeksztalcono=date(2027, 1, 20)),
    )
    usluga_postepowania.dodaj(
        k,
        DodajPostepowanie(
            rodzaj=RodzajPostepowania.POSTEPOWANIE,
            organ="Urząd testowy",
            podatek=PIT,
            od_miesiaca=OKRES,
            do_miesiaca=OKRES,
            wszczeto=date(2027, 1, 20),
        ),
    )
    # Korekta odmówiona przez art. 81b, bo postępowanie trwa, zanim kontrola celno-skarbowa dojdzie do głosu.
    with pytest.raises(Odmowa) as blad:
        sprawdz_korekte(k, PIT, OKRES, date(2027, 1, 20), ())
    assert blad.value.kod == "ordynacja.korekta_zawieszona"


def test_przyklad_12_22_kontrola_innego_podatku_nie_blokuje_korekty(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    _zapisz(k, podatek=PodatekPostepowania.VAT)
    sprawdz_korekte(k, PodatekPostepowania.CIT, OKRES, date(2026, 11, 17), ())


def test_przyklad_12_23_upowaznienie_z_przyszlosci_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz(
            k,
            ZapiszKontroleKas(
                podatek=PIT,
                od_miesiaca="2027-01",
                do_miesiaca="2027-01",
                organ="Urząd testowy",
                doreczono_upowaznienie=date(2027, 1, 26),
            ),
        )
    assert blad.value.kod == "ordynacja.kontrola_kas_dzien"
    assert blad.value.pole == "doreczono_upowaznienie"


def test_przyklad_12_23_koniec_okresu_przed_poczatkiem_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz(
            k,
            ZapiszKontroleKas(
                podatek=PIT,
                od_miesiaca="2026-11",
                do_miesiaca="2026-10",
                organ="Urząd testowy",
                doreczono_upowaznienie=date(2026, 11, 2),
            ),
        )
    assert blad.value.kod == "ordynacja.kontrola_kas_okres"
    assert blad.value.pole == "do_miesiaca"


def test_miesiac_w_zlym_formacie_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz(
            k,
            ZapiszKontroleKas(
                podatek=PIT,
                od_miesiaca="2026/10",
                do_miesiaca="2026-10",
                organ="Urząd testowy",
                doreczono_upowaznienie=date(2026, 11, 2),
            ),
        )
    assert blad.value.kod == "ordynacja.kontrola_kas_miesiac"
    assert blad.value.pole == "od_miesiaca"


def test_zapis_pokazuje_ostatni_dzien_korekty(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    wynik = usluga.zapisz(
        k,
        ZapiszKontroleKas(
            podatek=PIT,
            od_miesiaca="2026-10",
            do_miesiaca="2026-10",
            organ="Urząd testowy",
            doreczono_upowaznienie=date(2026, 10, 31),
        ),
    )
    assert "Korektę złóż najpóźniej 16.11.2026." in wynik.zdanie


def test_zawiadomienie_pokazuje_ze_korekta_nie_cofa_ustalen(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    kontrola_id = _zapisz(k)
    wynik = usluga.zakoncz(
        k,
        ZakonczKontroleKas(
            kontrola_id=kontrola_id,
            zakonczono=date(2026, 11, 20),
            koniec=ZAWIADOMIENIE,
            nieprawidlowosci=None,
        ),
    )
    assert "Korekta nie może cofać ustaleń tej kontroli." in wynik.zdanie


def test_zakonczenie_dwa_razy_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    kontrola_id = _zapisz(k)
    _zakoncz_wynik(k, kontrola_id)
    with pytest.raises(Odmowa) as blad:
        _zakoncz_wynik(k, kontrola_id)
    assert blad.value.kod == "ordynacja.kontrola_kas_zakonczona"


def test_wynik_bez_nieprawidlowosci_odmawia_brakiem_odpowiedzi(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    kontrola_id = _zapisz(k)
    with pytest.raises(Odmowa) as blad:
        usluga.zakoncz(
            k,
            ZakonczKontroleKas(
                kontrola_id=kontrola_id,
                zakonczono=date(2026, 12, 1),
                koniec=WYNIK,
                nieprawidlowosci=None,
            ),
        )
    assert blad.value.kod == "ordynacja.brak_wyniku_kas"


def test_zawiadomienie_z_nieprawidlowosciami_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    kontrola_id = _zapisz(k)
    with pytest.raises(Odmowa) as blad:
        usluga.zakoncz(
            k,
            ZakonczKontroleKas(
                kontrola_id=kontrola_id,
                zakonczono=date(2026, 11, 20),
                koniec=ZAWIADOMIENIE,
                nieprawidlowosci=True,
            ),
        )
    assert blad.value.kod == "ordynacja.kontrola_kas_nieprawidlowosci"


def test_nieznana_kontrola_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    with pytest.raises(Odmowa) as blad:
        _zakoncz_wynik(k, 999)
    assert blad.value.kod == "ordynacja.kontrola_kas_nieznana"


def test_zakonczenie_przed_doreczeniem_upowaznienia_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    kontrola_id = _zapisz(k)
    with pytest.raises(Odmowa) as blad:
        usluga.zakoncz(
            k,
            ZakonczKontroleKas(
                kontrola_id=kontrola_id,
                zakonczono=date(2026, 11, 1),
                koniec=ZAWIADOMIENIE,
                nieprawidlowosci=None,
            ),
        )
    assert blad.value.kod == "ordynacja.kontrola_kas_kolejnosc"
    assert blad.value.pole == "zakonczono"


def test_uzupelnienie_trwajacej_kontroli_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    kontrola_id = _zapisz(k)
    with pytest.raises(Odmowa) as blad:
        usluga.uzupelnij(
            k,
            UzupelnijKontroleKas(kontrola_id=kontrola_id, uwzgledniono=date(2026, 12, 18), przeksztalcono=None),
        )
    assert blad.value.kod == "ordynacja.kontrola_kas_trwa"


def test_uzupelnienie_zawiadomienia_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    kontrola_id = _zapisz(k)
    usluga.zakoncz(
        k,
        ZakonczKontroleKas(
            kontrola_id=kontrola_id,
            zakonczono=date(2026, 11, 20),
            koniec=ZAWIADOMIENIE,
            nieprawidlowosci=None,
        ),
    )
    with pytest.raises(Odmowa) as blad:
        usluga.uzupelnij(
            k,
            UzupelnijKontroleKas(kontrola_id=kontrola_id, uwzgledniono=date(2026, 11, 25), przeksztalcono=None),
        )
    assert blad.value.kod == "ordynacja.kontrola_kas_uzupelnienie"


def test_lista_pokazuje_ostatni_dzien_korekty_i_wycofanie_go_usuwa(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    kontrola_id = _zapisz(k)
    wiersze = usluga.lista(k, PokazKontroleKas()).wiersze
    assert len(wiersze) == 1
    assert wiersze[0].korekta_do == date(2026, 11, 16)
    usluga.wycofaj(k, WycofajKontroleKas(kontrola_id=kontrola_id, powod="Błędny wpis"))
    assert usluga.lista(k, PokazKontroleKas()).wiersze == ()
