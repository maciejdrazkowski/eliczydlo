"""Opis losu: wczytanie pliku, kompletność względem starego schematu i funkcje SQL `grosze` i `kwota_tekst`."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.przeniesienie import budowa, gotowosc, zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.przeniesienie.opis import (
    OpisModulu,
    TypKolumny,
    sprawdz_kompletnosc,
    wczytaj,
    wczytaj_gotowe,
    zarejestruj,
)

# Wzór z drugą kontrolą dla podstawy: dziewięć kolumn, dane fikcyjne.
OPIS = """
[[tabela]]
stara = "ekwiwalent_urlopu_listy"
nowe = ["lista_plac_ekwiwalent"]
klucz = ["id"]
odtworzenie = \"\"\"SELECT e.id, e.lista_plac_id, e.umowa_placowa_id, e.dni,
  kwota_tekst(e.podstawa_gr) AS podstawa_miesieczna, e.wspolczynnik, kwota_tekst(e.w_tym_kwota_gr) AS kwota, e.utworzono
  FROM lista_plac_ekwiwalent e\"\"\"
[tabela.kolumny]
id = "CALKOWITA"
lista_plac_id = "CALKOWITA"
umowa_placowa_id = "CALKOWITA"
dni = "CALKOWITA"
podstawa_miesieczna = "KWOTA"
wspolczynnik = "LICZBA"
kwota = "KWOTA"
utworzono = "CHWILA"
entity_id = "ENTITY_ID"
[tabela.chwile]
utworzono = "0267"

[[kontrola]]
nazwa = "ekwiwalent razem"
kolumny = ["ekwiwalent_urlopu_listy.kwota"]
stary = "SELECT SUM(grosze(kwota)) FROM ekwiwalent_urlopu_listy"
nowy = "SELECT SUM(w_tym_kwota_gr) FROM lista_plac_ekwiwalent"

[[kontrola]]
nazwa = "podstawa miesieczna"
kolumny = ["ekwiwalent_urlopu_listy.podstawa_miesieczna"]
stary = "SELECT SUM(grosze(podstawa_miesieczna)) FROM ekwiwalent_urlopu_listy"
nowy = "SELECT SUM(podstawa_gr) FROM lista_plac_ekwiwalent"

