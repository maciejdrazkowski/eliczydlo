"""Menu strony i kontrola ekranów: ukrywanie pozycji, kolejność grup, dojście do operacji, naruszenia kontraktu i rama.

Dane są fikcyjne. Operacje to atrapy z prawdziwymi deklaracjami, a firma i zegar są podstawione.
"""

from __future__ import annotations

import types
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.okno_plik import PLIK_OKNA
from eliczydlo.operacje.deklaracja import CzynnoscWiersza, KolumnaWyniku, Menu, Operacja, PoleWejscia, Skutek, WynikLista
from eliczydlo.operacje.rejestr import REJESTR, OperacjaRejestru, Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.wybor import Dostepnosc, Stan
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona import operacje
from eliczydlo.strona.dzialy import Dzial, dzial_adresu
from eliczydlo.strona.ekrany import EKRANY, Ekran, StanEkranu, WidokEkranu
from eliczydlo.strona.menu import Nawigacja, adres_operacji, menu, sprawdz_ekrany
from eliczydlo.strona.operacje import podlacz_operacje, tabela_operacji
from eliczydlo.strona.rama import miesiac_adresu, zbuduj_rame
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import GrupaMenu, Rama
from tests.atrapy.porty import atrapy_portow

DZIEN_MIESIACA = date(2026, 11, 30)
MIESIAC = Okres.miesiac(2026, 11)


@dataclass(frozen=True, slots=True)
class Pusto:
    pass


@dataclass(frozen=True, slots=True)
class Dziewiec:
    f1: str
    f2: str
    f3: str
    f4: str
    f5: str
    f6: str
    f7: str
    f8: str
    f9: str


@dataclass(frozen=True, slots=True)
class Osmiu:
    f1: str
    f2: str
    f3: str
    f4: str
    f5: str
    f6: str
    f7: str
    f8: str


@dataclass(frozen=True, slots=True)
class PozycjaZakupu:
    stawka: str


@dataclass(frozen=True, slots=True)
class Zakup:
    pozycje: tuple[PozycjaZakupu, ...]


@dataclass(frozen=True, slots=True)
class Wiersz:
    id: int
    napis: str


@dataclass(frozen=True, slots=True)
class Wynik:
    wiersze: tuple[Wiersz, ...]
    uwagi: tuple[str, ...]


def _wykonaj(k: Kontekst, d: object) -> Wynik:
    return Wynik(wiersze=(), uwagi=())


@dataclass(frozen=True, slots=True)
class Pokaz:
    id: str


def _op[D](
    klucz: str,
    polecenie: type[D],
    pola: tuple[PoleWejscia, ...] = (),
    *,
    pozycja: Menu | None = None,
    ekran: str = "",
    dostepnosc: Callable[[Kontekst, date], Dostepnosc] | None = None,
    dodaj: str = "",
    wykonaj: Callable[[Kontekst, object], Wynik] | None = None,
    czynnosci: tuple[CzynnoscWiersza[Wiersz], ...] = (),
) -> Operacja[D, Wynik, Wiersz, Wynik]:
    return Operacja(
        klucz=klucz,
        nazwa=klucz,
        opis="Atrapa do testu menu.",
        skutek=Skutek.ODCZYT,
        polecenie=polecenie,
        wykonaj=wykonaj or _wykonaj,
        pola=pola,
        wynik=WynikLista(
            kolumny=(KolumnaWyniku("napis", "Napis"),), pusto="Pusto.", dodaj=dodaj, czynnosci=czynnosci
        ),
        menu=pozycja,
        ekran=ekran,
        dostepnosc=dostepnosc,
        dzien=lambda _p: DZIEN_MIESIACA,
    )


def _ekran(adres: str, operacje: tuple[str, ...], pozycja_menu: Menu | None = None, nazwa: str = "Ekran") -> Ekran:
    return Ekran(adres=adres, nazwa=nazwa, operacje=operacje, widok=_widok, menu=pozycja_menu)


def _widok(k: Kontekst, s: StanEkranu) -> WidokEkranu:
    return WidokEkranu(szablon="ekran.html", dane=None)


def _rejestr(*operacje: object) -> Rejestr:
    modul = types.ModuleType("bank_probny")
    modul.OPERACJE = operacje
    return Rejestr(moduly=(modul,))


