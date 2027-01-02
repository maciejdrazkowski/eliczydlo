"""Reguły pojazdu VAT (art. 86a i 90b ustawy o VAT): odliczenie z VAT-26 i korekta po zmianie przeznaczenia. Niczego nie zapisuje."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.vat.dane_pojazd import DaneKorektyPojazdu, DanePojazdu, PodstawaPelnego, Zmiana
from eliczydlo.moduly.vat.dane_wpis import PrawoOdliczenia
from eliczydlo.moduly.vat.podstawy import (
    VAT_86A_3_1_B,
    VAT_86A_4_1,
    VAT_86A_4_2,
    VAT_86A_5_1_C,
    VAT_86A_12,
    VAT_86A_13,
    VAT_88_4,
    VAT_90B_1,
    VAT_90B_4,
    VAT_90B_6,
)
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa, Przepisy
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Najstarszy okres paczki N04-vat-2z4. Dane pojazdu są znane z tekstu z 2024 r., więc okres od 2025 r. jest pokryty.
OD_POJAZDU = date(2025, 1, 1)
KLUCZ_VAT26 = "vat.pojazd_vat26"
KLUCZ_PROG_SRODKA = "vat.korekta_prog_srodka"
# Podstawy art. 90b, z których korekta korzysta, a które nie były w śladzie: ust. 1 pkt 1 i 2 oraz ust. 5.
VAT_90B_1_PKT_1 = Podstawa("DU/2004/535", "art. 90b ust. 1 pkt 1")
VAT_90B_1_PKT_2 = Podstawa("DU/2004/535", "art. 90b ust. 1 pkt 2")
VAT_90B_2 = Podstawa("DU/2004/535", "art. 90b ust. 2")
VAT_90B_5 = Podstawa("DU/2004/535", "art. 90b ust. 5")

KODY_ODMOW: tuple[str, ...] = (
    "vat.pierwszy_wydatek_nieznany",
    "vat.tylko_czynny",
    "vat.zmiana_przed_nabyciem",
)


def zmiana_przed_nabyciem(pole: str) -> Odmowa:
    # Zmiana przed miesiącem nabycia nie ma czego korygować. Pole to dzień w formularzu, który podaje datę.
    return Odmowa(
        kod="vat.zmiana_przed_nabyciem",
        komunikat="Zmiana przeznaczenia jest przed miesiącem nabycia pojazdu.",
        co_dalej="Podaj dzień zmiany w miesiącu nabycia albo później.",
        pole=pole,
        przepisy=(VAT_90B_1,),
    )


def termin_vat26_z_jpk(termin: date, przeslanie_jpk: date | None) -> date:
    # Termin VAT-26 nie może być późniejszy niż dzień przesłania ewidencji, więc wygrywa wcześniejsza data.
    if przeslanie_jpk is not None and przeslanie_jpk < termin:
        return przeslanie_jpk
    return termin


def termin_vat26(przepisy: Przepisy, pierwszy_wydatek: date, przeslanie_jpk: date | None) -> date:
    return termin_vat26_z_jpk(przepisy.termin(KLUCZ_VAT26, pierwszy_wydatek, None).dzien, przeslanie_jpk)


def _podstawa_bez_ewidencji(podstawa: PodstawaPelnego) -> Podstawa:
    # Każda z tych podstaw zwalnia z ewidencji i daje pełne odliczenie, więc jej przepis idzie do śladu.
    match podstawa:
        case PodstawaPelnego.KONSTRUKCJA:
            return VAT_86A_4_2
        case PodstawaPelnego.DZIESIEC_OSOB:
            return VAT_86A_3_1_B
        case PodstawaPelnego.ODPRZEDAZ_NAJEM:
            return VAT_86A_5_1_C
        case _:
            raise ValueError(f"Podstawa {podstawa.name} nie zwalnia z ewidencji.")


def _pelny_z_ewidencji(r: Rachunek) -> Obliczenie:
    # Ewidencja potwierdza wyłączne używanie w działalności, więc cały VAT odlicza się na podstawie z ust. 4 pkt 1.
    r.ustal(
        "ewidencja_potwierdza", "Ewidencja potwierdza używanie wyłącznie w działalności", True,
        "Pojazd uznaje się za wykorzystywany wyłącznie do działalności.", (VAT_86A_4_1,),
    )
    return r.wynik(r.dana("udzial", "Część podatku do odliczenia", Decimal(1), Jednostka.ULAMEK))


def _po_zmianie(r: Rachunek, prawo: PrawoOdliczenia) -> Obliczenie:
    # Czynna zmiana przeznaczenia ustala udział ponad podstawę: użytek mieszany daje 50 %, firmowy pełne odliczenie.
    if prawo is PrawoOdliczenia.CZESCIOWE:
        r.ustal(
            "zmiana_przeznaczenia", "Czynna zmiana na użytek mieszany", True,
            "Ostatnia zmiana przeznaczenia ustala udział pojazdu.", (VAT_90B_1_PKT_1,),
        )
        return r.wynik(r.przepis("vat.pojazd_odliczenie_udzial", jako="udzial"))
    if prawo is PrawoOdliczenia.PELNE:
        r.ustal(
            "zmiana_przeznaczenia", "Czynna zmiana na użytek firmowy", True,
            "Ostatnia zmiana przeznaczenia ustala udział pojazdu.", (VAT_90B_1_PKT_2,),
        )
        return r.wynik(r.dana("udzial", "Część podatku do odliczenia", Decimal(1), Jednostka.ULAMEK))
    raise ValueError(f"Prawo {prawo.name} nie ustala udziału pojazdu, to błąd programu.")


def odliczenie_pojazd(r: Rachunek, d: DanePojazdu) -> Obliczenie:
    if d.prawo_po_zmianie is not None:
        return _po_zmianie(r, d.prawo_po_zmianie)
    if d.podstawa is PodstawaPelnego.BRAK:
        return r.wynik(r.przepis("vat.pojazd_odliczenie_udzial", jako="udzial"))
    if d.podstawa is not PodstawaPelnego.EWIDENCJA:
        # Bez ewidencji odlicza się cały VAT, bo przepis z podstawy (ust. 3 pkt 1 lit. b, ust. 4 pkt 2 albo ust. 5 pkt 1 lit. c) ją zwalnia.
        r.ustal("ewidencja_niewymagana", "Ewidencja przebiegu nie jest wymagana", True, "Pojazd nie wymaga ewidencji.", (_podstawa_bez_ewidencji(d.podstawa),))
        return r.wynik(r.dana("udzial", "Część podatku do odliczenia", Decimal(1), Jednostka.ULAMEK))
    if d.pierwszy_wydatek is None:
        raise Odmowa(
            kod="vat.pierwszy_wydatek_nieznany",
            komunikat="Nie podano dnia pierwszego wydatku na pojazd.",
            co_dalej="Wpisz datę pierwszej faktury.",
            pole="pierwszy_wydatek",
            przepisy=(VAT_86A_12,),
        )
    if d.zlozenie_vat26 is None:
        # Bez złożenia termin nie zmienia wyniku, więc go nie liczymy: aż do złożenia jest 50 %.
        return r.wynik(r.przepis("vat.pojazd_odliczenie_udzial", jako="udzial"))
    # Od pierwszego dnia miesiąca złożenia wynik jest pełny niezależnie od terminu (ust. 13).
    od = date(d.zlozenie_vat26.year, d.zlozenie_vat26.month, 1)
    if d.dzien >= od:
        return _pelny_z_ewidencji(r)
    # Przed tym dniem zależy od tego, czy złożenie było w terminie, więc termin liczy się dopiero tutaj.
    termin = r.termin(KLUCZ_VAT26, d.pierwszy_wydatek, jako="termin_wydatku")
    termin_dzien = termin_vat26_z_jpk(termin.dzien, d.przeslanie_jpk)
    r.ustal(
        "termin_vat26", "Termin złożenia VAT-26", termin_dzien,
        "Wcześniejszy z terminu i dnia przesłania ewidencji.", (VAT_86A_12,),
    )
    if d.zlozenie_vat26 <= termin_dzien:
        # Złożenie w terminie daje pełne odliczenie od wydatku.
        return _pelny_z_ewidencji(r)
    # Po terminie pełne odliczenie przychodzi dopiero od pierwszego dnia miesiąca złożenia (ust. 13).
    r.ustal("pelne_od", "Pełne odliczenie od", od, "Pierwszy dzień miesiąca złożenia po terminie.", (VAT_86A_13,))
    return r.wynik(r.przepis("vat.pojazd_odliczenie_udzial", jako="udzial"))


def korekta_pojazd(r: Rachunek, d: DaneKorektyPojazdu) -> Obliczenie:
    # Miesiąc nabycia to pierwszy, więc numer miesiąca zmiany liczy się od 1.
    numer_int = (d.miesiac_zmiany.od.year - d.miesiac_nabycia.od.year) * 12 + (
        d.miesiac_zmiany.od.month - d.miesiac_nabycia.od.month
    ) + 1
    if numer_int < 1:
        # Zmiana przed miesiącem nabycia nie ma czego korygować, a numer miesiąca byłby ujemny i zawyżyłby korektę.
        raise zmiana_przed_nabyciem("miesiac_zmiany")
    numer = r.dana("numer_miesiaca", "Numer miesiąca zmiany", Decimal(numer_int), Jednostka.MIESIACE)
    wartosc = r.dana("wartosc_poczatkowa", "Wartość początkowa pojazdu", d.wartosc_poczatkowa, Jednostka.ZL)
    prog = r.przepis(KLUCZ_PROG_SRODKA)
    ponizej = r.porownaj(
        "wartosc_do_progu", "Wartość początkowa do 15 000 zł", wartosc, Relacja.NIE_WIEKSZE, prog, (VAT_90B_6,),
    )
    # Pojazd o małej wartości koryguje się tylko w ciągu 12 miesięcy, większy ma okres z art. 90b ust. 1.
    limit = r.przepis(
        "vat.pojazd_korekta_miesiace_tani" if ponizej else "vat.pojazd_korekta_miesiace", jako="limit_miesiecy",
    )
    if r.porownaj("po_limicie", "Zmiana po końcu okresu korekty", numer, Relacja.WIEKSZE, limit, (VAT_90B_1,)):
        return r.wynik(
            numer,
            r.zero("korekta", "Korekta podatku", "Zmiana jest po końcu okresu korekty, więc korekty nie ma.", (VAT_90B_1,)),
        )
    # Mianownik to zawsze okres korekty z art. 90b ust. 1 (60 miesięcy). Ust. 6 ogranicza tylko okno do 12 miesięcy.
    okres = r.przepis("vat.pojazd_korekta_miesiace", jako="okres_rozliczenia")
    przed_zmiana = r.dana("miesiace_przed_zmiana", "Miesiące przed zmianą", Decimal(numer_int - 1), Jednostka.MIESIACE)
    pozostale = r.roznica("pozostale", "Pozostałe miesiące okresu", okres, przed_zmiana, przepisy=(VAT_90B_4,))
    udzial_przed = r.dana("udzial_przed", "Udział przed zmianą", d.udzial_przed, Jednostka.ULAMEK)
    if d.zmiana is Zmiana.NA_MIESZANE:
        # Użytek mieszany zostawia 50 % odliczenia (art. 86a ust. 1).
        udzial_po = r.przepis("vat.pojazd_odliczenie_udzial", jako="udzial_po")
    else:
        udzial_po = r.dana("udzial_po", "Udział po zmianie", Decimal(1), Jednostka.ULAMEK)
    # Powrót do mieszanego użytku to ust. 1 pkt 1 (obowiązany). Zwiększenie z 50 % to pkt 2 (uprawniony), a sprzedaż
    # dodatkowo ust. 2 (uznaje się wyłączne użycie w działalności do końca okresu korekty).
    if d.zmiana is Zmiana.NA_MIESZANE:
        podstawy_zmiany: tuple[Podstawa, ...] = (VAT_90B_1_PKT_1,)
    elif d.zmiana is Zmiana.SPRZEDAZ:
        podstawy_zmiany = (VAT_90B_1_PKT_2, VAT_90B_2)
    else:
        podstawy_zmiany = (VAT_90B_1_PKT_2,)
    roznica = r.roznica("roznica_udzialow", "Zmiana udziału", udzial_po, udzial_przed, przepisy=podstawy_zmiany)
    proporcja = r.dana("proporcja", "Proporcja z odliczenia", d.proporcja, Jednostka.ULAMEK)
    podatek = r.dana("podatek", "Podatek naliczony z zakupu", d.podatek, Jednostka.ZL)
    # Kwota korekty uwzględnia proporcję z art. 90 zastosowaną przy odliczeniu (ust. 5).
    iloczyn = r.iloczyn(
        "podatek_zmiany", "Podatek razem ze zmianą udziału", podatek, roznica, proporcja, przepisy=(VAT_90B_5,),
    )
    surowa = r.proporcja("korekta_surowa", "Korekta przed zaokrągleniem", iloczyn, pozostale, okres, (VAT_90B_1,))
    korekta = r.zaokraglij("korekta", "Korekta podatku", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (VAT_90B_1,))
    return r.wynik(numer, pozostale, korekta)


WYBOR_ODLICZENIE = Wybor(
    klucz="vat.odliczenie_pojazd",
    od=OD_POJAZDU,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=odliczenie_pojazd, okno=Okno(OD_POJAZDU, None)),
        Brak(
            gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)),
            stan=Stan.NIE_DOTYCZY,
            kod="vat.tylko_czynny",
            komunikat="Ta czynność dotyczy tylko czynnego podatnika VAT.",
            co_dalej="Sprawdź status VAT firmy na ten dzień.",
            okno=Okno(OD_POJAZDU, None),
            przepisy=(VAT_88_4,),
        ),
    ),
)

WYBOR_KOREKTA = Wybor(
    klucz="vat.korekta_pojazd",
    od=OD_POJAZDU,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=korekta_pojazd, okno=Okno(OD_POJAZDU, None)),
        Brak(
            gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)),
            stan=Stan.NIE_DOTYCZY,
            kod="vat.tylko_czynny",
            komunikat="Ta czynność dotyczy tylko czynnego podatnika VAT.",
            co_dalej="Sprawdź status VAT firmy na ten dzień.",
            okno=Okno(OD_POJAZDU, None),
            przepisy=(VAT_88_4,),
        ),
    ),
)

WYBORY: tuple[Wybor[DanePojazdu] | Wybor[DaneKorektyPojazdu], ...] = (WYBOR_ODLICZENIE, WYBOR_KOREKTA)
