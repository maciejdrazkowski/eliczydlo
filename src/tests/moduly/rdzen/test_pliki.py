"""Testy N14-1-6: ścieżki po przeniesieniu, zamiana korzenia, brakujące pliki i ponowienie zapisu oczekujących.

Wartości oczekiwane są przepisane z opisu i nie są liczone funkcją testowaną. Pliki powstają tylko w katalogu
tymczasowym. Ścieżki, których nie ma na tym komputerze, sprawdza się funkcjami czystymi, bez zapisu na dysk.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_pliki
from eliczydlo.moduly.rdzen.dane_pliki import PokazPliki, PonowPliki, ZamianaKorzenia
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

DATA_ZAPISU = "2026-12-31T14:15:00.000Z"


def _wpis(z: str, na: str) -> str:
    return f'[[sciezki.zamiana]]\nz = "{z}"\nna = "{na}"\n\n'


def _config(tmp_path: Path, tresc: str = "") -> Path:
    config = tmp_path / "config.toml"
    config.write_text(tresc, encoding="utf-8")
    return config


def _kontekst(tmp_path: Path, config: Path | None = None) -> Kontekst:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    katalog = tmp_path / "dane" / "pliki"
    katalog.mkdir(parents=True)
    return dataclasses.replace(
        kontekst_testowy(conn),
        config=_config(tmp_path) if config is None else config,
        katalog_plikow=katalog,
    )


def _plik(k: Kontekst, n: int, nazwa: str, sciezka: str | None) -> int:
    # Klucz ma 32 znaki szesnastkowe, a skrót musi być unikalny, bo tabela `plik` tego pilnuje.
    kursor = k.conn.execute(
        "INSERT INTO plik (klucz, nazwa, typ_mime, sciezka, sha256, rozmiar, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (f"{n:032x}", nazwa, "application/pdf", sciezka, f"skrot-{n}", 3, DATA_ZAPISU),
    )
    k.conn.commit()
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _oczekujacy(k: Kontekst, sciezka: str, tresc: bytes) -> None:
    # Wiersz czekania wskazuje wpis dziennika, tak jak po nieudanym zapisie na dysk.
    with transakcja(k.conn):
        dziennik.zapisz(k, "rdzen.test_zapisu_pliku", "plik", 0, None, None)
    wpis: int = k.conn.execute("SELECT MAX(id) FROM dziennik_zdarzen").fetchone()[0]
    k.conn.execute(
        "INSERT INTO plik_oczekujacy (dziennik_id, sciezka, bajty, utworzono) VALUES (?, ?, ?, ?)",
        (wpis, sciezka, tresc, DATA_ZAPISU),
    )
    k.conn.commit()


def _wierszy_oczekujacych(k: Kontekst) -> int:
    liczba: int = k.conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone()[0]
    return liczba


def _wpisow_ponowienia(k: Kontekst) -> int:
    liczba: int = k.conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", ("rdzen.pliki_ponow",)
    ).fetchone()[0]
    return liczba


@pytest.fixture
def k(tmp_path: Path) -> Kontekst:
    return _kontekst(tmp_path)


def test_s1_sciezka_z_ukosnikami_wstecznymi_idzie_do_zamiany(tmp_path: Path) -> None:
    zamiany = usluga_pliki.zamiany_korzeni(_config(tmp_path, _wpis("C:/Firma/20_BIEZACE", "/srv/b")))

    assert usluga_pliki.sciezka_na_dysku(r"C:\Firma\20_BIEZACE\a\f.pdf", zamiany) == Path("/srv/b/a/f.pdf")


def test_s2_litera_dysku_bez_wielkosci_liter_i_korzen_z_wielkoscia_liter(tmp_path: Path) -> None:
    zamiany = usluga_pliki.zamiany_korzeni(_config(tmp_path, _wpis("C:/Firma/20_BIEZACE", "/srv/b")))

    assert usluga_pliki.sciezka_na_dysku("c:/firma/20_biezace/f.pdf", zamiany) == Path("/srv/b/f.pdf")


def test_s3_korzen_pasuje_calym_segmentem(tmp_path: Path) -> None:
    zamiany = usluga_pliki.zamiany_korzeni(_config(tmp_path, _wpis("C:/Firma/20_BIEZACE", "/srv/b")))

    wynik = usluga_pliki.sciezka_na_dysku("C:/Firma/20_BIEZACE2/f.pdf", zamiany)

    assert wynik == Path("C:/Firma/20_BIEZACE2/f.pdf")
    assert not wynik.is_absolute()


def test_s4_dluzszy_korzen_wygrywa(tmp_path: Path) -> None:
    config = _config(tmp_path, _wpis("C:/Firma", "/srv/g") + _wpis("C:/Firma/20_BIEZACE", "/srv/b"))
    zamiany = usluga_pliki.zamiany_korzeni(config)

    assert usluga_pliki.sciezka_na_dysku(r"C:\Firma\20_BIEZACE\a\f.pdf", zamiany) == Path("/srv/b/a/f.pdf")


def test_s5_korzen_z_wielkoscia_liter_nie_pasuje_do_innej_wielkosci(tmp_path: Path) -> None:
    zamiany = usluga_pliki.zamiany_korzeni(_config(tmp_path, _wpis("/Dane", "/srv/d")))

    assert usluga_pliki.sciezka_na_dysku("/dane/f.pdf", zamiany) == Path("/dane/f.pdf")


def test_s6_przejscie_w_gore_za_korzen_to_odmowa(tmp_path: Path) -> None:
    zamiany = usluga_pliki.zamiany_korzeni(_config(tmp_path, _wpis("C:/Firma/20_BIEZACE", "/srv/b")))

    with pytest.raises(Odmowa) as blad:
        usluga_pliki.sciezka_na_dysku("C:/Firma/20_BIEZACE/../x", zamiany)

    assert blad.value.kod == "rdzen.sciezka_poza_korzeniem"


def test_s7_wpis_bez_na_to_zamiana_niepoprawna(tmp_path: Path) -> None:
    config = _config(tmp_path, '[[sciezki.zamiana]]\nz = "C:/Firma/20_BIEZACE"\n\n')

    with pytest.raises(Odmowa) as blad:
        usluga_pliki.zamiany_korzeni(config)

    assert blad.value.kod == "rdzen.zamiana_niepoprawna"


def test_s7_na_wzgledne_to_zamiana_niepoprawna(tmp_path: Path) -> None:
    config = _config(tmp_path, _wpis("C:/Firma/20_BIEZACE", "srv/b"))

    with pytest.raises(Odmowa) as blad:
        usluga_pliki.zamiany_korzeni(config)

    assert blad.value.kod == "rdzen.zamiana_niepoprawna"


def test_s8_stan_liczy_istniejacy_brakujacy_i_plik_bez_sciezki(k: Kontekst) -> None:
    zyje = k.katalog_plikow / "zyje.pdf"
    zyje.write_bytes(b"%PDF")
    brak = k.katalog_plikow / "brak.pdf"
    _plik(k, 1, "Jest.pdf", str(zyje))
    brak_id = _plik(k, 2, "Brak.pdf", str(brak))
    _plik(k, 3, "Bez.pdf", None)

    stan = usluga_pliki.stan_plikow(k, PokazPliki())

    assert stan.istnieje == 1
    assert stan.bez_sciezki == 1
    assert [(wiersz.id, wiersz.nazwa, wiersz.sciezka) for wiersz in stan.wiersze] == [
        (brak_id, "Brak.pdf", str(brak))
    ]
    assert "[[sciezki.zamiana]]" in stan.uwagi[0]


def test_s9_oczekujacy_plik_zapisany_i_wiersz_znika(k: Kontekst) -> None:
    sciezka = k.katalog_plikow / "nowy.pdf"
    _plik(k, 1, "Faktura.pdf", str(sciezka))
    _oczekujacy(k, str(sciezka), b"%PDF-1")

    wynik = usluga_pliki.ponow_pliki(k, PonowPliki())

    assert wynik.zapisane == ("Faktura.pdf",)
    assert wynik.nieudane == ()
    assert sciezka.read_bytes() == b"%PDF-1"
    assert _wierszy_oczekujacych(k) == 0
    assert _wpisow_ponowienia(k) == 1


def test_s10_plik_z_ta_sama_trescia_liczy_sie_jako_zapisany(k: Kontekst) -> None:
    sciezka = k.katalog_plikow / "jest.pdf"
    sciezka.write_bytes(b"%PDF-1")
    _plik(k, 1, "Faktura.pdf", str(sciezka))
    _oczekujacy(k, str(sciezka), b"%PDF-1")

    wynik = usluga_pliki.ponow_pliki(k, PonowPliki())

    assert wynik.zapisane == ("Faktura.pdf",)
    assert _wierszy_oczekujacych(k) == 0


def test_s11_plik_o_zmienionej_tresci_nie_jest_nadpisany_i_wiersz_zostaje(k: Kontekst) -> None:
    sciezka = k.katalog_plikow / "zmieniony.pdf"
    sciezka.write_bytes(b"stara tresc")
    _plik(k, 1, "Faktura.pdf", str(sciezka))
    _oczekujacy(k, str(sciezka), b"nowa tresc")

    wynik = usluga_pliki.ponow_pliki(k, PonowPliki())

    assert wynik.zapisane == ()
    assert len(wynik.nieudane) == 1
    assert wynik.nieudane[0].startswith("Faktura.pdf: ")
    assert sciezka.read_bytes() == b"stara tresc"
    assert _wierszy_oczekujacych(k) == 1


def test_s12_sciezka_bez_zamiany_nie_tworzy_niczego_w_katalogu_procesu(
    k: Kontekst, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    _oczekujacy(k, r"C:\Inna\a\f.pdf", b"x")

    wynik = usluga_pliki.ponow_pliki(k, PonowPliki())

    assert wynik.zapisane == ()
    assert len(wynik.nieudane) == 1
    assert _wierszy_oczekujacych(k) == 1
    assert not (tmp_path / "C:").exists()


def test_s13_wzgledna_sciezka_liczy_sie_od_katalogu_configu() -> None:
    zamiany = usluga_pliki.zamiany_korzeni(Path("/srv/f/config.toml"))

    assert zamiany == (ZamianaKorzenia(z="", na=Path("/srv/f")),)
    assert usluga_pliki.sciezka_na_dysku("dane/pliki/f.pdf", zamiany) == Path("/srv/f/dane/pliki/f.pdf")


def test_s14_wzgledna_sciezka_z_dwiema_kropkami_to_odmowa() -> None:
    zamiany = usluga_pliki.zamiany_korzeni(Path("/srv/f/config.toml"))

    with pytest.raises(Odmowa) as blad:
        usluga_pliki.sciezka_na_dysku("../f.pdf", zamiany)

    assert blad.value.kod == "rdzen.sciezka_poza_korzeniem"


def test_s15_przerwanie_po_zapisie_plikow_ponowienie_konczy_sie_sukcesem(k: Kontekst) -> None:
    # Pliki są już na dysku, a wiersze jeszcze czekają, jak po przerwaniu przed transakcją.
    pierwszy = k.katalog_plikow / "a.pdf"
    drugi = k.katalog_plikow / "b.pdf"
    pierwszy.write_bytes(b"A")
    drugi.write_bytes(b"B")
    _plik(k, 1, "A.pdf", str(pierwszy))
    _oczekujacy(k, str(pierwszy), b"A")
    _plik(k, 2, "B.pdf", str(drugi))
    _oczekujacy(k, str(drugi), b"B")
    assert _wierszy_oczekujacych(k) == 2

    wynik = usluga_pliki.ponow_pliki(k, PonowPliki())

    assert wynik.zapisane == ("A.pdf", "B.pdf")
    assert _wierszy_oczekujacych(k) == 0


def test_s16_wynik_zamiany_poza_katalogiem_plikow_nie_zapisuje_pliku(tmp_path: Path) -> None:
    poza = tmp_path / "poza"
    k = _kontekst(tmp_path, _config(tmp_path, _wpis("C:/Firma/20_BIEZACE", str(poza))))
    _oczekujacy(k, "C:/Firma/20_BIEZACE/f.pdf", b"x")

    wynik = usluga_pliki.ponow_pliki(k, PonowPliki())

    assert wynik.zapisane == ()
    assert len(wynik.nieudane) == 1
    assert "wychodzi poza katalog danych" in wynik.nieudane[0]
    assert not (poza / "f.pdf").exists()
    assert _wierszy_oczekujacych(k) == 1


def test_s16_sciezka_pliku_poza_katalogiem_to_odmowa(tmp_path: Path) -> None:
    poza = tmp_path / "poza"
    poza.mkdir()
    (poza / "f.pdf").write_bytes(b"%PDF")
    k = _kontekst(tmp_path, _config(tmp_path, _wpis("C:/Firma/20_BIEZACE", str(poza))))
    plik_id = _plik(k, 1, "F.pdf", "C:/Firma/20_BIEZACE/f.pdf")

    with pytest.raises(Odmowa) as blad:
        usluga_pliki.sciezka_pliku(k, plik_id)

    assert blad.value.kod == "rdzen.sciezka_poza_korzeniem"


def test_sciezka_pliku_po_zamianie_wskazuje_plik_w_katalogu_firmy(tmp_path: Path) -> None:
    k = _kontekst(tmp_path, _config(tmp_path, _wpis("C:/Firma/20_BIEZACE", str(tmp_path / "dane" / "pliki"))))
    (k.katalog_plikow / "f.pdf").write_bytes(b"%PDF")
    plik_id = _plik(k, 1, "F.pdf", "C:/Firma/20_BIEZACE/f.pdf")

    assert usluga_pliki.sciezka_pliku(k, plik_id) == k.katalog_plikow / "f.pdf"


def test_brakujacy_plik_bez_sciezki_to_odmowa_z_nazwa(k: Kontekst) -> None:
    plik_id = _plik(k, 1, "Faktura.pdf", None)

    with pytest.raises(Odmowa) as blad:
        usluga_pliki.sciezka_pliku(k, plik_id)

    assert blad.value.kod == "rdzen.plik_brak_na_dysku"
    assert blad.value.komunikat == "Pliku Faktura.pdf nie ma na dysku."


def test_usuniety_z_dysku_plik_to_odmowa_z_nazwa(k: Kontekst) -> None:
    plik_id = _plik(k, 1, "Faktura.pdf", str(k.katalog_plikow / "usuniety.pdf"))

    with pytest.raises(Odmowa) as blad:
        usluga_pliki.sciezka_pliku(k, plik_id)

    assert blad.value.kod == "rdzen.plik_brak_na_dysku"
    assert blad.value.komunikat == "Pliku Faktura.pdf nie ma na dysku."
