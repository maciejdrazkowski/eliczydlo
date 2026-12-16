"""Teksty dla użytkownika cytują jednostkę przepisu, której dotyczą.

Pomoc CLI, komunikaty i opisy terminów mają wskazywać ustęp, punkt albo paragraf,
z którego wynika reguła. Oczekiwane brzmienia są z tekstów ustaw i rozporządzenia:
art. 42 ust. 1 pkt 1 ustawy o VAT (Dz.U. 2026 poz. 1263), art. 38 ust. 1 i 1a oraz
art. 42 ust. 1 i 1a ustawy o PIT (Dz.U. 2026 poz. 592), art. 19a ust. 5 pkt 3 lit. a
ustawy o VAT, § 20-22 rozporządzenia DU/2025/1299 (spis z natury), art. 34 zdanie
drugie i art. 61 ust. 1-2 ustawy zasiłkowej (Dz.U. 2026 poz. 854).
Art. 28 ustawy o VAT jest uchylony, więc nie może być cytowany jako podstawa.
"""

from __future__ import annotations

import ast
import functools
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.kontrahenci.vies import WynikVies
from eliczydlo.klienci.formularze_remanentu import zbierz_spis
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.podatki import kody_tytulu
from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, kontekst_testowy

KATALOG_PAKIETU = Path(__file__).resolve().parents[1] / "eliczydlo"
#: Poz. 199 bez kolejnej cyfry (poz. 1990 to inny akt).
POZ_199 = re.compile(r"poz\. 199(?!\d)")

#: Zapis w tekście dla człowieka, po normalizacji spacji.
VIES_PKT_1 = "art. 42 ust. 1 pkt 1 ustawy o VAT"
PIT_4R_USTEPY = "art. 38 ust. 1a i art. 42 ust. 1a"
PIT_4_USTEPY = "art. 38 ust. 1 i art. 42 ust. 1 ustawy o PIT"
USLUGA_BUDOWLANA = "art. 19a ust. 5 pkt 3 lit. a ustawy o VAT"
SPIS_ZAWARTOSC = "§ 21 ust. 2 rozporządzenia DU/2025/1299"
SPIS_KONIEC_ROKU = "§ 20 ust. 1 rozporządzenia DU/2025/1299"
ZASILEK_DZIECKO_CHORE = "art. 34 zdanie drugie"
ZASILEK_LICZBA_UBEZPIECZONYCH = "art. 61 ust. 1 i 2 ustawy zasiłkowej"
PROG_SKALI_ZALICZKI = "art. 32 ust. 2 pkt 1 i 2 ustawy o PIT"
OPIS_OSOBY_WSPOLPRACUJACEJ = "art. 18 ust. 1 ustawy z 6.03.2018 r. Prawo przedsiębiorców"
FP_BEZ_TERMINU_Z_USTAWY = "art. 219 ust. 4 Konstytucji RP"

#: Literały, których program nie może już zawierać (błędne jednostki w tekstach).
ZAKAZANE_FRAZY = (
    "art. 28 ustawy o VAT",
    "nie samą sumę (art. 24 ust. 2",
    "art. 24 ust. 2 ustawy o PIT: spis",
    "31.12 danego roku (art. 24 ust. 2",
    "(art. 27 ust. 1 ustawy o PIT). Program nie liczy",
    "z lat ubłych",
    "spodziewane w styczniu 2027",
)


def _pomoc(capsys, *argv: str) -> str:
    """Wydruk `--help` z pojedynczymi spacjami, żeby łamanie wiersza argparse nie psuło porównań."""
    with pytest.raises(SystemExit) as koniec:
        main(list(argv))
    assert koniec.value.code == 0
    return " ".join(capsys.readouterr().out.split())


