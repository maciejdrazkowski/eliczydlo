"""Reguły limitu zwolnienia z VAT (art. 113 ustawy o VAT) i wartości liczonej do limitu.

Limit sprawdza się na dzień badania, a wartość do limitu na dzień sprzedaży. Warianty z `_2026` różnią się od
wariantów od 2027 r. tylko podstawami prawnymi, bo przemieszczenie własnych towarów do UE zmienia się 1.01.2027.
"""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.vat.dane import (
    Czynnosc,
    DaneDrugiegoRoku,
    DaneLimitu,
    DanePowrotu,
    DaneRozpoczecia,
    DaneWartosci,
    DaneWylaczen,
    Przyczyna,
    RodzajCzynnosci,
)
from eliczydlo.moduly.vat.podstawy import (
    OD,
    OD_2027,
    OD_T,
    P_2_1,
    P_2_2,
    VAT_113_1,
    VAT_113_1A,
    VAT_113_9,
    VAT_113_10,
    VAT_113_11,
    VAT_113_11A,
    VAT_113_12,
    VAT_113_5,
    VAT_113_13,
    VAT_2_22,
    Z_5,
)
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "vat.czynnosc_poza_latami",
    "vat.rozpoczecie_inny_rok",
    "vat.czynnosc_przed_pierwsza",
    "vat.brak_wartosci_rynkowej",
    "vat.brak_odpowiedzi_o_wylaczeniach",
    "vat.brak_sprzedazy_2025",
    "vat.powrot_po_rezygnacji_2025",
)

# Wspólny wiersz dla wszystkich reguł limitu: czynny podatnik VAT nie ma limitu zwolnienia.
BRAK_LIMIT_CZYNNY = Brak(
    gdy=Gdy(vat=(StatusVat.CZYNNY,)),
    stan=Stan.NIE_DOTYCZY,
    kod="vat.limit_czynny",
    komunikat="Firma jest czynnym podatnikiem VAT, więc limit zwolnienia jej nie dotyczy.",
    co_dalej="Sprawdź, od kiedy możesz wrócić do zwolnienia.",
    okno=Okno(OD, None),
    przepisy=(VAT_113_1,),
)


def _wlicza(rodzaj: RodzajCzynnosci, dzien: date) -> bool:
    match rodzaj:
        case RodzajCzynnosci.SPRZEDAZ_KRAJOWA | RodzajCzynnosci.SPRZEDAZ_DO_UE | RodzajCzynnosci.EKSPORT:
            # Art. 113 ust. 2 nie wyłącza tych sprzedaży z limitu, a rok poprzedni mógł być rokiem czynnego podatnika.
            return True
        case RodzajCzynnosci.ZWOLNIONA_NIERUCHOMOSCI_FINANSE_UBEZPIECZENIA:
            # Zwolnienia z nieruchomości, finansów i ubezpieczeń liczą się tylko jako działalność główna.
            return True
        case (
            RodzajCzynnosci.ZWOLNIONA_PRZEDMIOTOWO
            | RodzajCzynnosci.ZWOLNIONA_POMOCNICZA
            | RodzajCzynnosci.SRODEK_TRWALY
            | RodzajCzynnosci.ODLEGLOSC_POZA_KRAJEM
            | RodzajCzynnosci.IMPORT_NA_ODLEGLOSC_POZA_KRAJEM
        ):
            return False
        case RodzajCzynnosci.PRZEMIESZCZENIE_WLASNYCH_TOWAROW_UE:
            # Za 2026 r. obowiązywało dawne brzmienie, w którym przemieszczenie nie wchodziło do limitu.
            return dzien >= OD_2027
        case _:
            assert_never(rodzaj)


def _poza_latami(indeks: int) -> Odmowa:
    return Odmowa(
        kod="vat.czynnosc_poza_latami",
        komunikat="Sprzedaż ma datę spoza sprawdzanych lat.",
        co_dalej="Popraw datę sprzedaży albo wybierz inny rok.",
        pole=f"czynnosci.{indeks}.dzien",
        przepisy=(VAT_113_1,),
    )


def _rozpoczecie_inny_rok(podstawy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        kod="vat.rozpoczecie_inny_rok",
        komunikat="Dzień pierwszej sprzedaży nie pasuje do sprawdzanego roku.",
        co_dalej="Popraw dzień pierwszej sprzedaży albo wybierz inny rok.",
        pole="pierwsza_czynnosc",
        przepisy=podstawy,
    )


