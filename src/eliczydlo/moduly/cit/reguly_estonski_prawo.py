"""Okres ryczałtu, wyłączenia, utrata prawa, ponowny wybór i oświadczenie wspólnika w ryczałcie od dochodów spółek.

Przepisy: art. 28f, 28k, 28l i 28s ustawy o CIT w brzmieniu z DU/2026/554, z zmianami DU/2026/1542 art. 6 pkt 9 oraz
DU/2026/1585.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.cit.dane_estonski import (
    DaneOkresu,
    DaneOswiadczeniaWspolnika,
    DanePonownegoWyboru,
    DaneUtraty,
    DaneWylaczen,
    ZdarzenieMajatkowe,
)
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    CIT_17_1_34,
    CIT_17_1_34A,
    CIT_28F_1,
    CIT_28F_2,
    CIT_28J_1_2,
    CIT_28J_1_3_A,
    CIT_28J_1_3_B,
    CIT_28K_1_1,
    CIT_28K_1_2,
    CIT_28K_1_3,
    CIT_28K_1_4,
    CIT_28K_1_5,
    CIT_28K_1_5_A,
    CIT_28K_1_5_B,
    CIT_28K_1_5_C,
    CIT_28K_1_6,
    CIT_28K_1_6_A,
    CIT_28K_1_6_B,
    CIT_28K_2,
    CIT_28L_1_1,
    CIT_28L_1_3,
    CIT_28L_1_4,
    CIT_28L_1_4_A,
    CIT_28L_1_4_B,
    CIT_28L_1_4_C,
    CIT_28L_1_4_D,
    CIT_28L_2,
    CIT_28S_1,
    CIT_28S_2,
    OD_ROKU_PODATKOWEGO,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, dzien_po
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Regula, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("cit.estonski_rezygnacja_za_wczesnie", "cit.estonski_brak_wartosci_wkladu")

_OKNO = Okno(OD_ROKU_PODATKOWEGO, None)


def okres_ryczaltu(r: Rachunek, d: DaneOkresu) -> Obliczenie:
    """Czteroletni okres ryczałtu, art. 28f: ostatni rok okresu to każdy czwarty rok nieprzerwanego ryczałtu."""
    numer = r.dana("numer_roku", "Numer roku nieprzerwanego ryczałtu", Decimal(d.numer_roku), Jednostka.SZTUKI)
    dlugosc = r.przepis("cit.estonski_okres_lat")
    ostatni = numer.wartosc % dlugosc.wartosc == 0
    opis = "To ostatni rok czteroletniego okresu." if ostatni else "To nie jest ostatni rok czteroletniego okresu."
    r.ustal("ostatni_rok_okresu", "Ostatni rok czteroletniego okresu", ostatni, opis, (CIT_28F_1,), (numer, dlugosc))
    if d.rezygnacja_w_cit8e and not ostatni:
        raise Odmowa(
            kod="cit.estonski_rezygnacja_za_wczesnie",
            komunikat="Z ryczałtu rezygnuje się w deklaracji za ostatni rok czteroletniego okresu.",
            co_dalej="Zaznacz rezygnację w CIT-8E za ostatni rok okresu.",
            pole="rezygnacja_w_cit8e",
            przepisy=(CIT_28F_2,),
        )
    rezygnacja = d.rezygnacja_w_cit8e and ostatni
    r.ustal(
        "rezygnacja_skuteczna",
        "Rezygnacja z ryczałtu skuteczna",
        rezygnacja,
        "Rezygnacja złożona w deklaracji za ostatni rok okresu." if rezygnacja else "Brak skutecznej rezygnacji.",
        (CIT_28F_2, CIT_28L_1_1),
    )
    przedluzenie = ostatni and not d.rezygnacja_w_cit8e
    r.ustal(
        "przedluzenie",
        "Okres ryczałtu przedłużony o kolejne cztery lata",
        przedluzenie,
        "Ostatni rok okresu bez rezygnacji przedłuża ryczałt." if przedluzenie else "Okres nie jest przedłużony.",
        (CIT_28F_2,),
    )
    return r.wynik()


def wylaczenia(r: Rachunek, d: DaneWylaczen) -> Obliczenie:
    """Wyłączenia z ryczałtu w roku, art. 28k ust. 1 i 2: każdy powód ma osobne ustalenie."""
    finansowe = _ustal_powod(
        r, "przedsiebiorstwo_finansowe", "Przedsiębiorstwo finansowe", d.przedsiebiorstwo_finansowe, (CIT_28K_1_1,)
    )
    pozyczkowa = _ustal_powod(
        r, "instytucja_pozyczkowa", "Instytucja pożyczkowa", d.instytucja_pozyczkowa, (CIT_28K_1_2,)
    )
    upadlosc = _ustal_powod(
        r, "upadlosc_lub_likwidacja", "Podatnik w upadłości albo likwidacji", d.upadlosc_lub_likwidacja, (CIT_28K_1_4,)
    )
    # Odczyt na pierwszy dzień roku jest ostrożny: rok, który zaczął się, gdy wyłączenie obowiązywało, zachowuje je.
    sse_obowiazuje = r.obowiazuje("cit.estonski_wylaczenie_sse", max(d.rok_od, OD_ROKU_PODATKOWEGO))
    sse = _ustal_powod(
        r,
        "zezwolenie_sse",
        "Dochody z zezwolenia SSE, art. 17 ust. 1 pkt 34",
        sse_obowiazuje and d.dochody_z_zezwolenia_sse,
        (CIT_28K_1_3, CIT_17_1_34),
    )
    wsparcie = _ustal_powod(
        r,
        "decyzja_o_wsparciu",
        "Dochody z decyzji o wsparciu, art. 17 ust. 1 pkt 34a",
        d.dochody_z_decyzji_o_wsparciu,
        (CIT_28K_1_3, CIT_17_1_34A),
    )
    zdarzenie = _zdarzenie(r, d)
    wylaczony = finansowe or pozyczkowa or upadlosc or sse or wsparcie or zdarzenie
    opis = "Rok jest objęty wyłączeniem z ryczałtu." if wylaczony else "Rok nie jest objęty wyłączeniem z ryczałtu."
    r.ustal("wylaczony", "Rok objęty wyłączeniem z ryczałtu", wylaczony, opis, (CIT_28K_1_1, CIT_28K_1_3))
    return r.wynik()


def _ustal_powod(r: Rachunek, klucz: str, nazwa: str, zachodzi: bool, przepisy: tuple[Podstawa, ...]) -> bool:
    opis = "Przyczyna wyłączenia zachodzi." if zachodzi else "Przyczyna wyłączenia nie zachodzi."
    r.ustal(klucz, nazwa, zachodzi, opis, przepisy)
    return zachodzi


def _zdarzenie(r: Rachunek, d: DaneWylaczen) -> bool:
    """Wyłączenie po zdarzeniu majątkowym, art. 28k ust. 1 pkt 5 i 6 oraz ust. 2: 24 miesiące i próg wartości wkładu."""
    if d.zdarzenie is None:
        return _ustal_powod(
            r, "zdarzenie_wylacza", "Zdarzenie majątkowe wyłącza rok", False, (CIT_28K_1_5, CIT_28K_1_6)
        )
    dzien_zdarzenia = d.dzien_zdarzenia
    koniec_roku_po = d.koniec_roku_po_zdarzeniu
    if dzien_zdarzenia is None or koniec_roku_po is None:
        # Brak tych dat przy zdarzeniu to błąd wywołania, bo usługa zawsze je podaje.
        raise ValueError("Zdarzenie majątkowe wymaga dnia zdarzenia i końca roku po nim.")
    przepisy = _przepisy_zdarzenia(d.zdarzenie)
    wartosc_ok = _wartosc_ponad_limit(r, d, dzien_zdarzenia, przepisy) if d.tylko_skladniki_majatku else True
    koniec_24 = r.przesun(
        "koniec_24_miesiecy",
        "Koniec 24 miesięcy od dnia zdarzenia",
        dzien_zdarzenia,
        r.przepis("cit.estonski_wylaczenie_miesiecy", dzien_zdarzenia),
        przepisy,
    )
    koniec = max(koniec_24, koniec_roku_po)
    r.ustal(
        "koniec_wylaczenia",
        "Koniec wyłączenia po zdarzeniu",
        koniec,
        "Późniejszy z dni: 24 miesiące od zdarzenia i koniec roku po nim.",
        przepisy,
    )
    rok_objety = r.porownaj_dni(
        "rok_objety",
        "Rok zaczyna się nie później niż koniec wyłączenia",
        d.rok_od,
        Relacja.NIE_WIEKSZE,
        koniec,
        przepisy,
    )
    return _ustal_powod(
        r, "zdarzenie_wylacza", "Zdarzenie majątkowe wyłącza rok", wartosc_ok and rok_objety, przepisy
    )


def _wartosc_ponad_limit(
    r: Rachunek, d: DaneWylaczen, dzien_zdarzenia: date, przepisy: tuple[Podstawa, ...]
) -> bool:
    """Wartość składników wyłącza, gdy przekracza 10 000 euro według kursu i zaokrąglenia do 1000 zł."""
    wartosc = d.wartosc
    kurs = d.kurs_euro
    if wartosc is None:
        raise Odmowa(
            kod="cit.estonski_brak_wartosci_wkladu",
            komunikat="Podaj wartość wkładu i kurs euro z pierwszego dnia roboczego poprzedniego miesiąca.",
            co_dalej="Kurs średni jest w tabeli A NBP.",
            pole="wartosc",
            przepisy=przepisy,
        )
    if kurs is None:
        raise Odmowa(
            kod="cit.estonski_brak_wartosci_wkladu",
            komunikat="Podaj wartość wkładu i kurs euro z pierwszego dnia roboczego poprzedniego miesiąca.",
            co_dalej="Kurs średni jest w tabeli A NBP.",
            pole="kurs_euro",
            przepisy=przepisy,
        )
    wklad = d.dzien_wkladu or dzien_zdarzenia
    # Kurs NBP bierze się z pierwszego dnia roboczego miesiąca przed miesiącem wniesienia.
    poprzedni = date(wklad.year, wklad.month, 1) - timedelta(days=1)
    r.ustal(
        "miesiac_kursu",
        "Miesiąc kursu euro NBP",
        date(poprzedni.year, poprzedni.month, 1),
        "Pierwszy dzień miesiąca przed miesiącem wniesienia wkładu.",
        przepisy,
    )
    limit_eur = r.przepis("cit.estonski_wklad_limit", dzien_zdarzenia)
    kurs_kwota = r.dana("kurs_euro", "Kurs euro NBP", kurs, Jednostka.ZL_ZA_EUR)
    limit = r.przelicz("limit_zl", "Limit wartości w złotych", limit_eur, kurs_kwota, przepisy)
    limit_zaokraglony = r.zaokraglij(
        "limit_zl_zaokraglony",
        "Limit wartości w zaokrągleniu do 1000 zł",
        limit,
        Zaokraglenie.TYSIAC_ZL_OD_POLOWY,
        przepisy,
    )
    wartosc_kwota = r.dana("wartosc_skladnikow", "Wartość wnoszonych składników majątku", wartosc, Jednostka.ZL)
    return r.porownaj(
        "wartosc_ponad_limit",
        "Wartość składników przekracza limit",
        wartosc_kwota,
        Relacja.WIEKSZE,
        limit_zaokraglony,
        przepisy,
    )


def _przepisy_zdarzenia(zdarzenie: ZdarzenieMajatkowe) -> tuple[Podstawa, ...]:
    match zdarzenie:
        case ZdarzenieMajatkowe.UTWORZENIE_Z_POLACZENIA_LUB_PODZIALU:
            return (CIT_28K_1_5_A,)
        case ZdarzenieMajatkowe.UTWORZENIE_Z_MAJATKU_ZLIKWIDOWANEGO:
            return (CIT_28K_1_5_B,)
        case ZdarzenieMajatkowe.UTWORZENIE_Z_PRZEDSIEBIORSTWA:
            return (CIT_28K_1_5_C,)
        case ZdarzenieMajatkowe.WYDZIELENIE_LUB_WYODREBNIENIE:
            return (CIT_28K_1_6_A,)
        case ZdarzenieMajatkowe.WNIESIENIE_PRZEDSIEBIORSTWA | ZdarzenieMajatkowe.WNIESIENIE_MAJATKU_ZLIKWIDOWANEGO:
            return (CIT_28K_1_6_B,)
        case ZdarzenieMajatkowe.PRZEJECIE_LUB_OTRZYMANIE_WKLADU:
            return (CIT_28K_2,)
        case _:
            assert_never(zdarzenie)


def utrata_prawa(r: Rachunek, d: DaneUtraty) -> Obliczenie:
    """Utrata prawa do ryczałtu, art. 28l ust. 1: wygrywa wcześniejszy dzień, a przy równym kolejność z listy."""
    formalne = _ustal_powod(
        r,
        "formalne",
        "Warunki formalne niespełnione",
        not d.warunki_formalne_ok,
        (CIT_28L_1_4_A,),
    )
    ksiegi = _ustal_powod(
        r,
        "ksiegi",
        "Księgi nie pozwalają ustalić wyniku finansowego",
        not d.ksiegi_pozwalaja_ustalic_wynik,
        (CIT_28L_1_4_B,),
    )
    przejecie = _ustal_powod(
        r,
        "przejecie",
        "Przejęcie innego podmiotu bez wyjątków",
        d.przejecie_innego and not (d.przejmowany_na_ryczalcie or d.przejmowany_zamknal_ksiegi_i_rozliczyl_7aa),
        (CIT_28L_1_4_C,),
    )
    przejety = _ustal_powod(
        r,
        "przejety",
        "Przejęcie przez podmiot spoza ryczałtu",
        d.przejecie_przez_innego and not d.przejmujacy_na_ryczalcie,
        (CIT_28L_1_4_D,),
    )
    pasywne = _ustal_powod(
        r,
        "pasywne",
        "Przychody pasywne przekraczają połowę przychodów",
        not d.przychody_pasywne_ok,
        (CIT_28L_1_3, CIT_28J_1_2),
    )
    zatrudnienie = _ustal_powod(
        r,
        "zatrudnienie",
        "Zatrudnienie albo wydatki na wynagrodzenia są za małe",
        not d.zatrudnienie_ok,
        (CIT_28L_1_3, CIT_28J_1_3_A, CIT_28J_1_3_B),
    )
    rezygnacja = _ustal_powod(
        r, "rezygnacja", "Rezygnacja z ryczałtu skuteczna", d.rezygnacja_skuteczna, (CIT_28L_1_1,)
    )

    # Kolejność listy to kolejność przy równych dniach, jak w przepisie.
    przyczyny: list[tuple[str, date]] = []
    if formalne:
        przyczyny.append(("formalne", d.koniec_roku_poprzedniego))
    if ksiegi:
        przyczyny.append(("ksiegi", d.koniec_roku_poprzedniego))
    if przejecie:
        przyczyny.append(("przejecie", d.koniec_roku_poprzedniego))
    if przejety:
        przyczyny.append(("przejety", d.koniec_roku_poprzedniego))
    if pasywne:
        przyczyny.append(("pasywne", d.koniec_roku))
    if zatrudnienie:
        przyczyny.append(("zatrudnienie", d.koniec_roku))
    if rezygnacja:
        przyczyny.append(("rezygnacja", d.koniec_roku))

    if not przyczyny:
        r.ustal(
            "przyczyna",
            "Przyczyna utraty prawa",
            "brak",
            "Żadna przyczyna utraty prawa nie zachodzi.",
            (CIT_28L_1_1,),
        )
        r.ustal(
            "utrata", "Prawo do ryczałtu utracone", False, "Prawo do ryczałtu nie jest utracone.", (CIT_28L_1_1,)
        )
        return r.wynik()

    przyczyna, dzien = min(przyczyny, key=lambda para: para[1])
    r.ustal(
        "przyczyna",
        "Przyczyna utraty prawa",
        przyczyna,
        "Przyczyna z najwcześniejszym dniem utraty, a przy równym dniu pierwsza z listy.",
        (CIT_28L_1_1, CIT_28L_1_3, CIT_28L_1_4),
    )
    r.ustal(
        "dzien_utraty",
        "Dzień utraty prawa",
        dzien,
        "Prawo do ryczałtu kończy się tego dnia.",
        (CIT_28L_1_1, CIT_28L_1_4),
    )
    r.ustal("utrata", "Prawo do ryczałtu utracone", True, "Prawo do ryczałtu jest utracone.", (CIT_28L_1_1,))
    return r.wynik()


def ponowny_wybor(r: Rachunek, d: DanePonownegoWyboru) -> Obliczenie:
    """Ponowne zawiadomienie po utracie prawa, art. 28l ust. 2: 36 miesięcy od końca roku utraty i trzeci rok."""
    koniec_roku_utraty = r.koniec_roku(
        "koniec_roku_utraty", "Koniec roku utraty prawa", d.dzien_utraty, (CIT_28L_2,)
    )
    koniec_36 = r.przesun(
        "koniec_36_miesiecy",
        "Koniec 36 miesięcy po roku utraty prawa",
        koniec_roku_utraty,
        r.przepis("cit.estonski_karencja"),
        (CIT_28L_2,),
    )
    koniec = max(koniec_36, d.koniec_trzeciego_roku)
    r.ustal(
        "koniec_karencji",
        "Koniec karencji po utracie prawa",
        koniec,
        "Późniejszy z dni: koniec 36 miesięcy i koniec trzeciego roku.",
        (CIT_28L_2,),
    )
    r.ustal(
        "zawiadomienie_od",
        "Pierwszy dzień ponownego zawiadomienia",
        dzien_po(koniec),
        "Zawiadomienie wolno złożyć od następnego dnia po końcu karencji.",
        (CIT_28L_2,),
    )
    return r.wynik()


def podmiot_w_oswiadczeniu(r: Rachunek, d: DaneOswiadczeniaWspolnika) -> Obliczenie:
    """Oświadczenie wspólnika o podmiotach, art. 28s ust. 1 i 2: próg 5 % i tylko podmioty z transakcjami."""
    prog = r.przepis("cit.estonski_prog_oswiadczenia")
    udzial = r.dana("udzial", "Udział wspólnika w spółce", d.udzial, Jednostka.ULAMEK)
    prog_osiagniety = r.porownaj(
        "prog_osiagniety",
        "Udział nie mniejszy niż próg oświadczenia",
        udzial,
        Relacja.NIE_MNIEJSZE,
        prog,
        (CIT_28S_1,),
    )
    transakcje = d.spolka_ma_transakcje
    r.ustal(
        "transakcje",
        "Spółka dokonuje transakcji z podmiotem",
        transakcje,
        "Spółka ma transakcje z podmiotem." if transakcje else "Spółka nie ma transakcji z podmiotem.",
        (CIT_28S_2,),
    )
    wymagany = prog_osiagniety and transakcje
    r.ustal(
        "wymagany",
        "Oświadczenie wspólnika wymagane",
        wymagany,
        "Podmiot trafia do oświadczenia." if wymagany else "Podmiot nie trafia do oświadczenia.",
        (CIT_28S_1, CIT_28S_2),
    )
    return r.wynik()


def _wybor[D](klucz: str, regula: Regula[D]) -> Wybor[D]:
    # Spółka z CIT i CIT estońskim: przepis od tych statusów nie zależy, więc jeden wiersz obejmuje oba.
    return Wybor(
        klucz=klucz,
        od=OD_ROKU_PODATKOWEGO,
        wiersze=(Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=regula, okno=_OKNO), BRAK_FORMA),
    )


WYBOR_OKRES: Wybor[DaneOkresu] = _wybor("cit.estonski_okres", okres_ryczaltu)
WYBOR_WYLACZENIA: Wybor[DaneWylaczen] = _wybor("cit.estonski_wylaczenia", wylaczenia)
WYBOR_UTRATA: Wybor[DaneUtraty] = _wybor("cit.estonski_utrata", utrata_prawa)
WYBOR_PONOWNY_WYBOR: Wybor[DanePonownegoWyboru] = _wybor("cit.estonski_ponowny_wybor", ponowny_wybor)
WYBOR_OSWIADCZENIE_WSPOLNIKA: Wybor[DaneOswiadczeniaWspolnika] = _wybor(
    "cit.estonski_oswiadczenie_wspolnika", podmiot_w_oswiadczeniu
)

WYBORY: tuple[
    Wybor[DaneOkresu]
    | Wybor[DaneWylaczen]
    | Wybor[DaneUtraty]
    | Wybor[DanePonownegoWyboru]
    | Wybor[DaneOswiadczeniaWspolnika],
    ...,
] = (WYBOR_OKRES, WYBOR_WYLACZENIA, WYBOR_UTRATA, WYBOR_PONOWNY_WYBOR, WYBOR_OSWIADCZENIE_WSPOLNIKA)