def _pliki_tekstowe_pakietu():
    """Pliki, w których może stać tekst dla człowieka. Schematy XSD są wydane przez organ i nie są edytowane."""
    for sciezka in sorted(KATALOG_PAKIETU.rglob("*")):
        if not sciezka.is_file() or "schematy_xsd" in sciezka.parts:
            continue
        if sciezka.suffix not in {".py", ".md", ".html", ".js", ".css", ".sql", ".txt", ".toml", ".json"}:
            continue
        yield sciezka, sciezka.read_text(encoding="utf-8", errors="replace")


def _napisy_pliku(sciezka: Path, tekst: str) -> list[str]:
    """Napisy, w których może stać zakazana fraza.

    Dla .py to wartości literałów: parser łączy sąsiednie literały w jeden, więc fraza
    rozbita między nimi w kodzie jest widoczna dopiero tutaj. Stałe części f-napisów
    (`ast.JoinedStr`) są węzłami `ast.Constant`, więc `ast.walk` je obejmuje. Komentarze
    do tego nie należą. Pozostałe pliki (.md, .html, .sql) sprawdzamy surowym tekstem.
    """
    if sciezka.suffix != ".py":
        return [tekst]
    return [
        wezel.value
        for wezel in ast.walk(ast.parse(tekst))
        if isinstance(wezel, ast.Constant) and isinstance(wezel.value, str)
    ]


