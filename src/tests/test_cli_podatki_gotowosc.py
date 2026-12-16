"""`podatki gotowosc` z wiersza poleceń.

Polecenie odpowiada na pytanie zadawane Z WYPRZEDZENIEM: nie „policz mi
ten dzień", tylko „czy w ogóle będziesz umiał go policzyć, a jak nie, to
czego mam szukać i gdzie". Dokument 
na-2027.md` powołuje się na nie wprost, więc bez tych testów dokument
obiecywałby polecenie, którego nie ma.

Pilnowany jest przede wszystkim KOD WYJŚCIA. Wydruk czyta właściciel raz
na kilka miesięcy; kod wyjścia czyta skrypt, i to on ma szansę przypomnieć
o brakujących kwotach ZUS w listopadzie, a nie 15 lutego.

Każdy test podaje `--na-dzien` jawnie — test oparty na zegarze maszyny
przechodziłby dziś i zaczął padać 1 lutego 2028 bez żadnej zmiany w
kodzie."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.__main__ import main
from eliczydlo.podatki import rejestr_regul

#: Luty 2028 — pierwszy miesiąc roku składkowego 2027/2028.
LUTY_2028 = "2028-02-15"

#: Lipiec 2026 — dzień w pełni znany.
LIPIEC_2026 = "2026-07-01"


def test_dzien_bez_kompletu_przepisow_konczy_sie_niezerem(capsys):
    """Zero znaczyłoby dla skryptu „gotowe", a gotowe nie jest."""
    assert main(["podatki", "gotowosc", "--na-dzien", LUTY_2028]) == 1

    wydruk = capsys.readouterr().out
    assert "2028-02-15" in wydruk
    assert "ODMÓWI" in wydruk
    for klucz in rejestr_regul.brakujace(date.fromisoformat(LUTY_2028)):
        assert klucz in wydruk, f"wydruk ma nazwać brakujący klucz {klucz}"


def test_wydruk_mowi_gdzie_szukac_brakujacych_kwot(capsys):
    """Właściciel ma z tego wydruku wyjść z zadaniem, nie z niepokojem:
    komunikat ZUS i obwieszczenie Ministra Finansów to dwa różne źródła,
    ogłaszane w różnych terminach."""
    main(["podatki", "gotowosc", "--na-dzien", LUTY_2028])

    wydruk = capsys.readouterr().out
    assert "ZUS" in wydruk
    assert "Obwieszczenie" in wydruk
    assert "DO ZDOBYCIA" in wydruk


def test_dzien_w_pelni_znany_konczy_sie_zerem(capsys):
    assert main(["podatki", "gotowosc", "--na-dzien", LIPIEC_2026]) == 0

    wydruk = capsys.readouterr().out
    # Twierdzenie POZYTYWNE jest tu konieczne, nie ozdobne: niepodpięte
    # polecenie kończy się w tym CLI wypisaniem pomocy i kodem 0, więc
    # same asercje „czegoś nie ma" przechodziłyby również wtedy, gdyby
    # `podatki gotowosc` w ogóle nie istniało.
    assert "Gotowość reguł przepisowych na dzień 2026-07-01" in wydruk
    assert "ODMÓWI" not in wydruk
    assert "BRAK " not in wydruk


def test_styczen_2026_ma_pelna_wiedze_bez_brakow(capsys):
    """15.01.2026 należy do sezonu 2025/2026: podstawa minimalna 3499,50 zł jest w rejestrze,
    więc wydruk nie ma żadnego braku."""
    assert main(["podatki", "gotowosc", "--na-dzien", "2026-01-15"]) == 0

    wydruk = capsys.readouterr().out
    # Klucze punktu 1 lit. b i stawek od 2027 r. nie zaczęły obowiązywać: wydruk mówi to wprost,
    # a nie liczy je jako brak.
    assert "Wszystkie kluczy obowiązujące na ten dzień mają wartość" in wydruk
    assert "PRZED  ryczalt_stawka_pkt_1b" in wydruk
    assert "DO ZDOBYCIA" not in wydruk


def test_reguly_na_dniu_niepelnym_kieruja_do_gotowosci(capsys):
    """`podatki reguly` pokazuje, co JEST, i o brakach milczy z natury.
    Na 15.02.2028 wypisze trzy reguły zamiast sześciu — bez tego
    odesłania czytelnik nie ma jak odróżnić „tyle ich jest" od „tyle ich
    znam"."""
    assert main(["podatki", "reguly", "--na-dzien", LUTY_2028]) == 0

    wydruk = capsys.readouterr().out
    assert "niepelne-" in wydruk, "wersja zestawu ma nieść znacznik niepełnej wiedzy"
    assert "podatki gotowosc --na-dzien 2028-02-15" in wydruk


def test_reguly_na_dniu_pelnym_nie_strasza(capsys):
    assert main(["podatki", "reguly", "--na-dzien", LIPIEC_2026]) == 0

    wydruk = capsys.readouterr().out
    assert "niepelne-" not in wydruk
    assert "UWAGA" not in wydruk


@pytest.mark.parametrize(
    "dzien",
    ["2026-07-01", "2028-02-15", "2026-01-15"],
)
def test_polecenie_nie_wywala_sie_na_zadnej_dacie(dzien, capsys):
    """Regres, który naprawdę groził: gdyby brak przepisów podnosił
    surowy wyjątek, polecenie pytające WŁAŚNIE O BRAKI kończyłoby się
    tracebackiem dokładnie w dniu, w którym jest potrzebne."""
    kod = main(["podatki", "gotowosc", "--na-dzien", dzien])
    assert kod in (0, 1)
    assert f"Gotowość reguł przepisowych na dzień {dzien}" in capsys.readouterr().out
