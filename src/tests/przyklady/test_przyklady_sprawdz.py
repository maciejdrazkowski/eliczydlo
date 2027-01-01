"""Porównanie `[sprawdzenie]`, cytatów z tekstem aktu i polecenie `dotkniete`.

Każdy test pracuje na kopii wzorca w katalogu tymczasowym, więc wzorce w repozytorium się nie zmieniają.
"""

from __future__ import annotations

import contextlib
import io
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import patch

from eliczydlo.przepisy import zbior
from eliczydlo.silnik.podstawa import Przepisy
from przyklady.format import (
    KATALOG_MODULOW,
    KATALOG_WZORCOW,
    OdmowaPrzykladu,
    Oczekiwane,
    PodstawaPrzykladu,
    Przyklad,
    plik_przykladu,
    wczytaj,
    wczytaj_opis,
)
from przyklady.kontrola import (
    AKTY_TOML,
    _katalogi_modulu,
    _podzial_modulu,
    _sprawdz_polecenie,
    bledy_cytatow,
    bledy_sprawdzenia,
    czytaj_wykaz_aktow,
    dotkniete,
    niesprawdzone_katalogi,
    sprawdz_przyklady,
)

def _przepisy() -> Przepisy:
    return zbior.wczytaj()


UZGODNIENIE = '\n[uzgodnienie]\nsesja = "0-Main"\npowod = "Różnica dotyczy tylko podstaw."\n'


def _kopia(baza: Path, modul: str, regula: str, nr: str, zmiana: tuple[str, str] | None = None,
           dopisek: str = "") -> Path:
    cel = baza / modul / regula
    cel.mkdir(parents=True)
    zrodlo = KATALOG_WZORCOW / modul / regula
    (cel / "opis.toml").write_bytes((zrodlo / "opis.toml").read_bytes())
    tresc = (zrodlo / f"{nr}.toml").read_bytes().decode("utf-8")
    if zmiana is not None:
        stare, nowe = zmiana
        assert tresc.count(stare) == 1, stare  # warunek testu: zmiana trafia w jedno miejsce
        tresc = tresc.replace(stare, nowe)
    plik = cel / f"{nr}.toml"
    plik.write_bytes((tresc + dopisek).encode("utf-8"))
    return plik


def _przyklad(baza: Path, modul: str, regula: str, nr: str,
              zmiana: tuple[str, str] | None = None, dopisek: str = "") -> Przyklad:
    return wczytaj(_kopia(baza, modul, regula, nr, zmiana, dopisek))


def _bledy(baza: Path, modul: str, regula: str, nr: str,
           zmiana: tuple[str, str] | None = None, dopisek: str = "") -> tuple[str, ...]:
    p = _przyklad(baza, modul, regula, nr, zmiana, dopisek)
    return bledy_sprawdzenia(p, wczytaj_opis(modul, regula, (baza,)))


def test_wzorzec_bez_zmian_zgadza_sie_ze_sprawdzeniem(tmp_path: Path) -> None:
    assert _bledy(tmp_path, "pit", "prog_zaliczki", "001") == ()


def test_sprawdzenie_tej_samej_sesji_co_autor_daje_blad(tmp_path: Path) -> None:
    bledy = _bledy(
        tmp_path, "pit", "prog_zaliczki", "001",
        zmiana=('sesja = "433-P1-SesjaB"', 'sesja = "390-P1-FE1a"'),
    )
    assert any("ta sama sesja" in b for b in bledy), bledy


def test_inny_wynik_sprawdzenia_daje_blad(tmp_path: Path) -> None:
    bledy = _bledy(
        tmp_path, "pit", "prog_zaliczki", "001",
        zmiana=('prog = "30000.00"', 'prog = "30000.01"'),
    )
    assert any(b.startswith("wynik:") for b in bledy), bledy


def test_zmieniony_skrot_daje_blad(tmp_path: Path) -> None:
    bledy = _bledy(
        tmp_path, "pit", "prog_zaliczki", "001",
        zmiana=('skrot = "906b2325559e', 'skrot = "aaaaaaaa559e'),
    )
    assert any(b.startswith("skrot ") for b in bledy), bledy


def test_inne_jednostki_sprawdzenia_bez_uzgodnienia_daja_blad(tmp_path: Path) -> None:
    bledy = _bledy(
        tmp_path, "pit", "prog_zaliczki", "001",
        zmiana=('"DU/1991/350 art. 27 ust. 1"]', '"DU/1991/350 art. 27 ust. 2"]'),
    )
    assert any("[uzgodnienie]" in b for b in bledy), bledy


