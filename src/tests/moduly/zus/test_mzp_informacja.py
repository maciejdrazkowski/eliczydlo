"""Informacja o Małym ZUS Plus, rezygnacja, termin informacji i kwota ręczna: przykłady T-05 do T-13 kroku N07-1-7.

Oczekiwane wartości są przepisane z tabeli przykładów kroku, a nie liczone funkcjami testowanymi.
Dane są fikcyjne. Zegar testowy to 2.01.2027, tak jak w test_mzp.py.

Usługi ulg, kartoteki, podlegania i złożeń są w tych testach podstawiane tam, gdzie test bada co innego, np. czy
informacja bierze dobre części. Każde takie podstawienie jest opisane przy teście.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.rdzen import usluga_zapisy, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, StatusZlozenia, Zlozenie, ZrodloZlozenia
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus import usluga_kartoteka, usluga_mzp, usluga_tytul, usluga_ulgi, usluga_wplaty
from eliczydlo.moduly.zus.dane_kartoteka import OkresOsoby, RodzajSkladki, RodzajUlgi, Skladka, SkutekZapisu
from eliczydlo.moduly.zus.dane_mzp import CzescRoku, FormaPoprzedniegoRoku, UstalMzp, WynikMzp, ZrezygnujZMzp
from eliczydlo.moduly.zus.dane_tytul import OknoPodlegania, RodzajTytulu
from eliczydlo.moduly.zus.dane_ulgi import OknoUlgi
from eliczydlo.moduly.zus.usluga_reczna import (
    CofnijReczna,
    ZapiszSkladkeReczna,
    cofnij_reczna,
    podglad_cofnij_reczna,
    podglad_zapisz_skladke_reczna,
    zapisz_skladke_reczna,
)
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
PESEL = "85030700009"
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
KWOTA = Decimal("100.00")
DZIALALNOSC = RodzajTytulu.DZIALALNOSC


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "mzp_informacja.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    yield replace(kontekst_testowy(conn), przepisy=przepisy, zegar=ZEGAR, firma=firma)
    conn.close()


def _wlasciciel(k: Kontekst) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Jan",
            nazwisko="Testowy",
            pesel=PESEL,
            data_urodzenia=date(1985, 3, 7),
            kobieta=False,
            nip=None,
            rola=Rola.WLASCICIEL,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


@pytest.fixture
def bez_podlegania(monkeypatch: pytest.MonkeyPatch) -> None:
    # Osoba bez okna podlegania w miesiącu, więc kwota ręczna za ten miesiąc ma być odmówiona.
    def podleganie(_k: Kontekst, _osoba_id: int, _okres: Okres) -> tuple[OknoPodlegania, ...]:
        return ()

    monkeypatch.setattr(usluga_tytul, "podleganie", podleganie)


@pytest.fixture
def podlega(monkeypatch: pytest.MonkeyPatch) -> None:
    # Osoba prowadzi działalność w każdym okresie, o który pytają usługi, tak jak w przykładach kroku.
    def podleganie(_k: Kontekst, _osoba_id: int, okres: Okres) -> tuple[OknoPodlegania, ...]:
        return (
            OknoPodlegania(
                okres=okres,
                okres_ubezpieczenia_id=1,
                okres_wspolnika_id=None,
                kod_tytulu="0510",
                rodzaj=DZIALALNOSC,
                er_obowiazkowe=True,
                er_dobrowolne=False,
                chorobowe=False,
                wypadkowe=True,
                ulga=None,
                zawieszone=False,
            ),
        )

    monkeypatch.setattr(usluga_tytul, "podleganie", podleganie)


@pytest.fixture
def ulga_bez_zapisu(monkeypatch: pytest.MonkeyPatch, podlega: None) -> None:
    # Ustalenie zapisuje okno MZP w tabeli ulg, a okres ubezpieczenia nie jest w bazie tego testu.
    # Podstawiam tylko zapis okna i jego podgląd. Obliczenie, kwota i informacja idą prawdziwą drogą.
    def okresy(_k: Kontekst, osoba_id: int, _okres: Okres) -> tuple[OkresOsoby, ...]:
        # Objęcie w 2020 roku, więc preferencje już nie trwają w 2027 i nie blokują ustalenia.
        return (
            OkresOsoby(
                id=1,
                osoba_id=osoba_id,
                kod_tytulu="0510",
                od=date(2020, 1, 1),
                do=None,
                zgloszono=None,
                zakres=(Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE),
                podstawa_deklarowana=None,
                wspolpracuje_z_osoba_id=None,
            ),
        )

    def podglad(_k: Kontekst, _p: object) -> SkutekZapisu:
        return SkutekZapisu(id=None, przed="brak okna", po="okno Małego ZUS Plus", do_korekty=(), uwagi=())

    monkeypatch.setattr(usluga_kartoteka, "okresy", okresy)
    monkeypatch.setattr(usluga_ulgi, "podglad_zapisz_ulge", podglad)
    monkeypatch.setattr(usluga_ulgi, "zapisz_ulge", lambda _k, _p: None)


def _okna_mzp(monkeypatch: pytest.MonkeyPatch, *okna: OknoUlgi) -> None:
    monkeypatch.setattr(usluga_ulgi, "ulgi_osoby", lambda _k, _osoba_id: okna)


def _ustal_parametry(osoba: int, *czesci: CzescRoku, od: Okres | None = None) -> UstalMzp:
    return UstalMzp(
        osoba_id=osoba,
        od=Okres.miesiac(2027, 1) if od is None else od,
        czesci=czesci,
        karta_ze_zwolnieniem_vat=False,
        inna_dzialalnosc_w_poprzednim_roku=False,
        praca_dla_bylego_pracodawcy=False,
        pierwsza_dzialalnosc=True,
        koniec_poprzedniej=None,
    )


def _ustal(k: Kontekst, p: UstalMzp) -> WynikMzp:
    # Zwykły przebieg: podgląd, potwierdzenie skrótem podglądu, zapis.
    wynik = usluga_mzp.podglad_ustal_mzp(k, p)
    return usluga_mzp.ustal_mzp(replace(k, potwierdzony_podglad=potwierdzenie.skrot(wynik)), p)


def _zapisz_reczna(k: Kontekst, p: ZapiszSkladkeReczna) -> int:
    podglad = podglad_zapisz_skladke_reczna(k, p)
    return zapisz_skladke_reczna(replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad)), p).id


def _czytaj_reczna(k: Kontekst, osoba: int, miesiac: Okres) -> Decimal | None:
    return usluga_wplaty.skladka_reczna(
        k, osoba_id=osoba, wspolnik_id=None, miesiac=miesiac, rodzaj=RodzajSkladki.SPOLECZNE,
    )


# T-05: informacja za styczeń 2027, 20.02.2027 to sobota, więc termin przechodzi na 22.02.2027.
def test_t05_termin_informacji_za_styczen_przechodzi_na_poniedzialek(przepisy: ZbiorPrzepisow) -> None:
    assert przepisy.termin("zus.termin_informacji_mzp", date(2027, 1, 31)).dzien == date(2027, 2, 22)


# T-11: MZP od 05.2027, termin 20.06.2027 to niedziela, więc przechodzi na 21.06.2027.
def test_t11_termin_informacji_od_maja_przechodzi_na_poniedzialek(przepisy: ZbiorPrzepisow) -> None:
    assert przepisy.termin("zus.termin_informacji_mzp", date(2027, 5, 31)).dzien == date(2027, 6, 21)


# T-07: rezygnacja od 06.2027 zapisuje się i zamyka rok, więc nowe MZP od 09.2027 jest odmową.
def test_t07_po_rezygnacji_nowe_mzp_w_tym_roku_to_odmowa(k: Kontekst) -> None:
    osoba = _wlasciciel(k)
    rezygnacja = ZrezygnujZMzp(osoba_id=osoba, miesiac=Okres.miesiac(2027, 6))
    podglad = usluga_mzp.podglad_zrezygnuj_z_mzp(k, rezygnacja)
    usluga_mzp.zrezygnuj_z_mzp(replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad)), rezygnacja)
    wpisy = usluga_zapisy.oswiadczenia(k, "zus.rezygnacja_mzp", Okres.rok(2027))
    assert [wpis.osoba_id for wpis in wpisy] == [osoba]

    with pytest.raises(Odmowa) as blad:
        usluga_mzp.podglad_ustal_mzp(k, _ustal_parametry(osoba, od=Okres.miesiac(2027, 9)))
    assert blad.value.kod == "zus.mzp_po_rezygnacji"


# T-08: ustalenie z M-01 (skala, przychód 100 000, dochód 60 000, 365 dni), potem informacja za 2027.
def test_t08_informacja_po_ustaleniu_oddaje_jedna_czesc_skala(
    k: Kontekst, ulga_bez_zapisu: None,
) -> None:
    osoba = _wlasciciel(k)
    czesc = CzescRoku(FormaPoprzedniegoRoku.SKALA, Decimal("100000"), Decimal("60000"), Decimal("0"))
    wynik = _ustal(k, _ustal_parametry(osoba, czesc))
    assert wynik.podstawa == Decimal("2465.76")

    informacja = usluga_mzp.informacja_roczna(k, osoba, 2027)
    assert informacja is not None
    assert informacja.czesci == (czesc,)
    assert informacja.przychod == Decimal("100000")
    assert informacja.dochod == Decimal("60000")
    assert informacja.dni_dzialalnosci == 365
    assert informacja.podstawa == Decimal("2465.76")


# T-09: części SKALA (przychód 40 000, dochód 20 000) i RYCZALT (przychód 60 000): informacja oddaje obie.
# Dochód ryczałtu to przychód razy 0,5 (art. 18c ust. 12), czyli 60 000 × 0,5 = 30 000. Razem 20 000 + 30 000 = 50 000.
def test_t09_informacja_oddaje_obie_czesci_skala_i_ryczalt(
    k: Kontekst, ulga_bez_zapisu: None,
) -> None:
    osoba = _wlasciciel(k)
    skala = CzescRoku(FormaPoprzedniegoRoku.SKALA, Decimal("40000"), Decimal("20000"), Decimal("0"))
    ryczalt = CzescRoku(FormaPoprzedniegoRoku.RYCZALT, Decimal("60000"), None, None)
    _ustal(k, _ustal_parametry(osoba, skala, ryczalt))

    informacja = usluga_mzp.informacja_roczna(k, osoba, 2027)
    assert informacja is not None
    assert len(informacja.czesci) == 2
    assert informacja.przychod == Decimal("100000")
    assert informacja.czesci[0].dochod == Decimal("20000")
    assert informacja.czesci[1].dochod == Decimal("30000")
    assert informacja.czesci[1].skladki_w_kosztach is None
    assert informacja.dochod == Decimal("50000")


# T-10: podstawa przeniesiona ze starego programu nie ma śladu obliczenia, więc informacja nie ma danych.
def test_t10_podstawa_przeniesiona_daje_brak_informacji(k: Kontekst) -> None:
    osoba = _wlasciciel(k)
    usluga_zapisy.wpisz_kwote(
        k, "zus.podstawa_mzp", "podstawa", Okres.rok(2027), Decimal("2465.76"), "przeniesione", osoba,
    )
    assert usluga_mzp.informacja_roczna(k, osoba, 2027) is None


# T-12: kwota ręczna za miesiąc zamknięcia firmy (koniec 10.05.2026) zostaje zapisana, a maj 2026 ją oddaje.
# Składki za miesiąc czyta się przez tę samą funkcję co w `_miesiac`, więc sprawdzam odczyt kwoty, nie całą sumę roku.
def test_t12_reczna_za_maj_2026_zostaje_zapisana_i_czytana(k: Kontekst, podlega: None) -> None:
    osoba = _wlasciciel(k)
    maj = Okres.miesiac(2026, 5)
    _zapisz_reczna(
        k, ZapiszSkladkeReczna(
            osoba_id=osoba, wspolnik_id=None, miesiac=maj, rodzaj=RodzajSkladki.SPOLECZNE, kwota=Decimal("1234.56"),
        ),
    )
    assert _czytaj_reczna(k, osoba, maj) == Decimal("1234.56")


# T-13: rodzaj FP_FS nie wpisuje się ręcznie, a to sprawdzenie idzie przed dostępem do bazy.
def test_t13_fp_fs_wpisany_recznie_to_odmowa(k: Kontekst) -> None:
    p = ZapiszSkladkeReczna(
        osoba_id=1, wspolnik_id=None, miesiac=Okres.miesiac(2027, 1), rodzaj=RodzajSkladki.FP_FS, kwota=KWOTA,
    )
    with pytest.raises(Odmowa) as blad:
        podglad_zapisz_skladke_reczna(k, p)
    assert blad.value.kod == "zus.reczna_fp_fs"


# T-13: osoba i wspólnik razem to odmowa, bo wpis ma jednego adresata.
def test_t13_osoba_i_wspolnik_razem_to_odmowa(k: Kontekst) -> None:
    p = ZapiszSkladkeReczna(
        osoba_id=1, wspolnik_id=2, miesiac=Okres.miesiac(2027, 1), rodzaj=RodzajSkladki.SPOLECZNE, kwota=KWOTA,
    )
    with pytest.raises(Odmowa) as blad:
        podglad_zapisz_skladke_reczna(k, p)
    assert blad.value.kod == "zus.reczna_czyja"


# T-13: miesiąc bez okresu podlegania przy osobie to odmowa.
def test_t13_miesiac_bez_okresu_to_odmowa(k: Kontekst, bez_podlegania: None) -> None:
    p = ZapiszSkladkeReczna(
        osoba_id=1, wspolnik_id=None, miesiac=Okres.miesiac(2027, 1), rodzaj=RodzajSkladki.SPOLECZNE, kwota=KWOTA,
    )
    with pytest.raises(Odmowa) as blad:
        podglad_zapisz_skladke_reczna(k, p)
    assert blad.value.kod == "zus.reczna_poza_okresem"


# Zapis i cofnięcie kwoty ręcznej na prawdziwej bazie tymczasowej: czynny wpis, odmowa drugiego, cofnięcie, ponowny zapis.
def test_reczna_zapis_cofniecie_i_ponowny_zapis_na_bazie(k: Kontekst, podlega: None) -> None:
    osoba = _wlasciciel(k)
    miesiac = Okres.miesiac(2027, 1)
    p = ZapiszSkladkeReczna(
        osoba_id=osoba, wspolnik_id=None, miesiac=miesiac, rodzaj=RodzajSkladki.SPOLECZNE, kwota=Decimal("1234.56"),
    )
    wpis = _zapisz_reczna(k, p)
    assert _czytaj_reczna(k, osoba, miesiac) == Decimal("1234.56")

    # Druga czynna kwota za ten sam miesiąc i rodzaj: baza odrzuca ją i wraca jako odmowa z kodem.
    with pytest.raises(Odmowa) as drugi:
        _zapisz_reczna(k, p)
    assert drugi.value.kod == "baza.jest_czynny"

    cofniecie = CofnijReczna(id=wpis, powod="Pomyłka w kwocie.")
    podglad = podglad_cofnij_reczna(k, cofniecie)
    cofnij_reczna(replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad)), cofniecie)
    assert _czytaj_reczna(k, osoba, miesiac) is None

    # Cofniętego wpisu nie da się cofnąć drugi raz.
    with pytest.raises(Odmowa) as ponownie:
        podglad_cofnij_reczna(k, cofniecie)
    assert ponownie.value.kod == "zus.reczna_brak_wpisu"

    # Po cofnięciu wolno wpisać kwotę od nowa, bo cofnięty wpis nie jest już czynny.
    _zapisz_reczna(k, p)
    assert _czytaj_reczna(k, osoba, miesiac) == Decimal("1234.56")


# miesiac_informacji: styczeń albo pierwszy miesiąc MZP w roku, albo brak okna.
def test_miesiac_informacji_po_poczatku_mzp_w_maju(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    osoba = _wlasciciel(k)
    _okna_mzp(monkeypatch, OknoUlgi(id=1, rodzaj=RodzajUlgi.MZP, od=date(2027, 5, 1), do=None))
    miesiac = usluga_mzp.miesiac_informacji(k, osoba, 2027)
    assert miesiac is not None
    assert miesiac.od == date(2027, 5, 1)


def test_miesiac_informacji_za_styczen_gdy_mzp_trwa_z_roku_poprzedniego(
    k: Kontekst, monkeypatch: pytest.MonkeyPatch,
) -> None:
    osoba = _wlasciciel(k)
    _okna_mzp(monkeypatch, OknoUlgi(id=1, rodzaj=RodzajUlgi.MZP, od=date(2026, 10, 4), do=None))
    miesiac = usluga_mzp.miesiac_informacji(k, osoba, 2027)
    assert miesiac is not None
    assert miesiac.od == date(2027, 1, 1)


def test_miesiac_informacji_bez_okna_mzp_w_roku_to_brak(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    osoba = _wlasciciel(k)
    # Ulga na start nie jest MZP, a okno MZP skończyło się przed tym rokiem.
    _okna_mzp(
        monkeypatch,
        OknoUlgi(id=1, rodzaj=RodzajUlgi.ULGA_NA_START, od=date(2027, 1, 1), do=None),
        OknoUlgi(id=2, rodzaj=RodzajUlgi.MZP, od=date(2026, 1, 1), do=date(2026, 6, 30)),
    )
    assert usluga_mzp.miesiac_informacji(k, osoba, 2027) is None


# zobowiazania_mzp: jeden wiersz na osobę i rok, termin od miesiąca informacji, bez kwoty.
def test_zobowiazanie_informacji_ma_termin_i_nie_ma_kwoty(
    k: Kontekst, przepisy: ZbiorPrzepisow, monkeypatch: pytest.MonkeyPatch,
) -> None:
    osoba = _wlasciciel(k)
    _okna_mzp(monkeypatch, OknoUlgi(id=1, rodzaj=RodzajUlgi.MZP, od=date(2027, 5, 1), do=None))
    zobowiazania = usluga_mzp.zobowiazania_mzp(k, Okres.rok(2027))
    assert len(zobowiazania) == 1
    zobowiazanie = zobowiazania[0]
    assert zobowiazanie.klucz == f"zus.informacja_mzp:{osoba}:2027"
    assert zobowiazanie.encja == "ulga_skladkowa"
    assert zobowiazanie.encja_id == f"{osoba}:2027"
    assert zobowiazanie.kwota is None
    assert zobowiazanie.termin.dzien == date(2027, 6, 21)
    assert zobowiazanie.zalatwiono is None


def test_zobowiazanie_zalatwione_przez_najwczesniejsze_nieodrzucone_dra(
    k: Kontekst, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _wlasciciel(k)
    _okna_mzp(monkeypatch, OknoUlgi(id=1, rodzaj=RodzajUlgi.MZP, od=date(2027, 5, 1), do=None))

    def zlozenie(id_: int, status: StatusZlozenia, zlozono: datetime) -> Zlozenie:
        return Zlozenie(
            id=id_,
            kanal=KanalZlozenia.ZUS,
            rodzaj="DRA",
            okres="2027-05",
            zlozono=zlozono,
            status=status,
            zrodlo=ZrodloZlozenia.PROGRAM,
            identyfikator=None,
            numer_dokumentu=None,
            kwota=None,
        )

    # Odrzucone nie liczy się, a z pozostałych wygrywa najwcześniejsze, nie najświeższe.
    zlozenia = (
        zlozenie(1, StatusZlozenia.ODRZUCONE, datetime(2027, 6, 10, 9, 0, tzinfo=WARSZAWA)),
        zlozenie(2, StatusZlozenia.WYSLANE, datetime(2027, 6, 16, 9, 0, tzinfo=WARSZAWA)),
        zlozenie(3, StatusZlozenia.PRZYJETE, datetime(2027, 6, 15, 9, 0, tzinfo=WARSZAWA)),
    )
    monkeypatch.setattr(usluga_zlozenia, "zlozenia", lambda _k, _kanal, _rodzaj, _okres: zlozenia)

    zobowiazania = usluga_mzp.zobowiazania_mzp(k, Okres.rok(2027))
    assert zobowiazania[0].zalatwiono == date(2027, 6, 15)
