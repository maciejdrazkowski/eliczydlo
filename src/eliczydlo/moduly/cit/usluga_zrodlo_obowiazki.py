"""Usługa obowiązków podatku u źródła: obowiązki roku, odnotowanie złożeń, opinia o preferencjach i zwrot.

Obowiązki liczy reguła z danych roku. Złożenia zapisuje rdzeń, a usługa tylko składa wejścia i dopisuje pozycje
zobowiązań, których termin wypada w okresie.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.cit import baza_zrodlo, usluga_rezydencja, usluga_rok
from eliczydlo.moduly.cit.baza_zrodlo import WierszWyplaty
from eliczydlo.moduly.cit.dane_zrodlo import RODZAJ_WCZESNIEJ, TYTULY_Z_PROGIEM
from eliczydlo.moduly.cit.dane_zrodlo_obowiazki import (
    CofnietoZlozenie,
    CofnijZlozenieZrodla,
    DaneObowiazkowZrodla,
    DaneOpinii,
    DaneZwrotu,
    ObowiazekZrodla,
    OdnotujObowiazek,
    PokazObowiazki,
    WniosekOpinii,
    ZapiszOswiadczenieZrodla,
)
from eliczydlo.moduly.cit.podstawy import CIT_26_7B, OD_ROKU_PODATKOWEGO
from eliczydlo.moduly.cit.reguly_zrodlo_obowiazki import (
    KLUCZ_TERMINU_OPINII,
    KLUCZ_TERMINU_OPLATY_OPINII,
    KLUCZE_TERMINOW,
    WYBOR_OBOWIAZKI_ZRODLA,
    WYBOR_OPINIA_PREFERENCJI,
    WYBOR_ZWROT_ZRODLA,
)
from eliczydlo.moduly.cit.usluga_zrodlo import suma_wyplat
from eliczydlo.moduly.rdzen import usluga_kontrahent, usluga_zapisy, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.moduly.rdzen.walidacja_spolki import wymagaj_dnia
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

ENCJA_OBOWIAZKU = "cit_obowiazek_zrodla"
KLUCZ_PROGU = "cit.zrodlo_prog"
RODZAJ_WNIOSKU_OPINII = "CIT-OPINIA"

# Rodzaj złożenia, po którym rdzeń odnajduje zalatwiono obowiązku. Nazwa formularza, nie kod programu.
RODZAJE_ZLOZEN: dict[ObowiazekZrodla, str] = {
    ObowiazekZrodla.OSWIADCZENIE: "CIT-ZRODLO-OSW",
    ObowiazekZrodla.OSWIADCZENIE_DALSZE: "CIT-ZRODLO-OSW-DALSZE",
    ObowiazekZrodla.ZAWIADOMIENIE_ZAKLAD: "CIT-ZRODLO-ZAW",
    ObowiazekZrodla.IFT2R: "IFT-2R",
    ObowiazekZrodla.IFT2R_WNIOSEK: "IFT-2R-WNIOSEK",
    ObowiazekZrodla.CIT10Z: "CIT-10Z",
}

# Klucze zobowiązań to nazwy pozycji w liście. Termin czyta się z tabeli przepisów przez `KLUCZE_TERMINOW`.
KLUCZE_ZOBOWIAZAN: dict[ObowiazekZrodla, str] = {
    ObowiazekZrodla.OSWIADCZENIE: "cit.zrodlo_oswiadczenie",
    ObowiazekZrodla.OSWIADCZENIE_DALSZE: "cit.zrodlo_oswiadczenie_dalsze",
    ObowiazekZrodla.ZAWIADOMIENIE_ZAKLAD: "cit.zrodlo_zawiadomienie_zaklad",
    ObowiazekZrodla.IFT2R: "cit.ift2r",
    ObowiazekZrodla.IFT2R_WNIOSEK: "cit.ift2r_wniosek",
    ObowiazekZrodla.CIT10Z: "cit.cit10z",
}

NAZWY_OBOWIAZKOW: dict[ObowiazekZrodla, str] = {
    ObowiazekZrodla.OSWIADCZENIE: "Oświadczenie płatnika, art. 26 ust. 7c",
    ObowiazekZrodla.OSWIADCZENIE_DALSZE: "Oświadczenie o dalszych wypłatach, art. 26 ust. 7g",
    ObowiazekZrodla.ZAWIADOMIENIE_ZAKLAD: "Zawiadomienie o wypłacie zakładowi, art. 26 ust. 3f",
    ObowiazekZrodla.IFT2R: "Informacja IFT-2R za rok, art. 26 ust. 3a",
    ObowiazekZrodla.IFT2R_WNIOSEK: "Informacja IFT-2R na wniosek, art. 26 ust. 3b",
    ObowiazekZrodla.CIT10Z: "Roczna deklaracja CIT-10Z, art. 26a ust. 1",
}


def obowiazki_zrodla(k: Kontekst, rok: int) -> Obliczenie:
    """Obowiązki roku liczone na koniec roku z wypłat i złożeń tego roku."""
    koniec = date(rok, 12, 31)
    return policz(
        WYBOR_OBOWIAZKI_ZRODLA,
        _dane(k, rok),
        cechy=k.firma.na_dzien(koniec),
        na_dzien=koniec,
        przepisy=k.przepisy,
    )


def pokaz_obowiazki(k: Kontekst, p: PokazObowiazki) -> Obliczenie:
    return obowiazki_zrodla(k, p.rok)


def _dane(k: Kontekst, rok: int) -> DaneObowiazkowZrodla:
    # Próg i terminy liczą się w roku podatkowym płatnika, który nie zawsze zaczyna się 1 stycznia.
    okres = usluga_rok.rok_podatkowy(k, date(rok, 12, 31))
    wiersze = tuple(wiersz for wiersz in baza_zrodlo.w_okresie(k.conn, okres) if not wiersz.cofnieta)
    nierezydenci = tuple(wiersz for wiersz in wiersze if _nierezydent(k, wiersz))
    oswiadczenie = _zalatwiono(k, ObowiazekZrodla.OSWIADCZENIE, rok)
    return DaneObowiazkowZrodla(
        koniec_roku=okres.do,
        byly_wyplaty=bool(wiersze),
        byl_nierezydent=bool(nierezydenci),
        pobrano_podatek=any(wiersz.podatek_gr > 0 for wiersz in wiersze),
        dzien_przekroczenia=_dzien_przekroczenia(k, okres, wiersze, nierezydenci),
        oswiadczenie_zlozono=oswiadczenie,
        dalsze_wyplaty=oswiadczenie is not None
        and any(wiersz.dzien > oswiadczenie and wiersz.tytul in TYTULY_Z_PROGIEM for wiersz in nierezydenci),
        # Brak źródła w programie: zakład bez poboru i wniosek o IFT-2R nie mają pola, więc obowiązki nie wypadają.
        dzien_wyplaty_zakladowi=None,
        dzien_wniosku_informacji=None,
    )


def _nierezydent(k: Kontekst, wiersz: WierszWyplaty) -> bool:
    # Kraj bierze się z certyfikatu na dzień wypłaty, a bez niego z karty kontrahenta.
    rekord = usluga_rezydencja.rekord_kontrahenta(k, wiersz.kontrahent_id, wiersz.dzien)
    kraj = usluga_kontrahent.kontrahent(k, wiersz.kontrahent_id).kraj if rekord is None else rekord.kraj
    return kraj != "PL"


def _dzien_przekroczenia(
    k: Kontekst, okres: Okres, wiersze: tuple[WierszWyplaty, ...], nierezydenci: tuple[WierszWyplaty, ...]
) -> date | None:
    """Pierwszy dzień, w którym suma wypłat podmiotowi powiązanemu spoza Polski przekracza próg, art. 26 ust. 2e.

    Sumę liczy `suma_wyplat`, a dzień szuka się po wypłatach od najwcześniejszej. Próg przekroczony już przed
    ewidencją daje początek okresu, bo dzień tej wypłaty program nie zna.
    """
    prog = k.przepisy.wartosc(KLUCZ_PROGU, okres.do).wartosc
    wynik: date | None = None
    for kontrahent_id in sorted({w.kontrahent_id for w in nierezydenci}):
        if usluga_kontrahent.kontrahent(k, kontrahent_id).powiazany is not True:
            continue
        if suma_wyplat(k, kontrahent_id, okres) <= prog:
            continue
        dzien = _dzien_przekroczenia_odbiorcy(k, okres, wiersze, kontrahent_id, prog)
        if wynik is None or dzien < wynik:
            wynik = dzien
    return wynik


def _dzien_przekroczenia_odbiorcy(
    k: Kontekst, okres: Okres, wiersze: tuple[WierszWyplaty, ...], kontrahent_id: int, prog: Decimal
) -> date:
    suma = usluga_zapisy.kwota_wpisana(k, RODZAJ_WCZESNIEJ, str(kontrahent_id), okres) or Decimal(0)
    if suma > prog:
        return okres.od
    for wiersz in sorted(wiersze, key=lambda w: w.dzien):
        if wiersz.kontrahent_id != kontrahent_id or wiersz.tytul not in TYTULY_Z_PROGIEM:
            continue
        suma += z_groszy(wiersz.kwota_gr)
        if suma > prog:
            return wiersz.dzien
    raise ValueError("Suma przekracza próg, a dzień przekroczenia się nie znajduje. To błąd programu.")


def _zalatwiono(k: Kontekst, obowiazek: ObowiazekZrodla, rok: int) -> date | None:
    # Odrzucone złożenie nie załatwia obowiązku, a liczy się najwcześniejsze z pozostałych.
    zlozone = tuple(
        z
        for z in usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, RODZAJE_ZLOZEN[obowiazek], str(rok))
        if z.status is not StatusZlozenia.ODRZUCONE
    )
    if not zlozone:
        return None
    return min(z.zlozono for z in zlozone).astimezone(WARSZAWA).date()


def zobowiazania_zrodlo_obowiazki(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    """Pozycja na każdy obowiązek, którego termin wypada w okresie. Kwoty nie ma, bo to nie jest należność."""
    wynik: list[Zobowiazanie] = []
    for rok in sorted({okres.od.year - 1, okres.od.year, okres.do.year}):
        koniec = date(rok, 12, 31)
        if koniec < OD_ROKU_PODATKOWEGO or not _firma_ma_cechy(k, koniec):
            continue
        obliczenie = obowiazki_zrodla(k, rok)
        for obowiazek in ObowiazekZrodla:
            termin = obliczenie.termin(KLUCZE_TERMINOW[obowiazek])
            if termin is None or not okres.od <= termin.dzien <= okres.do:
                continue
            wynik.append(
                Zobowiazanie(
                    klucz=KLUCZE_ZOBOWIAZAN[obowiazek],
                    nazwa=NAZWY_OBOWIAZKOW[obowiazek],
                    kwota=None,
                    termin=termin,
                    encja=ENCJA_OBOWIAZKU,
                    encja_id=f"{rok:04d}",
                    zalatwiono=_zalatwiono(k, obowiazek, rok),
                )
            )
    return tuple(wynik)


def _firma_ma_cechy(k: Kontekst, dzien: date) -> bool:
    try:
        k.firma.na_dzien(dzien)
    except Odmowa as blad:
        # Firma bez cech tego dnia jeszcze nie istniała, więc nie ma obowiązków za ten rok.
        if blad.kod != "firma.brak_cech":
            raise
        return False
    return True


def odnotuj_obowiazek(k: Kontekst, p: OdnotujObowiazek) -> int:
    skladajacy: str | None = None
    if p.obowiazek is ObowiazekZrodla.OSWIADCZENIE or p.obowiazek is ObowiazekZrodla.OSWIADCZENIE_DALSZE:
        skladajacy = _sprawdz_oswiadczenie(p.skladajacy, p.kierownik)
    return _zapisz_zlozenie(
        k,
        RODZAJE_ZLOZEN[p.obowiazek],
        p.rok,
        p.zlozono,
        p.identyfikator,
        None if skladajacy is None else f"Składa: {skladajacy}",
    )


def zapisz_oswiadczenie_zrodla(k: Kontekst, p: ZapiszOswiadczenieZrodla) -> int:
    return odnotuj_obowiazek(
        k,
        OdnotujObowiazek(
            obowiazek=ObowiazekZrodla.OSWIADCZENIE,
            rok=p.rok,
            zlozono=p.zlozono,
            identyfikator=p.identyfikator,
            skladajacy=p.skladajacy,
            kierownik=p.kierownik,
        ),
    )


def _sprawdz_oswiadczenie(skladajacy: str | None, kierownik: bool | None) -> str:
    # Oświadczenie składa kierownik albo wyznaczona osoba w organie wieloosobowym, nigdy pełnomocnik, art. 26 ust. 7b.
    if kierownik is not True:
        raise Odmowa(
            kod="cit.zrodlo_oswiadczenie_pelnomocnik",
            komunikat="Tego oświadczenia nie może złożyć pełnomocnik.",
            co_dalej="Wskaż kierownika jednostki.",
            pole="kierownik",
            przepisy=(CIT_26_7B,),
        )
    if skladajacy is None or not skladajacy.strip():
        raise Odmowa(
            kod="cit.zrodlo_oswiadczenie_skladajacy",
            komunikat="Wpisz, kto składa oświadczenie.",
            co_dalej="Wpisz imię i nazwisko kierownika albo wyznaczonej osoby.",
            pole="skladajacy",
            przepisy=(CIT_26_7B,),
        )
    return skladajacy.strip()


def cofnij_zlozenie_zrodla(k: Kontekst, p: CofnijZlozenieZrodla) -> CofnietoZlozenie:
    zlozenie = usluga_zlozenia.zlozenie(k, p.zlozenie_id)
    if zlozenie.rodzaj not in RODZAJE_ZLOZEN.values():
        raise Odmowa(
            kod="cit.zrodlo_zlozenie_obce",
            komunikat="To złożenie nie jest obowiązkiem podatku u źródła.",
            co_dalej="Wybierz złożenie obowiązku z listy.",
            pole="zlozenie_id",
        )
    usluga_zlozenia.cofnij_zlozenie(k, p.zlozenie_id, p.powod)
    return CofnietoZlozenie(zlozenie_id=p.zlozenie_id)


def wniosek_opinii(k: Kontekst, p: DaneOpinii) -> WniosekOpinii:
    """Zapisuje wniosek o opinię o stosowaniu preferencji i zwraca opłatę oraz terminy z reguły."""
    wymagaj_dnia(k, p.dzien_wniosku, "dzien_wniosku")
    obliczenie = policz(
        WYBOR_OPINIA_PREFERENCJI,
        p,
        cechy=k.firma.na_dzien(p.dzien_wniosku),
        na_dzien=p.dzien_wniosku,
        przepisy=k.przepisy,
    )
    termin_oplaty = obliczenie.termin(KLUCZ_TERMINU_OPLATY_OPINII)
    termin_wydania = obliczenie.termin(KLUCZ_TERMINU_OPINII)
    if termin_oplaty is None or termin_wydania is None:
        raise ValueError("Opinia bez terminu opłaty albo wydania to błąd programu.")
    zlozenie_id = _zapisz_zlozenie(k, RODZAJ_WNIOSKU_OPINII, p.dzien_wniosku.year, p.dzien_wniosku, None, None)
    return WniosekOpinii(
        id=zlozenie_id,
        oplata=obliczenie.kwota("oplata").wartosc,
        termin_oplaty=termin_oplaty.dzien,
        termin_wydania=termin_wydania.dzien,
    )


def zwrot_zrodla_oblicz(k: Kontekst, p: DaneZwrotu) -> Obliczenie:
    return policz(
        WYBOR_ZWROT_ZRODLA,
        p,
        cechy=k.firma.na_dzien(p.dzien_wniosku),
        na_dzien=p.dzien_wniosku,
        przepisy=k.przepisy,
    )


def _zapisz_zlozenie(
    k: Kontekst, rodzaj: str, rok: int, dzien: date, identyfikator: str | None, uwagi: str | None
) -> int:
    wymagaj_dnia(k, dzien, "dzien")
    # Ręczne złożenie nie ma godziny, więc zapisuje się o północy dnia, w którym je złożono.
    zlozono = datetime(dzien.year, dzien.month, dzien.day, tzinfo=WARSZAWA)
    return usluga_zlozenia.zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=KanalZlozenia.URZAD,
            rodzaj=rodzaj,
            okres=str(rok),
            zlozono=zlozono,
            status=StatusZlozenia.WYSLANE,
            zrodlo=ZrodloZlozenia.RECZNIE,
            identyfikator=identyfikator,
            uwagi=uwagi,
        ),
    )
