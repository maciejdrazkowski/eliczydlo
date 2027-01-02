"""Zaskarżenie uchwały i księga protokołów: termin na pozew z art. 251 KSH, wpis do księgi i podgląd wpisu.

Wartości oczekiwane są przepisane z tekstu art. 251 KSH (DU/2000/1037 t.j. 2024 poz. 18), a nie liczone
funkcjami testowanymi. Zegar testowy to 1.07.2026 w Warszawie, uchwała jest z 25.06.2026.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_uchwaly, usluga_zaskarzenie
from eliczydlo.moduly.rdzen.dane_uchwaly import (
    CofnijUchwale,
    FormaProtokolu,
    PokazUchwaly,
    RodzajUchwaly,
    TrybUchwaly,
    Uchwala,
    ZapiszUchwale,
)
from eliczydlo.moduly.rdzen.dane_zaskarzenie import DaneZaskarzenia, PodgladKsiegi, SprawdzZaskarzenie, WpiszDoKsiegi
from eliczydlo.moduly.rdzen.reguly_zaskarzenie import W_ZASKARZENIE
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

_DZIEN = date(2026, 6, 25)
_CECHY_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.ZWOLNIONY,
)
_CECHY_JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.ZWOLNIONY,
)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "zaskarzenie.sqlite")
    firma = Firma(
        id="firma-zaskarzenie",
        nazwa="Przykładowa spółka",
        okresy=(OkresCech(okno=Okno(od=date(2023, 1, 1), do=None), cechy=_CECHY_ZOO),),
    )
    zegar = Zegar(staly=datetime(2026, 7, 1, 12, 0, tzinfo=WARSZAWA))
    yield replace(kontekst_testowy(conn), przepisy=wczytaj(), firma=firma, zegar=zegar)
    conn.close()


def _uchwala(k: Kontekst) -> Uchwala:
    # Zwykła uchwała z przewagą głosów, żeby zapis przeszedł i dał uchwałę do zaskarżenia albo wpisu.
    return usluga_uchwaly.zapisz_uchwale(
        k,
        ZapiszUchwale(
            dzien=_DZIEN,
            rodzaj=RodzajUchwaly.INNA,
            tryb=TrybUchwaly.ZGROMADZENIE,
            forma=FormaProtokolu.ZWYKLA,
            tresc="Uchwała testowa.",
            bilans=None,
            kwota=None,
            glosy_za=51,
            glosy_przeciw=49,
            glosy_wstrzymane=0,
            glosy_wylaczone=0,
            wszyscy_zgodzili=None,
            wszyscy_glosowali=None,
            zmienia_umowe=None,
            zwieksza_swiadczenia=False,
            zgoda_dotyczonych=None,
            strata_art_233=False,
            umowa_licznik=None,
            umowa_mianownik=None,
        ),
    )


def _regula(wiadomosc: date, cechy: Cechy = _CECHY_ZOO) -> Obliczenie:
    dane = DaneZaskarzenia(uchwala=_DZIEN, wiadomosc=wiadomosc)
    return policz(W_ZASKARZENIE, dane, cechy=cechy, na_dzien=_DZIEN, przepisy=wczytaj())


def _ostatni_dzien(wynik: Obliczenie) -> date:
    wartosc = wynik.ustalenie("ostatni_dzien").wartosc
    assert isinstance(wartosc, date)
    return wartosc


# Reguła na danych wpisanych wprost. Termin miesiąca liczy się od wiadomości, sześciu miesięcy od uchwały.


@pytest.mark.parametrize(
    ("wiadomosc", "oczekiwany"),
    [
        # Wiadomość 1.07.2026: miesiąc od niej to 1.08.2026, wcześniej niż 25.12.2026.
        (date(2026, 7, 1), date(2026, 8, 1)),
        # Wiadomość w dniu uchwały jest dopuszczona, a termin miesiąca to 25.07.2026.
        (_DZIEN, date(2026, 7, 25)),
        # Wiadomość 1.12.2026: miesiąc dałby 1.01.2027, więc wygrywa sześć miesięcy od uchwały, 25.12.2026.
        (date(2026, 12, 1), date(2026, 12, 25)),
    ],
)
def test_ostatni_dzien_na_pozew_jest_wczesniejszym_z_dwoch_terminow(wiadomosc: date, oczekiwany: date) -> None:
    assert _ostatni_dzien(_regula(wiadomosc)) == oczekiwany


def test_wiadomosc_sprzed_uchwaly_jest_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _regula(date(2026, 6, 24))
    assert blad.value.kod == "rdzen.wiadomosc_przed_uchwala"
    assert blad.value.pole == "wiadomosc"


def test_jdg_nie_ma_terminu_zaskarzenia_uchwaly() -> None:
    with pytest.raises(Odmowa) as blad:
        _regula(date(2026, 7, 1), cechy=_CECHY_JDG)
    assert blad.value.kod == "rdzen.tylko_spolka_zoo"


# Usługa z bazą: termin z czynnej uchwały, podgląd i wpis do księgi.


def test_zaskarzenie_podaje_zdanie_z_ostatnim_dniem(k: Kontekst) -> None:
    uchwala = _uchwala(k)
    wynik = usluga_zaskarzenie.zaskarzenie(k, SprawdzZaskarzenie(uchwala.id, date(2026, 7, 1)))
    assert wynik.zdanie == "Ostatni dzień na pozew: 01.08.2026."


def test_zaskarzenie_cofnietej_uchwaly_jest_odmowa(k: Kontekst) -> None:
    uchwala = _uchwala(k)
    usluga_uchwaly.cofnij_uchwale(k, CofnijUchwale(uchwala.id, "Pomyłka w dniu."))
    with pytest.raises(Odmowa) as blad:
        usluga_zaskarzenie.zaskarzenie(k, SprawdzZaskarzenie(uchwala.id, date(2026, 7, 1)))
    assert blad.value.kod == "rdzen.uchwaly_nie_ma"


def test_wpis_do_ksiegi_zostawia_id_i_obliczenie_i_pokazuje_dzien_na_liscie(k: Kontekst) -> None:
    # Wpis nie zmienia id uchwały ani jej obliczenia, a lista pokazuje dzień wpisu.
    uchwala = _uchwala(k)
    wpisana = usluga_zaskarzenie.wpisz_do_ksiegi(k, WpiszDoKsiegi(uchwala.id, date(2026, 7, 2)))
    assert wpisana.id == uchwala.id
    assert wpisana.obliczenie == uchwala.obliczenie
    assert wpisana.wpisano_do_ksiegi == date(2026, 7, 2)
    lista = usluga_uchwaly.lista_uchwal(k, PokazUchwaly(rok=2026))
    assert lista.wiersze[0].wpisano_do_ksiegi == date(2026, 7, 2)


def test_podglad_wpisu_pokazuje_rodzaj_i_dzien_i_nic_nie_zapisuje(k: Kontekst) -> None:
    uchwala = _uchwala(k)
    podglad = usluga_zaskarzenie.podglad_wpisz_do_ksiegi(k, WpiszDoKsiegi(uchwala.id, date(2026, 7, 2)))
    assert podglad == PodgladKsiegi(rodzaj=RodzajUchwaly.INNA, dzien=date(2026, 7, 2))
    assert usluga_uchwaly.uchwala(k, uchwala.id).wpisano_do_ksiegi is None


def test_wpis_przed_podjeciem_uchwaly_jest_odmowa(k: Kontekst) -> None:
    uchwala = _uchwala(k)
    with pytest.raises(Odmowa) as blad:
        usluga_zaskarzenie.wpisz_do_ksiegi(k, WpiszDoKsiegi(uchwala.id, date(2026, 6, 24)))
    assert blad.value.kod == "rdzen.ksiega_przed_uchwala"
    assert usluga_uchwaly.uchwala(k, uchwala.id).wpisano_do_ksiegi is None


def test_drugi_wpis_do_ksiegi_jest_odmowa(k: Kontekst) -> None:
    uchwala = _uchwala(k)
    usluga_zaskarzenie.wpisz_do_ksiegi(k, WpiszDoKsiegi(uchwala.id, date(2026, 7, 2)))
    with pytest.raises(Odmowa) as blad:
        usluga_zaskarzenie.wpisz_do_ksiegi(k, WpiszDoKsiegi(uchwala.id, date(2026, 7, 3)))
    assert blad.value.kod == "rdzen.uchwala_juz_w_ksiedze"
    assert usluga_uchwaly.uchwala(k, uchwala.id).wpisano_do_ksiegi == date(2026, 7, 2)


def test_wpis_nieistniejacej_uchwaly_jest_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_zaskarzenie.wpisz_do_ksiegi(k, WpiszDoKsiegi(999, date(2026, 7, 2)))
    assert blad.value.kod == "rdzen.uchwaly_nie_ma"