def _firma(forma: Forma) -> Firma:
    cechy = Cechy(forma, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
    return Firma(id="1", nazwa="Firma Testowa", okresy=(OkresCech(Okno(date(2020, 1, 1), None), cechy),))


def _kontekst(forma: Forma = Forma.JDG) -> Kontekst:
    zegar = Zegar(staly=datetime(2026, 12, 15, 12, 0, tzinfo=UTC))
    # Config bez pliku oznacza brak starej bazy, więc pasek alarmu nie otwiera żadnej bazy
    return cast(
        "Kontekst",
        SimpleNamespace(firma=_firma(forma), zegar=zegar, config=Path("brak-configu.toml"), conn=None),
    )


def _nie_dotyczy(komunikat: str) -> OpisOdmowy:
    return OpisOdmowy(kod="test.nie_dotyczy", komunikat=komunikat, co_dalej="Nic nie trzeba robić.", pole=None, przepisy=())


def _dostepnosc_jdg(k: Kontekst, dzien: date) -> Dostepnosc:
    if k.firma.na_dzien(dzien).forma is Forma.JDG:
        return Dostepnosc(Stan.LICZY, None)
    return Dostepnosc(Stan.NIE_DOTYCZY, _nie_dotyczy("Ta forma firmy tego nie prowadzi."))


def _jpk(kwartalna: bool) -> Callable[[Kontekst, date], Dostepnosc]:
    def dostepnosc(k: Kontekst, dzien: date) -> Dostepnosc:
        if kwartalna:
            return Dostepnosc(Stan.NIE_DOTYCZY, _nie_dotyczy("Firma składa JPK kwartalnie."))
        return Dostepnosc(Stan.LICZY, None)

    return dostepnosc


def _spis(grupy: tuple[GrupaMenu, ...]) -> list[tuple[str, list[str]]]:
    return [(grupa.nazwa, [pozycja.etykieta for pozycja in grupa.pozycje]) for grupa in grupy]


def _dzialy_na_pasku(nawigacja: Nawigacja) -> list[str]:
    return [pozycja.etykieta for pozycja in nawigacja.dzialy]


def _wymaga_ekranu(op: OperacjaRejestru) -> bool:
    # Więcej niż 8 pól albo lista pozycji wymaga ekranu ręcznego
    return len(op.pola) > 8 or any(pole.pozycje for pole in op.pola)


def _naruszenia_ekranow(rejestr: Rejestr) -> tuple[str, ...]:
    return tuple(op.klucz for op in rejestr.wszystkie() if _wymaga_ekranu(op) and not op.ekran)


def _bez_dojscia(rejestr: Rejestr, ekrany: tuple[Ekran, ...]) -> tuple[str, ...]:
    # Dojście to menu, przycisk dodaj, czynność wiersza, Cofnij, ekran ręczny albo sprawdzenie po niepewnym wysłaniu
    dojscia: set[str] = set()
    for op in rejestr.wszystkie():
        if op.menu is not None:
            dojscia.add(op.klucz)
        if isinstance(op.wynik, WynikLista) and op.wynik.dodaj:
            dojscia.add(op.wynik.dodaj)
        if isinstance(op.wynik, WynikLista):
            dojscia.update(czynnosc.operacja for czynnosc in op.wynik.czynnosci)
        if op.cofa_operacja is not None:
            dojscia.add(op.cofa_operacja.operacja)
        dojscia.update(op.po_niepewnym)
    for ekran in ekrany:
        dojscia.update(ekran.operacje)
    return tuple(op.klucz for op in rejestr.wszystkie() if op.klucz not in dojscia)


# Menu: pozycje, ukrywanie i kolejność


def test_sekcja_idzie_wedle_najmniejszej_kolejnosci_a_pozycje_wedle_swojej() -> None:
    rejestr = _rejestr(
        _op("bank.rachunki", Pusto, pozycja=Menu("Bank", 20)),
        _op("bank.wyciag", Pusto, pozycja=Menu("Bank", 10)),
        _op("faktury.zakup", Pusto, pozycja=Menu("Zakupy", 5)),
    )
    nawigacja = menu(_kontekst(), MIESIAC, "/op/bank/wyciag", rejestr, ())
    assert _dzialy_na_pasku(nawigacja) == ["Zakupy", "Rozliczenie"]
    assert _spis(nawigacja.w_dziale) == [("Więcej w dziale Rozliczenie", ["bank.wyciag", "bank.rachunki"])]
    assert _spis(nawigacja.wiecej) == [("Bank", ["bank.wyciag", "bank.rachunki"])]


def test_pozycja_jednej_formy_nie_jest_w_menu_innej() -> None:
    rejestr = _rejestr(_op("pcc.umowa", Pusto, pozycja=Menu("Podatki", 10), dostepnosc=_dostepnosc_jdg))
    jdg = menu(_kontekst(Forma.JDG), MIESIAC, "/op/pcc/umowa", rejestr, ())
    assert _dzialy_na_pasku(jdg) == ["Rozliczenie"]
    assert _spis(jdg.w_dziale) == [("Więcej w dziale Rozliczenie", ["pcc.umowa"])]
    assert _dzialy_na_pasku(menu(_kontekst(Forma.SPOLKA_CYWILNA), MIESIAC, "/", rejestr, ())) == []


def test_nieobslugiwana_pozycja_zostaje_z_powodem() -> None:
    def nieobslugiwane(k: Kontekst, dzien: date) -> Dostepnosc:
        return Dostepnosc(Stan.NIEOBSLUGIWANE, _nie_dotyczy("Program nie liczy tej umowy."))

    rejestr = _rejestr(_op("pcc.umowa", Pusto, pozycja=Menu("Podatki", 10), dostepnosc=nieobslugiwane))
    nawigacja = menu(_kontekst(), MIESIAC, "/op/pcc/umowa", rejestr, ())
    assert nawigacja.dzialy[0].powod == "Program nie liczy tej umowy."
    assert nawigacja.w_dziale[0].pozycje[0].powod == "Program nie liczy tej umowy."


def test_stan_liczy_sie_na_ostatni_dzien_miesiaca_z_ramy() -> None:
    widziane: list[date] = []

    def sprawdzaj(k: Kontekst, dzien: date) -> Dostepnosc:
        widziane.append(dzien)
        return Dostepnosc(Stan.LICZY, None)

    rejestr = _rejestr(_op("bank.rachunki", Pusto, pozycja=Menu("Bank", 1), dostepnosc=sprawdzaj))
    menu(_kontekst(), MIESIAC, "/", rejestr, ())
    assert widziane == [DZIEN_MIESIACA]


def test_jpk_kwartalny_nie_ma_wysylki_a_miesieczny_ma() -> None:
    kwartalna = _rejestr(_op("vat.jpk_wyslij", Pusto, pozycja=Menu("VAT i JPK", 30), dostepnosc=_jpk(True)))
    miesieczna = _rejestr(_op("vat.jpk_wyslij", Pusto, pozycja=Menu("VAT i JPK", 30), dostepnosc=_jpk(False)))
    assert _dzialy_na_pasku(menu(_kontekst(), MIESIAC, "/", kwartalna, ())) == []
    miesieczna_nawigacja = menu(_kontekst(), MIESIAC, "/op/vat/jpk_wyslij", miesieczna, ())
    assert _spis(miesieczna_nawigacja.w_dziale) == [("Więcej w dziale Rozliczenie", ["vat.jpk_wyslij"])]


def test_widoczne_false_chowa_pozycje_a_operacja_zostaje_w_rejestrze() -> None:
    rejestr = _rejestr(_op("bank.rachunki", Pusto, pozycja=Menu("Bank", 1, widoczne=lambda k: False)))
    nawigacja = menu(_kontekst(), MIESIAC, "/", rejestr, ())
    assert nawigacja.dzialy == () and nawigacja.wiecej == ()
    assert rejestr.operacja("bank.rachunki").klucz == "bank.rachunki"


def test_pozycja_znika_przy_pustej_tabeli_i_wraca_po_pierwszym_wierszu(monkeypatch: pytest.MonkeyPatch) -> None:
    wiersze: list[Wiersz] = []

    def pokaz(k: Kontekst, polecenie: object) -> Wynik:
        return Wynik(wiersze=tuple(wiersze), uwagi=())

    rejestr = _rejestr(
        _op("bank.rachunki", Pusto, pozycja=Menu("Bank", 1, widoczne=lambda k: len(wiersze) > 0), wykonaj=pokaz)
    )
    klient = _klient_operacji(monkeypatch, rejestr)
    assert menu(_kontekst(), MIESIAC, "/", rejestr, ()).wiecej == ()
    assert klient.get(adres_operacji("bank.rachunki")).status_code == 200
    wiersze.append(Wiersz(1, "PKO"))
    nawigacja = menu(_kontekst(), MIESIAC, "/", rejestr, ())
    assert _spis(nawigacja.wiecej) == [("Bank", ["bank.rachunki"])]
    assert klient.get(nawigacja.wiecej[0].pozycje[0].adres).status_code == 200


def test_stan_ekranu_to_stan_glownej_operacji() -> None:
    rejestr = _rejestr(_op("bank.rachunek_dodaj", Pusto, ekran="/bank/dodaj", dostepnosc=_dostepnosc_jdg))
    ekran = _ekran("/bank/dodaj", ("bank.rachunek_dodaj",), Menu("Bank", 2), nazwa="Dodaj rachunek")
    assert menu(_kontekst(Forma.SPOLKA_CYWILNA), MIESIAC, "/", rejestr, (ekran,)).wiecej == ()
    jdg = menu(_kontekst(Forma.JDG), MIESIAC, "/", rejestr, (ekran,))
    assert _spis(jdg.wiecej) == [("Bank", ["Dodaj rachunek"])]


def test_pozycja_biezacego_adresu_jest_aktywna() -> None:
    rejestr = _rejestr(_op("bank.rachunki", Pusto, pozycja=Menu("Bank", 1)))
    pozycja = menu(_kontekst(), MIESIAC, adres_operacji("bank.rachunki"), rejestr, ()).w_dziale[0].pozycje[0]
    assert pozycja.aktywna
    assert pozycja.adres == "/op/bank/rachunki?miesiac=2026-11"


# Kontrola ekranów wobec rejestru


def test_zgodny_ekran_bez_uwag() -> None:
    rejestr = _rejestr(_op("faktury.zakup", Pusto, ekran="/zakupy/nowy"))
    assert sprawdz_ekrany(rejestr, (_ekran("/zakupy/nowy", ("faktury.zakup",)),)) == ()


def test_ekran_na_trasie_operacji_z_post_czerwieni_test() -> None:
    rejestr = _rejestr(_op("faktury.zakup", Pusto, ekran="/op/faktury/zakup"))
    uwagi = sprawdz_ekrany(rejestr, (_ekran("/op/faktury/zakup", ("faktury.zakup",)),))
    assert any("/op/faktury/zakup" in uwaga and "POST" in uwaga for uwaga in uwagi)


def test_klucz_spoza_rejestru_czerwieni_test() -> None:
    uwagi = sprawdz_ekrany(_rejestr(), (_ekran("/zakupy/nowy", ("faktury.zakup",)),))
    assert any("faktury.zakup" in uwaga for uwaga in uwagi)


def test_operacja_wskazujaca_inny_adres_ekranu_czerwieni_test() -> None:
    rejestr = _rejestr(_op("faktury.zakup", Pusto, ekran="/zakupy/stary"))
    uwagi = sprawdz_ekrany(rejestr, (_ekran("/zakupy/nowy", ("faktury.zakup",)),))
    assert any("/zakupy/stary" in uwaga for uwaga in uwagi)


def test_operacja_z_ekranem_spoza_krotki_czerwieni_test() -> None:
    rejestr = _rejestr(_op("faktury.zakup", Pusto, ekran="/zakupy/nowy"))
    uwagi = sprawdz_ekrany(rejestr, ())
    assert any("faktury.zakup" in uwaga for uwaga in uwagi)


# Kryterium ekranu ręcznego: więcej niż 8 pól albo lista pozycji wymaga ekranu


def test_dziewiec_pol_bez_ekranu_jest_naruszeniem() -> None:
    dziewiec = _op("bank.duzo", Dziewiec, tuple(PoleWejscia(f"f{i}", f"Pole {i}") for i in range(1, 10)))
    assert _naruszenia_ekranow(_rejestr(dziewiec)) == ("bank.duzo",)


def test_dziewiec_pol_z_ekranem_jest_zgodne() -> None:
    dziewiec = _op(
        "bank.duzo", Dziewiec, tuple(PoleWejscia(f"f{i}", f"Pole {i}") for i in range(1, 10)), ekran="/bank/duzo"
    )
    assert _naruszenia_ekranow(_rejestr(dziewiec)) == ()


def test_osiem_pol_bez_ekranu_jest_zgodne() -> None:
    osmiu = _op("bank.osmiu", Osmiu, tuple(PoleWejscia(f"f{i}", f"Pole {i}") for i in range(1, 9)))
    assert _naruszenia_ekranow(_rejestr(osmiu)) == ()


def test_lista_pozycji_bez_ekranu_jest_naruszeniem() -> None:
    zakup = _op("faktury.zakup", Zakup, (PoleWejscia("pozycje", "Pozycje", pozycje=(PoleWejscia("stawka", "Stawka"),)),))
    assert _naruszenia_ekranow(_rejestr(zakup)) == ("faktury.zakup",)


# Dojście do operacji


def test_kazda_operacja_ma_dojscie_z_menu_dodaj_albo_ekranu() -> None:
    rejestr = _rejestr(
        _op("bank.rachunki", Pusto, pozycja=Menu("Bank", 1), dodaj="bank.rachunek_dodaj"),
        _op("bank.rachunek_dodaj", Pusto),
        _op("bank.rachunek_ekran", Pusto),
    )
    ekran = _ekran("/bank/ekran", ("bank.rachunek_ekran",))
    assert _bez_dojscia(rejestr, (ekran,)) == ()


def test_po_usunieciu_dodaj_test_nazywa_operacje_bez_dojscia() -> None:
    rejestr = _rejestr(
        _op("bank.rachunki", Pusto, pozycja=Menu("Bank", 1)),
        _op("bank.rachunek_dodaj", Pusto),
    )
    assert _bez_dojscia(rejestr, ()) == ("bank.rachunek_dodaj",)


# Rama: miesiąc z jednej funkcji i menu liczone za ten sam miesiąc


def _zadanie(sciezka: str, zapytanie: bytes, app: FastAPI) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": sciezka,
            "query_string": zapytanie,
            "headers": [],
            "scheme": "http",
            "server": ("testserver", 80),
            "app": app,
        }
    )