def test_inne_jednostki_z_uzgodnieniem_nie_daja_bledu(tmp_path: Path) -> None:
    bledy = _bledy(
        tmp_path, "pit", "prog_zaliczki", "001",
        zmiana=('"DU/1991/350 art. 27 ust. 1"]', '"DU/1991/350 art. 27 ust. 2"]'),
        dopisek=UZGODNIENIE,
    )
    assert bledy == ()


def test_uzgodnienie_nie_zamyka_roznicy_wyniku(tmp_path: Path) -> None:
    bledy = _bledy(
        tmp_path, "pit", "prog_zaliczki", "001",
        zmiana=('prog = "30000.00"', 'prog = "30000.01"'),
        dopisek=UZGODNIENIE,
    )
    assert any(b.startswith("wynik:") for b in bledy), bledy


def test_cytat_32_na_33_procent_daje_blad_w_tekscie_aktu(tmp_path: Path) -> None:
    orygin = _przyklad(tmp_path / "a", "pit", "zaliczka_skala", "001")
    teksty = tmp_path / "teksty"
    teksty.mkdir()
    (teksty / "tekst.txt").write_text(
        "\n".join(pod.cytat for pod in orygin.podstawy), encoding="utf-8"
    )
    linie: list[str] = []
    for eli in dict.fromkeys(pod.eli for pod in orygin.podstawy):
        linie += [
            "[[akt]]", f'eli = "{eli}"', "[[akt.tekst]]", f'eli_tekstu = "{eli}"',
            'rodzaj = "U"', "stan_prawny = 2000-01-01", 'plik = "tekst.txt"', "",
        ]
    akty = tmp_path / "akty.toml"
    akty.write_text("\n".join(linie), encoding="utf-8")
    wykaz = czytaj_wykaz_aktow(akty)

    assert bledy_cytatow(orygin, teksty, wykaz, _przepisy()) == ()

    zmieniony = _przyklad(
        tmp_path / "b", "pit", "zaliczka_skala", "001",
        zmiana=("10 800 zł + 32 % nadwyżki", "10 800 zł + 33 % nadwyżki"),
    )
    bledy = bledy_cytatow(zmieniony, teksty, wykaz, _przepisy())
    assert any("cytatu nie ma" in b and "art. 27 ust. 1" in b for b in bledy), bledy


def test_dotkniete_dla_du_2026_1213_par_1_wypisuje_zus_001_i_002() -> None:
    assert dotkniete("DU/2026/1213", "§ 1") == (
        "zus/podstawa_preferencyjna/001",
        "zus/podstawa_preferencyjna/002",
    )


def test_dotkniete_dla_nie_cytowanej_jednostki_jest_pusta() -> None:
    assert dotkniete("DU/2026/1213", "§ 2") == ()


def test_wzorzec_modulu_bez_kodu_jest_niesprawdzony_a_nie_bledem() -> None:
    # PIT nie ma kodu w programie, więc jego wzorce to reguły testowe. Kontrola je wypisuje, nie zwraca za nie błąd.
    niesprawdzone = niesprawdzone_katalogi("pit")
    assert "pit/prog_zaliczki" in niesprawdzone, niesprawdzone
    assert _podzial_modulu("pit").bledy == ()


def test_polecenie_sprawdz_przy_module_bez_kodu_daje_zero_i_wypisuje_liczbe() -> None:
    bufor = io.StringIO()
    with contextlib.redirect_stdout(bufor):
        kod = _sprawdz_polecenie("pit", None)
    liczba = len(niesprawdzone_katalogi("pit"))
    assert kod == 0, bufor.getvalue()
    assert f"niesprawdzone katalogi wzorców bez kodu modułu: {liczba}" in bufor.getvalue()


def test_katalog_bez_reguly_przy_istniejacym_module_to_blad_i_nie_przerywa_sprawdzania() -> None:
    # Katalog bez reguły zgłasza błąd z nazwą, ale reguły pozostałych katalogów modułu nadal się liczą.
    prawdziwe = _katalogi_modulu
    with patch("przyklady.kontrola._katalogi_modulu", lambda m: (("nie_ma_reguly", (KATALOG_MODULOW,)), *prawdziwe(m))):
        podzial = _podzial_modulu("pcc")
        bledy = sprawdz_przyklady("pcc", None)
    assert any(b.startswith("pcc/nie_ma_reguly:") for b in podzial.bledy), podzial.bledy
    assert any(b.startswith("pcc/nie_ma_reguly:") for b in bledy), bledy
    assert any(b.startswith("pcc/zbiorcza/") for b in bledy), "pozostałe katalogi przerwane"


