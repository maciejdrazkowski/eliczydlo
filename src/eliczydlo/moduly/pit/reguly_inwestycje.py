"""Reguły zwolnienia dochodu ze strefy (SSE) i z decyzji o wsparciu (PSI): miesiące objęte decyzją, limit pomocy i dochód zwolniony."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_inwestycje import (
    DaneZwolnieniaInwestycji,
    KwotyMiesiaca,
    MiesiacInwestycji,
    PodstawaZwolnienia,
)
from eliczydlo.moduly.pit.podstawy import (
    DU_2026_1542_ART_4,
    PIT_21_1_63A,
    PIT_21_1_63B,
    PIT_21_5A,
    PIT_21_5AA,
    PIT_21_5CC,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_spolka
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Zwolnienia w tym programie liczą się od 1.01.2026. SSE obowiązuje do końca 2026 r., a od 2027 r. pkt 63a jest uchylony.
OD = date(2026, 1, 1)
OD_UCHYLENIA_SSE = date(2027, 1, 1)
KONIEC_SSE = date(2026, 12, 31)

KODY_ODMOW: tuple[str, ...] = (
    "pit.sse_uchylone",
    "pit.zwolnienie_nie_na_ryczalcie",
    "pit.zwolnienie_brak_kwot",
    "pit.zwolnienie_brak_pomocy",
    "pit.zwolnienie_ponad_pomoc",
    "pit.psi_zly_czas",
    "pit.psi_brak_startu",
)

_PRZEPISY_SSE: tuple[Podstawa, ...] = (PIT_21_1_63A, PIT_21_5A, PIT_21_5CC)
_PRZEPISY_PSI: tuple[Podstawa, ...] = (PIT_21_1_63B, PIT_21_5A, PIT_21_5AA)

# Miesiąc objęty decyzją: numer w decyzji, klucz YYYY-MM, miesiąc i jego kwoty.
_Wlaczony = tuple[int, str, MiesiacInwestycji, KwotyMiesiaca]


def zwolnienie_sse(r: Rachunek, d: DaneZwolnieniaInwestycji) -> Obliczenie:
    return _zwolnienie(r, d, PodstawaZwolnienia.SSE)


def zwolnienie_psi(r: Rachunek, d: DaneZwolnieniaInwestycji) -> Obliczenie:
    _sprawdz_czas_psi(r, d)
    # Nowe zasady (miesiąc startu pomocy) dotyczą decyzji wszczętych i wydanych od 2027 r. Dla wcześniej wszczętej obowiązuje dawne brzmienie, czyli od wydania (art. 26 ust. 1 i 3 DU/2026/1542).
    wszczeta_nowo = r.obowiazuje("pit.psi_nowe_zasady", d.dzien_wszczecia, jako="psi_nowe_zasady.wszczecie")
    wydana_nowo = r.obowiazuje("pit.psi_nowe_zasady", d.dzien_wydania, jako="psi_nowe_zasady.wydanie")
    nowe_zasady = wszczeta_nowo and wydana_nowo
    start: date | None = None
    if nowe_zasady:
        if d.dzien_startu_pomocy is None:
            raise Odmowa(
                "pit.psi_brak_startu",
                "Podaj dzień, od którego działa pomoc.",
                "Znajdziesz go w decyzji o wsparciu.",
                pole="dzien_startu_pomocy",
                przepisy=_PRZEPISY_PSI,
            )
        start = d.dzien_startu_pomocy
    r.termin("rdzen.psi_przechowanie_ksiag", r.dzien)
    return _zwolnienie(r, d, PodstawaZwolnienia.PSI, start)


def _zwolnienie(
    r: Rachunek, d: DaneZwolnieniaInwestycji, podstawa: PodstawaZwolnienia, start: date | None = None
) -> Obliczenie:
    przepisy = _PRZEPISY_SSE if podstawa is PodstawaZwolnienia.SSE else _PRZEPISY_PSI
    wlaczone = _wlaczone_miesiace(r, d, start)
    _podatek_pomocy(r, d, wlaczone, przepisy)
    przychody: list[Kwota] = []
    koszty: list[Kwota] = []
    for _, klucz, m, kwoty in wlaczone:
        if not m.w_okresie:
            continue
        licznik = r.dana(f"udzial_licznik.{klucz}", "Licznik udziału wspólnika", Decimal(m.udzial_licznik), Jednostka.ULAMEK)
        mianownik = r.dana(
            f"udzial_mianownik.{klucz}", "Mianownik udziału wspólnika", Decimal(m.udzial_mianownik), Jednostka.ULAMEK
        )
        przychod = r.dana(f"przychod.{klucz}", "Przychód z działalności objętej decyzją w miesiącu", kwoty.przychod, Jednostka.ZL)
        koszt = r.dana(f"koszty.{klucz}", "Koszty z działalności objętej decyzją w miesiącu", kwoty.koszty, Jednostka.ZL)
        przychody.append(r.proporcja(f"przychod_udzialu.{klucz}", "Przychód udziału w miesiącu", przychod, licznik, mianownik))
        koszty.append(r.proporcja(f"koszty_udzialu.{klucz}", "Koszty udziału w miesiącu", koszt, licznik, mianownik))
    przychod_razem = r.suma("przychod", "Przychód zwolniony w okresie", *przychody, przepisy=przepisy)
    koszty_razem = r.suma("koszty", "Koszty zwolnionego przychodu w okresie", *koszty, przepisy=przepisy)
    roznica = r.roznica("dochod_roznica", "Przychód minus koszty w okresie", przychod_razem, koszty_razem, przepisy=przepisy)
    zero = r.zero("zero_dochodu", "Zero", "Strata jednego miesiąca zmniejsza dochód innego, a nie daje dochodu zwolnionego.", ())
    dochod = r.wieksza("dochod_zwolniony", "Dochód zwolniony w okresie", roznica, zero, przepisy=przepisy)
    return r.wynik(przychod_razem, koszty_razem, dochod)


def _sprawdz_czas_psi(r: Rachunek, d: DaneZwolnieniaInwestycji) -> None:
    # Czas decyzji liczy się od wydania, a przepis wybiera się dniem wszczęcia postępowania.
    czas_min = r.przepis("rdzen.psi_czas_min", d.dzien_wszczecia)
    czas_max = r.przepis("rdzen.psi_czas_max", d.dzien_wszczecia)
    najwczesniej = r.przesun("psi_czas_od", "Najwcześniejszy koniec decyzji", d.dzien_wydania, czas_min, czas_min.przepisy)
    najpozniej = r.przesun("psi_czas_do", "Najpóźniejszy koniec decyzji", d.dzien_wydania, czas_max, czas_max.przepisy)
    po_min = r.porownaj_dni(
        "psi_koniec_po_min", "Koniec decyzji nie wcześniej niż najkrótszy czas", d.dzien_konca,
        Relacja.NIE_MNIEJSZE, najwczesniej, czas_min.przepisy,
    )
    przed_max = r.porownaj_dni(
        "psi_koniec_przed_max", "Koniec decyzji nie później niż najdłuższy czas", d.dzien_konca,
        Relacja.NIE_WIEKSZE, najpozniej, czas_max.przepisy,
    )
    if not (po_min and przed_max):
        raise Odmowa(
            "pit.psi_zly_czas",
            "Decyzja o wsparciu nie może trwać tak długo albo tak krótko.",
            "Sprawdź daty w decyzji.",
            pole="dzien_konca",
            przepisy=(*czas_min.przepisy, *czas_max.przepisy),
        )


def _wlaczone_miesiace(
    r: Rachunek, d: DaneZwolnieniaInwestycji, start: date | None
) -> tuple[_Wlaczony, ...]:
    wynik: list[_Wlaczony] = []
    for n, m in enumerate(d.miesiace):
        klucz = f"{m.poczatek.year:04d}-{m.poczatek.month:02d}"
        # Zwolnienie nie działa przed wydaniem decyzji. Przy nowych zasadach miesiąc musi też kończyć się nie wcześniej niż start pomocy (art. 21 ust. 5aa).
        od_wydania = r.porownaj_dni(
            f"od_wydania.{klucz}", "Miesiąc kończy się nie wcześniej niż wydanie decyzji", m.koniec,
            Relacja.NIE_MNIEJSZE, d.dzien_wydania,
        )
        if start is None:
            od_poczatku = od_wydania
        else:
            od_startu = r.porownaj_dni(
                f"od_startu.{klucz}", "Miesiąc kończy się nie wcześniej niż start pomocy", m.koniec,
                Relacja.NIE_MNIEJSZE, start, (PIT_21_5AA,),
            )
            od_poczatku = od_wydania and od_startu
        przed_koncem = r.porownaj_dni(
            f"przed_koncem.{klucz}", "Miesiąc zaczyna się nie później niż koniec decyzji", m.poczatek,
            Relacja.NIE_WIEKSZE, d.dzien_konca,
        )
        przed_utrata = True
        if d.dzien_utraty is not None:
            przed_utrata = r.porownaj_dni(
                f"przed_utrata.{klucz}", "Miesiąc kończy się przed utratą zwolnienia", m.koniec,
                Relacja.MNIEJSZE, d.dzien_utraty,
            )
        if not (od_poczatku and przed_koncem and przed_utrata):
            continue
        if m.kwoty is None:
            raise Odmowa(
                "pit.zwolnienie_brak_kwot",
                "Brakuje kwot zwolnionych za jeden z miesięcy.",
                "Wpisz przychód i koszty z inwestycji za każdy miesiąc.",
                pole=f"miesiace.{n}.kwoty",
            )
        r.ustal(
            f"na_terenie.{klucz}", "Działalność na terenie z decyzji", m.kwoty.na_terenie_z_decyzji,
            "Miesiąc liczy się, gdy działalność jest na terenie z decyzji.", (),
        )
        r.ustal(
            f"obejscie.{klucz}", "Obejście prawa", m.kwoty.obejscie_prawa,
            "Miesiąc z obejściem prawa nie jest zwolniony.", (),
        )
        if m.kwoty.na_terenie_z_decyzji and not m.kwoty.obejscie_prawa:
            wynik.append((n, klucz, m, m.kwoty))
    return tuple(wynik)


def _podatek_pomocy(
    r: Rachunek,
    d: DaneZwolnieniaInwestycji,
    wlaczone: tuple[_Wlaczony, ...],
    przepisy: tuple[Podstawa, ...],
) -> Kwota | None:
    # Limit pomocy liczy się dla całej firmy od 1 stycznia, także dla miesięcy spoza okresu rozliczenia.
    if not wlaczone:
        return None
    podatki = tuple(
        r.dana(f"podatek_zwolniony.{klucz}", "Podatek zwolniony w miesiącu", kwoty.podatek_zwolniony, Jednostka.ZL)
        for _, klucz, _, kwoty in wlaczone
    )
    podatek = r.suma("podatek_zwolniony", "Podatek zwolniony od 1 stycznia", *podatki, przepisy=przepisy)
    if d.pomoc_na_poczatek_roku is None:
        raise Odmowa(
            "pit.zwolnienie_brak_pomocy",
            "Nie wiemy, ile pomocy publicznej zostało na ten rok.",
            "Wpisz pomoc pozostałą na 1 stycznia.",
            pole="pomoc_na_poczatek_roku",
        )
    pomoc = r.dana("pomoc_na_poczatek_roku", "Pomoc publiczna pozostała na 1 stycznia", d.pomoc_na_poczatek_roku, Jednostka.ZL)
    if not r.porownaj("w_limicie_pomocy", "Zwolnienie mieści się w pomocy", podatek, Relacja.NIE_WIEKSZE, pomoc, przepisy):
        raise Odmowa(
            "pit.zwolnienie_ponad_pomoc",
            "Zwolnienie przekracza dopuszczalną pomoc publiczną.",
            "Sprawdź pozostałą pomoc. Podatek od nadwyżki ustal z doradcą.",
            pole=f"miesiace.{_miesiac_przekraczajacy(wlaczone, d.pomoc_na_poczatek_roku)}.kwoty.podatek_zwolniony",
            przepisy=przepisy,
        )
    return podatek


def _miesiac_przekraczajacy(wlaczone: tuple[_Wlaczony, ...], pomoc: Decimal) -> int:
    """Numer miesiąca w decyzji, w którym narastający podatek zwolniony od 1 stycznia przekracza pomoc."""
    narastajaco = Decimal(0)
    for n, _, _, kwoty in wlaczone:
        narastajaco += kwoty.podatek_zwolniony
        if narastajaco > pomoc:
            return n
    raise ValueError("podatek zwolniony mieści się w pomocy, a odmowa została wywołana")


def _brak_sse_uchylone() -> Brak:
    return Brak(
        gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
        stan=Stan.NIE_DOTYCZY,
        kod="pit.sse_uchylone",
        komunikat="Od 2027 roku dochód ze strefy nie jest zwolniony z PIT.",
        co_dalej="Rozlicz ten dochód na zasadach ogólnych.",
        okno=Okno(OD_UCHYLENIA_SSE, None),
        przepisy=(PIT_21_1_63A, DU_2026_1542_ART_4),
    )


def _brak_ryczalt() -> Brak:
    return Brak(
        gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)),
        stan=Stan.NIE_DOTYCZY,
        kod="pit.zwolnienie_nie_na_ryczalcie",
        komunikat="Zwolnienie dotyczy dochodu, a na ryczałcie nie ma dochodu.",
        co_dalej="Zapytaj doradcę o formę opodatkowania.",
        okno=Okno(OD, None),
    )


ZWOLNIENIE_SSE = Wybor[DaneZwolnieniaInwestycji](
    klucz="pit.zwolnienie_sse",
    od=OD,
    wiersze=(
        Wiersz(
            Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            zwolnienie_sse,
            Okno(OD, KONIEC_SSE),
        ),
        _brak_sse_uchylone(),
        _brak_ryczalt(),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

ZWOLNIENIE_PSI = Wybor[DaneZwolnieniaInwestycji](
    klucz="pit.zwolnienie_psi",
    od=OD,
    wiersze=(
        Wiersz(
            Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            zwolnienie_psi,
            Okno(OD, None),
        ),
        _brak_ryczalt(),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneZwolnieniaInwestycji], ...] = (ZWOLNIENIE_SSE, ZWOLNIENIE_PSI)
