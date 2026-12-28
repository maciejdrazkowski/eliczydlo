from __future__ import annotations

import dataclasses
import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.podatki import karty_sytuacji as ks

KATALOG_SRC = Path(__file__).resolve().parents[1]

# Fikcyjna karta T01. Każdy wariant w testach zmienia dokładnie jedno miejsce,
# więc jeden błąd w wyniku dowodzi, że reguła łapie właśnie tę zmianę.
BAZA = """\
kod = "T01"
tytul = "Fikcyjna sytuacja testowa"
skrot_listy = "Testowa sytuacja"
sytuacja = "Dostałeś fikcyjne pismo w sprawie testowej."
okno_czasu = "Od wysłania pisma do końca roku."
formy = ["jdg_kpir"]
vat = "kazdy"
rodzaj = "termin"
stan = "do_pokazania"
sprawdzono = 2026-12-23
wazna_do = 2027-06-23
przykrywa = []
slowa = ["testowa"]
pytania = []
do_ustalenia = []
poza_skala = []
mity = []
kiedy_do_doradcy = "Gdy pismo jest niejasne."

[najpierw]
tekst = "Sprawdź fikcyjny termin."
do_kiedy = "Przed końcem okna."
ile = "1000 zł"
tekst_bez_kwoty = ""
ile_bez_kwoty = ""
podstawy = [{ eli = "DU/2026/1", jednostka = "art. 1", cytat = "Fikcyjny cytat najpierw.", skrot = "art. 1 ust. 1", wycinana = true }]

[[liczenia]]
nazwa = "kwota_sprawy"
etykieta = "Kwota sprawy"
rodzaj = "kwota_sprawy"
parametry = []
wzor = ""
dane = ""

[[wyjscia]]
kod = "w1"
nazwa = "Złóż korektę"
warunki = [{ tekst = "Faktura jest czynna", fakt = "vat", rowne = ["czynny"], ocenia = "program" }]
kroki = [{ tekst = "Otwórz fakturę w programie.", dane = [] }]
do_kiedy = "Przed końcem okna."
co_zamyka = "Sprawę tej sytuacji."
koszt = "{kwota_sprawy}"
ryzyko = ""
pewnosc = "PRZEPIS_WPROST"
zalezy_od = ""
ochrona = ""
skutek_w_ksiegach = "Brak zmiany."
operacja_w_programie = ""
dowody = [["pismo", "Fikcyjne pismo."]]
podstawy = [{ eli = "DU/2026/1", jednostka = "art. 2", cytat = "Fikcyjny cytat wyjścia.", skrot = "art. 2 ust. 1", wycinana = true }]
rozstrzygniecia = []
wstrzymane = ""
"""


def _karta(tmp_path: Path, tekst: str = BAZA) -> ks.Karta:
    sciezka = tmp_path / "T01.toml"
    sciezka.write_text(tekst, encoding="utf-8")
    return ks.wczytaj(sciezka)


def _zmien(*zamiany: tuple[str, str]) -> str:
    tekst = BAZA
    for stara, nowa in zamiany:
        assert tekst.count(stara) == 1, stara
        tekst = tekst.replace(stara, nowa)
    return tekst


def _bledy(karta: ks.Karta) -> tuple[str, ...]:
    return ks.bledy_karty(karta, fakty=ks.FAKTY_PROGRAMU, rodzaje_liczen=ks.RODZAJE_LICZEN)


@pytest.fixture
def katalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(ks, "KATALOG_KART", tmp_path)
    ks.karta.cache_clear()
    yield tmp_path
    ks.karta.cache_clear()


def test_baza_przechodzi_kontrole(tmp_path: Path) -> None:
    assert _bledy(_karta(tmp_path)) == ()


def test_karta_wazna_do_ostatniego_dnia(tmp_path: Path) -> None:
    karta = _karta(tmp_path)
    assert ks.karta_wazna(karta, date(2027, 6, 23))
    assert not ks.karta_wazna(karta, date(2027, 6, 24))


