"""Warunki gotowości modułu Z1 do Z7 i polecenie `zamkniecie`.

Źródła (przykłady, opisy, losy, firmy, rozstrzygnięcia) są w katalogu tymczasowym, więc wynik
nie zależy od tego, który moduł akurat ma dane w repozytorium.
"""

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

import porownanie.__main__ as wejscie
import porownanie.rozstrzygniecia as rozstrzygniecia
import porownanie.zamkniecie as zamkniecie
from porownanie.model import Obserwacja, Przypadek, Rodzaj, Roznica
from porownanie.zapis import zapisz

OPIS_ORDYNACJI = """\
[[tabela]]
stara = "decyzja_organu"
nowe = ["decyzja_organu"]
klucz = ["id"]
odtworzenie = "SELECT id, kwota FROM decyzja_organu"
[tabela.kolumny]
id = "CALKOWITA"
kwota = "KWOTA"

[[kontrola]]
nazwa = "razem"
kolumny = ["decyzja_organu.kwota"]
stary = "SELECT SUM(kwota) FROM decyzja_organu"
nowy = "SELECT SUM(kwota) FROM decyzja_organu"

[[blokada_cofniecia]]
tabela = "decyzja_organu"
warunek = "id IS NOT NULL"
opis = "wydana decyzja"
"""

OPIS_BEZ_KONTROLI = """\
[[tabela]]
stara = "decyzja_organu"
nowe = ["decyzja_organu"]
klucz = ["id"]
odtworzenie = "SELECT id, kwota FROM decyzja_organu"
[tabela.kolumny]
id = "CALKOWITA"
kwota = "KWOTA"

[[blokada_cofniecia]]
tabela = "decyzja_organu"
warunek = "id IS NOT NULL"
opis = "wydana decyzja"
"""


NAGLOWEK_FUNKCJI = "stare\tokno\tstrona\tnowe\tdowod\tmodul\n"
NAGLOWEK_POLECEN = "stare\tnowe\tpowod\tmodul\n"
OPIS_PLIKOW_BEZ_PLIKOW = 'brak_plikow = "Pisma składa użytkownik sam."\n'