def test_wzorzec_przy_istniejacym_module_bez_reguly_to_blad() -> None:
    prawdziwe = _katalogi_modulu
    with patch("przyklady.kontrola._katalogi_modulu", lambda m: (("nie_ma_reguly", (KATALOG_WZORCOW,)), *prawdziwe(m))):
        podzial = _podzial_modulu("pcc")
    assert any(b.startswith("pcc/nie_ma_reguly:") for b in podzial.bledy), podzial.bledy
    assert "pcc/nie_ma_reguly" not in podzial.niesprawdzone


def test_katalog_programu_przy_nieistniejacym_module_to_blad() -> None:
    with patch("przyklady.kontrola._katalogi_modulu", lambda m: (("prog", (KATALOG_MODULOW,)),)):
        podzial = _podzial_modulu("nie_ma_modulu")
    assert podzial.bledy == ("nie_ma_modulu/prog: moduł nie ma kodu, a katalog jest w src/przyklady",), podzial


def test_wzorzec_przy_nieistniejacym_module_jest_niesprawdzony() -> None:
    with patch("przyklady.kontrola._katalogi_modulu", lambda m: (("prog", (KATALOG_WZORCOW,)),)):
        podzial = _podzial_modulu("nie_ma_modulu")
    assert podzial.bledy == (), podzial
    assert podzial.niesprawdzone == ("nie_ma_modulu/prog",), podzial


_ELI_BEZ_DATY = "DU/1998/1005"
_CYTAT_NOWY = "§ 1. Wynagrodzenie wynosi 0,1% kwoty."
_CYTAT_STARY = "§ 1. Wynagrodzenie wynosi 0,2% kwoty."


def _akty_z_tekstami(baza: Path, teksty: list[tuple[date | None, str]]) -> Path:
    """`akty.toml` z jednym aktem; stan `None` to tekst bez `stan_prawny`."""
    linie = ["[[akt]]", f'eli = "{_ELI_BEZ_DATY}"']
    for stan, plik in teksty:
        linie += ["[[akt.tekst]]", f'eli_tekstu = "{_ELI_BEZ_DATY}"', 'rodzaj = "T"']
        if stan is not None:
            linie.append(f"stan_prawny = {stan.isoformat()}")
        linie += [f'plik = "{plik}"', ""]
    akty = baza / "akty.toml"
    akty.parent.mkdir(parents=True, exist_ok=True)
    akty.write_text("\n".join(linie), encoding="utf-8")
    return akty


def _teksty_aktow(baza: Path, pliki: dict[str, str]) -> Path:
    katalog = baza / "teksty"
    katalog.mkdir(parents=True)
    for nazwa, tresc in pliki.items():
        (katalog / nazwa).write_text(tresc, encoding="utf-8")
    return katalog


def _przyklad_na_tekst(baza: Path, cytat: str, dzien: date) -> Przyklad:
    # Przykład pit/zaliczka_skala z jedną podstawą z aktu bez daty; bledy_cytatow czyta tylko podstawy i dzień.
    p = _przyklad(baza, "pit", "zaliczka_skala", "001")
    return replace(
        p,
        na_dzien=dzien,
        podstawy=(PodstawaPrzykladu(eli=_ELI_BEZ_DATY, jednostka="§ 1", cytat=cytat, tekst=None),),
    )


def test_tekst_bez_daty_wchodzi_do_wykazu(tmp_path: Path) -> None:
    akty = _akty_z_tekstami(tmp_path, [(None, "tekst.txt")])
    assert czytaj_wykaz_aktow(akty) == {_ELI_BEZ_DATY: ((None, "tekst.txt"),)}


def test_dwa_teksty_bez_daty_w_jednym_akcie_to_blad_wykazu(tmp_path: Path) -> None:
    # Przy dwóch tekstach bez daty nie wiadomo, który obowiązywał, więc wykaz się nie wczytuje.
    akty = _akty_z_tekstami(tmp_path, [(None, "a.txt"), (None, "b.txt")])
    try:
        czytaj_wykaz_aktow(akty)
    except ValueError as blad:
        assert "więcej niż jeden tekst bez stan_prawny" in str(blad), str(blad)
    else:
        raise AssertionError("brak błędu przy dwóch tekstach bez daty")