@pytest.mark.parametrize(
    ("zamiany", "miejsce"),
    [
        pytest.param((('cytat = "Fikcyjny cytat wyjścia."', 'cytat = ""'),), "wyjście 1", id="bez-cytatu"),
        pytest.param((('fakt = "vat"', 'fakt = "nieznany_fakt"'),), "wyjście 1", id="nieznany-fakt-programu"),
        pytest.param((("{kwota_sprawy}", "{nieznana}"),), "wyjście 1", id="nieznane-liczenie-w-tekście"),
        pytest.param(
            (('skutek_w_ksiegach = "Brak zmiany."', 'skutek_w_ksiegach = "Zalecamy brak zmiany."'),),
            "wyjście 1",
            id="zwrot-zalecamy",
        ),
        pytest.param((("wazna_do = 2027-06-23", "wazna_do = 2028-01-23"),), "pole wazna_do", id="ważność-13-miesięcy"),
        pytest.param(
            (
                ('cytat = "Fikcyjny cytat najpierw.", skrot = "art. 1 ust. 1", wycinana = true', 'cytat = "Fikcyjny cytat najpierw.", skrot = "art. 1 ust. 1", wycinana = false'),
                ("wazna_do = 2027-06-23", "wazna_do = 2027-07-23"),
            ),
            "pole wazna_do",
            id="ważność-7-miesięcy-przy-wycinana-false",
        ),
        pytest.param(
            (('skrot_listy = "Testowa sytuacja"', 'skrot_listy = "Termin 21.12 testowy"'),),
            "pole skrot_listy",
            id="data-bez-roku-w-skrot-listy",
        ),
        pytest.param(
            (('tekst = "Sprawdź fikcyjny termin."', 'tekst = "Złóż korektę w terminie."'),),
            "pole najpierw.tekst",
            id="nazwa-wyjścia-w-najpierw",
        ),
        pytest.param(
            (('warunki = [{ tekst = "Faktura jest czynna", fakt = "vat", rowne = ["czynny"], ocenia = "program" }]', "warunki = []"),),
            "wyjście 1",
            id="wyjście-bez-warunków",
        ),
        pytest.param(
            (('tekst = "Otwórz fakturę w programie."', 'tekst = "Wpisz to wsteczną datą."'),),
            "wyjście 1",
            id="krok-z-wsteczną-datą",
        ),
        pytest.param(
            (('ocenia = "program" }]', 'ocenia = "czlowiek" }]'),),
            "wyjście 1",
            id="warunek-człowieka-bez-pytania",
        ),
        pytest.param(
            (('pewnosc = "PRZEPIS_WPROST"', 'pewnosc = "SPORNE"'),),
            "wyjście 1",
            id="sporne-bez-przeciw-i-ryzyka",
        ),
        pytest.param(
            (('pewnosc = "PRZEPIS_WPROST"', 'pewnosc = "RYZYKOWNE"'),),
            "wyjście 1",
            id="ryzykowne-bez-ryzyka",
        ),
        pytest.param(
            (('rodzaj = "kwota_sprawy"', 'rodzaj = "nieznany"'),),
            "pole liczenia kwota_sprawy",
            id="nieznany-rodzaj-liczenia",
        ),
    ],
)
def test_wariant_daje_dokladnie_jeden_blad(
    tmp_path: Path, zamiany: tuple[tuple[str, str], ...], miejsce: str
) -> None:
    bledy = _bledy(_karta(tmp_path, _zmien(*zamiany)))
    assert len(bledy) == 1, bledy
    assert miejsce in bledy[0], bledy


def test_brak_wyjsc_to_blad(tmp_path: Path) -> None:
    karta = dataclasses.replace(_karta(tmp_path), wyjscia=())
    assert _bledy(karta) == ("T01 pole wyjscia: brak wyjść",)


def test_utrwalona_linia_z_ochrona_przechodzi(tmp_path: Path) -> None:
    tekst = _zmien(('pewnosc = "PRZEPIS_WPROST"', 'pewnosc = "UTRWALONA_LINIA"'), ('ochrona = ""', 'ochrona = "Fikcyjna ochrona."'))
    assert _bledy(_karta(tmp_path, tekst)) == ()


