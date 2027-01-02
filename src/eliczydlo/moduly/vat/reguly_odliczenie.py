"""Reguły odliczenia VAT: okres odliczenia, korekta przy zmianie prawa do odliczenia, faktury po utracie zwolnienia
i okres korekty VAT zakupu (art. 86, 88, 91, 106j i 113 ustawy o VAT).

Reguła podaje dzień, a miesiąc wybiera wołający. Każda odmowa ma kod z `KODY_ODMOW` albo kod wiersza `Brak`.
"""

from __future__ import annotations

from datetime import date, timedelta

from eliczydlo.moduly.vat.dane import (
    DaneFaktur,
    DaneKorekty,
    DaneKorektyZakupu,
    DaneOdliczenia,
    Kierunek,
    KierunekZmianyVat,
    RodzajZakupu,
)
from eliczydlo.moduly.vat.podstawy import (
    DAWNE_BRZMIENIE_DO,
    NOWE_BRZMIENIE_OD,
    OD,
    OD_K,
    USTAWA_2021_2076_1_4_A,
    USTAWA_2023_1598_11,
    VAT_29A_17,
    VAT_86_1,
    VAT_86_10,
    VAT_86_10B_1,
    VAT_86_10E,
    VAT_86_19A,
    VAT_86_19D,
    VAT_88_1,
    VAT_91_2,
    VAT_91_3,
    VAT_91_7,
    VAT_91_7A,
    VAT_91_7C,
    VAT_91_7D,
    VAT_91_7E,
    VAT_106J_1_1,
    VAT_113_5,
)
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "vat.brak_odpowiedzi_o_zakazie",
    "vat.brak_odpowiedzi_o_odliczeniu",
    "vat.jednorazowo_tylko_utrata",
    "vat.brak_wartosci_poczatkowej",
    "vat.brak_dnia_oddania",
    "vat.brak_proporcji_roku",
    "vat.brak_odpowiedzi_o_wykorzystaniu",
    "vat.brak_prawa_z_oryginalu",
    "vat.brak_warunkow_korekty",
    "vat.brak_przyczyny_zwiekszenia",
    "vat.korekta_zmiana_przed_oddaniem",
)

_NAZWA_KOREKTY = "Trzeba skorygować VAT z zakupu"
_NAZWA_KIERUNKU = "Korekta zwiększa albo zmniejsza odliczenie"
_NAZWA_DNIA_UJECIA = "Dzień, którego miesiąc przyjmuje korektę zakupu"
_NAZWA_RAZEM = "Zmniejszenie ująć razem z odliczeniem faktury"
_NAZWA_PIERWSZEGO_DNIA = "Pierwszy dzień okresu, w którym ująć korektę"
# Klucze lat korekty z art. 91 ust. 2: 5 lat dla rzeczy ruchomych, 10 lat dla nieruchomości.
_KLUCZE_LAT: dict[RodzajZakupu, str] = {
    RodzajZakupu.SRODEK_RUCHOMY: "vat.lata_korekty_srodka",
    RodzajZakupu.NIERUCHOMOSC: "vat.lata_korekty_nieruchomosci",
}


def _odmowa(kod: str, komunikat: str, co_dalej: str, pole: str, przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(kod=kod, komunikat=komunikat, co_dalej=co_dalej, pole=pole, przepisy=przepisy)


def _brak_tylko_czynny(od: date, przepisy: tuple[Podstawa, ...]) -> Brak:
    # Zwolniony podatnik nie odlicza VAT i nie koryguje go, więc reguła nie ma wyniku.
    return Brak(
        gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)),
        stan=Stan.NIE_DOTYCZY,
        kod="vat.tylko_czynny",
        komunikat="Firma jest zwolniona z VAT, a ta reguła dotyczy tylko czynnego podatnika.",
        co_dalej="Sprawdź, czy firma była czynnym podatnikiem VAT w dniu tej czynności.",
        okno=Okno(od, None),
        przepisy=przepisy,
    )


# Okres odliczenia.