@functools.lru_cache(maxsize=None)
def _napisy_pakietu() -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Dla każdego pliku tekstowego pakietu napisy, w których szukamy zakazanych fraz."""
    return tuple(
        (str(sciezka.relative_to(KATALOG_PAKIETU)), tuple(_napisy_pliku(sciezka, tekst)))
        for sciezka, tekst in _pliki_tekstowe_pakietu()
    )


# --- pomoc CLI (--help) ------------------------------------------------------


def test_pomoc_vies_cytuje_pkt_1(capsys):
    tekst = _pomoc(capsys, "kontrahenci", "--help")

    assert VIES_PKT_1 in tekst
    assert "art. 42 ust. 1 pkt 3" not in tekst


def test_pomoc_pit_4r_cytuje_oba_ustepy(capsys):
    tekst = _pomoc(capsys, "place", "--help")

    assert PIT_4R_USTEPY in tekst


def test_pomoc_usluga_budowlana_cytuje_art_19a(capsys):
    tekst = _pomoc(capsys, "faktury", "cykliczne", "dodaj", "--help")

    assert USLUGA_BUDOWLANA in tekst
    assert "art. 28" not in tekst


def test_pomoc_spisu_cytuje_rozporzadzenie(capsys):
    tekst = _pomoc(capsys, "kpir", "remanent", "--help")
    tekst_koncowy = _pomoc(capsys, "kpir", "remanent-koncowy", "--help")

    assert SPIS_ZAWARTOSC in tekst
    assert SPIS_KONIEC_ROKU in tekst_koncowy


def test_pomoc_zasilku_cytuje_art_34_i_61(capsys):
    tekst_zasilku = _pomoc(capsys, "place", "--help")
    tekst_dodaj = _pomoc(capsys, "place", "zasilek-zus", "dodaj", "--help")

    assert ZASILEK_LICZBA_UBEZPIECZONYCH in tekst_zasilku
    assert ZASILEK_DZIECKO_CHORE in tekst_dodaj
    assert "dziecko_niepelnosprawne_2a" in tekst_dodaj


# --- teksty renderowane przez usługi i klientów ------------------------------


def test_komunikat_vies_cytuje_pkt_1_po_odpowiedzi_i_po_bledzie():
    nieważny = WynikVies(kod_panstwa="DE", vat="123456789", wazny=False, data_sprawdzenia="2026-12-16")
    awaria = WynikVies(kod_panstwa="DE", vat="123456789", wazny=None, blad="timeout")

    assert VIES_PKT_1 in nieważny.komunikat
    assert VIES_PKT_1 in awaria.komunikat


def test_termin_pit_4_cytuje_ustepy_zaliczek():
    termin = terminarz_model.termin_pit4("2026-03")

    assert PIT_4_USTEPY in termin.opis


def test_odmowa_pit_4r_za_rok_nieskonczony_cytuje_oba_ustepy():
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.zbuduj_pit4r(None, None, rok=2026, dzisiaj=date(2026, 12, 16))  # type: ignore[arg-type]

    assert PIT_4R_USTEPY in str(blad.value)


def test_odmowa_progu_skali_cytuje_art_32_ust_2_pkt_1_i_2():
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place._sprawdz_progi(
            przychod=Decimal("120001"),
            podstawa_er=Decimal("0"),
            prog_skali=Decimal("120000"),
            ograniczenie_roczne=Decimal("1000000"),
            rok=2026,
        )

    assert PROG_SKALI_ZALICZKI in str(blad.value)


def test_opis_grupy_05_11_cytuje_podstawe_wykazu():
    assert OPIS_OSOBY_WSPOLPRACUJACEJ in kody_tytulu.opis("051100")


def test_brak_fp_stawki_wskazuje_konstytucje_zamiast_zgadywanego_terminu():
    assert FP_BEZ_TERMINU_Z_USTAWY in rejestr_regul.opis_brakow(("fp_stawka",))


def test_odmowa_spisu_bez_pozycji_cytuje_par_21_ust_2():
    with pytest.raises(NieprawidloweDaneError) as blad:
        zbierz_spis([], spis_pusty=False)

    assert SPIS_ZAWARTOSC in str(blad.value)


# --- zero trafień błędnych jednostek w pakiecie ------------------------------


@pytest.mark.parametrize("zakazana", ZAKAZANE_FRAZY)
def test_zakazane_frazy_nie_wystepuja_w_pakiecie(zakazana):
    trafienia = [
        plik
        for plik, napisy in _napisy_pakietu()
        if any(zakazana in napis or zakazana in " ".join(napis.split()) for napis in napisy)
    ]

    assert trafienia == []


def test_odmowa_remanentu_koncowego_bez_pozycji_cytuje_par_21_ust_2(tmp_path, capsys):
    """Brak --pozycja i --spis-pusty to odmowa z jednostką § 21 ust. 2, nie z art. 24 ust. 2 przy spisie.

    Odmowa pada przed zapisem, więc wystarczy zwykła spółka JDG bez danych w bazie.
    """
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie podmiotu jdg"),
        nip=NIP_TESTOWY,
        nazwa="Testowy Podmiot",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="jdg",
    )
    capsys.readouterr()

    kod = main([
        "--config", str(wynik.plik_config),
        "kpir", "remanent-koncowy", "--rok", "2026", "--data", "2026-12-31", "--wartosc", "0",
    ])

    wydruk = " ".join(capsys.readouterr().out.split())
    assert kod == 1
    assert "BŁĄD: podaj --pozycja (co najmniej raz) albo --spis-pusty." in wydruk
    assert SPIS_ZAWARTOSC in wydruk
    assert "art. 24 ust. 2 ustawy o PIT: spis" not in wydruk


def test_poz_199_tylko_w_zdaniach_o_wygasnieciu():
    """Tekst jednolity ustawy o systemie ubezpieczeń społecznych to poz. 1474; poz. 199 wygasł 8.11.2026.

    Wiersz z „poz. 199” bez słowa „wygasł” to cytat wygasłego tekstu. Schematy XSD
    pomijamy: `poz. 199` tam to pozycja formularza PIT-36, nie akt prawny.
    """
    bledne = []
    for sciezka, tekst in _pliki_tekstowe_pakietu():
        for numer, linia in enumerate(tekst.split("\n"), start=1):
            if POZ_199.search(linia) and "wygasł" not in linia:
                bledne.append(f"{sciezka.relative_to(KATALOG_PAKIETU)}:{numer}")

    assert bledne == []
