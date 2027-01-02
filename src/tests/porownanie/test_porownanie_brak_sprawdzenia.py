"""Wpis przykładu bez [sprawdzenie] nie może zniknąć po cichu z zamknięcia: jego błąd nazywa przykład."""

from datetime import date
from decimal import Decimal

from porownanie import rozstrzygniecia
from porownanie.model import Obserwacja, Rodzaj
from porownanie.rozstrzygniecia import Miejsce, Racja, Rozstrzygniecie
from przyklady.format import Oczekiwane, Przyklad, Sprawdzenie

PRZYKLAD = "pcc/zmiana_umowy_spolki_zoo/008"
OPIS = "Wpis przykładu bez sprawdzenia."


def _przyklad(ze_sprawdzeniem: bool) -> Przyklad:
    return Przyklad(
        id=PRZYKLAD,
        opis="Podwyższenie kapitału w formie pisemnej.",
        na_dzien=date(2027, 3, 3),
        cechy={"forma": "SPOLKA_ZOO", "ksiega": "KSIEGI_RACHUNKOWE", "opodatkowanie": "CIT", "vat": "CZYNNY"},
        dane={},
        brak=(),
        dni_wolne=(),
        fakty=(),
        okresy=(),
        podstawy=(),
        pominiete=(),
        rachunek=(),
        oczekiwane=Oczekiwane(kwoty=(("podatek", Decimal("0")),), ustalenia=(), odmowa=None),
        autor=None,
        sprawdzenie=None if not ze_sprawdzeniem else _sprawdzenie(),
        uzgodnienie=None,
    )


def _sprawdzenie() -> Sprawdzenie:
    return Sprawdzenie(
        sesja="B",
        dzien=date(2027, 1, 20),
        skrot="0" * 64,
        podstawy=(),
        rachunek="",
        oczekiwane=Oczekiwane(kwoty=(("podatek", Decimal("0")),), ustalenia=(), odmowa=None),
    )


def _wpis() -> Rozstrzygniecie:
    miejsce = Miejsce(
        przypadek=f"przyklad:{PRZYKLAD}",
        pole="*",
        stary=Obserwacja("*", Rodzaj.BRAK_FUNKCJI, ""),
        nowy=Obserwacja("*", Rodzaj.ODMOWA, "pcc.forma_pisemna_za_malo"),
        rachunek="",
    )
    return Rozstrzygniecie(racja=Racja.NOWY, przyklad=PRZYKLAD, opis=OPIS, miejsca=(miejsce,))


def test_wpis_przykladu_bez_sprawdzenia_daje_blad_z_nazwa_przykladu() -> None:
    braki = rozstrzygniecia.zastosuj(
        (),
        (_wpis(),),
        (_przyklad(ze_sprawdzeniem=False),),
        frozenset(),
    )

    assert braki == (f"{PRZYKLAD}: przykład bez [sprawdzenie]",)


def test_wpis_przykladu_ze_sprawdzeniem_poza_przebiegiem_nie_jest_sprawdzany() -> None:
    braki = rozstrzygniecia.zastosuj(
        (),
        (_wpis(),),
        (_przyklad(ze_sprawdzeniem=True),),
        frozenset(),
    )

    assert braki == ()


def test_wpis_przykladu_ktorego_nie_ma_daje_blad_z_nazwa() -> None:
    braki = rozstrzygniecia.zastosuj((), (_wpis(),), (), frozenset())

    assert braki == (f"{PRZYKLAD}: wpis bez przykładu",)