def okres_odliczenia(r: Rachunek, d: DaneOdliczenia) -> Obliczenie:
    przepisy = (VAT_86_1, VAT_88_1)
    if d.odliczenie_dozwolone is None:
        raise _odmowa(
            "vat.brak_odpowiedzi_o_zakazie",
            "Nie wiadomo, czy tego zakupu nie obejmuje zakaz odliczenia.",
            "Zaznacz, czego dotyczy zakup.",
            "odliczenie_dozwolone",
            przepisy,
        )
    if not d.odliczenie_dozwolone or not d.zwiazek_z_opodatkowana:
        r.ustal(
            "odliczenie", "VAT można odliczyć", False, "Zakaz albo brak związku ze sprzedażą opodatkowaną.", przepisy
        )
        return r.wynik()
    r.ustal(
        "odliczenie", "VAT można odliczyć", True, "Zakup jest związany ze sprzedażą opodatkowaną, bez zakazu.", przepisy
    )
    najwczesniej = d.obowiazek_u_sprzedawcy
    if r.porownaj_dni(
        "faktura_pozniej", "Faktura otrzymana po obowiązku", d.otrzymanie, Relacja.WIEKSZE,
        d.obowiazek_u_sprzedawcy, (VAT_86_10, VAT_86_10B_1),
    ):
        najwczesniej = d.otrzymanie
    if d.zaplata_kasowa is not None and r.porownaj_dni(
        "zaplata_pozniej", "Zapłata przy metodzie kasowej po poprzednich dniach", d.zaplata_kasowa, Relacja.WIEKSZE,
        najwczesniej, (VAT_86_10E,),
    ):
        najwczesniej = d.zaplata_kasowa
    r.ustal(
        "najwczesniej", "Najwcześniejszy dzień odliczenia", najwczesniej,
        "Najpóźniejszy z dni: obowiązek u sprzedawcy, otrzymanie faktury i zapłata przy metodzie kasowej.",
        (VAT_86_10, VAT_86_10B_1, VAT_86_10E),
    )
    return r.wynik()


# Korekta przy zmianie prawa do odliczenia.


def _ustal_korekte(r: Rachunek, nabycie: bool, przepisy: tuple[Podstawa, ...]) -> None:
    r.ustal("korekta", _NAZWA_KOREKTY, True, "Zmiana prawa do odliczenia wymaga korekty.", przepisy)
    if nabycie:
        r.ustal("kierunek", _NAZWA_KIERUNKU, "zwieksza", "Nabycie prawa zwiększa odliczenie.", przepisy)
    else:
        r.ustal("kierunek", _NAZWA_KIERUNKU, "zmniejsza", "Utrata prawa zmniejsza odliczenie.", przepisy)


def _ustal_pierwszy_dzien(r: Rachunek, dzien: date, przepisy: tuple[Podstawa, ...]) -> None:
    r.ustal("pierwszy_dzien_ujecia", _NAZWA_PIERWSZEGO_DNIA, dzien, "Pierwszy dzień korekty w ewidencji.", przepisy)