def _aplikacja(rejestr: Rejestr) -> FastAPI:
    app = FastAPI()
    app.state.rejestr = rejestr
    app.state.ekrany = ()
    return app


def _ustawienia() -> UstawieniaStrony:
    return UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=Path("podmioty.toml"),
        config=None,
        origin="http://testserver",
        stan=None,
        zegar=Zegar(staly=datetime(2026, 12, 15, 12, 0, tzinfo=UTC)),
    )


def test_rama_pokazuje_miesiac_z_adresu() -> None:
    rama = zbuduj_rame(_zadanie("/", b"miesiac=2026-10", _aplikacja(_rejestr())), _ustawienia(), _kontekst())
    assert rama.okres == "Październik 2026"


def test_rama_bez_miesiaca_pokazuje_poprzedni_wzgledem_zegara() -> None:
    rama = zbuduj_rame(_zadanie("/", b"", _aplikacja(_rejestr())), _ustawienia(), _kontekst())
    assert rama.okres == "Listopad 2026"


def test_rama_liczy_menu_za_miesiac_z_adresu() -> None:
    rejestr = _rejestr(_op("bank.rachunki", Pusto, pozycja=Menu("Bank", 1)))
    rama = zbuduj_rame(_zadanie("/", b"miesiac=2026-10", _aplikacja(rejestr)), _ustawienia(), _kontekst())
    assert _spis(rama.wiecej) == [("Bank", ["bank.rachunki"])]