def test_ryzykowna_z_ryzykiem_przechodzi(tmp_path: Path) -> None:
    tekst = _zmien(('pewnosc = "PRZEPIS_WPROST"', 'pewnosc = "RYZYKOWNE"'), ('ryzyko = ""', 'ryzyko = "Fikcyjne ryzyko."'))
    assert _bledy(_karta(tmp_path, tekst)) == ()


def test_pewnosc_spoza_listy_to_karta_zepsuta(tmp_path: Path) -> None:
    with pytest.raises(NieprawidloweDaneError, match="pewnosc") as info:
        _karta(tmp_path, _zmien(('pewnosc = "PRZEPIS_WPROST"', 'pewnosc = "PEWNE"')))
    assert info.value.kod == "sytuacje.karta_zepsuta"


def test_brakujace_pole_to_karta_zepsuta(tmp_path: Path) -> None:
    with pytest.raises(NieprawidloweDaneError, match="kiedy_do_doradcy") as info:
        _karta(tmp_path, _zmien(('kiedy_do_doradcy = "Gdy pismo jest niejasne."\n', "")))
    assert info.value.kod == "sytuacje.karta_zepsuta"


def test_nieznane_pole_to_karta_zepsuta(tmp_path: Path) -> None:
    tekst = _zmien(('kiedy_do_doradcy = "Gdy pismo jest niejasne."\n', 'kiedy_do_doradcy = "Gdy pismo jest niejasne."\nfoo = 1\n'))
    with pytest.raises(NieprawidloweDaneError, match="foo") as info:
        _karta(tmp_path, tekst)
    assert info.value.kod == "sytuacje.karta_zepsuta"


def test_forma_spoza_listy_to_karta_zepsuta(tmp_path: Path) -> None:
    with pytest.raises(NieprawidloweDaneError, match="formy") as info:
        _karta(tmp_path, _zmien(('formy = ["jdg_kpir"]', 'formy = ["xyz"]')))
    assert info.value.kod == "sytuacje.karta_zepsuta"


def test_zmieniony_skrot_wstrzymuje_tylko_wyjscie_z_ta_podstawa(tmp_path: Path) -> None:
    wyjscie = _karta(tmp_path).wyjscia[0]
    zmieniony = {"DU/2026/1#art. 9a ust. 1": "art. 9a ust. 2 (nowe brzmienie)", "DU/2026/1#art. 9a ust. 2": "art. 9a ust. 2"}
    z_zmiana = dataclasses.replace(
        wyjscie,
        podstawy=(ks.PodstawaKarty(eli="DU/2026/1", jednostka="art. 9a ust. 1", cytat="Fikcyjny.", skrot="art. 9a ust. 1", wycinana=True),),
    )
    bez_zmiany = dataclasses.replace(
        wyjscie,
        podstawy=(ks.PodstawaKarty(eli="DU/2026/1", jednostka="art. 9a ust. 2", cytat="Fikcyjny.", skrot="art. 9a ust. 2", wycinana=True),),
    )
    assert ks.powod_wstrzymania(z_zmiana, date(2026, 12, 23), date(2026, 12, 28), zmieniony) == (
        "Wstrzymane: zmienił się art. 9a ust. 1. Kartę sprawdzono 23.12.2026."
    )
    assert ks.powod_wstrzymania(bez_zmiany, date(2026, 12, 23), date(2026, 12, 28), zmieniony) is None


def test_droga_poza_datami_obowiazywania_wstrzymuje(tmp_path: Path) -> None:
    wyjscie = _karta(tmp_path).wyjscia[0]
    od = dataclasses.replace(wyjscie, obowiazuje_od=date(2027, 1, 1))
    do = dataclasses.replace(wyjscie, obowiazuje_do=date(2026, 12, 31))
    assert ks.powod_wstrzymania(od, date(2026, 12, 23), date(2026, 12, 28), {}) == "Ta droga działa od 01.01.2027."
    assert ks.powod_wstrzymania(do, date(2026, 12, 23), date(2027, 1, 5), {}) == "Ta droga działała do 31.12.2026."


