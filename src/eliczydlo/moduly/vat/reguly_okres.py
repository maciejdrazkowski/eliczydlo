"""Reguły okresu rozliczeniowego VAT: miesiąc albo kwartał, powrót do miesięcy, limit spółki i ostrzeżenie o limicie.

Każda reguła zapisuje w śladzie `okres` i `powod`. Terminy z przepisów idą przez `r.termin`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.vat.dane_okres import (
    DaneLimituSpolki,
    DaneOkresu,
    DaneOstrzezenia,
    DanePowrotu,
    Droga,
    RodzajOkresu,
)
from eliczydlo.moduly.vat.podstawy import (
    VAT_88_4,
    VAT_99_3_PKT_2,
    VAT_99_3A,
    VAT_99_3A_PKT_1,
    VAT_99_3A_PKT_2,
    VAT_99_3E,
    VAT_99_4,
    VAT_99_4A,
    VAT_99_4B,
    VAT_99_6,
    VAT_113_1,
)
from eliczydlo.silnik.firma import Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Najstarszy tekst, z którego czytamy wartości tej paczki: DU/2025/775, stan 16.05.2025.
OD = date(2025, 5, 16)

# Progi ostrzeżenia to wartości programu, a nie ustawy, więc stoją w kodzie.
PROG_OSTRZEZENIA = Decimal("0.80")
PROG_ALARMU = Decimal("0.95")

KODY_ODMOW: tuple[str, ...] = (
    "vat.sprzedaz_nieznana",
    "vat.kurs_nieznany",
    "vat.status_malego_nieznany",
    "vat.rejestracja_nieznana",
    "vat.brak_zawiadomienia",
    "vat.zal15_nieznany",
    "vat.czestotliwosc_nieznana",
    "vat.powrot_za_wczesnie",
    "vat.limit_spolki_nie_dotyczy",
    "vat.limit_nie_dotyczy",
    "vat.tylko_czynny",
    "vat.kwartal_nieznany",
    "vat.miesiac_nieznany",
    "vat.zal15_zakres",
)

_OPIS_OKRESU: dict[RodzajOkresu, str] = {
    RodzajOkresu.MIESIAC: "Deklaracje składa się za każdy miesiąc.",
    RodzajOkresu.KWARTAL: "Deklaracje składa się za kwartał.",
}

_OPIS_POWODU: dict[str, str] = {
    "bez_wyboru": "Firma nie wybrała, czy rozlicza się miesiącami, czy kwartałami.",
    "rejestracja": "Po rejestracji do VAT obowiązuje 12 miesięcy rozliczeń miesięcznych.",
    "zalacznik_15": "Sprzedaż towarów z załącznika nr 15 przekroczyła 50 000 zł w miesiącu.",
    "import_33a": "Import towarów na zasadach art. 33a wyłącza rozliczenia kwartalne.",
    "platnosci": "Naruszenie obowiązku płatności kartą wyłącza rozliczenia kwartalne.",
    "utrata_prawa": "Utrata prawa do rozliczeń kwartalnych.",
    "nie_maly": "Firma nie jest małym podatnikiem ani spółką w limicie.",
    "po_terminie": "Zawiadomienie o kwartalnych deklaracjach złożono po terminie.",
    "metoda_kasowa": "Metoda kasowa daje rozliczenia kwartalne bez zawiadomienia.",
    "zawiadomienie": "Zawiadomienie o kwartalnych deklaracjach złożono w terminie.",
}


def _poczatek_kwartalu(dzien: date) -> date:
    return date(dzien.year, 3 * ((dzien.month - 1) // 3) + 1, 1)


def _poczatek_nastepnego_kwartalu(dzien: date) -> date:
    return _przesuniety(_poczatek_kwartalu(dzien), 3)


def _miesiac_w_kwartale(dzien: date) -> int:
    # Pierwszy, drugi albo trzeci miesiąc kwartału, licząc od 1.
    return (dzien.month - 1) % 3 + 1


def _przesuniety(dzien: date, o: int) -> date:
    # Pierwszy dzień miesiąca oddalonego od miesiąca `dzien` o `o` miesięcy.
    rok, miesiac_0 = divmod(dzien.year * 12 + (dzien.month - 1) + o, 12)
    return date(rok, miesiac_0 + 1, 1)


def _miesiac_tekst(miesiac: Okres) -> str:
    return f"{miesiac.od.month:02d}.{miesiac.od.year}"


def _wynik(
    r: Rachunek, rodzaj: RodzajOkresu, powod: str, kwartal: Okres, zdarzenie: date | None = None
) -> Obliczenie:
    # Termin za pierwszy miesiąc powstaje, gdy zdarzenie wypadło w drugim miesiącu kwartału (art. 99 ust. 3c pkt 1).
    if zdarzenie is not None and rodzaj is RodzajOkresu.MIESIAC:
        drugi = _przesuniety(kwartal.od, 1)
        koniec_drugiego = r.koniec_miesiaca("koniec_drugiego_miesiaca", "Koniec drugiego miesiąca kwartału", drugi, ())
        if drugi <= zdarzenie <= koniec_drugiego:
            r.termin("vat.dzien_deklaracji", koniec_drugiego, jako="termin_pierwszego_miesiaca")
    r.ustal("okres", "Okres rozliczeniowy", rodzaj.name, _OPIS_OKRESU[rodzaj], ())
    r.ustal("powod", "Powód wyboru okresu", powod, _OPIS_POWODU[powod], ())
    return r.wynik()


def _wylaczenie_zdarzenia(
    r: Rachunek,
    kwartal: Okres,
    zdarzenie: date,
    liczba_miesiecy: Kwota,
    etykieta: str,
    przepisy: tuple[Podstawa, ...],
) -> bool:
    # Wyłączenie zaczyna się od kwartału zdarzenia, gdy wypadło w jego 1. lub 2. miesiącu, a od następnego, gdy w 3.
    # Kończy się `liczba_miesiecy` po ostatnim miesiącu kwartału zdarzenia.
    poczatek_kwartalu = _poczatek_kwartalu(zdarzenie)
    if _miesiac_w_kwartale(zdarzenie) == 3:
        poczatek = _poczatek_nastepnego_kwartalu(zdarzenie)
    else:
        poczatek = poczatek_kwartalu
    ostatni_miesiac = _przesuniety(poczatek_kwartalu, 2)
    po_wylaczeniu = r.przesun(
        f"{etykieta}.po_miesiacach", "Miesiąc, po którym wyłączenie się kończy", ostatni_miesiac, liczba_miesiecy,
        przepisy,
    )
    koniec = r.koniec_miesiaca(f"{etykieta}.koniec", "Koniec wyłączenia", po_wylaczeniu, przepisy)
    zaczyna_sie = r.porownaj_dni(
        f"{etykieta}.zaczyna", "Wyłączenie zaczyna się nie później niż kwartał", poczatek, Relacja.NIE_WIEKSZE,
        kwartal.od, przepisy,
    )
    trwa = r.porownaj_dni(
        f"{etykieta}.trwa", "Wyłączenie trwa w pierwszym dniu kwartału", kwartal.od, Relacja.NIE_WIEKSZE, koniec,
        przepisy,
    )
    return zaczyna_sie and trwa


def regula_limit_spolki(r: Rachunek, d: DaneLimituSpolki) -> Obliczenie:
    if d.sprzedaz_brutto is None:
        raise Odmowa(
            "vat.sprzedaz_nieznana",
            "Nie podano sprzedaży z poprzedniego roku.",
            "Wpisz ją razem z podatkiem, także zero.",
            pole="sprzedaz_brutto",
        )
    if d.kurs_euro is None:
        raise Odmowa(
            "vat.kurs_nieznany",
            "Brakuje kursu euro z pierwszego dnia roboczego października.",
            "Pobierz albo wpisz kurs NBP.",
            pole="kurs_euro",
        )
    limit_euro = r.przepis("vat.kwartalny_ryczalt_spolki_euro")
    kurs = r.dana("kurs_euro", "Kurs euro z pierwszego dnia roboczego października", d.kurs_euro, Jednostka.ZL_ZA_EUR)
    limit_surowy = r.przelicz("limit_przed_zaokragleniem", "Limit w złotych przed zaokrągleniem", limit_euro, kurs)
    limit = r.zaokraglij(
        "limit_zl", "Limit dla spółki", limit_surowy, Zaokraglenie.TYSIAC_ZL_OD_POLOWY, (VAT_99_3_PKT_2,)
    )
    sprzedaz = r.dana("sprzedaz", "Sprzedaż z poprzedniego roku", d.sprzedaz_brutto, Jednostka.ZL)
    r.porownaj("w_limicie", "Sprzedaż mieści się w limicie", sprzedaz, Relacja.NIE_WIEKSZE, limit, (VAT_99_3_PKT_2,))
    return r.wynik(limit)


def regula_okres(r: Rachunek, d: DaneOkresu) -> Obliczenie:
    kwartal = d.kwartal
    if d.droga is None:
        return _wynik(r, RodzajOkresu.MIESIAC, "bez_wyboru", kwartal)
    # Krok 2: rejestracja wyłącza kwartały na 12 miesięcy od miesiąca rejestracji włącznie.
    if d.rejestracja is None:
        raise Odmowa(
            "vat.rejestracja_nieznana",
            "Nie podano dnia rejestracji do VAT.",
            "Wpisz go z potwierdzenia rejestracji.",
            pole="rejestracja",
        )
    miesiac_rejestracji = date(d.rejestracja.year, d.rejestracja.month, 1)
    koniec_wylaczenia = r.przesun(
        "rejestracja.koniec", "Pierwszy dzień po wyłączeniu po rejestracji", miesiac_rejestracji,
        r.przepis("vat.kwartal_rejestracja"), (VAT_99_3A_PKT_1,),
    )
    w_wylaczeniu_od = r.porownaj_dni(
        "rejestracja.od", "Kwartał zaczyna się po miesiącu rejestracji", miesiac_rejestracji, Relacja.NIE_WIEKSZE,
        kwartal.od, (VAT_99_3A_PKT_1,),
    )
    w_wylaczeniu_do = r.porownaj_dni(
        "rejestracja.do", "Kwartał zaczyna się przed końcem wyłączenia", kwartal.od, Relacja.MNIEJSZE,
        koniec_wylaczenia, (VAT_99_3A_PKT_1,),
    )
    if w_wylaczeniu_od and w_wylaczeniu_do:
        return _wynik(r, RodzajOkresu.MIESIAC, "rejestracja", kwartal)
    # Krok 3: załącznik 15. Trzeba znać 12 miesięcy sprzed kwartału i jego trzy miesiące.
    prog = r.przepis("vat.kwartal_zal15_prog")
    liczba_kwartalow = int(r.przepis("vat.kwartal_zal15_kwartaly").wartosc)
    przed = tuple(
        Okres.miesiac(miesiac.year, miesiac.month)
        for miesiac in (_przesuniety(kwartal.od, -krok) for krok in range(3 * liczba_kwartalow, 0, -1))
    )
    w_kwartale = tuple(
        Okres.miesiac(miesiac.year, miesiac.month)
        for miesiac in (_przesuniety(kwartal.od, krok) for krok in range(3))
    )
    wszystkie = (*przed, *w_kwartale)
    wpisy = {wpis.miesiac.od: wpis.netto for wpis in d.zal15}
    for miesiac in wszystkie:
        if miesiac.od not in wpisy:
            raise Odmowa(
                "vat.zal15_nieznany",
                f"Nie wiadomo, ile wyniosła w {_miesiac_tekst(miesiac)} sprzedaż towarów z załącznika nr 15.",
                "Wpisz kwotę netto albo zaznacz, że firma ich nie sprzedaje.",
                pole="zal15",
            )
    przekroczenie: date | None = None
    for numer, miesiac in enumerate(wszystkie):
        netto = r.dana(
            f"zal15.{miesiac.od:%Y-%m}.netto", f"Sprzedaż z załącznika 15 w {_miesiac_tekst(miesiac)}",
            wpisy[miesiac.od], Jednostka.ZL,
        )
        wieksze = r.porownaj(
            f"zal15.{miesiac.od:%Y-%m}", f"Sprzedaż w {_miesiac_tekst(miesiac)} przekracza próg",
            netto, Relacja.WIEKSZE, prog, (VAT_99_3A_PKT_2,),
        )
        # Przekroczenie w 3. miesiącu kwartału nie zmienia tego kwartału, tylko następny (art. 99 ust. 3c pkt 2).
        trzeci_miesiac_kwartalu = numer == len(przed) + 2
        if wieksze and not trzeci_miesiac_kwartalu and przekroczenie is None:
            przekroczenie = miesiac.od
    if przekroczenie is not None:
        return _wynik(r, RodzajOkresu.MIESIAC, "zalacznik_15", kwartal, przekroczenie)
    # Krok 4: każdy import z art. 33a osobno.
    liczba_importu = r.przepis("vat.kwartal_po_imporcie")
    for numer, importu in enumerate(d.importy_33a):
        if _wylaczenie_zdarzenia(r, kwartal, importu, liczba_importu, f"import_33a.{numer}", (VAT_99_3A, VAT_99_4A)):
            return _wynik(r, RodzajOkresu.MIESIAC, "import_33a", kwartal, importu)
    # Krok 5: naruszenie obowiązku płatności kartą, każde osobno.
    liczba_naruszenia = r.przepis("vat.kwartal_po_naruszeniu")
    for numer, naruszenie in enumerate(d.naruszenia):
        if _wylaczenie_zdarzenia(
            r, kwartal, naruszenie, liczba_naruszenia, f"naruszenie.{numer}", (VAT_99_3E, VAT_99_4B)
        ):
            return _wynik(r, RodzajOkresu.MIESIAC, "platnosci", kwartal, naruszenie)
    # Krok 6: utrata prawa działa od kwartału zdarzenia, a od następnego, gdy wypadła w 3. miesiącu.
    utrata = d.utrata_prawa
    if utrata is not None:
        poczatek_utraty = (
            _poczatek_kwartalu(utrata) if _miesiac_w_kwartale(utrata) in (1, 2) else _poczatek_nastepnego_kwartalu(utrata)
        )
        # Zawiadomienie późniejsze niż utrata, dotyczące kwartału zaczynającego się po niej, znosi utratę.
        znosi_utrate = d.zawiadomienie is not None and d.zawiadomienie > utrata and kwartal.od > utrata
        if (
            r.porownaj_dni(
                "utrata.od", "Utrata prawa działa od kwartału", poczatek_utraty, Relacja.NIE_WIEKSZE, kwartal.od,
                (VAT_99_6,),
            )
            and not znosi_utrate
        ):
            return _wynik(r, RodzajOkresu.MIESIAC, "utrata_prawa", kwartal, utrata)
    # Krok 7: metoda kasowa wymaga małego podatnika, zawiadomienie wymaga małego podatnika albo spółki w limicie.
    if d.droga is Droga.KASOWA:
        if d.maly_podatnik is None:
            raise _brak_statusu()
        if not d.maly_podatnik:
            return _wynik(r, RodzajOkresu.MIESIAC, "nie_maly", kwartal)
    elif d.maly_podatnik is not True and d.spolka_w_limicie is not True:
        if d.maly_podatnik is False and d.spolka_w_limicie is False:
            return _wynik(r, RodzajOkresu.MIESIAC, "nie_maly", kwartal)
        raise _brak_statusu()
    # Krok 8: metoda kasowa daje kwartał bez zawiadomienia. Zawiadomienie trzeba złożyć przed pierwszym kwartałem.
    if d.droga is Droga.KASOWA:
        return _wynik(r, RodzajOkresu.KWARTAL, "metoda_kasowa", kwartal)
    if not d.pierwszy_kwartal:
        return _wynik(r, RodzajOkresu.KWARTAL, "zawiadomienie", kwartal)
    if d.zawiadomienie is None:
        raise Odmowa(
            "vat.brak_zawiadomienia",
            "Nie zapisano zawiadomienia o kwartalnych deklaracjach.",
            "Zapisz dzień zawiadomienia albo wybierz miesiące.",
            pole="zawiadomienie",
        )
    termin = r.termin("vat.zawiadomienie_kwartalne_dzien", kwartal.od, jako="termin_zawiadomienia")
    if d.zawiadomienie <= termin.dzien:
        return _wynik(r, RodzajOkresu.KWARTAL, "zawiadomienie", kwartal)
    return _wynik(r, RodzajOkresu.MIESIAC, "po_terminie", kwartal)


def _brak_statusu() -> Odmowa:
    return Odmowa(
        "vat.status_malego_nieznany",
        "Nie ustalono, czy firma jest małym podatnikiem.",
        "Uzupełnij sprzedaż z poprzedniego roku.",
        pole="maly_podatnik",
    )


def regula_powrot(r: Rachunek, d: DanePowrotu) -> Obliczenie:
    # Powrót do miesięcy dopiero po co najmniej 4 kwartałach rozliczanych kwartalnie (art. 99 ust. 4).
    kwartaly = r.przepis("vat.kwartal_minimum")
    miesiac_w_kwartale = r.dana("miesiecy_w_kwartale", "Miesiące w kwartale", Decimal(3), Jednostka.MIESIACE)
    miesiace = r.iloczyn("miesiace_powrotu", "Miesiące od pierwszego kwartału", miesiac_w_kwartale, kwartaly)
    najwczesniej = r.przesun(
        "najwczesniej", "Najwcześniejszy miesiąc powrotu", d.pierwszy_kwartalny.od, miesiace, (VAT_99_4,)
    )
    if not r.porownaj_dni(
        "powrot_dozwolony", "Miesiąc powrotu nie jest wcześniejszy niż najwcześniejszy", d.od_miesiaca.od,
        Relacja.NIE_MNIEJSZE, najwczesniej, (VAT_99_4,),
    ):
        raise Odmowa(
            "vat.powrot_za_wczesnie",
            f"Miesięczne deklaracje można wybrać najwcześniej od {najwczesniej.month:02d}.{najwczesniej.year}.",
            "Wybierz późniejszy miesiąc.",
            pole="od_miesiaca",
            przepisy=(VAT_99_4,),
        )
    # Zawiadomienie o powrocie składa się do terminu pierwszej miesięcznej deklaracji.
    r.termin("vat.dzien_deklaracji", d.od_miesiaca.do, jako="termin_powrotu")
    return r.wynik()


def regula_ostrzezenie(r: Rachunek, d: DaneOstrzezenia) -> Obliczenie:
    limit = r.dana("limit", "Limit zwolnienia z VAT", d.limit, Jednostka.ZL)
    sprzedaz = r.dana("sprzedaz", "Sprzedaż w roku", d.sprzedaz, Jednostka.ZL)
    prog_ostrzezenia = r.iloczyn(
        "prog_ostrzezenia", "Próg ostrzeżenia, 80 % limitu", limit,
        r.dana("prog_ostrzezenia_ulamek", "Próg ostrzeżenia w ułamku", PROG_OSTRZEZENIA, Jednostka.ULAMEK),
        przepisy=(VAT_113_1,),
    )
    prog_alarmu = r.iloczyn(
        "prog_alarmu", "Próg alarmu, 95 % limitu", limit,
        r.dana("prog_alarmu_ulamek", "Próg alarmu w ułamku", PROG_ALARMU, Jednostka.ULAMEK),
        przepisy=(VAT_113_1,),
    )
    if r.porownaj("alarm", "Sprzedaż osiągnęła próg alarmu", sprzedaz, Relacja.NIE_MNIEJSZE, prog_alarmu, (VAT_113_1,)):
        poziom = "alarm"
    elif r.porownaj(
        "ostrzezenie", "Sprzedaż osiągnęła próg ostrzeżenia", sprzedaz, Relacja.NIE_MNIEJSZE, prog_ostrzezenia,
        (VAT_113_1,),
    ):
        poziom = "ostrzezenie"
    else:
        poziom = "brak"
    r.ustal(
        "poziom", "Poziom ostrzeżenia", poziom,
        "Progi 80 % i 95 % są progami programu, nie ustawy. Podstawą limitu jest art. 113 ust. 1.", (VAT_113_1,),
    )
    return r.wynik()


WYBOR_LIMIT_SPOLKI = Wybor(
    klucz="vat.kwartal_limit_spolki",
    od=OD,
    wiersze=(
        Wiersz(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.CIT_ESTONSKI,)),
            regula=regula_limit_spolki,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(
                Opodatkowanie.SKALA,
                Opodatkowanie.LINIOWY,
                Opodatkowanie.RYCZALT,
                Opodatkowanie.CIT,
                Opodatkowanie.U_WSPOLNIKOW,
            )),
            stan=Stan.NIE_DOTYCZY,
            kod="vat.limit_spolki_nie_dotyczy",
            komunikat="Limit 4 mln euro dotyczy tylko spółki na ryczałcie od dochodów.",
            co_dalej="Sprawdź status małego podatnika.",
            okno=Okno(OD, None),
        ),
    ),
)

WYBOR_OKRES = Wybor(
    klucz="vat.okres_rozliczeniowy",
    od=OD,
    wiersze=(
        Brak(
            gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)),
            stan=Stan.NIE_DOTYCZY,
            kod="vat.tylko_czynny",
            komunikat="Ta czynność dotyczy tylko czynnego podatnika VAT.",
            co_dalej="Sprawdź status VAT firmy na ten dzień.",
            okno=Okno(OD, None),
            przepisy=(VAT_88_4,),
        ),
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=regula_okres, okno=Okno(OD, None)),
    ),
)

WYBOR_POWROT = Wybor(
    klucz="vat.powrot_miesieczny",
    od=OD,
    wiersze=(
        Brak(
            gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)),
            stan=Stan.NIE_DOTYCZY,
            kod="vat.tylko_czynny",
            komunikat="Ta czynność dotyczy tylko czynnego podatnika VAT.",
            co_dalej="Sprawdź status VAT firmy na ten dzień.",
            okno=Okno(OD, None),
            przepisy=(VAT_88_4,),
        ),
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=regula_powrot, okno=Okno(OD, None)),
    ),
)

WYBOR_OSTRZEZENIE = Wybor(
    klucz="vat.limit_ostrzezenie",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)), regula=regula_ostrzezenie, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(vat=(StatusVat.CZYNNY,)),
            stan=Stan.NIE_DOTYCZY,
            kod="vat.limit_nie_dotyczy",
            komunikat="Limit zwolnienia nie dotyczy czynnego podatnika.",
            co_dalej="Nic nie trzeba robić.",
            okno=Okno(OD, None),
        ),
    ),
)

WYBORY = (WYBOR_LIMIT_SPOLKI, WYBOR_OKRES, WYBOR_POWROT, WYBOR_OSTRZEZENIE)
