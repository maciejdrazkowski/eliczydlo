"""Reguły czynnego żalu, progu wykroczenia i widełek kary z Kodeksu karnego skarbowego. Każda tabela ma jedną regułę od 4.04.2025."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja.dane_czynny_zal import (
    CzynZabroniony,
    DaneCzynnegoZalu,
    DaneProguKks,
    DaneWidelek,
    FormaZawiadomienia,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KKS_16_1 = Podstawa("DU/1999/930", "art. 16 § 1")
KKS_16_2 = Podstawa("DU/1999/930", "art. 16 § 2")
KKS_16_4 = Podstawa("DU/1999/930", "art. 16 § 4")
KKS_16_4A = Podstawa("DU/1999/930", "art. 16 § 4a")
KKS_16_5_PKT_1 = Podstawa("DU/1999/930", "art. 16 § 5 pkt 1")
KKS_16_5_PKT_2 = Podstawa("DU/1999/930", "art. 16 § 5 pkt 2")
KKS_16_6 = Podstawa("DU/1999/930", "art. 16 § 6")
KKS_16A_1 = Podstawa("DU/1999/930", "art. 16a § 1")
KKS_16A_2 = Podstawa("DU/1999/930", "art. 16a § 2")
KKS_16A_3 = Podstawa("DU/1999/930", "art. 16a § 3")
KKS_48_1 = Podstawa("DU/1999/930", "art. 48 § 1")
KKS_48_2 = Podstawa("DU/1999/930", "art. 48 § 2")
KKS_53_3 = Podstawa("DU/1999/930", "art. 53 § 3")
KKS_143_1_PKT_2 = Podstawa("DU/1999/930", "art. 143 § 1 pkt 2")

# Przed tym dniem nie ma przeczytanego tekstu przepisu, więc tabela odmawia zamiast zgadywać.
OD = date(2025, 4, 4)


def _powod(r: Rachunek, klucz: str, nazwa: str, zachodzi: bool, przepisy: tuple[Podstawa, ...]) -> bool:
    opis = "Powód zachodzi." if zachodzi else "Powód nie zachodzi."
    r.ustal(klucz, nazwa, zachodzi, opis, przepisy)
    return zachodzi


def _korekta_skuteczna(r: Rachunek, d: DaneCzynnegoZalu, jest_uszczuplenie: bool, oczekuje: bool) -> bool:
    # Korekta deklaracji albo księgi; przy uszczupleniu obowiązuje warunek zapłaty; wcześniejsze postępowanie ją wyklucza.
    # Art. 16a § 2: zapłata niezwłocznie, nie później niż w terminie organu. Termin, który trwa, daje korektę pod warunkiem.
    zachodzi = (
        d.czyn is CzynZabroniony.DEKLARACJA_LUB_KSIEGA
        and d.zlozono_korekte
        and d.korekta_prawnie_skuteczna
        and not d.wszczeto_postepowanie
        and not d.ujawniono_w_postepowaniu
        and (not jest_uszczuplenie or d.zaplacono_w_terminie_organu or oczekuje)
    )
    podstawy = (KKS_16A_1, KKS_16A_2, KKS_16A_3) if jest_uszczuplenie else (KKS_16A_1, KKS_16A_3)
    opis = "Korekta wystarcza." if zachodzi else "Korekta nie wystarcza."
    r.ustal(
        "korekta_skuteczna", "Korekta prawnie skuteczna, bez postępowania i z uiszczonym uszczupleniem",
        zachodzi, opis, podstawy,
    )
    return zachodzi


def czynny_zal(r: Rachunek, d: DaneCzynnegoZalu) -> Obliczenie:
    uszczuplenie = r.dana("uszczuplenie", "Kwota uszczuplenia", d.uszczuplenie, Jednostka.ZL)
    if d.uszczuplenie < 0:
        raise Odmowa(
            "ordynacja.kwota_kks_ujemna",
            "Kwota nie może być ujemna.",
            "Wpisz 0 albo więcej.",
            pole="uszczuplenie",
            przepisy=(KKS_16_2,),
        )
    zero = r.zero("zero", "Zero złotych", "Porównanie z zerem.", ())
    jest_uszczuplenie = r.porownaj(
        "jest_uszczuplenie", "Jest uszczuplenie", uszczuplenie, Relacja.WIEKSZE, zero, (KKS_16_2,),
    )
    # Uszczuplenie bez zapłaty w terminie organu, który jeszcze nie minął, nie przekreśla czynnego żalu.
    oczekuje = jest_uszczuplenie and not d.zaplacono_w_terminie_organu and not d.termin_organu_minal
    opis_oczekiwania = (
        "Termin organu trwa, a należność nie jest zapłacona."
        if oczekuje
        else "Brak niezapłaconej należności w terminie organu."
    )
    r.ustal("oczekuje_zaplaty", "Zapłata jeszcze może wystarczyć", oczekuje, opis_oczekiwania, (KKS_16_2,))
    if _korekta_skuteczna(r, d, jest_uszczuplenie, oczekuje):
        r.ustal(
            "droga", "Droga czynnego żalu", "korekta",
            "Korekta prawnie skuteczna, złożona przed wszczęciem postępowania.",
            (KKS_16A_1, KKS_16A_3),
        )
        r.ustal("skuteczne", "Czynny żal skuteczny", True, "Korekta wystarcza.", (KKS_16A_1,))
        return r.wynik()

    if d.forma is FormaZawiadomienia.KONTO_E_US and not d.organ_finansowy:
        raise Odmowa(
            "ordynacja.zal_e_us_organ",
            "Przez e-Urząd Skarbowy zawiadomisz tylko urząd skarbowy albo celno-skarbowy.",
            "Złóż pismo do właściwego organu.",
            pole="forma",
            przepisy=(KKS_16_4A,),
        )
    powody = (
        _powod(r, "powod_brak_formy", "Nie złożono zawiadomienia", d.forma is None, (KKS_16_4,)),
        _powod(
            r, "powod_brak_okolicznosci", "Zawiadomienie nie ujawnia istotnych okoliczności",
            not d.ujawnia_istotne_okolicznosci, (KKS_16_1,),
        ),
        _powod(r, "powod_wiedza_organu", "Organ miał już udokumentowaną wiadomość", d.organ_wiedzial, (KKS_16_5_PKT_1,)),
        _powod(
            r, "powod_czynnosci_organu", "Organ rozpoczął czynności bez podstaw do wszczęcia",
            d.rozpoczeto_czynnosci and not d.czynnosci_bez_podstaw, (KKS_16_5_PKT_2,),
        ),
        _powod(r, "powod_wylaczony_sprawca", "Sprawca wyłączony z czynnego żalu", d.wylaczony_sprawca, (KKS_16_6,)),
        _powod(
            r, "powod_nieuiszczone_uszczuplenie", "Uszczuplenie nie zapłacone w terminie organu",
            jest_uszczuplenie and not d.zaplacono_w_terminie_organu and d.termin_organu_minal, (KKS_16_2,),
        ),
    )
    if d.zlozono_korekte and d.forma is None:
        # Złożono tylko korektę, więc o czynnym żalu decyduje art. 16a, a nie zawiadomienie z art. 16.
        r.ustal(
            "droga", "Droga czynnego żalu", "korekta",
            "Złożono korektę bez zawiadomienia, więc oceniamy ją z art. 16a.", (KKS_16A_1, KKS_16A_3),
        )
    else:
        r.ustal("droga", "Droga czynnego żalu", "zawiadomienie", "Zawiadomienie z art. 16.", (KKS_16_1,))
    r.ustal("skuteczne", "Czynny żal skuteczny", not any(powody), "Żaden powód nie zachodzi.", (KKS_16_1,))
    return r.wynik()


def prog_wykroczenia(r: Rachunek, d: DaneProguKks) -> Obliczenie:
    kwota = r.dana("kwota", "Kwota uszczuplenia albo wartość przedmiotu", d.kwota, Jednostka.ZL)
    if d.kwota < 0:
        raise Odmowa(
            "ordynacja.kwota_kks_ujemna",
            "Kwota nie może być ujemna.",
            "Wpisz 0 albo więcej.",
            pole="kwota",
            przepisy=(KKS_53_3,),
        )
    placa = r.przepis("rdzen.minimalne_wynagrodzenie", d.dzien_czynu)
    krotnosc = r.przepis("ordynacja.kks_krotnosc_progu")
    prog = r.iloczyn("prog", "Próg wykroczenia skarbowego", placa, krotnosc, przepisy=(KKS_53_3,))
    r.porownaj(
        "wykroczenie", "Kwota nie przekracza progu", kwota, Relacja.NIE_WIEKSZE, prog, (KKS_53_3,),
    )
    return r.wynik(prog)


def widelki_kary(r: Rachunek, d: DaneWidelek) -> Obliczenie:
    placa = r.przepis("rdzen.minimalne_wynagrodzenie", d.dzien_czynu)

    # Trzy dolne granice zaokrągla się w górę do groszy. Ustawa zaokrąglenia nie podaje, a „co najmniej” wyklucza zaokrąglenie w dół.
    grzywna_surowa = r.iloraz(
        "grzywna_surowa", "Grzywna od przed zaokrągleniem", placa, r.przepis("ordynacja.kks_dzielnik_grzywny"), (KKS_48_1,),
    )
    grzywna_od = r.zaokraglij("grzywna_od", "Grzywna od", grzywna_surowa, Zaokraglenie.GROSZ_W_GORE, (KKS_48_1,))
    mandat_do = r.iloczyn(
        "mandat_do", "Mandat do", placa, r.przepis("ordynacja.kks_krotnosc_mandatu"), przepisy=(KKS_48_2,),
    )
    prog = r.iloczyn("prog", "Próg wykroczenia skarbowego", placa, r.przepis("ordynacja.kks_krotnosc_progu"), przepisy=(KKS_53_3,))
    wykroczenie_surowe = r.iloraz(
        "wykroczenie_surowe", "Najniższa wpłata za wykroczenie przed zaokrągleniem", placa,
        r.przepis("ordynacja.kks_dzielnik_wykroczenia"), (KKS_143_1_PKT_2,),
    )
    wykroczenie_od = r.zaokraglij(
        "wykroczenie_od", "Najniższa wpłata za wykroczenie", wykroczenie_surowe, Zaokraglenie.GROSZ_W_GORE,
        (KKS_143_1_PKT_2,),
    )
    przestepstwo_surowe = r.iloraz(
        "przestepstwo_surowe", "Najniższa wpłata za przestępstwo przed zaokrągleniem", placa,
        r.przepis("ordynacja.kks_dzielnik_przestepstwa"), (KKS_143_1_PKT_2,),
    )
    przestepstwo_od = r.zaokraglij(
        "przestepstwo_od", "Najniższa wpłata za przestępstwo", przestepstwo_surowe, Zaokraglenie.GROSZ_W_GORE,
        (KKS_143_1_PKT_2,),
    )
    return r.wynik(grzywna_od, mandat_do, prog, wykroczenie_od, przestepstwo_od)


CZYNNY_ZAL = Wybor(
    "ordynacja.czynny_zal",
    OD,
    (Wiersz(Gdy(), czynny_zal, Okno(OD, None)),),
)

PROG_WYKROCZENIA = Wybor(
    "ordynacja.prog_wykroczenia",
    OD,
    (Wiersz(Gdy(), prog_wykroczenia, Okno(OD, None)),),
)

WIDELKI_KARY = Wybor(
    "ordynacja.widelki_kary",
    OD,
    (Wiersz(Gdy(), widelki_kary, Okno(OD, None)),),
)

WYBORY = (CZYNNY_ZAL, PROG_WYKROCZENIA, WIDELKI_KARY)

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.zal_e_us_organ",
    "ordynacja.kwota_kks_ujemna",
)
