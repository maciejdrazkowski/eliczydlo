"""Reguły nieodpłatnych przekazań VAT (art. 7 ust. 2 do 4 i 7, art. 8 ust. 2 i 5 ustawy o VAT). Niczego nie zapisuje."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.vat.dane_przekazanie import DanePrzekazania, RodzajPrzekazania, WyborStawki
from eliczydlo.moduly.vat.podstawy import (
    VAT_7_2,
    VAT_7_4_1,
    VAT_7_4_2,
    VAT_7_7,
    VAT_8_2,
    VAT_8_5,
    VAT_29A_2,
    VAT_29A_5,
    VAT_113_1,
)
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Okno reguły z planu N11-1-8. Stawki i limity czytają się z wersji faktów w `vat.toml`.
OD_PRZEKAZANIA = date(2025, 1, 1)

# Kody odmów tej reguły i usługi przekazań (wskazanie cofnięcia).
KODY_ODMOW: tuple[str, ...] = (
    "vat.przekazanie_kwota",
    "vat.przekazanie_brak_odliczenia",
    "vat.prezent_brak_ceny",
    "vat.probka_brak_odpowiedzi",
    "vat.przekazanie_zwolniony",
    "vat.przekazanie_wskazanie",
    "vat.przekazanie_to_prezent",
)

_TOWARY = (
    RodzajPrzekazania.TOWAR_CELE_OSOBISTE,
    RodzajPrzekazania.TOWAR_DAROWIZNA,
    RodzajPrzekazania.PREZENT,
    RodzajPrzekazania.PROBKA,
    RodzajPrzekazania.UZYCIE_TOWARU,
)
_USLUGI = (RodzajPrzekazania.USLUGA_CELE_OSOBISTE, RodzajPrzekazania.USLUGA_INNA)


def _ma_prawo(d: DanePrzekazania) -> bool:
    # Bez prawa do odliczenia przekazanie towaru nie podlega opodatkowaniu (art. 7 ust. 2).
    return d.prawo_do_odliczenia is True


def _wymagana(wartosc: Decimal | None, pole: str) -> Decimal:
    # Brak wartości sprawdza `_sprawdz` przed oceną, więc tu brak oznacza błąd programu.
    if wartosc is None:
        raise ValueError(f"Przekazanie bez pola {pole} dotarło do reguły: błąd programu.")
    return wartosc


def _podstawa_przepis(d: DanePrzekazania) -> Podstawa:
    # Towar bierze cenę nabycia z art. 29a ust. 2, a usługa i użycie towaru z art. 8 ust. 2 pkt 1 koszt z art. 29a ust. 5.
    if d.rodzaj in _USLUGI or d.rodzaj is RodzajPrzekazania.UZYCIE_TOWARU:
        return VAT_29A_5
    return VAT_29A_2


def _sprawdz(d: DanePrzekazania) -> None:
    if d.podstawa <= 0:
        raise Odmowa(
            kod="vat.przekazanie_kwota",
            komunikat="Wartość musi być większa od zera.",
            co_dalej="Podaj cenę zakupu albo koszt bez VAT.",
            pole="podstawa",
            przepisy=(_podstawa_przepis(d),),
        )
    if d.rodzaj in _TOWARY and d.prawo_do_odliczenia is None:
        raise Odmowa(
            kod="vat.przekazanie_brak_odliczenia",
            komunikat="Nie wiadomo, czy przy zakupie można było odliczyć VAT.",
            co_dalej="Sprawdź fakturę zakupu i wybierz odpowiedź.",
            pole="prawo_do_odliczenia",
            przepisy=(VAT_7_2,),
        )
    if d.rodzaj is RodzajPrzekazania.PREZENT and d.cel_firmowy:
        # Prezent z ewidencji ocenia się sumą roku osoby, a prezent poza ewidencją ceną jednostkową.
        brak = d.suma_roku_osoby is None if d.w_ewidencji_osob else d.cena_jednostkowa is None
        if brak:
            raise Odmowa(
                kod="vat.prezent_brak_ceny",
                komunikat="Bez osoby albo ceny nie da się ocenić prezentu.",
                co_dalej="Podaj osobę albo cenę jednej sztuki.",
                pole="cena_jednostkowa",
                przepisy=(VAT_7_4_1,),
            )
    if d.rodzaj is RodzajPrzekazania.PROBKA and d.cel_firmowy and d.probka_spelnia_warunki is None:
        raise Odmowa(
            kod="vat.probka_brak_odpowiedzi",
            komunikat="Nie wiadomo, czy to próbka w rozumieniu ustawy.",
            co_dalej="Odpowiedz, czy służy promocji i ma niewielką ilość.",
            pole="probka_spelnia_warunki",
            przepisy=(VAT_7_7,),
        )


def _poza_limitem(r: Rachunek, d: DanePrzekazania) -> bool:
    # Prezent z ewidencji ma limit sumy roku osoby (art. 7 ust. 4 pkt 1), a pozostały limit ceny jednostkowej (pkt 2).
    if d.w_ewidencji_osob:
        limit = r.przepis("vat.prezent_limit_roczny_ewidencja", jako="limit_osoby")
        suma = r.dana(
            "suma_roku_osoby", "Suma prezentów osoby w roku", _wymagana(d.suma_roku_osoby, "suma_roku_osoby"), Jednostka.ZL,
        )
        return not r.porownaj("suma_w_limicie", "Suma roku w limicie", suma, Relacja.NIE_WIEKSZE, limit, (VAT_7_4_1,))
    limit = r.przepis("vat.prezent_limit_jednostkowy", jako="limit_ceny")
    cena = r.dana(
        "cena_jednostkowa", "Cena jednostkowa prezentu", _wymagana(d.cena_jednostkowa, "cena_jednostkowa"), Jednostka.ZL,
    )
    return not r.porownaj("cena_w_limicie", "Cena w limicie", cena, Relacja.NIE_WIEKSZE, limit, (VAT_7_4_2,))


def _opodatkowane(r: Rachunek, d: DanePrzekazania) -> bool:
    match d.rodzaj:
        case RodzajPrzekazania.TOWAR_CELE_OSOBISTE | RodzajPrzekazania.TOWAR_DAROWIZNA:
            return _ma_prawo(d)
        case RodzajPrzekazania.PREZENT:
            if not _ma_prawo(d):
                return False
            # Prezent bez celu firmowego jest darowizną, więc limitów nie stosuje się.
            if not d.cel_firmowy:
                return True
            return _poza_limitem(r, d)
        case RodzajPrzekazania.PROBKA:
            # Próbka na cele związane z działalnością nie podlega opodatkowaniu, gdy spełnia warunki art. 7 ust. 7.
            if d.cel_firmowy and d.probka_spelnia_warunki is True:
                return False
            return _ma_prawo(d)
        case RodzajPrzekazania.UZYCIE_TOWARU:
            # Użycie na cele związane z działalnością nie jest użyciem z art. 8 ust. 2 pkt 1, więc VAT nie powstaje.
            # Pojazd z odliczeniem według art. 86a ust. 1 nie podlega opodatkowaniu użycia (art. 8 ust. 5).
            return _ma_prawo(d) and not d.cel_firmowy and not d.pojazd_50
        case RodzajPrzekazania.USLUGA_CELE_OSOBISTE:
            return True
        case RodzajPrzekazania.USLUGA_INNA:
            return not d.cel_firmowy
        case _:
            assert_never(d.rodzaj)


def _stawka(r: Rachunek, stawka: WyborStawki) -> Kwota:
    match stawka:
        case WyborStawki.PODSTAWOWA:
            return r.przepis("vat.stawka_podstawowa", jako="stawka")
        case WyborStawki.OBNIZONA:
            return r.przepis("vat.stawka_obnizona_8", jako="stawka")
        case WyborStawki.OBNIZONA_DRUGA:
            return r.przepis("vat.stawka_obnizona_5", jako="stawka")
        case _:
            assert_never(stawka)


def _przepisy(d: DanePrzekazania) -> tuple[Podstawa, ...]:
    match d.rodzaj:
        case RodzajPrzekazania.USLUGA_CELE_OSOBISTE | RodzajPrzekazania.USLUGA_INNA:
            return (VAT_8_2, _podstawa_przepis(d))
        case RodzajPrzekazania.UZYCIE_TOWARU:
            return (VAT_7_2, VAT_8_2, VAT_8_5, _podstawa_przepis(d))
        case RodzajPrzekazania.PROBKA:
            return (VAT_7_7, _podstawa_przepis(d))
        case RodzajPrzekazania.PREZENT:
            return (VAT_7_2, VAT_7_4_1, _podstawa_przepis(d))
        case _:
            return (VAT_7_2, _podstawa_przepis(d))


def przekazanie(r: Rachunek, d: DanePrzekazania) -> Obliczenie:
    _sprawdz(d)
    opodatkowane = _opodatkowane(r, d)
    r.ustal(
        "opodatkowane",
        "Przekazanie podlega opodatkowaniu",
        opodatkowane,
        "Wynik oceny rodzaju przekazania, prawa do odliczenia i progów z art. 7 ust. 4.",
        _przepisy(d),
    )
    if not opodatkowane:
        return r.wynik(
            r.zero("podstawa", "Podstawa opodatkowania", "Przekazanie nie podlega opodatkowaniu.", _przepisy(d)),
            r.zero("podatek", "Podatek należny", "Przekazanie nie podlega opodatkowaniu.", _przepisy(d)),
        )
    stawka = _stawka(r, d.stawka)
    podstawa = r.dana("podstawa", "Podstawa opodatkowania", d.podstawa, Jednostka.ZL)
    surowy = r.iloczyn("podatek_surowy", "Podatek przed zaokrągleniem", podstawa, stawka, przepisy=(VAT_29A_2,))
    podatek = r.zaokraglij("podatek", "Podatek należny", surowy, Zaokraglenie.GROSZ_OD_POLOWY, (VAT_29A_2,))
    return r.wynik(podstawa, stawka, podatek)


WYBOR_PRZEKAZANIE = Wybor(
    klucz="vat.przekazanie",
    od=OD_PRZEKAZANIA,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=przekazanie, okno=Okno(OD_PRZEKAZANIA, None)),
        Brak(
            gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)),
            stan=Stan.NIE_DOTYCZY,
            kod="vat.przekazanie_zwolniony",
            komunikat="Firma zwolniona z VAT nie nalicza podatku od przekazania.",
            co_dalej="Zapisz przekazanie tylko w księdze.",
            okno=Okno(OD_PRZEKAZANIA, None),
            przepisy=(VAT_113_1,),
        ),
    ),
)

WYBORY: tuple[Wybor[DanePrzekazania], ...] = (WYBOR_PRZEKAZANIE,)