def test_tekst_z_data_obowiazujacy_dzien_ma_pierwszenstwo_przed_tekstem_bez_daty(tmp_path: Path) -> None:
    akty = _akty_z_tekstami(tmp_path, [(date(2000, 1, 1), "nowy.txt"), (None, "stary.txt")])
    teksty = _teksty_aktow(tmp_path, {"nowy.txt": _CYTAT_NOWY, "stary.txt": _CYTAT_STARY})
    wykaz = czytaj_wykaz_aktow(akty)
    # Cytat z tekstu z datą zgadza się i nie dostaje komunikatu o stanie nieznanym.
    assert bledy_cytatow(_przyklad_na_tekst(tmp_path / "a", _CYTAT_NOWY, date(2001, 1, 1)), teksty, wykaz, _przepisy()) == ()
    # Cytat tylko w tekście bez daty nie jest szukany, bo obowiązuje tekst z datą, więc to błąd.
    bledy = bledy_cytatow(_przyklad_na_tekst(tmp_path / "b", _CYTAT_STARY, date(2001, 1, 1)), teksty, wykaz, _przepisy())
    assert any("cytatu nie ma w nowy.txt" in b for b in bledy), bledy


def test_tekst_bez_daty_jest_uzyty_gdy_zaden_z_datą_nie_obowiazuje(tmp_path: Path) -> None:
    # Tekst z datą jest dopiero od 2030 r., więc na 2001 r. obowiązuje tekst bez daty, a jego stan jest nieznany.
    akty = _akty_z_tekstami(tmp_path, [(date(2030, 1, 1), "przyszly.txt"), (None, "stary.txt")])
    teksty = _teksty_aktow(tmp_path, {"przyszly.txt": _CYTAT_NOWY, "stary.txt": _CYTAT_STARY})
    wykaz = czytaj_wykaz_aktow(akty)
    bledy = bledy_cytatow(_przyklad_na_tekst(tmp_path / "a", _CYTAT_STARY, date(2001, 1, 1)), teksty, wykaz, _przepisy())
    assert bledy == (
        f"{_ELI_BEZ_DATY} § 1: stanu prawnego tekstu stary.txt nie znamy, "
        "cytat sprawdzono w tekście bez daty",
    ), bledy


def test_cytat_nieobecny_w_tekscie_bez_daty_mowi_ze_stan_nieznany(tmp_path: Path) -> None:
    akty = _akty_z_tekstami(tmp_path, [(None, "stary.txt")])
    teksty = _teksty_aktow(tmp_path, {"stary.txt": _CYTAT_NOWY})
    wykaz = czytaj_wykaz_aktow(akty)
    bledy = bledy_cytatow(_przyklad_na_tekst(tmp_path / "a", _CYTAT_STARY, date(2001, 1, 1)), teksty, wykaz, _przepisy())
    assert bledy == (
        f"{_ELI_BEZ_DATY} § 1: cytatu nie ma w stary.txt, a stanu prawnego tekstu nie znamy",
    ), bledy


def test_prawdziwy_wykaz_ma_tekst_bez_daty_dla_du_1998_1005() -> None:
    # Tekst DU/1998/1005 nie ma `stan_prawny` w akty.toml, a sprawdzenie `--teksty` nie może się przez to wywracać.
    wykaz = czytaj_wykaz_aktow(AKTY_TOML)
    assert wykaz[_ELI_BEZ_DATY] == ((None, "akty/DU-1998-1005/DU-1998-1005-T/tekst.txt"),), wykaz[_ELI_BEZ_DATY]


_DZIEN_PRZED_TEKSTEM = date(1999, 6, 1)


def _przyklad_z_odmowa_na_tekst(baza: Path, kod: str, cytat: str, dzien: date) -> Przyklad:
    # Przykład z oczekiwaną odmową o podanym kodzie i jedną podstawą z aktu bez daty.
    p = _przyklad_na_tekst(baza, cytat, dzien)
    odmowa = OdmowaPrzykladu(kod=kod, pole=None, z=(), podstawy=(1,))
    return replace(p, oczekiwane=Oczekiwane(kwoty=(), ustalenia=(), odmowa=odmowa))


