"""Reguła `pit.data_przychodu`: dzień powstania przychodu z art. 14 ust. 1c, 1e, 1h, 1i, 1j i ust. 3 pkt 1 PIT."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.pit.dane_data_przychodu import DanePrzychodu, RodzajPrzychodu
from eliczydlo.moduly.pit.podstawy import (
    PIT_14_1C,
    PIT_14_1E,
    PIT_14_1H,
    PIT_14_1I,
    PIT_14_1J,
    PIT_14_3A,
    PIT_14_3_1,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba
from eliczydlo.silnik.firma import Ksiega, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Stan prawny od początku roku, jak w reszcie modułu PIT. Wcześniejsze lata zostają bez reguły.
OD = date(2026, 1, 1)

KOD_BRAK_DATY = "pit.przychod_brak_daty"
KOD_BRAK_WYBORU = "pit.przychod_brak_wyboru"
KOD_OKRES_DLUZSZY = "pit.okres_dluzszy_niz_rok"

KODY_ODMOW: tuple[str, ...] = (KOD_BRAK_DATY, KOD_BRAK_WYBORU, KOD_OKRES_DLUZSZY)


def dzien_przychodu(d: DanePrzychodu) -> date:
    # Wywołujący liczy regułę na tym dniu, bo od niego zależy wiersz tabeli. Reguła bierze dzień z tych
    # samych pól, więc dzień wejściowy i wynik nie mogą się rozjechać.
    match d.rodzaj:
        case RodzajPrzychodu.RZECZ_PRAWO_USLUGA:
            return _data_wykonania_1c(d)
        case RodzajPrzychodu.OKRES_ROZLICZENIOWY:
            return _wymagana(d.koniec_okresu_rozliczeniowego, "koniec_okresu_rozliczeniowego", PIT_14_1E)
        case RodzajPrzychodu.MEDIA:
            return _wymagana(d.koniec_okresu_rozliczeniowego, "koniec_okresu_rozliczeniowego", PIT_14_1H)
        case RodzajPrzychodu.INNY_PRZYCHOD:
            return _wymagana(d.data_zaplaty, "data_zaplaty", PIT_14_1I)
        case RodzajPrzychodu.WPLATA_NA_POCZET:
            return _wymagana(d.data_zaplaty, "data_zaplaty", PIT_14_3_1)
        case RodzajPrzychodu.WPLATA_Z_KASY:
            return _wymagana(d.data_zaplaty, "data_zaplaty", PIT_14_1J)
        case _:
            assert_never(d.rodzaj)


def data_przychodu(r: Rachunek, d: DanePrzychodu) -> Obliczenie:
    match d.rodzaj:
        case RodzajPrzychodu.RZECZ_PRAWO_USLUGA:
            return _wykonanie(r, d)
        case RodzajPrzychodu.OKRES_ROZLICZENIOWY:
            return _koniec_okresu(r, d, PIT_14_1E)
        case RodzajPrzychodu.MEDIA:
            return _koniec_okresu(r, d, PIT_14_1H)
        case RodzajPrzychodu.INNY_PRZYCHOD:
            zaplata = _wymagana(d.data_zaplaty, "data_zaplaty", PIT_14_1I)
            return _wynik(r, zaplata, True, "Przychód powstaje w dniu otrzymania zapłaty.", (PIT_14_1I,))
        case RodzajPrzychodu.WPLATA_NA_POCZET:
            zaplata = _wymagana(d.data_zaplaty, "data_zaplaty", PIT_14_3_1)
            return _wynik(
                r, zaplata, False, "Wpłata na poczet dostaw w następnych okresach nie jest przychodem.", (PIT_14_3_1,)
            )
        case RodzajPrzychodu.WPLATA_Z_KASY:
            return _wplata_z_kasy(r, d)
        case _:
            assert_never(d.rodzaj)


def _wykonanie(r: Rachunek, d: DanePrzychodu) -> Obliczenie:
    data = _data_wykonania_1c(d)
    opis = (
        "Przychód powstaje w najwcześniejszym z dni: wykonania, wystawienia faktury albo zapłaty. "
        "Zapłata i faktura zaliczkowa z wcześniejszego okresu się nie liczą."
    )
    return _wynik(r, data, True, opis, (PIT_14_1C,))


def _koniec_okresu(r: Rachunek, d: DanePrzychodu, podstawa: Podstawa) -> Obliczenie:
    koniec = _wymagana(d.koniec_okresu_rozliczeniowego, "koniec_okresu_rozliczeniowego", podstawa)
    if d.koniec_poprzedniego_okresu is not None:
        _sprawdz_rok(r, d.koniec_poprzedniego_okresu, koniec, podstawa)
    return _wynik(r, koniec, True, "Przychód powstaje w ostatnim dniu okresu rozliczeniowego.", (podstawa,))


def _sprawdz_rok(r: Rachunek, poprzedni: date, koniec: date, podstawa: Podstawa) -> None:
    # Okres dłuższy niż rok przekracza limit z ust. 1e i 1h, więc program odmawia i nie zgaduje podziału.
    rok = r.dana("rok", "Rok", Decimal(1), Jednostka.LATA)
    granica = r.przesun("granica_okresu", "Koniec poprzedniego okresu plus rok", poprzedni, rok, (podstawa,))
    if not r.porownaj_dni(
        "okres_nie_dluzszy",
        "Okres nie jest dłuższy niż rok",
        koniec,
        Relacja.NIE_WIEKSZE,
        granica,
        (podstawa,),
    ):
        raise Odmowa(
            KOD_OKRES_DLUZSZY,
            "Okres rozliczeniowy nie może być dłuższy niż rok.",
            "Wpisz przychód na koniec pierwszego roku i osobno za resztę.",
            pole="koniec_okresu_rozliczeniowego",
            przepisy=(podstawa,),
        )


def _wplata_z_kasy(r: Rachunek, d: DanePrzychodu) -> Obliczenie:
    zaplata = _wymagana(d.data_zaplaty, "data_zaplaty", PIT_14_1J)
    wybrano = d.wybrano_date_wplaty
    if wybrano is None:
        # Bez wyboru nie wolno zgadywać, czy wpłata jest przychodem, bo od tego zależy rok wykazania.
        raise Odmowa(
            KOD_BRAK_WYBORU,
            "Podaj, czy wpłaty z kasy są przychodem w dniu wpłaty.",
            "Uzupełnij wybór na ten rok.",
            pole="wybrano_date_wplaty",
            przepisy=(PIT_14_1J,),
        )
    r.ustal(
        "wykazac_w_zeznaniu",
        "Wybór wykazuje się w zeznaniu",
        wybrano,
        "Podatnik informuje o wyborze w zeznaniu za rok, w którym go stosował.",
        (PIT_14_1J,),
    )
    if not wybrano:
        return _wynik(
            r,
            zaplata,
            False,
            "Bez wyboru wpłata z kasy jest wpłatą na poczet, więc nie jest przychodem.",
            (PIT_14_3_1,),
        )
    # Ust. 3 pkt 1 nie dotyczy wpłat z ust. 1j, bo ten wybór właśnie przesuwa przychód na dzień wpłaty.
    return _wynik(
        r,
        zaplata,
        True,
        "Wpłata z kasy jest przychodem w dniu wpłaty, bo podatnik tak wybrał.",
        (PIT_14_1J, PIT_14_3A),
    )


def _wynik(r: Rachunek, data: date, jest: bool, opis: str, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    r.ustal("jest_przychodem", "Kwota jest przychodem", jest, opis, przepisy)
    r.ustal("data_przychodu", "Dzień powstania przychodu", data, opis, przepisy)
    return r.wynik()


def _data_wykonania_1c(d: DanePrzychodu) -> date:
    wykonanie = _wymagana(d.data_wykonania, "data_wykonania", PIT_14_1C)
    kandydaci = [wykonanie]
    # Zapłata z wcześniejszego okresu to wpłata na poczet usług z następnych okresów, więc się jej nie bierze.
    if d.data_zaplaty is not None and not _wczesniej(d.data_zaplaty, wykonanie, d.okres_kwartalny):
        kandydaci.append(d.data_zaplaty)
    # Faktura zaliczkowa z wcześniejszego okresu dokumentuje tę samą wpłatę, więc też się jej nie bierze.
    if d.data_faktury is not None and not (
        d.faktura_zaliczkowa and _wczesniej(d.data_faktury, wykonanie, d.okres_kwartalny)
    ):
        kandydaci.append(d.data_faktury)
    return min(kandydaci)


def _wczesniej(dzien: date, niz: date, kwartalny: bool) -> bool:
    return _okres(dzien, kwartalny) < _okres(niz, kwartalny)


def _okres(dzien: date, kwartalny: bool) -> tuple[int, int]:
    # Ustawa nie definiuje okresu sprawozdawczego. Przyjmuje się miesiąc, a przy zaliczkach kwartalnych kwartał.
    if kwartalny:
        return dzien.year, (dzien.month - 1) // 3
    return dzien.year, dzien.month


def _wymagana(dzien: date | None, pole: str, podstawa: Podstawa) -> date:
    # Brak daty nie może stać się dniem domyślnym, bo przychód przypadłby na złą datę bez ostrzeżenia.
    if dzien is None:
        raise Odmowa(
            KOD_BRAK_DATY,
            "Podaj datę potrzebną do ustalenia przychodu.",
            "Uzupełnij datę na dokumencie.",
            pole=pole,
            przepisy=(podstawa,),
        )
    return dzien


# Spółka z o.o. płaci CIT. Ryczałt wchodzi przez art. 6 ust. 1 ustawy o ryczałcie, więc zestaw obejmuje go także.
DATA_PRZYCHODU = Wybor[DanePrzychodu](
    klucz="pit.data_przychodu",
    od=OD,
    wiersze=(
        Wiersz(
            Gdy(
                ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE),
                opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY, Opodatkowanie.U_WSPOLNIKOW),
            ),
            data_przychodu,
            Okno(OD, None),
        ),
        Wiersz(
            Gdy(
                ksiega=(Ksiega.EWIDENCJA_RYCZALTU,),
                opodatkowanie=(Opodatkowanie.RYCZALT, Opodatkowanie.U_WSPOLNIKOW),
            ),
            data_przychodu,
            Okno(OD, None),
        ),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DanePrzychodu], ...] = (DATA_PRZYCHODU,)