def _sprawdz_lata(r: Rachunek, czynnosci: tuple[Czynnosc, ...], lata: tuple[int, ...]) -> None:
    # Czynność po dniu badania albo spoza sprawdzanych lat nie ma miejsca w sumie, więc to odmowa, a nie pominięcie.
    for indeks, czynnosc in enumerate(czynnosci):
        if czynnosc.dzien.year not in lata or czynnosc.dzien > r.dzien:
            raise _poza_latami(indeks)


def _sprawdz_poczatek(pierwsza: date, czynnosci: tuple[Czynnosc, ...], podstawy: tuple[Podstawa, ...]) -> None:
    if any(czynnosc.dzien < pierwsza for czynnosc in czynnosci):
        raise Odmowa(
            kod="vat.czynnosc_przed_pierwsza",
            komunikat="Jest sprzedaż wcześniejsza niż podany dzień pierwszej sprzedaży.",
            co_dalej="Popraw dzień pierwszej sprzedaży.",
            pole="pierwsza_czynnosc",
            przepisy=podstawy,
        )


def _limit(r: Rachunek) -> Kwota:
    # Ta sama kwota służy roku badanego i roku poprzedniego, więc drugiego odczytu nie ma.
    return r.przepis("vat.limit_zwolnienia", date(r.dzien.year, 1, 1))


def _kwoty(r: Rachunek, czynnosci: tuple[Czynnosc, ...]) -> tuple[Kwota, ...]:
    return tuple(
        r.dana(f"czynnosc.{czynnosc.id}", f"Sprzedaż {czynnosc.id}", czynnosc.wartosc_bez_podatku, Jednostka.ZL)
        for czynnosc in czynnosci
    )


def _biezace_roku(
    czynnosci: tuple[Czynnosc, ...], kwoty: tuple[Kwota, ...], rok: int
) -> tuple[tuple[Czynnosc, Kwota], ...]:
    pary = [para for para in zip(czynnosci, kwoty, strict=True) if para[0].dzien.year == rok]
    # Sortowanie jest stabilne, więc czynności z tego samego dnia zostają w kolejności listy.
    pary.sort(key=lambda para: para[0].dzien)
    return tuple(pary)


def _wliczone_roku(czynnosci: tuple[Czynnosc, ...], kwoty: tuple[Kwota, ...], rok: int) -> tuple[Kwota, ...]:
    return tuple(
        kwota
        for czynnosc, kwota in zip(czynnosci, kwoty, strict=True)
        if czynnosc.dzien.year == rok and _wlicza(czynnosc.rodzaj, czynnosc.dzien)
    )


def _sprzedaz_roku(
    r: Rachunek, pary: tuple[tuple[Czynnosc, Kwota], ...], limit: Kwota, podstawy: tuple[Podstawa, ...]
) -> tuple[Kwota, Czynnosc | None]:
    # Suma rośnie po każdej wliczanej czynności; pierwsza, po której suma przekracza limit, kończy liczenie.
    wliczone: list[Kwota] = []
    for czynnosc, kwota in pary:
        if _wlicza(czynnosc.rodzaj, czynnosc.dzien):
            wliczone.append(kwota)
        suma = r.suma(f"suma.{czynnosc.id}", f"Suma sprzedaży do {czynnosc.id}", *wliczone, przepisy=podstawy)
        if r.porownaj(
            f"przekracza.{czynnosc.id}", f"Suma ponad limit po {czynnosc.id}", suma, Relacja.WIEKSZE, limit, podstawy
        ):
            return r.suma("wartosc_sprzedazy", "Sprzedaż do przekroczenia", *wliczone, przepisy=podstawy), czynnosc
    return r.suma("wartosc_sprzedazy", "Sprzedaż w roku", *wliczone, przepisy=podstawy), None


def _limit_proporcjonalny(
    r: Rachunek, limit: Kwota, dni_dzialalnosci: Kwota, dni_roku: Kwota, podstawy: tuple[Podstawa, ...]
) -> tuple[Kwota, Kwota]:
    razy_dni = r.iloczyn("limit_razy_dni", "Limit razy dni działalności", limit, dni_dzialalnosci, przepisy=podstawy)
    dokladny = r.iloraz(
        "limit_proporcjonalny", "Limit za okres działalności, dokładnie", razy_dni, dni_roku, przepisy=podstawy
    )
    # Porównania idą na kwocie dokładnej, a grosze służą tylko do zapisu i pokazania.
    grosze = r.zaokraglij(
        "limit_proporcjonalny_grosze", "Limit za okres działalności", dokladny, Zaokraglenie.GROSZ_OD_POLOWY, podstawy
    )
    return dokladny, grosze