def test_minione_terminy_dostaja_dopisek() -> None:
    tekst = "Złóż do 28.12.2026. Termin 21.12.2026. Od 1.01.2027 minimum to 4950 zł."
    assert ks.opisz_miniete_terminy(tekst, date(2027, 1, 5)) == (
        "Złóż do 28.12.2026 (ten termin minął). Termin 21.12.2026 (ten termin minął). Od 1.01.2027 minimum to 4950 zł."
    )


def test_termin_jeszcze_nieminiety_bez_dopisku() -> None:
    tekst = "Złóż do 28.12.2026."
    assert ks.opisz_miniete_terminy(tekst, date(2026, 12, 27)) == tekst


def test_zastrzezenie_ma_stale_brzmienie() -> None:
    assert ks.zastrzezenie(date(2026, 12, 23)) == (
        "To pomocnicze wyliczenie, a nie porada podatkowa, prawna ani inwestycyjna. "
        "Program pokazuje możliwości na podstawie danych z Twojej księgi i przepisów na dzień 23.12.2026. "
        "Może nie znać całej sytuacji i może się mylić. Decyzję podejmujesz Ty. "
        "W razie wątpliwości zapytaj doradcę podatkowego."
    )


def test_karta_brak_pliku_albo_szkic_to_brak_karty(katalog: Path) -> None:
    (katalog / "T01.toml").write_text(BAZA.replace('stan = "do_pokazania"', 'stan = "szkic"'), encoding="utf-8")
    with pytest.raises(PodatkiError, match="Nie ma karty T01 w tej wersji programu.") as info:
        ks.karta("T01")
    assert info.value.kod == "sytuacje.brak_karty"
    with pytest.raises(PodatkiError, match="Nie ma karty NIEMA w tej wersji programu.") as info:
        ks.karta("NIEMA")
    assert info.value.kod == "sytuacje.brak_karty"


def test_karta_gotowa_wraca_z_pliku(katalog: Path) -> None:
    (katalog / "T01.toml").write_text(BAZA, encoding="utf-8")
    assert ks.karta("T01").tytul == "Fikcyjna sytuacja testowa"


def test_indeks_czyta_wpisy(katalog: Path) -> None:
    wpis = {
        "kod": "T01",
        "tytul": "Fikcyjna sytuacja testowa",
        "skrot_listy": "Testowa sytuacja",
        "slowa": ["testowa"],
        "formy": ["jdg_kpir"],
        "vat": "kazdy",
        "rodzaj": "termin",
        "przykrywa": [],
    }
    (katalog / "indeks.json").write_text(json.dumps([wpis]), encoding="utf-8")
    assert ks.indeks() == (
        ks.WpisIndeksu(
            kod="T01",
            tytul="Fikcyjna sytuacja testowa",
            skrot_listy="Testowa sytuacja",
            slowa=("testowa",),
            formy=("jdg_kpir",),
            vat="kazdy",
            rodzaj="termin",
            przykrywa=(),
        ),
    )


def test_indeks_zla_forma_to_blad(katalog: Path) -> None:
    wpis = {"kod": "T01", "tytul": "x", "skrot_listy": "x", "slowa": [], "formy": ["xyz"], "vat": "kazdy", "rodzaj": "termin", "przykrywa": []}
    (katalog / "indeks.json").write_text(json.dumps([wpis]), encoding="utf-8")
    with pytest.raises(NieprawidloweDaneError, match="formy") as info:
        ks.indeks()
    assert info.value.kod == "sytuacje.indeks_zepsuty"


def test_pliki_katalogu_karty_sa_czytelne() -> None:
    assert isinstance(ks.indeks(), tuple)


def test_nazwa_wyjscia_w_pierwszym_ekranie_bez_wzgledu_na_wielkosc_liter(tmp_path: Path) -> None:
    tekst = _zmien(('tekst = "Sprawdź fikcyjny termin."', 'tekst = "Nie czekaj i złóż korektę."'))
    bledy = _bledy(_karta(tmp_path, tekst))
    assert len(bledy) == 1, bledy
    assert "pole najpierw.tekst" in bledy[0]


