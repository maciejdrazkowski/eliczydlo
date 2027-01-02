"""Reguła formy opodatkowania: skala, podatek liniowy albo ryczałt z terminów oświadczeń i utraty liniowego.

Daty terminów są w `przepisy/dane/pit.toml` i `przepisy/dane/ryczalt.toml`. Ta reguła wybiera, który termin obowiązuje.
"""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.pit.dane_forma import DaneFormy, FormaPit, RodzajOswiadczenia, ZrodloDochodu
from eliczydlo.moduly.pit.podstawy import PIT_9A_1, PIT_9A_2, PIT_9A_2A, PIT_9A_3
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_spolka
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Stan prawny, od którego działają jednostki tej reguły; rok 2025 i wcześniej zostaje bez reguły.
OD = date(2026, 1, 1)

KODY_ODMOW: tuple[str, ...] = (
    "pit.dzialy_bez_ryczaltu",
    "pit.forma_przychod_nieznany",
    "pit.forma_rok_bez_reguly",
    "pit.forma_brak_wspolnika",
)


def _klucz_terminu(rodzaj: RodzajOswiadczenia, grudzien: bool) -> str:
    # Pierwszy przychód w grudniu ma własny termin, bo oświadczenie składa się wtedy do końca roku.
    match rodzaj:
        case RodzajOswiadczenia.LINIOWY | RodzajOswiadczenia.REZYGNACJA_Z_LINIOWEGO:
            return "pit.wybor_formy_grudzien" if grudzien else "pit.wybor_formy"
        case RodzajOswiadczenia.RYCZALT | RodzajOswiadczenia.REZYGNACJA_Z_RYCZALTU:
            return "ryczalt.oswiadczenie_grudzien" if grudzien else "ryczalt.oswiadczenie"
        case _:
            assert_never(rodzaj)


def _skutek(forma: FormaPit, rodzaj: RodzajOswiadczenia) -> FormaPit:
    # Rezygnacja cofa tylko ten sposób, z którego się rezygnuje, więc inna bieżąca forma zostaje (art. 9a ust. 2a i 2b PIT).
    match rodzaj:
        case RodzajOswiadczenia.LINIOWY:
            return FormaPit.LINIOWY
        case RodzajOswiadczenia.RYCZALT:
            return FormaPit.RYCZALT
        case RodzajOswiadczenia.REZYGNACJA_Z_LINIOWEGO:
            return FormaPit.SKALA if forma is FormaPit.LINIOWY else forma
        case RodzajOswiadczenia.REZYGNACJA_Z_RYCZALTU:
            return FormaPit.SKALA if forma is FormaPit.RYCZALT else forma
        case _:
            assert_never(rodzaj)


def forma_opodatkowania(r: Rachunek, d: DaneFormy) -> Obliczenie:
    if d.zrodlo is ZrodloDochodu.DZIALY_SPECJALNE and any(
        oswiadczenie.rodzaj is RodzajOswiadczenia.RYCZALT for oswiadczenie in d.oswiadczenia
    ):
        raise Odmowa(
            "pit.dzialy_bez_ryczaltu",
            "Dla działów specjalnych rozliczanych z ksiąg wybór ryczałtu w tej regule nie działa.",
            "Wybierz skalę albo podatek liniowy.",
            pole="oswiadczenia",
            przepisy=(PIT_9A_1,),
        )
    # Bez poprzedniej formy, czyli w pierwszym roku, obowiązuje skala.
    forma = FormaPit.SKALA if d.forma_poprzedniego_roku is None else d.forma_poprzedniego_roku
    przychod = d.pierwszy_przychod
    spoznione = False
    if przychod is not None:
        # Ustalenie `termin` to termin wyboru skali albo liniowego, a terminy oświadczeń liczą się osobno.
        r.termin(_klucz_terminu(RodzajOswiadczenia.LINIOWY, przychod.month == 12), przychod, jako="termin")
    # Oświadczenia działają po kolei według daty złożenia, a spóźnione tylko zostawiają ustalenie.
    rezygnacja_z_liniowego = False
    for indeks, oswiadczenie in enumerate(sorted(d.oswiadczenia, key=lambda o: o.zlozono)):
        if przychod is not None:
            termin = r.termin(
                _klucz_terminu(oswiadczenie.rodzaj, przychod.month == 12),
                przychod,
                jako=f"termin.{indeks}",
            )
            w_terminie = r.porownaj_dni(
                f"w_terminie.{indeks}",
                "Złożono w terminie",
                oswiadczenie.zlozono,
                Relacja.NIE_WIEKSZE,
                termin.dzien,
                termin.podstawy,
            )
            if not w_terminie:
                spoznione = True
                continue
        # Rezygnacja z liniowego złożona w terminie to art. 9a ust. 2a, także gdy nie zmienia formy, więc ślad ją wymienia.
        if oswiadczenie.rodzaj is RodzajOswiadczenia.REZYGNACJA_Z_LINIOWEGO:
            rezygnacja_z_liniowego = True
        forma = _skutek(forma, oswiadczenie.rodzaj)
    # Liniowy traci się przy przychodach od pracodawcy, więc od początku roku liczy się skala.
    utrata = forma is FormaPit.LINIOWY and d.usluga_dla_pracodawcy is not None
    if utrata:
        forma = FormaPit.SKALA
    r.ustal(
        "spoznione",
        "Oświadczenie złożono po terminie",
        spoznione,
        "Oświadczenie po terminie nie zmienia formy.",
        (PIT_9A_2,),
    )
    r.ustal(
        "utrata_liniowego",
        "Utrata podatku liniowego",
        utrata,
        "Przychody od pracodawcy wyłączają liniowy od początku roku." if utrata else "Liniowy nie jest utracony.",
        (PIT_9A_3,),
    )
    podstawy_formy = (PIT_9A_2, PIT_9A_2A) if rezygnacja_z_liniowego else (PIT_9A_2,)
    r.ustal("forma", "Forma opodatkowania w roku", forma.name, "Forma po oświadczeniach.", podstawy_formy)
    return r.wynik()


FORMA_OPODATKOWANIA = Wybor[DaneFormy](
    klucz="pit.forma_opodatkowania",
    od=OD,
    wiersze=(
        Wiersz(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY, Opodatkowanie.RYCZALT)),
            regula=forma_opodatkowania,
            okno=Okno(OD, None),
        ),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneFormy], ...] = (FORMA_OPODATKOWANIA,)