@pytest.fixture
def zrodla(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    przyklady = tmp_path / "przyklady"
    opisy = tmp_path / "opisy"
    firmy = tmp_path / "firmy"
    rozstrzygniete = tmp_path / "rozstrzygniecia"
    for katalog in (przyklady, opisy, firmy, rozstrzygniete):
        katalog.mkdir()
    los = tmp_path / "los_tabel.tsv"
    los.write_text("stara|los|nowa|modul|powod\ndecyzja_organu|zostaje|decyzja_organu|ordynacja|x\n", encoding="utf-8")
    wynik = tmp_path / "wynik"
    wynik.mkdir()
    funkcje = tmp_path / "funkcje_przeniesienia.tsv"
    funkcje.write_text(NAGLOWEK_FUNKCJI, encoding="utf-8")
    polecenia = tmp_path / "polecenia_cli.tsv"
    polecenia.write_text(NAGLOWEK_POLECEN, encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    urzedowe = tmp_path / "pliki_urzedowe"
    urzedowe.mkdir()
    schematy = tmp_path / "moduly"
    schematy.mkdir()
    wspolne = tmp_path / "wspolne"
    wspolne.mkdir()

    monkeypatch.setattr(zamkniecie, "PRZYKLADY", przyklady)
    monkeypatch.setattr(zamkniecie, "OPISY", opisy)
    monkeypatch.setattr(zamkniecie, "FIRMY", firmy)
    monkeypatch.setattr(zamkniecie, "LOS_TABEL", los)
    monkeypatch.setattr(zamkniecie, "wczytaj_modul", lambda modul: ())
    monkeypatch.setattr(rozstrzygniecia, "KATALOG", rozstrzygniete)
    monkeypatch.setattr(zamkniecie, "SPIS_FUNKCJI", funkcje)
    monkeypatch.setattr(zamkniecie, "SPIS_POLECEN", polecenia)
    monkeypatch.setattr(zamkniecie, "REPO", repo)
    monkeypatch.setattr(zamkniecie, "PLIKI_URZEDOWE", urzedowe)
    monkeypatch.setattr(zamkniecie, "MODULY_KODU", schematy)
    monkeypatch.setattr(zamkniecie, "SCHEMATY_WSPOLNE", wspolne)
    return SimpleNamespace(
        przyklady=przyklady,
        opisy=opisy,
        firmy=firmy,
        wynik=wynik,
        funkcje=funkcje,
        polecenia=polecenia,
        urzedowe=urzedowe,
    )


def _przypadek(id: str) -> Przypadek:
    return Przypadek(
        id=id,
        modul="ordynacja",
        na_dzien=date(2027, 3, 31),
        cechy=("JDG", "KPIR", "SKALA", "CZYNNY"),
        dane=(),
        brak=(),
        pola=("kwota",),
    )


def _regula(przyklady: Path, nazwa: str, modul: str = "ordynacja") -> None:
    katalog = przyklady / modul / nazwa
    katalog.mkdir(parents=True)
    (katalog / "opis.toml").write_text('pytanie = "pytanie"\n', encoding="utf-8")


def _opis_z_zdarzeniem_w_firmie(zrodla: SimpleNamespace) -> None:
    (zrodla.opisy / "ordynacja.toml").write_text(OPIS_ORDYNACJI, encoding="utf-8")
    (zrodla.firmy / "F01").mkdir()
    (zrodla.firmy / "F01" / "ordynacja.toml").write_text("[[zdarzenie]]\nnr = 1\n", encoding="utf-8")


def test_z1_wymaga_przykladu_dla_kazdej_reguly(zrodla: SimpleNamespace) -> None:
    _regula(zrodla.przyklady, "regula_a")
    _regula(zrodla.przyklady, "regula_b")
    zapisz(zrodla.wynik / "przypadki.json", (_przypadek("przyklad:ordynacja/regula_a/001"),))

    braki = zamkniecie.sprawdz_modul("ordynacja", zrodla.wynik)

    assert "Z1: reguła regula_b nie ma przykładu ze sprawdzeniem" in braki
    assert not any("regula_a" in brak for brak in braki if brak.startswith("Z1"))


def test_z1_bez_pliku_przypadkow_jest_brakiem(zrodla: SimpleNamespace) -> None:
    _regula(zrodla.przyklady, "regula_a")

    assert "Z1: brak przypadki.json w katalogu wykonania" in zamkniecie.sprawdz_modul("ordynacja", zrodla.wynik)


def test_z2_roznica_bez_rozstrzygniecia_jest_brakiem(zrodla: SimpleNamespace) -> None:
    roznica = Roznica(
        przypadek="przyklad:ordynacja/regula_a/001",
        pole="kwota",
        stary=Obserwacja("kwota", Rodzaj.KWOTA, "286.00"),
        nowy=Obserwacja("kwota", Rodzaj.KWOTA, "285.00"),
    )
    zapisz(zrodla.wynik / "roznice.json", (roznica,))

    braki = zamkniecie.sprawdz_modul("ordynacja", zrodla.wynik)

    assert "Z2: różnica przyklad:ordynacja/regula_a/001 kwota bez rozstrzygnięcia" in braki


def test_z3_stara_tabela_bez_opisu_jest_brakiem(zrodla: SimpleNamespace) -> None:
    # Opis zna tylko tabelę `inna`, a los_tabel.tsv wymienia `decyzja_organu`.
    (zrodla.opisy / "ordynacja.toml").write_text(
        OPIS_BEZ_KONTROLI.replace('stara = "decyzja_organu"', 'stara = "inna"'), encoding="utf-8"
    )
    (zrodla.firmy / "F01").mkdir()
    (zrodla.firmy / "F01" / "ordynacja.toml").write_text("[[zdarzenie]]\nnr = 1\n", encoding="utf-8")

    braki = zamkniecie.sprawdz_modul("ordynacja", zrodla.wynik)

    assert "Z3: stara tabela decyzja_organu bez opisu" in braki


def test_z3_bez_opisu_modulu_jest_brakiem(zrodla: SimpleNamespace) -> None:
    assert "Z3: brak opisu opisy/ordynacja.toml" in zamkniecie.sprawdz_modul("ordynacja", zrodla.wynik)


def test_z3_bez_danych_w_firmie_jest_brakiem(zrodla: SimpleNamespace) -> None:
    (zrodla.opisy / "ordynacja.toml").write_text(OPIS_ORDYNACJI, encoding="utf-8")

    braki = zamkniecie.sprawdz_modul("ordynacja", zrodla.wynik)

    assert "Z3: brak niepustych zdarzeń albo pytań w fikcyjnych firmach" in braki


def test_z4_kwota_poza_kontrola_jest_brakiem(zrodla: SimpleNamespace) -> None:
    (zrodla.opisy / "ordynacja.toml").write_text(OPIS_BEZ_KONTROLI, encoding="utf-8")

    braki = zamkniecie.sprawdz_modul("ordynacja", zrodla.wynik)

    assert "Z4: kwota decyzja_organu.kwota nie stoi w żadnej kontroli" in braki


def test_z4_kwota_w_kontroli_nie_daje_braku(zrodla: SimpleNamespace) -> None:
    _opis_z_zdarzeniem_w_firmie(zrodla)

    assert not any(brak.startswith("Z4") for brak in zamkniecie.sprawdz_modul("ordynacja", zrodla.wynik))


def _komplet_pit(zrodla: SimpleNamespace) -> None:
    """Dane, przy których Z1 do Z7 przechodzą dla `pit`: przykład, opis, firma, spis i opis plików."""
    _regula(zrodla.przyklady, "regula_a", "pit")
    zapisz(zrodla.wynik / "przypadki.json", (_przypadek("przyklad:pit/regula_a/001"),))
    zapisz(zrodla.wynik / "roznice.json", ())
    (zrodla.opisy / "pit.toml").write_text(OPIS_ORDYNACJI, encoding="utf-8")
    (zrodla.firmy / "F01").mkdir()
    (zrodla.firmy / "F01" / "pit.toml").write_text("[[zdarzenie]]\nnr = 1\n", encoding="utf-8")
    zrodla.polecenia.write_text(f"{NAGLOWEK_POLECEN}polecenie:ksef pull\t\tpowod\tpit\n", encoding="utf-8")
    (zrodla.urzedowe / "pit").mkdir()
    (zrodla.urzedowe / "pit" / "opis.toml").write_text(OPIS_PLIKOW_BEZ_PLIKOW, encoding="utf-8")


def test_z5_bez_wiersza_modulu_jest_brakiem(zrodla: SimpleNamespace) -> None:
    assert "Z5: spis nie ma ani jednej starej operacji modułu" in zamkniecie.sprawdz_modul(
        "pit", zrodla.wynik
    )


def test_z6_bez_opisu_plikow_urzedowych_jest_brakiem(zrodla: SimpleNamespace) -> None:
    assert "Z6: brak opisu pliki_urzedowe/pit/opis.toml" in zamkniecie.sprawdz_modul("pit", zrodla.wynik)


@pytest.mark.parametrize(
    ("tresc_spisu", "oczekiwany"),
    [
        pytest.param("stare\tnowe\n", "zły nagłówek", id="naglowek"),
        pytest.param(f"{NAGLOWEK_POLECEN}polecenie:x\t\tpowod\txyz\n", "nieznany moduł xyz", id="modul"),
    ],
)
def test_zly_spis_daje_z5_a_pozostale_warunki_zostaja(
    zrodla: SimpleNamespace, tresc_spisu: str, oczekiwany: str
) -> None:
    _komplet_pit(zrodla)
    zrodla.polecenia.write_text(tresc_spisu, encoding="utf-8")
    (zrodla.opisy / "pit.toml").write_text(OPIS_ORDYNACJI.split("[[blokada_cofniecia]]")[0], encoding="utf-8")

    braki = zamkniecie.sprawdz_modul("pit", zrodla.wynik)

    assert any(brak.startswith("Z5: nie da się odczytać dowodu: ") and oczekiwany in brak for brak in braki)
    assert "Z7: brak [[blokada_cofniecia]] w opisie modułu" in braki


def test_z7_bez_blokady_cofniecia_jest_brakiem(zrodla: SimpleNamespace) -> None:
    (zrodla.opisy / "ordynacja.toml").write_text(
        OPIS_BEZ_KONTROLI.split("[[blokada_cofniecia]]")[0], encoding="utf-8"
    )

    assert "Z7: brak [[blokada_cofniecia]] w opisie modułu" in zamkniecie.sprawdz_modul(
        "ordynacja", zrodla.wynik
    )


def test_ordynacja_bez_dowodow_pozostaje_niegotowa(zrodla: SimpleNamespace) -> None:
    _opis_z_zdarzeniem_w_firmie(zrodla)
    _regula(zrodla.przyklady, "regula_a")
    zapisz(zrodla.wynik / "przypadki.json", (_przypadek("przyklad:ordynacja/regula_a/001"),))

    braki = zamkniecie.sprawdz_modul("ordynacja", zrodla.wynik)

    assert braki
    assert any(brak.startswith("Z5:") for brak in braki)


def test_nieznany_modul_to_blad_wejscia(zrodla: SimpleNamespace) -> None:
    with pytest.raises(ValueError, match="nieznany moduł nieistniejacy"):
        zamkniecie.sprawdz_modul("nieistniejacy", zrodla.wynik)


def test_polecenie_zamkniecie_daje_kod_1_i_nazwe_zlamanego_warunku(
    zrodla: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(zamkniecie, "WARUNKI", (("Z4", lambda modul, katalog: ("kwota x.y nie stoi w żadnej kontroli",)),))

    assert wejscie.main(["zamkniecie", "--modul", "ordynacja", "--katalog", str(zrodla.wynik)]) == 1

    wyjscie = capsys.readouterr().out
    assert "Z4: kwota x.y nie stoi w żadnej kontroli" in wyjscie
    assert "nie jest gotowy" in wyjscie
    assert zamkniecie.Z8_OPIS in wyjscie


@pytest.mark.parametrize("nazwa", ["Z1", "Z2", "Z3", "Z4", "Z5", "Z6", "Z7"])
def test_kazdy_warunek_z_osobna_nazwa_w_wyniku(
    zrodla: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, nazwa: str
) -> None:
    def zlamany(modul: str, katalog: Path) -> tuple[str, ...]:
        return (f"zlamany {nazwa}",)

    monkeypatch.setattr(zamkniecie, "WARUNKI", tuple((n, zlamany if n == nazwa else (lambda m, k: ())) for n in ("Z1", "Z2", "Z3", "Z4", "Z5", "Z6", "Z7")))

    assert zamkniecie.sprawdz_modul("ordynacja", zrodla.wynik) == (f"{nazwa}: zlamany {nazwa}",)


def test_zestaw_bez_brakow_daje_kod_0(zrodla: SimpleNamespace, capsys: pytest.CaptureFixture[str]) -> None:
    _komplet_pit(zrodla)

    assert zamkniecie.sprawdz_modul("pit", zrodla.wynik) == ()
    assert wejscie.main(["zamkniecie", "--modul", "pit", "--katalog", str(zrodla.wynik)]) == 0
    assert "gotowy: Z1 do Z7 spełnione" in capsys.readouterr().out


def test_komplet_bez_wiersza_spisu_daje_kod_1_i_z5(
    zrodla: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    _komplet_pit(zrodla)
    zrodla.polecenia.write_text(NAGLOWEK_POLECEN, encoding="utf-8")

    assert wejscie.main(["zamkniecie", "--modul", "pit", "--katalog", str(zrodla.wynik)]) == 1
    assert "Z5: spis nie ma ani jednej starej operacji modułu" in capsys.readouterr().out


def test_komplet_bez_opisu_plikow_urzedowych_daje_kod_1_i_z6(
    zrodla: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    _komplet_pit(zrodla)
    (zrodla.urzedowe / "pit" / "opis.toml").unlink()

    assert wejscie.main(["zamkniecie", "--modul", "pit", "--katalog", str(zrodla.wynik)]) == 1
    assert "Z6: brak opisu pliki_urzedowe/pit/opis.toml" in capsys.readouterr().out