def _zwolnienie_limit(r: Rachunek, d: DaneLimitu, podstawy: tuple[Podstawa, ...]) -> Obliczenie:
    rok = r.dzien.year
    _sprawdz_lata(r, d.czynnosci, (rok - 1, rok))
    limit = _limit(r)
    kwoty = _kwoty(r, d.czynnosci)
    # Sprzedaż to pojęcie z art. 2 pkt 22, więc sumy sprzedaży cytują ten przepis obok limitu z art. 113.
    podstawy_sprzedazy = (*podstawy, VAT_2_22)
    wartosc_poprzedniego = r.suma(
        "wartosc_poprzedniego_roku", "Sprzedaż w poprzednim roku",
        *_wliczone_roku(d.czynnosci, kwoty, rok - 1), przepisy=podstawy_sprzedazy,
    )
    ponad = r.porownaj(
        "poprzedni_rok_ponad_limit", "Poprzedni rok przekroczył limit", wartosc_poprzedniego, Relacja.WIEKSZE, limit,
        podstawy,
    )
    if ponad:
        r.ustal("zwolnienie", "Zwolnienie z VAT przysługuje", False,
                "Poprzedni rok przekroczył limit, więc zwolnienia nie ma.", podstawy)
        return r.wynik(wartosc_poprzedniego)
    sprzedaz, przekraczajaca = _sprzedaz_roku(
        r, _biezace_roku(d.czynnosci, kwoty, rok), limit, podstawy_sprzedazy
    )
    if przekraczajaca is None:
        r.ustal("zwolnienie", "Zwolnienie z VAT przysługuje", True, "Sprzedaż nie przekroczyła limitu.", podstawy)
        return r.wynik(wartosc_poprzedniego, sprzedaz)
    # Zwolnienie traci moc od czynności, która przekroczyła kwotę, więc nadwyżka i ustalenie cytują art. 113 ust. 5.
    nadwyzka = r.roznica("nadwyzka", "Kwota ponad limit", sprzedaz, limit, przepisy=(VAT_113_5,))
    r.ustal(
        "zwolnienie", "Zwolnienie z VAT przysługuje", False, "Sprzedaż przekroczyła limit.", (*podstawy, VAT_113_5),
    )
    r.ustal(
        "czynnosc_przekraczajaca", "Sprzedaż, która przekroczyła limit", przekraczajaca.id,
        "Czynność, po której suma przekracza limit.", (VAT_113_5,),
    )
    return r.wynik(wartosc_poprzedniego, sprzedaz, nadwyzka)


def _zwolnienie_rozpoczecie(r: Rachunek, d: DaneRozpoczecia, podstawy: tuple[Podstawa, ...]) -> Obliczenie:
    rok = r.dzien.year
    if d.pierwsza_czynnosc.year != rok:
        raise _rozpoczecie_inny_rok(podstawy)
    _sprawdz_lata(r, d.czynnosci, (rok,))
    _sprawdz_poczatek(d.pierwsza_czynnosc, d.czynnosci, podstawy)
    limit = _limit(r)
    dni_dzialalnosci = r.dni(
        "dni_dzialalnosci", "Dni działalności w roku", Okres(d.pierwsza_czynnosc, date(rok, 12, 31)), podstawy
    )
    dni_roku = r.dni("dni_roku", "Dni w roku", Okres.rok(rok), podstawy)
    dokladny, grosze = _limit_proporcjonalny(r, limit, dni_dzialalnosci, dni_roku, podstawy)
    kwoty = _kwoty(r, d.czynnosci)
    sprzedaz, przekraczajaca = _sprzedaz_roku(r, _biezace_roku(d.czynnosci, kwoty, rok), dokladny, podstawy)
    if przekraczajaca is None:
        r.ustal("zwolnienie", "Zwolnienie z VAT przysługuje", True, "Sprzedaż nie przekroczyła limitu.", podstawy)
        return r.wynik(grosze, sprzedaz)
    nadwyzka = r.roznica("nadwyzka", "Kwota ponad limit", sprzedaz, grosze, przepisy=podstawy)
    r.ustal("zwolnienie", "Zwolnienie z VAT przysługuje", False, "Sprzedaż przekroczyła limit.", podstawy)
    r.ustal(
        "czynnosc_przekraczajaca", "Sprzedaż, która przekroczyła limit", przekraczajaca.id,
        "Czynność, po której suma przekracza limit.", podstawy,
    )
    r.ustal(
        "dzien_utraty", "Dzień utraty zwolnienia", przekraczajaca.dzien,
        "Dzień czynności, po której suma przekracza limit.", podstawy,
    )
    return r.wynik(grosze, sprzedaz, nadwyzka)


