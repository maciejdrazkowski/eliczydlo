"""Przyjęcia serwera MCP: punkty M1 do M12.

Testy idą przez prawdziwą bazę firmy w katalogu tymczasowym. Narzędzia próbne leżą w rejestrze testu.
M10 do M12 idą przez prawdziwy rejestr i prawdziwy plik zgód, więc zależą od modułów, które jeszcze powstają.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import importlib
import json
import logging
import sys
import types
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly import spis
from eliczydlo.operacje import mcp, srodowisko
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta, WynikPlik
from eliczydlo.operacje.rejestr import REJESTR, Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy, srodowisko_programu
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Okno, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.zegar import Zegar

CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
FIRMA_JDG = Firma(
    id="1",
    nazwa="Firma testowa",
    okresy=(
        OkresCech(
            okno=Okno(od=date(2026, 1, 1), do=None),
            cechy=Cechy(
                forma=Forma.JDG,
                ksiega=Ksiega.KPIR,
                opodatkowanie=Opodatkowanie.SKALA,
                vat=StatusVat.ZWOLNIONY,
            ),
        ),
    ),
)


# Narzędzia próbne rejestru testu. Każde pokrywa jedną gałąź: odczyt, odmowę, wyjątek, zapis, sieć, plik, pole poufne.
@dataclass(frozen=True, slots=True)
class PokazProbny:
    okres: Okres


@dataclass(frozen=True, slots=True)
class WynikProbny:
    tekst: str
    kwota: Decimal


def _pokaz(k: Kontekst, d: PokazProbny) -> WynikProbny:
    # Napisy z numerem faktury i stawkami, które protokół ma przenieść bez zmian
    return WynikProbny(tekst="FA/(1)/2026 i 23%/8%", kwota=Decimal("12.50"))


@dataclass(frozen=True, slots=True)
class PokazOdmowe:
    plik: str


def _odmowa(k: Kontekst, d: PokazOdmowe) -> WynikProbny:
    raise Odmowa(kod="rdzen.probna_odmowa", komunikat=f"Nie ma pliku {d.plik}.", co_dalej="Sprawdź ścieżkę.")


@dataclass(frozen=True, slots=True)
class PokazBlad:
    plik: str


def _blad(k: Kontekst, d: PokazBlad) -> WynikProbny:
    raise RuntimeError(f"tajne szczegóły {d.plik}")


@dataclass(frozen=True, slots=True)
class ZapiszProbny:
    nazwa: str


@dataclass(frozen=True, slots=True)
class ZapisanoProbny:
    zdanie: str


def _zapisz(k: Kontekst, d: ZapiszProbny) -> ZapisanoProbny:
    return ZapisanoProbny(zdanie=f"Zapisano {d.nazwa}.")


@dataclass(frozen=True, slots=True)
class WyslijProbny:
    nazwa: str


def _wyslij(k: Kontekst, d: WyslijProbny) -> ZapisanoProbny:
    return ZapisanoProbny(zdanie=f"Wysłano {d.nazwa}.")


@dataclass(frozen=True, slots=True)
class PobierzProbny:
    nazwa: str


def _pobierz(k: Kontekst, d: PobierzProbny) -> Plik:
    return Plik(nazwa="probny.txt", typ_mime="text/plain", tresc=b"x")


@dataclass(frozen=True, slots=True)
class ZapiszHaslo:
    haslo: str


def _haslo(k: Kontekst, d: ZapiszHaslo) -> ZapisanoProbny:
    return ZapisanoProbny(zdanie="Hasło zapisano.")


OPERACJE_PROBNE = (
    Operacja(
        klucz="rdzen.probna_pokaz",
        nazwa="Pokaz próbny",
        opis="Próbny odczyt do testów serwera MCP.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazProbny,
        wykonaj=_pokaz,
        pola=(PoleWejscia("okres", "Miesiąc"),),
        wynik=WynikKarta(lambda w: w.tekst),
    ),
    Operacja(
        klucz="rdzen.probna_odmowa",
        nazwa="Odmowa próbna",
        opis="Próbny odczyt, który odmawia z ścieżką w komunikacie.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazOdmowe,
        wykonaj=_odmowa,
        pola=(PoleWejscia("plik", "Plik"),),
        wynik=WynikKarta(lambda w: w.tekst),
    ),
    Operacja(
        klucz="rdzen.probna_blad",
        nazwa="Błąd próbny",
        opis="Próbny odczyt, który zgłasza wyjątek programu.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazBlad,
        wykonaj=_blad,
        pola=(PoleWejscia("plik", "Plik"),),
        wynik=WynikKarta(lambda w: w.tekst),
    ),
    Operacja(
        klucz="rdzen.probna_zapis",
        nazwa="Zapis próbny",
        opis="Próbny zapis, którego serwer MCP nie wystawia.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszProbny,
        wykonaj=_zapisz,
        pola=(PoleWejscia("nazwa", "Nazwa"),),
        wynik=WynikKarta(lambda w: w.zdanie),
        cofniecie="Cofnięcie próbne.",
    ),
    Operacja(
        klucz="rdzen.probna_wyslij",
        nazwa="Wysyłka próbna",
        opis="Próbna wysyłka, której serwer MCP nie wystawia.",
        skutek=Skutek.SIEC,
        polecenie=WyslijProbny,
        wykonaj=_wyslij,
        pola=(PoleWejscia("nazwa", "Nazwa"),),
        wynik=WynikKarta(lambda w: w.zdanie),
    ),
    Operacja(
        klucz="rdzen.probna_plik",
        nazwa="Plik próbny",
        opis="Próbny odczyt oddający plik, którego serwer MCP nie wystawia.",
        skutek=Skutek.ODCZYT,
        polecenie=PobierzProbny,
        wykonaj=_pobierz,
        pola=(PoleWejscia("nazwa", "Nazwa"),),
        wynik=WynikPlik(limit_bajtow=1000),
    ),
    Operacja(
        klucz="rdzen.probna_haslo",
        nazwa="Hasło próbne",
        opis="Próbny zapis z polem poufnym, którego serwer MCP nie wystawia.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszHaslo,
        wykonaj=_haslo,
        pola=(PoleWejscia("haslo", "Hasło", poufne=True),),
        wynik=WynikKarta(lambda w: w.zdanie),
        cofniecie="Cofnięcie próbne.",
    ),
)


def _rejestr_probny() -> Rejestr:
    modul = types.ModuleType("rdzen_probny")
    modul.OPERACJE = OPERACJE_PROBNE
    return Rejestr(moduly=(modul,))


def _srodowisko(katalog: Path) -> Srodowisko:
    return Srodowisko(
        rejestr=_rejestr_probny(),
        zegar=Zegar(staly=CHWILA),
        porty=lambda _config: Porty.zabronione(),
        nowe_id=lambda: "0" * 32,
        katalog_danych=katalog,
        baza=baza_firmy,
    )


@pytest.fixture
def firma(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Srodowisko]:
    katalog = tmp_path / "f"
    katalog.mkdir()
    config = katalog / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    conn = otworz(baza_firmy(config))
    try:
        migruj(conn, teraz=CHWILA)
    finally:
        conn.close()
    monkeypatch.setattr(srodowisko, "wczytaj_firme", lambda _conn: FIRMA_JDG)
    monkeypatch.setattr(srodowisko.zbior, "wczytaj", lambda: None)
    monkeypatch.setattr(spis, "zrodla_zobowiazan", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_terminow", lambda: (), raising=False)
    return config, _srodowisko(tmp_path)


def _zgody(tmp_path: Path, wiersze: tuple[tuple[str, str, str], ...]) -> Path:
    plik = tmp_path / "narzedzia_mcp.tsv"
    linie = ["klucz\tdostep\tpowod", *(f"{klucz}\t{dostep}\t{powod}" for klucz, dostep, powod in wiersze)]
    plik.write_text("\n".join(linie) + "\n", encoding="utf-8")
    return plik


@pytest.fixture
def zgody_probne(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    plik = _zgody(
        tmp_path,
        (
            ("rdzen.probna_pokaz", "tak", ""),
            ("rdzen.probna_odmowa", "tak", ""),
            ("rdzen.probna_blad", "tak", ""),
        ),
    )
    monkeypatch.setattr(mcp, "PLIK_ZGOD", plik)
    return plik


# M1: operacja ODCZYT bez wiersza zgody nie jest na liście, a spis zgód jest czerwony
def test_m1_odczyt_bez_wiersza_zgody_nie_jest_wystawiony(firma: tuple[Path, Srodowisko], tmp_path: Path) -> None:
    _, sr = firma
    zgody = _zgody(tmp_path, (("rdzen.probna_pokaz", "tak", ""),))
    assert {op.klucz for op in mcp.narzedzia(sr.rejestr, zgody)} == {"rdzen.probna_pokaz"}
    assert "rdzen.probna_odmowa: operacja odczytu nie ma wiersza zgody" in mcp.sprawdz_zgody(sr.rejestr, zgody)


# M2: zgoda `tak` dla operacji ZAPIS, SIEC, WynikPlik i pola poufnego jest odrzucona przy liście i przy wykonaniu
@pytest.mark.parametrize(
    "klucz",
    ["rdzen.probna_zapis", "rdzen.probna_wyslij", "rdzen.probna_plik", "rdzen.probna_haslo"],
)
def test_m2_zgoda_tak_dla_zapisu_sieci_pliku_i_hasla_odrzucona(
    firma: tuple[Path, Srodowisko], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, klucz: str
) -> None:
    config, sr = firma
    zgody = _zgody(tmp_path, ((klucz, "tak", ""), ("rdzen.probna_pokaz", "tak", "")))
    monkeypatch.setattr(mcp, "PLIK_ZGOD", zgody)
    assert klucz not in {op.klucz for op in mcp.narzedzia(sr.rejestr, zgody)}
    with pytest.raises(mcp.BladNarzedzia) as blad:
        mcp.wykonaj_narzedzie(klucz.replace(".", "_"), "{}", config=config, sr=sr)
    assert blad.value.tekst.startswith("operacje.mcp_nieznane:")


# M3: wynik z numerem `FA/(1)/2026` i stawkami `23%/8%` zostaje bez zmian
def test_m3_wynik_zachowuje_numery_i_stawki(firma: tuple[Path, Srodowisko], zgody_probne: Path) -> None:
    config, sr = firma
    wynik = mcp.wykonaj_narzedzie("rdzen_probna_pokaz", '{"okres": "2026-12"}', config=config, sr=sr)
    assert json.loads(wynik) == {"tekst": "FA/(1)/2026 i 23%/8%", "kwota": "12.50"}


# M4: odmowa z tekstem `/srv/f/dane/x.db` i korzeniem `/srv/f` zamienia ścieżkę na znacznik
def test_m4_odmowa_zamienia_sciezke_z_korzenia_configu(firma: tuple[Path, Srodowisko], zgody_probne: Path) -> None:
    config, sr = firma
    plik = config.parent / "dane" / "x.db"
    with pytest.raises(mcp.BladNarzedzia) as blad:
        mcp.wykonaj_narzedzie("rdzen_probna_odmowa", json.dumps({"plik": str(plik)}), config=config, sr=sr)
    assert blad.value.tekst == "rdzen.probna_odmowa: Nie ma pliku <ścieżka>. Sprawdź ścieżkę."


# M5: nieznane narzędzie daje `operacje.mcp_nieznane` z listą do wyboru
def test_m5_nieznane_narzedzie(firma: tuple[Path, Srodowisko], zgody_probne: Path) -> None:
    config, sr = firma
    with pytest.raises(mcp.BladNarzedzia) as blad:
        mcp.wykonaj_narzedzie("nie_ma_takiego", "{}", config=config, sr=sr)
    assert blad.value.tekst == "operacje.mcp_nieznane: Nie ma takiego narzędzia. Wybierz narzędzie z listy."


# M6: brak argumentu, nadmiarowy argument i zły miesiąc dają odmowę z nazwą pola
@pytest.mark.parametrize(
    ("argumenty", "pole"),
    [("{}", "okres"), ('{"okres": "2026-12", "zbedne": "1"}', "zbedne"), ('{"okres": "2027-13"}', "okres")],
)
def test_m6_zly_argument_odmowa_z_nazwa_pola(
    firma: tuple[Path, Srodowisko], zgody_probne: Path, argumenty: str, pole: str
) -> None:
    config, sr = firma
    with pytest.raises(mcp.BladNarzedzia) as blad:
        mcp.wykonaj_narzedzie("rdzen_probna_pokaz", argumenty, config=config, sr=sr)
    assert blad.value.tekst.startswith("operacje.")
    assert f"Pole „{pole}”" in blad.value.tekst


# M7: wyjątek spoza odmowy daje „Błąd programu” bez treści wyjątku, a szczegóły idą do logu
def test_m7_wyjatek_programu_daje_blad_programu_bez_tresci(
    firma: tuple[Path, Srodowisko], zgody_probne: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config, sr = firma
    with caplog.at_level(logging.ERROR), pytest.raises(mcp.BladNarzedzia) as blad:
        mcp.wykonaj_narzedzie("rdzen_probna_blad", '{"plik": "x"}', config=config, sr=sr)
    assert blad.value.tekst == "operacje.blad_programu: Błąd programu."
    assert any("tajne" in str(rekord.exc_info[1]) for rekord in caplog.records if rekord.exc_info)


# M8: suma pliku bazy przed i po każdym narzędziu jest równa
def test_m8_suma_pliku_bazy_przed_i_po_kazdym_narzedziu_rowna(
    firma: tuple[Path, Srodowisko], zgody_probne: Path
) -> None:
    config, sr = firma
    baza = baza_firmy(config)
    suma = hashlib.sha256(baza.read_bytes()).hexdigest()
    mcp.dla_firmy(config, sr, mcp.narzedzia(sr.rejestr, zgody_probne))
    assert hashlib.sha256(baza.read_bytes()).hexdigest() == suma
    wywolania = (
        ("rdzen_probna_pokaz", '{"okres": "2026-12"}'),
        ("rdzen_probna_odmowa", '{"plik": "x"}'),
        ("rdzen_probna_blad", '{"plik": "x"}'),
    )
    for nazwa, argumenty in wywolania:
        with contextlib.suppress(mcp.BladNarzedzia):
            mcp.wykonaj_narzedzie(nazwa, argumenty, config=config, sr=sr)
        assert hashlib.sha256(baza.read_bytes()).hexdigest() == suma


# M9: brak pakietu mcp kończy się kodem 1 i komunikatem na stderr
def test_m9_brak_pakietu_mcp_daje_kod_1(
    firma: tuple[Path, Srodowisko], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config, sr = firma
    for modul in ("mcp", "mcp.types", "mcp.server", "mcp.server.lowlevel", "mcp.server.stdio"):
        monkeypatch.setitem(sys.modules, modul, None)
    assert mcp.uruchom(config, sr) == 1
    assert "operacje.mcp_brak_pakietu: Brakuje pakietu mcp. Zainstaluj dodatek mcp." in capsys.readouterr().err


# M10: polecenie `mcp` wybiera stan firmy: STARA stary serwer, NOWA nowy, ZAGUBIONA odmowa
@pytest.mark.parametrize(
    ("stan", "pliki"),
    [
        ("STARA", {"eliczydlo.db": ""}),
        ("NOWA", {"eliczydlo.db": "", "eliczydlo.ksiegi.sqlite": ""}),
        ("ZAGUBIONA", {"eliczydlo.ksiegi.znacznik.json": "nie json"}),
    ],
)
def test_m10_mcp_wybiera_stan_firmy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    stan: str,
    pliki: dict[str, str],
) -> None:
    from eliczydlo import __main__ as stary_program
    from eliczydlo import wejscie_cli

    katalog = tmp_path / "f"
    katalog.mkdir()
    config = katalog / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    for nazwa, tresc in pliki.items():
        (katalog / nazwa).write_text(tresc, encoding="utf-8")
    wywolania: list[str] = []

    def stary(argv: list[str]) -> int:
        wywolania.append("stary")
        return 0

    def nowy(config_nowy: Path, sr: Srodowisko) -> int:
        wywolania.append("nowy")
        return 0

    monkeypatch.setattr(stary_program, "main", stary)
    monkeypatch.setattr(mcp, "uruchom", nowy)
    kod = wejscie_cli.main(["mcp", "--config", str(config)])
    wynik = capsys.readouterr()
    if stan == "STARA":
        assert wywolania == ["stary"]
    elif stan == "NOWA":
        assert wywolania == ["nowy"]
        assert kod == 0
    else:
        assert wywolania == []
        assert kod == 1
        assert "przeniesienie.zagubiona" in wynik.out + wynik.err


# Operacje następców, których jeszcze nie ma w rejestrze, z numerem kroku planu, który je tworzy.
# Gdy krok wprowadzi operację, test pada i wpis trzeba zdjąć z tej listy.
OCZEKUJACE: dict[str, str] = {
    "kpir.ksiega": "N03-1-3",
    "ryczalt.ewidencja": "N02-1-16",
    "ksiegi.dziennik": "N08-1-5",
    "cit.zaliczka_pokaz": "N09-1-6b",
    "doradca.miesiac_pokaz": "N13-1-3",
    "doradca.kompletnosc": "N12-1-3",
    "doradca.sprawy": "N13-1-31",
    "faktury.sprzedaz": "N18-1-5",
    "faktury.zakupy": "N12-1-5",
    "pit.zaliczka": "N01-1-11b",
    "ryczalt.rozliczenie_pokaz": "N02-2-4",
}


def _oczekujace_powstaly(rejestr: Rejestr) -> tuple[str, ...]:
    klucze = {op.klucz for op in rejestr.wszystkie()}
    return tuple(
        f"{klucz}: krok {krok} już ją wprowadził, zdejmij wpis z OCZEKUJACE"
        for klucz, krok in OCZEKUJACE.items()
        if klucz in klucze
    )


# M11: ryczałtowiec widzi ryczalt.ewidencja, a spółka z o.o. ksiegi.dziennik i cit.zaliczka_pokaz
@pytest.mark.parametrize(
    ("cechy", "ma", "nie_ma"),
    [
        (
            Cechy(
                forma=Forma.JDG,
                ksiega=Ksiega.EWIDENCJA_RYCZALTU,
                opodatkowanie=Opodatkowanie.RYCZALT,
                vat=StatusVat.ZWOLNIONY,
            ),
            {"ryczalt.ewidencja"},
            {"kpir.ksiega"},
        ),
        (
            Cechy(
                forma=Forma.SPOLKA_ZOO,
                ksiega=Ksiega.KSIEGI_RACHUNKOWE,
                opodatkowanie=Opodatkowanie.CIT,
                vat=StatusVat.CZYNNY,
            ),
            {"ksiegi.dziennik", "cit.zaliczka_pokaz"},
            {"kpir.ksiega"},
        ),
    ],
)
def test_m11_lista_zalezy_od_formy_firmy(
    firma: tuple[Path, Srodowisko],
    monkeypatch: pytest.MonkeyPatch,
    cechy: Cechy,
    ma: set[str],
    nie_ma: set[str],
) -> None:
    config, _ = firma
    sr = dataclasses.replace(srodowisko_programu(), zegar=Zegar(staly=CHWILA))
    firma_tej = dataclasses.replace(
        FIRMA_JDG, okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),)
    )
    monkeypatch.setattr(srodowisko, "wczytaj_firme", lambda _conn: firma_tej)
    assert _oczekujace_powstaly(sr.rejestr) == ()
    w_rejestrze = {op.klucz for op in sr.rejestr.wszystkie()}
    assert all(klucz in w_rejestrze or klucz in OCZEKUJACE for klucz in ma | nie_ma)
    klucze = {op.klucz for op in mcp.dla_firmy(config, sr, mcp.narzedzia(sr.rejestr, mcp.PLIK_ZGOD))}
    assert {klucz for klucz in ma if klucz in w_rejestrze} <= klucze
    assert not klucze & {klucz for klucz in nie_ma if klucz in w_rejestrze}


# M12: każde z siedmiu dzisiejszych narzędzi ma następcę z `tak` w rejestrze albo czeka na liście OCZEKUJACE
NASTEPCY_DZISIEJSZYCH_NARZEDZI = {
    "pulpit": ("doradca.miesiac_pokaz", "doradca.kompletnosc"),
    "kpir_wiersze": ("kpir.ksiega", "ryczalt.ewidencja", "ksiegi.dziennik"),
    "vat_sprzedaz": ("faktury.sprzedaz",),
    "vat_zakup": ("faktury.zakupy",),
    "podatki_zaliczka": ("pit.zaliczka", "ryczalt.rozliczenie_pokaz", "cit.zaliczka_pokaz"),
    "skrzynka_pracy": ("doradca.sprawy", "ordynacja.terminy"),
    "kontrahenci": ("rdzen.kontrahenci",),
}


def test_m12_kazde_dzisiejsze_narzedzie_ma_nastepce_z_tak() -> None:
    assert _oczekujace_powstaly(REJESTR) == ()
    wystawione = {op.klucz for op in mcp.narzedzia(REJESTR, mcp.PLIK_ZGOD)}
    for stare, nastepcy in NASTEPCY_DZISIEJSZYCH_NARZEDZI.items():
        assert any(nastepca in wystawione for nastepca in nastepcy) or all(
            nastepca in OCZEKUJACE for nastepca in nastepcy
        ), stare


def test_spis_zgod_pliku_zgodny_z_rejestrem() -> None:
    assert mcp.sprawdz_zgody(REJESTR, mcp.PLIK_ZGOD) == ()


def test_schemat_zawiera_pola_operacji_i_wymagane(firma: tuple[Path, Srodowisko]) -> None:
    _, sr = firma
    op = next(op for op in sr.rejestr.wszystkie() if op.klucz == "rdzen.probna_pokaz")
    schemat = json.loads(mcp.schemat(op))
    assert set(schemat["properties"]) == {"okres"}
    assert schemat["required"] == ["okres"]
    assert schemat["additionalProperties"] is False


def test_importuje_sie_bez_pakietu_mcp() -> None:
    # Moduł serwera nie może wymagać pakietu mcp przy imporcie, bo program działa bez dodatku
    assert importlib.import_module("eliczydlo.operacje.mcp") is mcp
