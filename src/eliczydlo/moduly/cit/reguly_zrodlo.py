"""Reguły podatku u źródła od wypłat spółki i certyfikatu rezydencji: art. 21, 22 i 26 ustawy o CIT, art. 63 § 1 Ordynacji."""

from __future__ import annotations

from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.cit.dane_zrodlo import (
    TYTULY_Z_PROGIEM,
    DaneCertyfikatu,
    DaneWyplatyZrodlo,
    PodstawaPreferencji,
    TytulWyplaty,
)
from eliczydlo.moduly.cit.podstawy import (
    CIT_21_3,
    CIT_22_1,
    CIT_22_4,
    CIT_26_1,
    CIT_26_1C,
    CIT_26_1I,
    CIT_26_1M,
    CIT_26_2E,
    CIT_26_2G,
    CIT_26_2I,
    OD_ROKU_PODATKOWEGO,
    ORD_63_1,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Kody odmów tej części: reguły tutaj i usługa wypłat, która pilnuje sumy sprzed programu.
KODY_ODMOW: tuple[str, ...] = (
    "cit.zrodlo_brak_powiazania",
    "cit.zrodlo_brak_stawki_umownej",
    "cit.zrodlo_brak_certyfikatu",
    "cit.zrodlo_zwolnienie_tytul",
    "cit.zrodlo_dywidenda_forma",
    "cit.zrodlo_brak_sumy_wczesniejszej",
    "cit.zrodlo_kwota_zero",
)


def _odmowa(kod: str, komunikat: str, co_dalej: str, pole: str, przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(kod=kod, komunikat=komunikat, co_dalej=co_dalej, pole=pole, przepisy=przepisy)


def _certyfikat_uwzgledniany(r: Rachunek, d: DaneCertyfikatu) -> bool:
    """Czy certyfikat rezydencji obowiązuje w dniu wypłaty, art. 26 ust. 1i i 1l.

    Certyfikat bez okresu ważności działa 12 miesięcy od dnia wydania, a dzień końca liczy się włącznie.
    Po zmianie siedziby certyfikat przestaje działać, bo dotyczy już innego miejsca siedziby.
    """
    wynik: bool
    if d.dzien_certyfikatu is None:
        wynik = False
        opis = "Brak certyfikatu rezydencji."
    elif d.zmiana_siedziby_od is not None and r.dzien >= d.zmiana_siedziby_od:
        wynik = False
        opis = "Siedziba zmieniła się, a certyfikat przestaje działać."
    elif r.dzien < d.dzien_certyfikatu:
        wynik = False
        opis = "Certyfikat jeszcze nie obowiązuje w dniu wypłaty."
    else:
        if d.certyfikat_wazny_do is not None:
            koniec = d.certyfikat_wazny_do
        else:
            koniec = r.przesun(
                "certyfikat_koniec",
                "Koniec certyfikatu bez okresu ważności",
                d.dzien_certyfikatu,
                r.przepis("cit.certyfikat_miesiace"),
                (CIT_26_1I,),
            )
        wynik = r.dzien <= koniec
        opis = "Certyfikat obowiązuje w dniu wypłaty." if wynik else "Certyfikat wygasł przed dniem wypłaty."
    r.ustal("certyfikat", "Certyfikat rezydencji uwzględniany", wynik, opis, (CIT_26_1I, CIT_26_1M))
    return wynik


def _stawka_ustawowa(r: Rachunek, tytul: TytulWyplaty) -> Kwota:
    match tytul:
        case TytulWyplaty.ODSETKI_I_LICENCJE | TytulWyplaty.WIDOWISKA_I_SPORT | TytulWyplaty.USLUGI_NIEMATERIALNE:
            return r.przepis("cit.zrodlo_stawka_naleznosci", jako="stawka_ustawowa")
        case TytulWyplaty.DYWIDENDA:
            return r.przepis("cit.zrodlo_stawka_dywidendy", jako="stawka_ustawowa")
        case TytulWyplaty.ZYSKI_KAPITALOWE_RAJ:
            return r.przepis("cit.zrodlo_stawka_raj", jako="stawka_ustawowa")
        case _:
            assert_never(tytul)


def _stawka_zastosowana(r: Rachunek, d: DaneWyplatyZrodlo, ustawowa: Kwota) -> Kwota:
    match d.preferencja:
        case PodstawaPreferencji.BRAK:
            return ustawowa
        case PodstawaPreferencji.UMOWA:
            if d.stawka_umowna is None:
                raise _odmowa(
                    "cit.zrodlo_brak_stawki_umownej",
                    "Brakuje stawki z umowy międzynarodowej.",
                    "Wpisz stawkę z umowy.",
                    "stawka_umowna",
                    (CIT_26_1M,),
                )
            # Niższa stawka z umowy obowiązuje tylko z certyfikatem, art. 26 ust. 1i.
            if not _certyfikat_uwzgledniany(r, _dane_certyfikatu(d)):
                raise _odmowa(
                    "cit.zrodlo_brak_certyfikatu",
                    "Niższy podatek wymaga ważnego certyfikatu rezydencji.",
                    "Dodaj certyfikat albo pobierz podatek według ustawy.",
                    "dzien_certyfikatu",
                    (CIT_26_1I,),
                )
            return r.dana("stawka_umowna", "Stawka z umowy o unikaniu podwójnego opodatkowania",
                          d.stawka_umowna, Jednostka.ULAMEK)
        case PodstawaPreferencji.ZWOLNIENIE:
            if d.tytul not in TYTULY_Z_PROGIEM:
                raise _odmowa(
                    "cit.zrodlo_zwolnienie_tytul",
                    "Zwolnienie dotyczy tylko odsetek, licencji i dywidend.",
                    "Wybierz umowę albo brak preferencji.",
                    "preferencja",
                    (CIT_26_1C, CIT_21_3, CIT_22_4),
                )
            # Zwolnienie z art. 21 ust. 3 i art. 22 ust. 4 dla nierezydenta wymaga certyfikatu, art. 26 ust. 1c.
            # Odbiorca z Polski nie musi go mieć.
            if d.odbiorca_nierezydent and not _certyfikat_uwzgledniany(r, _dane_certyfikatu(d)):
                raise _odmowa(
                    "cit.zrodlo_brak_certyfikatu",
                    "Zwolnienie dla nierezydenta wymaga ważnego certyfikatu rezydencji.",
                    "Dodaj certyfikat albo pobierz podatek według ustawy.",
                    "dzien_certyfikatu",
                    (CIT_26_1C,),
                )
            return r.zero("stawka_zwolnienia", "Stawka przy zwolnieniu", "Zwolnienie z art. 21 ust. 3 albo art. 22 ust. 4.",
                          (CIT_26_1C,), jednostka=Jednostka.ULAMEK)
        case _:
            raise ValueError("Nieznana preferencja wypłaty. To błąd programu.")


def _dane_certyfikatu(d: DaneWyplatyZrodlo) -> DaneCertyfikatu:
    return DaneCertyfikatu(
        dzien_certyfikatu=d.dzien_certyfikatu,
        certyfikat_wazny_do=d.certyfikat_wazny_do,
        zmiana_siedziby_od=d.zmiana_siedziby_od,
    )


def _nadwyzka(r: Rachunek, d: DaneWyplatyZrodlo, podstawa: Kwota) -> Kwota:
    """Część podstawy ponad próg 2 000 000 zł, art. 26 ust. 2e, liczona tylko dla podmiotów powiązanych spoza art. 3 ust. 1.

    Próg nie działa, gdy płatnik ma ważną opinię o stosowaniu preferencji (ust. 2g) albo oświadczenie z ust. 7a.
    Ust. 2eb wyłącza próg dla podatników z art. 3 ust. 1, więc liczy się tylko odbiorcę spoza Polski.
    """
    dotyczy = d.tytul in TYTULY_Z_PROGIEM and d.odbiorca_nierezydent
    if not dotyczy:
        return r.zero("nadwyzka", "Nadwyżka ponad próg", "Próg z art. 26 ust. 2e nie dotyczy tej wypłaty.",
                      (CIT_26_2E,))
    if d.opinia_wazna or d.oswiadczenie_platnika:
        return r.zero("nadwyzka", "Nadwyżka ponad próg",
                      "Płatnik ma opinię albo oświadczenie, więc nie pobiera według progu (ust. 2g, 7a).",
                      (CIT_26_2G,))
    if d.powiazany is None:
        raise _odmowa(
            "cit.zrodlo_brak_powiazania",
            "Nie wiadomo, czy odbiorca jest podmiotem powiązanym.",
            "Uzupełnij kartę kontrahenta.",
            "powiazany",
            (CIT_26_2E,),
        )
    if not d.powiazany:
        return r.zero("nadwyzka", "Nadwyżka ponad próg", "Odbiorca nie jest podmiotem powiązanym.", (CIT_26_2E,))
    prog_pelny = r.przepis("cit.zrodlo_prog", jako="prog_pelny")
    miesiace = r.dana("miesiace_roku", "Rozpoczęte miesiące roku podatkowego",
                      Decimal(d.rozpoczete_miesiace_roku), Jednostka.MIESIACE)
    dwanascie = r.dana("dwanascie_miesiecy", "Miesiące roku zwykłego", Decimal(12), Jednostka.MIESIACE)
    # Rok krótszy albo dłuższy niż 12 miesięcy: próg proporcjonalnie do rozpoczętych miesięcy, art. 26 ust. 2i.
    prog = r.proporcja("prog", "Próg nadwyżki dla tego roku", prog_pelny, miesiace, dwanascie, (CIT_26_2I,))
    wczesniej = r.dana("wyplacono_wczesniej", "Wypłacono wcześniej temu odbiorcy w roku podatkowym",
                       d.wyplacono_wczesniej, Jednostka.ZL)
    razem = r.suma("razem_w_roku", "Wypłaty roku z tą wypłatą", wczesniej, podstawa, przepisy=(CIT_26_2E,))
    ponad = r.roznica("ponad_prog", "Suma ponad próg", razem, prog, przepisy=(CIT_26_2E,))
    zero = r.zero("zero_nadwyzki", "Zero", "Brak nadwyżki ponad próg.", (CIT_26_2E,))
    nie_mniej_niz_zero = r.wieksza("nadwyzka_od_zera", "Nadwyżka nie mniejsza niż zero", zero, ponad,
                                   przepisy=(CIT_26_2E,))
    return r.mniejsza("nadwyzka", "Nadwyżka ponad próg", podstawa, nie_mniej_niz_zero, przepisy=(CIT_26_2E,))


def podatek_u_zrodla(r: Rachunek, d: DaneWyplatyZrodlo) -> Obliczenie:
    """Podatek u źródła od wypłaty: podstawa do złotych, stawka według preferencji i nadwyżka ponad próg."""
    if d.tytul is TytulWyplaty.DYWIDENDA and r.cechy.forma is not Forma.SPOLKA_ZOO:
        raise _odmowa(
            "cit.zrodlo_dywidenda_forma",
            "Dywidendę wypłaca spółka z o.o.",
            "Wybierz inny tytuł wypłaty.",
            "tytul",
            (CIT_22_1,),
        )
    kwota = r.dana("kwota", "Kwota wypłaty", d.kwota, Jednostka.ZL)
    podstawa = r.zaokraglij("podstawa", "Podstawa podatku", kwota, Zaokraglenie.ZLOTY_OD_50_GR, (ORD_63_1,))
    ustawowa = _stawka_ustawowa(r, d.tytul)
    zastosowana = _stawka_zastosowana(r, d, ustawowa)
    nadwyzka = _nadwyzka(r, d, podstawa)
    r.ustal("prog_przekroczony", "Przekroczony próg 2 000 000 zł", nadwyzka.wartosc > 0,
            "Część podstawy idzie według stawki ustawowej, bo próg został przekroczony.", (CIT_26_2E,))
    podatek_nadwyzki = r.iloczyn("podatek_nadwyzki", "Podatek od nadwyżki ponad próg", nadwyzka, ustawowa,
                                 przepisy=(CIT_26_2E,))
    reszta = r.roznica("reszta_podstawy", "Podstawa poza nadwyżką", podstawa, nadwyzka, przepisy=(CIT_26_2E,))
    podatek_reszty = r.iloczyn("podatek_reszty", "Podatek od reszty podstawy", reszta, zastosowana,
                               przepisy=(CIT_26_1C,))
    surowy = r.suma("podatek_surowy", "Podatek przed zaokrągleniem", podatek_nadwyzki, podatek_reszty,
                    przepisy=(ORD_63_1,))
    podatek = r.zaokraglij("podatek", "Podatek", surowy, Zaokraglenie.ZLOTY_OD_50_GR, (ORD_63_1,))
    # Kwota do wypłaty liczy się od kwoty sprzed zaokrąglenia, bo tyle płatnik wypłaca odbiorcy, art. 26 ust. 1.
    do_wyplaty = r.roznica("do_wyplaty", "Kwota do wypłaty", kwota, podatek, przepisy=(CIT_26_1,))
    r.termin("cit.zrodlo_wplata", r.dzien)
    return r.wynik(podstawa, podatek, nadwyzka, do_wyplaty)


def certyfikat_rezydencji(r: Rachunek, d: DaneCertyfikatu) -> Obliczenie:
    """Wynik certyfikatu: usługa rezydencji bierze z niego `certyfikat_uwzgledniany`, nie liczy go sama."""
    _certyfikat_uwzgledniany(r, d)
    return r.wynik()


WYBOR_PODATEK_U_ZRODLA: Wybor[DaneWyplatyZrodlo] = Wybor(
    klucz="cit.podatek_u_zrodla",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(
            gdy=Gdy(),
            regula=podatek_u_zrodla,
            okno=Okno(OD_ROKU_PODATKOWEGO, None),
        ),
    ),
)

WYBOR_CERTYFIKAT_REZYDENCJI: Wybor[DaneCertyfikatu] = Wybor(
    klucz="cit.certyfikat_rezydencji",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(
            gdy=Gdy(),
            regula=certyfikat_rezydencji,
            okno=Okno(OD_ROKU_PODATKOWEGO, None),
        ),
    ),
)

WYBORY_ZRODLA: tuple[Wybor[DaneWyplatyZrodlo] | Wybor[DaneCertyfikatu], ...] = (
    WYBOR_PODATEK_U_ZRODLA,
    WYBOR_CERTYFIKAT_REZYDENCJI,
)