[[blokada_cofniecia]]
tabela = "faktura_sprzedazy"
warunek = "zatwierdzono IS NOT NULL"
opis = "wystawiona faktura"
"""

# Stary schemat i los fikcyjnej tabeli: dziewięć kolumn, jedno źródło.
SCHEMAT: dict[str, dict[str, str]] = {
    "ekwiwalent_urlopu_listy": {
        "id": "INTEGER",
        "lista_plac_id": "INTEGER",
        "umowa_placowa_id": "INTEGER",
        "dni": "INTEGER",
        "podstawa_miesieczna": "TEXT",
        "wspolczynnik": "TEXT",
        "kwota": "TEXT",
        "utworzono": "TEXT",
        "entity_id": "TEXT",
    }
}
LOS: dict[str, tuple[str, ...]] = {"ekwiwalent_urlopu_listy": ("lista_plac_ekwiwalent",)}


def _wczytaj(tmp_path: Path, tekst: str) -> OpisModulu:
    plik = tmp_path / "ekwiwalent.toml"
    plik.write_text(tekst, encoding="utf-8")
    return wczytaj(plik)


def _braki(tmp_path: Path, tekst: str, los: dict[str, tuple[str, ...]] = LOS) -> tuple[str, ...]:
    return sprawdz_kompletnosc((_wczytaj(tmp_path, tekst),), SCHEMAT, los)


def test_wczytaj_typy_kolumn_i_chwile(tmp_path: Path) -> None:
    opis = _wczytaj(tmp_path, OPIS)

    tabela = opis.tabele[0]
    assert tabela.stara == "ekwiwalent_urlopu_listy"
    assert tabela.nowe == ("lista_plac_ekwiwalent",)
    assert tabela.kolumny["podstawa_miesieczna"] is TypKolumny.KWOTA
    assert tabela.chwile == {"utworzono": "0267"}
    assert [kontrola.nazwa for kontrola in opis.kontrole] == ["ekwiwalent razem", "podstawa miesieczna"]
    assert opis.blokady_cofniecia[0].tabela == "faktura_sprzedazy"


def test_wczytaj_gotowe_modul_z_historia_bez_opisu_daje_odmowe(tmp_path: Path) -> None:
    # bank ma tabele w starym programie, więc bez opisu nie wolno go przenieść. Zamiast wyjątku systemu plików jest odmowa.
    with pytest.raises(Odmowa) as blad:
        wczytaj_gotowe(tmp_path, ("bank",))

    assert blad.value.kod == "przeniesienie.opis_brak"


def test_wczytaj_gotowe_modul_bez_historii_przechodzi_bez_opisu(tmp_path: Path) -> None:
    # Nowy moduł bez odpowiednika w starym programie nie ma opisu przeniesienia i nie jest to błąd.
    assert not gotowosc.ma_stara_historie("modul_nowy")
    assert wczytaj_gotowe(tmp_path, ("modul_nowy",)) == ()


def test_wczytaj_gotowe_czyta_opis_gotowego_modulu() -> None:
    opisy = wczytaj_gotowe(budowa.OPISY_DIR, ("rdzen",))

    assert len(opisy) == 1
    assert opisy[0].tabele


def _tabele_modulu(modul: str) -> frozenset[str]:
    # Los czytam z pliku, a nie przez `gotowosc`, żeby test sprawdzał dane losu, a nie kod, który je czyta.
    wiersze = gotowosc.LOS_TABEL.read_text(encoding="utf-8").splitlines()[1:]
    kolumny = (wiersz.split("|") for wiersz in wiersze)
    return frozenset(k[0] for k in kolumny if len(k) == 5 and k[3] == modul)


def _brakujace_tabele_opisu(modul: str, opis: OpisModulu) -> frozenset[str]:
    return _tabele_modulu(modul) - {tabela.stara for tabela in opis.tabele}


def test_kazdy_gotowy_modul_z_historia_ma_opis_obejmujacy_tabele() -> None:
    # Komplet opisów dla GOTOWE: każdy gotowy moduł z tabelami w starym programie ma plik w przeniesienie/opisy,
    # a ten opis obejmuje każdą tabelę modułu z los_tabel.tsv. Sam plik nie wystarcza.
    for wpis in gotowosc.GOTOWE:
        if gotowosc.ma_stara_historie(wpis.modul):
            plik = budowa.OPISY_DIR / f"{wpis.modul}.toml"
            assert plik.is_file(), wpis.modul
            braki = _brakujace_tabele_opisu(wpis.modul, wczytaj(plik))
            assert not braki, (wpis.modul, sorted(braki))


def test_opis_pcc_obejmuje_tabele_modulu() -> None:
    # GOTOWE jest dziś puste, więc tę samą funkcją sprawdzam pcc wprost. Pusty los nie może dać zielonego wyniku.
    assert _tabele_modulu("pcc")
    assert _brakujace_tabele_opisu("pcc", wczytaj(budowa.OPISY_DIR / "pcc.toml")) == frozenset()


def test_opis_bez_tabel_modulu_pcc_daje_brak() -> None:
    # Przypadek negatywny: opis bez żadnej tabeli zostawia bez opisu każdą tabelę losu pcc.
    pusty = OpisModulu(tabele=(), kontrole=(), blokady_cofniecia=())
    assert _brakujace_tabele_opisu("pcc", pusty) == _tabele_modulu("pcc")
    assert _brakujace_tabele_opisu("pcc", pusty) == frozenset({"czynnosc_cywilnoprawna"})


def test_wczytaj_odrzuca_nieznany_typ_kolumny(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="nieznany typ NAPIS"):
        _wczytaj(tmp_path, OPIS.replace('dni = "CALKOWITA"', 'dni = "NAPIS"'))


def test_wczytaj_odrzuca_nieznane_pole(tmp_path: Path) -> None:
    # Literówka w kluczu zgubiłaby kolumnę po cichu, więc zgłasza ją wczytanie.
    with pytest.raises(ValueError, match="nieznane pola nowee"):
        _wczytaj(tmp_path, OPIS.replace('nowe = ["lista', 'nowee = ["lista'))


def test_przyklad_z_druga_kontrola_jest_kompletny(tmp_path: Path) -> None:
    assert _braki(tmp_path, OPIS) == ()


def test_bez_kontroli_podstawy_jest_jeden_brak(tmp_path: Path) -> None:
    tekst = OPIS.replace(
        '\n[[kontrola]]\nnazwa = "podstawa miesieczna"\nkolumny = ["ekwiwalent_urlopu_listy.podstawa_miesieczna"]\n'
        'stary = "SELECT SUM(grosze(podstawa_miesieczna)) FROM ekwiwalent_urlopu_listy"\n'
        'nowy = "SELECT SUM(podstawa_gr) FROM lista_plac_ekwiwalent"\n',
        "",
    )
    braki = _braki(tmp_path, tekst)
    assert len(braki) == 1
    assert "podstawa_miesieczna" in braki[0]


def test_bez_wpisu_kwoty_jest_jeden_brak(tmp_path: Path) -> None:
    tekst = OPIS.replace("\nkwota = \"KWOTA\"\n", "\n")
    braki = _braki(tmp_path, tekst)
    assert len(braki) == 1
    assert "ekwiwalent_urlopu_listy.kwota" in braki[0]


def test_nowe_inne_niz_w_losie_jest_jeden_brak(tmp_path: Path) -> None:
    tekst = OPIS.replace('nowe = ["lista_plac_ekwiwalent"]', 'nowe = ["inna_tabela"]')
    braki = _braki(tmp_path, tekst)
    assert len(braki) == 1
    assert "inna_tabela" in braki[0]


def test_odtworzenie_z_kilku_zrodel_bez_przeniesienie_id_jest_jeden_brak(tmp_path: Path) -> None:
    # Tabela próbna: druga stara tabela też wpada do `lista_plac_ekwiwalent`, więc wiersze trzeba wiązać przez mapę id.
    los = {**LOS, "inna_stara": ("lista_plac_ekwiwalent",)}
    braki = _braki(tmp_path, OPIS, los)
    assert len(braki) == 1
    assert "przeniesienie_id" in braki[0]


def test_odtworzenie_z_kilku_zrodel_z_przeniesienie_id_jest_kompletny(tmp_path: Path) -> None:
    los = {**LOS, "inna_stara": ("lista_plac_ekwiwalent",)}
    tekst = OPIS.replace(
        "FROM lista_plac_ekwiwalent e",
        "FROM lista_plac_ekwiwalent e JOIN przeniesienie_id p ON p.nowe_id = e.id",
    )
    assert _braki(tmp_path, tekst, los) == ()


def test_kwota_tekst_w_sql_daje_dwa_miejsca_po_kropce() -> None:
    conn = sqlite3.connect(":memory:")
    zarejestruj(conn)
    wynik = [conn.execute("SELECT kwota_tekst(?)", (grosze,)).fetchone()[0] for grosze in (-6900, -50, 0, 500)]
    assert wynik == ["-69.00", "-0.50", "0.00", "5.00"]
    assert conn.execute("SELECT kwota_tekst(NULL)").fetchone()[0] is None
    conn.close()


def test_grosze_w_sql_zamienia_napis_na_grosze() -> None:
    conn = sqlite3.connect(":memory:")
    zarejestruj(conn)
    assert conn.execute("SELECT grosze('500')").fetchone()[0] == 50000
    assert conn.execute("SELECT grosze(NULL)").fetchone()[0] is None
    conn.close()


OPISY_PLIKI = tuple(sorted(budowa.OPISY_DIR.glob("*.toml")))

# Kolumny opisu, których odtworzenie nie zwraca, mają powód w `nieodtworzone` tabeli w opisie. Ten sam zapis czyta dowód,
# więc test nie trzyma osobnej listy. Kolumny ENTITY_ID pomija reguła typu: pilnuje ich `budowa._przeglad_entity`.


def _schemat_z_pliku() -> dict[str, dict[str, str]]:
    # Czyta `stary_schemat.tsv` tak jak `zrodlo`: nagłówek pomijany, wiersze migracji nie są kolumnami.
    schemat: dict[str, dict[str, str]] = {}
    for linia in zrodlo.STARY_SCHEMAT.read_text(encoding="utf-8").splitlines()[1:]:
        tabela, kolumna, typ = linia.split("|")
        if tabela != zrodlo.ZNACZNIK_MIGRACJI:
            schemat.setdefault(tabela, {})[kolumna] = typ
    return schemat


def _los_z_pliku() -> dict[str, tuple[str, ...]]:
    # Kolumna `nowe` to lista po przecinku, bo jedna stara tabela może trafić do kilku nowych. Czytam plik, a nie moduł.
    los: dict[str, tuple[str, ...]] = {}
    for wiersz in gotowosc.LOS_TABEL.read_text(encoding="utf-8").splitlines()[1:]:
        stara, _los, nowe, _modul, _powod = wiersz.split("|")
        los[stara] = tuple(nowe.split(","))
    return los


def test_sa_opisy_do_sprawdzenia() -> None:
    # Pusta lista opisów zrobiłaby testy parametryzowane zielonymi bez sprawdzenia czegokolwiek.
    assert OPISY_PLIKI


@pytest.mark.parametrize("plik", OPISY_PLIKI, ids=lambda p: p.name)
def test_opis_modulu_ma_los_kazdej_kolumny_jego_tabel(plik: Path) -> None:
    # Schemat zawężam do tabel tego opisu, bo tabele bez opisu pilnuje inny test. Los idzie cały, bo liczy źródła nowych tabel.
    opis = wczytaj(plik)
    tabele = {tabela.stara for tabela in opis.tabele}
    schemat = {stara: kolumny for stara, kolumny in _schemat_z_pliku().items() if stara in tabele}
    assert sprawdz_kompletnosc((opis,), schemat, _los_z_pliku()) == ()


def test_kazda_kolumna_opisu_jest_zwracana_przez_odtworzenie_albo_ma_powod(tmp_path: Path) -> None:
    # Pusta, zmigrowana baza: odtworzenie musi się wykonać i podać nazwy kolumn, nawet bez wierszy.
    nowa = otworz(tmp_path / "nowa.sqlite")
    try:
        migruj(nowa, teraz=Zegar(datetime(2027, 1, 2, 8, 0, tzinfo=UTC)).teraz())
        zarejestruj(nowa)
        bledy: list[str] = []
        for plik in OPISY_PLIKI:
            for tabela in wczytaj(plik).tabele:
                zwracane = {opis[0] for opis in nowa.execute(tabela.odtworzenie).description}
                for kolumna, typ in tabela.kolumny.items():
                    if typ is TypKolumny.ENTITY_ID:
                        # Obcy podmiot odmawia `budowa._przeglad_entity` przed ładowaniem, a dowód tej kolumny nie porównuje.
                        continue
                    if kolumna in zwracane and kolumna in tabela.nieodtworzone:
                        bledy.append(f"{tabela.stara}.{kolumna}: odtworzenie ją zwraca, powód w nieodtworzone jest zbędny")
                    elif kolumna not in zwracane and kolumna not in tabela.nieodtworzone:
                        bledy.append(f"{tabela.stara}.{kolumna}: odtworzenie jej nie zwraca i brak powodu")
    finally:
        nowa.close()
    assert not bledy, "\n".join(bledy)
