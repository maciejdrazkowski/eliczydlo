"""Walidacja zapisu danych przed odczytem: kroki FC-2b i FC-2a.

Błąd w pliku to błąd programu, więc każdy przypadek sprawdza wyjątek `ValueError`, a nie `Odmowa`.
"""

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.przepisy.zbior import wczytaj

# Fikcyjna kwota, prawdziwy akt z akty.toml, bo walidacja sprawdza wykaz aktów.
_STAWKA = """
[[fakt]]
klucz = "rdzen.stawka_testowa"
nazwa = "Stawka testowa"
jednostka = "ZL"
czytaj_na = "dzien_zdarzenia"
odnawiane = "nie"

[[fakt.wersja]]
od = 2026-01-01
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/1991/350", jednostka = "art. 1" }
wartosc = "100"
podstawy = [{ eli = "DU/1991/350", jednostka = "art. 1" }]
"""

_PLACA_BEZ_DO = """
[[fakt]]
klucz = "rdzen.minimalne_wynagrodzenie"
nazwa = "Minimalne wynagrodzenie za pracę"
jednostka = "ZL"
czytaj_na = "dzien_zdarzenia"
odnawiane = "rok_kalendarzowy"
gdzie_szukac = "rozporządzenie Rady Ministrów o minimalnym wynagrodzeniu na dany rok"

[[fakt.wersja]]
od = 2027-01-01
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/2026/1213", jednostka = "§ 1" }
koniec = "nastepna_wartosc"
wartosc = "4950"
podstawy = [{ eli = "DU/2026/1213", jednostka = "§ 1" }]
"""

# Najniższa emerytura przy `rok_od_marca`: wersja od 1 marca do końca lutego.
_EMERYTURA = """
[[fakt]]
klucz = "zus.najnizsza_emerytura"
nazwa = "Najniższa emerytura"
jednostka = "ZL"
czytaj_na = "dzien_zdarzenia"
odnawiane = "rok_od_marca"
gdzie_szukac = "ustawa o emeryturach i rentach z FUS"

[[fakt.wersja]]
od = 2026-03-01
do = 2027-02-28
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/1998/887", jednostka = "art. 87(1) § 1 pkt 1" }
koniec = "nastepna_wartosc"
wartosc = "1978.49"
podstawy = [{ eli = "DU/1998/887", jednostka = "art. 87(1) § 1 pkt 1" }]
"""


def _zapisz(katalog: Path, nazwa: str, tresc: str) -> None:
    (katalog / nazwa).write_text(tresc, encoding="utf-8")


def test_placa_minimalna_bez_do_nie_wczytuje_sie(tmp_path: Path) -> None:
    _zapisz(tmp_path, "rdzen.toml", _PLACA_BEZ_DO)
    with pytest.raises(ValueError):
        wczytaj(tmp_path).wartosc("rdzen.minimalne_wynagrodzenie", date(2027, 6, 1))


def test_wartosc_0_19_bez_cudzyslowu_nie_wczytuje_sie(tmp_path: Path) -> None:
    _zapisz(tmp_path, "rdzen.toml", _STAWKA.replace('wartosc = "100"', "wartosc = 0.19"))
    with pytest.raises(ValueError):
        wczytaj(tmp_path).klucze()


def test_poprawny_fakt_wczytuje_sie(tmp_path: Path) -> None:
    _zapisz(tmp_path, "rdzen.toml", _STAWKA)
    wartosc = wczytaj(tmp_path).wartosc("rdzen.stawka_testowa", date(2026, 6, 1))
    assert str(wartosc.wartosc) == "100"


def test_nieznane_pole_nie_wczytuje_sie(tmp_path: Path) -> None:
    _zapisz(tmp_path, "rdzen.toml", _STAWKA.replace('nazwa = "Stawka testowa"', 'kolor = "x"'))
    with pytest.raises(ValueError, match="nieznane pole kolor"):
        wczytaj(tmp_path).klucze()


def test_zachodzace_okna_nie_wczytuja_sie(tmp_path: Path) -> None:
    dwa_okna = _STAWKA + """
[[fakt.wersja]]
od = 2026-06-01
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/1991/350", jednostka = "art. 1" }
wartosc = "200"
podstawy = [{ eli = "DU/1991/350", jednostka = "art. 1" }]
"""
    _zapisz(tmp_path, "rdzen.toml", dwa_okna)
    with pytest.raises(ValueError, match="zachodzą"):
        wczytaj(tmp_path).klucze()


def test_zly_zapis_jednostki_nie_wczytuje_sie(tmp_path: Path) -> None:
    _zapisz(tmp_path, "rdzen.toml", _STAWKA.replace('"art. 1" }]', '"art 1" }]'))
    with pytest.raises(ValueError, match="gramatyki"):
        wczytaj(tmp_path).klucze()


def test_akt_spoza_akty_toml_nie_wczytuje_sie(tmp_path: Path) -> None:
    _zapisz(tmp_path, "rdzen.toml", _STAWKA.replace("DU/1991/350", "DU/2099/1"))
    with pytest.raises(ValueError, match="akty.toml"):
        wczytaj(tmp_path).klucze()


def test_tekst_jednolity_zamiast_aktu_bazowego_nie_wczytuje_sie(tmp_path: Path) -> None:
    # DU/2026/592 to eli_tekstu, a podstawa musi wskazywać akt bazowy.
    _zapisz(tmp_path, "rdzen.toml", _STAWKA.replace("DU/1991/350", "DU/2026/592"))
    with pytest.raises(ValueError, match="akty.toml"):
        wczytaj(tmp_path).klucze()


