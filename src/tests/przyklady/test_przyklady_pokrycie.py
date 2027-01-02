"""Pokrycie i wrażliwość przykładów."""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from eliczydlo.przepisy import zbior
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa, Tabela, Wartosc, WierszTabeli
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie, Ustalenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor
from przyklady.format import (
    KATALOG_WZORCOW,
    FaktPrzykladu,
    KrokRachunku,
    Oczekiwane,
    OdmowaPrzykladu,
    PodstawaPrzykladu,
    Przyklad,
    WartoscDanej,
    wczytaj_modul,
    wczytaj_opis,
)
from przyklady.kontrola import _porownanie, _rowne_poza_datami, braki_pokrycia, braki_wrazliwosci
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

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        # Stawka próbna nie jest tabelą, więc zły klucz to KeyError jak w `Przepisy`.
        raise KeyError(klucz)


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
        okresy=(),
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


_TABELA = "prob.tabela"
_KLUCZ_WYBORU = "prob.wybor"
_ODMOWA_SPOZA = OdmowaPrzykladu(kod="prob.kod_nieznany", pole="kod", z=(), podstawy=())


@dataclass(frozen=True, slots=True)
class _DaneKodu:
    tabela: str
    kod: str


def _kod_w_tabeli(r: Rachunek, d: _DaneKodu) -> Obliczenie:
    # Tabela bez kolumn: reguła szuka kodu w wierszach i odrzuca kod spoza nich.
    if d.kod not in {wiersz.kod for wiersz in r.tabela(d.tabela).wiersze}:
        raise Odmowa(
            kod="prob.kod_nieznany", komunikat="Nie ma takiego kodu.", co_dalej="Wybierz kod z listy.", pole="kod"
        )
    r.ustal("kod", "Kod", d.kod, "Kod jest w tabeli.", ())
    return r.wynik()


def _wybor_kodu() -> Wybor[_DaneKodu]:
    return Wybor(
        klucz=_KLUCZ_WYBORU,
        od=_OD,
        wiersze=(Wiersz(gdy=Gdy(), regula=_kod_w_tabeli, okno=Okno(od=_OD, do=None)),),
    )


class _PrzepisyTabele:
    """Odczyt tabel, którego wiersze podaje test. Reguła czyta tylko wiersze, więc reszta nie jest potrzebna."""

    stan_prawny = date(2027, 1, 1)

    def __init__(self, wiersze: tuple[WierszTabeli, ...]) -> None:
        self._wiersze = wiersze

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        return Tabela(
            klucz=klucz,
            nazwa="Kody próbne",
            jednostka_progu=None,
            wiersze=self._wiersze,
            okno=Okno(od=_OD, do=None),
            podstawy=(Podstawa(eli="DU/2020/1", jednostka="art. 1"),),
        )


def _wiersz_kodu(kod: str, wartosci: tuple[Wartosc, ...] = ()) -> WierszTabeli:
    return WierszTabeli(kod=kod, nazwa=f"Kod {kod}", ponad=None, do=None, do_wlacznie=False, wartosci=wartosci)


def _przyklad_kodu(nr: str, kod: str, *, w_tabeli: bool, tabela: str = _TABELA) -> Przyklad:
    """Przykład z kodem: w tabeli przechodzi z wynikiem, spoza tabeli kończy się odmową o nieznanym kodzie."""
    if w_tabeli:
        oczekiwane = Oczekiwane(kwoty=(), ustalenia=(), odmowa=None)
        fakty = (FaktPrzykladu(id="kod", klucz=tabela, wartosc=kod, dzien=None, czesc=None, podstawy=()),)
    else:
        oczekiwane = Oczekiwane(kwoty=(), ustalenia=(), odmowa=_ODMOWA_SPOZA)
        fakty = ()
    return Przyklad(
        id=f"prob/kod/{nr}",
        opis="Kod w tabeli albo spoza niej.",
        na_dzien=date(2027, 3, 31),
        cechy=_CECHY,
        dane={"tabela": tabela, "kod": kod},
        brak=(),
        dni_wolne=(),
        fakty=fakty,
        okresy=(),
        podstawy=(),
        pominiete=(),
        rachunek=(),
        oczekiwane=oczekiwane,
        autor=None,
        sprawdzenie=None,
        uzgodnienie=None,
    )


def test_tabela_bez_kolumn_z_kodem_w_tabeli_i_spoza_niej_nie_jest_zgloszona() -> None:
    # Tabela bez kolumn nie ma wartości do przesunięcia, więc wystarcza przykład z kodem w tabeli i z kodem spoza niej.
    przyklady = (_przyklad_kodu("001", "A", w_tabeli=True), _przyklad_kodu("002", "B", w_tabeli=False))
    assert braki_wrazliwosci(_wybor_kodu(), przyklady, _PrzepisyTabele((_wiersz_kodu("A"),))) == ()


def test_tabela_bez_kolumn_bez_przykladu_spoza_tabeli_jest_zgloszona() -> None:
    # Sam przykład z kodem w tabeli nie pokrywa odmowy o kodzie spoza tabeli, więc brak ma być zgłoszony.
    przyklady = (_przyklad_kodu("001", "A", w_tabeli=True),)
    braki = braki_wrazliwosci(_wybor_kodu(), przyklady, _PrzepisyTabele((_wiersz_kodu("A"),)))
    assert braki == (f"{_KLUCZ_WYBORU}: {_TABELA}: brak przykładu z kodem, którego nie ma w tabeli",)