def _zwolnienie_drugi_rok(r: Rachunek, d: DaneDrugiegoRoku, podstawy: tuple[Podstawa, ...]) -> Obliczenie:
    rok = r.dzien.year
    if d.pierwsza_czynnosc.year != rok - 1:
        raise _rozpoczecie_inny_rok(podstawy)
    _sprawdz_lata(r, d.czynnosci, (rok - 1, rok))
    _sprawdz_poczatek(d.pierwsza_czynnosc, d.czynnosci, podstawy)
    limit = _limit(r)
    dni_dzialalnosci = r.dni(
        "dni_dzialalnosci", "Dni działalności w roku poprzednim",
        Okres(d.pierwsza_czynnosc, date(rok - 1, 12, 31)), podstawy,
    )
    dni_roku = r.dni("dni_roku", "Dni w roku poprzednim", Okres.rok(rok - 1), podstawy)
    dokladny, grosze = _limit_proporcjonalny(r, limit, dni_dzialalnosci, dni_roku, podstawy)
    kwoty = _kwoty(r, d.czynnosci)
    wartosc_poprzedniego = r.suma(
        "wartosc_poprzedniego_roku", "Sprzedaż w poprzednim roku",
        *_wliczone_roku(d.czynnosci, kwoty, rok - 1), przepisy=podstawy,
    )
    ponad = r.porownaj(
        "poprzedni_rok_ponad_limit", "Poprzedni rok przekroczył limit proporcjonalny", wartosc_poprzedniego,
        Relacja.WIEKSZE, dokladny, podstawy,
    )
    if ponad:
        r.ustal("zwolnienie", "Zwolnienie z VAT przysługuje", False,
                "Poprzedni rok przekroczył limit, więc zwolnienia nie ma.", podstawy)
        return r.wynik(grosze, wartosc_poprzedniego)
    sprzedaz, przekraczajaca = _sprzedaz_roku(r, _biezace_roku(d.czynnosci, kwoty, rok), limit, podstawy)
    if przekraczajaca is None:
        r.ustal("zwolnienie", "Zwolnienie z VAT przysługuje", True, "Sprzedaż nie przekroczyła limitu.", podstawy)
        return r.wynik(grosze, wartosc_poprzedniego, sprzedaz)
    nadwyzka = r.roznica("nadwyzka", "Kwota ponad limit", sprzedaz, limit, przepisy=podstawy)
    r.ustal("zwolnienie", "Zwolnienie z VAT przysługuje", False, "Sprzedaż przekroczyła limit.", podstawy)
    r.ustal(
        "czynnosc_przekraczajaca", "Sprzedaż, która przekroczyła limit", przekraczajaca.id,
        "Czynność, po której suma przekracza limit.", podstawy,
    )
    r.ustal(
        "dzien_utraty", "Dzień utraty zwolnienia", przekraczajaca.dzien,
        "Dzień czynności, po której suma przekracza limit.", podstawy,
    )
    return r.wynik(grosze, wartosc_poprzedniego, sprzedaz, nadwyzka)


def zwolnienie_limit_2026(r: Rachunek, d: DaneLimitu) -> Obliczenie:
    return _zwolnienie_limit(r, d, (VAT_113_1, Z_5, VAT_113_9, P_2_1))


def zwolnienie_limit(r: Rachunek, d: DaneLimitu) -> Obliczenie:
    return _zwolnienie_limit(r, d, (VAT_113_1, VAT_113_1A, VAT_113_9, P_2_1))


def zwolnienie_rozpoczecie_2026(r: Rachunek, d: DaneRozpoczecia) -> Obliczenie:
    return _zwolnienie_rozpoczecie(r, d, (VAT_113_1, Z_5, VAT_113_9))