def test_rama_bez_firmy_nie_ma_okresu_ani_menu() -> None:
    rama = zbuduj_rame(_zadanie("/", b"", _aplikacja(_rejestr())), _ustawienia(), None)
    assert rama.okres == ""
    assert rama.dzialy == () and rama.wiecej == ()


def _ustawienia_w(katalog: Path) -> UstawieniaStrony:
    return replace(_ustawienia(), rejestr=katalog / "podmioty.toml")


@pytest.mark.parametrize(
    ("zawartosc", "oczekiwany"),
    [
        ('[okno]\nmotyw = "ciemny"\n', "ciemny"),
        ('[okno]\nmotyw = "jasny"\n', "jasny"),
        ('[okno]\nmotyw = "zielony"\n', "systemowy"),
        ('[okno\nmotyw = "jasny"\n', "systemowy"),
    ],
)
@pytest.mark.parametrize("z_firma", [False, True])
def test_motyw_z_okna_a_uszkodzony_plik_przyjmuje_systemowy(
    tmp_path: Path, zawartosc: str, oczekiwany: str, z_firma: bool
) -> None:
    (tmp_path / PLIK_OKNA).write_text(zawartosc, encoding="utf-8")
    k = _kontekst() if z_firma else None
    rama = zbuduj_rame(_zadanie("/", b"", _aplikacja(_rejestr())), _ustawienia_w(tmp_path), k)
    assert rama.motyw == oczekiwany