def test_odmowa_brak_reguly_bez_tekstu_na_dzien_sprawdza_cytat_w_najblizszym_pozniejszym(tmp_path: Path) -> None:
    # Decyzja: odmowa braku reguły nie wymaga tekstu na dzień, cytat sprawdza się w najbliższym późniejszym.
    akty = _akty_z_tekstami(tmp_path, [(date(2000, 1, 1), "pozniej.txt")])
    teksty = _teksty_aktow(tmp_path, {"pozniej.txt": _CYTAT_NOWY})
    wykaz = czytaj_wykaz_aktow(akty)
    p = _przyklad_z_odmowa_na_tekst(tmp_path / "a", "przepisy.brak_reguly", _CYTAT_NOWY, _DZIEN_PRZED_TEKSTEM)
    assert bledy_cytatow(p, teksty, wykaz, _przepisy()) == (), bledy_cytatow(p, teksty, wykaz, _przepisy())


def test_odmowa_brak_wartosci_bez_tekstu_na_dzien_sprawdza_cytat_w_najblizszym_pozniejszym(tmp_path: Path) -> None:
    akty = _akty_z_tekstami(tmp_path, [(date(2000, 1, 1), "pozniej.txt")])
    teksty = _teksty_aktow(tmp_path, {"pozniej.txt": _CYTAT_NOWY})
    wykaz = czytaj_wykaz_aktow(akty)
    p = _przyklad_z_odmowa_na_tekst(tmp_path / "a", "przepisy.brak_wartosci", _CYTAT_NOWY, _DZIEN_PRZED_TEKSTEM)
    assert bledy_cytatow(p, teksty, wykaz, _przepisy()) == (), bledy_cytatow(p, teksty, wykaz, _przepisy())


def test_odmowa_brak_reguly_cytat_nieobecny_w_pozniejszym_tekscie_to_blad_cytatu(tmp_path: Path) -> None:
    # Brak tekstu na dzień to nie zwolnienie z cytatu: gdy najbliższy późniejszy tekst go nie ma, to błąd cytatu.
    akty = _akty_z_tekstami(tmp_path, [(date(2000, 1, 1), "pozniej.txt")])
    teksty = _teksty_aktow(tmp_path, {"pozniej.txt": _CYTAT_STARY})
    wykaz = czytaj_wykaz_aktow(akty)
    p = _przyklad_z_odmowa_na_tekst(tmp_path / "a", "przepisy.brak_reguly", _CYTAT_NOWY, _DZIEN_PRZED_TEKSTEM)
    bledy = bledy_cytatow(p, teksty, wykaz, _przepisy())
    assert bledy == (f"{_ELI_BEZ_DATY} § 1: cytatu nie ma w pozniej.txt",), bledy


def test_odmowa_innym_kodem_bez_tekstu_na_dzien_daje_brak_tekstu(tmp_path: Path) -> None:
    # Wyjątek dotyczy tylko kodów braku tekstu, więc inna odmowa bez tekstu na dzień nadal jest błędem.
    akty = _akty_z_tekstami(tmp_path, [(date(2000, 1, 1), "pozniej.txt")])
    teksty = _teksty_aktow(tmp_path, {"pozniej.txt": _CYTAT_NOWY})
    wykaz = czytaj_wykaz_aktow(akty)
    p = _przyklad_z_odmowa_na_tekst(tmp_path / "a", "zus.brak_odpowiedzi", _CYTAT_NOWY, _DZIEN_PRZED_TEKSTEM)
    bledy = bledy_cytatow(p, teksty, wykaz, _przepisy())
    assert bledy == (f"{_ELI_BEZ_DATY} § 1: brak tekstu aktu na 1999-06-01",), bledy


def test_wynik_liczbowy_bez_tekstu_na_dzien_nadal_jest_bledem(tmp_path: Path) -> None:
    # Przykład z wynikiem liczbowym potrzebuje tekstu na dzień, więc późniejszy tekst go nie zastępuje.
    akty = _akty_z_tekstami(tmp_path, [(date(2000, 1, 1), "pozniej.txt")])
    teksty = _teksty_aktow(tmp_path, {"pozniej.txt": _CYTAT_NOWY})
    wykaz = czytaj_wykaz_aktow(akty)
    p = _przyklad_na_tekst(tmp_path / "a", _CYTAT_NOWY, _DZIEN_PRZED_TEKSTEM)
    bledy = bledy_cytatow(p, teksty, wykaz, _przepisy())
    assert bledy == (f"{_ELI_BEZ_DATY} § 1: brak tekstu aktu na 1999-06-01",), bledy


