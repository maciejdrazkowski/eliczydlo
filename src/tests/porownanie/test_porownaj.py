"""Porównanie obserwacji: każdy punkt przyjęcia FF-1a ma osobny test."""

from porownanie.model import Obserwacja, Rodzaj
from porownanie.porownaj import porownaj


def kwota(pole: str, wartosc: str) -> Obserwacja:
    return Obserwacja(pole, Rodzaj.KWOTA, wartosc)


def test_kwota_600_0_i_600_00_jest_zgodna() -> None:
    assert porownaj(
        ("zaliczka",),
        (kwota("zaliczka", "600.0"),),
        (kwota("zaliczka", "600.00"),),
    ) == ()


def test_kwota_285_00_i_285_01_to_jedna_roznica() -> None:
    roznice = porownaj(
        ("zaliczka",),
        (kwota("zaliczka", "285.00"),),
        (kwota("zaliczka", "285.01"),),
    )
    assert len(roznice) == 1
    assert roznice[0].pole == "zaliczka"
    assert roznice[0].stary == kwota("zaliczka", "285.00")
    assert roznice[0].nowy == kwota("zaliczka", "285.01")


def test_pole_z_listy_tylko_po_jednej_stronie_to_brak_pola() -> None:
    roznice = porownaj(
        ("zaliczka",),
        (kwota("zaliczka", "285.00"),),
        (),
    )
    assert len(roznice) == 1
    assert roznice[0].stary == kwota("zaliczka", "285.00")
    assert roznice[0].nowy == Obserwacja("zaliczka", Rodzaj.BRAK_POLA, "")


def test_pole_z_listy_tylko_po_drugiej_stronie_to_brak_pola() -> None:
    roznice = porownaj(
        ("zaliczka",),
        (),
        (kwota("zaliczka", "285.00"),),
    )
    assert len(roznice) == 1
    assert roznice[0].stary == Obserwacja("zaliczka", Rodzaj.BRAK_POLA, "")
    assert roznice[0].nowy == kwota("zaliczka", "285.00")


def test_dodatkowe_ustalenie_spoza_listy_nie_jest_roznica() -> None:
    stary = (kwota("zaliczka", "285.00"), Obserwacja("zwolnienie", Rodzaj.TEKST, "tak"))
    nowy = (kwota("zaliczka", "285.00"),)
    assert porownaj(("zaliczka",), stary, nowy) == ()


def test_dwie_odmowy_z_roznymi_kodami_sa_zgodne() -> None:
    stary = (Obserwacja("*", Rodzaj.ODMOWA, "firma.brak"),)
    nowy = (Obserwacja("*", Rodzaj.ODMOWA, "firma.wspolnik_nieobslugiwany"),)
    assert porownaj(("zaliczka",), stary, nowy) == ()


def test_odmowa_wobec_dwoch_kwot_to_dokladnie_jedna_roznica_z_gwiazdka() -> None:
    stary = (Obserwacja("*", Rodzaj.ODMOWA, "firma.brak"),)
    nowy = (kwota("zaliczka", "285.00"), kwota("podstawa", "1500.00"))
    roznice = porownaj(("zaliczka", "podstawa"), stary, nowy)
    assert len(roznice) == 1
    assert roznice[0].pole == "*"
    assert roznice[0].stary == Obserwacja("*", Rodzaj.ODMOWA, "firma.brak")
    assert roznice[0].nowy == Obserwacja(
        "*", Rodzaj.WYNIK, "zaliczka=285.00; podstawa=1500.00"
    )


def test_odmowa_po_stronie_nowej_tez_daje_jedna_roznice_z_gwiazdka() -> None:
    stary = (kwota("zaliczka", "285.00"), kwota("podstawa", "1500.00"))
    nowy = (Obserwacja("*", Rodzaj.ODMOWA, "firma.brak"),)
    roznice = porownaj(("zaliczka", "podstawa"), stary, nowy)
    assert len(roznice) == 1
    assert roznice[0].pole == "*"
    assert roznice[0].stary == Obserwacja(
        "*", Rodzaj.WYNIK, "zaliczka=285.00; podstawa=1500.00"
    )
    assert roznice[0].nowy == Obserwacja("*", Rodzaj.ODMOWA, "firma.brak")

