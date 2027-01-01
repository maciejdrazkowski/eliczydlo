"""Adaptery PCC po obu stronach, zakres przebiegu i kontrola negatywna.

Bazy powstają w katalogu tymczasowym, bo pod pytest bezpiecznik odmawia bazy poza nim.
"""

import json
from pathlib import Path

import pytest

from porownanie import pcc_przyklady, rozstrzygniecia
from porownanie.adaptery import pcc_stary
from porownanie.adaptery.bledy import POLA_STAREGO_PROGRAMU, BrakFunkcji
from przyklady.format import wczytaj_modul


def test_stary_zna_tylko_pola_starego_programu() -> None:
    pary = (("rodzaj", "POZYCZKA_ZACIAGNIETA"), ("wartosc", "10000.00"), ("akt_notarialny", "false"))
    assert pcc_stary._dane(pary) == {"rodzaj": "POZYCZKA_ZACIAGNIETA", "wartosc": "10000.00"}
    assert POLA_STAREGO_PROGRAMU >= {"rodzaj", "wartosc", "pozyczkodawca", "forma_umowy", "oplaty"}


def test_stary_zdublowany_klucz_to_blad() -> None:
    with pytest.raises(ValueError, match="dwa razy"):
        pcc_stary._dane((("rodzaj", "ZAKUP_OD_OSOBY_PRYWATNEJ"), ("rodzaj", "ZAKUP_OD_OSOBY_PRYWATNEJ")))


def test_stary_nieznany_rodzaj_to_brak_funkcji() -> None:
    with pytest.raises(BrakFunkcji):
        pcc_stary._rodzaj_stary("ZMIANA_UMOWY_SPOLKI")


def test_stary_umowa_notarialna_to_brak_funkcji() -> None:
    with pytest.raises(BrakFunkcji):
        pcc_stary._podatek_umowy_sprawdz({"rodzaj": "UMOWA_SPOLKI", "forma_umowy": "AKT_NOTARIALNY"})


def test_zakres_zawiera_przyklady_z_rodzajem_czynnosci() -> None:
    sprawy, poza = pcc_przyklady.zakres(wczytaj_modul("pcc"))
    assert sprawy
    assert all(s.przyklad.dane["rodzaj"] in pcc_przyklady.RODZAJE_ZAKRESU for s in sprawy)
    # Przykłady bez rodzaju (zakup od firmy, zbiorcza) nie mają zapisu, więc są wypisane poza przebiegiem.
    assert any("bez rodzaju" in p for p in poza)


def test_brak_terminu_jest_jawna_wartoscia() -> None:
    # "nie ma" zgadza się, gdy przykład tego pola nie wymienia; obecne pole z "nie ma" to różnica.
    assert rozstrzygniecia._pole_zgodne("pcc.termin_zaplaty", "nie ma", {"podatek": "0"})
    assert not rozstrzygniecia._pole_zgodne("pcc.termin_zaplaty", "nie ma", {"pcc.termin_zaplaty": "2026-11-24"})


def test_pominiete_pole_bez_wartosci_nadal_jest_bledem() -> None:
    assert not rozstrzygniecia._pole_zgodne("pcc.termin_zaplaty", "2026-11-24", {"podatek": "0"})


def _para(katalog: Path, wartosc_nowej: str) -> None:
    """Jedna odpowiedź po każdej stronie: zakup 3000 zł, podatek 0 zł i brak terminu."""
    obserwacje = [
        {"pole": "podatek", "rodzaj": "KWOTA", "wartosc": "0.00"},
        {"pole": "pcc.termin_zaplaty", "rodzaj": "TEKST", "wartosc": "nie ma"},
    ]
    pola = ["podatek", "pcc.termin_zaplaty"]
    odpowiedz = [{"przypadek": "przyklad:pcc/zakup_ruchomosci/001", "pola": pola, "obserwacje": obserwacje}]
    katalog.mkdir(parents=True, exist_ok=True)
    (katalog / "stary.json").write_text(json.dumps(odpowiedz), encoding="utf-8")
    nowa = json.loads(json.dumps(odpowiedz))
    nowa[0]["obserwacje"][0]["wartosc"] = wartosc_nowej
    (katalog / "nowy.json").write_text(json.dumps(nowa), encoding="utf-8")


def test_zgodne_strony_daja_kod_0(tmp_path: Path) -> None:
    _para(tmp_path, "0.00")
    assert pcc_przyklady._porownaj(tmp_path) == 0


def test_kontrola_negatywna_zmieniona_kwota_daje_kod_1(tmp_path: Path) -> None:
    """Zmieniona odpowiedź nowej strony bez rozstrzygnięcia musi dać kod 1."""
    _para(tmp_path, "1")
    assert pcc_przyklady._porownaj(tmp_path) == 1
