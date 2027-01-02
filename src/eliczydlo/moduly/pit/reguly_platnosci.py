"""Płatność poza rachunkiem, na inny rachunek albo bez podzielonej płatności: kwota wyłączona z kosztów i korekta art. 22p PIT."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.pit.dane_platnosci import DanePlatnosci, Naruszenie, PoPlatnosci
from eliczydlo.moduly.pit.podstawy import (
    PIT_22P_1,
    PIT_22P_2,
    PIT_22P_3,
    PIT_22P_4_1,
    PIT_22P_4_2,
    PIT_22P_4_3,
    PIT_22P_4_4,
    PIT_22P_DAWNE_BRZMIENIE,
    PP_19_1,
    PP_19_2,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_kosztow_ryczalt, brak_nie_osoba
from eliczydlo.silnik.firma import Ksiega, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Art. 22p w obecnym brzmieniu obowiązuje od 6 lutego 2024 r., wcześniejsze płatności nie mają reguły.
OD = date(2024, 2, 6)

KODY_ODMOW: tuple[str, ...] = (
    "pit.platnosc_bledna_kwota",
    "pit.platnosc_brak_statusu_strony",
    "pit.platnosc_brak_adnotacji",
    "pit.platnosc_brak_sposobu",
    "pit.platnosc_brak_wykazu",
    "pit.platnosc_brak_dnia_zdarzenia",
)


def platnosc_poza_rachunkiem(r: Rachunek, d: DanePlatnosci) -> Obliczenie:
    wartosc = r.dana("wartosc_transakcji", "Wartość transakcji brutto", d.wartosc_transakcji, Jednostka.ZL)
    platnosc = r.dana("platnosc", "Płatność w zł", d.platnosc, Jednostka.ZL)
    naruszenie = _naruszenie(r, d, wartosc)
    r.ustal(
        "naruszenie", "Rodzaj naruszenia art. 22p", naruszenie.name,
        "Wynik kolejnych sprawdzeń płatności.", (PIT_22P_1,),
    )
    if naruszenie is Naruszenie.BRAK:
        wylaczona = r.zero("kwota_wylaczona", "Kwota wyłączona z kosztów", "brak naruszenia art. 22p", (PIT_22P_1,))
        zmniejszenie = r.zero(
            "zmniejszenie_kosztow", "Zmniejszenie kosztów", "brak naruszenia art. 22p", (PIT_22P_2,),
        )
        zwiekszenie = r.zero(
            "zwiekszenie_przychodu", "Zwiększenie przychodu", "brak naruszenia art. 22p", (PIT_22P_2,),
        )
        return r.wynik(wylaczona, zmniejszenie, zwiekszenie)

    # Korekta ma miesiąc albo rok, więc dzień ustala się przed liczeniem, także gdy koszt nie jest ujęty.
    _dzien_korekty(r, d)
    udzial = r.iloraz("udzial", "Udział płatności w wartości transakcji", platnosc, wartosc, (PIT_22P_1,))
    koszt = r.dana("koszt_transakcji", "Koszt albo odpisy od środka trwałego", d.koszt_transakcji, Jednostka.ZL)
    # Art. 22p ust. 1 nie zaokrągla części kosztu, więc kwota idzie bez zaokrąglenia.
    wylaczona = r.iloczyn("kwota_wylaczona", "Kwota wyłączona z kosztów", koszt, udzial, przepisy=(PIT_22P_1,))
    if not d.zaliczono_do_kosztow:
        # Koszt nie wszedł do księgi, więc nie ma czego zmniejszać ani doliczać. Kwota wyłączona mówi, czego nie księgować.
        zmniejszenie = r.zero(
            "zmniejszenie_kosztow", "Zmniejszenie kosztów", "koszt nie jest ujęty w księdze", (PIT_22P_2,),
        )
        zwiekszenie = r.zero(
            "zwiekszenie_przychodu", "Zwiększenie przychodu", "koszt nie jest ujęty w księdze", (PIT_22P_2,),
        )
        return r.wynik(wylaczona, zmniejszenie, zwiekszenie)
    koszty = r.dana("koszty_okresu", "Koszty okresu korekty przed tą korektą", d.koszty_okresu, Jednostka.ZL)
    zmniejszenie = r.mniejsza("zmniejszenie_kosztow", "Zmniejszenie kosztów", wylaczona, koszty, przepisy=(PIT_22P_2,))
    zwiekszenie = r.roznica(
        "zwiekszenie_przychodu", "Zwiększenie przychodu", wylaczona, zmniejszenie, przepisy=(PIT_22P_2,),
    )
    return r.wynik(wylaczona, zmniejszenie, zwiekszenie)


def _naruszenie(r: Rachunek, d: DanePlatnosci, wartosc: Kwota) -> Naruszenie:
    if not 0 < d.platnosc <= d.wartosc_transakcji:
        raise Odmowa(
            kod="pit.platnosc_bledna_kwota",
            komunikat="Płatność musi być dodatnia i nie większa niż wartość transakcji.",
            co_dalej="Popraw kwotę.",
            pole="platnosc",
            przepisy=(PIT_22P_1,),
        )
    # Próg dotyczy wartości transakcji, więc poniżej niego status strony i reszta danych nie mają znaczenia.
    prog = r.przepis("pit.platnosc_prog_rachunku")
    if not r.porownaj(
        "przez_rachunek_wymagane", "Transakcja przekracza próg", wartosc, Relacja.WIEKSZE, prog, (PP_19_2,),
    ):
        return Naruszenie.BRAK
    if d.przedsiebiorca is None:
        raise Odmowa(
            kod="pit.platnosc_brak_statusu_strony",
            komunikat="Nie wiadomo, czy druga strona jest przedsiębiorcą.",
            co_dalej="Zaznacz to przy kontrahencie.",
            pole="przedsiebiorca",
            przepisy=(PP_19_1,),
        )
    if not d.przedsiebiorca:
        return Naruszenie.BRAK
    if not d.przez_rachunek:
        return Naruszenie.BEZ_RACHUNKU
    # Od 1 stycznia 2027 r. obowiązuje nowe brzmienie. O wyborze decyduje wcześniejsza z dat faktury i płatności.
    if r.obowiazuje("pit.platnosci_brzmienie_2027", _dzien_prawa(r, d)):
        return Naruszenie.BRAK
    # Przed 1.01.2027 r. podstawa to sam art. 22p ust. 1. Przepis przejściowy z ustawy zmieniającej dotyczy dopiero
    # płatności z 2027 r. za fakturę sprzed tego dnia.
    podstawa = PIT_22P_1 if r.dzien.year < 2027 else PIT_22P_DAWNE_BRZMIENIE
    r.ustal(
        "dawne_brzmienie", "Dawne brzmienie art. 22p przed 1.01.2027 r.", True,
        "Dzień decydujący przypada przed 1 stycznia 2027 r., więc stosuje się dawne brzmienie.",
        (podstawa,),
    )
    if d.data_faktury is None:
        # Bez faktury przelew nie narusza art. 22p, bo pkt 2 i 3 ustawy wymagają faktury.
        return Naruszenie.BRAK
    if d.adnotacja_podzielonej is None:
        raise Odmowa(
            kod="pit.platnosc_brak_adnotacji",
            komunikat="Nie wiadomo, czy faktura ma wyrazy »mechanizm podzielonej płatności«.",
            co_dalej="Sprawdź fakturę i uzupełnij pole.",
            pole="adnotacja_podzielonej",
            przepisy=(PIT_22P_1,),
        )
    if d.adnotacja_podzielonej:
        if d.zaplacono_podzielona is None:
            raise Odmowa(
                kod="pit.platnosc_brak_sposobu",
                komunikat="Nie wiadomo, czy zapłacono w podzielonej płatności.",
                co_dalej="Uzupełnij sposób zapłaty.",
                pole="zaplacono_podzielona",
                przepisy=(PIT_22P_1,),
            )
        if not d.zaplacono_podzielona:
            # Wyjątki z ust. 4 nie wyłączają tego naruszenia, bo dotyczą tylko przelewu na inny rachunek.
            return Naruszenie.BEZ_PODZIELONEJ
    # Wyjątki działają bez pytania o wykaz, więc sprawdza się je przed nim. Każdy ma własne ustalenie,
    # żeby ślad pokazał, który z nich zwolnił płatność, a które były sprawdzone i nie zachodziły.
    wylaczenie_pkt_2 = d.rachunek_banku
    r.ustal(
        "wylaczenie_rachunek_banku", "Rachunek banku albo SKOK", wylaczenie_pkt_2,
        "Bank albo sprzedawca podał, że rachunek jest rachunkiem banku albo SKOK.", (PIT_22P_4_2,),
    )
    wylaczenie_pkt_3 = d.zaplacono_podzielona is True
    r.ustal(
        "wylaczenie_mechanizm_podzielonej", "Zapłata w mechanizmie podzielonej płatności", wylaczenie_pkt_3,
        "Zapłacono w mechanizmie podzielonej płatności.", (PIT_22P_4_3,),
    )
    wylaczenie_pkt_4 = d.rozlicza_nabywca
    r.ustal(
        "wylaczenie_rozlicza_nabywca", "Dostawę rozlicza nabywca", wylaczenie_pkt_4,
        "Faktura dotyczy transakcji rozliczanej przez nabywcę.", (PIT_22P_4_4,),
    )
    if wylaczenie_pkt_2 or wylaczenie_pkt_3 or wylaczenie_pkt_4:
        return Naruszenie.BRAK
    if d.sprzedawca_vat_czynny is None:
        raise _brak_wykazu("sprzedawca_vat_czynny")
    if not d.sprzedawca_vat_czynny:
        return Naruszenie.BRAK
    if d.rachunek_w_wykazie is None:
        raise _brak_wykazu("rachunek_w_wykazie")
    if d.rachunek_w_wykazie:
        return Naruszenie.BRAK
    if d.pierwszy_przelew is None or d.zawiadomienie is None:
        return Naruszenie.INNY_RACHUNEK
    termin = r.termin(
        "rdzen.termin_zawiadomienia_o_rachunku", d.pierwszy_przelew, wersja_na=r.dzien,
    )
    w_terminie = r.porownaj_dni(
        "zawiadomienie_w_terminie", "Zawiadomienie w terminie", d.zawiadomienie, Relacja.NIE_WIEKSZE,
        termin.dzien, (PIT_22P_4_1,),
    )
    return Naruszenie.BRAK if w_terminie else Naruszenie.INNY_RACHUNEK


def _dzien_prawa(r: Rachunek, d: DanePlatnosci) -> date:
    # Decyduje wcześniejsza z dat: płatności (dzień rachunku) i faktury. Faktura sprzed 1.01.2027 r. zostawia dawne brzmienie
    # (art. 3 ust. 2 ustawy zmieniającej), a płatność sprzed tej daty też, bo nowe brzmienie jeszcze nie obowiązywało.
    # Bez faktury liczy się dzień płatności.
    return r.dzien if d.data_faktury is None else min(r.dzien, d.data_faktury)


def _dzien_korekty(r: Rachunek, d: DanePlatnosci) -> date:
    match d.po_platnosci:
        case PoPlatnosci.NIC:
            return r.koniec_miesiaca("dzien_korekty", "Ostatni dzień miesiąca korekty", r.dzien, (PIT_22P_3,))
        case PoPlatnosci.LIKWIDACJA:
            zdarzenie = _dzien_zdarzenia(d)
            return r.koniec_miesiaca("dzien_korekty", "Ostatni dzień miesiąca korekty", zdarzenie, (PIT_22P_3,))
        case PoPlatnosci.ZMIANA_FORMY:
            zdarzenie = _dzien_zdarzenia(d)
            return r.koniec_roku(
                "dzien_korekty", "Ostatni dzień roku przed zmianą formy", date(zdarzenie.year - 1, 1, 1), (PIT_22P_3,),
            )
        case _:
            assert_never(d.po_platnosci)


def _dzien_zdarzenia(d: DanePlatnosci) -> date:
    if d.dzien_zdarzenia is None:
        raise Odmowa(
            kod="pit.platnosc_brak_dnia_zdarzenia",
            komunikat="Brak dnia likwidacji albo zmiany formy.",
            co_dalej="Podaj ten dzień.",
            pole="dzien_zdarzenia",
            przepisy=(PIT_22P_3,),
        )
    return d.dzien_zdarzenia


def _brak_wykazu(pole: str) -> Odmowa:
    return Odmowa(
        kod="pit.platnosc_brak_wykazu",
        komunikat="Brak wyniku sprawdzenia rachunku w wykazie VAT na dzień przelewu.",
        co_dalej="Sprawdź rachunek na ten dzień.",
        pole=pole,
        przepisy=(PIT_22P_1,),
    )


PLATNOSC_POZA_RACHUNKIEM: Wybor[DanePlatnosci] = Wybor[DanePlatnosci](
    klucz="pit.platnosc_poza_rachunkiem",
    od=OD,
    wiersze=(
        Wiersz(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            regula=platnosc_poza_rachunkiem,
            okno=Okno(OD, None),
        ),
        Wiersz(
            gdy=Gdy(ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE), opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
            regula=platnosc_poza_rachunkiem,
            okno=Okno(OD, None),
        ),
        brak_kosztow_ryczalt(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA,),
)

WYBORY: tuple[Wybor[DanePlatnosci], ...] = (PLATNOSC_POZA_RACHUNKIEM,)