def test_bez_miesiaca_poprzedni_miesiac_kalendarzowy() -> None:
    assert miesiac_adresu((), date(2026, 12, 31)) == Okres.miesiac(2026, 11)
    assert miesiac_adresu((), date(2026, 1, 15)) == Okres.miesiac(2025, 12)


def test_miesiac_z_adresu_wygrywa_z_zegara() -> None:
    assert miesiac_adresu((("miesiac", "2026-11"),), date(2026, 12, 31)) == Okres.miesiac(2026, 11)


def test_zly_miesiac_w_adresie_to_odmowa() -> None:
    with pytest.raises(Odmowa):
        miesiac_adresu((("miesiac", "2026-13"),), date(2026, 12, 31))


def test_adres_ekranu_operacji_zaznacza_dzial_z_menu() -> None:
    # `/pcc/czynnosc` to ekran operacji pcc.czynnosc, a nie jej adres /op/, więc dział bierze się z ekranu
    assert dzial_adresu("/pcc/czynnosc", REJESTR, EKRANY) is Dzial.ROZLICZENIE


def test_serwer_nie_pokazuje_operacji_dostepnych_tylko_lokalnie() -> None:
    rejestr = _rejestr(
        _op("rdzen.motyw_ustaw", Pusto, pozycja=Menu("Ustawienia", 40)),
        _op("bank.rachunki", Pusto, pozycja=Menu("Bank", 1)),
    )
    lokalnie = menu(_kontekst(), MIESIAC, "/", rejestr, ())
    serwer = menu(_kontekst(), MIESIAC, "/", rejestr, (), tylko_lokalnie=True)

    # Adresy pozycji niosą miesiąc za `?`, a porównanie idzie po samej trasie
    lokalnie_trasy = [p.adres.split("?")[0] for g in lokalnie.wiecej for p in g.pozycje]
    serwer_trasy = [p.adres.split("?")[0] for g in serwer.wiecej for p in g.pozycje]
    assert adres_operacji("rdzen.motyw_ustaw") in lokalnie_trasy
    assert adres_operacji("rdzen.motyw_ustaw") not in serwer_trasy
    assert adres_operacji("bank.rachunki") in serwer_trasy