def zwolnienie_rozpoczecie(r: Rachunek, d: DaneRozpoczecia) -> Obliczenie:
    return _zwolnienie_rozpoczecie(r, d, (VAT_113_1, VAT_113_1A, VAT_113_9))


def zwolnienie_drugi_rok_2026(r: Rachunek, d: DaneDrugiegoRoku) -> Obliczenie:
    return _zwolnienie_drugi_rok(r, d, (VAT_113_1, Z_5, VAT_113_10, VAT_113_11, P_2_2))


def zwolnienie_drugi_rok(r: Rachunek, d: DaneDrugiegoRoku) -> Obliczenie:
    return _zwolnienie_drugi_rok(r, d, (VAT_113_1, VAT_113_1A, VAT_113_10, VAT_113_11, P_2_2))


def wartosc_do_limitu(r: Rachunek, d: DaneWartosci) -> Obliczenie:
    if not d.powiazany_zaniza:
        r.ustal(
            "powiazanie", "Kontrahent powiązany, a cena zaniża wartość", False,
            "Bez powiązania do limitu wchodzi wartość sprzedaży, a nie rynkowa.", (VAT_113_12,),
        )
        return r.wynik(r.dana("wartosc_do_limitu", "Wartość liczona do limitu", d.wartosc, Jednostka.ZL))
    if d.wartosc_rynkowa is None:
        raise Odmowa(
            kod="vat.brak_wartosci_rynkowej",
            komunikat="Brakuje wartości rynkowej sprzedaży dla powiązanego kontrahenta.",
            co_dalej="Wpisz cenę, jaką zapłaciłby niepowiązany klient.",
            pole="wartosc_rynkowa",
            przepisy=(VAT_113_12,),
        )
    r.ustal(
        "powiazanie", "Kontrahent powiązany, a cena zaniża wartość", True,
        "Powiązanie zaniża cenę, więc do limitu liczy się wartość rynkowa.", (VAT_113_12,),
    )
    wartosc = r.dana("wartosc", "Wartość sprzedaży", d.wartosc, Jednostka.ZL)
    rynkowa = r.dana("wartosc_rynkowa", "Wartość rynkowa sprzedaży", d.wartosc_rynkowa, Jednostka.ZL)
    # Powiązanie zaniżające cenę nie może obniżyć wartości do limitu poniżej ceny rynkowej.
    return r.wynik(r.wieksza("wartosc_do_limitu", "Wartość liczona do limitu", wartosc, rynkowa, przepisy=(VAT_113_12,)))


# Wyłączenia ze zwolnienia (art. 113 ust. 13). Czynność bez końca trwa do 31.12 swojego roku.
def wylaczenie_ze_zwolnienia(r: Rachunek, d: DaneWylaczen) -> Obliczenie:
    if d.sprawdzono is None:
        raise Odmowa(
            kod="vat.brak_odpowiedzi_o_wylaczeniach",
            komunikat="Nie wiadomo, czy firma sprzedaje towary lub usługi wyłączone ze zwolnienia.",
            co_dalej="Zaznacz je na liście albo potwierdź, że ich nie ma.",
            pole="sprawdzono",
            przepisy=(VAT_113_13,),
        )
    # Czynność z poprzedniego roku nie wyłącza zwolnienia, bo tę sprawę zamyka reguła powrotu.
    poczatek_roku = date(r.dzien.year, 1, 1)
    aktualne = tuple(
        czynnosc for czynnosc in d.czynnosci if czynnosc.dzien <= r.dzien and czynnosc.do >= poczatek_roku
    )
    if not aktualne:
        r.ustal(
            "zwolnienie_dostepne", "Sprzedaż pozwala na zwolnienie", True,
            "Nie ma wyłączonych czynności.", (VAT_113_13,),
        )
        return r.wynik()
    # `min` zwraca pierwszą czynność o najmniejszym dniu, więc przy równych dniach wygrywa kolejność na liście.
    pierwsza = min(aktualne, key=lambda czynnosc: czynnosc.dzien)
    wiersz = r.wiersz_tabeli("vat.wylaczenia_zwolnienia", kod=pierwsza.kod.name)
    r.ustal(
        "zwolnienie_dostepne", "Sprzedaż pozwala na zwolnienie", False,
        "Sprzedaż jest wyłączona ze zwolnienia.", (VAT_113_13,),
    )
    r.ustal(
        "pierwszy_dzien_bez_zwolnienia", "Pierwszy dzień bez zwolnienia", pierwsza.dzien,
        "Pierwsza czynność wyłączona ze zwolnienia.", (VAT_113_13,),
    )
    r.ustal(
        "powod_wylaczenia", "Co wyłącza zwolnienie", wiersz.nazwa, "Nazwa kodu z tabeli wyłączeń.", (VAT_113_13,),
    )
    return r.wynik()


