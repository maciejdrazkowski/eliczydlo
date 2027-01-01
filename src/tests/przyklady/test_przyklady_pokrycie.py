"""Pokrycie i wrażliwość przykładów (kontrakt FE, pkt 4 i 5)."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from eliczydlo.przepisy import zbior
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa, Wartosc
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie, Ustalenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor
from przyklady.format import (
    KATALOG_WZORCOW,
    FaktPrzykladu,
    KrokRachunku,
    Oczekiwane,
    PodstawaPrzykladu,
    Przyklad,
    wczytaj_modul,
    wczytaj_opis,
)
from przyklady.kontrola import _porownanie, braki_pokrycia, braki_wrazliwosci
from tests.przyklady.reguly_testowe import ZUS_PODSTAWA

_OD = date(2020, 1, 1)
_CECHY = {"forma": "JDG", "ksiega": "KPIR", "opodatkowanie": "SKALA", "vat": "CZYNNY"}


@dataclass(frozen=True, slots=True)
class _Dane:
    podstawa: Decimal


def _podatek_od_stawki(r: Rachunek, d: _Dane) -> Obliczenie:
    podstawa = r.dana("podstawa", "Podstawa", d.podstawa, Jednostka.ZL)
    stawka = r.przepis("prob.stawka")
    return r.wynik(r.iloczyn("podatek", "Podatek", podstawa, stawka))


def _wybor() -> Wybor[_Dane]:
    okno = Okno(od=_OD, do=None)
    return Wybor(
        klucz="prob.podatek",
        od=_OD,
        wiersze=(Wiersz(gdy=Gdy(), regula=_podatek_od_stawki, okno=okno),),
    )


class _Przepisy:
    """Odczyt stawki próbnej, którą test ustawia. Wystarcza tylko `wartosc`, bo reguła czyta samo to."""

    stan_prawny = date(2027, 1, 1)

    def __init__(self, stawka: Decimal) -> None:
        self._stawka = stawka

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        return Wartosc(
            klucz=klucz,
            nazwa="Stawka próbna",
            wartosc=self._stawka,
            jednostka=Jednostka.ULAMEK,
            okno=Okno(od=_OD, do=None),
            podstawy=(Podstawa(eli="DU/2020/1", jednostka="art. 1"),),
        )


def _przyklad(nr: str, podstawa: Decimal, podatek: Decimal) -> Przyklad:
    """Przykład z ręcznie policzonym wynikiem: podatek to podstawa razy stawka 0."""
    podstawa_przykladu = PodstawaPrzykladu(eli="DU/2020/1", jednostka="art. 1", cytat="", tekst=None)
    return Przyklad(
        id=f"prob/podatek/{nr}",
        opis="Podatek od podstawy przy stawce próbnej zero.",
        na_dzien=date(2027, 3, 31),
        cechy=_CECHY,
        dane={"podstawa": podstawa},
        brak=(),
        dni_wolne=(),
        fakty=(
            FaktPrzykladu(
                id="stawka",
                klucz="prob.stawka",
                wartosc=Decimal(0),
                dzien=None,
                czesc=None,
                podstawy=(1,),
            ),
        ),
        podstawy=(podstawa_przykladu,),
        pominiete=(),
        rachunek=(
            KrokRachunku(
                krok="podatek",
                dzialanie="iloczyn",
                z=("dane.podstawa", "fakt.stawka"),
                wynik=podatek,
                podstawy=(1,),
            ),
        ),
        oczekiwane=Oczekiwane(kwoty=(("podatek", podatek),), ustalenia=(), odmowa=None),
        autor=None,
        sprawdzenie=None,
        uzgodnienie=None,
    )


def test_stawka_zero_bez_przykladu_zaleznego_jest_zgloszona() -> None:
    # Jedyny przykład czyta stawkę, ale przy podstawie zero podatek nie zależy od niej.
    przyklady = (_przyklad("001", Decimal(0), Decimal(0)),)
    braki = braki_wrazliwosci(_wybor(), przyklady, _Przepisy(Decimal(0)))
    assert braki == (
        "prob.podatek: prob.stawka: żaden przykład nie wywraca się przy zmianie w górę i w dół",
    )


def test_stawka_zero_z_przykladem_zmieniajacym_wynik_przy_0_01_nie_jest_zgloszona() -> None:
    # Przy podstawie 1000 zł zmiana stawki o 0,01 zmienia podatek z 0,00 zł na 10,00 zł albo -10,00 zł.
    przyklady = (
        _przyklad("001", Decimal(0), Decimal(0)),
        _przyklad("002", Decimal(1000), Decimal(0)),
    )
    assert braki_wrazliwosci(_wybor(), przyklady, _Przepisy(Decimal(0))) == ()


def test_usuniecie_002_zgłasza_brak_pokrycia_odmowy_zus_podstawa_ponizej_minimum(
    tmp_path: Path,
) -> None:
    # Przykłady ZUS bez 002 zostawiają kod odmowy bez przykładu, więc pokrycie musi go zgłosić.
    katalog = tmp_path / "zus" / "podstawa_preferencyjna"
    katalog.mkdir(parents=True)
    zrodlo = KATALOG_WZORCOW / "zus" / "podstawa_preferencyjna"
    shutil.copy(zrodlo / "opis.toml", katalog / "opis.toml")
    for plik in sorted(zrodlo.glob("*.toml")):
        if plik.stem not in ("opis", "002"):
            shutil.copy(plik, katalog / plik.name)
    przyklady = wczytaj_modul("zus", (tmp_path,))
    opis = wczytaj_opis("zus", "podstawa_preferencyjna", (tmp_path,))
    braki = braki_pokrycia(ZUS_PODSTAWA, opis, przyklady, zbior.wczytaj())
    assert any(
        brak.endswith("odmową zus.podstawa_ponizej_minimum") for brak in braki
    ), braki


def _kwota(klucz: str, wartosc: str, jednostka: Jednostka) -> Kwota:
    return Kwota(
        klucz=klucz,
        nazwa=klucz,
        wartosc=Decimal(wartosc),
        jednostka=jednostka,
        wzor="",
        skladniki=(),
        przepisy=(),
        zaokraglenie=None,
    )


def test_ustalenie_z_latami_i_kwota_nie_jest_porownaniem() -> None:
    # Lata i złote to informacja o sumowaniu, a nie porównanie, więc nie dają luki "poniżej, równa, powyżej".
    lata = _kwota("lata", "5", Jednostka.LATA)
    wczesniej = _kwota("wczesniej", "30000", Jednostka.ZL)
    ustalenie = Ustalenie("sumowanie", "Lata", "rok pożyczki i 5 lat przed nim", "", (), (lata, wczesniej))
    assert _porownanie(ustalenie) is None


def test_ustalenie_z_dwiema_kwotami_tej_samej_jednostki_jest_porownaniem() -> None:
    # Dwie kwoty w złotych to porównanie, które kontrola liczy jak dotąd.
    razem = _kwota("razem", "36120", Jednostka.ZL)
    prog = _kwota("prog", "36120", Jednostka.ZL)
    ustalenie = Ustalenie("zwolnienie", "Zwolnienie", True, "", (), (razem, prog))
    assert _porownanie(ustalenie) == ("rowna", Decimal(0), Decimal(1))


def test_wrazliwosc_na_wzorcach_zus_pokrywa_ulge_na_start() -> None:
    # Ulgę na start pokrywa przykład 003, który wywraca się przy zmianie jej okresu, więc braku nie ma.
    przyklady = wczytaj_modul("zus", (KATALOG_WZORCOW,))
    assert braki_wrazliwosci(ZUS_PODSTAWA, przyklady, zbior.wczytaj()) == ()

