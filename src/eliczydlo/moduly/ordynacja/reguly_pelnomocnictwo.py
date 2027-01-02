"""Reguły pełnomocnictw: odmowy rodzaju i postaci, skutek od wpływu, koniec przez odwołanie albo wypowiedzenie i wzór z tabeli od 1.10.2026. Bez zapisu i bez SQL."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja.dane_pelnomocnictwo import (
    DanePelnomocnictwa,
    DaneZakonczenia,
    PostacPelnomocnictwa,
    RodzajPelnomocnictwa,
    Zakonczenie,
)
from eliczydlo.moduly.ordynacja.podstawy_pelnomocnictwo import (
    OP_138D_3,
    OP_138I_1,
    OP_138I_2,
    OP_138I_3,
    WZOR_OD_1_10_2026,
    WZOR_OGOLNY,
    WZOR_SZCZEGOLNY,
    WZOR_SZCZEGOLNY_OD_1_10_2026,
)
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.ogolne_tylko_elektronicznie",
    "ordynacja.uprawnienia_ksef",
)

# Skutek i koniec pełnomocnictw obowiązują od nowelizacji z 21.04.2026, a wzór z tabeli od 1.10.2026.
_OD_NOWELI = date(2026, 4, 21)
_KLUCZ_WZOROW = "ordynacja.wzory_pelnomocnictw_2026"
_KLUCZ_TABELI = "ordynacja.wzor_pelnomocnictwa"
_KLUCZ_WYPOWIEDZENIA = "ordynacja.wypowiedzenie_zawodowe"
# Rodzaje z wzorem w tabeli. Dla pozostałych wzór nie istnieje, więc nie ma czego sprawdzać.
_Z_WZOREM = (
    RodzajPelnomocnictwa.OGOLNE,
    RodzajPelnomocnictwa.SZCZEGOLNE,
    RodzajPelnomocnictwa.DO_DORECZEN,
)


def _kod_wzoru(rodzaj: RodzajPelnomocnictwa) -> str:
    return {
        RodzajPelnomocnictwa.OGOLNE: "ogolne",
        RodzajPelnomocnictwa.SZCZEGOLNE: "szczegolne",
        RodzajPelnomocnictwa.DO_DORECZEN: "do_doreczen",
    }[rodzaj]


def _wzor(r: Rachunek, d: DanePelnomocnictwa) -> None:
    # Przed 1.10.2026 wzór z tabeli nie obowiązuje, więc tabeli nie czytamy i zapisujemy, że wzór jest nieznany.
    if r.obowiazuje(_KLUCZ_WZOROW, d.wplynelo):
        r.wiersz_tabeli(_KLUCZ_TABELI, kod=_kod_wzoru(d.rodzaj), dzien=d.wplynelo)
        r.ustal("wzor_nieznany", "Wzór pełnomocnictwa nieznany", False, "Wzór znany z tabeli.", _podstawy_wzoru(d))
    else:
        r.ustal(
            "wzor_nieznany",
            "Wzór pełnomocnictwa nieznany",
            True,
            "Wzór z tabeli obowiązuje od 1.10.2026.",
            _podstawy_wzoru(d),
        )


def _podstawy_wzoru(d: DanePelnomocnictwa) -> tuple[Podstawa, ...]:
    if d.rodzaj is RodzajPelnomocnictwa.OGOLNE:
        return (WZOR_OGOLNY, WZOR_OD_1_10_2026)
    return (WZOR_SZCZEGOLNY, WZOR_SZCZEGOLNY_OD_1_10_2026)


def skutek(r: Rachunek, d: DanePelnomocnictwa) -> Obliczenie:
    if d.rodzaj is RodzajPelnomocnictwa.KSEF:
        raise Odmowa(
            "ordynacja.uprawnienia_ksef",
            "Uprawnienia do faktur nadajesz w KSeF.",
            "Otwórz ekran uprawnień KSeF.",
            pole="rodzaj",
        )
    # Ogólne składa się elektronicznie; papier dopuszcza tylko awaria systemu, art. 138d § 3.
    if (
        d.rodzaj is RodzajPelnomocnictwa.OGOLNE
        and d.postac is not PostacPelnomocnictwa.ELEKTRONICZNA
        and not d.awaria_systemu
    ):
        raise Odmowa(
            "ordynacja.ogolne_tylko_elektronicznie",
            "Pełnomocnictwo ogólne składa się elektronicznie.",
            "Wyślij PPO-1 przez e-Urząd Skarbowy.",
            pole="postac",
            przepisy=(OP_138D_3,),
        )
    if d.rodzaj in _Z_WZOREM:
        _wzor(r, d)
    podstawa = OP_138I_1 if d.rodzaj is RodzajPelnomocnictwa.OGOLNE else OP_138I_2
    r.ustal(
        "skutek_od",
        "Dzień skutku pełnomocnictwa",
        d.wplynelo,
        "Skutek od dnia wpływu, a przy pozostałych od dnia zawiadomienia organu.",
        (podstawa,),
    )
    return r.wynik()


def koniec(r: Rachunek, d: DaneZakonczenia) -> Obliczenie:
    podstawa = OP_138I_1 if d.rodzaj is RodzajPelnomocnictwa.OGOLNE else OP_138I_2
    skutek_do = d.wplynelo
    # Adwokat, radca albo doradca, który wypowiedział, działa jeszcze dwa tygodnie, chyba że mocodawca go zwolnił.
    if d.zakonczenie is Zakonczenie.WYPOWIEDZENIE and d.zawodowy and not d.zwolniony:
        dziala_do = r.termin(_KLUCZ_WYPOWIEDZENIA, d.oswiadczono).dzien
        r.ustal(
            "dziala_do",
            "Koniec dwóch tygodni działania za stronę",
            dziala_do,
            "Dwa tygodnie od dnia wypowiedzenia.",
            (OP_138I_3,),
        )
        skutek_do = max(skutek_do, dziala_do)
    r.ustal(
        "skutek_do",
        "Dzień końca pełnomocnictwa",
        skutek_do,
        "Dzień wpływu zakończenia, a przy wypowiedzeniu adwokata, radcy albo doradcy późniejszy z dwóch tygodni.",
        (podstawa, OP_138I_3) if d.zakonczenie is Zakonczenie.WYPOWIEDZENIE else (podstawa,),
    )
    return r.wynik()


SKUTEK: Wybor[DanePelnomocnictwa] = Wybor(
    "ordynacja.pelnomocnictwo_skutek",
    _OD_NOWELI,
    (Wiersz(Gdy(), skutek, Okno(_OD_NOWELI, None)),),
)

KONIEC: Wybor[DaneZakonczenia] = Wybor(
    "ordynacja.pelnomocnictwo_koniec",
    _OD_NOWELI,
    (Wiersz(Gdy(), koniec, Okno(_OD_NOWELI, None)),),
)

WYBORY_PELNOMOCNICTWA: tuple[Wybor[DanePelnomocnictwa] | Wybor[DaneZakonczenia], ...] = (SKUTEK, KONIEC)