# Powrót do zwolnienia: osoba fizyczna, która wznowiła działalność, czeka tak samo (ust. 11a).
def _podstawy_czekania(r: Rachunek) -> tuple[Podstawa, ...]:
    if r.cechy.forma is Forma.JDG:
        return (VAT_113_11, VAT_113_11A)
    return (VAT_113_11,)


def _najwczesniej_po_czekaniu(r: Rachunek, utrata: date) -> date:
    podstawy = _podstawy_czekania(r)
    koniec = r.koniec_roku("koniec_roku_utraty", "Koniec roku utraty", utrata, podstawy)
    lata = r.przepis("vat.powrot_do_zwolnienia_lata")
    koniec_czekania = r.przesun("koniec_czekania", "Koniec czekania na powrót", koniec, lata, podstawy)
    return r.poczatek_nastepnego_miesiaca(
        "najwczesniej", "Najwcześniejszy powrót do zwolnienia", koniec_czekania, podstawy
    )


def _najwczesniej_z_2025(r: Rachunek, d: DanePowrotu) -> date | None:
    # Przepis przejściowy (DU/2025/896 art. 2) ocenia sprzedaż z 2025 r. progami na 1.01.2026, a nie czekaniem.
    # Zwraca `None`, gdy przepis nie daje powrotu od razu i obowiązuje czekanie.
    if d.sprzedaz_roku_utraty is None:
        raise Odmowa(
            kod="vat.brak_sprzedazy_2025",
            komunikat="Brakuje sprzedaży za 2025 r.",
            co_dalej="Wpisz sprzedaż bez VAT za 2025 r., od niej zależy powrót w 2026 r.",
            pole="sprzedaz_roku_utraty",
            przepisy=(P_2_1,),
        )
    sprzedaz = r.dana("sprzedaz_roku_utraty", "Sprzedaż w roku utraty", d.sprzedaz_roku_utraty, Jednostka.ZL)
    gorny = r.przepis("vat.limit_zwolnienia", date(2026, 1, 1))
    dolny = r.przepis("vat.limit_zwolnienia_przejscie")
    podstawa = P_2_1
    if d.pierwsza_czynnosc is not None:
        # Gdy firma działała tylko część 2025 r., oba progi są proporcjonalne do dni działalności.
        podstawa = P_2_2
        dni_dzialalnosci = r.dni(
            "dni_dzialalnosci_2025", "Dni działalności w 2025 r.",
            Okres(d.pierwsza_czynnosc, date(2025, 12, 31)), (podstawa,),
        )
        dni_roku = r.dni("dni_roku_2025", "Dni w 2025 r.", Okres.rok(2025), (podstawa,))
        gorny = r.proporcja(
            "limit_gorny", "Limit za okres działalności w 2025 r.", gorny, dni_dzialalnosci, dni_roku, (podstawa,)
        )
        dolny = r.proporcja(
            "limit_dolny", "Próg dolny za okres działalności w 2025 r.", dolny, dni_dzialalnosci, dni_roku,
            (podstawa,),
        )
    miesci = r.porownaj(
        "miesci_sie_w_limicie", "Sprzedaż mieści się w limicie", sprzedaz, Relacja.NIE_WIEKSZE, gorny, (podstawa,)
    )
    ponad = r.porownaj(
        "ponad_dawny_limit", "Sprzedaż ponad dawny limit", sprzedaz, Relacja.WIEKSZE, dolny, (podstawa,)
    )
    if d.przyczyna is Przyczyna.LIMIT and miesci:
        r.ustal(
            "najwczesniej", "Najwcześniejszy powrót do zwolnienia", date(2026, 1, 1),
            "Przepis przejściowy: sprzedaż z 2025 r. mieści się w limicie, więc powrót od 1.01.2026.",
            (podstawa,),
        )
        return date(2026, 1, 1)
    if d.przyczyna is Przyczyna.REZYGNACJA and miesci and ponad:
        raise Odmowa(
            kod="vat.powrot_po_rezygnacji_2025",
            komunikat=(
                "Program nie rozstrzyga powrotu w 2026 r. po rezygnacji w 2025 r. "
                "przy sprzedaży między dawnym a nowym limitem."
            ),
            co_dalej="Zapytaj urząd albo księgową, od kiedy możesz wrócić do zwolnienia.",
            pole="przyczyna",
            przepisy=(P_2_1,),
        )
    return None