def _bez_korekty_zmiany(r: Rachunek, powod: str, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    r.ustal("korekta", _NAZWA_KOREKTY, False, powod, przepisy)
    return r.wynik(r.zero("kwota_razem", "Korekta razem", powod, przepisy))


def _pelny_rok(r: Rachunek, nabycie: bool) -> bool:
    # Rok zmiany jest cały, gdy prawo powstaje 1 stycznia albo przestaje istnieć po 31 grudnia.
    if nabycie:
        return r.porownaj_dni(
            "pelny_rok_zmiany", "Nabycie 1 stycznia, rok zmiany jest cały", r.dzien, Relacja.ROWNE,
            date(r.dzien.year, 1, 1), (VAT_91_2,),
        )
    return r.porownaj_dni(
        "pelny_rok_zmiany", "Utrata 31 grudnia, rok zmiany jest cały", r.dzien, Relacja.ROWNE,
        date(r.dzien.year, 12, 31), (VAT_91_2,),
    )


def _dzien_zmiany(r: Rachunek, nabycie: bool) -> date:
    # Przy nabyciu pierwszy dzień z prawem jest dniem zmiany, a przy utracie dniem zmiany jest pierwszy dzień bez prawa,
    # bo na ten dzień przypada zmiana prawa (art. 91 ust. 7c i 7d). Dzień `na_dzien` przy utracie to ostatni dzień z prawem.
    if nabycie:
        return r.dzien
    return r.dzien + timedelta(days=1)


def _towar(r: Rachunek, d: DaneKorekty, podatek: Kwota, nabycie: bool) -> Obliczenie:
    if d.niewykorzystany is None:
        raise _odmowa(
            "vat.brak_odpowiedzi_o_wykorzystaniu",
            "Nie wiadomo, czy towar był wykorzystany przed zmianą.",
            "Zaznacz, czy towar był jeszcze w firmie w dniu zmiany.",
            "niewykorzystany",
            (VAT_91_7D,),
        )
    if not d.niewykorzystany:
        return _bez_korekty_zmiany(r, "Towar został wykorzystany przed zmianą, więc korekty nie ma.", (VAT_91_7D,))
    _ustal_korekte(r, nabycie, (VAT_91_7D,))
    _ustal_pierwszy_dzien(r, _dzien_zmiany(r, nabycie), (VAT_91_7D,))
    return r.wynik(r.suma("kwota_razem", "Korekta razem", podatek, przepisy=(VAT_91_7D,)))


def _bez_progu(r: Rachunek, d: DaneKorekty, podatek: Kwota, nabycie: bool) -> Obliczenie:
    # Pozostałe rzeczy używane i rzeczy do progu korekty: cała kwota, gdy zmiana mieści się w 12 miesiącach od oddania.
    if d.koniec_okresu_oddania is None:
        raise _odmowa(
            "vat.brak_dnia_oddania",
            "Brakuje dnia oddania do używania.",
            "Wpisz, od kiedy firma używa tej rzeczy.",
            "koniec_okresu_oddania",
            (VAT_91_7C,),
        )
    przesuniecie = r.przepis("vat.miesiecy_korekty_7c")
    granica = r.przesun(
        "granica", "Koniec 12 miesięcy od końca okresu oddania", d.koniec_okresu_oddania, przesuniecie, (VAT_91_7C,)
    )
    if nabycie:
        # Przy nabyciu prawa dzień zmiany jest pierwszym dniem z prawem, więc granica wchodzi do okna.
        w_terminie = r.porownaj_dni(
            "w_terminie", "Nabycie prawa nie później niż granica", r.dzien, Relacja.NIE_WIEKSZE, granica, (VAT_91_7C,)
        )
    else:
        # Przy utracie prawa dzień zmiany jest ostatnim dniem z prawem, więc granica jest poza oknem.
        w_terminie = r.porownaj_dni(
            "w_terminie", "Utrata prawa przed granicą", r.dzien, Relacja.MNIEJSZE, granica, (VAT_91_7C,)
        )
    if not w_terminie:
        return _bez_korekty_zmiany(r, "Od końca okresu oddania upłynęło 12 miesięcy, więc korekty nie ma.", (VAT_91_7C,))
    _ustal_korekte(r, nabycie, (VAT_91_7C,))
    _ustal_pierwszy_dzien(r, _dzien_zmiany(r, nabycie), (VAT_91_7C,))
    return r.wynik(r.suma("kwota_razem", "Korekta razem", podatek, przepisy=(VAT_91_7C,)))


def _ponad_prog(r: Rachunek, d: DaneKorekty, podatek: Kwota, nabycie: bool) -> Obliczenie:
    # Korekta rozkłada się na lata, a za rok zmiany liczy się według proporcji sprzedaży.
    if d.rok_oddania is None:
        raise _odmowa(
            "vat.brak_dnia_oddania",
            "Brakuje roku oddania do używania.",
            "Wpisz, od kiedy firma używa tej rzeczy.",
            "rok_oddania",
            (VAT_91_2,),
        )
    rok_oddania = r.dana("rok_oddania", "Rok oddania do używania", d.rok_oddania, Jednostka.LATA)
    lata = r.przepis(_KLUCZE_LAT[d.rodzaj])
    rok_konca = r.suma("rok_konca", "Ostatni rok korekty", rok_oddania, lata, przepisy=(VAT_91_2,))
    rok_zmiany = r.dana("rok_pierwszej_korekty", "Rok zmiany prawa", d.rok_pierwszej_korekty, Jednostka.LATA)
    if r.porownaj(
        "zmiana_przed_oddaniem", "Zmiana prawa przed rokiem oddania", rok_zmiany, Relacja.MNIEJSZE, rok_oddania,
        (VAT_91_2,),
    ):
        # Okres korekty liczy się od roku oddania, więc zmiana przed tym rokiem nie daje lat z tej samej arytmetyki.
        raise _odmowa(
            "vat.korekta_zmiana_przed_oddaniem",
            "Zmiana prawa była przed rokiem oddania do używania, a program nie liczy takiej korekty.",
            "Zmiana przed oddaniem wymaga rozstrzygnięcia poza programem, na przykład z doradcą podatkowym.",
            "rok_pierwszej_korekty",
            (VAT_91_2,),
        )
    if not r.porownaj(
        "okres_korekty_trwa", "Okres korekty jeszcze trwa", rok_zmiany, Relacja.MNIEJSZE, rok_konca, (VAT_91_2,)
    ):
        return _bez_korekty_zmiany(r, "Okres korekty już minął, więc korekty nie ma.", (VAT_91_2,))
    lata_pozostale = r.roznica("lata_pozostale", "Pozostałe lata korekty", rok_konca, rok_zmiany, przepisy=(VAT_91_2,))
    dokladna = r.iloraz("kwota_roczna_dokladna", "Korekta za jeden rok, dokładnie", podatek, lata, przepisy=(VAT_91_2,))
    kwota_roczna = r.zaokraglij(
        "kwota_roczna", "Korekta za jeden pełny rok", dokladna, Zaokraglenie.GROSZ_OD_POLOWY, (VAT_91_2,)
    )
    kwota_pelna = r.iloczyn(
        "kwota_pelna", "Korekta za cały pozostały okres", kwota_roczna, lata_pozostale, przepisy=(VAT_91_2,)
    )
    _ustal_korekte(r, nabycie, (VAT_91_7,))
    if d.jednorazowo:
        # Jednorazowa korekta idzie od razu za cały okres, więc nie czeka na proporcję roku zmiany.
        _ustal_pierwszy_dzien(r, r.dzien, (VAT_91_7E,))
        razem = r.suma("kwota_razem", "Korekta razem", kwota_pelna, przepisy=(VAT_91_7E,))
        return r.wynik(razem, kwota_roczna, lata_pozostale)
    # Korekty roku zmiany nie ujmuje się w roku zmiany, tylko od 1 stycznia następnego roku.
    _ustal_pierwszy_dzien(r, date(int(d.rok_pierwszej_korekty) + 1, 1, 1), (VAT_91_3,))
    if _pelny_rok(r, nabycie):
        razem = r.suma("kwota_razem", "Korekta razem", kwota_pelna, przepisy=(VAT_91_2,))
        return r.wynik(razem, kwota_roczna, lata_pozostale)
    if d.proporcja_roku_zmiany is None:
        raise _odmowa(
            "vat.brak_proporcji_roku",
            "Brakuje proporcji sprzedaży za rok zmiany.",
            "Policz proporcję po zakończeniu roku i wróć do korekty.",
            "proporcja_roku_zmiany",
            (VAT_91_2,),
        )
    proporcja = r.dana("proporcja_roku_zmiany", "Proporcja sprzedaży za rok zmiany", d.proporcja_roku_zmiany, Jednostka.ULAMEK)
    czesc_dokladna = r.iloczyn(
        "czesc_roku_zmiany_dokladna", "Korekta za rok zmiany, dokładnie", kwota_roczna, proporcja, przepisy=(VAT_91_2,)
    )
    czesc = r.zaokraglij(
        "czesc_roku_zmiany", "Część z prawem do odliczenia za rok zmiany", czesc_dokladna,
        Zaokraglenie.GROSZ_OD_POLOWY, (VAT_91_2,),
    )
    if nabycie:
        rata = r.suma("rata_roku_zmiany", "Korekta za rok zmiany", czesc, przepisy=(VAT_91_2,))
    else:
        rata = r.roznica("rata_roku_zmiany", "Korekta za rok zmiany", kwota_roczna, czesc, przepisy=(VAT_91_2,))
    poza_rokiem = r.roznica(
        "korekta_poza_rokiem_zmiany", "Korekta za lata poza rokiem zmiany", kwota_pelna, kwota_roczna, przepisy=(VAT_91_2,)
    )
    razem = r.suma("kwota_razem", "Korekta razem", poza_rokiem, rata, przepisy=(VAT_91_2,))
    return r.wynik(razem, kwota_roczna, lata_pozostale, czesc, rata)


def korekta_zmiany_prawa(r: Rachunek, d: DaneKorekty) -> Obliczenie:
    nabycie = d.kierunek is Kierunek.NABYCIE_PRAWA
    if nabycie and d.jednorazowo:
        raise _odmowa(
            "vat.jednorazowo_tylko_utrata",
            "Jednorazowa korekta dotyczy tylko przejścia na zwolnienie.",
            "Odznacz korektę jednorazową.",
            "jednorazowo",
            (VAT_91_7E,),
        )
    # Stan przed tą zmianą, czyli po wcześniejszych korektach, art. 91 ust. 7a. Przy pierwszej zmianie to stan z zakupu.
    if d.odliczono_przed_zmiana is None:
        raise _odmowa(
            "vat.brak_odpowiedzi_o_odliczeniu",
            "Nie wiadomo, czy VAT z tego zakupu był odliczony przed tą zmianą.",
            "Zaznacz, czy VAT był odliczony tuż przed tą zmianą.",
            "odliczono_przed_zmiana",
            (VAT_91_7,),
        )
    odliczono = d.odliczono_przed_zmiana
    if (nabycie and odliczono) or (not nabycie and not odliczono):
        return _bez_korekty_zmiany(r, "Zmiana prawa nie zmienia odliczonego VAT, więc korekty nie ma.", (VAT_91_7,))
    podatek = r.dana("podatek", "VAT z faktury zakupu", d.podatek, Jednostka.ZL)
    if d.rodzaj is RodzajZakupu.TOWAR_LUB_MATERIAL:
        return _towar(r, d, podatek, nabycie)
    if d.rodzaj is RodzajZakupu.POZOSTALE_UZYWANE:
        return _bez_progu(r, d, podatek, nabycie)
    if d.wartosc_poczatkowa is None:
        raise _odmowa(
            "vat.brak_wartosci_poczatkowej",
            "Brakuje wartości początkowej środka.",
            "Wpisz ją z ewidencji środków trwałych.",
            "wartosc_poczatkowa",
            (VAT_91_7A,),
        )
    wartosc = r.dana("wartosc_poczatkowa", "Wartość początkowa środka", d.wartosc_poczatkowa, Jednostka.ZL)
    prog = r.przepis("vat.prog_korygowania_srodka")
    if r.porownaj("ponad_prog", "Wartość środka ponad próg korekty", wartosc, Relacja.WIEKSZE, prog, (VAT_91_7A,)):
        return _ponad_prog(r, d, podatek, nabycie)
    return _bez_progu(r, d, podatek, nabycie)


# Faktury po utracie zwolnienia.


def faktury_do_korekty(r: Rachunek, d: DaneFaktur) -> Obliczenie:
    kolejnosc_utraty = r.dana(
        "kolejnosc_utraty", "Kolejność faktury z dnia utraty", d.kolejnosc_utraty, Jednostka.SZTUKI
    )
    potrzebna = False
    for faktura in d.faktury:
        kolejnosc = r.dana(
            f"kolejnosc.{faktura.id}", f"Kolejność faktury {faktura.id}", faktura.kolejnosc, Jednostka.SZTUKI
        )
        po_utracie = r.porownaj(
            f"po_utracie.{faktura.id}", f"Faktura {faktura.id} po utracie zwolnienia",
            kolejnosc, Relacja.NIE_MNIEJSZE, kolejnosc_utraty, (VAT_106J_1_1,),
        )
        do_korekty = po_utracie and faktura.zwolniona
        r.ustal(
            f"faktura.{faktura.id}", f"Faktura {faktura.id} do korekty", do_korekty,
            "Faktura wystawiona po utracie zwolnienia, jako zwolniona, trzeba ją skorygować.",
            (VAT_106J_1_1, VAT_113_5),
        )
        potrzebna = potrzebna or do_korekty
    r.ustal(
        "korekta_potrzebna", "Są faktury do korekty", potrzebna,
        "Korekta jest potrzebna, gdy choć jedna faktura wymaga korekty.", (VAT_106J_1_1, VAT_113_5),
    )
    return r.wynik()


# Okres korekty VAT zakupu u nabywcy.


def _ustal_korekte_zakupu(r: Rachunek, kierunek: str, przepisy: tuple[Podstawa, ...]) -> None:
    r.ustal("korekta", _NAZWA_KOREKTY, True, "Korekta zmienia odliczony VAT z zakupu.", przepisy)
    r.ustal("kierunek", _NAZWA_KIERUNKU, kierunek, "Korekta zwiększa albo zmniejsza odliczenie.", przepisy)


def _ustal_dzien_ujecia(r: Rachunek, dzien: date, przepisy: tuple[Podstawa, ...]) -> None:
    r.ustal("dzien_ujecia", _NAZWA_DNIA_UJECIA, dzien, "Korekta ujmuje się w okresie, w którym przypada ten dzień.", przepisy)


def _dzien_uzgodnienia(r: Rachunek, d: DaneKorektyZakupu) -> date:
    # Przy dawnym brzmieniu dzień ujęcia to dzień uzgodnienia, a gdy warunki spełniono później, dzień spełnienia.
    if d.warunki_uzgodniono is None:
        raise _odmowa(
            "vat.brak_warunkow_korekty",
            "Brakuje dnia uzgodnienia warunków obniżki.",
            "Wpisz oba dni, na przykład z umowy lub wiadomości.",
            "warunki_uzgodniono",
            (USTAWA_2021_2076_1_4_A,),
        )
    if d.warunki_spelniono is None:
        raise _odmowa(
            "vat.brak_warunkow_korekty",
            "Brakuje dnia spełnienia warunków obniżki.",
            "Wpisz oba dni, na przykład z umowy lub wiadomości.",
            "warunki_spelniono",
            (USTAWA_2021_2076_1_4_A,),
        )
    if r.porownaj_dni(
        "spelniono_pozniej", "Warunki spełnione po uzgodnieniu", d.warunki_spelniono, Relacja.WIEKSZE,
        d.warunki_uzgodniono, (USTAWA_2021_2076_1_4_A,),
    ):
        return d.warunki_spelniono
    return d.warunki_uzgodniono


def _zmniejszenie(r: Rachunek, d: DaneKorektyZakupu, *, uzgodnienie: bool) -> Obliczenie:
    if d.odliczono_oryginal is None:
        raise _odmowa(
            "vat.brak_odpowiedzi_o_odliczeniu",
            "Nie wiadomo, czy VAT z poprawianej faktury był odliczony.",
            "Zaznacz, czy VAT z faktury odliczono.",
            "odliczono_oryginal",
            (VAT_86_19A,),
        )
    _ustal_korekte_zakupu(r, "zmniejsza", (VAT_86_19A,))
    if not d.odliczono_oryginal:
        # Gdy oryginału nie odliczono, zmniejszenie wchodzi w tym samym okresie co odliczenie faktury, bez dnia.
        r.ustal(
            "razem_z_odliczeniem", _NAZWA_RAZEM, True,
            "Oryginał nie był odliczony, więc zmniejszenie idzie razem z odliczeniem.", (VAT_86_19A,),
        )
        return r.wynik()
    r.ustal(
        "razem_z_odliczeniem", _NAZWA_RAZEM, False,
        "Oryginał był odliczony, więc zmniejszenie ma własny dzień ujęcia.", (VAT_86_19A,),
    )
    if not uzgodnienie:
        _ustal_dzien_ujecia(r, d.otrzymano, (VAT_86_19A,))
        return r.wynik()
    if d.ustrukturyzowana:
        # Dawne brzmienie: przy fakturze korygującej ustrukturyzowanej liczy się dzień otrzymania w KSeF, bez warunków.
        _ustal_dzien_ujecia(r, d.otrzymano, (VAT_86_19D, USTAWA_2023_1598_11))
        return r.wynik()
    dzien = _dzien_uzgodnienia(r, d)
    _ustal_dzien_ujecia(r, dzien, (USTAWA_2021_2076_1_4_A, USTAWA_2023_1598_11))
    return r.wynik()


def _zwiekszenie(r: Rachunek, d: DaneKorektyZakupu) -> Obliczenie:
    if d.dzien_przyczyny is None:
        raise _odmowa(
            "vat.brak_przyczyny_zwiekszenia",
            "Brakuje dnia, w którym powstała przyczyna podwyżki.",
            "Wpisz ten dzień. Przy błędzie w fakturze podaj datę sprzedaży z tej faktury.",
            "dzien_przyczyny",
            (VAT_29A_17,),
        )
    _ustal_korekte_zakupu(r, "zwieksza", (VAT_29A_17,))
    # Podwyżka idzie w okresie, w którym powstała przyczyna, ale nie wcześniej niż w okresie otrzymania faktury.
    if r.porownaj_dni(
        "otrzymano_pozniej", "Faktura otrzymana po przyczynie zwiększenia", d.otrzymano, Relacja.WIEKSZE,
        d.dzien_przyczyny, (VAT_86_10, VAT_86_10B_1, VAT_29A_17),
    ):
        _ustal_dzien_ujecia(r, d.otrzymano, (VAT_86_10B_1, VAT_29A_17))
    else:
        _ustal_dzien_ujecia(r, d.dzien_przyczyny, (VAT_29A_17,))
    return r.wynik()


def _korekta_zakupu(r: Rachunek, d: DaneKorektyZakupu, *, uzgodnienie: bool) -> Obliczenie:
    if d.prawo_do_odliczenia is None:
        raise _odmowa(
            "vat.brak_prawa_z_oryginalu",
            "Nie wiadomo, czy VAT z poprawianej faktury można było odliczyć.",
            "Zaznacz, czy było prawo do odliczenia.",
            "prawo_do_odliczenia",
            (VAT_86_19A,),
        )
    if not d.prawo_do_odliczenia:
        r.ustal("korekta", _NAZWA_KOREKTY, False, "Nie było prawa do odliczenia, więc korekty nie ma.", (VAT_86_19A,))
        return r.wynik()
    if d.kierunek is KierunekZmianyVat.ZWIEKSZENIE:
        return _zwiekszenie(r, d)
    return _zmniejszenie(r, d, uzgodnienie=uzgodnienie)


def korekta_zakupu_uzgodnienie(r: Rachunek, d: DaneKorektyZakupu) -> Obliczenie:
    return _korekta_zakupu(r, d, uzgodnienie=True)


def korekta_zakupu_otrzymanie(r: Rachunek, d: DaneKorektyZakupu) -> Obliczenie:
    return _korekta_zakupu(r, d, uzgodnienie=False)


WYBOR_OKRES_ODLICZENIA = Wybor(
    klucz="vat.okres_odliczenia",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=okres_odliczenia, okno=Okno(OD, None)),
        _brak_tylko_czynny(OD, (VAT_86_1,)),
    ),
)