def test_nazwa_wyjscia_w_podstawach_najpierw_nie_jest_bledem(tmp_path: Path) -> None:
    tekst = _zmien(('cytat = "Fikcyjny cytat najpierw."', 'cytat = "Złóż korektę."'))
    assert _bledy(_karta(tmp_path, tekst)) == ()


@pytest.mark.parametrize(
    "krok",
    [
        pytest.param("Antydatuj umowę.", id="rozkaz-z-wielkiej-litery"),
        pytest.param("Wpisz to antydatą.", id="w-środku-zdania"),
    ],
)
def test_antydatowanie_w_kroku_jest_bledem(tmp_path: Path, krok: str) -> None:
    tekst = _zmien(('tekst = "Otwórz fakturę w programie."', f'tekst = "{krok}"'))
    bledy = _bledy(_karta(tmp_path, tekst))
    assert len(bledy) == 1, bledy
    assert "wyjście 1" in bledy[0]


@pytest.mark.parametrize(
    "krok",
    [
        pytest.param("Niczego nie dorabiaj ani nie antydatuj.", id="ani-nie"),
        pytest.param(
            "Niczego nie antydatuj i nie przesuwaj przychodów z wykonanych już prac.",
            id="nie-przed-rdzeniem",
        ),
    ],
)
def test_zakaz_antydatowania_nie_jest_bledem(tmp_path: Path, krok: str) -> None:
    tekst = _zmien(('tekst = "Otwórz fakturę w programie."', f'tekst = "{krok}"'))
    assert _bledy(_karta(tmp_path, tekst)) == ()


def test_utrwalona_linia_bez_rozstrzygniec_i_ochrony_jest_bledem(tmp_path: Path) -> None:
    tekst = _zmien(('pewnosc = "PRZEPIS_WPROST"', 'pewnosc = "UTRWALONA_LINIA"'))
    bledy = _bledy(_karta(tmp_path, tekst))
    assert len(bledy) == 1, bledy
    assert "wyjście 1" in bledy[0]


def test_wazna_do_dokladnie_12_miesiecy_nie_jest_bledem(tmp_path: Path) -> None:
    tekst = _zmien(("wazna_do = 2027-06-23", "wazna_do = 2027-12-23"))
    assert _bledy(_karta(tmp_path, tekst)) == ()


def test_wazna_do_o_dzien_za_dlugo_jest_bledem(tmp_path: Path) -> None:
    tekst = _zmien(("wazna_do = 2027-06-23", "wazna_do = 2027-12-24"))
    bledy = _bledy(_karta(tmp_path, tekst))
    assert len(bledy) == 1, bledy
    assert "pole wazna_do" in bledy[0]


def test_plik_w_cp1250_to_karta_zepsuta(tmp_path: Path) -> None:
    sciezka = tmp_path / "T01.toml"
    sciezka.write_bytes('kod = "T01"\ntytul = "Złóż korektę"\n'.encode("cp1250"))
    with pytest.raises(NieprawidloweDaneError, match="nie da się odczytać") as info:
        ks.wczytaj(sciezka)
    assert info.value.kod == "sytuacje.karta_zepsuta"


def test_kazdy_plik_katalogu_kart_jest_na_liscie_pakietu_okna() -> None:
    sciezka = KATALOG_SRC / "packaging" / "windows" / "dane_pakietu.py"
    spec = importlib.util.spec_from_file_location("dane_pakietu_z_testu_karty", sciezka)
    assert spec is not None and spec.loader is not None
    dp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dp)
    pliki = set(dp.pliki_okna(KATALOG_SRC))
    karty = [p for p in ks.KATALOG_KART.iterdir() if p.is_file()]
    assert karty, "katalog kart nie ma żadnego pliku, test byłby pusty"
    for plik in karty:
        assert f"podatki/karty/{plik.name}" in pliki


