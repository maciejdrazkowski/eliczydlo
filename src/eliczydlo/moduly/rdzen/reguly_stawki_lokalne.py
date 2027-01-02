"""Reguły podatków lokalnych: obowiązek i terminy, kwota za pozycję, podatek za rok, kategoria pojazdu i opłata targowa.

Odmowa idzie wyjątkiem `Odmowa` z polem formularza. Podatek zaokrągla się raz, po zsumowaniu pozycji, bo tak
stanowi art. 63 § 1 Ordynacji. Opłat lokalnych zaokrąglenie z art. 63 § 2 nie obejmuje.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Never

from eliczydlo.moduly.rdzen.dane_podatek_lokalny import PodatekLokalny
from eliczydlo.moduly.rdzen.dane_stawki_lokalne import (
    KATEGORIE_TRANSPORTU,
    DaneMasy,
    DaneObowiazku,
    DanePrzedmiotu,
    DaneRokuLokalnego,
    DaneTargowej,
    Kategoria,
    Sklada,
    ZdarzenieLokalne,
)
from eliczydlo.moduly.rdzen.podstawy_stawki_lokalne import (
    OP_63_1,
    PL_5_1_PKT_1,
    PL_5_1_PKT_2,
    PL_5_1_PKT_3,
    PL_6_1,
    PL_6_2,
    PL_6_3,
    PL_6_4,
    PL_6_5,
    PL_6_9_PKT_1,
    PL_6_11A,
    PL_8_PKT_1,
    PL_8_PKT_2,
    PL_9_4,
    PL_9_5,
    PL_9_6_PKT_1,
    PL_10_1,
    PL_10_3,
    PL_11_3,
    PL_19_PKT_1_LIT_A,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Obowiązek i kategorie pojazdów obowiązują od 9.11.2022, kwoty roczne od 1.01.2025.
OD_STAWEK = date(2022, 11, 9)
OD_KWOT = date(2025, 1, 1)

# Kategorie, których górna granica stawki może być niższa od stawki minimalnej. Art. 10 ust. 3 wyłącza wtedy
# granicę, więc rachunek nie odmawia i usługa dopisuje uwagę.
_KATEGORIE_PONAD_GRANICE_ART_10_3: frozenset[Kategoria] = frozenset(
    (
        Kategoria.CIEZAROWY_OD_12,
        Kategoria.CIAGNIK_DO_36,
        Kategoria.CIAGNIK_PONAD_36,
        Kategoria.PRZYCZEPA_DO_36,
        Kategoria.PRZYCZEPA_PONAD_36,
    )
)

# Art. 6 ust. 11a: podatek od nieruchomości do 100 zł płaci się jednorazowo w terminie pierwszej raty.
_PROG_JEDNORAZOWY = Decimal("100")

UWAGA_PONAD_GRANICE = "Stawka jest wyższa od górnej granicy. Sprawdź uchwałę gminy."

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.zdarzenie_nie_dotyczy",
    "rdzen.transport_deklaracja",
    "rdzen.spolka_deklaracja",
    "rdzen.stawka_ponad_granice",
    "rdzen.stawka_ujemna",
    "rdzen.podstawa_dodatnia",
    "rdzen.miesiace_zakres",
    "rdzen.kategoria_innego_podatku",
    "rdzen.obowiazek_niepelny_miesiac",
    "rdzen.brak_przedmiotow",
    "rdzen.masa_dodatnia",
    "rdzen.dni_dodatnie",
)


def obowiazek(r: Rachunek, d: DaneObowiazku) -> Obliczenie:
    transport = d.podatek is PodatekLokalny.SRODKI_TRANSPORTOWE
    if transport and d.zdarzenie is ZdarzenieLokalne.ZAKONCZENIE_BUDOWY:
        raise Odmowa(
            "rdzen.zdarzenie_nie_dotyczy",
            "Zakończenie budowy nie dotyczy pojazdów.",
            "Wybierz inne zdarzenie.",
            pole="zdarzenie",
            przepisy=(PL_6_2,),
        )
    if transport and d.sklada is Sklada.INFORMACJE:
        raise Odmowa(
            "rdzen.transport_deklaracja",
            "Podatek od pojazdów zawsze wymaga deklaracji DT-1.",
            "Wybierz deklarację.",
            pole="sklada",
            przepisy=(PL_9_6_PKT_1,),
        )
    # Spółka z o.o. nie składa informacji, bo IN-1 składają osoby fizyczne (art. 6 ust. 6).
    if not transport and d.sklada is Sklada.INFORMACJE and r.cechy.forma is Forma.SPOLKA_ZOO:
        raise Odmowa(
            "rdzen.spolka_deklaracja",
            "Spółka z o.o. składa DN-1.",
            "Wybierz deklarację.",
            pole="sklada",
            przepisy=(PL_6_9_PKT_1,),
        )
    if d.zdarzenie is ZdarzenieLokalne.POWSTANIE:
        od = r.poczatek_nastepnego_miesiaca(
            "obowiazek_od", "Obowiązek od pierwszego dnia następnego miesiąca", r.dzien, (PL_9_4,) if transport else (PL_6_1,)
        )
        return _deklaracja_lub_informacja(r, d.sklada, od, transport)
    if d.zdarzenie is ZdarzenieLokalne.ZAKONCZENIE_BUDOWY:
        # Budowa zakończona w roku X daje obowiązek od 1 stycznia roku X+1 (art. 6 ust. 2). Informacja liczy się
        # od dnia zakończenia budowy, nie od początku obowiązku. Art. 6 ust. 6 nie rozstrzyga wprost, od którego dnia liczyć, a ten odczyt jest ostrożniejszy.
        koniec = r.koniec_roku("koniec_roku", "Koniec roku zakończenia budowy", r.dzien, (PL_6_2,))
        od = r.poczatek_nastepnego_miesiaca("obowiazek_od", "Obowiązek od 1 stycznia", koniec, (PL_6_2,))
        return _deklaracja_lub_informacja(r, d.sklada, od, transport)
    if d.zdarzenie is ZdarzenieLokalne.ZMIANA and not transport:
        r.poczatek_nastepnego_miesiaca("zmiana_od", "Zmiana obowiązku od", r.dzien, (PL_6_3,))
    if d.zdarzenie is ZdarzenieLokalne.USTANIE:
        r.koniec_miesiaca("obowiazek_do", "Obowiązek do końca miesiąca", r.dzien, (PL_9_5,) if transport else (PL_6_4,))
    if d.sklada is Sklada.INFORMACJE:
        return _zloz_do_informacji(r)
    termin = r.termin("rdzen.termin_korekty_lokalnej", r.dzien)
    r.ustal("zloz_do", "Złożyć do", termin.dzien, "Korektę deklaracji składa się w 14 dni od zdarzenia.", termin.podstawy)
    return r.wynik()


def _deklaracja_lub_informacja(r: Rachunek, sklada: Sklada, od: date, transport: bool) -> Obliczenie:
    if sklada is Sklada.INFORMACJE:
        return _zloz_do_informacji(r)
    return _deklaracja_przy_powstaniu(r, od, transport)


def _zloz_do_informacji(r: Rachunek) -> Obliczenie:
    # Termin liczy się od dnia zdarzenia. Gdy budowa zakończona 20.05.2026 daje obowiązek od 1.01.2027, IN-1 ma termin
    # 3.06.2026, bo to ostrożniejszy odczyt art. 6 ust. 6.
    termin = r.termin("rdzen.termin_in1", r.dzien)
    r.ustal("zloz_do", "Złożyć do", termin.dzien, "Informację składa się w 14 dni od zdarzenia.", termin.podstawy)
    return r.wynik()


def _deklaracja_przy_powstaniu(r: Rachunek, od: date, transport: bool) -> Obliczenie:
    roczny = r.termin("rdzen.termin_dt1" if transport else "rdzen.termin_dn1", od)
    po_terminie = r.porownaj_dni(
        "po_terminie_rocznym",
        "Obowiązek powstał po terminie rocznym",
        od,
        Relacja.WIEKSZE,
        roczny.dzien_ustawowy,
        (PL_9_6_PKT_1,) if transport else (PL_6_9_PKT_1,),
    )
    if po_terminie:
        korekta = r.termin("rdzen.termin_korekty_lokalnej", r.dzien)
        r.ustal("zloz_do", "Złożyć do", korekta.dzien, "Deklarację składa się w 14 dni od zdarzenia.", korekta.podstawy)
    else:
        r.ustal("zloz_do", "Złożyć do", roczny.dzien, "Deklarację składa się w terminie rocznym.", roczny.podstawy)
    return r.wynik()


def kwota(r: Rachunek, d: DanePrzedmiotu) -> Obliczenie:
    if d.podstawa <= 0:
        raise Odmowa(
            "rdzen.podstawa_dodatnia",
            "Powierzchnia, wartość albo liczba pojazdów musi być większa od zera.",
            "Popraw pole.",
            pole="podstawa",
            przepisy=(PL_5_1_PKT_1,),
        )
    if d.stawka < 0:
        raise Odmowa("rdzen.stawka_ujemna", "Stawka nie może być ujemna.", "Popraw stawkę.", pole="stawka")
    if not 1 <= d.miesiace <= 12:
        raise Odmowa(
            "rdzen.miesiace_zakres",
            "W tym roku nie ma miesiąca z obowiązkiem.",
            "Popraw daty.",
            pole="miesiace",
            przepisy=(PL_6_5,),
        )
    budowla = d.kategoria is Kategoria.BUDOWLE_DZIALALNOSC
    transport = d.kategoria in KATEGORIE_TRANSPORTU
    stawka = r.dana("stawka", "Stawka", d.stawka, Jednostka.ULAMEK if budowla else Jednostka.ZL)
    granica = _granica(r, d.kategoria, budowla, transport)
    podstawa_nieruchomosci = _podstawa_nieruchomosci(d.kategoria)
    podstawa_granicy = PL_5_1_PKT_3 if budowla else (PL_10_1 if transport else podstawa_nieruchomosci)
    if not r.porownaj("stawka_w_granicy", "Stawka w granicy ustawy", stawka, Relacja.NIE_WIEKSZE, granica,
                      (podstawa_granicy,)):
        if d.kategoria not in _KATEGORIE_PONAD_GRANICE_ART_10_3:
            raise Odmowa(
                "rdzen.stawka_ponad_granice",
                "Stawka jest wyższa niż pozwala ustawa.",
                "Sprawdź uchwałę gminy i rok.",
                pole="stawka",
                przepisy=(podstawa_granicy,),
            )
        r.ustal("ponad_granice", "Stawka ponad górną granicę", True, UWAGA_PONAD_GRANICE, (PL_10_3,))
    if budowla:
        wartosc = r.dana("podstawa", "Wartość budowli", d.podstawa, Jednostka.ZL)
        podstawa_zl = r.zaokraglij("podstawa_zl", "Wartość budowli w pełnych złotych", wartosc,
                                   Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,))
        roczny = r.iloczyn("roczny", "Podatek roczny", podstawa_zl, stawka, przepisy=(PL_5_1_PKT_3,))
    else:
        # Grunty pod wodami liczy się w hektarach, więc idą jako sztuki. Reszta w metrach kwadratowych albo pojazdach.
        jednostka_podstawy = (
            Jednostka.SZTUKI
            if transport or d.kategoria is Kategoria.GRUNTY_POD_WODAMI
            else Jednostka.METRY_KWADRATOWE
        )
        liczba = r.dana("podstawa", "Powierzchnia, liczba albo pojazdy", d.podstawa, jednostka_podstawy)
        roczny = r.iloczyn("roczny", "Podatek roczny", stawka, liczba,
                           przepisy=(PL_10_1,) if transport else (podstawa_nieruchomosci,))
    miesiace = r.dana("miesiace", "Miesiące obowiązku", Decimal(d.miesiace), Jednostka.MIESIACE)
    miesiace_roku = r.dana("miesiace_roku", "Miesiące w roku", Decimal(d.miesiace_roku), Jednostka.MIESIACE)
    za_miesiace = r.iloczyn("za_miesiace", "Podatek za miesiące obowiązku", roczny, miesiace, przepisy=(PL_6_5,))
    wynik = r.iloraz("kwota", "Podatek za pozycję", za_miesiace, miesiace_roku,
                     przepisy=(PL_11_3,) if transport else (PL_6_5,))
    return r.wynik(wynik)


def _podstawa_nieruchomosci(kategoria: Kategoria) -> Podstawa:
    # Ustawa rozdziela grunty (art. 5 ust. 1 pkt 1) od budynków (pkt 2). Budowle mają pkt 3 i tu nie trafiają.
    return PL_5_1_PKT_1 if kategoria.value.startswith("grunty_") else PL_5_1_PKT_2


def _granica(r: Rachunek, kategoria: Kategoria, budowla: bool, transport: bool) -> Kwota:
    # Granica budowli to jeden ułamek z ustawy. Nieruchomości i pojazdy biorą ją z tabeli, gdzie kod to nazwa kategorii.
    if budowla:
        return r.przepis("rdzen.budowle_stawka_granica")
    tabela = "rdzen.transport_granice" if transport else "rdzen.nieruchomosci_granice"
    return r.wiersz_tabeli(tabela, kod=kategoria.value).kwota("granica")


def podatek_roku(r: Rachunek, d: DaneRokuLokalnego) -> Obliczenie:
    if not d.przedmioty:
        raise Odmowa(
            "rdzen.brak_przedmiotow",
            "Dodaj co najmniej jedną pozycję.",
            "Uzupełnij listę.",
            pole="przedmioty",
            przepisy=(OP_63_1,),
        )
    kwoty = tuple(
        r.dana(f"przedmiot.{nr}", f"Kwota pozycji {nr}", pozycja.kwota, Jednostka.ZL)
        for nr, pozycja in enumerate(d.przedmioty, start=1)
    )
    suma = r.suma("przed_zaokragleniem", "Suma pozycji przed zaokrągleniem", *kwoty)
    podatek = r.zaokraglij("podatek", "Podatek za rok", suma, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,))
    if d.podatek is PodatekLokalny.NIERUCHOMOSCI:
        prog = r.dana("prog_jednorazowy", "Próg płatności jednorazowej", _PROG_JEDNORAZOWY, Jednostka.ZL)
        r.porownaj("jednorazowo", "Podatek nie przekracza 100 zł", podatek, Relacja.NIE_WIEKSZE, prog,
                   (PL_6_11A,))
    return r.wynik(podatek)


def kategoria_ciezarowego(r: Rachunek, d: DaneMasy) -> Obliczenie:
    if d.masa <= 0:
        raise Odmowa("rdzen.masa_dodatnia", "Masa musi być większa od zera.", "Popraw masę.", pole="masa")
    masa = r.dana("masa", "Masa w tonach", d.masa, Jednostka.SZTUKI)
    wiersz = r.wiersz_tabeli("rdzen.ciezarowe_masa", kwota=masa)
    r.ustal("kategoria", "Kategoria samochodu ciężarowego", wiersz.kod,
            "Kategoria wynika z dopuszczalnej masy całkowitej.", (PL_8_PKT_1, PL_8_PKT_2))
    if wiersz.kod == "bez_podatku":
        r.ustal("opodatkowany", "Pojazd podlega podatkowi", False,
                "Pojazd do 3,5 tony włącznie nie podlega podatkowi.", (PL_8_PKT_1,))
    return r.wynik()


def oplata_targowa(r: Rachunek, d: DaneTargowej) -> Obliczenie:
    if d.dni < 1:
        raise Odmowa("rdzen.dni_dodatnie", "Podaj co najmniej jeden dzień.", "Popraw liczbę dni.", pole="dni",
                     przepisy=(PL_19_PKT_1_LIT_A,))
    stawka = r.dana("stawka", "Stawka dzienna", d.stawka, Jednostka.ZL)
    granica = r.przepis("rdzen.oplata_targowa_granica")
    if not r.porownaj("stawka_w_granicy", "Stawka w granicy ustawy", stawka, Relacja.NIE_WIEKSZE, granica,
                      (PL_19_PKT_1_LIT_A,)):
        raise Odmowa(
            "rdzen.stawka_ponad_granice",
            "Stawka jest wyższa niż pozwala ustawa.",
            "Sprawdź uchwałę gminy i rok.",
            pole="stawka",
            przepisy=(PL_19_PKT_1_LIT_A,),
        )
    dni = r.dana("dni", "Liczba dni handlu", Decimal(d.dni), Jednostka.DNI)
    oplata = r.iloczyn("oplata", "Opłata targowa", stawka, dni, przepisy=(PL_19_PKT_1_LIT_A,))
    return r.wynik(oplata)


OBOWIAZEK_LOKALNY = Wybor[DaneObowiazku](
    klucz="rdzen.obowiazek_lokalny",
    od=OD_STAWEK,
    wiersze=(Wiersz(gdy=Gdy(), regula=obowiazek, okno=Okno(OD_STAWEK, None)),),
)

KWOTA_LOKALNA = Wybor[DanePrzedmiotu](
    klucz="rdzen.kwota_lokalna",
    od=OD_KWOT,
    wiersze=(Wiersz(gdy=Gdy(), regula=kwota, okno=Okno(OD_KWOT, None)),),
)

PODATEK_LOKALNY_ROKU = Wybor[DaneRokuLokalnego](
    klucz="rdzen.podatek_lokalny_roku",
    od=OD_KWOT,
    wiersze=(Wiersz(gdy=Gdy(), regula=podatek_roku, okno=Okno(OD_KWOT, None)),),
)

KATEGORIA_CIEZAROWEGO = Wybor[DaneMasy](
    klucz="rdzen.kategoria_ciezarowego",
    od=OD_STAWEK,
    wiersze=(Wiersz(gdy=Gdy(), regula=kategoria_ciezarowego, okno=Okno(OD_STAWEK, None)),),
)

OPLATA_TARGOWA = Wybor[DaneTargowej](
    klucz="rdzen.oplata_targowa",
    od=OD_KWOT,
    wiersze=(Wiersz(gdy=Gdy(), regula=oplata_targowa, okno=Okno(OD_KWOT, None)),),
)

WYBORY: tuple[Wybor[Never], ...] = (
    OBOWIAZEK_LOKALNY,
    KWOTA_LOKALNA,
    PODATEK_LOKALNY_ROKU,
    KATEGORIA_CIEZAROWEGO,
    OPLATA_TARGOWA,
)
