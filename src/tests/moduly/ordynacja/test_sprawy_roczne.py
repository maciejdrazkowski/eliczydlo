"""Sprawy roczne: kolejność, odmowy źródeł, stan dokumentu, rok, uwagi i operacja listy.

Wartości z opisu kroku N11-3-7 i z jego tabeli przykładów. Zegar 10.01.2028, rok 2027, źródła fikcyjne.
"""

from __future__ import annotations

import ast
import logging
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.ordynacja import operacje, operacje_sprawy_roczne, reguly, stan_roczny, usluga_sprawy_roczne
from eliczydlo.moduly.ordynacja import usluga_terminy
from eliczydlo.moduly.ordynacja.dane_sprawy_roczne import (
    GrupaRoczna,
    NieSprawdzonyModul,
    PokazSprawyRoczne,
    SprawaRoczna,
    StanRoczny,
    WierszRoczny,
    WynikSprawRocznych,
)
from eliczydlo.moduly.ordynacja.stan_roczny import StanDokumentu, stan_dokumentu
from eliczydlo.moduly.rdzen import usluga as rdzen_usluga
from eliczydlo.moduly.rdzen.dane_zlozenia import Deklaracja
from eliczydlo.operacje.deklaracja import Menu, Skutek, WynikLista
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, firma_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
SRC = Path(__file__).resolve().parents[3]
ZEGAR = Zegar(datetime(2028, 1, 10, 12, 0, tzinfo=WARSZAWA))
JDG_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.ZWOLNIONY)
SPOLKA_CYWILNA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.ZWOLNIONY)
ZRODLO = Callable[[Kontekst, int], tuple[SprawaRoczna, ...]]


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "sprawy.sqlite")
    yield polaczenie
    polaczenie.close()


def _kontekst(
    conn: sqlite3.Connection,
    *,
    firma_od: date = date(2024, 1, 1),
    cechy: Cechy = JDG_KPIR,
    zegar: Zegar = ZEGAR,
) -> Kontekst:
    firma = replace(firma_testowa(), okresy=(OkresCech(okno=Okno(od=firma_od, do=None), cechy=cechy),))
    return replace(kontekst_testowy(conn), zegar=zegar, firma=firma)


def _brak(k: Kontekst, rok: int) -> tuple[SprawaRoczna, ...]:
    return ()


def _zrodla(monkeypatch: pytest.MonkeyPatch, zrodla: dict[str, ZRODLO]) -> None:
    # Źródła podmienia się zamiast importu modułów tematycznych. Lista odpytywanych źródeł to te podmienione, w tej kolejności.
    def _wybierz(modul: str) -> ZRODLO:
        return zrodla.get(modul, _brak)

    monkeypatch.setattr(usluga_sprawy_roczne, "_zrodlo", _wybierz)
    monkeypatch.setattr(usluga_sprawy_roczne, "ZRODLA_ROCZNE", tuple(zrodla))


def _sprawa(
    klucz: str,
    nazwa: str,
    *,
    grupa: GrupaRoczna = GrupaRoczna.ZAMKNIECIE,
    termin: date | None = None,
    stan: StanRoczny = StanRoczny.GOTOWE,
    braki: tuple[OpisOdmowy, ...] = (),
    operacja: str = "kpir.zamknij_rok",
    nieodwracalna: bool = False,
) -> SprawaRoczna:
    return SprawaRoczna(
        klucz=klucz,
        nazwa=nazwa,
        grupa=grupa,
        encja_id="2027",
        stan=stan,
        termin=None
        if termin is None
        else Termin(klucz=f"test.{klucz}", nazwa=nazwa, najwczesniej=None, dzien_ustawowy=termin, dzien=termin, podstawy=()),
        braki=braki,
        operacja=operacja,
        nieodwracalna=nieodwracalna,
        zrobiono=None,
    )