def _karta_z_liczeniami(tmp_path: Path, liczenia: str) -> ks.Karta:
    """Baza T01 z dopisanymi liczeniami; `kwota_sprawy` z bazy zostaje, żeby `{kwota_sprawy}` w wyjściu miał liczenie."""
    return _karta(tmp_path, BAZA + liczenia)


def test_suma_nie_moze_laczyc_sankcji_vat_z_podwyzszona_stawka(tmp_path: Path) -> None:
    # Art. 56ba Ordynacji: art. 56b nie stosuje się, gdy ustala się dodatkowe zobowiązanie z art. 112b.
    liczenia = """
[[liczenia]]
nazwa = "sankcja"
etykieta = "Sankcja"
rodzaj = "sankcja_vat"
parametry = []
wzor = ""
dane = ""

[[liczenia]]
nazwa = "odsetki_150"
etykieta = "Odsetki 150 %"
rodzaj = "podwyzszona_stawka"
parametry = [["naleznosc_z", "naleznosc"], ["przypadek", "korekta"]]
wzor = ""
dane = ""

[[liczenia]]
nazwa = "razem"
etykieta = "Razem"
rodzaj = "suma"
parametry = [["skladniki", "sankcja,odsetki_150"]]
wzor = ""
dane = ""
"""
    bledy = _bledy(_karta_z_liczeniami(tmp_path, liczenia))
    assert any("razem" in b and "sankcja_vat" in b and "podwyzszona_stawka" in b for b in bledy), bledy


def test_suma_zagniezdzona_tez_nie_moze_laczyc_obu_rodzajow(tmp_path: Path) -> None:
    liczenia = """
[[liczenia]]
nazwa = "sankcja"
etykieta = "Sankcja"
rodzaj = "sankcja_vat"
parametry = []
wzor = ""
dane = ""

[[liczenia]]
nazwa = "odsetki_150"
etykieta = "Odsetki 150 %"
rodzaj = "podwyzszona_stawka"
parametry = [["naleznosc_z", "naleznosc"], ["przypadek", "korekta"]]
wzor = ""
dane = ""

[[liczenia]]
nazwa = "suma_posrednia"
etykieta = "Suma"
rodzaj = "suma"
parametry = [["skladniki", "odsetki_150"]]
wzor = ""
dane = ""

[[liczenia]]
nazwa = "razem"
etykieta = "Razem"
rodzaj = "suma"
parametry = [["skladniki", "sankcja,suma_posrednia"]]
wzor = ""
dane = ""
"""
    bledy = _bledy(_karta_z_liczeniami(tmp_path, liczenia))
    assert any("razem" in b for b in bledy), bledy


def test_suma_tylko_z_sankcja_vat_jest_w_porzadku(tmp_path: Path) -> None:
    liczenia = """
[[liczenia]]
nazwa = "sankcja"
etykieta = "Sankcja"
rodzaj = "sankcja_vat"
parametry = []
wzor = ""
dane = ""

[[liczenia]]
nazwa = "razem"
etykieta = "Razem"
rodzaj = "suma"
parametry = [["skladniki", "sankcja"]]
wzor = ""
dane = ""
"""
    assert _bledy(_karta_z_liczeniami(tmp_path, liczenia)) == ()


def _liczenie_podwyzszona(parametry: str) -> str:
    return f"""
[[liczenia]]
nazwa = "odsetki_150"
etykieta = "Odsetki 150 %"
rodzaj = "podwyzszona_stawka"
parametry = [{parametry}]
wzor = ""
dane = ""
"""


def test_podwyzszona_stawka_bez_przypadku_jest_bledem(tmp_path: Path) -> None:
    bledy = _bledy(_karta_z_liczeniami(tmp_path, _liczenie_podwyzszona('["naleznosc_z", "naleznosc"]')))
    assert any("odsetki_150" in b and "przypadek" in b for b in bledy), bledy


def test_podwyzszona_stawka_nieznany_przypadek_jest_bledem(tmp_path: Path) -> None:
    bledy = _bledy(_karta_z_liczeniami(tmp_path, _liczenie_podwyzszona('["przypadek", "zlamany"]')))
    assert any("odsetki_150" in b and "przypadek" in b for b in bledy), bledy


