"""Brak funkcji po stronie starej przy odmowie nowej i stan czekania na moduł cit."""

from porownanie import czekanie
from porownanie.model import Obserwacja, Rodzaj
from porownanie.porownaj import porownaj


def test_odmowa_nowego_wobec_braku_funkcji_starego_daje_roznice_z_brak_funkcji() -> None:
    stary = (Obserwacja("podatek", Rodzaj.BRAK_FUNKCJI, ""), Obserwacja("pcc.termin_zaplaty", Rodzaj.BRAK_FUNKCJI, ""))
    nowy = (Obserwacja("*", Rodzaj.ODMOWA, "pcc.brak_aktu"),)

    roznice = porownaj(("podatek", "pcc.termin_zaplaty"), stary, nowy)

    assert len(roznice) == 1
    assert roznice[0].pole == "*"
    assert roznice[0].stary == Obserwacja("*", Rodzaj.BRAK_FUNKCJI, "")
    assert roznice[0].nowy == Obserwacja("*", Rodzaj.ODMOWA, "pcc.brak_aktu")


def test_brak_funkcji_po_obu_stronach_zgodny_z_odmowa_nowego_nie_jest() -> None:
    stary = (Obserwacja("podatek", Rodzaj.BRAK_FUNKCJI, ""),)
    nowy = (Obserwacja("*", Rodzaj.ODMOWA, "pcc.umowa_spolki_jdg"),)

    assert porownaj(("podatek",), stary, nowy) != ()


def test_f07_czeka_na_cit_dopoki_modul_cit_nie_jest_w_kodzie() -> None:
    if czekanie.modul_dodany("cit"):
        return
    assert czekanie.czeka("firma:F07/pcc/001") is not None


def test_stan_czekania_wygasa_po_dodaniu_modulu_cit() -> None:
    # Gdy moduł cit jest w kodzie, wpis czekania nie może zostać, bo pytanie trzeba porównać.
    assert not (czekanie.modul_dodany("cit") and czekanie.CZEKANIA)