def test_przedrostek_spoza_listy_nie_wczytuje_sie(tmp_path: Path) -> None:
    _zapisz(tmp_path, "foo.toml", _STAWKA.replace("rdzen.stawka", "foo.stawka"))
    with pytest.raises(ValueError, match="modułu"):
        wczytaj(tmp_path).klucze()


def test_klucz_z_innym_przedrostkiem_niz_plik_nie_wczytuje_sie(tmp_path: Path) -> None:
    _zapisz(tmp_path, "rdzen.toml", _STAWKA.replace("rdzen.stawka", "pit.stawka"))
    with pytest.raises(ValueError, match="nie należy do pliku"):
        wczytaj(tmp_path).klucze()


def test_brak_pola_czytaj_na_nie_wczytuje_sie(tmp_path: Path) -> None:
    _zapisz(tmp_path, "rdzen.toml", _STAWKA.replace('czytaj_na = "dzien_zdarzenia"\n', ""))
    with pytest.raises(ValueError, match="brak pola czytaj_na"):
        wczytaj(tmp_path).klucze()


def test_pliki_z_repozytorium_przechodza_walidacje() -> None:
    assert "rdzen.minimalne_wynagrodzenie" in wczytaj().klucze()


def test_zrodlo_z_trzema_polami_wczytuje_sie(tmp_path: Path) -> None:
    zrodlo = 'zrodlo = { nazwa = "schemat XSD", adres = "https://example.invalid/xsd", odczytano = 2026-12-15 }\n'
    _zapisz(tmp_path, "zus.toml", _EMERYTURA.replace("podstawy =", zrodlo + "podstawy ="))
    assert wczytaj(tmp_path).wartosc("zus.najnizsza_emerytura", date(2026, 6, 1)).wartosc is not None


def test_zrodlo_bez_adres_nie_wczytuje_sie(tmp_path: Path) -> None:
    zrodlo = 'zrodlo = { nazwa = "schemat XSD", odczytano = 2026-12-15 }\n'
    _zapisz(tmp_path, "zus.toml", _EMERYTURA.replace("podstawy =", zrodlo + "podstawy ="))
    with pytest.raises(ValueError, match="adres"):
        wczytaj(tmp_path).klucze()


def test_wersja_z_samym_zrodlo_bez_podstawy_nie_wczytuje_sie(tmp_path: Path) -> None:
    zrodlo = 'zrodlo = { nazwa = "schemat XSD", adres = "x", odczytano = 2026-12-15 }\n'
    bez_podstawy = _EMERYTURA.replace(
        'podstawy = [{ eli = "DU/1998/887", jednostka = "art. 87(1) § 1 pkt 1" }]\n', zrodlo
    )
    _zapisz(tmp_path, "zus.toml", bez_podstawy)
    with pytest.raises(ValueError, match="podstawy"):
        wczytaj(tmp_path).klucze()


def test_najnizsza_emerytura_rok_od_marca_z_do_wczytuje_sie(tmp_path: Path) -> None:
    _zapisz(tmp_path, "zus.toml", _EMERYTURA)
    wartosc = wczytaj(tmp_path).wartosc("zus.najnizsza_emerytura", date(2026, 3, 1))
    assert str(wartosc.wartosc) == "1978.49"


def test_rok_od_marca_bez_do_nie_wczytuje_sie(tmp_path: Path) -> None:
    bez_do = _EMERYTURA.replace("do = 2027-02-28\n", "").replace('koniec = "nastepna_wartosc"\n', "")
    _zapisz(tmp_path, "zus.toml", bez_do)
    with pytest.raises(ValueError, match="wymaga do w każdej wersji"):
        wczytaj(tmp_path).klucze()


def test_rok_od_marca_bez_koniec_nie_wczytuje_sie(tmp_path: Path) -> None:
    _zapisz(tmp_path, "zus.toml", _EMERYTURA.replace('koniec = "nastepna_wartosc"\n', ""))
    with pytest.raises(ValueError, match="koniec"):
        wczytaj(tmp_path).klucze()


def test_rok_od_marca_bez_gdzie_szukac_nie_wczytuje_sie(tmp_path: Path) -> None:
    _zapisz(
        tmp_path,
        "zus.toml",
        _EMERYTURA.replace('gdzie_szukac = "ustawa o emeryturach i rentach z FUS"\n', ""),
    )
    with pytest.raises(ValueError, match="gdzie_szukac"):
        wczytaj(tmp_path).klucze()


def test_czytaj_na_poczatek_roku_obrotowego_wczytuje_sie(tmp_path: Path) -> None:
    fakt = _STAWKA.replace('czytaj_na = "dzien_zdarzenia"', 'czytaj_na = "poczatek_roku_obrotowego"')
    _zapisz(tmp_path, "rdzen.toml", fakt)
    assert wczytaj(tmp_path).klucze() == ("rdzen.stawka_testowa",)


def test_czytaj_na_dzien_bilansowy_wczytuje_sie(tmp_path: Path) -> None:
    fakt = _STAWKA.replace('czytaj_na = "dzien_zdarzenia"', 'czytaj_na = "dzien_bilansowy"')
    _zapisz(tmp_path, "rdzen.toml", fakt)
    assert wczytaj(tmp_path).klucze() == ("rdzen.stawka_testowa",)


def test_nieznana_wartosc_czytaj_na_nie_wczytuje_sie(tmp_path: Path) -> None:
    fakt = _STAWKA.replace('czytaj_na = "dzien_zdarzenia"', 'czytaj_na = "dzien_nieistniejacy"')
    _zapisz(tmp_path, "rdzen.toml", fakt)
    with pytest.raises(ValueError, match="czytaj_na"):
        wczytaj(tmp_path).klucze()