# Trasy pozycji menu, dojście z wiersza listy i grupa Doradca


def _klient_operacji(monkeypatch: pytest.MonkeyPatch, rejestr: Rejestr) -> TestClient:
    # Sesja, firma i odczyt są podmienione, a formularz, tabela i trasy idą prawdziwą drogą strony
    k = cast("Kontekst", SimpleNamespace(zegar=Zegar(staly=datetime(2026, 12, 15, 12, 0, tzinfo=UTC))))

    @contextmanager
    def sesja_falszywa(
        sr: object, config: object, wykonawca: object, *, tylko_odczyt: bool, **_: object
    ) -> Iterator[Kontekst]:
        yield k

    def odczytaj(sr: object, config: object, wykonawca: object, op: OperacjaRejestru, dane: object) -> object:
        return op.wykonaj(k, dane)

    monkeypatch.setattr(operacje, "tozsamosc", lambda request: SimpleNamespace(osoba="Test", csrf="token"))
    monkeypatch.setattr(operacje, "dostep", lambda request: SimpleNamespace(config=Path("config.toml"), tylko_odczyt=False))
    monkeypatch.setattr(operacje, "firmy", lambda ust: ())
    monkeypatch.setattr(operacje, "zbuduj_rame", lambda request, ust, k_: Rama())
    monkeypatch.setattr(operacje, "sesja", sesja_falszywa)
    monkeypatch.setattr(operacje, "odczytaj", odczytaj)
    srodowisko = Srodowisko(
        rejestr=rejestr,
        zegar=Zegar(staly=datetime(2026, 12, 15, 12, 0, tzinfo=UTC)),
        porty=lambda config: atrapy_portow(),
        nowe_id=lambda: "0" * 32,
        katalog_danych=Path("."),
        baza=baza_firmy,
    )
    app = FastAPI()
    app.state.ekrany = ()
    podlacz_operacje(app, _ustawienia(), srodowisko)
    return TestClient(app)