def test_odmowa_brak_reguly_bez_zadnego_tekstu_w_wykazie_to_brak_tekstu(tmp_path: Path) -> None:
    # Gdy akt nie ma żadnego tekstu, nie ma też najbliższego późniejszego, więc brak tekstu zostaje błędem.
    akty = _akty_z_tekstami(tmp_path, [])
    teksty = _teksty_aktow(tmp_path, {})
    wykaz = czytaj_wykaz_aktow(akty)
    p = _przyklad_z_odmowa_na_tekst(tmp_path / "a", "przepisy.brak_reguly", _CYTAT_NOWY, _DZIEN_PRZED_TEKSTEM)
    bledy = bledy_cytatow(p, teksty, wykaz, _przepisy())
    assert bledy == (f"{_ELI_BEZ_DATY} § 1: brak tekstu aktu na 1999-06-01",), bledy


def test_prawdziwy_wykaz_ma_dni_wolne_z_tekstem_z_dysku() -> None:
    # DU/1951/28 ma tekst na dysku od 6.03.2025 r., więc przykład zakupu z 10.12.2026 r. ma go na dzień.
    wykaz = czytaj_wykaz_aktow(AKTY_TOML)
    assert wykaz["DU/1951/28"] == ((date(2025, 3, 6), "akty/DU-1951-28/DU-2025-296-T/tekst.txt"),), wykaz["DU/1951/28"]


_CYTAT_WERSJI = "w art. 9 w pkt 6 wyrazy „1000 zł” zastępuje się wyrazami „3000 zł”"


def _przyklad_006_z_podstawa(eli: str, jednostka: str, cytat: str) -> Przyklad:
    # Fakty i dzień przykładu pcc/zakup_ruchomosci/006 (dane), a podstawy zastąpione jedną fikcyjną albo testową.
    p = wczytaj(plik_przykladu("pcc/zakup_ruchomosci/006"))
    return replace(p, podstawy=(PodstawaPrzykladu(eli=eli, jednostka=jednostka, cytat=cytat, tekst=None),))


def test_podstawa_z_wersji_wartosci_bez_tekstu_na_dzien_sprawdza_cytat_w_pozniejszym(tmp_path: Path) -> None:
    # DU/2026/1354 wprowadza wersję zwolnienia z faktu przykładu (art. 3), więc brak tekstu na 16.02.2026 r. jest dozwolony.
    (tmp_path / "tekst.txt").write_text(_CYTAT_WERSJI, encoding="utf-8")
    wykaz = {"DU/2026/1354": ((date(2026, 10, 19), "tekst.txt"),)}
    p = _przyklad_006_z_podstawa("DU/2026/1354", "art. 3", _CYTAT_WERSJI)
    assert bledy_cytatow(p, tmp_path, wykaz, _przepisy()) == ()


def test_akt_spoza_wersji_wartosci_bez_tekstu_na_dzien_daje_blad(tmp_path: Path) -> None:
    # DU/1999/1 nie jest w podstawach żadnej wersji faktów przykładu, więc brak jego tekstu na dzień to błąd,
    # nawet gdy najbliższy późniejszy tekst innego aktu istnieje.
    (tmp_path / "tekst.txt").write_text(_CYTAT_WERSJI, encoding="utf-8")
    wykaz = {"DU/2026/1354": ((date(2026, 10, 19), "tekst.txt"),), "DU/1999/1": ((date(2026, 10, 19), "tekst.txt"),)}
    p = _przyklad_006_z_podstawa("DU/1999/1", "art. 3", _CYTAT_WERSJI)
    assert bledy_cytatow(p, tmp_path, wykaz, _przepisy()) == (
        "DU/1999/1 art. 3: brak tekstu aktu na 2026-02-16",
    )


def test_niedoslowny_cytat_w_pozniejszym_tekscie_wersji_daje_blad(tmp_path: Path) -> None:
    # Ten sam akt z wersji, ale cytat zmieniony na inną kwotę: błąd cytatu, nie brak tekstu.
    (tmp_path / "tekst.txt").write_text(_CYTAT_WERSJI.replace("3000", "2000"), encoding="utf-8")
    wykaz = {"DU/2026/1354": ((date(2026, 10, 19), "tekst.txt"),)}
    p = _przyklad_006_z_podstawa("DU/2026/1354", "art. 3", _CYTAT_WERSJI)
    assert bledy_cytatow(p, tmp_path, wykaz, _przepisy()) == (
        "DU/2026/1354 art. 3: cytatu nie ma w tekst.txt",
    )
