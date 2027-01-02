"""Operacje nieobecności: przerwy, zasiłki, dzień wypłaty, wniosek o wyrównanie i cofnięcia.

Formularz ma płaskie pola, bo framework nie czyta zagnieżdżonych poleceń. Płatnik i podstawa składają się tutaj.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Never

from eliczydlo.moduly.place.dane_choroba import PolecenieChoroby
from eliczydlo.moduly.place.dane_macierzynski import PolecenieMacierzynskiego, RodzajMacierzynskiego, Wniosek30a
from eliczydlo.moduly.place.dane_nieobecnosci import KodNieobecnosci, PrzyczynaChoroby, RodzajOpieki
from eliczydlo.moduly.place.dane_opieka import PolecenieOpieki, WykorzystaneDni
from eliczydlo.moduly.place.dane_platnik import DaneWyplacajacego
from eliczydlo.moduly.place.dane_podstawa_zasilku import UzupelnieniePodstawy
from eliczydlo.moduly.place.usluga_nieobecnosci import (
    CofnijNieobecnosc,
    CofnijWniosek,
    DodajPrzerwe,
    OznaczWyplate,
    WynikZapisuNieobecnosci,
    ZapiszChorobe,
    ZapiszMacierzynski,
    ZapiszOpieke,
    ZlozWniosek,
    cofnij_nieobecnosc,
    cofnij_wniosek_wyrownania,
    dodaj_przerwe,
    oznacz_wyplate_recznie,
    zapisz_chorobe,
    zapisz_macierzynski,
    zapisz_opieke,
    zloz_wniosek_wyrownania,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, WynikKarta, Skutek


class KodPrzerwy(Enum):
    """Kody przerw bez świadczenia. Formularz pokazuje tylko je, bo zasiłki mają własne formularze."""

    K111 = "111"
    K121 = "121"
    K122 = "122"
    K131 = "131"
    K151 = "151"
    K152 = "152"


@dataclass(frozen=True, slots=True)
class FormaPrzerwy:
    umowa_id: int
    kod: KodPrzerwy
    od: date
    do: date


@dataclass(frozen=True, slots=True)
class FormaChoroby:
    umowa_id: int
    od: date
    do: date
    przyczyna: PrzyczynaChoroby
    bez_wyczekiwania: bool
    zasilek_trwa_z_poprzedniego_roku: bool | None
    dni_okresu_zasilkowego: int
    dni_bez_prawa: int
    wynagrodzenie_pelnego_miesiaca: Decimal | None
    minimalne_ma_zastosowanie: bool | None
    stawka_zakladowa: Decimal | None
    po_ustaniu: bool
    zus_od_poprzedniego_roku: bool
    liczba_ubezpieczonych: int | None
    lista_id: int | None


@dataclass(frozen=True, slots=True)
class FormaMacierzynskiego:
    umowa_id: int
    rodzaj: RodzajMacierzynskiego
    od: date
    do: date
    zlozono: date | None
    porod: date | None
    rodzicielski_w_pierwszym_roku: bool
    wymiar_pracy: Decimal
    zasilek_bezrobotnej: Decimal | None
    ojciec_a_matka_nieubezpieczona: bool
    wynagrodzenie_pelnego_miesiaca: Decimal | None
    minimalne_ma_zastosowanie: bool | None
    po_ustaniu: bool
    zus_od_poprzedniego_roku: bool
    liczba_ubezpieczonych: int | None
    lista_id: int | None


@dataclass(frozen=True, slots=True)
class FormaOpieki:
    umowa_id: int
    rodzaj: RodzajOpieki
    od: date
    do: date
    urodzenie_dziecka: date | None
    inni_moga_zapewnic_opieke: bool
    dni_dzieci: int
    dni_niepelnosprawne: int
    dni_inni: int
    wynagrodzenie_pelnego_miesiaca: Decimal | None
    minimalne_ma_zastosowanie: bool | None
    po_ustaniu: bool
    zus_od_poprzedniego_roku: bool
    liczba_ubezpieczonych: int | None
    lista_id: int | None


@dataclass(frozen=True, slots=True)
class FormaWyplaty:
    nieobecnosc_id: int
    dzien: date


@dataclass(frozen=True, slots=True)
class FormaCofniecia:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class FormaWniosku:
    umowa_id: int
    porod: date
    zlozono: date
    miesiac_od: date
    lista_id: int | None
    rodzicielski_poza_firma: bool


_ETYKIETY_RODZAJU_PRZERWY: dict[KodPrzerwy, str] = {
    KodPrzerwy.K111: "111 Urlop bezpłatny",
    KodPrzerwy.K121: "121 Urlop wychowawczy",
    KodPrzerwy.K122: "122 Urlop wychowawczy w części",
    KodPrzerwy.K131: "131 Tymczasowy areszt albo kara pozbawienia wolności",
    KodPrzerwy.K151: "151 Nieusprawiedliwiona nieobecność",
    KodPrzerwy.K152: "152 Usprawiedliwiona nieobecność z Kodeksu pracy",
}
_ETYKIETY_PRZYCZYNY: dict[PrzyczynaChoroby, str] = {
    PrzyczynaChoroby.CHOROBA: "Choroba",
    PrzyczynaChoroby.CIAZA: "Ciąża",
    PrzyczynaChoroby.DAWCA: "Dawca komórek, tkanek i narządów",
    PrzyczynaChoroby.WYPADEK_W_DRODZE: "Wypadek w drodze do pracy albo z pracy",
    PrzyczynaChoroby.WYPADEK_PRZY_PRACY: "Wypadek przy pracy",
    PrzyczynaChoroby.GRUZLICA: "Gruźlica",
}


def _platnik(
    po_ustaniu: bool, zus_od_poprzedniego_roku: bool, liczba_ubezpieczonych: int | None
) -> DaneWyplacajacego:
    return DaneWyplacajacego(
        po_ustaniu=po_ustaniu,
        zus_od_poprzedniego_roku=zus_od_poprzedniego_roku,
        liczba_ubezpieczonych=liczba_ubezpieczonych,
    )


def _podstawa(wynagrodzenie: Decimal | None, minimalne: bool | None) -> UzupelnieniePodstawy:
    # Formularz nie ma list płac, więc podstawę daje wpisane wynagrodzenie za pełny miesiąc.
    return UzupelnieniePodstawy(
        miesiace=(),
        wynagrodzenie_pelnego_miesiaca=wynagrodzenie,
        kwartalne=None,
        roczne=None,
        minimalne_ma_zastosowanie=minimalne,
    )


def _przerwy(k: Kontekst, f: FormaPrzerwy) -> tuple[int, ...]:
    return dodaj_przerwe(k, DodajPrzerwe(umowa_id=f.umowa_id, kod=KodNieobecnosci(f.kod.value), okres=Okres(f.od, f.do)))


def _choroba(k: Kontekst, f: FormaChoroby) -> WynikZapisuNieobecnosci:
    polecenie = PolecenieChoroby(
        umowa_id=f.umowa_id,
        okres=Okres(f.od, f.do),
        przyczyna=f.przyczyna,
        bez_wyczekiwania=f.bez_wyczekiwania,
        zasilek_trwa_z_poprzedniego_roku=f.zasilek_trwa_z_poprzedniego_roku,
        dni_okresu_zasilkowego=f.dni_okresu_zasilkowego,
        dni_bez_prawa=f.dni_bez_prawa,
        stawka_zakladowa=f.stawka_zakladowa,
        podstawa=_podstawa(f.wynagrodzenie_pelnego_miesiaca, f.minimalne_ma_zastosowanie),
    )
    wyplacajacy = _platnik(f.po_ustaniu, f.zus_od_poprzedniego_roku, f.liczba_ubezpieczonych)
    return zapisz_chorobe(k, ZapiszChorobe(polecenie=polecenie, wyplacajacy=wyplacajacy, lista_id=f.lista_id))


def _macierzynski(k: Kontekst, f: FormaMacierzynskiego) -> WynikZapisuNieobecnosci:
    wniosek = None if f.zlozono is None or f.porod is None else Wniosek30a(zlozono=f.zlozono, porod=f.porod)
    polecenie = PolecenieMacierzynskiego(
        umowa_id=f.umowa_id,
        rodzaj=f.rodzaj,
        okres=Okres(f.od, f.do),
        wniosek=wniosek,
        rodzicielski_w_pierwszym_roku=f.rodzicielski_w_pierwszym_roku,
        wymiar_pracy=f.wymiar_pracy,
        zasilek_bezrobotnej=f.zasilek_bezrobotnej,
        ojciec_a_matka_nieubezpieczona=f.ojciec_a_matka_nieubezpieczona,
        podstawa=_podstawa(f.wynagrodzenie_pelnego_miesiaca, f.minimalne_ma_zastosowanie),
    )
    wyplacajacy = _platnik(f.po_ustaniu, f.zus_od_poprzedniego_roku, f.liczba_ubezpieczonych)
    return zapisz_macierzynski(k, ZapiszMacierzynski(polecenie=polecenie, wyplacajacy=wyplacajacy, lista_id=f.lista_id))


def _opieka(k: Kontekst, f: FormaOpieki) -> WynikZapisuNieobecnosci:
    polecenie = PolecenieOpieki(
        umowa_id=f.umowa_id,
        rodzaj=f.rodzaj,
        okres=Okres(f.od, f.do),
        urodzenie_dziecka=f.urodzenie_dziecka,
        inni_moga_zapewnic_opieke=f.inni_moga_zapewnic_opieke,
        dni_u_innych=WykorzystaneDni(dzieci=f.dni_dzieci, niepelnosprawne=f.dni_niepelnosprawne, inni=f.dni_inni),
        podstawa=_podstawa(f.wynagrodzenie_pelnego_miesiaca, f.minimalne_ma_zastosowanie),
    )
    wyplacajacy = _platnik(f.po_ustaniu, f.zus_od_poprzedniego_roku, f.liczba_ubezpieczonych)
    return zapisz_opieke(k, ZapiszOpieke(polecenie=polecenie, wyplacajacy=wyplacajacy, lista_id=f.lista_id))


def _wyplata(k: Kontekst, f: FormaWyplaty) -> None:
    oznacz_wyplate_recznie(k, OznaczWyplate(nieobecnosc_id=f.nieobecnosc_id, dzien=f.dzien))


def _cofnij(k: Kontekst, f: FormaCofniecia) -> int:
    return cofnij_nieobecnosc(k, CofnijNieobecnosc(id=f.id, powod=f.powod))


def _cofnij_wniosek(k: Kontekst, f: FormaCofniecia) -> int:
    return cofnij_wniosek_wyrownania(k, CofnijWniosek(id=f.id, powod=f.powod))


def _wniosek(k: Kontekst, f: FormaWniosku) -> int:
    return zloz_wniosek_wyrownania(
        k,
        ZlozWniosek(
            umowa_id=f.umowa_id,
            porod=f.porod,
            zlozono=f.zlozono,
            miesiac=Okres.miesiac(f.miesiac_od.year, f.miesiac_od.month),
            lista_id=f.lista_id,
            rodzicielski_poza_firma=f.rodzicielski_poza_firma,
        ),
    )


def _zdanie_zapisu(w: WynikZapisuNieobecnosci) -> str:
    return f"Zapisano {len(w.wiersze) + len(w.wynagrodzenia_331)} wierszy, kwota do wypłaty {w.kwota} zł."


def _zdanie_przerw(w: tuple[int, ...]) -> str:
    return f"Zapisano {len(w)} wierszy przerwy."


def _zdanie_wiersza(w: int) -> str:
    return f"Zapisano wpis {w}."


def _zdanie_wyplaty(_: None) -> str:
    return "Zapisano dzień wypłaty."


_POLA_PODSTAWY: tuple[PoleWejscia, ...] = (
    PoleWejscia(
        nazwa="wynagrodzenie_pelnego_miesiaca",
        etykieta="Wynagrodzenie za pełny miesiąc",
        podpowiedz="Bez list płac podstawa liczy się z tej kwoty.",
        nieobowiazkowe=True,
    ),
    PoleWejscia(
        nazwa="minimalne_ma_zastosowanie",
        etykieta="Minimalne wynagrodzenie ma zastosowanie",
        nieobowiazkowe=True,
    ),
)

_POLA_WYPLACAJACEGO: tuple[PoleWejscia, ...] = (
    PoleWejscia(nazwa="po_ustaniu", etykieta="Zasiłek po ustaniu tytułu ubezpieczenia"),
    PoleWejscia(nazwa="zus_od_poprzedniego_roku", etykieta="ZUS wypłaca zasiłek trwający z poprzedniego roku"),
    PoleWejscia(
        nazwa="liczba_ubezpieczonych",
        etykieta="Liczba ubezpieczonych",
        podpowiedz="Zostaw puste, a program policzy ją z umów i osób.",
        nieobowiazkowe=True,
    ),
    PoleWejscia(nazwa="lista_id", etykieta="Numer roboczej listy płac", nieobowiazkowe=True),
)

_POLA_OKRESU: tuple[PoleWejscia, ...] = (
    PoleWejscia(nazwa="umowa_id", etykieta="Numer umowy"),
    PoleWejscia(nazwa="od", etykieta="Pierwszy dzień"),
    PoleWejscia(nazwa="do", etykieta="Ostatni dzień"),
)

type OperacjaNieobecnosci = (
    Operacja[FormaPrzerwy, tuple[int, ...], Never, Never]
    | Operacja[FormaChoroby, WynikZapisuNieobecnosci, Never, Never]
    | Operacja[FormaMacierzynskiego, WynikZapisuNieobecnosci, Never, Never]
    | Operacja[FormaOpieki, WynikZapisuNieobecnosci, Never, Never]
    | Operacja[FormaWyplaty, None, Never, Never]
    | Operacja[FormaCofniecia, int, Never, Never]
    | Operacja[FormaWniosku, int, Never, Never]
)

OPERACJE_NIEOBECNOSCI: tuple[OperacjaNieobecnosci, ...] = (
    Operacja(
        klucz="place.dodaj_przerwe",
        nazwa="Przerwa w zatrudnieniu",
        opis="Zapisuje przerwę bez świadczenia, po jednym wierszu na każdy miesiąc. Nic nie wysyła.",
        skutek=Skutek.ZAPIS,
        polecenie=FormaPrzerwy,
        wykonaj=_przerwy,
        pola=(
            PoleWejscia(nazwa="umowa_id", etykieta="Numer umowy"),
            PoleWejscia(nazwa="kod", etykieta="Rodzaj przerwy", nazwy=tuple(_ETYKIETY_RODZAJU_PRZERWY.items())),
            PoleWejscia(nazwa="od", etykieta="Pierwszy dzień"),
            PoleWejscia(nazwa="do", etykieta="Ostatni dzień"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_przerw),
        cofniecie="place.cofnij_nieobecnosc",
        ekran="/place/nieobecnosci",
    ),
    Operacja(
        klucz="place.zapisz_chorobe",
        nazwa="Zasiłek chorobowy",
        opis="Liczy i zapisuje wynagrodzenie chorobowe i zasiłek za niezdolność do pracy. Nic nie wysyła.",
        skutek=Skutek.ZAPIS,
        polecenie=FormaChoroby,
        wykonaj=_choroba,
        pola=(
            *_POLA_OKRESU,
            PoleWejscia(nazwa="przyczyna", etykieta="Przyczyna niezdolności", nazwy=tuple(_ETYKIETY_PRZYCZYNY.items())),
            PoleWejscia(nazwa="bez_wyczekiwania", etykieta="Bez wyczekiwania"),
            PoleWejscia(
                nazwa="zasilek_trwa_z_poprzedniego_roku",
                etykieta="Zasiłek trwa z poprzedniego roku",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="dni_okresu_zasilkowego", etykieta="Dni wykorzystanego okresu zasiłkowego"),
            PoleWejscia(nazwa="dni_bez_prawa", etykieta="Dni bez prawa do zasiłku"),
            PoleWejscia(nazwa="stawka_zakladowa", etykieta="Stawka z przepisów zakładowych", nieobowiazkowe=True),
            *_POLA_PODSTAWY,
            *_POLA_WYPLACAJACEGO,
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="place.cofnij_nieobecnosc",
        ekran="/place/nieobecnosci",
    ),
    Operacja(
        klucz="place.zapisz_macierzynski",
        nazwa="Zasiłek macierzyński",
        opis="Liczy i zapisuje zasiłek macierzyński, uzupełniający, ojcowski albo rodzicielski. Nic nie wysyła.",
        skutek=Skutek.ZAPIS,
        polecenie=FormaMacierzynskiego,
        wykonaj=_macierzynski,
        pola=(
            *_POLA_OKRESU,
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj urlopu", nazwy=tuple((r, r.name) for r in RodzajMacierzynskiego)),
            PoleWejscia(nazwa="zlozono", etykieta="Dzień złożenia wniosku", nieobowiazkowe=True),
            PoleWejscia(nazwa="porod", etykieta="Dzień porodu albo przyjęcia dziecka", nieobowiazkowe=True),
            PoleWejscia(nazwa="rodzicielski_w_pierwszym_roku", etykieta="Rodzicielski w pierwszym roku"),
            PoleWejscia(nazwa="wymiar_pracy", etykieta="Wymiar pracy w czasie urlopu"),
            PoleWejscia(nazwa="zasilek_bezrobotnej", etykieta="Zasiłek dla bezrobotnych", nieobowiazkowe=True),
            PoleWejscia(nazwa="ojciec_a_matka_nieubezpieczona", etykieta="Matka nieubezpieczona, ojciec ubezpieczony"),
            *_POLA_PODSTAWY,
            *_POLA_WYPLACAJACEGO,
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="place.cofnij_nieobecnosc",
        ekran="/place/nieobecnosci",
    ),
    Operacja(
        klucz="place.zapisz_opieke",
        nazwa="Zasiłek opiekuńczy",
        opis="Liczy i zapisuje zasiłek opiekuńczy za miesiąc opieki. Nic nie wysyła.",
        skutek=Skutek.ZAPIS,
        polecenie=FormaOpieki,
        wykonaj=_opieka,
        pola=(
            *_POLA_OKRESU,
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj opieki", nazwy=tuple((r, r.name) for r in RodzajOpieki)),
            PoleWejscia(nazwa="urodzenie_dziecka", etykieta="Dzień urodzenia dziecka", nieobowiazkowe=True),
            PoleWejscia(nazwa="inni_moga_zapewnic_opieke", etykieta="Inni mogą zapewnić opiekę"),
            PoleWejscia(nazwa="dni_dzieci", etykieta="Dni już wykorzystane na dzieci w roku"),
            PoleWejscia(nazwa="dni_niepelnosprawne", etykieta="Dni już wykorzystane na niepełnosprawne w roku"),
            PoleWejscia(nazwa="dni_inni", etykieta="Dni już wykorzystane na innych w roku"),
            *_POLA_PODSTAWY,
            *_POLA_WYPLACAJACEGO,
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="place.cofnij_nieobecnosc",
        ekran="/place/nieobecnosci",
    ),
    Operacja(
        klucz="place.oznacz_wyplate_zasilku",
        nazwa="Dzień wypłaty zasiłku",
        opis="Wpisuje dzień wypłaty zasiłku wypłaconego przez płatnika poza listą. Nic nie wysyła.",
        skutek=Skutek.ZAPIS,
        polecenie=FormaWyplaty,
        wykonaj=_wyplata,
        pola=(
            PoleWejscia(nazwa="nieobecnosc_id", etykieta="Numer wpisu zasiłku"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień wypłaty"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wyplaty),
        cofniecie="place.cofnij_nieobecnosc",
        ekran="/place/nieobecnosci",
    ),
    Operacja(
        klucz="place.cofnij_nieobecnosc",
        nazwa="Cofnij wpis nieobecności",
        opis="Cofa wskazany wpis, a zostaje ślad w postaci wiersza cofającego. Nic nie wysyła.",
        skutek=Skutek.ZAPIS,
        polecenie=FormaCofniecia,
        wykonaj=_cofnij,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Numer wpisu"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wiersza),
        cofniecie="place.cofnij_nieobecnosc",
        ekran="/place/nieobecnosci",
    ),
    Operacja(
        klucz="place.zloz_wniosek_wyrownania",
        nazwa="Wniosek o wyrównanie macierzyńskiego",
        opis="Zapisuje wiersz 315 za miesiąc i wniosek o wyrównanie do 100 procent. Nic nie wysyła.",
        skutek=Skutek.ZAPIS,
        polecenie=FormaWniosku,
        wykonaj=_wniosek,
        pola=(
            PoleWejscia(nazwa="umowa_id", etykieta="Numer umowy"),
            PoleWejscia(nazwa="porod", etykieta="Dzień porodu"),
            PoleWejscia(nazwa="zlozono", etykieta="Dzień złożenia wniosku"),
            PoleWejscia(nazwa="miesiac_od", etykieta="Miesiąc należności, dowolny dzień"),
            PoleWejscia(nazwa="lista_id", etykieta="Numer listy płac", nieobowiazkowe=True),
            PoleWejscia(nazwa="rodzicielski_poza_firma", etykieta="Rodzicielski poza firmą"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wiersza),
        cofniecie="place.cofnij_wniosek_wyrownania",
        ekran="/place/nieobecnosci",
    ),
    Operacja(
        klucz="place.cofnij_wniosek_wyrownania",
        nazwa="Cofnij wniosek o wyrównanie",
        opis="Cofa wniosek i wiersz 315 za jego miesiąc. Nic nie wysyła.",
        skutek=Skutek.ZAPIS,
        polecenie=FormaCofniecia,
        wykonaj=_cofnij_wniosek,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Numer wniosku"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wiersza),
        cofniecie="place.zloz_wniosek_wyrownania",
        ekran="/place/nieobecnosci",
    ),
)