def powrot_do_zwolnienia(r: Rachunek, d: DanePowrotu) -> Obliczenie:
    najwczesniej: date | None = None
    if d.dzien_utraty.year == 2025 and d.przyczyna is not Przyczyna.WYLACZENIE:
        najwczesniej = _najwczesniej_z_2025(r, d)
    if najwczesniej is None:
        najwczesniej = _najwczesniej_po_czekaniu(r, d.dzien_utraty)
    r.porownaj_dni(
        "moze_wrocic", "Powrót jest już możliwy", r.dzien, Relacja.NIE_MNIEJSZE, najwczesniej, _podstawy_czekania(r)
    )
    return r.wynik()


# Firma zwolniona nie wraca do zwolnienia, bo już je ma.
BRAK_POWROT_ZWOLNIONY = Brak(
    gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)),
    stan=Stan.NIE_DOTYCZY,
    kod="vat.powrot_zwolniony",
    komunikat="Firma już korzysta ze zwolnienia z VAT.",
    co_dalej="Sprawdź wykorzystanie limitu zwolnienia.",
    okno=Okno(OD_T, None),
    przepisy=(VAT_113_11,),
)

WYBOR_WYLACZENIE_ZE_ZWOLNIENIA = Wybor(
    klucz="vat.wylaczenie_ze_zwolnienia",
    od=OD_T,
    wiersze=(Wiersz(gdy=Gdy(), regula=wylaczenie_ze_zwolnienia, okno=Okno(OD_T, None)),),
)

WYBOR_POWROT_DO_ZWOLNIENIA = Wybor(
    klucz="vat.powrot_do_zwolnienia",
    od=OD_T,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=powrot_do_zwolnienia, okno=Okno(OD_T, None)),
        BRAK_POWROT_ZWOLNIONY,
    ),
)

WYBOR_ZWOLNIENIE_LIMIT = Wybor(
    klucz="vat.zwolnienie_limit",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)), regula=zwolnienie_limit_2026, okno=Okno(OD, date(2026, 12, 31))),
        Wiersz(gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)), regula=zwolnienie_limit, okno=Okno(OD_2027, None)),
        BRAK_LIMIT_CZYNNY,
    ),
)

WYBOR_ZWOLNIENIE_ROZPOCZECIE = Wybor(
    klucz="vat.zwolnienie_rozpoczecie",
    od=OD,
    wiersze=(
        Wiersz(
            gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)), regula=zwolnienie_rozpoczecie_2026, okno=Okno(OD, date(2026, 12, 31))
        ),
        Wiersz(gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)), regula=zwolnienie_rozpoczecie, okno=Okno(OD_2027, None)),
        BRAK_LIMIT_CZYNNY,
    ),
)

WYBOR_ZWOLNIENIE_DRUGI_ROK = Wybor(
    klucz="vat.zwolnienie_drugi_rok",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)), regula=zwolnienie_drugi_rok_2026, okno=Okno(OD, date(2026, 12, 31))),
        Wiersz(gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)), regula=zwolnienie_drugi_rok, okno=Okno(OD_2027, None)),
        BRAK_LIMIT_CZYNNY,
    ),
)

WYBOR_WARTOSC_DO_LIMITU = Wybor(
    klucz="vat.wartosc_do_limitu",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=wartosc_do_limitu, okno=Okno(OD, None)),),
)

WYBORY: tuple[
    Wybor[DaneLimitu]
    | Wybor[DaneRozpoczecia]
    | Wybor[DaneDrugiegoRoku]
    | Wybor[DaneWartosci]
    | Wybor[DaneWylaczen]
    | Wybor[DanePowrotu],
    ...,
] = (
    WYBOR_ZWOLNIENIE_LIMIT,
    WYBOR_ZWOLNIENIE_ROZPOCZECIE,
    WYBOR_ZWOLNIENIE_DRUGI_ROK,
    WYBOR_WARTOSC_DO_LIMITU,
    WYBOR_WYLACZENIE_ZE_ZWOLNIENIA,
    WYBOR_POWROT_DO_ZWOLNIENIA,
)