def _deklaracja(numer_korekty: int = 0, zlozono: date | None = None) -> Deklaracja:
    return Deklaracja(
        id=numer_korekty + 1,
        rodzaj="pit.zeznanie",
        okres=Okres.rok(2027),
        osoba_id=None,
        numer_korekty=numer_korekty,
        koryguje_id=None if numer_korekty == 0 else 1,
        powod_korekty=None if numer_korekty == 0 else "Pomyłka w kwocie",
        schemat=None,
        obliczenie_id=None,
        plik_id=None,
        zatwierdzono=None,
        zlozono=zlozono,
    )


def _wiersz_listy(stan: StanRoczny) -> WierszRoczny:
    sprawa = _sprawa("x", "Sprawa", stan=stan)
    return WierszRoczny(id=1, sprawa=sprawa, nazwa="Sprawa", stan=stan, termin=None, braki="", adres="", dopisek="")


def test_grupy_ida_w_kolejnosci_listy_niezaleznie_od_zrodla(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    _zrodla(
        monkeypatch,
        {
            "ksiegi": lambda k, rok: (_sprawa("sprawozdanie", "Sprawozdanie", grupa=GrupaRoczna.SPRAWOZDANIE),),
            "kpir": lambda k, rok: (_sprawa("zamkniecie", "Zamknięcie księgi", grupa=GrupaRoczna.ZAMKNIECIE),),
            "ryczalt": lambda k, rok: (_sprawa("wycena", "Wycena walut", grupa=GrupaRoczna.WYCENA),),
        },
    )

    wynik = usluga_sprawy_roczne.sprawy_roczne(_kontekst(conn), PokazSprawyRoczne(rok=2027))

    assert [w.nazwa for w in wynik.wiersze] == ["Wycena walut", "Zamknięcie księgi", "Sprawozdanie"]
    assert [w.id for w in wynik.wiersze] == [1, 2, 3]


def test_sprawa_z_terminem_przed_bez_terminu_w_grupie(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    _zrodla(
        monkeypatch,
        {
            "pit": lambda k, rok: (
                _sprawa("jpk_vat", "JPK VAT bez terminu", grupa=GrupaRoczna.JPK),
                _sprawa("jpk_pkpir", "JPK PKPIR z terminem", grupa=GrupaRoczna.JPK, termin=date(2028, 4, 30)),
            ),
        },
    )

    wynik = usluga_sprawy_roczne.sprawy_roczne(_kontekst(conn), PokazSprawyRoczne(rok=2027))

    assert [w.nazwa for w in wynik.wiersze] == ["JPK PKPIR z terminem", "JPK VAT bez terminu"]
    assert wynik.wiersze[0].termin == date(2028, 4, 30)
    assert wynik.wiersze[1].termin is None


def test_odmowa_jednego_zrodla_zostawia_wiersze_pozostalych(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    wywolania: list[str] = []

    def _ksiegi(k: Kontekst, rok: int) -> tuple[SprawaRoczna, ...]:
        wywolania.append("ksiegi")
        return (
            _sprawa("a", "Sprawa A", grupa=GrupaRoczna.ZAMKNIECIE),
            _sprawa("b", "Sprawa B", grupa=GrupaRoczna.ZAMKNIECIE),
            _sprawa("c", "Sprawa C", grupa=GrupaRoczna.ZAMKNIECIE),
        )

    def _cit(k: Kontekst, rok: int) -> tuple[SprawaRoczna, ...]:
        wywolania.append("cit")
        raise Odmowa("cit.brak_zeznania", "Brak danych CIT za rok.", "Uzupełnij dane CIT.")

    _zrodla(monkeypatch, {"ksiegi": _ksiegi, "cit": _cit})

    wynik = usluga_sprawy_roczne.sprawy_roczne(_kontekst(conn), PokazSprawyRoczne(rok=2027))

    assert len(wynik.wiersze) == 3
    assert wynik.niesprawdzone == (
        NieSprawdzonyModul(
            id=1,
            modul="cit",
            powod=OpisOdmowy(
                kod="cit.brak_zeznania",
                komunikat="Brak danych CIT za rok.",
                co_dalej="Uzupełnij dane CIT.",
                pole=None,
                przepisy=(),
            ),
        ),
    )
    assert wynik.uwagi == ("Lista może być niepełna.",)
    # Każde źródło woła się dokładnie raz, w kolejności z ZRODLA_ROCZNE.
    assert wywolania == ["ksiegi", "cit"]


def test_blad_zrodla_zapisuje_slad_i_nie_pokazuje_tresci(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def _place(k: Kontekst, rok: int) -> tuple[SprawaRoczna, ...]:
        raise RuntimeError("tajne")

    _zrodla(monkeypatch, {"place": _place})

    with caplog.at_level(logging.ERROR):
        wynik = usluga_sprawy_roczne.sprawy_roczne(_kontekst(conn), PokazSprawyRoczne(rok=2027))

    assert len(wynik.niesprawdzone) == 1
    powod = wynik.niesprawdzone[0].powod
    assert wynik.niesprawdzone[0].modul == "place"
    assert powod.kod == "ordynacja.modul_blad"
    assert powod.komunikat == "Program nie sprawdził tych spraw."
    assert "tajne" not in repr(wynik)
    # Ślad wyjątku musi być w logu, bo bez niego błędu nie da się znaleźć.
    assert any(rekord.exc_info is not None for rekord in caplog.records)
    assert wynik.uwagi == ("Lista może być niepełna.",)


def test_stan_dokumentu_bez_deklaracji_to_brak_pliku(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    wywolania = _deklaracje(monkeypatch, ())

    wynik = stan_dokumentu(_kontekst(conn), "pit.zeznanie", Okres.rok(2027), None)

    assert wynik == StanDokumentu(stan=None, zlozono=None)
    assert wywolania == [("pit.zeznanie", Okres.rok(2027), None)]


def test_stan_dokumentu_bez_zlozenia_to_plik_zapisany(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    _deklaracje(monkeypatch, (_deklaracja(zlozono=None),))

    assert stan_dokumentu(_kontekst(conn), "pit.zeznanie", Okres.rok(2027), None) == StanDokumentu(
        stan=StanRoczny.PLIK_ZAPISANY, zlozono=None
    )


def test_stan_dokumentu_zlozony_to_zrobione_z_dniem(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    _deklaracje(monkeypatch, (_deklaracja(zlozono=date(2028, 1, 5)),))

    assert stan_dokumentu(_kontekst(conn), "pit.zeznanie", Okres.rok(2027), None) == StanDokumentu(
        stan=StanRoczny.ZROBIONE, zlozono=date(2028, 1, 5)
    )


def test_niezlozona_korekta_po_zlozonym_zeznaniu_to_plik_zapisany(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    _deklaracje(
        monkeypatch,
        (_deklaracja(numer_korekty=0, zlozono=date(2028, 1, 5)), _deklaracja(numer_korekty=1, zlozono=None)),
    )

    assert stan_dokumentu(_kontekst(conn), "pit.zeznanie", Okres.rok(2027), None) == StanDokumentu(
        stan=StanRoczny.PLIK_ZAPISANY, zlozono=None
    )


def test_nieodwracalna_operacja_ma_dopisek_a_zwykla_nie(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    _zrodla(
        monkeypatch,
        {
            "kpir": lambda k, rok: (
                _sprawa("wyslij", "Wyślij JPK", operacja="kpir.jpk_wyslij", nieodwracalna=True),
                _sprawa("zamknij", "Zamknij rok", operacja="kpir.zamknij_rok"),
            ),
        },
    )

    wynik = usluga_sprawy_roczne.sprawy_roczne(_kontekst(conn), PokazSprawyRoczne(rok=2027))

    dopiski = {w.nazwa: w.dopisek for w in wynik.wiersze}
    assert dopiski == {"Wyślij JPK": "Tego nie da się cofnąć.", "Zamknij rok": ""}


def test_adres_braki_i_termin_wiersza(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    braki = (
        OpisOdmowy(kod="kpir.brak_wpisu", komunikat="Brak wpisu w księdze.", co_dalej="Dopisz wpis.", pole=None, przepisy=()),
        OpisOdmowy(kod="kpir.brak_kwoty", komunikat="Brak kwoty.", co_dalej="Podaj kwotę.", pole=None, przepisy=()),
    )
    _zrodla(
        monkeypatch,
        {
            "kpir": lambda k, rok: (
                _sprawa("zablokowana", "Zamknij księgę", stan=StanRoczny.ZABLOKOWANE, braki=braki),
                _sprawa("zrobiona", "Zrobione już", stan=StanRoczny.ZROBIONE, operacja=""),
            ),
        },
    )

    wynik = usluga_sprawy_roczne.sprawy_roczne(_kontekst(conn), PokazSprawyRoczne(rok=2027))

    zablokowana = next(w for w in wynik.wiersze if w.nazwa == "Zamknij księgę")
    zrobiona = next(w for w in wynik.wiersze if w.nazwa == "Zrobione już")
    assert zablokowana.adres == "/op/kpir/zamknij_rok"
    assert zablokowana.braki == "Brak wpisu w księdze. Brak kwoty."
    assert zablokowana.termin is None
    assert zrobiona.adres == ""
    assert zrobiona.braki == ""


def test_rok_trwajacy_ma_uwage(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    _zrodla(monkeypatch, {})

    wynik = usluga_sprawy_roczne.sprawy_roczne(_kontekst(conn), PokazSprawyRoczne(rok=2028))

    assert wynik.uwagi == ("Rok 2028 jeszcze trwa. Pełna lista będzie po jego zakończeniu.",)


def test_zakonczony_rok_nie_ma_uwagi_o_trwaniu(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    _zrodla(monkeypatch, {})

    wynik = usluga_sprawy_roczne.sprawy_roczne(_kontekst(conn), PokazSprawyRoczne(rok=2027))

    assert wynik.uwagi == ()


def test_rok_przyszly_to_odmowa(conn: sqlite3.Connection) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_sprawy_roczne.sprawy_roczne(_kontekst(conn), PokazSprawyRoczne(rok=2029))

    assert blad.value.kod == "ordynacja.rok_przyszly"
    assert blad.value.komunikat == "Rok 2029 jeszcze się nie zaczął."
    assert blad.value.co_dalej == "Wybierz bieżący albo zakończony rok."
    assert blad.value.pole == "rok"


def test_rok_przed_firma_to_odmowa_a_rok_startu_jest_dozwolony(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    _zrodla(monkeypatch, {})
    kontekst = _kontekst(conn, firma_od=date(2027, 3, 1))

    with pytest.raises(Odmowa) as blad:
        usluga_sprawy_roczne.sprawy_roczne(kontekst, PokazSprawyRoczne(rok=2026))

    assert blad.value.kod == "ordynacja.rok_przed_firma"
    assert blad.value.komunikat == "Firma w 2026 jeszcze nie działała."
    assert blad.value.co_dalej == "Wybierz późniejszy rok."
    assert blad.value.pole == "rok"
    # Rok, w którym firma się zaczęła, jest jej pierwszym rokiem, więc nie jest odmową.
    assert usluga_sprawy_roczne.sprawy_roczne(kontekst, PokazSprawyRoczne(rok=2027)).wiersze == ()


def test_spolka_cywilna_ma_stala_uwage_nawet_bez_spraw(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    _zrodla(monkeypatch, {})

    wynik = usluga_sprawy_roczne.sprawy_roczne(_kontekst(conn, cechy=SPOLKA_CYWILNA), PokazSprawyRoczne(rok=2027))

    assert wynik.wiersze == ()
    assert wynik.niesprawdzone == ()
    assert wynik.uwagi == ("Zeznania wspólników rozlicza się osobno.",)


def test_spolka_cywilna_w_trwajacym_roku_ma_obie_uwagi(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    _zrodla(monkeypatch, {})

    wynik = usluga_sprawy_roczne.sprawy_roczne(_kontekst(conn, cechy=SPOLKA_CYWILNA), PokazSprawyRoczne(rok=2028))

    assert wynik.uwagi == (
        "Rok 2028 jeszcze trwa. Pełna lista będzie po jego zakończeniu.",
        "Zeznania wspólników rozlicza się osobno.",
    )


def test_firma_bez_spraw_i_bez_spolki_ma_pusta_liste_bez_uwag(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    _zrodla(monkeypatch, {})

    wynik = usluga_sprawy_roczne.sprawy_roczne(_kontekst(conn), PokazSprawyRoczne(rok=2027))

    assert wynik == WynikSprawRocznych(wiersze=(), niesprawdzone=(), uwagi=())


def test_nieznane_zrodlo_to_blad_programu() -> None:
    with pytest.raises(RuntimeError, match="nieznany"):
        usluga_sprawy_roczne._zrodlo("nieznany")


def test_zrodla_maja_gotowa_usluge() -> None:
    # Brakujący moduł na liście rzuca ImportError poza blokiem odmowy i zrywa całą listę, więc na liście są tylko gotowe.
    katalog_modulow = Path(usluga_sprawy_roczne.__file__).parents[1]
    for modul in usluga_sprawy_roczne.ZRODLA_ROCZNE:
        assert (katalog_modulow / modul / "usluga_sprawy_roczne.py").is_file()


def test_grupy_w_kolejnosci_z_opisu() -> None:
    assert tuple(GrupaRoczna) == (
        GrupaRoczna.WYCENA,
        GrupaRoczna.ZAMKNIECIE,
        GrupaRoczna.ZEZNANIE,
        GrupaRoczna.JPK,
        GrupaRoczna.INFORMACJE,
        GrupaRoczna.SPRAWOZDANIE,
    )


def test_kody_odmow_sa_w_rejestrze_ordynacji() -> None:
    assert set(usluga_sprawy_roczne.KODY_ODMOW) <= set(reguly.KODY_ODMOW)
    # Kod błędu źródła jest już w rejestrze terminów, więc ten plik nie może mieć go drugi raz.
    assert usluga_sprawy_roczne.KOD_MODUL_BLAD in usluga_terminy.KODY_ODMOW


@pytest.mark.parametrize("modul", usluga_sprawy_roczne.ZRODLA_ROCZNE)
@pytest.mark.parametrize("najpierw_ordynacja", [True, False])
def test_modul_tematyczny_importuje_sie_bez_cyklu(modul: str, najpierw_ordynacja: bool) -> None:
    ordynacja = "import eliczydlo.moduly.ordynacja.usluga_sprawy_roczne"
    tematyczny = f"import eliczydlo.moduly.{modul}.usluga_sprawy_roczne"
    kod = f"{ordynacja}\n{tematyczny}" if najpierw_ordynacja else f"{tematyczny}\n{ordynacja}"
    # Osobny proces, bo w tym samym procesie moduły już są w pamięci i cykl by się nie ujawnił.
    wynik = subprocess.run([sys.executable, "-c", kod], cwd=SRC, capture_output=True, text=True, check=False)
    assert wynik.returncode == 0, wynik.stderr


def _importy(sciezka: Path) -> set[str]:
    drzewo = ast.parse(sciezka.read_text(encoding="utf-8"))
    nazwy: set[str] = set()
    for wezel in drzewo.body:
        if isinstance(wezel, ast.Import):
            nazwy.update(alias.name for alias in wezel.names)
        elif isinstance(wezel, ast.ImportFrom) and wezel.module is not None:
            nazwy.add(wezel.module)
            nazwy.update(f"{wezel.module}.{alias.name}" for alias in wezel.names)
    return nazwy


def test_usluga_i_zrodla_nie_importuja_sie_na_poziomie_pliku() -> None:
    katalog = Path(usluga_sprawy_roczne.__file__).parent
    importy_usługi = _importy(katalog / "usluga.py")
    importy_spraw = _importy(Path(usluga_sprawy_roczne.__file__))

    assert "eliczydlo.moduly.ordynacja.usluga_sprawy_roczne" not in importy_usługi
    assert "eliczydlo.moduly.ordynacja.usluga" not in importy_spraw


def test_stan_roczny_czyta_tylko_rdzen_i_dane() -> None:
    importy = _importy(Path(stan_roczny.__file__))

    assert "eliczydlo.moduly.rdzen.usluga" in importy
    assert "eliczydlo.moduly.ordynacja.usluga_sprawy_roczne" not in importy
    assert "eliczydlo.moduly.ordynacja.operacje_sprawy_roczne" not in importy


def test_operacja_listy_ma_kolumny_i_puste_wyniki_z_opisu() -> None:
    (operacja,) = operacje_sprawy_roczne.OPERACJE
    assert operacja.klucz == "ordynacja.sprawy_roczne"
    assert operacja.skutek is Skutek.ODCZYT
    assert operacja.menu == Menu("Podatki", 45)
    assert operacja.ekran == ""
    assert isinstance(operacja.wynik, WynikLista)
    assert operacja.wynik.pusto == "W tym roku nie ma spraw rocznych."
    assert [kolumna.naglowek for kolumna in operacja.wynik.kolumny] == [
        "Co zrobić",
        "Stan",
        "Termin",
        "Czego brakuje",
        "Uwaga",
    ]
    assert operacja.wynik.kolumny[2].brak == "bez terminu"
    assert operacja.wynik.kolumny[3].brak == ""
    assert operacja.wynik.kolumny[4].brak == ""


def test_nazwy_stanow_na_liscie_z_opisu() -> None:
    (operacja,) = operacje_sprawy_roczne.OPERACJE
    assert isinstance(operacja.wynik, WynikLista)
    assert dict(operacja.wynik.kolumny[1].nazwy) == {
        StanRoczny.ZABLOKOWANE: "Najpierw uzupełnij braki",
        StanRoczny.GOTOWE: "Można zrobić",
        StanRoczny.PLIK_ZAPISANY: "Plik jest, brak złożenia",
        StanRoczny.ZROBIONE: "Zrobione",
    }


def test_kolumna_nazwa_prowadzi_do_operacji() -> None:
    (operacja,) = operacje_sprawy_roczne.OPERACJE
    assert isinstance(operacja.wynik, WynikLista)
    adres = operacja.wynik.kolumny[0].adres
    assert adres is not None
    wiersz = WierszRoczny(
        id=1,
        sprawa=_sprawa("zamknij", "Zamknij rok"),
        nazwa="Zamknij rok",
        stan=StanRoczny.GOTOWE,
        termin=None,
        braki="",
        adres="/op/kpir/zamknij_rok",
        dopisek="",
    )
    assert adres(wiersz) == "/op/kpir/zamknij_rok"


def test_filtr_do_zrobienia_pomija_zrobione() -> None:
    (operacja,) = operacje_sprawy_roczne.OPERACJE
    assert isinstance(operacja.wynik, WynikLista)
    (filtr,) = operacja.wynik.filtry
    assert filtr.klucz == "do_zrobienia"
    assert filtr.warunek(_wiersz_listy(StanRoczny.ZROBIONE)) is False
    assert filtr.warunek(_wiersz_listy(StanRoczny.PLIK_ZAPISANY)) is True


def test_operacja_jest_w_rejestrze_ordynacji() -> None:
    assert any(operacja.klucz == "ordynacja.sprawy_roczne" for operacja in operacje.OPERACJE)


def _deklaracje(monkeypatch: pytest.MonkeyPatch, wersje: tuple[Deklaracja, ...]) -> list[tuple[str, Okres, int | None]]:
    # Funkcja z rdzenia powstaje w kroku N10-1-9, więc test podmienia ją i zapisuje, jak była wołana.
    wywolania: list[tuple[str, Okres, int | None]] = []

    def _fake(k: Kontekst, rodzaj: str, okres: Okres, osoba_id: int | None) -> tuple[Deklaracja, ...]:
        wywolania.append((rodzaj, okres, osoba_id))
        return wersje

    monkeypatch.setattr(rdzen_usluga, "deklaracje", _fake, raising=False)
    return wywolania