WYBOR_KOREKTA_ZMIANY_PRAWA = Wybor(
    klucz="vat.korekta_zmiany_prawa",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=korekta_zmiany_prawa, okno=Okno(OD, None)),
        _brak_tylko_czynny(OD, (VAT_91_2,)),
    ),
)

WYBOR_FAKTURY_DO_KOREKTY = Wybor(
    klucz="vat.faktury_do_korekty",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=faktury_do_korekty, okno=Okno(OD, None)),
        _brak_tylko_czynny(OD, (VAT_106J_1_1,)),
    ),
)

WYBOR_OKRES_KOREKTY_ZAKUPU = Wybor(
    klucz="vat.okres_korekty_zakupu",
    od=OD_K,
    wiersze=(
        Wiersz(
            gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=korekta_zakupu_uzgodnienie, okno=Okno(OD_K, DAWNE_BRZMIENIE_DO)
        ),
        Wiersz(
            gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=korekta_zakupu_otrzymanie, okno=Okno(NOWE_BRZMIENIE_OD, None)
        ),
        _brak_tylko_czynny(OD_K, (VAT_86_19A,)),
    ),
)

WYBORY: tuple[Wybor[DaneOdliczenia] | Wybor[DaneKorekty] | Wybor[DaneFaktur] | Wybor[DaneKorektyZakupu], ...] = (
    WYBOR_OKRES_ODLICZENIA,
    WYBOR_KOREKTA_ZMIANY_PRAWA,
    WYBOR_FAKTURY_DO_KOREKTY,
    WYBOR_OKRES_KOREKTY_ZAKUPU,
)
