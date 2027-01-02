"""Usługa limitu zwolnienia i powrotu oraz zapisy sprzedaży w limicie.

Czynności roku składa się z rdzenia (suma roku, kwoty ręczne, oświadczenia), ewidencji VAT i faktur sprzedaży.
Kwoty liczą reguły z `reguly_zwolnienie.py`. Zapisy idą w otwartej transakcji wołającego, jak w ewidencji VAT.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.moduly.faktury import usluga_odczyt as faktury_odczyt
from eliczydlo.moduly.faktury.usluga_odczyt import SprzedazZFaktury
from eliczydlo.moduly.rdzen import usluga_firma, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_firma import ProfilVat, StatusRejestracji
from eliczydlo.moduly.rdzen.dane_zapisy import KwotaWpisana, Oswiadczenie
from eliczydlo.moduly.vat import baza_limit
from eliczydlo.moduly.vat import usluga_wpis
from eliczydlo.moduly.vat.dane import (
    CofnijOznaczenie,
    Czynnosc,
    CzynnoscWylaczona,
    CzynnosciRoku,
    DaneDrugiegoRoku,
    DaneLimitu,
    DanePowrotu,
    DaneRozpoczecia,
    DaneWartosci,
    DaneWylaczen,
    OznaczSprzedaz,
    PierwszaCzynnosc,
    PodstawaZwolnienia,
    PokazLimit,
    PokazPowrot,
    Przyczyna,
    RodzajCzynnosci,
    SprzedazBezFaktur,
    SprzedazMiesiaca,
    SprzedazRoku,
    StanLimitu,
    StanPowrotu,
    Wylaczenie,
    Zapisane,
)
from eliczydlo.moduly.vat.dane_wpis import RodzajWpisu, SprzedazWpisana
from eliczydlo.moduly.vat.reguly_zwolnienie import (
    BRAK_POWROT_ZWOLNIONY,
    WYBOR_POWROT_DO_ZWOLNIENIA,
    WYBOR_WARTOSC_DO_LIMITU,
    WYBOR_WYLACZENIE_ZE_ZWOLNIENIA,
    WYBOR_ZWOLNIENIE_DRUGI_ROK,
    WYBOR_ZWOLNIENIE_LIMIT,
    WYBOR_ZWOLNIENIE_ROZPOCZECIE,
    _wlicza,
)
from eliczydlo.moduly.vat.usluga_zwolnienie import KOD_BRAK, KOD_UTRATA, RODZAJ_PRZYCZYNA, RODZAJ_WYLACZENIE
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.zapis import cofnij
from eliczydlo.silnik.firma import Cechy, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Kwota, Obliczenie, Ustalenie

KODY_ODMOW: tuple[str, ...] = (
    "vat.brak_pierwszej_czynnosci",
    "vat.brak_sprzedazy_poprzedniego_roku",
    "vat.brak_sprzedazy_sprzed_programu",
    "vat.brak_rodzaju_sprzedazy",
    "vat.brak_dnia_sprzedazy",
    "vat.brak_kwoty_sprzedazy",
    "vat.sprzedaz_z_przyszlosci",
    "vat.utrata_w_sumie",
    "vat.suma_roku_jest",
    "vat.sprzedaz_roku_inny_rok",
    "vat.brak_sprzedazy_do_oznaczenia",
    "vat.brak_przyczyny_utraty",
)

_RODZAJ_SUMY = "vat_sprzedaz_roku"
# Pole ewidencji K_10 to sprzedaż zwolniona z art. 43. Art. 113 ust. 2 pkt 2 wyłącza ją z limitu tylko
# w części, więc bez oznaczenia rodzaju nie wiadomo, czy wchodzi.
_POLE_ZWOLNIONE = "K_10"
_KOD_SUMY = "SUMA"
_RODZAJ_BEZ_FAKTUR = "vat_sprzedaz_bez_faktur"
_RODZAJ_ROZPOCZECIA = "vat_rozpoczecie"
_KOD_DZIEN = "DZIEN"
_KOD_WCZESNIEJ = "WCZESNIEJ"
_PREFIKS_SUMY = "suma:"
_UZYTKOWNIK = "uzytkownik"
_UWAGA_SRODEK = "Zaznacz, czy sprzedano środek trwały."
_UWAGA_SUMA = "Sprzedaż do {} jest wpisana jedną kwotą."
_UWAGA_WYLACZENIE = "Sprawdź, czy firma nie sprzedaje czegoś, co wyklucza zwolnienie."

# Kolejność źródeł w dniu: najpierw faktury, potem wpisy ewidencji, na końcu kwoty ręczne.
_GRUPA_FAKTUR = 0
_GRUPA_WPISOW = 1
_GRUPA_KWOT = 2


@dataclass(frozen=True, slots=True)
class _Pozycja:
    dzien: date
    grupa: int
    porzadek: int
    czynnosc: Czynnosc


# --- Odczyty czynności roku -------------------------------------------------------------------


def _okres_czesci(czesc: OkresCech) -> Okres:
    # Podział przycina okresy do roku, więc koniec części jest zawsze znany.
    if czesc.okno.do is None:
        raise ValueError("Część okresu firmy bez końca to błąd programu: podział przycina ją do roku.")
    return Okres(czesc.okno.od, czesc.okno.do)


def _czynny_w(czesci: tuple[OkresCech, ...], dzien: date) -> bool:
    return any(czesc.cechy.vat is StatusVat.CZYNNY and czesc.okno.zawiera(dzien) for czesc in czesci)


def _poza_suma(granica: date | None, dzien: date) -> bool:
    # Czynna suma zastępuje wszystkie inne źródła od 1 stycznia do swojego dnia.
    return granica is None or dzien > granica


def _pierwsze_czynne(k: Kontekst, rok: int) -> frozenset[date]:
    # Pierwszy dzień okna czynnego, który następuje po zwolnionym, w danym roku.
    okresy = sorted(k.firma.okresy, key=lambda okres: okres.okno.od)
    return frozenset(
        biezacy.okno.od
        for poprzedni, biezacy in zip(okresy, okresy[1:], strict=False)
        if poprzedni.cechy.vat is StatusVat.ZWOLNIONY
        and biezacy.cechy.vat is StatusVat.CZYNNY
        and biezacy.okno.od.year == rok
    )


def _suma_roku(k: Kontekst, rok: int) -> KwotaWpisana | None:
    sumy = usluga_zapisy.kwoty_wpisane(k, _RODZAJ_SUMY, Okres.rok(rok))
    if len(sumy) > 1:
        raise ValueError(f"Suma sprzedaży za rok {rok} jest zapisana więcej niż raz, to błąd programu.")
    return sumy[0] if sumy else None


def _rodzaj_z_kodu(kod: str) -> RodzajCzynnosci:
    # Kod kwoty ręcznej to `<RODZAJ>:<id_polecenia>`, więc rodzaj jest przed dwukropkiem.
    nazwa = kod.partition(":")[0]
    if nazwa not in RodzajCzynnosci.__members__:
        raise ValueError(f"Kod kwoty {kod} nie zaczyna się od rodzaju sprzedaży, to błąd programu.")
    return RodzajCzynnosci[nazwa]


def _rodzaj_faktury(
    faktura: SprzedazZFaktury, oznaczenia: dict[str, RodzajCzynnosci], zrodlo: str, uwagi: list[str]
) -> RodzajCzynnosci:
    if zrodlo in oznaczenia:
        return oznaczenia[zrodlo]
    if faktura.srodek_trwaly is True:
        return RodzajCzynnosci.SRODEK_TRWALY
    if faktura.srodek_trwaly is None:
        uwagi.append(_UWAGA_SRODEK)
    if faktura.zwolnienie in (None, PodstawaZwolnienia.ART_113):
        return RodzajCzynnosci.SPRZEDAZ_KRAJOWA
    raise Odmowa(
        kod="vat.brak_rodzaju_sprzedazy",
        komunikat="Nie wiadomo, czy sprzedaż zwolniona wchodzi do limitu.",
        co_dalej="Oznacz rodzaj tej sprzedaży.",
        pole="zrodlo",
    )


def _rodzaj_wpisu(
    wpis: SprzedazWpisana, oznaczenia: dict[str, RodzajCzynnosci], zrodlo: str, uwagi: list[str]
) -> RodzajCzynnosci:
    if zrodlo in oznaczenia:
        return oznaczenia[zrodlo]
    if wpis.srodek_trwaly is True:
        return RodzajCzynnosci.SRODEK_TRWALY
    if wpis.srodek_trwaly is None:
        uwagi.append(_UWAGA_SRODEK)
    if wpis.pole == _POLE_ZWOLNIONE:
        raise Odmowa(
            kod="vat.brak_rodzaju_sprzedazy",
            komunikat="Nie wiadomo, czy sprzedaż zwolniona wchodzi do limitu.",
            co_dalej="Oznacz rodzaj tej sprzedaży.",
            pole="zrodlo",
        )
    if wpis.rodzaj is RodzajWpisu.PRZEMIESZCZENIE:
        return RodzajCzynnosci.PRZEMIESZCZENIE_WLASNYCH_TOWAROW_UE
    return RodzajCzynnosci.SPRZEDAZ_KRAJOWA


def czynnosci_roku(k: Kontekst, rok: int) -> CzynnosciRoku:
    okres_roku = Okres.rok(rok)
    czesci = k.firma.podziel(okres_roku)
    pierwsze = _pierwsze_czynne(k, rok)
    oznaczenia = baza_limit.oznaczenia(k.conn)
    suma = _suma_roku(k, rok)
    granica = suma.okres.do if suma is not None else None
    uwagi: list[str] = []
    pozycje: list[_Pozycja] = []

    if suma is not None:
        pozycje.append(
            _Pozycja(
                suma.okres.do,
                _GRUPA_FAKTUR,
                0,
                Czynnosc(f"suma:{suma.id}", suma.okres.do, RodzajCzynnosci.SPRZEDAZ_KRAJOWA, suma.kwota),
            )
        )

    # Faktury są w dniach zwolnionych oraz w pierwszym dniu czynnym po zwolnionym. Inne dni czynne daje ewidencja VAT.
    okresy_faktur = [_okres_czesci(czesc) for czesc in czesci if czesc.cechy.vat is StatusVat.ZWOLNIONY]
    okresy_faktur.extend(Okres(dzien, dzien) for dzien in sorted(pierwsze))
    for okres in okresy_faktur:
        for faktura in faktury_odczyt.sprzedaz_wystawiona(k, okres):
            if faktura.dzien is None:
                raise Odmowa(
                    kod="vat.brak_dnia_sprzedazy",
                    komunikat="Jedna ze sprzedaży nie ma daty.",
                    co_dalej="Uzupełnij datę sprzedaży.",
                    pole="zrodlo",
                )
            if not _poza_suma(granica, faktura.dzien):
                continue
            zrodlo = f"faktura:{faktura.faktura_id}"
            if faktura.wartosc_netto is None:
                raise Odmowa(
                    kod="vat.brak_kwoty_sprzedazy",
                    komunikat="Jedna ze sprzedaży nie ma kwoty.",
                    co_dalej="Uzupełnij kwotę bez VAT.",
                    pole="zrodlo",
                )
            rodzaj = _rodzaj_faktury(faktura, oznaczenia, zrodlo, uwagi)
            pozycje.append(
                _Pozycja(
                    faktura.dzien,
                    _GRUPA_FAKTUR,
                    faktura.faktura_id,
                    Czynnosc(zrodlo, faktura.dzien, rodzaj, faktura.wartosc_netto),
                )
            )

    for miesiac in okres_roku.miesiace():
        for wpis in usluga_wpis.sprzedaz_wpisana(k, miesiac):
            if wpis.dzien is None:
                raise Odmowa(
                    kod="vat.brak_dnia_sprzedazy",
                    komunikat="Jedna ze sprzedaży nie ma daty.",
                    co_dalej="Uzupełnij datę sprzedaży.",
                    pole="zrodlo",
                )
            if not _czynny_w(czesci, wpis.dzien) or not _poza_suma(granica, wpis.dzien):
                continue
            # Faktura z pierwszego dnia czynnego już jest w odczycie faktur, więc jej wpis sprzedaży nie wchodzi drugi raz.
            if wpis.dzien in pierwsze and wpis.rodzaj is RodzajWpisu.SPRZEDAZ:
                continue
            zrodlo = f"wpis:{wpis.wpis_id}:{wpis.pole}"
            if wpis.wartosc_netto is None:
                raise Odmowa(
                    kod="vat.brak_kwoty_sprzedazy",
                    komunikat="Jedna ze sprzedaży nie ma kwoty.",
                    co_dalej="Uzupełnij kwotę bez VAT.",
                    pole="zrodlo",
                )
            rodzaj = _rodzaj_wpisu(wpis, oznaczenia, zrodlo, uwagi)
            pozycje.append(
                _Pozycja(
                    wpis.dzien,
                    _GRUPA_WPISOW,
                    wpis.wpis_id,
                    Czynnosc(zrodlo, wpis.dzien, rodzaj, wpis.wartosc_netto),
                )
            )

    for kwota in usluga_zapisy.kwoty_wpisane(k, _RODZAJ_BEZ_FAKTUR, okres_roku):
        dzien = kwota.okres.od
        if not _poza_suma(granica, dzien):
            continue
        rodzaj = _rodzaj_z_kodu(kwota.kod)
        pozycje.append(
            _Pozycja(
                dzien,
                _GRUPA_KWOT,
                kwota.id,
                Czynnosc(f"kwota:{kwota.id}", dzien, rodzaj, kwota.kwota),
            )
        )

    posortowane = sorted(pozycje, key=lambda poz: (poz.dzien, poz.grupa, poz.porzadek))
    czynnosci = tuple(poz.czynnosc for poz in posortowane)
    czynne = tuple(czynnosc.id for czynnosc in czynnosci if _czynny_w(czesci, czynnosc.dzien))
    return CzynnosciRoku(rok=rok, czynnosci=czynnosci, czynne=czynne, uwagi=tuple(uwagi))


# --- Pierwsza czynność i kompletność początku roku -------------------------------------------


def _rozpoczecie(k: Kontekst) -> Oswiadczenie | None:
    # Dzień pierwszej sprzedaży jest jeden w życiu firmy i może leżeć w dowolnym roku,
    # więc szukamy we wszystkich datach.
    # Wpis z dniem wygrywa z wpisem „wcześniej”, bo ten drugi powstaje też bez dnia, z 1 stycznia bieżącego roku.
    wpisy = usluga_zapisy.oswiadczenia(k, _RODZAJ_ROZPOCZECIA, Okres(date.min, date.max))
    z_dniem = [wpis for wpis in wpisy if wpis.kod == _KOD_DZIEN]
    wybrane = z_dniem or list(wpisy)
    if not wybrane:
        return None
    return max(wybrane, key=lambda wpis: wpis.od)


def _pierwsza_czynnosc(wpis: Oswiadczenie) -> date | None:
    if wpis.kod == _KOD_DZIEN:
        return wpis.od
    if wpis.kod == _KOD_WCZESNIEJ:
        return None
    raise ValueError(f"Oświadczenie o pierwszej czynności ma kod {wpis.kod}, to błąd programu.")


def _dzienne(czynnosci: CzynnosciRoku) -> tuple[Czynnosc, ...]:
    return tuple(czynnosc for czynnosc in czynnosci.czynnosci if not czynnosc.id.startswith(_PREFIKS_SUMY))


def _ma_sume(czynnosci: CzynnosciRoku) -> bool:
    return any(czynnosc.id.startswith(_PREFIKS_SUMY) for czynnosc in czynnosci.czynnosci)


def _znany_poczatek(pierwsza: date | None, rok: int, biezacy: CzynnosciRoku, poprzedni: CzynnosciRoku) -> bool:
    # Bez czynności sprzed pierwszego wpisu nie wiadomo, ile sprzedano od 1 stycznia. Firma, która zaczęła w tym roku
    # od dnia pierwszej czynności, nie sprzedawała wcześniej, więc jej rok jest znany.
    if pierwsza is not None and pierwsza.year >= rok:
        return True
    if _ma_sume(biezacy):
        return True
    dzienne = _dzienne(biezacy)
    if dzienne:
        return min(czynnosc.dzien for czynnosc in dzienne) == date(rok, 1, 1) or bool(_dzienne(poprzedni))
    return bool(poprzedni.czynnosci)


# --- Limit -------------------------------------------------------------------------------------


def _ustalenie(obliczenie: Obliczenie, klucz: str) -> Ustalenie | None:
    return next((ustalenie for ustalenie in obliczenie.ustalenia if ustalenie.klucz == klucz), None)


def _kwota(obliczenie: Obliczenie, klucz: str) -> Decimal:
    wynik = _kwota_albo_none(obliczenie, klucz)
    if wynik is None:
        raise ValueError(f"Wynik reguły nie ma kwoty {klucz}, to błąd programu.")
    return wynik


def _kwota_albo_none(obliczenie: Obliczenie, klucz: str) -> Decimal | None:
    kwota: Kwota | None = next((kwota for kwota in obliczenie.kwoty if kwota.klucz == klucz), None)
    return None if kwota is None else kwota.wartosc


def _bool(obliczenie: Obliczenie, klucz: str) -> bool:
    ustalenie = _ustalenie(obliczenie, klucz)
    if ustalenie is None or not isinstance(ustalenie.wartosc, bool):
        raise ValueError(f"Wynik reguły nie ma wartości tak albo nie dla {klucz}, to błąd programu.")
    return ustalenie.wartosc


def _data(obliczenie: Obliczenie, klucz: str) -> date:
    ustalenie = _ustalenie(obliczenie, klucz)
    if ustalenie is None or not isinstance(ustalenie.wartosc, date):
        raise ValueError(f"Wynik reguły nie ma dnia dla {klucz}, to błąd programu.")
    return ustalenie.wartosc


def _tekst(obliczenie: Obliczenie, klucz: str) -> str:
    ustalenie = _ustalenie(obliczenie, klucz)
    if ustalenie is None or not isinstance(ustalenie.wartosc, str):
        raise ValueError(f"Wynik reguły nie ma napisu dla {klucz}, to błąd programu.")
    return ustalenie.wartosc


def _na_dzien(k: Kontekst, rok: int, biezacy: CzynnosciRoku) -> date:
    pierwsze = _pierwsze_czynne(k, rok)
    if pierwsze:
        return min(pierwsze)
    if rok < k.zegar.dzis().year:
        return date(rok, 12, 31)
    ostatnia = max((czynnosc.dzien for czynnosc in biezacy.czynnosci), default=date(rok, 1, 1))
    return max(ostatnia, date(rok, 1, 1))


def _cechy_limitu(k: Kontekst, rok: int) -> Cechy:
    # Cechy bierze się z ostatniego dnia zwolnienia w roku, więc czynny od dnia utraty nie zmienia wyniku.
    zwolnione = [
        _okres_czesci(czesc).do
        for czesc in k.firma.podziel(Okres.rok(rok))
        if czesc.cechy.vat is StatusVat.ZWOLNIONY
    ]
    return k.firma.na_dzien(max(zwolnione, default=date(rok, 1, 1)))


def _limit_przepisu(k: Kontekst, rok: int) -> Decimal:
    # Przepisy zwracają opakowanie `Wartosc`, a kwota siedzi w jego polu `wartosc`.
    wartosc = k.przepisy.wartosc("vat.limit_zwolnienia", date(rok, 1, 1)).wartosc
    if not isinstance(wartosc, Decimal):
        raise ValueError("Limit zwolnienia z przepisów ma być kwotą, to błąd danych.")
    return wartosc


def _do_dnia(czynnosci: tuple[Czynnosc, ...], na_dzien: date) -> tuple[Czynnosc, ...]:
    return tuple(czynnosc for czynnosc in czynnosci if czynnosc.dzien <= na_dzien)


def _wylaczenia(k: Kontekst, rok: int) -> DaneWylaczen:
    wpisy = usluga_zapisy.oswiadczenia(k, RODZAJ_WYLACZENIE, Okres.rok(rok))
    if not wpisy:
        return DaneWylaczen(sprawdzono=None, czynnosci=())
    # BRAK znaczy „sprawdzono, nie ma”, ale zapisany obok wyjątku go nie kasuje,
    # bo kolejność zapisu nic nie zmienia.
    return DaneWylaczen(
        sprawdzono=True,
        czynnosci=tuple(
            CzynnoscWylaczona(
                id=str(wpis.id),
                dzien=wpis.od,
                do=wpis.do if wpis.do is not None else date(rok, 12, 31),
                kod=Wylaczenie[wpis.kod],
            )
            for wpis in wpisy
            if wpis.kod != KOD_BRAK
        ),
    )


def _czynnosc_przekraczajaca(obliczenie: Obliczenie, czynnosci: tuple[Czynnosc, ...]) -> Czynnosc | None:
    ustalenie = _ustalenie(obliczenie, "czynnosc_przekraczajaca")
    if ustalenie is None:
        return None
    if not isinstance(ustalenie.wartosc, str):
        raise ValueError("Czynność przekraczająca ma być identyfikatorem, to błąd programu.")
    czynnosc = next((c for c in czynnosci if c.id == ustalenie.wartosc), None)
    if czynnosc is None:
        raise ValueError(f"Czynność {ustalenie.wartosc} przekraczająca limit nie jest w danych, to błąd programu.")
    return czynnosc


def _dzien_utraty(obliczenie: Obliczenie, czynnosc: Czynnosc | None, zwolnienie: bool, rok: int) -> date | None:
    ustalenie = _ustalenie(obliczenie, "dzien_utraty")
    if ustalenie is not None and isinstance(ustalenie.wartosc, date):
        return ustalenie.wartosc
    if czynnosc is not None:
        return czynnosc.dzien
    # Bez przekroczenia zwolnienie nie zaczyna się w tym roku, więc utrata jest od 1 stycznia, gdy go nie ma.
    return None if zwolnienie else date(rok, 1, 1)


def _wylaczenia_limitu(
    k: Kontekst,
    rok: int,
    na_dzien: date,
    cechy: Cechy,
    zwolnienie: bool,
    dzien_utraty: date | None,
    czynnosc: Czynnosc | None,
    uwagi: list[str],
) -> tuple[bool, bool, date | None, Czynnosc | None]:
    try:
        wylaczenie = policz(
            WYBOR_WYLACZENIE_ZE_ZWOLNIENIA,
            _wylaczenia(k, rok),
            cechy=cechy,
            na_dzien=na_dzien,
            przepisy=k.przepisy,
        )
    except Odmowa as odmowa:
        if odmowa.kod != "vat.brak_odpowiedzi_o_wylaczeniach":
            raise
        uwagi.append(_UWAGA_WYLACZENIE)
        return False, zwolnienie, dzien_utraty, czynnosc
    if _bool(wylaczenie, "zwolnienie_dostepne"):
        return True, zwolnienie, dzien_utraty, czynnosc
    dzien = _data(wylaczenie, "pierwszy_dzien_bez_zwolnienia")
    powod = _tekst(wylaczenie, "powod_wylaczenia")
    uwagi.append(f"Firma wykonuje czynność wyłączoną ze zwolnienia ({powod}) od {dzien:%d.%m.%Y}.")
    # Wyłączenie z wcześniejszym dniem wygrywa z przekroczeniem limitu, a przy tym samym dniu zostaje limit.
    if dzien_utraty is None or dzien < dzien_utraty:
        return True, False, dzien, None
    return True, zwolnienie, dzien_utraty, czynnosc


def _miesiace(czynnosci: tuple[Czynnosc, ...], rok: int, na_dzien: date) -> tuple[SprzedazMiesiaca, ...]:
    # Miesiące idą do miesiąca ostatniej wczytanej czynności, ale nie krócej niż do dnia badania.
    koniec = na_dzien.month
    if czynnosci:
        koniec = max(koniec, max(czynnosc.dzien.month for czynnosc in czynnosci))
    wynik: list[SprzedazMiesiaca] = []
    for miesiac in range(1, koniec + 1):
        wartosc = sum(
            (
                czynnosc.wartosc_bez_podatku
                for czynnosc in czynnosci
                if czynnosc.dzien.month == miesiac and _wlicza(czynnosc.rodzaj, czynnosc.dzien)
            ),
            Decimal(0),
        )
        wynik.append(SprzedazMiesiaca(Okres.miesiac(rok, miesiac), wartosc))
    return tuple(wynik)


def limit_zwolnienia(k: Kontekst, p: PokazLimit) -> StanLimitu:
    rok = p.rok
    wpis = _rozpoczecie(k)
    if wpis is None:
        raise Odmowa(
            kod="vat.brak_pierwszej_czynnosci",
            komunikat="Nie wiadomo, kiedy firma zaczęła sprzedawać.",
            co_dalej="Wpisz dzień pierwszej sprzedaży.",
            pole="rok",
        )
    pierwsza = _pierwsza_czynnosc(wpis)
    biezacy = czynnosci_roku(k, rok)
    poprzedni = czynnosci_roku(k, rok - 1)
    if not _znany_poczatek(pierwsza, rok - 1, poprzedni, czynnosci_roku(k, rok - 2)):
        raise Odmowa(
            kod="vat.brak_sprzedazy_poprzedniego_roku",
            komunikat="Nie wiadomo, jaka była sprzedaż w poprzednim roku.",
            co_dalej="Wpisz sprzedaż bez VAT za poprzedni rok.",
            pole="rok",
        )
    if not _znany_poczatek(pierwsza, rok, biezacy, poprzedni):
        raise Odmowa(
            kod="vat.brak_sprzedazy_sprzed_programu",
            komunikat="Program nie zna sprzedaży z początku tego roku.",
            co_dalej="Wpisz sprzedaż bez VAT od 1 stycznia do dnia rozpoczęcia pracy z programem, także zero.",
            pole="rok",
        )

    na_dzien = _na_dzien(k, rok, biezacy)
    cechy = _cechy_limitu(k, rok)
    wszystkie = _do_dnia((*poprzedni.czynnosci, *biezacy.czynnosci), na_dzien)
    if pierwsza is not None and pierwsza.year == rok:
        czynnosci_regulu = _do_dnia(biezacy.czynnosci, na_dzien)
        obliczenie = policz(
            WYBOR_ZWOLNIENIE_ROZPOCZECIE,
            DaneRozpoczecia(pierwsza, czynnosci_regulu),
            cechy=cechy,
            na_dzien=na_dzien,
            przepisy=k.przepisy,
        )
        limit = _kwota(obliczenie, "limit_proporcjonalny_grosze")
    elif pierwsza is not None and pierwsza.year == rok - 1:
        czynnosci_regulu = wszystkie
        obliczenie = policz(
            WYBOR_ZWOLNIENIE_DRUGI_ROK,
            DaneDrugiegoRoku(pierwsza, czynnosci_regulu),
            cechy=cechy,
            na_dzien=na_dzien,
            przepisy=k.przepisy,
        )
        limit = _limit_przepisu(k, rok)
    else:
        czynnosci_regulu = wszystkie
        obliczenie = policz(
            WYBOR_ZWOLNIENIE_LIMIT,
            DaneLimitu(czynnosci_regulu),
            cechy=cechy,
            na_dzien=na_dzien,
            przepisy=k.przepisy,
        )
        limit = _limit_przepisu(k, rok)

    przekraczajaca = _czynnosc_przekraczajaca(obliczenie, czynnosci_regulu)
    if przekraczajaca is not None and przekraczajaca.id.startswith(_PREFIKS_SUMY):
        raise Odmowa(
            kod="vat.utrata_w_sumie",
            komunikat="Limit przekroczono w okresie wpisanym jedną kwotą.",
            co_dalej="Cofnij tę kwotę i wpisz sprzedaż z datami.",
            pole="rok",
        )
    zwolnienie = _bool(obliczenie, "zwolnienie")
    dzien_utraty = _dzien_utraty(obliczenie, przekraczajaca, zwolnienie, rok)
    uwagi: list[str] = list(biezacy.uwagi)
    sprawdzone, zwolnienie, dzien_utraty, przekraczajaca = _wylaczenia_limitu(
        k, rok, na_dzien, cechy, zwolnienie, dzien_utraty, przekraczajaca, uwagi
    )
    for czynnosc in biezacy.czynnosci:
        if czynnosc.id.startswith(_PREFIKS_SUMY):
            uwagi.append(_UWAGA_SUMA.format(f"{czynnosc.dzien:%d.%m.%Y}"))

    return StanLimitu(
        rok=rok,
        obliczenie=obliczenie,
        zwolnienie=zwolnienie,
        dzien_utraty=dzien_utraty,
        czynnosc=przekraczajaca,
        wartosc_sprzedazy=_kwota_albo_none(obliczenie, "wartosc_sprzedazy"),
        limit=limit,
        miesiace=_miesiace(biezacy.czynnosci, rok, na_dzien),
        wylaczenia_sprawdzone=sprawdzone,
        uwagi=tuple(uwagi),
    )


# --- Powrót ------------------------------------------------------------------------------------


def _przyczyna_utraty(k: Kontekst, dzien: date) -> Przyczyna:
    wpisy = [
        wpis
        for wpis in usluga_zapisy.oswiadczenia(k, RODZAJ_PRZYCZYNA, Okres(dzien, dzien))
        if wpis.kod == KOD_UTRATA
    ]
    if not wpisy:
        raise Odmowa(
            kod="vat.brak_przyczyny_utraty",
            komunikat="Nie wiadomo, dlaczego firma straciła zwolnienie.",
            co_dalej="Zaznacz: limit, rezygnacja albo sprzedaż wyłączona ze zwolnienia.",
            pole="dzien",
        )
    return Przyczyna[wpisy[-1].wartosc]


def _suma_wliczanych(czynnosci: tuple[Czynnosc, ...]) -> Decimal:
    return sum(
        (czynnosc.wartosc_bez_podatku for czynnosc in czynnosci if _wlicza(czynnosc.rodzaj, czynnosc.dzien)),
        Decimal(0),
    )


def _sprzedaz_roku_znana(k: Kontekst, rok: int) -> Decimal | None:
    # Sprzedaż roku jest znana tylko wtedy, gdy rok ma dane i jego początek jest pewny albo suma jest wpisana jedną
    # kwotą. Inaczej brakująca część roku zaniża wynik, więc zwracamy `None`, a wołający pokazuje, że kwota nieznana.
    try:
        biezacy = czynnosci_roku(k, rok)
        poprzedni = czynnosci_roku(k, rok - 1)
    except Odmowa:
        return None
    if not biezacy.czynnosci:
        return None
    wpis = _rozpoczecie(k)
    pierwsza = None if wpis is None else _pierwsza_czynnosc(wpis)
    if not _ma_sume(biezacy) and not _znany_poczatek(pierwsza, rok, biezacy, poprzedni):
        return None
    return _suma_wliczanych(biezacy.czynnosci)


def _kwota_tekst(kwota: Decimal) -> str:
    return f"{kwota:,.2f}".replace(",", " ").replace(".", ",")


def _poczatek_czynnosci(k: Kontekst, profil: ProfilVat) -> date:
    # Zmiana profilu, np. na kwartały, otwiera nowe okno bez zmiany statusu. Dzień utraty zwolnienia to więc początek
    # ciągu okien czynnych, a nie początek okna, w którym leży dzień badania.
    poczatek = profil.od
    while True:
        wczesniej = usluga_firma.profil_vat_na_dzien(k, poczatek - timedelta(days=1))
        if wczesniej is None or wczesniej.status is not StatusRejestracji.CZYNNY:
            return poczatek
        poczatek = wczesniej.od


def powrot(k: Kontekst, p: PokazPowrot) -> StanPowrotu:
    profil = usluga_firma.profil_vat_na_dzien(k, p.dzien)
    if profil is None or profil.status is not StatusRejestracji.CZYNNY:
        # Firma zwolniona nie wraca do zwolnienia, więc reguła odmawia przed odczytem dnia utraty.
        raise Odmowa(
            kod=BRAK_POWROT_ZWOLNIONY.kod,
            komunikat=BRAK_POWROT_ZWOLNIONY.komunikat,
            co_dalej=BRAK_POWROT_ZWOLNIONY.co_dalej,
            pole=None,
        )
    utrata = _poczatek_czynnosci(k, profil)
    przyczyna = _przyczyna_utraty(k, utrata)
    wpis = _rozpoczecie(k)
    pierwsza = None
    if wpis is not None and wpis.kod == _KOD_DZIEN and wpis.od.year == utrata.year:
        pierwsza = wpis.od
    sprzedaz = _sprzedaz_roku_znana(k, 2025) if utrata.year == 2025 else None
    cechy = k.firma.na_dzien(p.dzien)

    czekanie = policz(
        WYBOR_POWROT_DO_ZWOLNIENIA,
        DanePowrotu(
            dzien_utraty=utrata,
            przyczyna=przyczyna,
            sprzedaz_roku_utraty=sprzedaz,
            pierwsza_czynnosc=pierwsza,
        ),
        cechy=cechy,
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )
    wylaczenie = policz(
        WYBOR_WYLACZENIE_ZE_ZWOLNIENIA,
        _wylaczenia(k, p.dzien.year),
        cechy=cechy,
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )

    rok_poprzedni = p.dzien.year - 1
    uwagi: list[str] = []
    # Przeszkody to warunki, których nie wolno pominąć w zdaniu wyniku: wyłączenie ze zwolnienia, nieznana sprzedaż
    # poprzedniego roku albo sprzedaż ponad limit.
    przeszkody: list[str] = []
    if not _bool(wylaczenie, "zwolnienie_dostepne"):
        przeszkody.append(f"firma wykonuje czynność wyłączoną ze zwolnienia ({_tekst(wylaczenie, 'powod_wylaczenia')})")
    suma_poprzedni = _sprzedaz_roku_znana(k, rok_poprzedni)
    if suma_poprzedni is None:
        uwagi.append(f"Powrót wymaga też sprzedaży za {rok_poprzedni} r. w limicie. Wpisz ją, bo nie jest znana.")
        przeszkody.append(f"nie wiadomo, jaka była sprzedaż za {rok_poprzedni} r.")
    else:
        uwagi.append(
            f"Powrót wymaga też sprzedaży za {rok_poprzedni} r. w limicie: {_kwota_tekst(suma_poprzedni)} zł."
        )
        # Próg 240 000 zł obowiązuje od 2026 r. i dotyczy też sprzedaży z 2025 r. (DU/2025/896 art. 2).
        if suma_poprzedni > _limit_przepisu(k, 2026):
            przeszkody.append(f"sprzedaż za {rok_poprzedni} r. przekroczyła limit")
    return StanPowrotu(
        czekanie=czekanie, wylaczenie=wylaczenie, uwagi=tuple(uwagi), przeszkody=tuple(przeszkody)
    )


# --- Zapisy ------------------------------------------------------------------------------------


def _nie_z_przyszlosci(k: Kontekst, dzien: date, pole: str) -> None:
    if dzien > k.zegar.dzis():
        raise Odmowa(
            kod="vat.sprzedaz_z_przyszlosci",
            komunikat="Sprzedaż ma datę późniejszą niż dzisiaj.",
            co_dalej="Popraw datę.",
            pole=pole,
        )


def _id_polecenia(k: Kontekst) -> str:
    if k.id_polecenia is None:
        raise ValueError("Zapis sprzedaży bez id polecenia to błąd programu: kod kwoty ma zawierać numer polecenia.")
    return k.id_polecenia


def sprzedaz_bez_faktur_zapisz(k: Kontekst, s: SprzedazBezFaktur) -> Zapisane:
    _nie_z_przyszlosci(k, s.dzien, "dzien")
    kwota = s.kwota
    zrodlo = _UZYTKOWNIK
    if s.powiazany_zaniza:
        wynik = policz(
            WYBOR_WARTOSC_DO_LIMITU,
            DaneWartosci(wartosc=s.kwota, powiazany_zaniza=True, wartosc_rynkowa=s.wartosc_rynkowa),
            cechy=k.firma.na_dzien(s.dzien),
            na_dzien=s.dzien,
            przepisy=k.przepisy,
        )
        kwota = _kwota(wynik, "wartosc_do_limitu")
        zrodlo = f"cena: {s.kwota}; wartosc rynkowa: {s.wartosc_rynkowa}; do limitu: {kwota}"
    kod = f"{s.rodzaj.name}:{_id_polecenia(k)}"
    kwota_id = usluga_zapisy.wpisz_kwote(k, _RODZAJ_BEZ_FAKTUR, kod, Okres(s.dzien, s.dzien), kwota, zrodlo)
    return Zapisane(id=kwota_id)


def sprzedaz_roku_zapisz(k: Kontekst, s: SprzedazRoku) -> Zapisane:
    do = s.do if s.do is not None else date(s.rok, 12, 31)
    if do.year != s.rok:
        raise Odmowa(
            kod="vat.sprzedaz_roku_inny_rok",
            komunikat="Koniec sumy wypada poza wpisanym rokiem.",
            co_dalej="Wpisz koniec w tym samym roku albo zostaw puste.",
            pole="do",
        )
    _nie_z_przyszlosci(k, do, "do")
    for zapisana in usluga_zapisy.kwoty_wpisane(k, _RODZAJ_SUMY, Okres.rok(s.rok)):
        if zapisana.okres.do != do:
            raise Odmowa(
                kod="vat.suma_roku_jest",
                komunikat="Suma sprzedaży za ten rok jest już zapisana.",
                co_dalej="Najpierw cofnij poprzednią sumę.",
                pole="rok",
            )
    kwota_id = usluga_zapisy.wpisz_kwote(
        k, _RODZAJ_SUMY, _KOD_SUMY, Okres(date(s.rok, 1, 1), do), s.kwota, _UZYTKOWNIK
    )
    return Zapisane(id=kwota_id)


def rozpoczecie_zapisz(k: Kontekst, p: PierwszaCzynnosc) -> Zapisane:
    dzis = k.zegar.dzis()
    if p.dzien is None:
        # Sprzedaż przed pierwszym dniem programu zapisuje się na 1 stycznia bieżącego roku.
        kod = _KOD_WCZESNIEJ
        okres = Okres(date(dzis.year, 1, 1), date(dzis.year, 1, 1))
    else:
        _nie_z_przyszlosci(k, p.dzien, "dzien")
        kod = _KOD_DZIEN
        okres = Okres(p.dzien, p.dzien)
    oswiadczenie_id = usluga_zapisy.zapisz_oswiadczenie(k, _RODZAJ_ROZPOCZECIA, kod, okres, kod, None)
    return Zapisane(id=oswiadczenie_id)


def _zrodlo_sprzedazy(zrodlo: str) -> tuple[int | None, int | None, str | None]:
    # Źródło to `faktura:<id>` albo `wpis:<id>:<pole>`. Inny tekst nie wskazuje żadnej sprzedaży.
    czesci = zrodlo.split(":")
    try:
        if len(czesci) == 2 and czesci[0] == "faktura":
            return int(czesci[1]), None, None
        if len(czesci) == 3 and czesci[0] == "wpis":
            return None, int(czesci[1]), czesci[2]
    except ValueError:
        pass
    raise Odmowa(
        kod="vat.brak_sprzedazy_do_oznaczenia",
        komunikat="Nie ma takiej sprzedaży.",
        co_dalej="Wybierz sprzedaż z listy.",
        pole="zrodlo",
    )


def sprzedaz_oznacz(k: Kontekst, o: OznaczSprzedaz) -> Zapisane:
    faktura_id, wpis_id, pole = _zrodlo_sprzedazy(o.zrodlo)
    if faktura_id is not None and not faktury_odczyt.jest_wystawiona(k, faktura_id):
        raise Odmowa(
            kod="vat.brak_sprzedazy_do_oznaczenia",
            komunikat="Nie ma takiej sprzedaży.",
            co_dalej="Wybierz sprzedaż z listy.",
            pole="zrodlo",
        )
    if wpis_id is not None and pole is not None and not baza_limit.wpis_ma_pole(k.conn, wpis_id, pole):
        raise Odmowa(
            kod="vat.brak_sprzedazy_do_oznaczenia",
            komunikat="Nie ma takiej sprzedaży.",
            co_dalej="Wybierz sprzedaż z listy.",
            pole="zrodlo",
        )
    oznaczenie_id = baza_limit.zapisz_oznaczenie(
        k.conn,
        faktura_id=faktura_id,
        wpis_id=wpis_id,
        pole=pole,
        rodzaj=o.rodzaj,
        teraz=k.zegar.teraz(),
    )
    dziennik.zapisz(k, "vat.sprzedaz_oznacz", "vat_sprzedaz_rodzaj", oznaczenie_id, None, o)
    return Zapisane(id=oznaczenie_id)


def sprzedaz_oznaczenie_cofnij(k: Kontekst, c: CofnijOznaczenie) -> Zapisane:
    if not baza_limit.oznaczenie_czynne(k.conn, c.oznaczenie_id):
        raise Odmowa(
            kod="vat.brak_sprzedazy_do_oznaczenia",
            komunikat="Nie ma takiej sprzedaży.",
            co_dalej="Wybierz sprzedaż z listy.",
            pole="oznaczenie_id",
        )
    cofniecie_id = cofnij(k.conn, "vat_sprzedaz_rodzaj", c.oznaczenie_id, powod=c.powod, teraz=k.zegar.teraz())
    dziennik.zapisz(k, "vat.sprzedaz_oznaczenie_cofnij", "vat_sprzedaz_rodzaj", cofniecie_id, None, c, powod=c.powod)
    return Zapisane(id=cofniecie_id)
