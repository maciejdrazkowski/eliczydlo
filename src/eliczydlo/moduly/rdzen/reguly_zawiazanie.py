"""Reguły zawiązania spółki z o.o.: braki umowy, forma, terminy zgłoszenia i wkładów, stan spółki."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.rdzen.dane_zawiazanie import (
    DaneTerminowWpisu,
    DaneTerminuZgloszenia,
    DaneZawiazania,
    StanSpolki,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import FormaUmowy
from eliczydlo.moduly.rdzen.podstawy import (
    BRAK_ZOO,
    CIT_1_1,
    KSH_157_1,
    KSH_157_1_1,
    KSH_157_2,
    KSH_158_1_1,
    KSH_161,
    KSH_163_5,
    KSH_167_4,
    KSH_167_4_3,
    KSH_167_5_1,
    KSH_169_1,
    KSH_169_2,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Stan prawny najstarszego przeczytanego tekstu KSH: DU/2000/1037 t.j. 2024 poz. 18, od 5.12.2023.
OD = date(2023, 12, 5)

_TYLKO_ZOO = Gdy(forma=(Forma.SPOLKA_ZOO,))

_BRAK_ZOO = Brak(
    gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
    stan=Stan.NIE_DOTYCZY,
    kod=BRAK_ZOO[0],
    komunikat=BRAK_ZOO[1],
    co_dalej=BRAK_ZOO[2],
    okno=Okno(OD, None),
)

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.zgloszenie_przed_umowa",
    "rdzen.zgloszenie_bez_podpisow",
    "rdzen.wpis_po_rozwiazaniu",
    "rdzen.oswiadczenie_brak_odpowiedzi",
)

_OPIS_DOLACZONO = "Oświadczenie dołączono do zgłoszenia, więc nie ma dla niego osobnego terminu."
_OPIS_NIE_DOLACZONO = "Oświadczenia nie dołączono do zgłoszenia, więc składa się je w 7 dni od wpisu."


def zawiazanie_spolki(r: Rachunek, d: DaneZawiazania) -> Obliczenie:
    kapital = r.dana("kapital", "Kapitał zakładowy", d.kapital, Jednostka.ZL)
    r.dana("udzial", "Wartość udziału", d.udzial, Jednostka.ZL)
    r.ustal(
        "braki_umowy",
        "Brakujące elementy umowy",
        ", ".join(_braki(d)) or "brak",
        "Umowa ma podać firmę, siedzibę, przedmiot, kapitał, udziały i czas trwania, jeśli jest oznaczony.",
        (KSH_157_1,),
    )
    _forma(r, d.forma)
    r.ustal(
        "podatnik_cit_od",
        "Podatnik CIT od",
        d.umowa,
        "Spółka w organizacji jest podatnikiem CIT od zawarcia umowy.",
        (CIT_1_1, KSH_161),
    )
    termin = _termin_zgloszenia(r, d.forma, d.umowa)
    if d.zgloszono is not None:
        _sprawdz_zgloszenie(r, d)
    w_terminie = d.zgloszono is None or r.porownaj_dni(
        "zgloszono_w_terminie",
        "Zgłoszono w terminie",
        d.zgloszono,
        Relacja.NIE_WIEKSZE,
        termin.dzien,
        (KSH_169_1, KSH_169_2),
    )
    rozwiazana = d.odmowa_prawomocna is not None or not w_terminie
    if rozwiazana and d.wpis is not None:
        raise Odmowa(
            "rdzen.wpis_po_rozwiazaniu",
            "Umowa spółki rozwiązała się przed wpisem do KRS.",
            "Sprawdź dzień umowy, zgłoszenia i wpisu.",
            pole="zgloszono",
            przepisy=(KSH_169_1,),
        )
    stan = _stan(rozwiazana, d.wpis is not None)
    r.ustal(
        "stan",
        "Stan spółki",
        stan.name,
        "Spółka jest rozwiązana, wpisana albo w organizacji.",
        (KSH_163_5, KSH_169_1),
    )
    if d.forma is FormaUmowy.S24 and d.wpis is not None:
        _wklady_i_oswiadczenie(r, d, d.wpis)
    return r.wynik(kapital)


def termin_zgloszenia(r: Rachunek, d: DaneTerminuZgloszenia) -> Obliczenie:
    _termin_zgloszenia(r, d.forma, d.umowa)
    return r.wynik()


def terminy_wpisu(r: Rachunek, d: DaneTerminowWpisu) -> Obliczenie:
    match d.forma:
        case FormaUmowy.S24:
            r.termin("rdzen.termin_wkladow_s24", d.wpis, jako="termin_wkladow")
            r.termin("rdzen.termin_oswiadczenia_wkladow", d.wpis, jako="termin_oswiadczenia")
        case FormaUmowy.NOTARIALNA:
            # Terminy wkładów i oświadczenia są tylko przy umowie przy wzorcu (art. 158 § 1(1), art. 167 § 4 KSH),
            # więc przy akcie notarialnym nie ma ich wcale: w wyniku termin_wkladow i termin_oswiadczenia to None.
            r.ustal(
                "wklady_przy_wzorcu",
                "Terminy wkładów dotyczą umowy przy wzorcu",
                False,
                "Przy akcie notarialnym nie ma terminu wniesienia wkładów ani oświadczenia zarządu.",
                (KSH_158_1_1, KSH_167_4),
            )
        case _:
            assert_never(d.forma)
    return r.wynik()


TERMIN_ZGLOSZENIA: Wybor[DaneTerminuZgloszenia] = Wybor(
    klucz="rdzen.zgloszenie_spolki_termin",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=termin_zgloszenia, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)

TERMINY_WPISU: Wybor[DaneTerminowWpisu] = Wybor(
    klucz="rdzen.terminy_wpisu_spolki",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=terminy_wpisu, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)

W_ZOO: Wybor[DaneZawiazania] = Wybor(
    klucz="rdzen.zawiazanie_spolki",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=zawiazanie_spolki, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)


def _termin_zgloszenia(r: Rachunek, forma: FormaUmowy, umowa: date) -> Termin:
    match forma:
        case FormaUmowy.S24:
            return r.termin("rdzen.termin_zgloszenia_spolki_s24", umowa, jako="termin_zgloszenia")
        case FormaUmowy.NOTARIALNA:
            return r.termin("rdzen.termin_zgloszenia_spolki", umowa, jako="termin_zgloszenia")
        case _:
            assert_never(forma)


def _forma(r: Rachunek, forma: FormaUmowy) -> None:
    match forma:
        case FormaUmowy.S24:
            r.ustal(
                "forma",
                "Forma umowy",
                "wzorzec w systemie teleinformatycznym",
                "Umowa zawarta przy wykorzystaniu wzorca w systemie teleinformatycznym.",
                (KSH_157_1_1,),
            )
        case FormaUmowy.NOTARIALNA:
            r.ustal("forma", "Forma umowy", "akt notarialny", "Umowa zawarta w formie aktu notarialnego.", (KSH_157_2,))
        case _:
            assert_never(forma)


def _braki(d: DaneZawiazania) -> list[str]:
    braki = [nazwa for nazwa, tekst in (("firma", d.firma), ("siedziba", d.siedziba), ("przedmiot", d.przedmiot)) if not tekst.strip()]
    # Zero kapitału albo udziału to brak, bo z niego nie da się policzyć wkładu.
    if d.kapital <= 0:
        braki.append("kapitał")
    if d.udzial <= 0:
        braki.append("udziały")
    if d.czas_oznaczony and not (d.czas_trwania or "").strip():
        braki.append("czas trwania")
    return braki


def _sprawdz_zgloszenie(r: Rachunek, d: DaneZawiazania) -> None:
    if d.zgloszono is None:
        raise ValueError("Sprawdzenie zgłoszenia bez dnia zgłoszenia to błąd programu.")
    if not r.porownaj_dni(
        "zgloszono_po_umowie",
        "Zgłoszono nie przed umową",
        d.zgloszono,
        Relacja.NIE_MNIEJSZE,
        d.umowa,
        (KSH_169_1,),
    ):
        raise Odmowa(
            "rdzen.zgloszenie_przed_umowa",
            "Zgłoszenie nie może być wcześniejsze niż umowa.",
            "Popraw datę.",
            pole="zgloszono",
            przepisy=(KSH_169_1,),
        )
    if d.podpisali_wszyscy is not True:
        raise Odmowa(
            "rdzen.zgloszenie_bez_podpisow",
            "Wniosek o wpis podpisują wszyscy członkowie zarządu.",
            "Uzupełnij podpisy albo usuń dzień zgłoszenia.",
            pole="podpisali_wszyscy",
        )


def _stan(rozwiazana: bool, wpisana: bool) -> StanSpolki:
    if rozwiazana:
        return StanSpolki.ROZWIAZANA
    if wpisana:
        return StanSpolki.WPISANA
    return StanSpolki.W_ORGANIZACJI


def _wklady_i_oswiadczenie(r: Rachunek, d: DaneZawiazania, wpis: date) -> None:
    # Od odpowiedzi zależy, czy oświadczenie ma termin, więc bez niej nie da się policzyć.
    if d.oswiadczenie_dolaczono is None:
        raise Odmowa(
            "rdzen.oswiadczenie_brak_odpowiedzi",
            "Nie wiadomo, czy oświadczenie o wkładach dołączono do zgłoszenia.",
            "Zaznacz, czy je dołączono.",
            pole="oswiadczenie_dolaczono",
            przepisy=(KSH_167_4_3, KSH_167_5_1),
        )
    wklady_termin = r.termin("rdzen.termin_wkladow_s24", wpis, jako="termin_wkladow")
    if d.wklady_wniesione is not None:
        r.porownaj_dni(
            "wklady_w_terminie",
            "Wkłady wniesione w terminie",
            d.wklady_wniesione,
            Relacja.NIE_WIEKSZE,
            wklady_termin.dzien,
            (KSH_158_1_1,),
        )
    if d.oswiadczenie_dolaczono:
        r.ustal(
            "oswiadczenie_przy_zgloszeniu",
            "Oświadczenie dołączono do zgłoszenia",
            True,
            _OPIS_DOLACZONO,
            (KSH_167_4_3,),
        )
        return
    r.ustal(
        "oswiadczenie_przy_zgloszeniu",
        "Oświadczenie dołączono do zgłoszenia",
        False,
        _OPIS_NIE_DOLACZONO,
        (KSH_167_5_1,),
    )
    oswiadczenie_termin = r.termin("rdzen.termin_oswiadczenia_wkladow", wpis, jako="termin_oswiadczenia")
    if d.oswiadczenie is not None:
        r.porownaj_dni(
            "oswiadczenie_w_terminie",
            "Oświadczenie złożone w terminie",
            d.oswiadczenie,
            Relacja.NIE_WIEKSZE,
            oswiadczenie_termin.dzien,
            (KSH_167_5_1,),
        )