def test_trasa_pozycji_menu_odpowiada_200_w_pustej_firmie_i_po_wierszu(monkeypatch: pytest.MonkeyPatch) -> None:
    wiersze: list[Wiersz] = []

    def pokaz(k: Kontekst, polecenie: object) -> Wynik:
        return Wynik(wiersze=tuple(wiersze), uwagi=())

    rejestr = _rejestr(
        _op("bank.rachunki", Pusto, pozycja=Menu("Bank", 1, widoczne=lambda k: len(wiersze) > 0), wykonaj=pokaz)
    )
    klient = _klient_operacji(monkeypatch, rejestr)
    assert menu(_kontekst(), MIESIAC, "/", rejestr, ()).wiecej == ()
    assert klient.get(adres_operacji("bank.rachunki")).status_code == 200
    wiersze.append(Wiersz(1, "PKO"))
    nawigacja = menu(_kontekst(), MIESIAC, "/", rejestr, ())
    assert _spis(nawigacja.wiecej) == [("Bank", ["bank.rachunki"])]
    assert klient.get(nawigacja.wiecej[0].pozycje[0].adres).status_code == 200


def test_wiersz_listy_prowadzi_do_operacji_i_jej_trasa_odpowiada_200(monkeypatch: pytest.MonkeyPatch) -> None:
    def lista(k: Kontekst, polecenie: object) -> Wynik:
        return Wynik(wiersze=(Wiersz(7, "PKO"),), uwagi=())

    def pokaz_rachunek(k: Kontekst, polecenie: object) -> Wynik:
        return Wynik(wiersze=(), uwagi=())

    rejestr = _rejestr(
        _op(
            "bank.rachunki",
            Pusto,
            pozycja=Menu("Bank", 1),
            wykonaj=lista,
            czynnosci=(CzynnoscWiersza(operacja="bank.rachunek_pokaz", z_wiersza=(("id", "id"),), blokada=lambda w: ""),),
        ),
        _op("bank.rachunek_pokaz", Pokaz, (PoleWejscia("id", "Numer"),), wykonaj=pokaz_rachunek),
    )
    klient = _klient_operacji(monkeypatch, rejestr)
    tabela = tabela_operacji(
        rejestr.operacja("bank.rachunki"), Wynik(wiersze=(Wiersz(7, "PKO"),), uwagi=()), (), rejestr
    )
    adres = tabela.wiersze[0].adres
    assert adres == "/op/bank/rachunek_pokaz?id=7"
    assert klient.get(adres).status_code == 200


def test_przepisy_z_rdzenia_sa_w_menu_w_kolejnosci_10_i_20() -> None:
    nawigacja = menu(_kontekst(), MIESIAC, "/op/rdzen/przepis_pokaz", Rejestr(moduly=(rdzen_operacje,)), ())
    assert [pozycja.adres for pozycja in nawigacja.w_dziale[0].pozycje] == [
        "/op/rdzen/przepis_pokaz?miesiac=2026-11",
        "/op/rdzen/przepisy_braki?miesiac=2026-11",
    ]
