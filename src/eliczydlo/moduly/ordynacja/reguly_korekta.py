"""Reguła prawa do korekty przy postępowaniach z art. 81b: każde postępowanie z osobna, a pierwsze „nie” rozstrzyga całość."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.ordynacja.dane_korekta import DaneKorekty81b, PrzyczynaKorekty
from eliczydlo.moduly.ordynacja.dane_postepowania import Postepowanie, RodzajPostepowania
from eliczydlo.moduly.ordynacja.podstawy import OP_81B_1_1, OP_81B_1_2A, OP_81B_1_2B, OP_81B_1A, OP_81B_1F
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.korekta_zawieszona",
    "ordynacja.korekta_po_decyzji",
    "ordynacja.korekta_119g_bez_doreczenia",
    "ordynacja.korekta_119g_po_terminie",
    "ordynacja.brak_wyniku_postepowania",
)


def odmowa_przyczyny(przyczyna: PrzyczynaKorekty) -> Odmowa:
    """Odmowa przed zapisem korekty, gdy reguła powiedziała „nie”."""
    match przyczyna:
        case PrzyczynaKorekty.TRWA:
            return Odmowa(
                "ordynacja.korekta_zawieszona",
                "Trwa kontrola podatkowa albo postępowanie, więc korekta nie miałaby skutku.",
                "Złóż korektę po zakończeniu sprawy.",
                pole="okres",
                przepisy=(OP_81B_1_1,),
            )
        case PrzyczynaKorekty.DECYZJA:
            return Odmowa(
                "ordynacja.korekta_po_decyzji",
                "Decyzja określiła już podatek za ten okres.",
                "Sprawdź możliwość odwołania od decyzji.",
                pole="okres",
                przepisy=(OP_81B_1_2B,),
            )
        case PrzyczynaKorekty.PO_TERMINIE_119G:
            return Odmowa(
                "ordynacja.korekta_119g_po_terminie",
                "Termin na korektę w tym postępowaniu minął albo korektę już złożono.",
                "Skonsultuj sprawę z doradcą.",
                pole="dzien",
                przepisy=(OP_81B_1A,),
            )
        case PrzyczynaKorekty.BRAK:
            raise ValueError("Brak przyczyny nie jest odmową korekty.")
        case _:
            assert_never(przyczyna)


def _trwa(r: Rachunek, p: Postepowanie, dzien: date) -> bool:
    if p.zakonczono is None:
        return True
    return r.porownaj_dni(
        f"trwa.{p.id}",
        "Postępowanie nie zakończyło się przed tym dniem",
        dzien,
        Relacja.NIE_WIEKSZE,
        p.zakonczono,
        (OP_81B_1_1,),
    )


def _unikanie(r: Rachunek, p: Postepowanie, d: DaneKorekty81b) -> tuple[PrzyczynaKorekty, bool]:
    """Postępowanie o unikanie w toku: jedna korekta w 14 dni od doręczenia zawiadomienia, z uzasadnieniem."""
    if p.doreczono_zawiadomienie is None:
        raise Odmowa(
            "ordynacja.korekta_119g_bez_doreczenia",
            "Brakuje dnia doręczenia zawiadomienia, od którego liczy się 14 dni.",
            "Uzupełnij datę w postępowaniu.",
            pole="doreczono_zawiadomienie",
            przepisy=(OP_81B_1A,),
        )
    doreczono = p.doreczono_zawiadomienie
    if r.porownaj_dni(
        f"przed_doreczeniem.{p.id}",
        "Korekta jest przed doręczeniem zawiadomienia",
        d.dzien,
        Relacja.MNIEJSZE,
        doreczono,
        (OP_81B_1A,),
    ):
        return PrzyczynaKorekty.TRWA, False
    termin = r.termin("ordynacja.korekta_119g_termin_dni", doreczono, jako=f"termin_119g.{p.id}", wersja_na=r.dzien)
    # Jedna korekta z § 1a wyczerpuje prawo, więc kolejna po doręczeniu zawiadomienia jest po terminie.
    korekta_byla = any(dzien >= doreczono for dzien in d.korekty_zlozone)
    r.ustal(
        f"korekta_byla.{p.id}",
        "Korekta po doręczeniu zawiadomienia już była",
        korekta_byla,
        "Tak znaczy, że jedna korekta z § 1a już złożono.",
        (OP_81B_1A,),
    )
    po_terminie = r.porownaj_dni(
        f"po_terminie.{p.id}",
        "Korekta jest po terminie 14 dni",
        d.dzien,
        Relacja.WIEKSZE,
        termin.dzien,
        (OP_81B_1A,),
    )
    if korekta_byla or po_terminie:
        return PrzyczynaKorekty.PO_TERMINIE_119G, False
    return PrzyczynaKorekty.BRAK, True


def _po_zakonczeniu(r: Rachunek, p: Postepowanie) -> tuple[PrzyczynaKorekty, bool]:
    """Zakończone postępowanie albo unikanie: decyzja określająca podatek zamyka korektę.

    Decyzja obejmuje cały okres, więc część nieobjęta decyzją nie jest tu rozpoznawana osobno.
    """
    if p.decyzja is None:
        raise Odmowa(
            "ordynacja.brak_wyniku_postepowania",
            "Nie wiadomo, czy postępowanie zakończyła decyzja określająca podatek.",
            "Uzupełnij wynik postępowania.",
            pole="decyzja",
            przepisy=(OP_81B_1_2B,),
        )
    if p.decyzja:
        return PrzyczynaKorekty.DECYZJA, False
    return PrzyczynaKorekty.BRAK, False


def _ocena(r: Rachunek, p: Postepowanie, d: DaneKorekty81b) -> tuple[PrzyczynaKorekty, bool]:
    """Przyczyna, dla której korekty nie wolno (BRAK, gdy wolno), i czy wolno tylko z uzasadnieniem."""
    trwa = _trwa(r, p, d.dzien)
    if p.rodzaj is RodzajPostepowania.UNIKANIE and trwa:
        return _unikanie(r, p, d)
    if trwa:
        return PrzyczynaKorekty.TRWA, False
    match p.rodzaj:
        case RodzajPostepowania.KONTROLA:
            # Przy kontroli nie wydaje się decyzji, więc zakończona kontrola nie zamyka korekty, a decyzja nie ma tu znaczenia.
            return PrzyczynaKorekty.BRAK, False
        case RodzajPostepowania.POSTEPOWANIE | RodzajPostepowania.UNIKANIE:
            return _po_zakonczeniu(r, p)
        case _:
            assert_never(p.rodzaj)


def prawo_do_korekty_81b(r: Rachunek, d: DaneKorekty81b) -> Obliczenie:
    przyczyna = PrzyczynaKorekty.BRAK
    uzasadnienie = False
    for n, p in enumerate(d.postepowania):
        # Postępowanie wszczęte po dniu nie zmienia prawa do korekty tego dnia.
        if p.wszczeto > d.dzien:
            continue
        try:
            przyczyna_p, uzasadnienie_p = _ocena(r, p, d)
        except Odmowa as blad:
            # Pole odmowy wskazuje pole tego postępowania w danych wejściowych, np. `postepowania.0.decyzja`.
            raise blad.z_polem(f"postepowania.{n}.{blad.pole}") from blad
        if przyczyna_p is not PrzyczynaKorekty.BRAK:
            przyczyna = przyczyna_p
            break
        uzasadnienie = uzasadnienie or uzasadnienie_p
    wolno = przyczyna is PrzyczynaKorekty.BRAK
    r.ustal(
        "wolno",
        "Korektę wolno złożyć",
        wolno,
        "Nie ma przeszkody z art. 81b." if wolno else "Jest przeszkoda z art. 81b, patrz przyczyna.",
        (OP_81B_1_1, OP_81B_1_2A, OP_81B_1_2B, OP_81B_1A),
    )
    r.ustal(
        "przyczyna",
        "Przyczyna braku prawa do korekty",
        przyczyna.name,
        "Brak przyczyny znaczy, że korekta jest dozwolona.",
        (OP_81B_1_1, OP_81B_1_2B, OP_81B_1A),
    )
    r.ustal(
        "wymaga_uzasadnienia",
        "Korekta wymaga uzasadnienia przyczyn",
        wolno and uzasadnienie,
        "Korekta w postępowaniu o unikanie składa się z uzasadnieniem.",
        (OP_81B_1F,),
    )
    return r.wynik()


PRAWO_DO_KOREKTY = Wybor(
    "ordynacja.prawo_do_korekty",
    date(2024, 12, 17),
    (Wiersz(Gdy(), prawo_do_korekty_81b, Okno(date(2024, 12, 17), None)),),
)
