"""Lista KUP na stronie kartoteki płacowej idzie z usługi: opcja niesie zestaw rodzaj/odpłatność,
w którym usługa ją dopuszcza. Powołanie z wynagrodzeniem dostaje tylko 250 zł (art. 22 ust. 9 pkt 5
i ust. 2 pkt 1 ustawy o PIT, Dz.U. 2026 poz. 592), więc „Podwyższone” nie może mieć tego zestawu."""

from datetime import date

from eliczydlo.web.trasy import kartoteka_placowa as trasa


def _dla() -> dict[str, set[str]]:
    return {kup: set(dla.split()) for kup, _, dla in trasa._opcje_kup_z_uslugi(date(2026, 12, 16))}


def test_powolanie_z_wynagrodzeniem_dostaje_tylko_podstawowe():
    dla = _dla()
    assert "powolanie/tak" in dla["podstawowe"]
    assert "powolanie/tak" not in dla["podwyzszone"]
    assert "powolanie/tak" not in dla["brak"]


def test_nieodplatne_powolanie_dostaje_tylko_brak():
    dla = _dla()
    assert "powolanie/nie" in dla["brak"]
    assert "powolanie/nie" not in dla["podstawowe"]
    assert "powolanie/nie" not in dla["podwyzszone"]


def test_pole_tak_nie_z_formularza_brak_wyboru_to_none():
    # Brak wyboru nie staje się „nie”: usługa odmówi powołania albo dzieła bez odpowiedzi.
    assert trasa._tak_nie_z_formularza("tak") is True
    assert trasa._tak_nie_z_formularza("nie") is False
    assert trasa._tak_nie_z_formularza("") is None