def test_tabela_z_wyliczenia_bez_przykladu_spoza_tabeli_nie_jest_zgloszona() -> None:
    # Kod tabeli `vat.wylaczenia_zwolnienia` bierze się z wyliczenia, więc reguła nie ma odmowy spoza tabeli.
    tabela = "vat.wylaczenia_zwolnienia"
    przyklady = (_przyklad_kodu("001", "ZAL_12", w_tabeli=True, tabela=tabela),)
    assert braki_wrazliwosci(_wybor_kodu(), przyklady, _PrzepisyTabele((_wiersz_kodu("ZAL_12"),))) == ()


def test_tabela_z_kolumnami_dalej_jest_sprawdzana_przesunieciem() -> None:
    # Tabela z kolumnami ma wartości do przesunięcia, więc brak wrażliwości w przesunięciu zostaje zgłoszony.
    wartosc = Wartosc(
        klucz=f"{_TABELA}/A/stawka",
        nazwa="Stawka",
        wartosc=Decimal(1),
        jednostka=Jednostka.ZL,
        okno=Okno(od=_OD, do=None),
        podstawy=(Podstawa(eli="DU/2020/1", jednostka="art. 1"),),
    )
    przyklady = (_przyklad_kodu("001", "A", w_tabeli=True),)
    braki = braki_wrazliwosci(_wybor_kodu(), przyklady, _PrzepisyTabele((_wiersz_kodu("A", (wartosc,)),)))
    assert f"{_KLUCZ_WYBORU}: {_TABELA}: żaden przykład nie wywraca się przy zmianie w górę i w dół" in braki
    assert not any("brak przykładu z kodem" in brak for brak in braki)


def _przyklad_z_danymi(nr: str, dane: Mapping[str, WartoscDanej]) -> Przyklad:
    """Przykład tylko z danymi, bo para różniąca się datami porównuje wyłącznie dane i cechy."""
    return Przyklad(
        id=f"prob/para/{nr}",
        opis="Dane do porównania pary.",
        na_dzien=date(2027, 1, 31),
        cechy=_CECHY,
        dane=dane,
        brak=(),
        dni_wolne=(),
        fakty=(),
        okresy=(),
        podstawy=(),
        pominiete=(),
        rachunek=(),
        oczekiwane=Oczekiwane(kwoty=(), ustalenia=(), odmowa=None),
        autor=None,
        sprawdzenie=None,
        uzgodnienie=None,
    )


def test_para_rozni_sie_tylko_datami_w_slowniku_jest_para() -> None:
    # Pole `miesiac` to słownik z datami, jak w zaliczce uproszczonej 016 i 017: różnica tylko w datach nie rozbija pary.
    przed = _przyklad_z_danymi("016", {"kwota": "500", "miesiac": {"od": date(2026, 12, 1), "do": date(2026, 12, 31)}})
    po = _przyklad_z_danymi("017", {"kwota": "500", "miesiac": {"od": date(2027, 1, 1), "do": date(2027, 1, 31)}})
    assert _rowne_poza_datami(przed, po)


def test_para_rozni_sie_tylko_datami_w_liscie_tabel_jest_para() -> None:
    # Odcinki odsetek to lista tabel z okresem, a okres ma daty, jak w `ordynacja/odsetki_handlowe`.
    przed = _przyklad_z_danymi(
        "001", {"odcinki": ({"okres": {"od": date(2026, 6, 30), "do": date(2026, 6, 30)}, "kwota": "36500"},)}
    )
    po = _przyklad_z_danymi(
        "002", {"odcinki": ({"okres": {"od": date(2026, 7, 1), "do": date(2026, 7, 1)}, "kwota": "36500"},)}
    )
    assert _rowne_poza_datami(przed, po)


def test_para_rozni_sie_kwota_w_liscie_tabel_nie_jest_para() -> None:
    przed = _przyklad_z_danymi(
        "001", {"odcinki": ({"okres": {"od": date(2026, 6, 30), "do": date(2026, 6, 30)}, "kwota": "36500"},)}
    )
    po = _przyklad_z_danymi(
        "002", {"odcinki": ({"okres": {"od": date(2026, 7, 1), "do": date(2026, 7, 1)}, "kwota": "10000"},)}
    )
    assert not _rowne_poza_datami(przed, po)


def test_para_rozni_sie_liczba_odcinkow_nie_jest_para() -> None:
    jeden = {"okres": {"od": date(2026, 6, 30), "do": date(2026, 6, 30)}, "kwota": "36500"}
    drugi = {"okres": {"od": date(2026, 7, 1), "do": date(2026, 7, 1)}, "kwota": "36500"}
    przed = _przyklad_z_danymi("001", {"odcinki": (jeden,)})
    po = _przyklad_z_danymi("002", {"odcinki": (jeden, drugi)})
    assert not _rowne_poza_datami(przed, po)


def test_para_rozni_sie_inna_wartoscia_niz_data_nie_jest_para() -> None:
    przed = _przyklad_z_danymi("001", {"kwota": "500", "miesiac": {"od": date(2026, 12, 1)}})
    po = _przyklad_z_danymi("002", {"kwota": "600", "miesiac": {"od": date(2027, 1, 1)}})
    assert not _rowne_poza_datami(przed, po)