def test_podwyzszona_stawka_korekta_bez_naleznosci_jest_bledem(tmp_path: Path) -> None:
    bledy = _bledy(_karta_z_liczeniami(tmp_path, _liczenie_podwyzszona('["przypadek", "korekta"]')))
    assert any("odsetki_150" in b and "naleznosc_z" in b for b in bledy), bledy


def test_podwyzszona_stawka_niezlozona_deklaracja_bez_naleznosci_jest_w_porzadku(tmp_path: Path) -> None:
    bledy = _bledy(_karta_z_liczeniami(tmp_path, _liczenie_podwyzszona('["przypadek", "niezlozona_deklaracja"]')))
    assert bledy == ()


def test_podwyzszona_stawka_ujawnione_przez_organ_bez_naleznosci_jest_bledem(tmp_path: Path) -> None:
    """Art. 56b pkt 1 ma próg 25 % i pięciokrotność (wyliczenia.py), więc bez `naleznosc_z` karta jest błędna."""
    bledy = _bledy(_karta_z_liczeniami(tmp_path, _liczenie_podwyzszona('["przypadek", "ujawnione_przez_organ"]')))
    assert any("odsetki_150" in b and "naleznosc_z" in b for b in bledy), bledy


def test_odsetki_podstawowe_wskazuje_liczenie_wczesniejsze(tmp_path: Path) -> None:
    """Parametr `odsetki_podstawowe` nazywa liczenie wcześniejsze w karcie; nazwa nieistniejąca albo późniejsza to błąd."""
    parametry = '["przypadek", "ujawnione_przez_organ"], ["naleznosc_z", "naleznosc"], ["odsetki_podstawowe", "nieistniejace"]'
    bledy = _bledy(_karta_z_liczeniami(tmp_path, _liczenie_podwyzszona(parametry)))
    assert any("odsetki_150" in b and "odsetki_podstawowe" in b for b in bledy), bledy


SANKCJA_56B = """
[[liczenia]]
nazwa = "sankcja"
etykieta = "Sankcja"
rodzaj = "sankcja_vat"
parametry = []
wzor = ""
dane = ""
"""

SUMA_SANKCJI_I_ODSETEK = """
[[liczenia]]
nazwa = "razem"
etykieta = "Razem"
rodzaj = "suma"
parametry = [["skladniki", "sankcja,odsetki_150"]]
wzor = ""
dane = ""
"""


def _liczenie_odsetek(parametry: str) -> str:
    return f"""
[[liczenia]]
nazwa = "odsetki_150"
etykieta = "Odsetki"
rodzaj = "odsetki"
parametry = [{parametry}]
wzor = ""
dane = ""
"""


def test_suma_sankcji_z_odsetkami_z_mnoznikiem_150_jest_bledem(tmp_path: Path) -> None:
    """`odsetki` z mnożnikiem `odsetki_podwyzszone_ulamek` to odsetki 150 % jak `podwyzszona_stawka`: art. 56ba."""
    liczenia = SANKCJA_56B + _liczenie_odsetek('["mnoznik", "odsetki_podwyzszone_ulamek"]') + SUMA_SANKCJI_I_ODSETEK
    bledy = _bledy(_karta_z_liczeniami(tmp_path, liczenia))
    assert any("razem" in b and "sankcja_vat" in b for b in bledy), bledy


def test_suma_sankcji_z_odsetkami_bez_mnoznika_jest_w_porzadku(tmp_path: Path) -> None:
    """Zwykłe `odsetki` (stawka bez mnożnika 150 %) nie łączą się z sankcją w błąd."""
    liczenia = SANKCJA_56B + _liczenie_odsetek('["mnoznik", "odsetki_obnizone_ulamek"]') + SUMA_SANKCJI_I_ODSETEK
    bledy = _bledy(_karta_z_liczeniami(tmp_path, liczenia))
    assert not any("razem" in b for b in bledy), bledy

