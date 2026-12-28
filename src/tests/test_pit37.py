"""Krok 2.8: informacje od płatników i zestawienie PIT-37.

Kryterium:
dochód z KPiR (podatek liniowy) NIE występuje w zestawieniu PIT-37,
nawet gdy w bazie są wpisy KPiR i profil liniowy; brak kwoty to odmowa,
nie wartość domyślna."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import pit37
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import pit37 as uslugi_pit37
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, zasiej_zbieg_tytulow

_NIP_PRACODAWCY = "1111111111"
_NIP_ZUS = "5210000003"
#: Stała data "dzisiaj": test nie zależy od zegara.
_DZIS = date(2026, 10, 28)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "podatki": {"nip_pracodawcow": [_NIP_PRACODAWCY]},
        },
    )


def _dodaj(cfg, conn, **zmiany) -> int:
    pola = dict(
        kontekst=kontekst_testowy("test PIT-37"),
        rok=2026,
        rodzaj_informacji="PIT-11",
        platnik_nazwa="Pracodawca sp. z o.o.",
        platnik_nip=_NIP_PRACODAWCY,
        zrodlo=pit37.ZRODLO_STOSUNEK_PRACY,
        przychod_tekst="60 000,00",
        koszty_tekst="3 000,00",
        dochod_tekst="57 000,00",
        zaliczka_tekst="4 100,00",
        skladki_tekst="8 226,00",
        dzisiaj=_DZIS,
    )
    pola.update(zmiany)
    return uslugi_pit37.zapisz_informacje(cfg, conn, **pola)


def test_zestawienie_sumuje_per_zrodlo(cfg, conn):
    _dodaj(cfg, conn)
    _dodaj(
        cfg,
        conn,
        rodzaj_informacji="PIT-40A",
        platnik_nazwa="ZUS",
        platnik_nip=_NIP_ZUS,
        zrodlo=pit37.ZRODLO_EMERYTURA_RENTA,
        przychod_tekst="15 000,00",
        koszty_tekst="0",
        dochod_tekst="15 000,00",
        zaliczka_tekst="1 200,00",
        skladki_tekst="0",
    )
    _dodaj(
        cfg,
        conn,
        rodzaj_informacji="PIT-11A",
        platnik_nazwa="ZUS",
        platnik_nip=_NIP_ZUS,
        zrodlo=pit37.ZRODLO_INNE,
        przychod_tekst="1 000,00",
        koszty_tekst="0",
        dochod_tekst="1 000,00",
        zaliczka_tekst="120,00",
        skladki_tekst="0",
    )
    # Drugi pracodawca w tym samym źródle: inny NIP, więc to nie powtórzenie tej samej informacji.
    _dodaj(cfg, conn, platnik_nazwa="Drugi pracodawca", platnik_nip="2222222222",
           przychod_tekst="1 000,00", koszty_tekst="250,00",
           dochod_tekst="750,00", zaliczka_tekst="50,00", skladki_tekst="137,10")
    # Inny rok nie wchodzi.
    _dodaj(cfg, conn, rok=2025)

    wynik = uslugi_pit37.zestawienie(cfg, conn, 2026, dzisiaj=_DZIS)

    # Lista źródeł z zestawienia jest jawna: nowe źródło nie zmienia tego testu, dopóki nie ma go w danych.
    assert [p.zrodlo for p in wynik.pozycje] == [
        pit37.ZRODLO_STOSUNEK_PRACY,
        pit37.ZRODLO_EMERYTURA_RENTA,
        pit37.ZRODLO_INNE,
    ]
    praca, emerytura, inne = wynik.pozycje
    assert praca.liczba_informacji == 2
    assert praca.przychod == Decimal("61000.00")
    assert praca.koszty_uzyskania == Decimal("3250.00")
    assert praca.dochod == Decimal("57750.00")
    assert praca.zaliczka == Decimal("4150.00")
    assert praca.skladki_spoleczne == Decimal("8363.10")
    assert emerytura.przychod == Decimal("15000.00")
    assert inne.zaliczka == Decimal("120.00")
    assert wynik.razem_przychod == Decimal("77000.00")
    assert wynik.razem_dochody == Decimal("73750.00")
    assert wynik.razem_straty == Decimal("0")
    assert wynik.razem_zaliczka == Decimal("5470.00")


def test_dochod_z_kpir_liniowego_nie_wchodzi_do_zestawienia(cfg, conn):
    """Sedno kryterium: profil liniowy, przychód w KPiR — zestawienie
    PIT-37 zna wyłącznie informacje od płatników."""
    uslugi_podatki.zapisz_profil_podatkowy(
        cfg,
        conn,
        kontekst=kontekst_testowy("profil liniowy"),
        obowiazuje_od_tekst="2026-07-14",
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy",
        adres_urzedu="ul. Testowa 1, 80-000 Gdańsk",
    )
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"),
        kontekst=kontekst_testowy("remanent"),
    )
    uslugi_kpir.zaksieguj_przychod_i_eksportuj(
        cfg,
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        nip_kontrahenta="2222222222",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługa",
        kwota_netto=Decimal("12345.67"),
        nip_pracodawcow=[],
        nr_dowodu="FV 1/TEST",
        kontekst=kontekst_testowy("przychód KPiR"),
    )
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] >= 1

    pusty = uslugi_pit37.zestawienie(cfg, conn, 2026, dzisiaj=_DZIS)
    assert pusty.pozycje == ()
    assert pusty.razem_przychod == Decimal("0")
    assert pusty.razem_dochody == Decimal("0")
    assert pusty.razem_straty == Decimal("0")

    _dodaj(cfg, conn)
    wynik = uslugi_pit37.zestawienie(cfg, conn, 2026, dzisiaj=_DZIS)
    assert wynik.razem_przychod == Decimal("60000.00")
    assert wynik.razem_dochody == Decimal("57000.00")


def test_modul_domenowy_nie_siega_do_kpir():
    """Druga połowa kryterium, w kodzie: moduł nie importuje KPiR ani profilu podatkowego.
    Jego własny SQL czyta wyłącznie `informacja_pit`. Zbieg tytułów czyta `okres_ubezpieczenia`,
    ale przez moduł `ubezpieczenie`, więc ta tabela nie pojawia się w tym pliku."""
    import ast
    import re

    zrodlo = Path(pit37.__file__).read_text(encoding="utf-8")
    importy: list[str] = []
    for w in ast.walk(ast.parse(zrodlo)):
        if isinstance(w, ast.ImportFrom):
            # `from X import Y` może importować podmoduł Y, więc sprawdzamy X i X.Y.
            importy.append(w.module or "")
            importy += [f"{w.module or ''}.{a.name}" for a in w.names]
        elif isinstance(w, ast.Import):
            importy += [a.name for a in w.names]
    assert not [m for m in importy if "kpir" in m or "profil" in m]
    tabele = set(re.findall(r"\b(?:FROM|INTO|JOIN|UPDATE)\s+(\w+)", zrodlo))
    assert tabele == {"informacja_pit"}


@pytest.mark.parametrize(
    "pole", ["przychod_tekst", "koszty_tekst", "dochod_tekst", "zaliczka_tekst", "skladki_tekst"]
)
@pytest.mark.parametrize("wartosc", [None, "", "  "])
def test_brak_kwoty_to_odmowa_bez_zapisu(cfg, conn, pole, wartosc):
    with pytest.raises(NieprawidloweDaneError, match="Brak kwoty"):
        _dodaj(cfg, conn, **{pole: wartosc})
    assert conn.execute("SELECT COUNT(*) FROM informacja_pit").fetchone()[0] == 0


@pytest.mark.parametrize("wartosc", ["NaN", "Infinity", "1234.567", "-0,001"])
def test_kwota_bez_groszy_albo_nieskonczona_to_odmowa(cfg, conn, wartosc):
    with pytest.raises(NieprawidloweDaneError):
        _dodaj(cfg, conn, przychod_tekst=wartosc)
    assert conn.execute("SELECT COUNT(*) FROM informacja_pit").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("zmiany", "fragment"),
    [
        ({"platnik_nip": "123"}, "10 cyfr"),
        ({"platnik_nazwa": "  "}, "nazwę płatnika"),
        ({"rodzaj_informacji": "PIT-8C"}, "rodzaj informacji"),
        ({"zrodlo": "dzialalnosc"}, "źródło przychodu"),
        ({"koszty_tekst": "-1"}, "ujemna"),
        ({"przychod_tekst": "abc"}, "przychód"),
        ({"rok": 1999}, "1999"),
        ({"rok": _DZIS.year + 1}, "późniejszy niż bieżący"),
        ({"rok": 20226}, "późniejszy niż bieżący"),
    ],
)
def test_bledne_dane_to_odmowa(cfg, conn, zmiany, fragment):
    with pytest.raises(NieprawidloweDaneError, match=fragment):
        _dodaj(cfg, conn, **zmiany)
    assert conn.execute("SELECT COUNT(*) FROM informacja_pit").fetchone()[0] == 0


def test_nip_platnika_z_bledna_cyfra_kontrolna_odmawia_przed_zapisem(cfg, conn):
    """NIP 1234567890: suma z wagami 6,5,7,2,3,4,5,6,7 na pierwszych dziewięciu cyfrach to 230, a 230 mod 11 = 10,
    więc cyfra kontrolna nie może być 0. Odmowa przed zapisem, bez wiersza w rejestrze."""
    with pytest.raises(NieprawidloweDaneError, match="ma błędną cyfrę kontrolną"):
        _dodaj(cfg, conn, platnik_nip="1234567890")
    assert conn.execute("SELECT COUNT(*) FROM informacja_pit").fetchone()[0] == 0


def test_biezacy_rok_i_rok_zakonczony_przechodza(cfg, conn):
    _dodaj(cfg, conn, rok=_DZIS.year)
    _dodaj(cfg, conn, rok=_DZIS.year - 1)
    assert conn.execute("SELECT COUNT(*) FROM informacja_pit").fetchone()[0] == 2


def test_zestawienie_przyszlego_roku_to_odmowa(cfg, conn):
    with pytest.raises(NieprawidloweDaneError, match="późniejszy niż bieżący"):
        uslugi_pit37.zestawienie(cfg, conn, _DZIS.year + 1, dzisiaj=_DZIS)


def test_zlecenie_ma_zrodlo_osobno_i_nie_spelnia_warunku_pit11_z_etatu(cfg, conn):
    # Ręcznie: zlecenie 10 000,00 zł, koszty 0, dochod 10 000,00 zł, zaliczka 1 000,00 zł, bez składek.
    # Zestawienie ma to w źródle „działalność wykonywana osobiście” i nie dolicza do etatu. Przy zbiegu 05 10
    # sam PIT-11 ze zlecenia nie wystarcza: brakuje PIT-11 z umowy o pracę, więc skladnik_skali odmawia.
    zasiej_zbieg_tytulow(conn)
    _dodaj(
        cfg,
        conn,
        zrodlo=pit37.ZRODLO_DZIALALNOSC_OSOBISTA,
        platnik_nazwa="Zleceniodawca",
        platnik_nip="3333333333",
        przychod_tekst="10 000,00",
        koszty_tekst="0",
        dochod_tekst="10 000,00",
        zaliczka_tekst="1 000,00",
        skladki_tekst="0",
    )

    wynik = uslugi_pit37.zestawienie(cfg, conn, 2026, dzisiaj=_DZIS)
    assert [p.zrodlo for p in wynik.pozycje] == [pit37.ZRODLO_DZIALALNOSC_OSOBISTA]
    assert wynik.razem_dochody == Decimal("10000.00")

    with pytest.raises(PodatkiError) as blad:
        pit37.skladnik_skali(conn, 2026)
    assert blad.value.kod == "podatki.brak_pit11_umowa_o_prace"


@pytest.mark.parametrize(
    ("przychod", "koszty", "dochod"),
    [
        ("60 000,00", "3 000,00", "56 999,99"),  # za mało o grosz
        ("60 000,00", "3 000,00", "60 000,00"),  # koszty pominięte w dochodzie
        ("1 000,00", "1 500,00", "500,00"),  # strata wpisana ze złym znakiem
        ("1 000,00", "1 500,00", "0"),  # strata zaokrąglona do zera
    ],
)
def test_dochod_rozny_od_przychodu_minus_koszty_to_odmowa(cfg, conn, przychod, koszty, dochod):
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, przychod_tekst=przychod, koszty_tekst=koszty, dochod_tekst=dochod)
    komunikat = str(blad.value)
    # Komunikat podaje wszystkie trzy kwoty i wyliczoną różnicę.
    assert "zgadza się" in komunikat
    assert str(Decimal(dochod.replace(" ", "").replace(",", "."))) in komunikat
    assert conn.execute("SELECT COUNT(*) FROM informacja_pit").fetchone()[0] == 0


def test_komunikat_rozbieznosci_ma_trzy_liczby(cfg, conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, przychod_tekst="1 000,00", koszty_tekst="250,00", dochod_tekst="700,00")
    komunikat = str(blad.value)
    assert "700.00" in komunikat
    assert "1000.00" in komunikat
    assert "250.00" in komunikat
    assert "750.00" in komunikat


def test_komunikat_odmowy_mowi_jak_wpisac_strate(cfg, conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, przychod_tekst="1 000,00", koszty_tekst="1 500,00", dochod_tekst="0")
    komunikat = str(blad.value)
    assert "koszty są wyższe od przychodu" in komunikat
    assert "liczbę ujemną" in komunikat
    assert "-500,00" in komunikat


def test_rok_podatkowy_liczy_sie_od_przekazanej_daty_a_nie_z_zegara(cfg, conn):
    _dodaj(cfg, conn, rok=2027, dzisiaj=date(2027, 1, 5))
    with pytest.raises(NieprawidloweDaneError, match="późniejszy niż bieżący"):
        _dodaj(cfg, conn, rok=2027, dzisiaj=date(2026, 12, 31))
    assert uslugi_pit37.zestawienie(cfg, conn, 2027, dzisiaj=date(2027, 6, 1)).pozycje
    with pytest.raises(NieprawidloweDaneError, match="późniejszy niż bieżący"):
        uslugi_pit37.lista_informacji(cfg, conn, rok=2027, dzisiaj=date(2026, 12, 31))


def test_strata_zgodna_z_roznica_przechodzi(cfg, conn):
    """Koszty ponad przychód: dochód ujemny równy różnicy to strata
    (art. 9 ust. 2 ustawy o PIT), a nie błąd."""
    _dodaj(cfg, conn, przychod_tekst="1 000,00", koszty_tekst="1 500,00", dochod_tekst="-500,00")
    assert conn.execute("SELECT dochod FROM informacja_pit").fetchone()[0] == "-500.00"


def test_pit40a_bez_kosztow_dochod_rowny_przychodowi_przechodzi(cfg, conn):
    _dodaj(
        cfg,
        conn,
        rodzaj_informacji="PIT-40A",
        platnik_nazwa="ZUS",
        platnik_nip=_NIP_ZUS,
        zrodlo=pit37.ZRODLO_EMERYTURA_RENTA,
        przychod_tekst="15 000,00",
        koszty_tekst="0",
        dochod_tekst="15 000,00",
    )
    assert conn.execute("SELECT COUNT(*) FROM informacja_pit").fetchone()[0] == 1


def test_zestawienie_nie_kompensuje_straty_z_dochodem(cfg, conn):
    """Strata z jednego źródła nie pomniejsza dochodu z innego: sumy są
    dwie, a razem_dochody to nie różnica."""
    _dodaj(cfg, conn)  # praca: dochód 57 000,00
    _dodaj(
        cfg,
        conn,
        rodzaj_informacji="PIT-11A",
        platnik_nazwa="ZUS",
        platnik_nip=_NIP_ZUS,
        zrodlo=pit37.ZRODLO_INNE,
        przychod_tekst="1 000,00",
        koszty_tekst="1 500,00",
        dochod_tekst="-500,00",
        zaliczka_tekst="0",
        skladki_tekst="0",
    )
    wynik = uslugi_pit37.zestawienie(cfg, conn, 2026, dzisiaj=_DZIS)
    assert wynik.razem_dochody == Decimal("57000.00")
    assert wynik.razem_straty == Decimal("500.00")
    inne = wynik.pozycje[1]
    assert inne.dochod == Decimal("-500.00")
    assert not hasattr(wynik, "razem_dochod")


def test_zapis_i_usuniecie_zostawiaja_slad_w_dzienniku(cfg, conn):
    id_informacji = _dodaj(cfg, conn, platnik_nip="111-111-11-11")
    assert conn.execute(
        "SELECT platnik_nip, przychod, entity_id FROM informacja_pit WHERE id = ?",
        (id_informacji,),
    ).fetchone() == (_NIP_PRACODAWCY, "60000.00", NIP_TESTOWY)

    uslugi_pit37.usun_informacje(
        cfg, conn, id_informacji, kontekst=kontekst_testowy("usunięcie")
    )
    assert uslugi_pit37.lista_informacji(cfg, conn) == []
    operacje = [
        r[0]
        for r in conn.execute(
            "SELECT operacja FROM dziennik_zdarzen WHERE encja = 'informacja_pit' "
            "AND encja_id = ? ORDER BY id",
            (id_informacji,),
        )
    ]
    assert operacje == ["informacja_pit_zapisana", "informacja_pit_usunieta"]

    with pytest.raises(NieprawidloweDaneError, match="nic nie usunięto"):
        uslugi_pit37.usun_informacje(
            cfg, conn, id_informacji, kontekst=kontekst_testowy("drugie usunięcie")
        )


# --- wiersz poleceń ---


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        "[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = \"schtasks\"\n\n"
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _cli(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


_ARGUMENTY_DODAJ = [
    "pit37", "informacja-dodaj", "--rok", "2026", "--rodzaj", "PIT-11",
    "--platnik", "Pracodawca", "--nip", _NIP_PRACODAWCY, "--zrodlo", "stosunek_pracy",
    "--przychod", "1000,00", "--koszty", "250,00", "--dochod", "750,00",
    "--zaliczka", "90,00", "--skladki", "137,10",
]


def test_cli_dodaj_lista_zestawienie_usun(repo, capsys):
    assert _cli(repo, *_ARGUMENTY_DODAJ) == 0
    assert _cli(repo, "pit37", "lista", "--rok", "2026") == 0
    assert "Pracodawca" in capsys.readouterr().out

    assert _cli(repo, "pit37", "zestawienie", "--rok", "2026") == 0
    wyjscie = capsys.readouterr().out
    assert "stosunek pracy (informacji: 1)" in wyjscie
    assert "dochód 750,00" in wyjscie
    assert "Dochody (źródła z dochodem dodatnim): 750,00" in wyjscie
    assert "straty (źródła ze stratą): 0,00" in wyjscie

    assert _cli(repo, "pit37", "informacja-usun", "--id", "1") == 0
    assert _cli(repo, "pit37", "informacja-usun", "--id", "1") == 1
    assert "nic nie usunięto" in capsys.readouterr().out


def test_cli_zestawienie_pokazuje_dochody_i_straty_osobno(repo, capsys):
    assert _cli(repo, *_ARGUMENTY_DODAJ) == 0
    strata = [
        "pit37", "informacja-dodaj", "--rok", "2026", "--rodzaj", "PIT-11A",
        "--platnik", "ZUS", "--nip", _NIP_ZUS, "--zrodlo", "inne_zrodla",
        "--przychod", "1000,00", "--koszty", "1500,00", "--dochod", "-500,00",
        "--zaliczka", "0", "--skladki", "0",
    ]
    assert _cli(repo, *strata) == 0
    capsys.readouterr()
    assert _cli(repo, "pit37", "zestawienie", "--rok", "2026") == 0
    wyjscie = capsys.readouterr().out
    assert "Dochody (źródła z dochodem dodatnim): 750,00" in wyjscie
    assert "straty (źródła ze stratą): 500,00" in wyjscie


def test_cli_rozbiezny_dochod_to_odmowa(repo, capsys):
    argumenty = list(_ARGUMENTY_DODAJ)
    argumenty[argumenty.index("--dochod") + 1] = "700,00"
    assert _cli(repo, *argumenty) == 1
    assert "nie zgadza się" in capsys.readouterr().out


def test_cli_pusta_kwota_to_odmowa(repo, capsys):
    argumenty = list(_ARGUMENTY_DODAJ)
    argumenty[argumenty.index("--koszty") + 1] = ""
    assert _cli(repo, *argumenty) == 1
    assert "Brak kwoty „koszty uzyskania”" in capsys.readouterr().out


def test_cli_spolka_dostaje_odmowe(dwa_podmioty_jdg_i_spolka, capsys):
    kod = main(
        ["--config", str(dwa_podmioty_jdg_i_spolka.spolka.plik_config), "pit37", "lista"]
    )
    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_drugi_taki_sam_wpis_odmawia_i_nie_dubluje_dochodu(cfg, conn):
    """Drugi PIT-11 od tego samego płatnika, w tym samym źródle, za ten sam rok zsumowałby dochód
    dwa razy. Ręcznie: pierwszy wpis dochód 57 000,00 zł; drugi odmowa, zestawienie 57 000,00 zł
    (nie 114 000,00 zł). Po usunięciu starego wpisu (korekta) nowy przechodzi."""
    id_pierwszego = _dodaj(cfg, conn)
    with pytest.raises(NieprawidloweDaneError, match="już informacja PIT-11") as blad:
        _dodaj(
            cfg, conn, przychod_tekst="1 000,00", koszty_tekst="250,00", dochod_tekst="750,00",
            zaliczka_tekst="50,00", skladki_tekst="137,10",
        )
    assert f"nr {id_pierwszego})" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM informacja_pit").fetchone()[0] == 1
    assert uslugi_pit37.zestawienie(cfg, conn, 2026, dzisiaj=_DZIS).razem_dochody == Decimal("57000.00")

    pit37.usun(conn, id_pierwszego)
    _dodaj(cfg, conn)
    assert uslugi_pit37.zestawienie(cfg, conn, 2026, dzisiaj=_DZIS).razem_dochody == Decimal("57000.00")


def test_osobna_informacja_za_inny_okres_wchodzi_do_sumy_tylko_z_potwierdzeniem(cfg, conn):
    """Uwaga 5 (recenzja W44): druga informacja PIT-11 od tego samego płatnika i źródła za ten rok bywa osobnym
    dokumentem (PIT-11 na wniosek w trakcie roku, potem ponowne zatrudnienie), nie korektą. Bez potwierdzenia
    odmowa; z potwierdzeniem obie wchodzą do zestawienia PIT-37 i do składnika skali, z którego czyta PIT-36 i danina.
    Ręcznie: 57 000,00 zł + 57 000,00 zł = 114 000,00 zł dochodu; podstawa po składkach 48 774,00 zł × 2 = 97 548,00 zł;
    zaliczki 4 100 zł × 2 = 8 200 zł."""
    _dodaj(cfg, conn)
    with pytest.raises(NieprawidloweDaneError, match="osobna-za-inny-okres"):
        _dodaj(cfg, conn)
    assert conn.execute("SELECT COUNT(*) FROM informacja_pit").fetchone()[0] == 1

    _dodaj(cfg, conn, osobna_za_inny_okres=True)

    assert conn.execute("SELECT COUNT(*) FROM informacja_pit").fetchone()[0] == 2
    assert uslugi_pit37.zestawienie(cfg, conn, 2026, dzisiaj=_DZIS).razem_dochody == Decimal("114000.00")
    skladnik = pit37.skladnik_skali(conn, 2026)
    assert skladnik.podstawa == Decimal("97548.00")
    assert skladnik.zaliczki == Decimal("8200.00")
